-- SilenceCut DaVinci Resolve Free 21.2.0 Internal Bridge Worker
-- Zero UIManager (avoids Studio paywall). Talks to http://127.0.0.1:8420 via ofx.com.silencecut.davinci.bridge.

local HOST_PORT = 8420
local POLL_WAIT_SEC = 0.35
local MAX_CONN_FAILURES = 120

-- ---------------------------------------------------------------------------
-- Minimal pure-Lua JSON codec (Resolve Free sandbox disables require/io/os)
-- ---------------------------------------------------------------------------
local json = {}
local _array_mt = {}

function json.arr(t)
  return setmetatable(t or {}, _array_mt)
end

local function _escape_str(s)
  local repl = {
    ['"'] = '\\"',
    ['\\'] = '\\\\',
    ['\b'] = '\\b',
    ['\f'] = '\\f',
    ['\n'] = '\\n',
    ['\r'] = '\\r',
    ['\t'] = '\\t',
  }
  return '"' .. tostring(s):gsub('[%z\1-\31\\"]', function(c)
    return repl[c] or string.format("\\u%04x", string.byte(c))
  end) .. '"'
end

local function _is_array(t)
  if getmetatable(t) == _array_mt then return true end
  local max_i, count = 0, 0
  for k, _ in pairs(t) do
    if type(k) ~= "number" or k < 1 or k ~= math.floor(k) then
      return false
    end
    if k > max_i then max_i = k end
    count = count + 1
  end
  return count > 0 and max_i == count
end

