RESOLVE_OFX_DEV := /Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/OpenFX
CXX := clang++
ARCH_FLAGS := -arch arm64
CXXFLAGS := -std=c++17 -O2 -fvisibility=hidden $(ARCH_FLAGS) -I"$(RESOLVE_OFX_DEV)/OpenFX-1.4/include" -I"$(RESOLVE_OFX_DEV)/Support/include"
LDFLAGS := -bundle -fvisibility=hidden $(ARCH_FLAGS)

SUPPORT_SRCS := \
	"$(RESOLVE_OFX_DEV)/Support/Library/ofxsCore.cpp" \
	"$(RESOLVE_OFX_DEV)/Support/Library/ofxsImageEffect.cpp" \
	"$(RESOLVE_OFX_DEV)/Support/Library/ofxsInteract.cpp" \
	"$(RESOLVE_OFX_DEV)/Support/Library/ofxsLog.cpp" \
	"$(RESOLVE_OFX_DEV)/Support/Library/ofxsMultiThread.cpp" \
	"$(RESOLVE_OFX_DEV)/Support/Library/ofxsParams.cpp" \
	"$(RESOLVE_OFX_DEV)/Support/Library/ofxsProperty.cpp" \
	"$(RESOLVE_OFX_DEV)/Support/Library/ofxsPropertyValidation.cpp"

BUNDLE := build/SilenceCutBridge.ofx.bundle
BIN := $(BUNDLE)/Contents/MacOS/SilenceCutBridge.ofx

all: $(BIN)

$(BIN): SilenceCutBridge.cpp Info.plist
	mkdir -p build/obj "$(BUNDLE)/Contents/MacOS"
	$(CXX) $(CXXFLAGS) -c SilenceCutBridge.cpp -o build/obj/SilenceCutBridge.o
	$(CXX) $(CXXFLAGS) -c "$(RESOLVE_OFX_DEV)/Support/Library/ofxsCore.cpp" -o build/obj/ofxsCore.o
	$(CXX) $(CXXFLAGS) -c "$(RESOLVE_OFX_DEV)/Support/Library/ofxsImageEffect.cpp" -o build/obj/ofxsImageEffect.o
	$(CXX) $(CXXFLAGS) -c "$(RESOLVE_OFX_DEV)/Support/Library/ofxsInteract.cpp" -o build/obj/ofxsInteract.o
	$(CXX) $(CXXFLAGS) -c "$(RESOLVE_OFX_DEV)/Support/Library/ofxsLog.cpp" -o build/obj/ofxsLog.o
	$(CXX) $(CXXFLAGS) -c "$(RESOLVE_OFX_DEV)/Support/Library/ofxsMultiThread.cpp" -o build/obj/ofxsMultiThread.o
	$(CXX) $(CXXFLAGS) -c "$(RESOLVE_OFX_DEV)/Support/Library/ofxsParams.cpp" -o build/obj/ofxsParams.o
	$(CXX) $(CXXFLAGS) -c "$(RESOLVE_OFX_DEV)/Support/Library/ofxsProperty.cpp" -o build/obj/ofxsProperty.o
	$(CXX) $(CXXFLAGS) -c "$(RESOLVE_OFX_DEV)/Support/Library/ofxsPropertyValidation.cpp" -o build/obj/ofxsPropertyValidation.o
	$(CXX) $(LDFLAGS) build/obj/*.o -o $(BIN)
	cp Info.plist "$(BUNDLE)/Contents/Info.plist"
	codesign --force --sign - "$(BUNDLE)"

clean:
	rm -rf build
