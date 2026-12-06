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

local function handle_get_timeline_snapshot(payload)
  local _, proj, _, tl = get_context()
  if not proj then error("No active Resolve project.") end
  if not tl then error("No active Resolve timeline.") end

  local p = type(payload) == "table" and payload or {}
  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local video_track_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("video"), 1)))
  local track_idx = math.max(1, math.floor(safe_num(p.track_index, 1)))
  local v_items = tl:GetItemListInTrack("video", track_idx) or {}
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
    local src_sf = safe_num(it:GetSourceStartFrame(), 0)
    local src_ef = safe_num(it:GetSourceEndFrame(), 0)

    items[#items + 1] = {
      clip_index = idx - 1,
      media_pool_item_id = media_id,
      name = safe_str(it:GetName(), "Clip " .. idx),
      file_path = file_path,
      tl_start = (s_frame - tl_start_frame) / tl_fps,
      tl_end = (e_frame - tl_start_frame) / tl_fps,
      src_start_frame = src_sf,
      src_end_frame = src_ef,
      clip_fps = clip_fps,
    }
  end

  return {
    project_name = safe_str(proj:GetName(), ""),
    timeline_name = safe_str(tl:GetName(), ""),
    timeline_fps = tl_fps,
    timeline_start_frame = tl_start_frame,
    track_index = track_idx,
    video_track_count = video_track_count,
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

local function _timecode_to_frames(tc, fps)
  if type(tc) ~= "string" then return nil end
  local h, m, s, f = tc:match("(%d+):(%d+):(%d+)[:;](%d+)")
  if not h then return nil end
  local r_fps = math.max(1, math.floor(tonumber(fps) + 0.5))
  return ((tonumber(h) * 3600) + (tonumber(m) * 60) + tonumber(s)) * r_fps + tonumber(f)
end

local function handle_get_playhead_info()
  local _, proj, _, tl = get_context()
  if not proj then error("No active Resolve project.") end
  if not tl then error("No active Resolve timeline.") end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local tc = safe_str(tl:GetCurrentTimecode(), "01:00:00:00")
  local cur_frame = _timecode_to_frames(tc, tl_fps) or tl_start_frame
  local offset_frames = math.max(0, cur_frame - tl_start_frame)
  local playhead_sec = offset_frames / tl_fps

  return {
    timeline_name = safe_str(tl:GetName(), ""),
    timeline_fps = tl_fps,
    timeline_start_frame = tl_start_frame,
    timecode = tc,
    playhead_frame = cur_frame,
    playhead_sec = playhead_sec,
    video_track_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("video"), 1))),
    audio_track_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("audio"), 1))),
  }
end

