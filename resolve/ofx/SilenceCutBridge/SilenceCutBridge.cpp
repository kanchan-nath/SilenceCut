#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

#include <cctype>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <sstream>
#include <string>

#include "ofxsImageEffect.h"
#include "ofxsParam.h"

#define kPluginName "SilenceCut Bridge"
#define kPluginGrouping "SilenceCut"
#define kPluginDescription "Local HTTP bridge for SilenceCut inside DaVinci Resolve Free"
#define kPluginIdentifier "com.silencecut.davinci.bridge"
#define kPluginVersionMajor 1
#define kPluginVersionMinor 0

namespace {

struct HttpResult {
    int statusCode;
    std::string body;
};

static std::string toUpperAscii(const std::string& s) {
    std::string out = s;
    for (size_t i = 0; i < out.size(); ++i) {
        out[i] = static_cast<char>(std::toupper(static_cast<unsigned char>(out[i])));
    }
    return out;
}

static std::string decodeChunked(const std::string& raw) {
    std::string decoded;
    size_t pos = 0;
    while (pos < raw.size()) {
        size_t lineEnd = raw.find("\r\n", pos);
        if (lineEnd == std::string::npos) break;
        std::string sizeHex = raw.substr(pos, lineEnd - pos);
        size_t semi = sizeHex.find(';');
        if (semi != std::string::npos) sizeHex = sizeHex.substr(0, semi);
        unsigned long chunkLen = std::strtoul(sizeHex.c_str(), nullptr, 16);
        pos = lineEnd + 2;
        if (chunkLen == 0) break;
        if (pos + chunkLen > raw.size()) {
            decoded.append(raw.substr(pos));
            break;
        }
        decoded.append(raw, pos, chunkLen);
        pos += chunkLen + 2;
    }
    return decoded;
}

static HttpResult performLocalHttp(const std::string& methodRaw,
                                   const std::string& pathRaw,
                                   const std::string& body,
                                   int port) {
    HttpResult res{-1, ""};
    if (port <= 0 || port > 65535) {
        res.body = "{\"error\":\"invalid_port\"}";
        return res;
    }

    const std::string method = methodRaw.empty() ? "GET" : toUpperAscii(methodRaw);
    const std::string path = (!pathRaw.empty() && pathRaw[0] == '/') ? pathRaw : ("/" + pathRaw);

    int sock = ::socket(AF_INET, SOCK_STREAM, 0);
    if (sock < 0) {
        res.body = "{\"error\":\"socket_create_failed\"}";
        return res;
    }

    struct timeval tv;
    tv.tv_sec = 30;
    tv.tv_usec = 0;
    ::setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    tv.tv_sec = 5;
    ::setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));

    struct sockaddr_in addr;
    std::memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_port = htons(static_cast<uint16_t>(port));
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);

    if (::connect(sock, reinterpret_cast<struct sockaddr*>(&addr), sizeof(addr)) < 0) {
        ::close(sock);
        res.body = "{\"error\":\"connection_refused\"}";
        return res;
    }

    std::ostringstream req;
    req << method << " " << path << " HTTP/1.1\r\n"
        << "Host: 127.0.0.1:" << port << "\r\n"
        << "Connection: close\r\n"
        << "Accept: application/json\r\n";
    if (!body.empty() || method == "POST" || method == "PUT" || method == "PATCH") {
        req << "Content-Type: application/json\r\n"
            << "Content-Length: " << body.size() << "\r\n";
    }
    req << "\r\n" << body;

    const std::string reqStr = req.str();
    size_t totalSent = 0;
    while (totalSent < reqStr.size()) {
        ssize_t sent = ::send(sock, reqStr.data() + totalSent, reqStr.size() - totalSent, 0);
        if (sent <= 0) {
            ::close(sock);
            res.body = "{\"error\":\"send_failed\"}";
            return res;
        }
        totalSent += static_cast<size_t>(sent);
    }

    std::string rawResp;
    char buf[8192];
    while (true) {
        ssize_t n = ::recv(sock, buf, sizeof(buf), 0);
        if (n <= 0) break;
        rawResp.append(buf, static_cast<size_t>(n));
    }
    ::close(sock);

    size_t hdrEnd = rawResp.find("\r\n\r\n");
    if (hdrEnd == std::string::npos) {
        res.body = "{\"error\":\"invalid_http_response\"}";
        return res;
    }

    std::string headers = rawResp.substr(0, hdrEnd);
    std::string respBody = rawResp.substr(hdrEnd + 4);

    size_t firstSpace = headers.find(' ');
    if (firstSpace != std::string::npos) {
        res.statusCode = std::atoi(headers.c_str() + firstSpace + 1);
    }

    std::string lowerHdrs = headers;
    for (size_t i = 0; i < lowerHdrs.size(); ++i) {
        lowerHdrs[i] = static_cast<char>(std::tolower(static_cast<unsigned char>(lowerHdrs[i])));
    }
    if (lowerHdrs.find("transfer-encoding: chunked") != std::string::npos) {
        respBody = decodeChunked(respBody);
    }

    res.body = respBody;
    return res;
}

}  // namespace

