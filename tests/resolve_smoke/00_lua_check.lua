-- Phase 0 Smoke Fallback: verifies Lua script visibility in Workspace -> Scripts
local r = resolve or bmd.scriptapp("Resolve")
local info = {
  has_resolve = (r ~= nil),
  has_fusion = (fusion ~= nil or fu ~= nil),
  product = r and r:GetProductName() or "unknown",
  version = r and r:GetVersionString() or "unknown",
}
local f = io.open("/tmp/silencecut_smoke_lua.txt", "w")
if f then
  f:write("has_resolve=" .. tostring(info.has_resolve) .. "\n")
  f:write("has_fusion=" .. tostring(info.has_fusion) .. "\n")
  f:write("product=" .. tostring(info.product) .. "\n")
  f:write("version=" .. tostring(info.version) .. "\n")
  f:close()
end
print("=== SilenceCut Lua Check ===")
print("product=" .. tostring(info.product) .. " version=" .. tostring(info.version))