function json.encode(v)
  local tv = type(v)
  if tv == "nil" then return "null" end
  if tv == "boolean" then return v and "true" or "false" end
  if tv == "number" then
    if v ~= v or v == math.huge or v == -math.huge then return "0" end
    return tostring(v)
  end
  if tv == "string" then return _escape_str(v) end
  if tv == "table" then
    if _is_array(v) then
      local parts = {}
      for i = 1, #v do parts[i] = json.encode(v[i]) end
      return "[" .. table.concat(parts, ",") .. "]"
    else
      local parts = {}
      for k, val in pairs(v) do
        if val ~= nil then
          parts[#parts + 1] = _escape_str(tostring(k)) .. ":" .. json.encode(val)
        end
      end
      return "{" .. table.concat(parts, ",") .. "}"
    end
  end
  return _escape_str(tostring(v))
end

local function _skip_ws(s, i)
  local a, b = s:find("[ \t\r\n]+", i)
  if a == i then return b + 1 end
  return i
end

local _decode_val

local function _decode_str(s, i)
  i = i + 1
  local out = {}
  local len = #s
  while i <= len do
    local c = s:sub(i, i)
    if c == '"' then
      return table.concat(out), i + 1
    elseif c == "\\" then
      local n = s:sub(i + 1, i + 1)
      local map = { ['"'] = '"', ['\\'] = '\\', ['/'] = '/', b = '\b', f = '\f', n = '\n', r = '\r', t = '\t' }
      if map[n] then
        out[#out + 1] = map[n]
        i = i + 2
      elseif n == "u" then
        local hex = s:sub(i + 2, i + 5)
        local cp = tonumber(hex, 16) or 32
        if cp < 128 then
          out[#out + 1] = string.char(cp)
        else
          out[#out + 1] = "?"
        end
        i = i + 6
      else
        out[#out + 1] = n
        i = i + 2
      end
    else
      out[#out + 1] = c
      i = i + 1
    end
  end
  error("unterminated JSON string")
end

local function _decode_arr(s, i)
  local res = {}
  i = _skip_ws(s, i + 1)
  if s:sub(i, i) == "]" then return res, i + 1 end
  while true do
    local val
    val, i = _decode_val(s, i)
    res[#res + 1] = val
    i = _skip_ws(s, i)
    local c = s:sub(i, i)
    if c == "]" then return res, i + 1 end
    if c ~= "," then error("expected ',' or ']' at " .. i) end
    i = _skip_ws(s, i + 1)
  end
end

local function _decode_obj(s, i)
  local res = {}
  i = _skip_ws(s, i + 1)
  if s:sub(i, i) == "}" then return res, i + 1 end
  while true do
    if s:sub(i, i) ~= '"' then error("expected object key at " .. i) end
    local key
    key, i = _decode_str(s, i)
    i = _skip_ws(s, i)
    if s:sub(i, i) ~= ":" then error("expected ':' at " .. i) end
    i = _skip_ws(s, i + 1)
    local val
    val, i = _decode_val(s, i)
    res[key] = val
    i = _skip_ws(s, i)
    local c = s:sub(i, i)
    if c == "}" then return res, i + 1 end
    if c ~= "," then error("expected ',' or '}' at " .. i) end
    i = _skip_ws(s, i + 1)
  end
end

_decode_val = function(s, i)
  i = _skip_ws(s, i)
  local c = s:sub(i, i)
  if c == '"' then return _decode_str(s, i) end
  if c == "{" then return _decode_obj(s, i) end
  if c == "[" then return _decode_arr(s, i) end
  if s:sub(i, i + 3) == "true" then return true, i + 4 end
  if s:sub(i, i + 4) == "false" then return false, i + 5 end
  if s:sub(i, i + 3) == "null" then return nil, i + 4 end
  local a, b = s:find("-?%d+%.?%d*[eE]?[+-]?%d*", i)
  if a == i and b >= a then
    local num_s = s:sub(a, b)
    return tonumber(num_s), b + 1
  end
  error("unexpected JSON char at " .. i .. ": " .. c)
end

function json.decode(s)
  if type(s) ~= "string" or #s == 0 then return nil end
  local val, _ = _decode_val(s, 1)
  return val
end

-- ---------------------------------------------------------------------------
-- Resolve handles & OFX HTTP bridge setup
-- ---------------------------------------------------------------------------
local r = resolve or (type(Resolve) == "function" and Resolve()) or nil
local app = fusion or fu or (r and r:Fusion())
if not r or not app then
  print("[SilenceCut] ERROR: Resolve/Fusion handles unavailable.")
  return
end

local hidden_comp = app:NewComp(true, false, true)
if not hidden_comp then
  app:SetData("SilenceCut.Error", "Failed to create hidden Fusion comp.")
  print("[SilenceCut] ERROR: Failed to create hidden Fusion comp.")
  return
end

local bridge_tool = hidden_comp:AddTool("ofx.com.silencecut.davinci.bridge")
if not bridge_tool then
  pcall(function() hidden_comp:Close() end)
  local msg = "OFX plugin 'ofx.com.silencecut.davinci.bridge' not loaded. Launch Resolve via scripts/launch_resolve_with_silencecut.sh."
  app:SetData("SilenceCut.Error", msg)
  print("[SilenceCut] ERROR: " .. msg)
  return
end

local function safe_num(v, fallback)
  if v == nil then return fallback end
  return tonumber(v) or fallback
end

local function safe_str(v, fallback)
  if v == nil then return fallback or "" end
  return tostring(v)
end

local trigger_seq = 1
local function http_request(method, path, body_table)
  trigger_seq = trigger_seq + 1
  local body_str = body_table and json.encode(body_table) or ""
  bridge_tool:SetInput("Method", method)
  bridge_tool:SetInput("Path", path)
  bridge_tool:SetInput("Body", body_str)
  bridge_tool:SetInput("Port", HOST_PORT)
  bridge_tool:SetInput("Trigger", trigger_seq)
  local status = safe_num(bridge_tool:GetInput("Status"), 0)
  local raw = safe_str(bridge_tool:GetInput("Response"), "")
  return status, raw
end

local function wait_sec(sec)
  if bmd and type(bmd.wait) == "function" then
    bmd.wait(sec)
  end
end

-- ---------------------------------------------------------------------------
-- Resolve timeline helpers
-- ---------------------------------------------------------------------------
local function get_context()
  local pm = r:GetProjectManager()
  local proj = pm and pm:GetCurrentProject()
  local mp = proj and proj:GetMediaPool()
  local tl = proj and proj:GetCurrentTimeline()
  return pm, proj, mp, tl
end

local function index_media_pool_folder(folder, by_id, by_path)
  if not folder then return end
  local clips = folder:GetClipList() or {}
  for _, mpi in ipairs(clips) do
    local ok_id, mid = pcall(function() return mpi:GetMediaId() end)
    if ok_id and mid and #tostring(mid) > 0 then
      by_id[tostring(mid)] = mpi
    end
    local ok_props, props = pcall(function() return mpi:GetClipProperty() end)
    if ok_props and type(props) == "table" and props["File Path"] and #tostring(props["File Path"]) > 0 then
      by_path[tostring(props["File Path"])] = mpi
    end
  end
  local subs = folder:GetSubFolderList() or {}
  for _, sub in ipairs(subs) do
    index_media_pool_folder(sub, by_id, by_path)
  end
end

local function collect_media_lookup(mp, tl)
  local by_id, by_path = {}, {}
  if mp then
    local ok_root, root = pcall(function() return mp:GetRootFolder() end)
    if ok_root and root then
      index_media_pool_folder(root, by_id, by_path)
    end
  end
  if tl then
    local v_items = tl:GetItemListInTrack("video", 1) or {}
    for _, it in ipairs(v_items) do
      local mpi = it:GetMediaPoolItem()
      if mpi then
        local ok_id, mid = pcall(function() return mpi:GetMediaId() end)
        if ok_id and mid and #tostring(mid) > 0 then by_id[tostring(mid)] = mpi end
        local ok_props, props = pcall(function() return mpi:GetClipProperty() end)
        if ok_props and type(props) == "table" and props["File Path"] and #tostring(props["File Path"]) > 0 then
          by_path[tostring(props["File Path"])] = mpi
        end
      end
    end
  end
  return by_id, by_path
end

local function handle_get_timeline_snapshot()
  local _, proj, _, tl = get_context()
  if not proj then error("No active Resolve project.") end
  if not tl then error("No active Resolve timeline.") end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local v_items = tl:GetItemListInTrack("video", 1) or {}
  local items = json.arr({})

  for idx, it in ipairs(v_items) do
    local mpi = it:GetMediaPoolItem()
    local props = mpi and mpi:GetClipProperty() or {}
    if type(props) ~= "table" then props = {} end
    local media_id = ""
    if mpi then
      local ok_id, mid = pcall(function() return mpi:GetMediaId() end)
      if ok_id and mid ~= nil then media_id = safe_str(mid, "") end
    end
    local clip_fps = safe_num(props["FPS"], tl_fps)
    local file_path = safe_str(props["File Path"], "")
    local s_frame = safe_num(it:GetStart(), tl_start_frame)
    local e_frame = safe_num(it:GetEnd(), tl_start_frame)

    items[#items + 1] = {
      clip_index = idx - 1,
      media_pool_item_id = media_id,
      name = safe_str(it:GetName(), "Clip " .. idx),
      file_path = file_path,
      tl_start = (s_frame - tl_start_frame) / tl_fps,
      tl_end = (e_frame - tl_start_frame) / tl_fps,
      src_start_frame = safe_num(it:GetSourceStartFrame(), 0),
      src_end_frame = safe_num(it:GetSourceEndFrame(), 0),
      clip_fps = clip_fps,
    }
  end

  return {
    project_name = safe_str(proj:GetName(), ""),
    timeline_name = safe_str(tl:GetName(), ""),
    timeline_fps = tl_fps,
    timeline_start_frame = tl_start_frame,
    items = items,
  }
end

local function handle_create_cut_timeline(payload)
  local _, proj, mp, cur_tl = get_context()
  if not proj or not mp then error("Active project or MediaPool unavailable.") end

  local segments = payload.kept_segments or {}
  if #segments == 0 then error("kept_segments is empty.") end

  local by_id, by_path = collect_media_lookup(mp, cur_tl)
  local base_name = payload.new_timeline_name
  if not base_name or #tostring(base_name) == 0 then
    local src_name = cur_tl and tostring(cur_tl:GetName() or "Timeline") or "Timeline"
    base_name = src_name .. "_SilenceCut"
  end

  local target_name = tostring(base_name)
  local new_tl = mp:CreateEmptyTimeline(target_name)
  local suffix = 1
  while not new_tl and suffix <= 50 do
    target_name = tostring(base_name) .. "_" .. suffix
    new_tl = mp:CreateEmptyTimeline(target_name)
    suffix = suffix + 1
  end
  if not new_tl then error("Failed to create new timeline: " .. tostring(base_name)) end

  if payload.timeline_fps then
    pcall(function() new_tl:SetSetting("timelineFrameRate", tostring(payload.timeline_fps)) end)
  end

  local subclips = {}
  local missing = 0
  for _, seg in ipairs(segments) do
    local mpi = nil
    if seg.media_pool_item_id and #tostring(seg.media_pool_item_id) > 0 then
      mpi = by_id[tostring(seg.media_pool_item_id)]
    end
    if not mpi and seg.file_path and #tostring(seg.file_path) > 0 then
      mpi = by_path[tostring(seg.file_path)]
    end
    if not mpi and seg.file_path and #tostring(seg.file_path) > 0 then
      local imported = mp:ImportMedia({ tostring(seg.file_path) }) or {}
      if imported[1] then
        mpi = imported[1]
        by_path[tostring(seg.file_path)] = mpi
      end
    end
    if mpi then
      subclips[#subclips + 1] = {
        mediaPoolItem = mpi,
        startFrame = math.floor(tonumber(seg.start_frame) or 0),
        endFrame = math.floor(tonumber(seg.end_frame) or 0),
      }
    else
      missing = missing + 1
    end
  end

  if #subclips == 0 then error("No kept segments matched any MediaPoolItem.") end

  -- Append in chunks so long timelines stay responsive inside Resolve UI.
  local appended_count = 0
  local chunk_size = 50
  for i = 1, #subclips, chunk_size do
    local batch = {}
    for j = i, math.min(#subclips, i + chunk_size - 1) do
      batch[#batch + 1] = subclips[j]
    end
    local ok_app, res = pcall(function() return mp:AppendToTimeline(batch) end)
    if ok_app and type(res) == "table" then
      appended_count = appended_count + #res
    end
    wait_sec(0.01)
  end

  return {
    timeline_name = target_name,
    requested_segments = #subclips,
    appended_clips = appended_count,
    missing_media_items = missing,
  }
end

local function _set_ograf_color(tool, idx, rgb)
  if type(rgb) ~= "table" then return end
  pcall(function() tool:SetInput("DynParamColor" .. idx .. "_R", tonumber(rgb[1]) or 1.0) end)
  pcall(function() tool:SetInput("DynParamColor" .. idx .. "_G", tonumber(rgb[2]) or 1.0) end)
  pcall(function() tool:SetInput("DynParamColor" .. idx .. "_B", tonumber(rgb[3]) or 1.0) end)
  pcall(function() tool:SetInput("DynParamColor" .. idx .. "_A", 1.0) end)
end

local function _find_ograf_tool(comp)
  if not comp then return nil end
  local ok_list, tools = pcall(function() return comp:GetToolList(false, "OGrafLoader") end)
  if ok_list and type(tools) == "table" and tools[1] then
    return tools[1]
  end
  local ok_all, all_tools = pcall(function() return comp:GetToolList(false) end)
  if ok_all and type(all_tools) == "table" then
    for _, t in ipairs(all_tools) do
      local ok_id, tid = pcall(function() return t:GetAttrs().TOOLS_RegID end)
      if ok_id and tid == "OGrafLoader" then
        return t
      end
    end
  end
  return nil
end

local function handle_insert_captions(payload)
  local _, proj, mp, tl = get_context()
  if not proj or not mp or not tl then
    error("Active project, MediaPool, or timeline unavailable.")
  end

  local cues = payload.cues or {}
  if #cues == 0 then error("cues is empty.") end

  local ograf_path = safe_str(payload.ograf_path, "")
  if #ograf_path == 0 then error("ograf_path is required.") end

  local _, by_path = collect_media_lookup(mp, tl)
  local ograf_mpi = by_path[ograf_path]
  if not ograf_mpi then
    local imported = mp:ImportMedia({ ograf_path }) or {}
    ograf_mpi = imported[1]
  end
  if not ograf_mpi then
    error("Failed to import OGraf template into MediaPool: " .. ograf_path)
  end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), safe_num(payload.timeline_fps, 24.0))
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local track_index = math.max(1, math.floor(safe_num(payload.track_index, 2)))
  local style = payload.style or {}

  local cur_v_tracks = safe_num(tl:GetTrackCount("video"), 1)
  while cur_v_tracks < track_index do
    pcall(function() tl:AddTrack("video") end)
    cur_v_tracks = cur_v_tracks + 1
  end

  local placed = 0
  local styled = 0

  for _, cue in ipairs(cues) do
    local start_ms = math.max(0, safe_num(cue.start_ms, 0))
    local end_ms = math.max(start_ms + 120, safe_num(cue.end_ms, start_ms + 500))
    local record_frame = tl_start_frame + math.floor((start_ms / 1000.0) * tl_fps + 0.5)
    local dur_frames = math.max(2, math.ceil(((end_ms - start_ms) / 1000.0) * tl_fps))

    local clip_info = {
      mediaPoolItem = ograf_mpi,
      mediaType = 1,
      trackIndex = track_index,
      recordFrame = record_frame,
      startFrame = 0,
      endFrame = dur_frames,
    }
    local ok_app, items = pcall(function() return mp:AppendToTimeline({ clip_info }) end)
    if ok_app and type(items) == "table" and items[1] then
      placed = placed + 1
      local tl_item = items[1]
      local ok_comp, comp = pcall(function() return tl_item:GetFusionCompByIndex(1) end)
      local ograf_tool = ok_comp and _find_ograf_tool(comp) or nil
      if ograf_tool then
        pcall(function() ograf_tool:SetInput("DynParamText0", safe_str(cue.caption_payload, "")) end)
        pcall(function() ograf_tool:SetInput("DynParamNum1", safe_num(style.font_size, 76)) end)
        _set_ograf_color(ograf_tool, 2, style.base_rgb)
        _set_ograf_color(ograf_tool, 3, style.highlight_rgb)
        _set_ograf_color(ograf_tool, 4, style.stroke_rgb)
        pcall(function() ograf_tool:SetInput("DynParamNum5", safe_num(style.stroke_width, 5)) end)
        pcall(function() ograf_tool:SetInput("DynParamCheck6", safe_num(style.box_enabled, 0)) end)
        _set_ograf_color(ograf_tool, 7, style.box_rgb)
        pcall(function() ograf_tool:SetInput("DynParamNum8", safe_num(style.y_percent, 76)) end)
        pcall(function() ograf_tool:SetInput("DynParamNum9", safe_num(style.pop_intensity, 1.12)) end)
        pcall(function() ograf_tool:SetInput("DynParamCheck10", safe_num(style.uppercase, 1)) end)
        styled = styled + 1
      end
    end
    wait_sec(0.005)
  end

  return {
    timeline_name = safe_str(tl:GetName(), ""),
    track_index = track_index,
    requested_cues = #cues,
    placed_cues = placed,
    styled_cues = styled,
  }
end

local function _find_or_create_bin(mp, bin_name)
  local ok_root, root = pcall(function() return mp:GetRootFolder() end)
  if not ok_root or not root then return nil end
  local subs = root:GetSubFolderList() or {}
  for _, sub in ipairs(subs) do
    local ok_name, name = pcall(function() return sub:GetName() end)
    if ok_name and tostring(name) == bin_name then
      return sub
    end
  end
  local ok_add, created = pcall(function() return mp:AddSubFolder(root, bin_name) end)
  if ok_add and created then
    return created
  end
  return root
end

local function _get_audio_clip_end_frame(mpi, clip, tl_fps)
  local frames = 0
  local ok_props, props = pcall(function() return mpi:GetClipProperty() end)
  if ok_props and type(props) == "table" then
    frames = safe_num(props["Frames"], 0)
  end
  if frames <= 0 then
    frames = safe_num(clip.durationFrames, 0)
  end
  if frames <= 0 and clip.durationMs ~= nil then
    frames = math.ceil((safe_num(clip.durationMs, 250) / 1000.0) * tl_fps)
  end
  if frames <= 1 then
    return 1
  end
  return math.max(1, math.floor(frames) - 1)
end

local function handle_apply_sfx(payload)
  local _, proj, mp, tl = get_context()
  if not proj or not mp or not tl then
    error("Active project, MediaPool, or timeline unavailable.")
  end

  local clips = payload.clips or {}
  if #clips == 0 then error("clips is empty.") end

  local bin_name = safe_str(payload.binName, "SilenceCut_SFX")
  if #bin_name == 0 then bin_name = "SilenceCut_SFX" end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), safe_num(payload.timelineFps, 24.0))
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)

  local prev_folder = nil
  pcall(function() prev_folder = mp:GetCurrentFolder() end)
  local sfx_bin = _find_or_create_bin(mp, bin_name)
  if sfx_bin then
    pcall(function() mp:SetCurrentFolder(sfx_bin) end)
  end

  local max_audio_track = 2
  for _, clip in ipairs(clips) do
    local t_idx = math.max(2, math.floor(safe_num(clip.trackIndex, 2)))
    if t_idx > max_audio_track then max_audio_track = t_idx end
  end

  local cur_a_tracks = safe_num(tl:GetTrackCount("audio"), 1)
  while cur_a_tracks < max_audio_track do
    local ok_add, added = pcall(function() return tl:AddTrack("audio", "stereo") end)
    if not ok_add or not added then
      pcall(function() return tl:AddTrack("audio") end)
    end
    cur_a_tracks = cur_a_tracks + 1
  end

  local _, by_path = collect_media_lookup(mp, tl)
  local placed = 0
  local missing = 0
  local failed = 0

  for _, clip in ipairs(clips) do
    local file_path = safe_str(clip.filePath, "")
    local mpi = (#file_path > 0) and by_path[file_path] or nil
    if not mpi and #file_path > 0 then
      local imported = mp:ImportMedia({ file_path }) or {}
      if imported[1] then
        mpi = imported[1]
        by_path[file_path] = mpi
      end
    end

    if mpi then
      local track_idx = math.max(2, math.floor(safe_num(clip.trackIndex, 2)))
      local rec_frame
      if clip.offsetSec ~= nil then
        rec_frame = tl_start_frame + math.floor(math.max(0.0, safe_num(clip.offsetSec, 0.0)) * tl_fps + 0.5)
      else
        rec_frame = math.floor(safe_num(clip.recordFrame, tl_start_frame))
        if rec_frame < tl_start_frame then
          rec_frame = tl_start_frame + math.max(0, rec_frame - 86400)
        end
      end
      local end_frame = _get_audio_clip_end_frame(mpi, clip, tl_fps)
      local clip_info = {
        mediaPoolItem = mpi,
        mediaType = 2,
        trackIndex = track_idx,
        recordFrame = rec_frame,
        startFrame = 0,
        endFrame = end_frame,
      }
      local ok_app, items = pcall(function() return mp:AppendToTimeline({ clip_info }) end)
      if ok_app and type(items) == "table" and items[1] then
        placed = placed + 1
      else
        failed = failed + 1
        http_request("POST", "/bridge/debug", {
          event = "apply_sfx_append_failed",
          file = file_path,
          ok_app = ok_app,
          track_idx = track_idx,
          rec_frame = rec_frame,
          end_frame = end_frame,
          tl_start_frame = tl_start_frame,
          tl_fps = tl_fps,
        })
      end
    else
      missing = missing + 1
    end
    wait_sec(0.005)
  end

  if prev_folder then
    pcall(function() mp:SetCurrentFolder(prev_folder) end)
  end

  return {
    timeline_name = safe_str(tl:GetName(), ""),
    bin_name = bin_name,
    requested_clips = #clips,
    placed_clips = placed,
    missing_files = missing,
    failed_clips = failed,
    timeline_start_frame = tl_start_frame,
    timeline_fps = tl_fps,
  }
end

local function handle_apply_bgm(payload)
  local _, proj, mp, tl = get_context()
  if not proj or not mp or not tl then
    error("Active project, MediaPool, or timeline unavailable.")
  end

  local file_path = safe_str(payload.filePath, "")
  if #file_path == 0 then error("filePath is required.") end

  local bin_name = safe_str(payload.binName, "SilenceCut_BGM")
  if #bin_name == 0 then bin_name = "SilenceCut_BGM" end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), safe_num(payload.timelineFps, 24.0))
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local track_idx = math.max(2, math.floor(safe_num(payload.trackIndex, 4)))

  local prev_folder = nil
  pcall(function() prev_folder = mp:GetCurrentFolder() end)
  local bgm_bin = _find_or_create_bin(mp, bin_name)
  if bgm_bin then
    pcall(function() mp:SetCurrentFolder(bgm_bin) end)
  end

  local cur_a_tracks = safe_num(tl:GetTrackCount("audio"), 1)
  while cur_a_tracks < track_idx do
    local ok_add, added = pcall(function() return tl:AddTrack("audio", "stereo") end)
    if not ok_add or not added then
      pcall(function() return tl:AddTrack("audio") end)
    end
    cur_a_tracks = cur_a_tracks + 1
  end

  -- Optionally clear previous SilenceCut BGM clips on the target track for clean re-runs
  local removed_prev = 0
  if payload.replaceExisting == true then
    local existing_items = tl:GetItemListInTrack("audio", track_idx) or {}
    local to_delete = {}
    for _, item in ipairs(existing_items) do
      local ok_n, nm = pcall(function() return item:GetName() end)
      if ok_n and nm and tostring(nm):find("SilenceCut_BGM", 1, true) then
        to_delete[#to_delete + 1] = item
      end
    end
    if #to_delete > 0 then
      local ok_del, deleted = pcall(function() return tl:DeleteClips(to_delete, false) end)
      if ok_del and deleted then
        removed_prev = #to_delete
      end
    end
  end

  -- Always import fresh WAV so Resolve picks up newly rendered audio
  local imported = mp:ImportMedia({ file_path }) or {}
  local mpi = imported[1]
  if not mpi then
    local _, by_path = collect_media_lookup(mp, tl)
    mpi = by_path[file_path]
  end
  if not mpi then
    if prev_folder then pcall(function() mp:SetCurrentFolder(prev_folder) end) end
    error("Failed to import BGM WAV into MediaPool: " .. file_path)
  end

  local offset_sec = math.max(0.0, safe_num(payload.offsetSec, 0.0))
  local rec_frame = tl_start_frame + math.floor(offset_sec * tl_fps + 0.5)
  local end_frame = _get_audio_clip_end_frame(mpi, payload, tl_fps)

  -- Hard-clamp BGM clip so it NEVER extends past the last video clip on Track V1
  local v_items = tl:GetItemListInTrack("video", 1) or {}
  local max_v1_end = 0
  for _, vit in ipairs(v_items) do
    local ve = safe_num(vit:GetEnd(), 0)
    if ve > max_v1_end then max_v1_end = ve end
  end
  if max_v1_end > rec_frame then
    local max_allowed = math.max(1, math.floor(max_v1_end - rec_frame) - 1)
    if end_frame > max_allowed then
      end_frame = max_allowed
    end
  end

  local clip_info = {
    mediaPoolItem = mpi,
    mediaType = 2,
    trackIndex = track_idx,
    recordFrame = rec_frame,
    startFrame = 0,
    endFrame = end_frame,
  }
  local ok_app, items = pcall(function() return mp:AppendToTimeline({ clip_info }) end)
  local placed = (ok_app and type(items) == "table" and items[1]) and 1 or 0

  -- Optional section transition markers
  local markers_added = 0
  if payload.addMarkers == true and type(payload.markers) == "table" then
    for _, m in ipairs(payload.markers) do
      local frame_off = math.max(0, math.floor(safe_num(m.frame_offset, 0)))
      local color = safe_str(m.color, "Purple")
      local name = safe_str(m.name, "BGM Section")
      local note = safe_str(m.note, "")
      local ok_m, added = pcall(function() return tl:AddMarker(frame_off, color, name, note, 1) end)
      if ok_m and added then
        markers_added = markers_added + 1
      end
    end
  end

  if prev_folder then
    pcall(function() mp:SetCurrentFolder(prev_folder) end)
  end

  if placed == 0 then
    error("AppendToTimeline failed for BGM clip on Track A" .. tostring(track_idx))
  end

  return {
    timeline_name = safe_str(tl:GetName(), ""),
    bin_name = bin_name,
    track_index = track_idx,
    placed_clips = placed,
    removed_previous = removed_prev,
    markers_added = markers_added,
    timeline_start_frame = tl_start_frame,
    timeline_fps = tl_fps,
  }
end

local function handle_apply_voice(payload)
  local _, proj, mp, tl = get_context()
  if not proj or not mp or not tl then
    error("Active project, MediaPool, or timeline unavailable.")
  end

  local file_path = safe_str(payload.filePath, "")
  if #file_path == 0 then error("filePath is required.") end

  local bin_name = safe_str(payload.binName, "SilenceCut_Voice")
  if #bin_name == 0 then bin_name = "SilenceCut_Voice" end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), safe_num(payload.timelineFps, 24.0))
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local track_idx = math.max(2, math.floor(safe_num(payload.trackIndex, 2)))

  local prev_folder = nil
  pcall(function() prev_folder = mp:GetCurrentFolder() end)
  local voice_bin = _find_or_create_bin(mp, bin_name)
  if voice_bin then
    pcall(function() mp:SetCurrentFolder(voice_bin) end)
  end

  local cur_a_tracks = safe_num(tl:GetTrackCount("audio"), 1)
  while cur_a_tracks < track_idx do
    local ok_add, added = pcall(function() return tl:AddTrack("audio", "mono") end)
    if not ok_add or not added then
      pcall(function() return tl:AddTrack("audio") end)
    end
    cur_a_tracks = cur_a_tracks + 1
  end

  local removed_prev = 0
  if payload.replaceExisting == true then
    local existing_items = tl:GetItemListInTrack("audio", track_idx) or {}
    local to_delete = {}
    for _, item in ipairs(existing_items) do
      local ok_n, nm = pcall(function() return item:GetName() end)
      if ok_n and nm and tostring(nm):find("SilenceCut_Voice", 1, true) then
        to_delete[#to_delete + 1] = item
      end
    end
    if #to_delete > 0 then
      local ok_del, deleted = pcall(function() return tl:DeleteClips(to_delete, false) end)
      if ok_del and deleted then
        removed_prev = #to_delete
      end
    end
  end

  local imported = mp:ImportMedia({ file_path }) or {}
  local mpi = imported[1]
  if not mpi then
    local _, by_path = collect_media_lookup(mp, tl)
    mpi = by_path[file_path]
  end
  if not mpi then
    if prev_folder then pcall(function() mp:SetCurrentFolder(prev_folder) end) end
    error("Failed to import enhanced voice WAV into MediaPool: " .. file_path)
  end

  local offset_sec = math.max(0.0, safe_num(payload.offsetSec, 0.0))
  local rec_frame = tl_start_frame + math.floor(offset_sec * tl_fps + 0.5)
  local end_frame = _get_audio_clip_end_frame(mpi, payload, tl_fps)

  local clip_info = {
    mediaPoolItem = mpi,
    mediaType = 2,
    trackIndex = track_idx,
    recordFrame = rec_frame,
    startFrame = 0,
    endFrame = end_frame,
  }
  local ok_app, items = pcall(function() return mp:AppendToTimeline({ clip_info }) end)
  local placed = (ok_app and type(items) == "table" and items[1]) and 1 or 0

  local source_track_idx = math.max(1, math.floor(safe_num(payload.sourceTrackIndex, 1)))
  local muted_source = false
  if placed > 0 and payload.muteOriginalTrack == true and track_idx ~= source_track_idx then
    local ok_m, res_m = pcall(function() return tl:SetTrackEnable("audio", source_track_idx, false) end)
    if ok_m and res_m then
      muted_source = true
    end
  end

  if prev_folder then
    pcall(function() mp:SetCurrentFolder(prev_folder) end)
  end

  if placed == 0 then
    error("AppendToTimeline failed for enhanced voice clip on Track A" .. tostring(track_idx))
  end

  return {
    timeline_name = safe_str(tl:GetName(), ""),
    bin_name = bin_name,
    source_track_index = source_track_idx,
    track_index = track_idx,
    placed_clips = placed,
    removed_previous = removed_prev,
    muted_original_track = muted_source,
    timeline_start_frame = tl_start_frame,
    timeline_fps = tl_fps,
  }
end

local function handle_get_audio_track_snapshot(payload)
  local _, proj, _, tl = get_context()
  if not proj then error("No active Resolve project.") end
  if not tl then error("No active Resolve timeline.") end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local audio_track_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("audio"), 1)))
  local track_idx = math.max(1, math.floor(safe_num(payload.track_index, 1)))
  local a_items = tl:GetItemListInTrack("audio", track_idx) or {}
  local items = json.arr({})

  for idx, it in ipairs(a_items) do
    local mpi = it:GetMediaPoolItem()
    local props = mpi and mpi:GetClipProperty() or {}
    if type(props) ~= "table" then props = {} end
    local media_id = ""
    if mpi then
      local ok_id, mid = pcall(function() return mpi:GetMediaId() end)
      if ok_id and mid ~= nil then media_id = safe_str(mid, "") end
    end
    local clip_fps = safe_num(props["FPS"], tl_fps)
    if clip_fps <= 0 then clip_fps = tl_fps end
    local file_path = safe_str(props["File Path"], "")
    local s_frame = safe_num(it:GetStart(), tl_start_frame)
    local e_frame = safe_num(it:GetEnd(), tl_start_frame)

    items[#items + 1] = {
      clip_index = idx - 1,
      media_pool_item_id = media_id,
      name = safe_str(it:GetName(), "Audio Clip " .. idx),
      file_path = file_path,
      tl_start = (s_frame - tl_start_frame) / tl_fps,
      tl_end = (e_frame - tl_start_frame) / tl_fps,
      src_start_frame = safe_num(it:GetSourceStartFrame(), 0),
      src_end_frame = safe_num(it:GetSourceEndFrame(), 0),
      clip_fps = clip_fps,
    }
  end

  return {
    project_name = safe_str(proj:GetName(), ""),
    timeline_name = safe_str(tl:GetName(), ""),
    timeline_fps = tl_fps,
    timeline_start_frame = tl_start_frame,
    track_index = track_idx,
    audio_track_count = audio_track_count,
    items = items,
  }
end

local function dispatch_command(cmd)
  local action = cmd.action
  local payload = cmd.payload or {}
  if action == "get_timeline_snapshot" then
    return handle_get_timeline_snapshot()
  elseif action == "get_audio_track_snapshot" then
    return handle_get_audio_track_snapshot(payload)
  elseif action == "create_cut_timeline" then
    return handle_create_cut_timeline(payload)
  elseif action == "insert_captions" then
    return handle_insert_captions(payload)
  elseif action == "apply_sfx" then
    return handle_apply_sfx(payload)
  elseif action == "apply_bgm" then
    return handle_apply_bgm(payload)
  elseif action == "apply_voice" then
    return handle_apply_voice(payload)
  else
    error("Unsupported bridge action: " .. tostring(action))
  end
end

-- ---------------------------------------------------------------------------
-- Register & single-instance non-blocking polling worker
-- ---------------------------------------------------------------------------
local instance_seq = safe_num(app:GetData("SilenceCut.Seq"), 0) + 1
app:SetData("SilenceCut.Seq", instance_seq)
local instance_id = tostring(instance_seq)
app:SetData("SilenceCut.InstanceId", instance_id)
app:SetData("SilenceCut.Stop", false)
app:SetData("SilenceCut.Error", "")

local _, reg_proj, _, reg_tl = get_context()
local reg_payload = {
  product = safe_str(r.GetProductName and r:GetProductName(), "DaVinci Resolve"),
  version = safe_str(r.GetVersionString and r:GetVersionString(), "21.2.0"),
  project_name = reg_proj and safe_str(reg_proj:GetName(), "") or "",
  timeline_name = reg_tl and safe_str(reg_tl:GetName(), "") or "",
  timeline_fps = reg_tl and safe_num(reg_tl:GetSetting("timelineFrameRate"), 24.0) or 24.0,
}

local reg_status, reg_raw = http_request("POST", "/bridge/register", reg_payload)
local tu_ok, tu_val = pcall(function() return bridge_tool:GetInput("Response", app.TIME_UNDEFINED) end)
local t0_ok, t0_val = pcall(function() return bridge_tool:GetInput("Response", 0) end)
http_request("POST", "/bridge/debug", {
  event = "registered",
  instance_id = instance_id,
  reg_status = reg_status,
  reg_raw = reg_raw,
  tu_raw = tu_ok and safe_str(tu_val, "") or "err",
  t0_raw = t0_ok and safe_str(t0_val, "") or "err",
})
if reg_status == 200 then
  print("[SilenceCut] Connected to http://127.0.0.1:" .. HOST_PORT .. " (" .. reg_payload.version .. ")")
else
  print("[SilenceCut] Waiting for backend at http://127.0.0.1:" .. HOST_PORT .. " (status=" .. tostring(reg_status) .. ")")
end

local failures = 0
while true do
  if app:GetData("SilenceCut.InstanceId") ~= instance_id then break end
  if app:GetData("SilenceCut.Stop") == true then break end

  local status, body = http_request("GET", "/bridge/next-command?timeout=0", nil)
  if status == 200 then
    failures = 0
    local ok_dec, cmd = pcall(json.decode, body)
    if not ok_dec then
      http_request("POST", "/bridge/debug", { event = "decode_err", err = tostring(cmd), body = tostring(body):sub(1, 200) })
    elseif type(cmd) == "table" and cmd.action and cmd.action ~= "noop" and cmd.command_id then
      http_request("POST", "/bridge/debug", { event = "dispatch", action = cmd.action, command_id = cmd.command_id })
      local ok_run, result_or_err = pcall(dispatch_command, cmd)
      if ok_run then
        http_request("POST", "/bridge/result", {
          command_id = cmd.command_id,
          ok = true,
          data = result_or_err,
        })
      else
        http_request("POST", "/bridge/result", {
          command_id = cmd.command_id,
          ok = false,
          error = tostring(result_or_err),
        })
      end
    end
  else
    failures = failures + 1
    if failures >= MAX_CONN_FAILURES then
      print("[SilenceCut] Backend offline; stopping bridge worker.")
      break
    end
  end

  wait_sec(POLL_WAIT_SEC)
end

pcall(function() hidden_comp:Close() end)
print("[SilenceCut] Bridge worker exited cleanly.")