class SilenceCutBridgePlugin : public OFX::ImageEffect {
public:
    explicit SilenceCutBridgePlugin(OfxImageEffectHandle handle)
        : ImageEffect(handle) {
        m_DstClip = fetchClip(kOfxImageEffectOutputClipName);
        m_MethodParam = fetchStringParam("Method");
        m_PathParam = fetchStringParam("Path");
        m_BodyParam = fetchStringParam("Body");
        m_PortParam = fetchIntParam("Port");
        m_TriggerParam = fetchIntParam("Trigger");
        m_ResponseParam = fetchStringParam("Response");
        m_StatusParam = fetchIntParam("Status");
    }

    virtual void render(const OFX::RenderArguments& args) override {
        std::unique_ptr<OFX::Image> dst(m_DstClip->fetchImage(args.time));
        if (!dst) return;
        void* data = dst->getPixelData();
        if (!data) return;
        const OfxRectI bounds = dst->getBounds();
        const int rowBytes = dst->getRowBytes();
        const int height = bounds.y2 - bounds.y1;
        if (rowBytes > 0 && height > 0) {
            std::memset(data, 0, static_cast<size_t>(rowBytes) * static_cast<size_t>(height));
        }
    }

    virtual void changedParam(const OFX::InstanceChangedArgs& /*args*/,
                              const std::string& paramName) override {
        if (paramName != "Trigger") return;

        std::string method, path, body;
        int port = 8420;
        m_MethodParam->getValue(method);
        m_PathParam->getValue(path);
        m_BodyParam->getValue(body);
        m_PortParam->getValue(port);

        HttpResult res = performLocalHttp(method, path, body, port);
        m_StatusParam->setValue(res.statusCode);
        m_ResponseParam->setValue(res.body);
    }

private:
    OFX::Clip* m_DstClip = nullptr;
    OFX::StringParam* m_MethodParam = nullptr;
    OFX::StringParam* m_PathParam = nullptr;
    OFX::StringParam* m_BodyParam = nullptr;
    OFX::IntParam* m_PortParam = nullptr;
    OFX::IntParam* m_TriggerParam = nullptr;
    OFX::StringParam* m_ResponseParam = nullptr;
    OFX::IntParam* m_StatusParam = nullptr;
};

class SilenceCutBridgeFactory : public OFX::PluginFactoryHelper<SilenceCutBridgeFactory> {
public:
    SilenceCutBridgeFactory()
        : OFX::PluginFactoryHelper<SilenceCutBridgeFactory>(
              kPluginIdentifier, kPluginVersionMajor, kPluginVersionMinor) {}

    virtual void describe(OFX::ImageEffectDescriptor& desc) override {
        desc.setLabels(kPluginName, kPluginName, kPluginName);
        desc.setPluginGrouping(kPluginGrouping);
        desc.setPluginDescription(kPluginDescription);
        desc.addSupportedContext(OFX::eContextGenerator);
        desc.addSupportedBitDepth(OFX::eBitDepthFloat);
        desc.setSingleInstance(false);
        desc.setHostFrameThreading(false);
        desc.setSupportsTiles(false);
        desc.setSupportsMultiResolution(false);
    }

    virtual void describeInContext(OFX::ImageEffectDescriptor& desc,
                                   OFX::ContextEnum /*context*/) override {
        OFX::ClipDescriptor* dstClip = desc.defineClip(kOfxImageEffectOutputClipName);
        dstClip->addSupportedComponent(OFX::ePixelComponentRGBA);
        dstClip->setSupportsTiles(false);

        OFX::PageParamDescriptor* page = desc.definePageParam("Controls");

        auto defStr = [&](const std::string& name, const std::string& label, const std::string& def) {
            OFX::StringParamDescriptor* p = desc.defineStringParam(name);
            p->setLabels(label, label, label);
            p->setScriptName(name);
            p->setDefault(def);
            p->setAnimates(false);
            p->setCanUndo(false);
            page->addChild(*p);
        };

        auto defInt = [&](const std::string& name, const std::string& label, int def, int mn, int mx) {
            OFX::IntParamDescriptor* p = desc.defineIntParam(name);
            p->setLabels(label, label, label);
            p->setScriptName(name);
            p->setDefault(def);
            p->setRange(mn, mx);
            p->setDisplayRange(mn, mx);
            p->setAnimates(false);
            p->setCanUndo(false);
            page->addChild(*p);
        };

        defStr("Method", "HTTP Method", "GET");
        defStr("Path", "Request Path", "/api/health");
        defStr("Body", "Request Body", "");
        defInt("Port", "Port", 8420, 1, 65535);
        defInt("Trigger", "Trigger", 0, 0, 1000000000);
        defStr("Response", "Response Body", "");
        defInt("Status", "HTTP Status", 0, -100, 999);
    }

    virtual OFX::ImageEffect* createInstance(OfxImageEffectHandle handle,
                                             OFX::ContextEnum /*context*/) override {
        return new SilenceCutBridgePlugin(handle);
    }
};

void OFX::Plugin::getPluginIDs(PluginFactoryArray& factoryArray) {
    static SilenceCutBridgeFactory factory;
    factoryArray.push_back(&factory);
}