local function handle_apply_markings(payload)
  local _, proj, mp, tl = get_context()
  if not proj or not mp or not tl then
    error("Active project, MediaPool, or timeline unavailable.")
  end

  local file_path = safe_str(payload.filePath, "")
  if #file_path == 0 then error("filePath is required.") end

  local bin_name = safe_str(payload.binName, "SilenceCut_Markings")
  if #bin_name == 0 then bin_name = "SilenceCut_Markings" end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), safe_num(payload.timelineFps, 24.0))
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local v_track_idx = math.max(1, math.floor(safe_num(payload.videoTrackIndex, 3)))
  local a_track_idx = math.max(1, math.floor(safe_num(payload.audioTrackIndex, 3)))
  local has_audio = (payload.hasAudio ~= false)

  local prev_folder = nil
  pcall(function() prev_folder = mp:GetCurrentFolder() end)
  local mark_bin = _find_or_create_bin(mp, bin_name)
  if mark_bin then
    pcall(function() mp:SetCurrentFolder(mark_bin) end)
  end

  local cur_v_tracks = safe_num(tl:GetTrackCount("video"), 1)
  while cur_v_tracks < v_track_idx do
    pcall(function() tl:AddTrack("video") end)
    cur_v_tracks = cur_v_tracks + 1
  end

  if has_audio then
    local cur_a_tracks = safe_num(tl:GetTrackCount("audio"), 1)
    while cur_a_tracks < a_track_idx do
      local ok_add, added = pcall(function() return tl:AddTrack("audio", "stereo") end)
      if not ok_add or not added then
        pcall(function() return tl:AddTrack("audio") end)
      end
      cur_a_tracks = cur_a_tracks + 1
    end
  end

  local _, by_path = collect_media_lookup(mp, tl)
  local mpi = by_path[file_path]
  if not mpi then
    local imported = mp:ImportMedia({ file_path }) or {}
    mpi = imported[1]
  end
  if not mpi then
    if prev_folder then pcall(function() mp:SetCurrentFolder(prev_folder) end) end
    error("Failed to import marking .mov into MediaPool: " .. file_path)
  end

  local clip_frames = 0
  local ok_props, props = pcall(function() return mpi:GetClipProperty() end)
  if ok_props and type(props) == "table" then
    clip_frames = safe_num(props["Frames"], 0)
  end
  if clip_frames <= 0 then
    clip_frames = math.max(2, math.floor(safe_num(payload.durationSec, 3.0) * 60.0 + 0.5))
  end
  local end_frame = math.max(1, math.floor(clip_frames) - 1)

  -- Determine target placement offsets (playhead by default if placements is empty)
  local placements = payload.placements or {}
  if #placements == 0 then
    local offset_sec = 0.0
    if payload.usePlayhead ~= false then
      local tc = safe_str(tl:GetCurrentTimecode(), "")
      local cur_frame = _timecode_to_frames(tc, tl_fps)
      if cur_frame and cur_frame >= tl_start_frame then
        offset_sec = (cur_frame - tl_start_frame) / tl_fps
      end
    end
    placements = { { offsetSec = offset_sec, label = "Playhead Marking" } }
  end

  local placed = 0
  local linked_mode = false

  for _, pl in ipairs(placements) do
    local offset_sec = math.max(0.0, safe_num(pl.offsetSec, 0.0))
    local rec_frame = tl_start_frame + math.floor(offset_sec * tl_fps + 0.5)

    -- Primary path: omit mediaType when audio is present so Resolve inserts Video + Audio natively linked!
    local inserted = false
    if has_audio then
      local linked_info = {
        mediaPoolItem = mpi,
        trackIndex = v_track_idx,
        recordFrame = rec_frame,
        startFrame = 0,
        endFrame = end_frame,
      }
      local ok_l, items_l = pcall(function() return mp:AppendToTimeline({ linked_info }) end)
      if ok_l and type(items_l) == "table" and items_l[1] then
        placed = placed + 1
        linked_mode = true
        inserted = true
      end
    end

    -- Fallback (or video-only mode): place video on V-track and synced audio on A-track at exact recordFrame
    if not inserted then
      local v_info = {
        mediaPoolItem = mpi,
        mediaType = 1,
        trackIndex = v_track_idx,
        recordFrame = rec_frame,
        startFrame = 0,
        endFrame = end_frame,
      }
      local ok_v, items_v = pcall(function() return mp:AppendToTimeline({ v_info }) end)
      if ok_v and type(items_v) == "table" and items_v[1] then
        placed = placed + 1
        if has_audio then
          local a_info = {
            mediaPoolItem = mpi,
            mediaType = 2,
            trackIndex = a_track_idx,
            recordFrame = rec_frame,
            startFrame = 0,
            endFrame = end_frame,
          }
          pcall(function() return mp:AppendToTimeline({ a_info }) end)
        end
      end
    end
    wait_sec(0.01)
  end

  if prev_folder then
    pcall(function() mp:SetCurrentFolder(prev_folder) end)
  end

  if placed == 0 then
    error("AppendToTimeline failed for marking clip on Track V" .. tostring(v_track_idx))
  end

  return {
    timeline_name = safe_str(tl:GetName(), ""),
    bin_name = bin_name,
    video_track_index = v_track_idx,
    audio_track_index = a_track_idx,
    requested_placements = #placements,
    placed_clips = placed,
    natively_linked = linked_mode,
    timeline_start_frame = tl_start_frame,
    timeline_fps = tl_fps,
  }
end

