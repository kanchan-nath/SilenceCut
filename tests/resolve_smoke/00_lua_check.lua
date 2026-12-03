-- Phase 0 Part 3B: OGraf Placement + OFX Tool ID + Full Multi-Clip Timeline Check
-- NO UIManager (zero Studio paywall). Writes results to app:SetData("SilenceCut.Phase0Part3B", ...)

local out = {}
local function log(msg) out[#out + 1] = tostring(msg) end
local function safe(label, fn)
  local ok, res = pcall(fn)
  log(label .. ": " .. (ok and tostring(res) or ("ERR -> " .. tostring(res))))
  return ok, res
end

local r = resolve or (type(Resolve) == "function" and Resolve()) or nil
local app = fusion or fu or (r and r:Fusion())
local pm = r and r:GetProjectManager()
local proj = pm and pm:GetCurrentProject()
local mp = proj and proj:GetMediaPool()
local tl = proj and proj:GetCurrentTimeline()

-- 1. Check lowercase ofx. tool ID in hidden comp
if app then
  safe("OFX_AutoCutBridge_lowercase", function()
    local c = app:NewComp(true, false, true)
    if not c then return "nil_comp" end
    local t1 = c:AddTool("ofx.com.autocut.davinci.bridge")
    local t2 = c:AddTool("OGrafLoader")
    local res = "ofx_bridge=" .. tostring(t1 ~= nil) .. ", OGrafLoader=" .. tostring(t2 ~= nil)
    if t2 then
      local inps = t2:GetInputList() or {}
      local names = {}
      for _, inp in pairs(inps) do
        local a = inp:GetAttrs() or {}
        names[#names + 1] = tostring(a.INPS_ID)
      end
      res = res .. " OGrafLoader_inputs={" .. table.concat(names, ",") .. "}"
    end
    pcall(function() c:Close() end)
    return res
  end)
end

-- 2. Inspect ALL items in Timeline 1 across V1 and A1 (multi-clip check)
if tl then
  local v_items = tl:GetItemListInTrack("video", 1) or {}
  local a_items = tl:GetItemListInTrack("audio", 1) or {}
  log("Timeline=" .. tostring(tl:GetName()) .. " V1=" .. tostring(#v_items) .. " A1=" .. tostring(#a_items))
  for i, it in ipairs(v_items) do
    local mpi = it:GetMediaPoolItem()
    local fps = mpi and mpi:GetClipProperty("FPS") or "?"
    local path = mpi and mpi:GetClipProperty("File Path") or "?"
    log(string.format("  V1[%d] %s tl=%s..%s src=%s..%s clipFPS=%s path=%s",
      i, tostring(it:GetName()), tostring(it:GetStart()), tostring(it:GetEnd()),
      tostring(it:GetSourceStartFrame()), tostring(it:GetSourceEndFrame()), tostring(fps), tostring(path)))
  end

  -- 3. Test OGraf & Title insertion methods
  if tonumber(tl:GetTrackCount("video")) < 2 then tl:AddTrack("video") end

  local candidates = {
    "SilenceCut Smoke PopUp",
    "SilenceCutSmokePopUp",
    "OGraf/SilenceCut Smoke PopUp",
    "OGraf/SilenceCutSmokePopUp",
    "Text+",
  }
  for _, cname in ipairs(candidates) do
    safe("InsertFusionTitle(" .. cname .. ")", function()
      local it = tl:InsertFusionTitleIntoTimeline(cname)
      if not it then return "nil" end
      local cnt = it:GetFusionCompCount()
      local info = tostring(it:GetName()) .. " [" .. tostring(it:GetStart()) .. ".." .. tostring(it:GetEnd()) .. "] comps=" .. tostring(cnt)
      if cnt >= 1 then
        local comp = it:GetFusionCompByIndex(1)
        local tools = comp and comp:GetToolList(false) or {}
        local tlist = {}
        for _, tool in pairs(tools) do
          local ta = tool:GetAttrs() or {}
          tlist[#tlist + 1] = tostring(ta.TOOLS_Name) .. ":" .. tostring(ta.TOOLS_RegID)
        end
        info = info .. " tools={" .. table.concat(tlist, ",") .. "}"
      end
      return info
    end)
  end

  -- 4. Test MediaPool.ImportMedia with .ograf package
  if mp then
    safe("ImportMedia_dot_ograf", function()
      local imported = mp:ImportMedia({ "/tmp/SilenceCutSmokePopUp.ograf" }) or {}
      if #imported == 0 then return "imported=0" end
      local mpi = imported[1]
      local appended = mp:AppendToTimeline({
        { mediaPoolItem = mpi, trackIndex = 2, recordFrame = tonumber(tl:GetStartFrame()) + 24 }
      }) or {}
      local info = "imported=" .. tostring(#imported) .. " name=" .. tostring(mpi:GetName()) .. " appended=" .. tostring(#appended)
      if appended[1] then
        local it = appended[1]
        local cnt = it:GetFusionCompCount()
        info = info .. " tl_item=" .. tostring(it:GetName()) .. " comps=" .. tostring(cnt)
        if cnt >= 1 then
          local comp = it:GetFusionCompByIndex(1)
          local tools = comp and comp:GetToolList(false) or {}
          for _, tool in pairs(tools) do
            local ta = tool:GetAttrs() or {}
            info = info .. " tool=" .. tostring(ta.TOOLS_Name) .. ":" .. tostring(ta.TOOLS_RegID)
            local cur = tool:GetInput("captionPayload")
            if cur ~= nil then
              local payload = '{"words":[{"text":"SILENCE","startMs":0,"endMs":600},{"text":"CUT","startMs":600,"endMs":1200}]}'
              tool:SetInput("captionPayload", payload)
              info = info .. " payload_updated=" .. tostring(tool:GetInput("captionPayload") == payload)
            end
          end
        end
      end
      return info
    end)
  end
end

local txt = table.concat(out, "\n")
if app then app:SetData("SilenceCut.Phase0Part3B", txt) end
print("=== SilenceCut Phase 0 Part 3B ===")
print(txt)