local function handle_apply_broll(payload)
  local _, proj, mp, tl = get_context()
  if not proj or not mp or not tl then
    error("Active project, MediaPool, or timeline unavailable.")
  end

  local clips = payload.clips or {}
  if #clips == 0 then error("clips is empty.") end

  local bin_name = safe_str(payload.binName, "SilenceCut_BRoll")
  if #bin_name == 0 then bin_name = "SilenceCut_BRoll" end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), safe_num(payload.timelineFps, 24.0))
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local v_track_idx = math.max(2, math.floor(safe_num(payload.videoTrackIndex, 2)))
  local a_track_idx = math.max(2, math.floor(safe_num(payload.audioTrackIndex, 5)))
  local include_audio = (payload.includeAudio == true)
  local add_markers = (payload.addMarkers == true)

  local prev_folder = nil
  pcall(function() prev_folder = mp:GetCurrentFolder() end)
  local broll_bin = _find_or_create_bin(mp, bin_name)
  if broll_bin then
    pcall(function() mp:SetCurrentFolder(broll_bin) end)
  end

  -- Ensure target video track exists
  local cur_v_tracks = safe_num(tl:GetTrackCount("video"), 1)
  while cur_v_tracks < v_track_idx do
    pcall(function() tl:AddTrack("video") end)
    cur_v_tracks = cur_v_tracks + 1
  end

  -- Ensure target audio track exists if any clip will place SFX audio
  if include_audio then
    local cur_a_tracks = safe_num(tl:GetTrackCount("audio"), 1)
    while cur_a_tracks < a_track_idx do
      local ok_add, added = pcall(function() return tl:AddTrack("audio", "stereo") end)
      if not ok_add or not added then
        pcall(function() return tl:AddTrack("audio") end)
      end
      cur_a_tracks = cur_a_tracks + 1
    end
  end

  -- Optionally clear existing clips on the target B-roll video track
  local removed_prev = 0
  if payload.replaceExisting == true then
    local existing_v = tl:GetItemListInTrack("video", v_track_idx) or {}
    if #existing_v > 0 then
      local ok_del, deleted = pcall(function() return tl:DeleteClips(existing_v, false) end)
      if ok_del and deleted then
        removed_prev = #existing_v
      end
    end
  end

  local _, by_path = collect_media_lookup(mp, tl)
  local placed_video = 0
  local placed_audio = 0
  local markers_added = 0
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
      local clip_frames = 0
      local clip_fps = safe_num(clip.sourceFps, tl_fps)
      local ok_props, props = pcall(function() return mpi:GetClipProperty() end)
      if ok_props and type(props) == "table" then
        clip_frames = safe_num(props["Frames"], 0)
        local p_fps = safe_num(props["FPS"], 0)
        if p_fps > 0 then clip_fps = p_fps end
      end
      if clip_frames <= 0 then
        local src_dur = safe_num(clip.sourceDurationSec, safe_num(clip.targetDurationSec, 5.0))
        clip_frames = math.max(2, math.floor(src_dur * clip_fps + 0.5))
      end

      local end_frame = math.max(1, math.floor(clip_frames) - 1)
      if clip.targetDurationSec ~= nil then
        local target_dur = safe_num(clip.targetDurationSec, 0)
        if target_dur > 0 then
          local desired_end = math.max(1, math.floor(target_dur * clip_fps + 0.5) - 1)
          if desired_end < end_frame then
            end_frame = desired_end
          end
        end
      end

      local offset_sec = math.max(0.0, safe_num(clip.offsetSec, 0.0))
      local rec_frame = tl_start_frame + math.floor(offset_sec * tl_fps + 0.5)

      -- Explicitly place video on V-track (mediaType=1) so A1 voiceover is NEVER overwritten
      local v_info = {
        mediaPoolItem = mpi,
        mediaType = 1,
        trackIndex = v_track_idx,
        recordFrame = rec_frame,
        startFrame = 0,
        endFrame = end_frame,
      }
      local ok_v, items_v = pcall(function() return mp:AppendToTimeline({ v_info }) end)
      if ok_v and type(items_v) == "table" and items_v[1] then
        placed_video = placed_video + 1

        -- Optionally place synchronized Google Flow SFX on dedicated audio track (mediaType=2)
        if include_audio and clip.hasAudio ~= false then
          local a_info = {
            mediaPoolItem = mpi,
            mediaType = 2,
            trackIndex = a_track_idx,
            recordFrame = rec_frame,
            startFrame = 0,
            endFrame = end_frame,
          }
          local ok_a, items_a = pcall(function() return mp:AppendToTimeline({ a_info }) end)
          if ok_a and type(items_a) == "table" and items_a[1] then
            placed_audio = placed_audio + 1
          end
        end

        -- Optional timeline marker for quick navigation in Resolve
        if add_markers then
          local frame_off = math.max(0, rec_frame - tl_start_frame)
          local m_name = "B-Roll: " .. safe_str(clip.title, "Clip")
          local m_note = safe_str(clip.style, "")
          if #safe_str(clip.spokenCue, "") > 0 then
            m_note = (#m_note > 0) and (m_note .. " | " .. safe_str(clip.spokenCue, "")) or safe_str(clip.spokenCue, "")
          end
          local ok_m, added_m = pcall(function() return tl:AddMarker(frame_off, "Cyan", m_name, m_note, 1) end)
          if ok_m and added_m then
            markers_added = markers_added + 1
          end
        end
      else
        failed = failed + 1
        http_request("POST", "/bridge/debug", {
          event = "apply_broll_append_failed",
          file = file_path,
          track_idx = v_track_idx,
          rec_frame = rec_frame,
          end_frame = end_frame,
        })
      end
    else
      missing = missing + 1
    end
    wait_sec(0.01)
  end

  if prev_folder then
    pcall(function() mp:SetCurrentFolder(prev_folder) end)
  end

  if placed_video == 0 then
    error("AppendToTimeline failed for all B-roll clips on Track V" .. tostring(v_track_idx))
  end

  return {
    timeline_name = safe_str(tl:GetName(), ""),
    bin_name = bin_name,
    video_track_index = v_track_idx,
    audio_track_index = include_audio and a_track_idx or nil,
    requested_clips = #clips,
    placed_clips = placed_video,
    placed_audio_clips = placed_audio,
    markers_added = markers_added,
    removed_previous = removed_prev,
    missing_files = missing,
    failed_clips = failed,
    timeline_start_frame = tl_start_frame,
    timeline_fps = tl_fps,
  }
end

local function handle_apply_audio_fx(payload)
  local _, proj, mp, tl = get_context()
  if not proj or not mp or not tl then
    error("Active project, MediaPool, or timeline unavailable.")
  end

  local clips = payload.clips or {}
  if #clips == 0 then error("clips is empty.") end

  local bin_name = safe_str(payload.binName, "SilenceCut_AudioFX")
  if #bin_name == 0 then bin_name = "SilenceCut_AudioFX" end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), safe_num(payload.timelineFps, 24.0))
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local track_idx = math.max(2, math.floor(safe_num(payload.trackIndex, 6)))
  local source_track_idx = math.max(1, math.floor(safe_num(payload.sourceTrackIndex, 1)))

  local prev_folder = nil
  pcall(function() prev_folder = mp:GetCurrentFolder() end)
  local fx_bin = _find_or_create_bin(mp, bin_name)
  if fx_bin then
    pcall(function() mp:SetCurrentFolder(fx_bin) end)
  end

  local cur_a_tracks = safe_num(tl:GetTrackCount("audio"), 1)
  while cur_a_tracks < track_idx do
    local ok_add, added = pcall(function() return tl:AddTrack("audio", "stereo") end)
    if not ok_add or not added then
      pcall(function() return tl:AddTrack("audio") end)
    end
    cur_a_tracks = cur_a_tracks + 1
  end

  local removed_prev = 0
  if payload.replaceExisting == true then
    local existing = tl:GetItemListInTrack("audio", track_idx) or {}
    local to_delete = {}
    for _, item in ipairs(existing) do
      local ok_n, nm = pcall(function() return item:GetName() end)
      if ok_n and nm and tostring(nm):find("SilenceCut_AudioFX", 1, true) then
        to_delete[#to_delete + 1] = item
      end
    end
    if #to_delete > 0 then
      local ok_del, deleted = pcall(function() return tl:DeleteClips(to_delete, false) end)
      if ok_del and deleted then removed_prev = #to_delete end
    end
  end

  local placed = 0
  local failed = 0
  for _, clip in ipairs(clips) do
    local file_path = safe_str(clip.filePath, "")
    local imported = (#file_path > 0) and (mp:ImportMedia({ file_path }) or {}) or {}
    local mpi = imported[1]
    if not mpi and #file_path > 0 then
      local _, by_path = collect_media_lookup(mp, tl)
      mpi = by_path[file_path]
    end
    if mpi then
      local offset_sec = math.max(0.0, safe_num(clip.offsetSec, 0.0))
      local rec_frame = tl_start_frame + math.floor(offset_sec * tl_fps + 0.5)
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
      end
    else
      failed = failed + 1
    end
    wait_sec(0.005)
  end

  local muted_clips = 0
  if placed > 0 and payload.muteOriginalClips == true and type(payload.muteClipIndices) == "table" and track_idx ~= source_track_idx then
    local src_items = tl:GetItemListInTrack("audio", source_track_idx) or {}
    for _, c_idx in ipairs(payload.muteClipIndices) do
      local lua_idx = math.floor(safe_num(c_idx, -1)) + 1
      local src_it = src_items[lua_idx]
      if src_it then
        local ok_dis, res_dis = pcall(function() return src_it:SetClipEnabled(false) end)
        if ok_dis and res_dis then muted_clips = muted_clips + 1 end
      end
    end
  end

  if prev_folder then pcall(function() mp:SetCurrentFolder(prev_folder) end) end
  if placed == 0 then
    error("AppendToTimeline failed for Audio FX clips on Track A" .. tostring(track_idx))
  end

  return {
    timeline_name = safe_str(tl:GetName(), ""),
    bin_name = bin_name,
    track_index = track_idx,
    requested_clips = #clips,
    placed_clips = placed,
    failed_clips = failed,
    removed_previous = removed_prev,
    muted_original_clips = muted_clips,
  }
end

local function handle_apply_native_transitions(payload)
  local _, proj, _, tl = get_context()
  if not proj or not tl then
    error("Active project or timeline unavailable.")
  end

  local cuts = payload.cuts or {}
  if #cuts == 0 then error("cuts is empty.") end

  local v_track_idx = math.max(1, math.floor(safe_num(payload.videoTrackIndex, 1)))
  local trans_type = safe_str(payload.transitionType, "Cross Dissolve")
  local trans_cat = safe_str(payload.transitionCategory, "simple")
  local dur_frames = math.max(2, math.floor(safe_num(payload.durationFrames, 12)))
  local alignment = safe_str(payload.alignment, "center")

  local v_items = tl:GetItemListInTrack("video", v_track_idx) or {}
  local applied = 0
  local skipped = 0

  for _, c in ipairs(cuts) do
    local left_idx = math.floor(safe_num(c.leftClipIndex, -1)) + 1
    local item = v_items[left_idx]
    if item then
      local opts = {
        type = trans_type,
        category = trans_cat,
        position = "end",
        alignment = alignment,
        duration = dur_frames,
      }
      local ok_tr, res_tr = pcall(function() return item:AddTransition(opts) end)
      if ok_tr and res_tr then
        applied = applied + 1
      else
        skipped = skipped + 1
      end
    else
      skipped = skipped + 1
    end
    wait_sec(0.005)
  end

  return {
    timeline_name = safe_str(tl:GetName(), ""),
    video_track_index = v_track_idx,
    transition_type = trans_type,
    requested_cuts = #cuts,
    applied_transitions = applied,
    skipped_cuts = skipped,
  }
end

local function handle_apply_overlay_transitions(payload)
  local _, proj, mp, tl = get_context()
  if not proj or not mp or not tl then
    error("Active project, MediaPool, or timeline unavailable.")
  end

  local file_path = safe_str(payload.filePath, "")
  if #file_path == 0 then error("filePath is required.") end

  local bin_name = safe_str(payload.binName, "SilenceCut_Transitions")
  if #bin_name == 0 then bin_name = "SilenceCut_Transitions" end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), safe_num(payload.timelineFps, 24.0))
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local v_track_idx = math.max(2, math.floor(safe_num(payload.videoTrackIndex, 4)))
  local a_track_idx = math.max(2, math.floor(safe_num(payload.audioTrackIndex, 3)))
  local has_audio = (payload.hasAudio ~= false)

  local prev_folder = nil
  pcall(function() prev_folder = mp:GetCurrentFolder() end)
  local trans_bin = _find_or_create_bin(mp, bin_name)
  if trans_bin then pcall(function() mp:SetCurrentFolder(trans_bin) end) end

  local cur_v_tracks = safe_num(tl:GetTrackCount("video"), 1)
  while cur_v_tracks < v_track_idx do
    pcall(function() tl:AddTrack("video") end)
    cur_v_tracks = cur_v_tracks + 1
  end

  if has_audio then
    local cur_a_tracks = safe_num(tl:GetTrackCount("audio"), 1)
    while cur_a_tracks < a_track_idx do
      local ok_add, added = pcall(function() return tl:AddTrack("audio", "stereo") end)
      if not ok_add or not added then pcall(function() return tl:AddTrack("audio") end) end
      cur_a_tracks = cur_a_tracks + 1
    end
  end

  local _, by_path = collect_media_lookup(mp, tl)
  local mpi = by_path[file_path]
  if not mpi then
    local imported = mp:ImportMedia({ file_path }) or {}
    mpi = imported[1]
  end
  if not mpi then
    if prev_folder then pcall(function() mp:SetCurrentFolder(prev_folder) end) end
    error("Failed to import transition overlay .mov into MediaPool: " .. file_path)
  end

  local clip_frames = 0
  local ok_props, props = pcall(function() return mpi:GetClipProperty() end)
  if ok_props and type(props) == "table" then
    clip_frames = safe_num(props["Frames"], 0)
  end
  local dur_sec = safe_num(payload.durationSec, 0.45)
  if clip_frames <= 0 then
    clip_frames = math.max(4, math.floor(dur_sec * 30.0 + 0.5))
  end
  local end_frame = math.max(1, math.floor(clip_frames) - 1)
  local half_tl_frames = math.floor((dur_sec * 0.5) * tl_fps + 0.5)

  local placements = payload.placements or {}
  if #placements == 0 then
    local cut_sec = 0.0
    if payload.usePlayhead ~= false then
      local tc = safe_str(tl:GetCurrentTimecode(), "")
      local cur_frame = _timecode_to_frames(tc, tl_fps)
      if cur_frame and cur_frame >= tl_start_frame then
        cut_sec = (cur_frame - tl_start_frame) / tl_fps
      end
    end
    placements = { { cutTimeSec = cut_sec, label = "Playhead Transition" } }
  end

  local placed = 0
  for _, pl in ipairs(placements) do
    local cut_sec = math.max(0.0, safe_num(pl.cutTimeSec, 0.0))
    local cut_frame = tl_start_frame + math.floor(cut_sec * tl_fps + 0.5)
    local rec_frame = math.max(tl_start_frame, cut_frame - half_tl_frames)

    local v_info = {
      mediaPoolItem = mpi,
      mediaType = 1,
      trackIndex = v_track_idx,
      recordFrame = rec_frame,
      startFrame = 0,
      endFrame = end_frame,
    }
    local ok_v, items_v = pcall(function() return mp:AppendToTimeline({ v_info }) end)
    if ok_v and type(items_v) == "table" and items_v[1] then
      placed = placed + 1
      if has_audio then
        local a_info = {
          mediaPoolItem = mpi,
          mediaType = 2,
          trackIndex = a_track_idx,
          recordFrame = rec_frame,
          startFrame = 0,
          endFrame = end_frame,
        }
        pcall(function() return mp:AppendToTimeline({ a_info }) end)
      end
    end
    wait_sec(0.01)
  end

  if prev_folder then pcall(function() mp:SetCurrentFolder(prev_folder) end) end
  if placed == 0 then
    error("AppendToTimeline failed for overlay transitions on Track V" .. tostring(v_track_idx))
  end

  return {
    timeline_name = safe_str(tl:GetName(), ""),
    bin_name = bin_name,
    video_track_index = v_track_idx,
    audio_track_index = has_audio and a_track_idx or nil,
    requested_cuts = #placements,
    placed_transitions = placed,
  }
end

local function handle_get_facecam_context(payload)
  local _, proj, _, tl = get_context()
  if not proj then error("No active Resolve project.") end
  if not tl then error("No active Resolve timeline.") end

  local p = type(payload) == "table" and payload or {}
  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local video_track_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("video"), 1)))
  local track_idx = math.max(1, math.floor(safe_num(p.track_index, 1)))

  local has_mark = false
  local mark_in_sec = nil
  local mark_out_sec = nil
  local in_abs = nil
  local out_abs = nil

  local ok_io, marks = pcall(function() return tl:GetMarkInOut() end)
  if ok_io and type(marks) == "table" then
    local vm = marks["video"]
    if type(vm) == "table" and vm["in"] ~= nil and vm["out"] ~= nil then
      local vin = safe_num(vm["in"], -1)
      local vout = safe_num(vm["out"], -1)
      if vin >= 0 and vout > vin then
        has_mark = true
        mark_in_sec = vin / tl_fps
        mark_out_sec = vout / tl_fps
        in_abs = tl_start_frame + vin
        out_abs = tl_start_frame + vout
      end
    end
  end

  local v_items = tl:GetItemListInTrack("video", track_idx) or {}
  local items = json.arr({})

  for idx, it in ipairs(v_items) do
    local mpi = it:GetMediaPoolItem()
    local props = mpi and mpi:GetClipProperty() or {}
    if type(props) ~= "table" then props = {} end
    local clip_fps = safe_num(props["FPS"], tl_fps)
    if clip_fps <= 0 then clip_fps = tl_fps end
    local file_path = safe_str(props["File Path"], "")
    local s_frame = safe_num(it:GetStart(), tl_start_frame)
    local e_frame = safe_num(it:GetEnd(), tl_start_frame)
    local in_range = true
    if has_mark and in_abs and out_abs then
      in_range = (e_frame > in_abs) and (s_frame < out_abs)
    end

    items[#items + 1] = {
      clip_index = idx - 1,
      name = safe_str(it:GetName(), "Clip " .. idx),
      file_path = file_path,
      tl_start = (s_frame - tl_start_frame) / tl_fps,
      tl_end = (e_frame - tl_start_frame) / tl_fps,
      src_start_frame = safe_num(it:GetSourceStartFrame(), 0),
      src_end_frame = safe_num(it:GetSourceEndFrame(), 0),
      clip_fps = clip_fps,
      in_marked_range = in_range,
    }
  end

  return {
    project_name = safe_str(proj:GetName(), ""),
    timeline_name = safe_str(tl:GetName(), ""),
    timeline_fps = tl_fps,
    timeline_start_frame = tl_start_frame,
    track_index = track_idx,
    video_track_count = video_track_count,
    has_mark_in_out = has_mark,
    mark_in_sec = mark_in_sec,
    mark_out_sec = mark_out_sec,
    items = items,
  }
end

local function handle_apply_facecam_color_grade(payload)
  local _, proj, _, tl = get_context()
  if not proj or not tl then
    error("Active project or timeline unavailable.")
  end

  local track_idx = math.max(1, math.floor(safe_num(payload.trackIndex, 1)))
  local drx_path = safe_str(payload.drxPath, "")
  local cdl = type(payload.cdl) == "table" and payload.cdl or nil
  local grade_ver = safe_str(payload.gradeVersionName, "SilenceCut_Facecam")
  local clip_indices = type(payload.clipIndices) == "table" and payload.clipIndices or {}

  local v_items = tl:GetItemListInTrack("video", track_idx) or {}
  if #v_items == 0 then
    error("No video clips found on Track V" .. tostring(track_idx))
  end

  -- Build target index lookup (default to all clips on track if empty)
  local target_set = {}
  if #clip_indices > 0 then
    for _, c_idx in ipairs(clip_indices) do
      target_set[math.floor(safe_num(c_idx, -1)) + 1] = true
    end
  else
    for idx = 1, #v_items do target_set[idx] = true end
  end

  local applied = 0
  local drx_applied = 0
  local cdl_applied = 0
  local versions_created = 0

  for idx, item in ipairs(v_items) do
    if target_set[idx] then
      -- Non-destructive version creation/selection
      if #grade_ver > 0 then
        local ok_lv, loaded = pcall(function() return item:LoadVersionByName(grade_ver, 0) end)
        if not (ok_lv and loaded == true) then
          local ok_av, added = pcall(function() return item:AddVersion(grade_ver, 0) end)
          if ok_av and added == true then
            versions_created = versions_created + 1
          end
        end
      end

      local did_any = false
      if #drx_path > 0 and bmd and bmd.fileexists and bmd.fileexists(drx_path) then
        local ok_g, graph = pcall(function() return item:GetNodeGraph() end)
        if ok_g and graph then
          local ok_drx, res_drx = pcall(function() return graph:ApplyGradeFromDRX(drx_path, 0) end)
          if ok_drx and res_drx == true then
            drx_applied = drx_applied + 1
            did_any = true
          end
        end
      end

      if cdl then
        local ok_cdl, res_cdl = pcall(function() return item:SetCDL(cdl) end)
        if ok_cdl and res_cdl == true then
          cdl_applied = cdl_applied + 1
          did_any = true
        end
      end

      if did_any then applied = applied + 1 end
      wait_sec(0.01)
    end
  end

  return {
    timeline_name = safe_str(tl:GetName(), ""),
    track_index = track_idx,
    applied_clips = applied,
    drx_applied = drx_applied,
    cdl_applied = cdl_applied,
    versions_created = versions_created,
    grade_version = grade_ver,
  }
end

local function handle_apply_facecam_video_overlay(payload)
  local _, proj, mp, tl = get_context()
  if not proj or not mp or not tl then
    error("Active project, MediaPool, or timeline unavailable.")
  end

  local clips = type(payload.clips) == "table" and payload.clips or {}
  if #clips == 0 and payload.filePath and #tostring(payload.filePath) > 0 then
    clips = {
      {
        filePath = payload.filePath,
        offsetSec = payload.offsetSec,
        durationSec = payload.durationSec,
      },
    }
  end
  if #clips == 0 then error("clips or filePath is required.") end

  local bin_name = safe_str(payload.binName, "SilenceCut_Facecam")
  if #bin_name == 0 then bin_name = "SilenceCut_Facecam" end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), safe_num(payload.timelineFps, 24.0))
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local v_track_idx = math.max(2, math.floor(safe_num(payload.videoTrackIndex, 2)))

  local prev_folder = nil
  pcall(function() prev_folder = mp:GetCurrentFolder() end)
  local fc_bin = _find_or_create_bin(mp, bin_name)
  if fc_bin then pcall(function() mp:SetCurrentFolder(fc_bin) end) end

  local cur_v_tracks = safe_num(tl:GetTrackCount("video"), 1)
  while cur_v_tracks < v_track_idx do
    pcall(function() tl:AddTrack("video") end)
    cur_v_tracks = cur_v_tracks + 1
  end

  local removed_prev = 0
  if payload.replaceExisting == true then
    local existing = tl:GetItemListInTrack("video", v_track_idx) or {}
    local to_delete = {}
    for _, item in ipairs(existing) do
      local ok_n, nm = pcall(function() return item:GetName() end)
      if ok_n and nm and tostring(nm):find("SilenceCut_Facecam", 1, true) then
        to_delete[#to_delete + 1] = item
      end
    end
    if #to_delete > 0 then
      local ok_del, deleted = pcall(function() return tl:DeleteClips(to_delete, false) end)
      if ok_del and deleted then removed_prev = #to_delete end
    end
  end

  local placed = 0
  local failed = 0
  local last_rec_frame = tl_start_frame

  for _, c in ipairs(clips) do
    local file_path = safe_str(c.filePath, "")
    local imported = (#file_path > 0) and (mp:ImportMedia({ file_path }) or {}) or {}
    local mpi = imported[1]
    if not mpi and #file_path > 0 then
      local _, by_path = collect_media_lookup(mp, tl)
      mpi = by_path[file_path]
    end
    if mpi then
      local clip_frames = 0
      local clip_fps = tl_fps
      local ok_props, props = pcall(function() return mpi:GetClipProperty() end)
      if ok_props and type(props) == "table" then
        clip_frames = safe_num(props["Frames"], 0)
        local p_fps = safe_num(props["FPS"], 0)
        if p_fps > 0 then clip_fps = p_fps end
      end
      if clip_frames <= 0 then
        clip_frames = math.max(2, math.floor(safe_num(c.durationSec, 5.0) * clip_fps + 0.5))
      end

      local offset_sec = math.max(0.0, safe_num(c.offsetSec, 0.0))
      local rec_frame = tl_start_frame + math.floor(offset_sec * tl_fps + 0.5)
      local end_frame = math.max(1, math.floor(clip_frames) - 1)
      last_rec_frame = rec_frame

      local v_info = {
        mediaPoolItem = mpi,
        mediaType = 1,
        trackIndex = v_track_idx,
        recordFrame = rec_frame,
        startFrame = 0,
        endFrame = end_frame,
      }
      local ok_v, items_v = pcall(function() return mp:AppendToTimeline({ v_info }) end)
      if ok_v and type(items_v) == "table" and items_v[1] then
        placed = placed + 1
      else
        failed = failed + 1
      end
    else
      failed = failed + 1
    end
    wait_sec(0.01)
  end

  if prev_folder then pcall(function() mp:SetCurrentFolder(prev_folder) end) end
  if placed == 0 then
    error("AppendToTimeline failed for Facecam Mode B overlay on Track V" .. tostring(v_track_idx))
  end

  return {
    timeline_name = safe_str(tl:GetName(), ""),
    bin_name = bin_name,
    video_track_index = v_track_idx,
    requested_clips = #clips,
    placed_clips = placed,
    failed_clips = failed,
    removed_previous = removed_prev,
    record_frame = last_rec_frame,
  }
end

local _MUTATING_ACTIONS = {
  create_cut_timeline = true,
  insert_captions = true,
  apply_sfx = true,
  apply_bgm = true,
  apply_voice = true,
  apply_markings = true,
  apply_broll = true,
  apply_audio_fx = true,
  apply_native_transitions = true,
  apply_overlay_transitions = true,
  apply_facecam_color_grade = true,
  apply_facecam_video_overlay = true,
}

local function _save_current_project()
  local pm, proj = get_context()
  local proj_name = proj and safe_str(proj:GetName(), "") or ""
  local saved = false
  if pm and pm.SaveProject then
    local ok_s, res_s = pcall(function() return pm:SaveProject() end)
    saved = (ok_s and res_s == true)
  end
  return saved, proj_name
end

local function _run_action(action, payload)
  if action == "get_timeline_snapshot" then
    return handle_get_timeline_snapshot(payload)
  elseif action == "get_audio_track_snapshot" then
    return handle_get_audio_track_snapshot(payload)
  elseif action == "get_playhead_info" then
    return handle_get_playhead_info()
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
  elseif action == "apply_markings" then
    return handle_apply_markings(payload)
  elseif action == "apply_broll" then
    return handle_apply_broll(payload)
  elseif action == "apply_audio_fx" then
    return handle_apply_audio_fx(payload)
  elseif action == "apply_native_transitions" then
    return handle_apply_native_transitions(payload)
  elseif action == "apply_overlay_transitions" then
    return handle_apply_overlay_transitions(payload)
  elseif action == "get_facecam_context" then
    return handle_get_facecam_context(payload)
  elseif action == "apply_facecam_color_grade" then
    return handle_apply_facecam_color_grade(payload)
  elseif action == "apply_facecam_video_overlay" then
    return handle_apply_facecam_video_overlay(payload)
  else
    error("Unsupported bridge action: " .. tostring(action))
  end
end

local function dispatch_command(cmd)
  local action = cmd.action
  local payload = cmd.payload or {}
  local result = _run_action(action, payload)
  if type(result) == "table" then
    if _MUTATING_ACTIONS[action] then
      local saved, proj_name = _save_current_project()
      result.project_saved = saved
      if not result.project_name or #tostring(result.project_name) == 0 then
        result.project_name = proj_name
      end
    elseif not result.project_name or #tostring(result.project_name) == 0 then
      local _, proj = get_context()
      result.project_name = proj and safe_str(proj:GetName(), "") or ""
    end
  end
  return result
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
