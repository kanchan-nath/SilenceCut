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


-- ---------------------------------------------------------------------------
-- Shared Mark In/Out & Range Filtering Helpers
-- ---------------------------------------------------------------------------
local function _get_mark_in_out_info(tl, tl_fps, tl_start_frame)
  local has_mark = false
  local mark_in_frame = nil
  local mark_out_frame = nil
  local mark_in_sec = nil
  local mark_out_sec = nil
  local mark_dur_sec = nil

  local ok_io, marks = pcall(function() return tl:GetMarkInOut() end)
  if ok_io and type(marks) == "table" then
    local vid_m = marks["video"] or marks["audio"]
    if type(vid_m) == "table" and vid_m["in"] ~= nil and vid_m["out"] ~= nil then
      local mi = safe_num(vid_m["in"], -1)
      local mo = safe_num(vid_m["out"], -1)
      if mi >= 0 and mo > mi then
        has_mark = true
        mark_in_frame = tl_start_frame + mi
        mark_out_frame = tl_start_frame + mo
        mark_in_sec = math.floor((mi / tl_fps) * 10000 + 0.5) / 10000.0
        mark_out_sec = math.floor((mo / tl_fps) * 10000 + 0.5) / 10000.0
        mark_dur_sec = math.floor(((mo - mi) / tl_fps) * 10000 + 0.5) / 10000.0
      end
    end
  end

  return {
    has_mark_in_out = has_mark,
    mark_in_frame = mark_in_frame,
    mark_out_frame = mark_out_frame,
    mark_in_sec = mark_in_sec,
    mark_out_sec = mark_out_sec,
    mark_duration_sec = mark_dur_sec,
  }
end

local function _resolve_range_frames(tl, payload, tl_fps, tl_start_frame)
  local p = type(payload) == "table" and payload or {}
  local use_mark = (p.useMarkInOut == true) or (p.use_mark_in_out == true) or (p.scope == "marked_range")
  if not use_mark then
    return false, nil, nil, nil, nil
  end
  local mi_sec = p.markInSec
  if mi_sec == nil then mi_sec = p.mark_in_sec end
  local mo_sec = p.markOutSec
  if mo_sec == nil then mo_sec = p.mark_out_sec end
  if mi_sec ~= nil and mo_sec ~= nil then
    local mi_num = math.max(0.0, safe_num(mi_sec, 0.0))
    local mo_num = safe_num(mo_sec, 0.0)
    if mo_num > mi_num then
      local rf_in = tl_start_frame + math.floor(mi_num * tl_fps + 0.5)
      local rf_out = tl_start_frame + math.floor(mo_num * tl_fps + 0.5)
      return true, rf_in, rf_out, mi_num, mo_num
    end
  end
  local info = _get_mark_in_out_info(tl, tl_fps, tl_start_frame)
  if info.has_mark_in_out then
    return true, info.mark_in_frame, info.mark_out_frame, info.mark_in_sec, info.mark_out_sec
  end
  return false, nil, nil, nil, nil
end

local function _item_overlaps_frame_range(item, range_start_f, range_end_f)
  if not range_start_f or not range_end_f then return true end
  local sf = safe_num(item:GetStart(), 0)
  local ef = safe_num(item:GetEnd(), 0)
  return (ef > range_start_f) and (sf < range_end_f)
end

local function handle_get_mark_in_out(payload)
  local _, proj, _, tl = get_context()
  if not proj then error("No active Resolve project.") end
  if not tl then error("No active Resolve timeline.") end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local tl_end_frame = safe_num(tl:GetEndFrame(), tl_start_frame)
  local duration_sec = math.max(0.0, (tl_end_frame - tl_start_frame) / tl_fps)
  local mio = _get_mark_in_out_info(tl, tl_fps, tl_start_frame)

  local playhead_sec = 0.0
  local ok_tc, tc = pcall(function() return tl:GetCurrentTimecode() end)
  if ok_tc and type(tc) == "string" then
    local h, m, s, f = tc:match("(%d+):(%d+):(%d+)[:;](%d+)")
    if h then
      local r_fps = math.max(1, math.floor(tl_fps + 0.5))
      local cur_f = ((tonumber(h) * 3600) + (tonumber(m) * 60) + tonumber(s)) * r_fps + tonumber(f)
      playhead_sec = math.max(0.0, (cur_f - tl_start_frame) / tl_fps)
    end
  end

  return {
    project_name = safe_str(proj:GetName(), ""),
    timeline_name = safe_str(tl:GetName(), ""),
    timeline_fps = tl_fps,
    timeline_start_frame = tl_start_frame,
    duration_sec = math.floor(duration_sec * 10000 + 0.5) / 10000.0,
    video_track_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("video"), 1))),
    audio_track_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("audio"), 1))),
    has_mark_in_out = mio.has_mark_in_out,
    mark_in_sec = mio.mark_in_sec,
    mark_out_sec = mio.mark_out_sec,
    mark_duration_sec = mio.mark_duration_sec,
    playhead_sec = math.floor(playhead_sec * 10000 + 0.5) / 10000.0,
  }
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

  local audio_track_count = math.max(0, math.floor(safe_num(tl:GetTrackCount("audio"), 0)))
  local audio_items = json.arr({})
  for a_idx = 1, audio_track_count do
    local a_list = tl:GetItemListInTrack("audio", a_idx) or {}
    for idx, it in ipairs(a_list) do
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
      local src_sf = safe_num(it:GetSourceStartFrame(), 0)
      local src_ef = safe_num(it:GetSourceEndFrame(), 0)

      audio_items[#audio_items + 1] = {
        track_index = a_idx,
        clip_index = idx - 1,
        media_pool_item_id = media_id,
        name = safe_str(it:GetName(), "Audio Clip " .. idx),
        file_path = file_path,
        tl_start = (s_frame - tl_start_frame) / tl_fps,
        tl_end = (e_frame - tl_start_frame) / tl_fps,
        src_start_frame = src_sf,
        src_end_frame = src_ef,
        clip_fps = clip_fps,
      }
    end
  end

  local mio = _get_mark_in_out_info(tl, tl_fps, tl_start_frame)
  return {
    project_name = safe_str(proj:GetName(), ""),
    timeline_name = safe_str(tl:GetName(), ""),
    timeline_fps = tl_fps,
    timeline_start_frame = tl_start_frame,
    track_index = track_idx,
    video_track_count = video_track_count,
    audio_track_count = audio_track_count,
    has_mark_in_out = mio.has_mark_in_out,
    mark_in_sec = mio.mark_in_sec,
    mark_out_sec = mio.mark_out_sec,
    items = items,
    audio_items = audio_items,
  }
end

local function handle_get_full_timeline_inspect(payload)
  local _, proj, mp, tl = get_context()
  if not proj or not tl then
    error("Active project or timeline unavailable.")
  end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local video_track_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("video"), 1)))
  local audio_track_count = math.max(0, math.floor(safe_num(tl:GetTrackCount("audio"), 0)))

  local function collect_track_items(kind, count)
    local out = json.arr({})
    for t_idx = 1, count do
      local list = tl:GetItemListInTrack(kind, t_idx) or {}
      for idx, it in ipairs(list) do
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
        local s_frame = safe_num(it:GetStart(), tl_start_frame)
        local e_frame = safe_num(it:GetEnd(), tl_start_frame)
        out[#out + 1] = {
          track_index = t_idx,
          clip_index = idx - 1,
          media_pool_item_id = media_id,
          name = safe_str(it:GetName(), kind .. " Clip " .. idx),
          file_path = safe_str(props["File Path"], ""),
          tl_start = (s_frame - tl_start_frame) / tl_fps,
          tl_end = (e_frame - tl_start_frame) / tl_fps,
          src_start_frame = safe_num(it:GetSourceStartFrame(), 0),
          src_end_frame = safe_num(it:GetSourceEndFrame(), 0),
          clip_fps = clip_fps,
        }
      end
    end
    return out
  end

  local markers = json.arr({})
  local ok_m, raw_m = pcall(function() return tl:GetMarkers() end)
  if ok_m and type(raw_m) == "table" then
    for frame_id, m in pairs(raw_m) do
      local fnum = tonumber(frame_id) or 0
      markers[#markers + 1] = {
        frame = fnum,
        time_sec = fnum / tl_fps,
        color = safe_str(m.color, ""),
        name = safe_str(m.name, ""),
        note = safe_str(m.note, ""),
        duration_sec = safe_num(m.duration, 1) / tl_fps,
      }
    end
  end

  local timelines = json.arr({})
  local tl_count = tonumber(proj:GetTimelineCount() or 0) or 0
  for i = 1, tl_count do
    local t = proj:GetTimelineByIndex(i)
    if t then timelines[#timelines + 1] = safe_str(t:GetName(), "") end
  end

  return {
    project_name = safe_str(proj:GetName(), ""),
    timeline_name = safe_str(tl:GetName(), ""),
    timeline_fps = tl_fps,
    timeline_start_frame = tl_start_frame,
    video_track_count = video_track_count,
    audio_track_count = audio_track_count,
    video_items = collect_track_items("video", video_track_count),
    audio_items = collect_track_items("audio", audio_track_count),
    markers = markers,
    timelines = timelines,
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

local function handle_duplicate_timeline(payload)
  local _, proj, _, cur_tl = get_context()
  if not proj or not cur_tl then
    error("Active project or timeline unavailable for duplication.")
  end

  local src_name = safe_str(cur_tl:GetName(), "Timeline")
  local suffix_tag = safe_str(payload and payload.suffix, "VS")
  local base_name = safe_str(payload and payload.new_timeline_name, src_name .. "_" .. suffix_tag)
  if #base_name == 0 then
    base_name = src_name .. "_VS"
  end

  -- Check existing timeline names to guarantee a unique non-destructive fork
  local existing = {}
  local tl_count = tonumber(proj:GetTimelineCount() or 0) or 0
  for i = 1, tl_count do
    local t = proj:GetTimelineByIndex(i)
    if t then
      existing[safe_str(t:GetName(), "")] = true
    end
  end

  local target_name = base_name
  local idx = 1
  while existing[target_name] and idx <= 100 do
    target_name = base_name .. "_" .. idx
    idx = idx + 1
  end

  local new_tl = cur_tl:DuplicateTimeline(target_name)
  if not new_tl then
    error("Resolve DuplicateTimeline failed for: " .. tostring(target_name))
  end
  pcall(function() proj:SetCurrentTimeline(new_tl) end)

  return {
    source_timeline = src_name,
    timeline_name = safe_str(new_tl:GetName(), target_name),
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

  local use_range, range_start_f, range_end_f = _resolve_range_frames(tl, payload, tl_fps, tl_start_frame)
  -- Optionally clear previous SilenceCut BGM clips on the target track (scoped to range when active)
  local removed_prev = 0
  if payload.replaceExisting == true then
    local existing_items = tl:GetItemListInTrack("audio", track_idx) or {}
    local to_delete = {}
    for _, item in ipairs(existing_items) do
      local ok_n, nm = pcall(function() return item:GetName() end)
      if ok_n and nm and tostring(nm):find("SilenceCut_BGM", 1, true)
        and (not use_range or _item_overlaps_frame_range(item, range_start_f, range_end_f)) then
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
  if use_range and range_end_f and range_end_f > rec_frame then
    local max_range_frames = math.max(1, math.floor(range_end_f - rec_frame) - 1)
    if end_frame > max_range_frames then
      end_frame = max_range_frames
    end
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

local _append_audio_wav_safe
local _delete_timeline_items_robust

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
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local track_idx = math.max(1, math.floor(safe_num(payload.trackIndex, 1)))
  local source_track_idx = math.max(1, math.floor(safe_num(payload.sourceTrackIndex, track_idx)))
  local in_place_original = (payload.replaceOriginalInPlace == true) or (track_idx == source_track_idx)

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

  -- Unlock target track temporarily if locked, and ensure it is enabled
  local was_locked = false
  local ok_lk, lk_val = pcall(function() return tl:GetIsTrackLocked("audio", track_idx) end)
  if ok_lk and lk_val == true then
    was_locked = true
    pcall(function() tl:SetTrackLock("audio", track_idx, false) end)
  end
  pcall(function() tl:SetTrackEnable("audio", track_idx, true) end)

  local use_range, range_start_f, range_end_f = _resolve_range_frames(tl, payload, tl_fps, tl_start_frame)

  -- Import enhanced WAV first so we never delete original clips if import fails
  local imported = mp:ImportMedia({ file_path }) or {}
  local mpi = imported[1]
  if not mpi then
    local _, by_path = collect_media_lookup(mp, tl)
    mpi = by_path[file_path]
  end
  if not mpi then
    if was_locked then pcall(function() tl:SetTrackLock("audio", track_idx, true) end) end
    if prev_folder then pcall(function() mp:SetCurrentFolder(prev_folder) end) end
    error("Failed to import enhanced voice WAV into MediaPool: " .. file_path)
  end

  local removed_prev = 0
  if in_place_original or payload.replaceExisting == true then
    local existing_items = tl:GetItemListInTrack("audio", track_idx) or {}
    local to_delete = {}
    for _, item in ipairs(existing_items) do
      local overlaps = (not use_range) or _item_overlaps_frame_range(item, range_start_f, range_end_f)
      if in_place_original then
        if overlaps then
          -- CRITICAL: Unlink audio from V1+ video clips BEFORE deleting/overwriting so video stays 100% untouched
          local ok_l, linked = pcall(function() return item:GetLinkedItems() end)
          if ok_l and type(linked) == "table" and #linked > 1 then
            pcall(function() tl:SetClipsLinked(linked, false) end)
          end
          local sf = safe_num(item:GetStart(), 0)
          local ef = safe_num(item:GetEnd(), 0)
          local ok_n, nm = pcall(function() return item:GetName() end)
          local is_prev_sc = ok_n and nm and tostring(nm):find("SilenceCut_Voice", 1, true)
          if (not use_range) or is_prev_sc or (sf >= range_start_f - 1 and ef <= range_end_f + 1) then
            to_delete[#to_delete + 1] = item
          end
        end
      else
        local ok_n, nm = pcall(function() return item:GetName() end)
        if ok_n and nm and tostring(nm):find("SilenceCut_Voice", 1, true) and overlaps then
          to_delete[#to_delete + 1] = item
        end
      end
    end
    if #to_delete > 0 then
      local before_cnt, after_cnt = _delete_timeline_items_robust(tl, track_idx, to_delete)
      removed_prev = math.max(0, before_cnt - after_cnt)
    end
  end

  local offset_sec = math.max(0.0, safe_num(payload.offsetSec, 0.0))
  local rec_frame = tl_start_frame + math.floor(offset_sec * tl_fps + 0.5)
  local placed_item = _append_audio_wav_safe(mp, mpi, track_idx, rec_frame, payload, tl_fps)
  local placed = placed_item and 1 or 0

  local muted_source = false
  if placed > 0 then
    pcall(function() tl:SetTrackEnable("audio", track_idx, true) end)
    if (not in_place_original) and payload.muteOriginalTrack == true and track_idx ~= source_track_idx then
      local ok_m, res_m = pcall(function() return tl:SetTrackEnable("audio", source_track_idx, false) end)
      if ok_m and res_m then
        muted_source = true
      end
    end
  end

  if was_locked then
    pcall(function() tl:SetTrackLock("audio", track_idx, true) end)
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
    replaced_in_place = in_place_original,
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

  local mio = _get_mark_in_out_info(tl, tl_fps, tl_start_frame)
  return {
    project_name = safe_str(proj:GetName(), ""),
    timeline_name = safe_str(tl:GetName(), ""),
    timeline_fps = tl_fps,
    timeline_start_frame = tl_start_frame,
    track_index = track_idx,
    audio_track_count = audio_track_count,
    has_mark_in_out = mio.has_mark_in_out,
    mark_in_sec = mio.mark_in_sec,
    mark_out_sec = mio.mark_out_sec,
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

  local mio = _get_mark_in_out_info(tl, tl_fps, tl_start_frame)
  return {
    timeline_name = safe_str(tl:GetName(), ""),
    timeline_fps = tl_fps,
    timeline_start_frame = tl_start_frame,
    timecode = tc,
    playhead_frame = cur_frame,
    playhead_sec = playhead_sec,
    video_track_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("video"), 1))),
    audio_track_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("audio"), 1))),
    has_mark_in_out = mio.has_mark_in_out,
    mark_in_sec = mio.mark_in_sec,
    mark_out_sec = mio.mark_out_sec,
    mark_duration_sec = mio.mark_duration_sec,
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

  local use_range, range_start_f, range_end_f = _resolve_range_frames(tl, payload, tl_fps, tl_start_frame)
  -- Optionally clear existing clips on the target B-roll video track (scoped to range when active)
  local removed_prev = 0
  if payload.replaceExisting == true then
    local existing_v = tl:GetItemListInTrack("video", v_track_idx) or {}
    local to_del = {}
    for _, item in ipairs(existing_v) do
      if not use_range or _item_overlaps_frame_range(item, range_start_f, range_end_f) then
        to_del[#to_del + 1] = item
      end
    end
    if #to_del > 0 then
      local ok_del, deleted = pcall(function() return tl:DeleteClips(to_del, false) end)
      if ok_del and deleted then
        removed_prev = #to_del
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
    local clip_type = safe_str(props["Type"], "")
    local is_compound = (#file_path == 0) or (string.find(string.lower(clip_type), "compound", 1, true) ~= nil)
    local has_fm = false
    local ok_cc, cc = pcall(function() return it:GetFusionCompCount() end)
    if ok_cc and type(cc) == "number" and cc > 0 then
      for ci = 1, cc do
        local ok_c, comp = pcall(function() return it:GetFusionCompByIndex(ci) end)
        if ok_c and comp then
          local ok_t, t1 = pcall(function() return comp:FindTool("SilenceCut_FM_Shape") end)
          local ok_t2, t2 = pcall(function() return comp:FindTool("SilenceCut_FM_Matte") end)
          if (ok_t and t1 ~= nil) or (ok_t2 and t2 ~= nil) then
            has_fm = true
            break
          end
        end
      end
    end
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
      is_compound_clip = is_compound,
      has_frame_mask = has_fm,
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
  local default_lut_path = safe_str(payload.lutPath, "")
  local clip_lut_map = type(payload.clipLutMap) == "table" and payload.clipLutMap or {}
  local lut_node_idx = math.max(1, math.floor(safe_num(payload.lutNodeIndex, 1)))
  local cdl = type(payload.cdl) == "table" and payload.cdl or nil
  local grade_ver = safe_str(payload.gradeVersionName, "SilenceCut_Facecam")
  local clip_indices = type(payload.clipIndices) == "table" and payload.clipIndices or {}

  local v_items = tl:GetItemListInTrack("video", track_idx) or {}
  if #v_items == 0 then
    error("No video clips found on Track V" .. tostring(track_idx))
  end

  -- Refresh Resolve's LUT registry once if any .cube LUT will be applied
  if #default_lut_path > 0 or next(clip_lut_map) ~= nil then
    pcall(function() proj:RefreshLUTList() end)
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
  local lut_applied = 0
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
      local ok_g, graph = pcall(function() return item:GetNodeGraph() end)

      if #drx_path > 0 and bmd and bmd.fileexists and bmd.fileexists(drx_path) then
        if ok_g and graph then
          local ok_drx, res_drx = pcall(function() return graph:ApplyGradeFromDRX(drx_path, 0) end)
          if ok_drx and res_drx == true then
            drx_applied = drx_applied + 1
            did_any = true
          end
        end
      end

      -- Primary: apply dynamic 33x33x33 .cube 3D LUT natively on Metal GPU Color Page
      local clip_lut = safe_str(clip_lut_map[tostring(idx - 1)], "")
      if #clip_lut == 0 then clip_lut = default_lut_path end
      local did_lut = false
      if #clip_lut > 0 then
        if ok_g and graph and graph.SetLUT then
          local ok_l, res_l = pcall(function() return graph:SetLUT(lut_node_idx, clip_lut) end)
          if ok_l and res_l == true then
            did_lut = true
          end
        end
        if not did_lut and item.SetLUT then
          local ok_l2, res_l2 = pcall(function() return item:SetLUT(lut_node_idx, clip_lut) end)
          if ok_l2 and res_l2 == true then
            did_lut = true
          end
        end
        if did_lut then
          lut_applied = lut_applied + 1
          did_any = true
        end
      end

      -- Fallback: apply ASC-CDL only if 3D LUT was not requested or could not be set
      if not did_lut and cdl then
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
    lut_applied = lut_applied,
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

local function _find_fusion_tool_by_id(comp, reg_id)
  if not comp then return nil end
  local ok_list, tools = pcall(function() return comp:GetToolList(false, reg_id) end)
  if ok_list and type(tools) == "table" and tools[1] then
    return tools[1]
  end
  return nil
end

-- DaVinci Resolve Fusion Transform/Merge FilterMethod is a 0-indexed integer ComboControl:
-- 0=Nearest Neighbor, 1=Box, 2=Linear (default, soft), 3=Quadratic, 4=Cubic, 5=Catmull-Rom,
-- 6=Gaussian, 7=Mitchell, 8=Lanczos (sharpest for UI/text), 9=Sinc, 10=Bessel.
-- Passing the string "Lanczos" fails silently inside pcall and leaves nodes on blurry Linear (2).
local FUSION_FILTER_LANCZOS = 8

local function _set_lanczos_filter(tool)
  if not tool then return end
  pcall(function() tool:SetInput("FilterMethod", FUSION_FILTER_LANCZOS) end)
end

local _ensure_active_fusion_comp
local _get_best_fusion_comp
local _commit_fusion_comp
local _find_frame_mask_tools
local _find_downstream_inputs

local function handle_get_dynamic_zoom_context(payload)
  local _, proj, _, tl = get_context()
  if not proj then error("No active Resolve project.") end
  if not tl then error("No active Resolve timeline.") end

  local p = type(payload) == "table" and payload or {}
  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local video_track_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("video"), 1)))
  local track_idx = math.max(1, math.floor(safe_num(p.track_index, 1)))
  local node_name = safe_str(p.node_name, "SilenceCut_DynamicZoom")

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
    local s_frame = safe_num(it:GetStart(), tl_start_frame)
    local e_frame = safe_num(it:GetEnd(), tl_start_frame)
    local in_range = true
    if has_mark and in_abs and out_abs then
      in_range = (e_frame > in_abs) and (s_frame < out_abs)
    end
    local comp_count = 0
    local ok_cc, cc = pcall(function() return it:GetFusionCompCount() end)
    if ok_cc and type(cc) == "number" then comp_count = cc end
    local has_dz = false
    if comp_count > 0 then
      local comp = _get_best_fusion_comp(it)
      if comp then
        local ok_f, existing = pcall(function() return comp:FindTool(node_name) end)
        if ok_f and existing then has_dz = true end
      end
    end

    items[#items + 1] = {
      clip_index = idx - 1,
      name = safe_str(it:GetName(), "Clip " .. idx),
      tl_start = (s_frame - tl_start_frame) / tl_fps,
      tl_end = (e_frame - tl_start_frame) / tl_fps,
      in_marked_range = in_range,
      has_fusion_comp = comp_count > 0,
      has_dynamic_zoom = has_dz,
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

local function _find_tool_input(tool, input_id)
  if not tool then return nil end
  local ok_d, direct = pcall(function() return tool[input_id] end)
  if ok_d and direct ~= nil then return direct end
  local ok_l, inputs = pcall(function() return tool:GetInputList() end)
  if ok_l and type(inputs) == "table" then
    for _, inp in pairs(inputs) do
      local ok_a, attrs = pcall(function() return inp:GetAttrs() end)
      if ok_a and type(attrs) == "table" and (attrs.INPS_ID == input_id or attrs.INPS_Name == input_id) then
        return inp
      end
    end
  end
  return nil
end

local function _build_dynamic_zoom_keyframes(start_frame, end_frame, fps, payload)
  local min_z = safe_num(payload.minZoom, 1.0)
  local max_z = safe_num(payload.maxZoom, 1.08)
  local pattern = safe_str(payload.pattern, "hold_zoom_hold")
  local delay = math.max(0.0, safe_num(payload.startDelaySec, 0.0))
  local hold_out = math.max(0.0, safe_num(payload.holdOutSec, 2.0))
  local zoom_in = math.max(0.25, safe_num(payload.zoomInSec, 1.6))
  local hold_in = math.max(0.0, safe_num(payload.holdInSec, 1.2))
  local zoom_out = math.max(0.25, safe_num(payload.zoomOutSec, 1.6))
  local cycle_sec = math.max(0.5, safe_num(payload.cycleSec, hold_out + zoom_in + hold_in + zoom_out))

  local kf = {}
  local function set_kf(frame_f, val, lh_dx, rh_dx)
    local f = math.floor(frame_f + 0.5)
    local entry = { val }
    if lh_dx ~= nil then entry.LH = { lh_dx, 0.0 } end
    if rh_dx ~= nil then entry.RH = { rh_dx, 0.0 } end
    kf[f] = entry
  end

  local t_cursor = delay
  if delay > 0.01 then
    set_kf(start_frame, min_z, 0.0, 0.0)
  end

  local total_sec = math.max(cycle_sec + delay + 1.0, (end_frame - start_frame) / fps)
  local max_cycles = 400
  local c_idx = 0

  while t_cursor <= total_sec + 0.01 and c_idx < max_cycles do
    c_idx = c_idx + 1
    if pattern == "continuous_breathe" then
      local half = cycle_sec * 0.5
      local half_f = half * fps
      local h = half_f * 0.42
      local f0 = start_frame + t_cursor * fps
      local f1 = start_frame + (t_cursor + half) * fps
      local f2 = start_frame + (t_cursor + cycle_sec) * fps
      set_kf(f0, min_z, -h, h)
      set_kf(f1, max_z, -h, h)
      set_kf(f2, min_z, -h, h)
      t_cursor = t_cursor + cycle_sec
    else
      local zin_f = zoom_in * fps
      local zout_f = zoom_out * fps
      local hin = zin_f * 0.42
      local hout = zout_f * 0.42

      local f_base0 = start_frame + t_cursor * fps
      local f_zin0 = start_frame + (t_cursor + hold_out) * fps
      local f_peak0 = start_frame + (t_cursor + hold_out + zoom_in) * fps
      local f_zout0 = start_frame + (t_cursor + hold_out + zoom_in + hold_in) * fps
      local f_end = start_frame + (t_cursor + hold_out + zoom_in + hold_in + zoom_out) * fps

      if hold_out > 0.02 then
        set_kf(f_base0, min_z, 0.0, 0.0)
      end
      set_kf(f_zin0, min_z, 0.0, hin)
      if hold_in > 0.02 then
        set_kf(f_peak0, max_z, -hin, 0.0)
        set_kf(f_zout0, max_z, 0.0, hout)
      else
        set_kf(f_peak0, max_z, -hin, hout)
      end
      set_kf(f_end, min_z, -hout, 0.0)

      t_cursor = t_cursor + hold_out + zoom_in + hold_in + zoom_out
    end
  end

  return kf
end

local function handle_apply_dynamic_zoom(payload)
  local pm, proj, _, tl = get_context()
  if not proj or not tl then
    error("Active project or timeline unavailable.")
  end

  local track_idx = math.max(1, math.floor(safe_num(payload.trackIndex, 1)))
  local scope = safe_str(payload.scope, "entire_track")
  local use_mark = (payload.useMarkInOut == true) or (scope == "marked_range")
  local size_expr = safe_str(payload.sizeExpression, "")
  if #size_expr == 0 then error("sizeExpression is required.") end
  local center_x = safe_num(payload.centerX, 0.5)
  local center_y = safe_num(payload.centerY, 0.54)
  local edge_mode = math.floor(safe_num(payload.edgeMode, 2))
  local node_name = safe_str(payload.nodeName, "SilenceCut_DynamicZoom")
  if #node_name == 0 then node_name = "SilenceCut_DynamicZoom" end
  local clip_indices = type(payload.clipIndices) == "table" and payload.clipIndices or {}
  local base_comp_path = safe_str(payload.baseCompPath, "")
  local export_comp_path = safe_str(payload.exportCompPath, "")

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), safe_num(payload.fps, 24.0))
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local min_zoom = safe_num(payload.minZoom, 1.0)
  local max_zoom = safe_num(payload.maxZoom, 1.08)
  local zoom_delta = math.max(0.0, max_zoom - min_zoom)
  local pattern = safe_str(payload.pattern, "hold_zoom_hold")
  local delay_sec = math.max(0.0, safe_num(payload.startDelaySec, 0.0))
  local hold_out_sec = math.max(0.0, safe_num(payload.holdOutSec, 2.0))
  local zoom_in_sec = math.max(0.25, safe_num(payload.zoomInSec, 1.6))
  local hold_in_sec = math.max(0.0, safe_num(payload.holdInSec, 1.2))
  local cycle_sec = math.max(0.5, safe_num(payload.cycleSec, 6.4))

  local peak_offset_sec
  if pattern == "continuous_breathe" then
    peak_offset_sec = delay_sec + (cycle_sec * 0.5)
  else
    peak_offset_sec = delay_sec + hold_out_sec + zoom_in_sec + (hold_in_sec * 0.5)
  end

  local has_mark = false
  local in_abs = nil
  local out_abs = nil
  if use_mark then
    if payload.markInSec ~= nil and payload.markOutSec ~= nil and safe_num(payload.markOutSec, 0) > safe_num(payload.markInSec, 0) then
      has_mark = true
      in_abs = tl_start_frame + math.floor(safe_num(payload.markInSec, 0) * tl_fps + 0.5)
      out_abs = tl_start_frame + math.floor(safe_num(payload.markOutSec, 0) * tl_fps + 0.5)
    else
      local ok_io, marks = pcall(function() return tl:GetMarkInOut() end)
      if ok_io and type(marks) == "table" then
        local vm = marks["video"]
        if type(vm) == "table" and vm["in"] ~= nil and vm["out"] ~= nil then
          local vin = safe_num(vm["in"], -1)
          local vout = safe_num(vm["out"], -1)
          if vin >= 0 and vout > vin then
            has_mark = true
            in_abs = tl_start_frame + vin
            out_abs = tl_start_frame + vout
          end
        end
      end
    end
  end

  local v_items = tl:GetItemListInTrack("video", track_idx) or {}
  if #v_items == 0 then
    error("No video clips found on Track V" .. tostring(track_idx))
  end

  local target_set = {}
  if scope == "selected_clips" and #clip_indices > 0 then
    for _, c_idx in ipairs(clip_indices) do
      target_set[math.floor(safe_num(c_idx, -1)) + 1] = true
    end
  elseif scope == "marked_range" and has_mark and in_abs and out_abs then
    for idx, item in ipairs(v_items) do
      local sf = safe_num(item:GetStart(), tl_start_frame)
      local ef = safe_num(item:GetEnd(), tl_start_frame)
      if ef > in_abs and sf < out_abs then
        target_set[idx] = true
      end
    end
  elseif #clip_indices > 0 then
    for _, c_idx in ipairs(clip_indices) do
      target_set[math.floor(safe_num(c_idx, -1)) + 1] = true
    end
  else
    for idx = 1, #v_items do target_set[idx] = true end
  end

  local applied = 0
  local skipped = 0
  local last_method = "none"
  local last_verified_peak = nil
  local last_err = nil

  for idx, item in ipairs(v_items) do
    if target_set[idx] then
      local comp, primed_method = _ensure_active_fusion_comp(item, base_comp_path, export_comp_path, true)

      if comp then
        local clip_start_abs = safe_num(item:GetStart(), tl_start_frame)
        local clip_end_abs = safe_num(item:GetEnd(), clip_start_abs + 1)
        local clip_len_frames = math.max(1, math.floor(clip_end_abs - clip_start_abs))
        local render_start = 0
        local render_end = clip_len_frames
        local ok_ca, cattrs = pcall(function() return comp:GetAttrs() end)
        if ok_ca and type(cattrs) == "table" then
          local rs = cattrs.COMPN_RenderStart or cattrs.COMPN_GlobalStart
          local re = cattrs.COMPN_RenderEnd or cattrs.COMPN_GlobalEnd
          if type(rs) == "number" then render_start = math.floor(rs + 0.5) end
          if type(re) == "number" and re >= render_start then
            render_end = math.floor(re + 0.5)
          else
            render_end = render_start + clip_len_frames
          end
        end
        if render_end < render_start + clip_len_frames then
          render_end = render_start + clip_len_frames
        end

        local active_start = render_start
        local active_end = render_end
        local is_partial_subrange = false
        local render_span = math.max(1, render_end - render_start)
        local retime_ratio = render_span / math.max(1, clip_len_frames)
        if has_mark and in_abs and out_abs then
          if in_abs > clip_start_abs + 4 then
            active_start = render_start + math.floor((in_abs - clip_start_abs) * retime_ratio + 0.5)
            is_partial_subrange = true
          end
          if out_abs < clip_end_abs - 4 then
            active_end = render_start + math.floor((out_abs - clip_start_abs) * retime_ratio + 0.5)
            is_partial_subrange = true
          end
          if active_end <= active_start + 2 then
            active_start = render_start
            active_end = render_end
            is_partial_subrange = false
          end
        end

        local peak_frame = math.floor(active_start + peak_offset_sec * tl_fps + 0.5)
        if is_partial_subrange and peak_frame > active_end then
          peak_frame = math.max(active_start, math.floor((active_start + active_end) * 0.5))
        end
        local baked_expr = size_expr:gsub("__RENDER_START__", tostring(active_start))
        baked_expr = baked_expr:gsub("comp%.RenderStart", tostring(active_start))

        local xf = nil
        local upstream_found = false
        local media_out_found = false

        pcall(function() comp:Lock() end)
        local ok_wire, wire_err = pcall(function()
          local media_out = comp:FindTool("MediaOut1") or _find_fusion_tool_by_id(comp, "MediaOut")
          media_out_found = (media_out ~= nil)
          xf = comp:FindTool(node_name)

          if not xf then
            local upstream_out = nil
            if media_out then
              local m_in = media_out:FindMainInput(1)
              if m_in then upstream_out = m_in:GetConnectedOutput() end
            end
            if not upstream_out then
              local media_in = comp:FindTool("MediaIn1") or _find_fusion_tool_by_id(comp, "MediaIn")
              if media_in then upstream_out = media_in:FindMainOutput(1) end
            end
            upstream_found = (upstream_out ~= nil)

            xf = comp:AddTool("Transform", -32768, -32768)
            if not xf then error("Failed to add Fusion Transform tool") end
            pcall(function() xf:SetAttrs({ TOOLS_Name = node_name }) end)

            if upstream_out then
              local xf_in = xf:FindMainInput(1)
              if xf_in then xf_in:ConnectTo(upstream_out) end
            end
            if media_out then
              local m_in = media_out:FindMainInput(1)
              local xf_out = xf:FindMainOutput(1)
              if m_in and xf_out then m_in:ConnectTo(xf_out) end
            end
          else
            -- Re-verify wiring on existing SilenceCut_DynamicZoom node
            local xf_in = xf:FindMainInput(1)
            local existing_up = xf_in and xf_in:GetConnectedOutput() or nil
            if not existing_up then
              local media_in = comp:FindTool("MediaIn1") or _find_fusion_tool_by_id(comp, "MediaIn")
              local m_out_port = media_in and media_in:FindMainOutput(1) or nil
              if xf_in and m_out_port then
                xf_in:ConnectTo(m_out_port)
                existing_up = m_out_port
              end
            end
            upstream_found = (existing_up ~= nil)
            if media_out then
              local m_in = media_out:FindMainInput(1)
              local xf_out = xf:FindMainOutput(1)
              if m_in and xf_out and m_in:GetConnectedOutput() ~= xf_out then
                m_in:ConnectTo(xf_out)
              end
            end
          end

          local has_fm_in_comp = (#_find_frame_mask_tools(comp) > 0)
          local effective_edge_mode = has_fm_in_comp and 0 or edge_mode
          pcall(function() xf:SetInput("Center", { 0.5, 0.5 }) end)
          pcall(function() xf:SetInput("Pivot", { center_x, center_y }) end)
          _set_lanczos_filter(xf)
          pcall(function() xf:SetInput("UseSizeAndAspect", 1) end)
          pcall(function() xf:SetInput("Edges", effective_edge_mode) end)
        end)
        pcall(function() comp:Unlock() end)

        local method_used = "failed"
        local z_start = min_zoom
        local z_peak = min_zoom

        if ok_wire and xf then
          local size_in = _find_tool_input(xf, "Size")
          local min_expected = min_zoom + (zoom_delta * 0.35)

          local function read_size(f)
            local ok_r, v = pcall(function() return xf:GetInput("Size", f) end)
            if ok_r and type(v) == "number" then return v end
            return min_zoom
          end

          -- Reset previous expression / spline cleanly
          pcall(function()
            if size_in and size_in.SetExpression then size_in:SetExpression(nil) end
          end)
          pcall(function() xf.Size = nil end)
          pcall(function() xf:SetInput("Size", min_zoom) end)

          -- Method 1: Native Fusion BezierSpline S-curve keyframes (visible in Spline Editor, works on all Resolve versions)
          local kf_start = active_start
          local kf_end = is_partial_subrange and active_end or math.max(render_end, peak_frame + math.ceil(tl_fps))
          local kf_table = _build_dynamic_zoom_keyframes(kf_start, kf_end, tl_fps, payload)
          if is_partial_subrange then
            local clamped_kf = {}
            for f_num, entry in pairs(kf_table) do
              if f_num >= active_start and f_num <= active_end then
                clamped_kf[f_num] = entry
              end
            end
            clamped_kf[render_start] = { min_zoom, LH = { 0.0, 0.0 }, RH = { 0.0, 0.0 } }
            if active_start > render_start + 1 then
              clamped_kf[active_start - 1] = { min_zoom, LH = { 0.0, 0.0 }, RH = { 0.0, 0.0 } }
            end
            if active_end < render_end - 1 then
              clamped_kf[active_end + 1] = { min_zoom, LH = { 0.0, 0.0 }, RH = { 0.0, 0.0 } }
            end
            clamped_kf[render_end] = { min_zoom, LH = { 0.0, 0.0 }, RH = { 0.0, 0.0 } }
            kf_table = clamped_kf
          end

          pcall(function() comp:Lock() end)
          local ok_sp = pcall(function()
            local sp = comp:BezierSpline()
            if not sp then error("comp:BezierSpline() returned nil") end
            xf.Size = sp
            sp:SetKeyFrames(kf_table)
          end)
          pcall(function() comp:Unlock() end)

          z_start = read_size(active_start)
          z_peak = read_size(peak_frame)

          if ok_sp and (zoom_delta <= 0.002 or z_peak >= min_expected) then
            method_used = "bezier_spline"
          else
            -- Method 2: Per-keyframe SetInput on attached BezierSpline
            pcall(function() comp:Lock() end)
            local ok_sp2 = pcall(function()
              xf.Size = nil
              local sp2 = comp:BezierSpline()
              if not sp2 then error("comp:BezierSpline() returned nil") end
              xf:SetInput("Size", sp2)
              for f_num, entry in pairs(kf_table) do
                xf:SetInput("Size", entry[1], f_num)
              end
            end)
            pcall(function() comp:Unlock() end)

            z_start = read_size(active_start)
            z_peak = read_size(peak_frame)
            if ok_sp2 and (zoom_delta <= 0.002 or z_peak >= min_expected) then
              method_used = "bezier_spline_setinput"
            else
              -- Method 3: Simple Expression with baked numeric active_start (no comp.RenderStart)
              pcall(function() comp:Lock() end)
              local ok_ex = pcall(function()
                xf.Size = nil
                xf:SetInput("Size", min_zoom)
                if size_in and size_in.SetExpression then
                  size_in:SetExpression(baked_expr)
                else
                  xf.Size:SetExpression(baked_expr)
                end
              end)
              pcall(function() comp:Unlock() end)

              z_start = read_size(active_start)
              z_peak = read_size(peak_frame)
              if ok_ex and (zoom_delta <= 0.002 or z_peak >= min_expected) then
                method_used = "expression"
              else
                last_err = string.format(
                  "Transform.Size stayed at %.4f (expected ~%.4f at frame %d, start=%d, end=%d)",
                  z_peak, max_zoom, peak_frame, render_start, render_end
                )
              end
            end
          end
        else
          last_err = tostring(wire_err or "Failed to create/wire Transform node")
        end

        local commit_status = "skipped"
        if method_used ~= "failed" then
          local committed_comp, _, c_status = _commit_fusion_comp(item, comp, export_comp_path, { node_name }, "dz")
          if committed_comp then comp = committed_comp end
          commit_status = tostring(c_status or "unknown")
        end

        http_request("POST", "/bridge/debug", {
          event = "apply_dynamic_zoom_clip",
          clip_index = idx - 1,
          primed_method = primed_method,
          commit_status = commit_status,
          method = method_used,
          render_start = render_start,
          render_end = render_end,
          active_start = active_start,
          active_end = active_end,
          is_partial_subrange = is_partial_subrange,
          peak_frame = peak_frame,
          z_start = z_start,
          z_peak = z_peak,
          upstream_found = upstream_found,
          media_out_found = media_out_found,
          err = last_err,
        })

        if method_used ~= "failed" then
          applied = applied + 1
          last_method = method_used
          last_verified_peak = z_peak
        else
          skipped = skipped + 1
        end
      else
        skipped = skipped + 1
        last_err = "_ensure_active_fusion_comp() returned nil"
      end
      wait_sec(0.01)
    end
  end

  if applied == 0 then
    error(
      "Could not apply Dynamic Zoom to any clip on Track V"
        .. tostring(track_idx)
        .. (last_err and (" (" .. tostring(last_err) .. ")") or "")
    )
  end

  if pm and pm.SaveProject then
    pcall(function() pm:SaveProject() end)
  end

  return {
    timeline_name = safe_str(tl:GetName(), ""),
    track_index = track_idx,
    node_name = node_name,
    applied_clips = applied,
    skipped_clips = skipped,
    scoped_to_mark_in_out = has_mark,
    method = last_method,
    verified_peak_zoom = last_verified_peak,
  }
end

local function handle_remove_dynamic_zoom(payload)
  local pm, proj, _, tl = get_context()
  if not proj or not tl then
    error("Active project or timeline unavailable.")
  end

  local track_idx = math.max(1, math.floor(safe_num(payload.trackIndex, 1)))
  local scope = safe_str(payload.scope, "entire_track")
  local use_mark = (payload.useMarkInOut == true) or (scope == "marked_range")
  local node_name = safe_str(payload.nodeName, "SilenceCut_DynamicZoom")
  if #node_name == 0 then node_name = "SilenceCut_DynamicZoom" end
  local clip_indices = type(payload.clipIndices) == "table" and payload.clipIndices or {}
  local export_comp_path = safe_str(payload.exportCompPath, "")
  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)

  local has_mark = false
  local in_abs = nil
  local out_abs = nil
  if use_mark then
    if payload.markInSec ~= nil and payload.markOutSec ~= nil and safe_num(payload.markOutSec, 0) > safe_num(payload.markInSec, 0) then
      has_mark = true
      in_abs = tl_start_frame + math.floor(safe_num(payload.markInSec, 0) * tl_fps + 0.5)
      out_abs = tl_start_frame + math.floor(safe_num(payload.markOutSec, 0) * tl_fps + 0.5)
    else
      local ok_io, marks = pcall(function() return tl:GetMarkInOut() end)
      if ok_io and type(marks) == "table" then
        local vm = marks["video"]
        if type(vm) == "table" and vm["in"] ~= nil and vm["out"] ~= nil then
          local vin = safe_num(vm["in"], -1)
          local vout = safe_num(vm["out"], -1)
          if vin >= 0 and vout > vin then
            has_mark = true
            in_abs = tl_start_frame + vin
            out_abs = tl_start_frame + vout
          end
        end
      end
    end
  end

  local v_items = tl:GetItemListInTrack("video", track_idx) or {}
  local target_set = {}
  if scope == "selected_clips" and #clip_indices > 0 then
    for _, c_idx in ipairs(clip_indices) do
      target_set[math.floor(safe_num(c_idx, -1)) + 1] = true
    end
  elseif scope == "marked_range" and has_mark and in_abs and out_abs then
    for idx, item in ipairs(v_items) do
      local sf = safe_num(item:GetStart(), tl_start_frame)
      local ef = safe_num(item:GetEnd(), tl_start_frame)
      if ef > in_abs and sf < out_abs then
        target_set[idx] = true
      end
    end
  elseif #clip_indices > 0 then
    for _, c_idx in ipairs(clip_indices) do
      target_set[math.floor(safe_num(c_idx, -1)) + 1] = true
    end
  else
    for idx = 1, #v_items do target_set[idx] = true end
  end

  local removed = 0
  for idx, item in ipairs(v_items) do
    if target_set[idx] then
      local ok_cc, cc = pcall(function() return item:GetFusionCompCount() end)
      if ok_cc and type(cc) == "number" and cc > 0 then
        local clip_removed = false
        local last_cleaned_comp = nil
        for ci = 1, cc do
          local ok_g, comp = pcall(function() return item:GetFusionCompByIndex(ci) end)
          if ok_g and comp then
            pcall(function() comp:Lock() end)
            local ok_rem, did_rem = pcall(function()
              local xf = comp:FindTool(node_name)
              if not xf then return false end
              local xf_in = xf:FindMainInput(1)
              local upstream_out = xf_in and xf_in:GetConnectedOutput() or nil
              local downstream_inputs = _find_downstream_inputs(comp, xf)
              if upstream_out then
                if #downstream_inputs > 0 then
                  for _, d_in in ipairs(downstream_inputs) do
                    pcall(function() d_in:ConnectTo(upstream_out) end)
                  end
                else
                  local media_out = comp:FindTool("MediaOut1") or _find_fusion_tool_by_id(comp, "MediaOut")
                  if media_out then
                    local m_in = media_out:FindMainInput(1)
                    if m_in then m_in:ConnectTo(upstream_out) end
                  end
                end
              end
              xf:Delete()
              return true
            end)
            pcall(function() comp:Unlock() end)
            if ok_rem and did_rem == true then
              clip_removed = true
              last_cleaned_comp = comp
            end
          end
        end
        if clip_removed then
          if last_cleaned_comp then
            _commit_fusion_comp(item, last_cleaned_comp, export_comp_path, {}, "rm_dz")
          end
          removed = removed + 1
        end
      end
      wait_sec(0.01)
    end
  end

  if removed > 0 and pm and pm.SaveProject then
    pcall(function() pm:SaveProject() end)
  end

  return {
    timeline_name = safe_str(tl:GetName(), ""),
    track_index = track_idx,
    node_name = node_name,
    removed_clips = removed,
  }
end

local _FM_NODE_NAMES = {
  "SilenceCut_FM_RangeMix",
  "SilenceCut_FM_PlaceXF",
  "SilenceCut_FM_Shadow",
  "SilenceCut_FM_BorderMerge",
  "SilenceCut_FM_BorderBG",
  "SilenceCut_FM_BorderShape",
  "SilenceCut_FM_Cutout",
  "SilenceCut_FM_ClearBG",
  "SilenceCut_FM_Shape",
  "SilenceCut_FM_InnerXF",
  "SilenceCut_FM_SourceCrop",
}

_find_frame_mask_tools = function(comp)
  local found = {}
  local seen = {}
  if not comp then return found end
  local ok_all, all_tools = pcall(function() return comp:GetToolList(false) end)
  if ok_all and type(all_tools) == "table" then
    for _, t in pairs(all_tools) do
      local ok_a, attrs = pcall(function() return t:GetAttrs() end)
      local tname = (ok_a and type(attrs) == "table" and attrs.TOOLS_Name) and tostring(attrs.TOOLS_Name) or ""
      if tname:sub(1, 14) == "SilenceCut_FM_" then
        found[#found + 1] = t
        seen[tname] = true
      end
    end
  end
  for _, nm in ipairs(_FM_NODE_NAMES) do
    if not seen[nm] then
      local t = comp:FindTool(nm)
      if t then
        found[#found + 1] = t
        seen[nm] = true
      end
    end
  end
  return found
end

local function _find_frame_mask_upstream(comp)
  if not comp then return nil end
  local src_crop = comp:FindTool("SilenceCut_FM_SourceCrop")
  if src_crop then
    local cinp = src_crop:FindMainInput(1)
    if cinp then
      local up = cinp:GetConnectedOutput()
      if up then return up end
    end
  end
  local inner_xf = comp:FindTool("SilenceCut_FM_InnerXF")
  if inner_xf then
    local inp = inner_xf:FindMainInput(1)
    if inp then
      local up = inp:GetConnectedOutput()
      if up then return up end
    end
  end
  local range_mix = comp:FindTool("SilenceCut_FM_RangeMix")
  if range_mix then
    local bg_in = range_mix:FindMainInput(1)
    if bg_in then
      local up = bg_in:GetConnectedOutput()
      if up then return up end
    end
  end
  local media_in = comp:FindTool("MediaIn1") or _find_fusion_tool_by_id(comp, "MediaIn")
  if media_in then return media_in:FindMainOutput(1) end
  return nil
end

_find_downstream_inputs = function(comp, tool)
  local inputs = {}
  if not comp or not tool then return inputs end
  local tool_out = tool:FindMainOutput(1)
  if not tool_out then return inputs end
  local ok_all, all_tools = pcall(function() return comp:GetToolList(false) end)
  if not (ok_all and type(all_tools) == "table") then return inputs end
  for _, t in pairs(all_tools) do
    if t ~= tool then
      local ok_il, il = pcall(function() return t:GetInputList() end)
      if ok_il and type(il) == "table" then
        for _, inp in pairs(il) do
          local ok_co, co = pcall(function() return inp:GetConnectedOutput() end)
          if ok_co and co == tool_out then
            inputs[#inputs + 1] = inp
          end
        end
      end
    end
  end
  return inputs
end

local function _find_frame_mask_tail(comp)
  if not comp then return nil end
  local tail_candidates = {
    "SilenceCut_FM_RangeMix",
    "SilenceCut_FM_Shadow",
    "SilenceCut_FM_PlaceXF",
    "SilenceCut_FM_BorderMerge",
    "SilenceCut_FM_Cutout",
    "SilenceCut_FM_InnerXF",
    "SilenceCut_FM_SourceCrop",
  }
  for _, nm in ipairs(tail_candidates) do
    local t = comp:FindTool(nm)
    if t then return t end
  end
  return nil
end

local function _remove_frame_mask_nodes(comp)
  if not comp then return false end
  local fm_tools = _find_frame_mask_tools(comp)
  if #fm_tools == 0 then
    return false
  end

  local fm_set = {}
  for _, t in ipairs(fm_tools) do fm_set[t] = true end

  local upstream_out = _find_frame_mask_upstream(comp)
  local tail = _find_frame_mask_tail(comp)
  local reconnect_out = upstream_out

  -- If Screen Focus (SilenceCut_SF_*) is spliced inside Frame & Mask (FM_InnerXF -> SF_* -> FM_Cutout),
  -- preserve the Screen Focus chain cleanly: MediaIn1 -> SF_* -> downstream.
  local sf_first = comp:FindTool("SilenceCut_SF_DimMerge")
    or comp:FindTool("SilenceCut_SF_BorderMerge")
    or comp:FindTool("SilenceCut_SF_ZoomXF")
  local sf_tail = comp:FindTool("SilenceCut_SF_RangeMix")
    or comp:FindTool("SilenceCut_SF_ZoomXF")
    or comp:FindTool("SilenceCut_SF_BorderMerge")
    or comp:FindTool("SilenceCut_SF_DimMerge")
  if sf_first and sf_tail and upstream_out then
    local sf_in = sf_first:FindMainInput(1)
    local sf_up = sf_in and sf_in:GetConnectedOutput() or nil
    local sf_up_tool = nil
    if sf_up then
      local ok_st, st = pcall(function() return sf_up:GetTool() end)
      if ok_st then sf_up_tool = st end
    end
    if sf_up_tool and fm_set[sf_up_tool] then
      pcall(function() sf_in:ConnectTo(upstream_out) end)
      local sf_rmix = comp:FindTool("SilenceCut_SF_RangeMix")
      if sf_rmix then
        local rmix_in = sf_rmix:FindMainInput(1)
        if rmix_in then pcall(function() rmix_in:ConnectTo(upstream_out) end) end
      end
      local sf_out = sf_tail:FindMainOutput(1)
      if sf_out then reconnect_out = sf_out end
    end
  end

  local reconnected = false
  if reconnect_out and tail then
    local downstream_inputs = _find_downstream_inputs(comp, tail)
    for _, d_in in ipairs(downstream_inputs) do
      local ok_dt, d_tool = pcall(function() return d_in:GetTool() end)
      if not (ok_dt and d_tool and fm_set[d_tool]) then
        pcall(function() d_in:ConnectTo(reconnect_out) end)
        reconnected = true
      end
    end
  end

  if reconnect_out and not reconnected then
    local media_out = comp:FindTool("MediaOut1") or _find_fusion_tool_by_id(comp, "MediaOut")
    if media_out then
      local m_in = media_out:FindMainInput(1)
      if m_in then
        local cur_up = m_in:GetConnectedOutput()
        local cur_tool = nil
        if cur_up then
          local ok_ct, ct = pcall(function() return cur_up:GetTool() end)
          if ok_ct then cur_tool = ct end
        end
        if (not cur_tool) or fm_set[cur_tool] then
          m_in:ConnectTo(reconnect_out)
        end
      end
    end
  end

  for _, t in ipairs(fm_tools) do
    pcall(function() t:Delete() end)
  end
  return true
end

local function _get_edit_transform(item)
  if not item then return nil end
  local function gp(k, def)
    local ok, v = pcall(function() return item:GetProperty(k) end)
    if ok and type(v) == "number" then return v end
    return def
  end
  return {
    ZoomX = gp("ZoomX", 1.0),
    ZoomY = gp("ZoomY", 1.0),
    Pan = gp("Pan", 0.0),
    Tilt = gp("Tilt", 0.0),
    AnchorPointX = gp("AnchorPointX", 0.0),
    AnchorPointY = gp("AnchorPointY", 0.0),
  }
end

local function _is_non_identity_edit_transform(tf)
  if type(tf) ~= "table" then return false end
  return math.abs((tf.ZoomX or 1.0) - 1.0) > 0.001
    or math.abs((tf.ZoomY or 1.0) - 1.0) > 0.001
    or math.abs(tf.Pan or 0.0) > 0.05
    or math.abs(tf.Tilt or 0.0) > 0.05
    or math.abs(tf.AnchorPointX or 0.0) > 0.05
    or math.abs(tf.AnchorPointY or 0.0) > 0.05
end

local function _set_edit_transform(item, tf)
  if not item or type(tf) ~= "table" then return end
  if tf.ZoomX ~= nil then pcall(function() item:SetProperty("ZoomX", tf.ZoomX) end) end
  if tf.ZoomY ~= nil then pcall(function() item:SetProperty("ZoomY", tf.ZoomY) end) end
  if tf.Pan ~= nil then pcall(function() item:SetProperty("Pan", tf.Pan) end) end
  if tf.Tilt ~= nil then pcall(function() item:SetProperty("Tilt", tf.Tilt) end) end
  if tf.AnchorPointX ~= nil then pcall(function() item:SetProperty("AnchorPointX", tf.AnchorPointX) end) end
  if tf.AnchorPointY ~= nil then pcall(function() item:SetProperty("AnchorPointY", tf.AnchorPointY) end) end
end

local function _reset_edit_transform(item)
  _set_edit_transform(item, {
    ZoomX = 1.0,
    ZoomY = 1.0,
    Pan = 0.0,
    Tilt = 0.0,
    AnchorPointX = 0.0,
    AnchorPointY = 0.0,
  })
end

local function handle_get_frame_mask_context(payload)
  local _, proj, _, tl = get_context()
  if not proj then error("No active Resolve project.") end
  if not tl then error("No active Resolve timeline.") end

  local p = type(payload) == "table" and payload or {}
  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local tl_width = math.max(320, math.floor(safe_num(tl:GetSetting("timelineResolutionWidth"), 1920)))
  local tl_height = math.max(240, math.floor(safe_num(tl:GetSetting("timelineResolutionHeight"), 1080)))
  local video_track_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("video"), 1)))
  local track_idx = math.max(1, math.floor(safe_num(p.track_index, 2)))
  local bg_track_idx = math.max(0, math.floor(safe_num(p.bg_track_index, 1)))

  local tc = safe_str(tl:GetCurrentTimecode(), "")
  local cur_frame = _timecode_to_frames(tc, tl_fps) or tl_start_frame
  local playhead_sec = math.max(0.0, (cur_frame - tl_start_frame) / tl_fps)

  local mio = _get_mark_in_out_info(tl, tl_fps, tl_start_frame)
  local has_mark = (mio.has_mark_in_out == true)
  local mark_in_sec = mio.mark_in_sec
  local mark_out_sec = mio.mark_out_sec
  local in_abs = mio.mark_in_frame
  local out_abs = mio.mark_out_frame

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

    local comp_count = 0
    local has_fm = false
    local ok_cc, cc = pcall(function() return it:GetFusionCompCount() end)
    if ok_cc and type(cc) == "number" then comp_count = cc end
    if comp_count > 0 then
      local comp = _get_best_fusion_comp(it)
      if comp then
        local ok_f, existing = pcall(function() return comp:FindTool("SilenceCut_FM_Shape") end)
        if ok_f and existing then has_fm = true end
      end
    end

    local src_w, src_h = nil, nil
    local res_str = safe_str(props["Resolution"], "")
    local rw, rh = res_str:match("(%d+)%s*[xX×]%s*(%d+)")
    if rw and rh then
      local nw, nh = tonumber(rw), tonumber(rh)
      if nw and nh and nw > 0 and nh > 0 then
        src_w, src_h = nw, nh
      end
    end

    local clip_type_low = string.lower(safe_str(props["Type"], ""))
    local fp_low = string.lower(file_path)
    local is_still_img = (clip_type_low == "still")
      or (fp_low:match("%.png$") ~= nil)
      or (fp_low:match("%.jpe?g$") ~= nil)
      or (fp_low:match("%.webp$") ~= nil)
      or (fp_low:match("%.heic$") ~= nil)
      or (fp_low:match("%.heif$") ~= nil)
      or (fp_low:match("%.tiff?$") ~= nil)
      or (fp_low:match("%.bmp$") ~= nil)
      or (fp_low:match("%.gif$") ~= nil)

    items[#items + 1] = {
      clip_index = idx - 1,
      name = safe_str(it:GetName(), "Clip " .. idx),
      file_path = file_path,
      tl_start = (s_frame - tl_start_frame) / tl_fps,
      tl_end = (e_frame - tl_start_frame) / tl_fps,
      src_start_frame = safe_num(it:GetSourceStartFrame(), 0),
      src_end_frame = safe_num(it:GetSourceEndFrame(), 0),
      clip_fps = clip_fps,
      source_width = src_w,
      source_height = src_h,
      in_marked_range = in_range,
      has_fusion_comp = comp_count > 0,
      has_frame_mask = has_fm,
      is_image = is_still_img,
    }
  end

  -- Find overlapping background track clip for live composite preview
  local bg_clip = nil
  if bg_track_idx >= 1 and bg_track_idx ~= track_idx and bg_track_idx <= video_track_count then
    local bg_items = tl:GetItemListInTrack("video", bg_track_idx) or {}
    local target_sec = playhead_sec
    if has_mark and mark_in_sec ~= nil and mark_out_sec ~= nil then
      target_sec = (mark_in_sec + mark_out_sec) * 0.5
    elseif #items > 0 then
      target_sec = (items[1].tl_start + items[1].tl_end) * 0.5
    end
    for _, bit in ipairs(bg_items) do
      local mpi = bit:GetMediaPoolItem()
      local props = mpi and mpi:GetClipProperty() or {}
      if type(props) ~= "table" then props = {} end
      local fp = safe_str(props["File Path"], "")
      local bs = (safe_num(bit:GetStart(), tl_start_frame) - tl_start_frame) / tl_fps
      local be = (safe_num(bit:GetEnd(), tl_start_frame) - tl_start_frame) / tl_fps
      local bfps = safe_num(props["FPS"], tl_fps)
      if bfps <= 0 then bfps = tl_fps end
      if bs <= target_sec + 0.05 and be >= target_sec - 0.05 then
        bg_clip = {
          name = safe_str(bit:GetName(), "Background"),
          file_path = fp,
          tl_start = bs,
          tl_end = be,
          src_start_frame = safe_num(bit:GetSourceStartFrame(), 0),
          clip_fps = bfps,
        }
        break
      end
    end
    if not bg_clip and #bg_items > 0 then
      local bit = bg_items[1]
      local mpi = bit:GetMediaPoolItem()
      local props = mpi and mpi:GetClipProperty() or {}
      if type(props) ~= "table" then props = {} end
      local fp = safe_str(props["File Path"], "")
      local bs = (safe_num(bit:GetStart(), tl_start_frame) - tl_start_frame) / tl_fps
      local be = (safe_num(bit:GetEnd(), tl_start_frame) - tl_start_frame) / tl_fps
      local bfps = safe_num(props["FPS"], tl_fps)
      if bfps <= 0 then bfps = tl_fps end
      bg_clip = {
        name = safe_str(bit:GetName(), "Background"),
        file_path = fp,
        tl_start = bs,
        tl_end = be,
        src_start_frame = safe_num(bit:GetSourceStartFrame(), 0),
        clip_fps = bfps,
      }
    end
  end

  return {
    project_name = safe_str(proj:GetName(), ""),
    timeline_name = safe_str(tl:GetName(), ""),
    timeline_fps = tl_fps,
    timeline_start_frame = tl_start_frame,
    timeline_width = tl_width,
    timeline_height = tl_height,
    track_index = track_idx,
    bg_track_index = bg_track_idx,
    video_track_count = video_track_count,
    playhead_sec = playhead_sec,
    has_mark_in_out = has_mark,
    mark_in_sec = mark_in_sec,
    mark_out_sec = mark_out_sec,
    items = items,
    bg_clip = bg_clip,
  }
end

local function _get_fusion_comp_names(item)
  if not item then return {} end
  local ok_l, list = pcall(function() return item:GetFusionCompNameList() end)
  if ok_l and type(list) == "table" then return list end
  local ok_n, names = pcall(function() return item:GetFusionCompNames() end)
  if ok_n and type(names) == "table" then return names end
  return {}
end

local _comp_export_seq = 0

local function _safe_file_exists(path)
  if type(path) ~= "string" or #path == 0 then return false end
  if bmd and bmd.fileexists then
    local ok, exists = pcall(bmd.fileexists, path)
    if ok then return exists == true end
  end
  if io and io.open then
    local ok, fh = pcall(io.open, path, "rb")
    if ok and fh then
      pcall(function() fh:close() end)
      return true
    end
    return false
  end
  return true
end

local function _safe_remove_file(path)
  if type(path) ~= "string" or #path == 0 then return end
  if os and os.remove then
    pcall(os.remove, path)
  end
end

local function _make_unique_comp_path(base_path, tag)
  if type(base_path) ~= "string" or #base_path == 0 then return nil end
  _comp_export_seq = _comp_export_seq + 1
  local safe_tag = tostring(tag or "comp"):gsub("[^%w_%-]", "_")
  local ts = (os and os.time) and math.floor(os.time()) or 0
  local suffix = string.format("_%s_%d_%d.comp", safe_tag, ts, _comp_export_seq)
  if base_path:sub(-5):lower() == ".comp" then
    return base_path:sub(1, -6) .. suffix
  end
  return base_path .. suffix
end

local function _comp_has_custom_nodes(comp)
  if not comp then return false end
  local ok_all, all_tools = pcall(function() return comp:GetToolList(false) end)
  if not (ok_all and type(all_tools) == "table") then return false end
  for _, t in pairs(all_tools) do
    local ok_a, attrs = pcall(function() return t:GetAttrs() end)
    if ok_a and type(attrs) == "table" then
      local reg = tostring(attrs.TOOLS_RegID or "")
      local nm = tostring(attrs.TOOLS_Name or "")
      if nm:sub(1, 11) == "SilenceCut_" then
        return true
      end
      if reg ~= "" and reg ~= "MediaIn" and reg ~= "MediaOut" and reg ~= "Note" and reg ~= "Underlay" then
        return true
      end
    end
  end
  return false
end

_get_best_fusion_comp = function(item)
  if not item then return nil, 0 end
  local cc = 0
  local ok_cc, raw_cc = pcall(function() return item:GetFusionCompCount() end)
  if ok_cc and type(raw_cc) == "number" then cc = raw_cc end
  if cc <= 0 then return nil, 0 end

  local best_comp = nil
  local best_idx = 0
  local best_score = -1

  for ci = 1, cc do
    local ok_g, c = pcall(function() return item:GetFusionCompByIndex(ci) end)
    if ok_g and c then
      local score = 0
      local has_sc = false
      local ok_all, all_tools = pcall(function() return c:GetToolList(false) end)
      if ok_all and type(all_tools) == "table" then
        for _, t in pairs(all_tools) do
          local ok_a, attrs = pcall(function() return t:GetAttrs() end)
          local nm = (ok_a and type(attrs) == "table" and attrs.TOOLS_Name) and tostring(attrs.TOOLS_Name) or ""
          if nm:sub(1, 11) == "SilenceCut_" then
            has_sc = true
            break
          end
        end
      end
      if has_sc then
        score = score + 100
      elseif _comp_has_custom_nodes(c) then
        score = score + 50
      end
      local ok_p, is_p = pcall(function() return c:GetData("SilenceCut.FM.Primed") end)
      local ok_sp, is_sp = pcall(function() return c:GetData("SilenceCut.SC.Primed") end)
      if (ok_p and is_p == true) or (ok_sp and is_sp == true) then
        score = score + 10
      end
      if score >= best_score then
        best_score = score
        best_comp = c
        best_idx = ci
      end
    end
  end

  return best_comp, best_idx
end

_commit_fusion_comp = function(item, comp, export_comp_path, verify_tool_names, tag, persist_comp_path)
  if not item or not comp then return comp, false, "no_item_or_comp" end

  pcall(function() comp:SetData("SilenceCut.FM.Primed", true) end)
  pcall(function() comp:SetData("SilenceCut.SC.Primed", true) end)
  pcall(function() comp:Save() end)
  wait_sec(0.05)

  local unique_path = _make_unique_comp_path(export_comp_path, tag or "commit")
  if not unique_path or #unique_path == 0 then
    return comp, false, "no_export_path"
  end

  local cc = 0
  local ok_cc, raw_cc = pcall(function() return item:GetFusionCompCount() end)
  if ok_cc and type(raw_cc) == "number" then cc = raw_cc end
  if cc <= 0 then return comp, false, "no_comp_count" end

  local _, comp_idx = _get_best_fusion_comp(item)
  if comp_idx <= 0 then comp_idx = 1 end

  local names_before = _get_fusion_comp_names(item)
  local before_set = {}
  for _, nm in ipairs(names_before) do before_set[tostring(nm)] = true end
  local orig_name = names_before[comp_idx] and tostring(names_before[comp_idx]) or nil

  local ok_ex, ex_res = pcall(function() return item:ExportFusionComp(unique_path, comp_idx) end)
  if not (ok_ex and ex_res == true) then
    _safe_remove_file(unique_path)
    return comp, false, "export_failed"
  end

  if not _safe_file_exists(unique_path) then
    _safe_remove_file(unique_path)
    return comp, false, "export_missing"
  end

  local ok_imp, imp_comp = pcall(function() return item:ImportFusionComp(unique_path) end)
  if not (ok_imp and imp_comp) then
    _safe_remove_file(unique_path)
    return comp, false, "import_failed"
  end

  local names_after = _get_fusion_comp_names(item)
  local new_name = nil
  for _, nm in ipairs(names_after) do
    local s = tostring(nm)
    if not before_set[s] then new_name = s end
  end
  if not new_name and #names_after > 0 then
    new_name = tostring(names_after[#names_after])
  end

  local loaded_comp = imp_comp
  if new_name and #new_name > 0 then
    local ok_ld, loaded = pcall(function() return item:LoadFusionCompByName(new_name) end)
    if ok_ld and loaded then loaded_comp = loaded end
  end

  if type(verify_tool_names) == "table" and #verify_tool_names > 0 then
    for _, req_name in ipairs(verify_tool_names) do
      local ok_ft, found_tool = pcall(function() return loaded_comp:FindTool(req_name) end)
      if not (ok_ft and found_tool) then
        _safe_remove_file(unique_path)
        if new_name and orig_name and new_name ~= orig_name then
          pcall(function() item:LoadFusionCompByName(orig_name) end)
          pcall(function() item:DeleteFusionCompByName(new_name) end)
        end
        return comp, false, "verify_missing:" .. tostring(req_name)
      end
    end
  end

  if new_name and #new_name > 0 then
    for _, old_nm in ipairs(names_before) do
      local os_nm = tostring(old_nm)
      if os_nm ~= new_name then
        pcall(function() item:DeleteFusionCompByName(os_nm) end)
      end
    end
  end

  -- Bug 3 fix: Rename imported comp back to original name when Resolve supports it,
  -- explicitly flush loaded_comp:Save() to project DB, and export persistent vault backup.
  if orig_name and #orig_name > 0 and new_name and new_name ~= orig_name and item.RenameFusionCompByName then
    local ok_rn, rn_res = pcall(function() return item:RenameFusionCompByName(new_name, orig_name) end)
    if ok_rn and rn_res == true then
      local ok_rl, reloaded = pcall(function() return item:LoadFusionCompByName(orig_name) end)
      if ok_rl and reloaded then loaded_comp = reloaded end
    end
  end

  pcall(function() loaded_comp:SetData("SilenceCut.FM.Primed", true) end)
  pcall(function() loaded_comp:SetData("SilenceCut.SC.Primed", true) end)
  pcall(function() loaded_comp:Save() end)
  wait_sec(0.05)

  if type(persist_comp_path) == "string" and #persist_comp_path > 0 then
    local _, final_idx = _get_best_fusion_comp(item)
    if final_idx <= 0 then final_idx = 1 end
    _safe_remove_file(persist_comp_path)
    pcall(function() item:ExportFusionComp(persist_comp_path, final_idx) end)
  end

  _safe_remove_file(unique_path)
  return loaded_comp, true, "committed"
end

_ensure_active_fusion_comp = function(item, base_comp_path, export_comp_path, skip_fm_cleanup)
  if not item then return nil, "no_item" end

  local cc = 0
  local ok_cc, raw_cc = pcall(function() return item:GetFusionCompCount() end)
  if ok_cc and type(raw_cc) == "number" then cc = raw_cc end

  local existing_comp, existing_idx = _get_best_fusion_comp(item)
  local has_custom = existing_comp and _comp_has_custom_nodes(existing_comp) or false

  if existing_comp then
    local ok_p, is_primed = pcall(function() return existing_comp:GetData("SilenceCut.FM.Primed") end)
    local ok_sp, is_sc_primed = pcall(function() return existing_comp:GetData("SilenceCut.SC.Primed") end)
    if (ok_p and is_primed == true) or (ok_sp and is_sc_primed == true) then
      return existing_comp, "already_primed"
    end
    if skip_fm_cleanup and has_custom then
      return existing_comp, "reuse_existing_custom"
    end
  end

  local saved_orig_tf = nil
  if existing_comp then
    local ok_tf, tf = pcall(function() return existing_comp:GetData("SilenceCut.FM.OrigEditTransform") end)
    if ok_tf and type(tf) == "table" then saved_orig_tf = tf end
    if not skip_fm_cleanup then
      pcall(function()
        existing_comp:Lock()
        _remove_frame_mask_nodes(existing_comp)
        existing_comp:Unlock()
      end)
      has_custom = _comp_has_custom_nodes(existing_comp)
    end
  end

  local had_seed = (cc > 0)
  if not existing_comp then
    local ok_a, c = pcall(function() return item:AddFusionComp() end)
    if ok_a and c then
      existing_comp = c
      existing_idx = 1
      had_seed = true
    end
  end

  local names_before = _get_fusion_comp_names(item)
  local before_set = {}
  for _, nm in ipairs(names_before) do before_set[tostring(nm)] = true end

  local import_src = nil
  local temp_export = nil
  local method = "add_fallback"

  if had_seed and export_comp_path and #export_comp_path > 0 then
    temp_export = _make_unique_comp_path(export_comp_path, "prime")
    local ok_ex, ex_res = pcall(function() return item:ExportFusionComp(temp_export, existing_idx > 0 and existing_idx or 1) end)
    if ok_ex and ex_res == true then
      import_src = temp_export
      method = "export_reimport"
    end
  end

  -- SAFETY GUARD: Never overwrite a comp with existing custom/SilenceCut nodes using empty base_comp_path.
  if not import_src and (not has_custom) and base_comp_path and #base_comp_path > 0 then
    import_src = base_comp_path
    method = "base_import"
  end

  local active_comp = nil
  if import_src then
    local ok_imp, imp_comp = pcall(function() return item:ImportFusionComp(import_src) end)
    if ok_imp and imp_comp then
      active_comp = imp_comp
      local names_after = _get_fusion_comp_names(item)
      local new_name = nil
      for _, nm in ipairs(names_after) do
        local s = tostring(nm)
        if not before_set[s] then
          new_name = s
        end
      end
      if not new_name and #names_after > 0 then
        new_name = tostring(names_after[#names_after])
      end
      if new_name and #new_name > 0 then
        local ok_ld, loaded = pcall(function() return item:LoadFusionCompByName(new_name) end)
        if ok_ld and loaded then active_comp = loaded end
        for _, old_nm in ipairs(names_before) do
          local os = tostring(old_nm)
          if os ~= new_name then
            pcall(function() item:DeleteFusionCompByName(os) end)
          end
        end
      end
    end
  end

  if temp_export then _safe_remove_file(temp_export) end

  if not active_comp then
    active_comp = existing_comp
    method = has_custom and "preserve_existing" or "add_fallback"
  end

  if active_comp then
    if saved_orig_tf then
      pcall(function() active_comp:SetData("SilenceCut.FM.OrigEditTransform", saved_orig_tf) end)
    end
    if method ~= "add_fallback" then
      pcall(function() active_comp:SetData("SilenceCut.FM.Primed", true) end)
      pcall(function() active_comp:SetData("SilenceCut.SC.Primed", true) end)
    end
  end

  return active_comp, method
end

local function handle_apply_frame_mask(payload)
  local pm, proj, _, tl = get_context()
  if not proj or not tl then
    error("Active project or timeline unavailable.")
  end

  local track_idx = math.max(1, math.floor(safe_num(payload.trackIndex, 2)))
  local scope = safe_str(payload.scope, "marked_range")
  local use_mark = (payload.useMarkInOut == true) or (scope == "marked_range")
  local clip_indices = type(payload.clipIndices) == "table" and payload.clipIndices or {}
  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), safe_num(payload.fps, 24.0))
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)

  local tl_width = math.max(320, math.floor(safe_num(tl:GetSetting("timelineResolutionWidth"), 1920)))
  local tl_height = math.max(240, math.floor(safe_num(tl:GetSetting("timelineResolutionHeight"), 1080)))
  local tl_aspect = tl_width / math.max(1, tl_height)

  local mask_tool_id = safe_str(payload.fusionMaskTool, "RectangleMask")
  if mask_tool_id ~= "EllipseMask" then mask_tool_id = "RectangleMask" end
  local mask_w = safe_num(payload.maskWidth, 0.45)
  local mask_h = safe_num(payload.maskHeight, 0.80)
  local raw_mask_w = safe_num(payload.rawMaskWidth, 1.0)
  local raw_mask_h = safe_num(payload.rawMaskHeight, 1.0)
  local fit_to_source = (payload.fitToSourceAspect == true)
  local obs_split_preset = (payload.obsSplitPreset == true)
  local src_crop_enabled = (payload.sourceCropEnabled == true)
  local src_crop_l = math.max(0.0, math.min(0.95, safe_num(payload.sourceCropLeft, 0.0)))
  local src_crop_r = math.max(0.0, math.min(0.95, safe_num(payload.sourceCropRight, 0.0)))
  local src_crop_t = math.max(0.0, math.min(0.95, safe_num(payload.sourceCropTop, 0.0)))
  local src_crop_b = math.max(0.0, math.min(0.95, safe_num(payload.sourceCropBottom, 0.0)))
  local corner_r = safe_num(payload.cornerRadius, 1.0)
  local soft_edge = safe_num(payload.softEdge, 0.001)
  local inner_cx = safe_num(payload.innerCenterX, 0.5)
  local inner_cy = safe_num(payload.innerCenterY, 0.5)
  local inner_zoom = safe_num(payload.innerZoom, 1.0)
  local place_cx = safe_num(payload.placeCenterX, 0.84)
  local place_cy = safe_num(payload.placeCenterY, 0.24)
  local outer_scale = safe_num(payload.outerScale, 0.34)

  local border_enabled = (payload.borderEnabled == true)
  local border_w = safe_num(payload.borderWidth, 0.003)
  local border_rgb = type(payload.borderRGB) == "table" and payload.borderRGB or { 1.0, 1.0, 1.0 }
  local border_opacity = safe_num(payload.borderOpacity, 0.95)

  local shadow_enabled = (payload.shadowEnabled == true)
  local shadow_opacity = safe_num(payload.shadowOpacity, 0.45)
  local shadow_blur = safe_num(payload.shadowBlur, 0.035)
  local shadow_ox = safe_num(payload.shadowOffsetX, 0.5)
  local shadow_oy = safe_num(payload.shadowOffsetY, 0.485)

  local anim_enabled = (payload.animationEnabled == true)
  local anim_style = safe_str(payload.animationStyle, "pop_scale")
  local pop_in_sec = math.max(0.05, safe_num(payload.popInSec, 0.35))
  local pop_out_sec = math.max(0.05, safe_num(payload.popOutSec, 0.30))
  local base_comp_path = safe_str(payload.baseCompPath, "")
  local export_comp_path = safe_str(payload.exportCompPath, "")
  local persist_comp_dir = safe_str(payload.persistCompDir, "")

  -- Read Mark In/Out from Resolve if requested
  local has_mark = false
  local in_abs = nil
  local out_abs = nil
  if use_mark then
    if payload.markInSec ~= nil and payload.markOutSec ~= nil and safe_num(payload.markOutSec, 0) > safe_num(payload.markInSec, 0) then
      has_mark = true
      in_abs = tl_start_frame + math.floor(safe_num(payload.markInSec, 0) * tl_fps + 0.5)
      out_abs = tl_start_frame + math.floor(safe_num(payload.markOutSec, 0) * tl_fps + 0.5)
    else
      local mio = _get_mark_in_out_info(tl, tl_fps, tl_start_frame)
      if mio.has_mark_in_out then
        has_mark = true
        in_abs = mio.mark_in_frame
        out_abs = mio.mark_out_frame
      end
    end
  end

  local v_items = tl:GetItemListInTrack("video", track_idx) or {}
  if #v_items == 0 then
    error("No video clips found on Track V" .. tostring(track_idx))
  end

  local target_set = {}
  if scope == "selected_clips" and #clip_indices > 0 then
    for _, c_idx in ipairs(clip_indices) do
      target_set[math.floor(safe_num(c_idx, -1)) + 1] = true
    end
  elseif scope == "marked_range" and has_mark and in_abs and out_abs then
    for idx, item in ipairs(v_items) do
      local sf = safe_num(item:GetStart(), tl_start_frame)
      local ef = safe_num(item:GetEnd(), tl_start_frame)
      if ef > in_abs and sf < out_abs then
        target_set[idx] = true
      end
    end
  elseif #clip_indices > 0 then
    for _, c_idx in ipairs(clip_indices) do
      target_set[math.floor(safe_num(c_idx, -1)) + 1] = true
    end
  else
    for idx = 1, #v_items do target_set[idx] = true end
  end

  local applied = 0
  local skipped = 0
  local last_err = nil
  local applied_items = json.arr({})

  for idx, item in ipairs(v_items) do
    if target_set[idx] then
      local comp, primed_method = _ensure_active_fusion_comp(item, base_comp_path, export_comp_path)

      if comp then
        local clip_start_abs = safe_num(item:GetStart(), tl_start_frame)
        local clip_end_abs = safe_num(item:GetEnd(), clip_start_abs + 1)
        local clip_len_frames = math.max(1, math.floor(clip_end_abs - clip_start_abs))

        local render_start = 0
        local render_end = clip_len_frames
        local ok_ca, cattrs = pcall(function() return comp:GetAttrs() end)
        if ok_ca and type(cattrs) == "table" then
          local rs = cattrs.COMPN_RenderStart or cattrs.COMPN_GlobalStart
          local re = cattrs.COMPN_RenderEnd or cattrs.COMPN_GlobalEnd
          if type(rs) == "number" then render_start = math.floor(rs + 0.5) end
          if type(re) == "number" and re >= render_start then
            render_end = math.floor(re + 0.5)
          else
            render_end = render_start + clip_len_frames
          end
        end
        if render_end < render_start + clip_len_frames then
          render_end = render_start + clip_len_frames
        end

        -- Compute active window inside this clip (supports partial Mark In/Out on a long single clip,
        -- scaled proportionally to render_span so retimed/speed-changed clips stay in sync!)
        local active_start = render_start
        local active_end = render_end
        local is_partial_subrange = false
        local render_span = math.max(1, render_end - render_start)
        local retime_ratio = render_span / math.max(1, clip_len_frames)
        if has_mark and in_abs and out_abs then
          if in_abs > clip_start_abs + 4 then
            active_start = render_start + math.floor((in_abs - clip_start_abs) * retime_ratio + 0.5)
            is_partial_subrange = true
          end
          if out_abs < clip_end_abs - 4 then
            active_end = render_start + math.floor((out_abs - clip_start_abs) * retime_ratio + 0.5)
            is_partial_subrange = true
          end
          if active_end <= active_start + 2 then
            active_start = render_start
            active_end = render_end
            is_partial_subrange = false
          end
        end

        -- Neutralize any Edit-page Transform (e.g. Zoom 0.820) so it does not shrink or pull
        -- the Fusion circle toward screen center; save original values for clean 1-click Undo.
        local orig_tf = _get_edit_transform(item)
        if _is_non_identity_edit_transform(orig_tf) then
          local ok_prev, prev_saved = pcall(function() return comp:GetData("SilenceCut.FM.OrigEditTransform") end)
          if not (ok_prev and type(prev_saved) == "table") then
            pcall(function() comp:SetData("SilenceCut.FM.OrigEditTransform", orig_tf) end)
          end
          _reset_edit_transform(item)
        end

        pcall(function() comp:Lock() end)
        local ok_build, build_err = pcall(function()
          -- Idempotently clean any previous SilenceCut Frame & Mask nodes
          _remove_frame_mask_nodes(comp)

          local media_out = comp:FindTool("MediaOut1") or _find_fusion_tool_by_id(comp, "MediaOut")
          if not media_out then error("MediaOut1 not found in Fusion comp") end

          -- Golden topology invariant: MediaIn1 -> [SilenceCut_FM_*] -> SilenceCut_DynamicZoom -> MediaOut1.
          -- If Dynamic Zoom already exists on this clip, splice Frame & Mask UPSTREAM of it and force Edges=0 (Canvas).
          local dz_tool = comp:FindTool("SilenceCut_DynamicZoom")
          local m_in = media_out:FindMainInput(1)
          local target_downstream_in = m_in
          local upstream_out = nil
          if dz_tool then
            local dz_in = dz_tool:FindMainInput(1)
            if dz_in then
              target_downstream_in = dz_in
              upstream_out = dz_in:GetConnectedOutput()
            end
            pcall(function() dz_tool:SetInput("Edges", 0) end)
            if m_in then
              local dz_out = dz_tool:FindMainOutput(1)
              if dz_out and m_in:GetConnectedOutput() ~= dz_out then
                m_in:ConnectTo(dz_out)
              end
            end
          else
            if m_in then upstream_out = m_in:GetConnectedOutput() end
          end

          -- Golden topology invariant with Screen Focus:
          -- MediaIn1 -> [FM_SourceCrop] -> FM_InnerXF -> [SilenceCut_SF_*] -> FM_Cutout -> [FM_Border] -> FM_PlaceXF -> [FM_Shadow] -> [DynamicZoom] -> MediaOut1.
          -- If Screen Focus already exists on this clip, unwrap its upstream so FM_SourceCrop/FM_InnerXF sit before SF_* and FM_Cutout clips SF_* inside the macOS screen box.
          local existing_sf_first = comp:FindTool("SilenceCut_SF_DimMerge")
            or comp:FindTool("SilenceCut_SF_BorderMerge")
            or comp:FindTool("SilenceCut_SF_ZoomXF")
          local existing_sf_tail = comp:FindTool("SilenceCut_SF_RangeMix")
            or comp:FindTool("SilenceCut_SF_ZoomXF")
            or comp:FindTool("SilenceCut_SF_BorderMerge")
            or comp:FindTool("SilenceCut_SF_DimMerge")
          if existing_sf_first and existing_sf_tail then
            local sf_in = existing_sf_first:FindMainInput(1)
            local sf_up = sf_in and sf_in:GetConnectedOutput() or nil
            if sf_up then upstream_out = sf_up end
          end

          if not upstream_out then
            local media_in = comp:FindTool("MediaIn1") or _find_fusion_tool_by_id(comp, "MediaIn")
            if media_in then upstream_out = media_in:FindMainOutput(1) end
          end
          if not upstream_out then error("No upstream MediaIn output found") end

          -- Detect clip's native pixel resolution (e.g. 3840x1080 OBS dual-recording or 2560x1664 MacBook)
          local src_w, src_h = nil, nil
          local mpi = item:GetMediaPoolItem()
          local props = mpi and mpi:GetClipProperty() or nil
          if type(props) == "table" and props["Resolution"] then
            local rw, rh = tostring(props["Resolution"]):match("(%d+)%s*[xX×]%s*(%d+)")
            src_w, src_h = tonumber(rw), tonumber(rh)
          end
          if not (src_w and src_h and src_w > 0 and src_h > 0) then
            local mi = comp:FindTool("MediaIn1") or _find_fusion_tool_by_id(comp, "MediaIn")
            if mi then
              local ok_ma, mattrs = pcall(function() return mi:GetAttrs() end)
              if ok_ma and type(mattrs) == "table" then
                src_w = tonumber(mattrs.TOOLI_ImageWidth)
                src_h = tonumber(mattrs.TOOLI_ImageHeight)
              end
            end
          end

          local eff_w = src_w or tl_width
          local eff_h = src_h or tl_height
          local inner_input_out = upstream_out
          local clip_src_crop_enabled = src_crop_enabled
          -- Built-in OBS 3840x1080 split presets assume an ultrawide 32:9 canvas (aspect >= 2.4).
          -- Skip split-crop automatically on 16:9 clips / Compound Clips so faces are never cut in half.
          if clip_src_crop_enabled and obs_split_preset and eff_w > 0 and eff_h > 0 and (eff_w / eff_h) < 2.4 then
            clip_src_crop_enabled = false
          end

          -- 0. Optional Step-1 Source Crop (GPU Crop node before mask/transform)
          -- Isolates e.g. right-half macOS screen or left-half facecam from 3840x1080 OBS clips.
          if clip_src_crop_enabled and eff_w > 0 and eff_h > 0 then
            local cw_frac = math.max(0.05, 1.0 - src_crop_l - src_crop_r)
            local ch_frac = math.max(0.05, 1.0 - src_crop_t - src_crop_b)
            local x_off = math.max(0, math.floor(src_crop_l * eff_w + 0.5))
            local y_off = math.max(0, math.floor(src_crop_b * eff_h + 0.5))
            -- Snap offsets to even pixels (preserves 4:2:0 chroma alignment) and match timeline parity
            -- so centering on ClearBG never introduces a 0.5-pixel subpixel blur across UI text.
            if eff_w >= 32 and (x_off % 2 ~= 0) then x_off = math.max(0, x_off - 1) end
            if eff_h >= 32 and (y_off % 2 ~= 0) then y_off = math.max(0, y_off - 1) end
            local crop_w = math.max(16, math.min(eff_w - x_off, math.floor(cw_frac * eff_w + 0.5)))
            local crop_h = math.max(16, math.min(eff_h - y_off, math.floor(ch_frac * eff_h + 0.5)))
            if crop_w % 2 ~= tl_width % 2 then
              if x_off + crop_w + 1 <= eff_w then
                crop_w = crop_w + 1
              elseif crop_w > 16 then
                crop_w = crop_w - 1
              end
            end
            if crop_h % 2 ~= tl_height % 2 then
              if y_off + crop_h + 1 <= eff_h then
                crop_h = crop_h + 1
              elseif crop_h > 16 then
                crop_h = crop_h - 1
              end
            end

            local scrop = comp:AddTool("Crop", -32768, -32768)
            if not scrop then error("Failed to add SilenceCut_FM_SourceCrop") end
            pcall(function() scrop:SetAttrs({ TOOLS_Name = "SilenceCut_FM_SourceCrop" }) end)
            scrop:FindMainInput(1):ConnectTo(upstream_out)
            pcall(function() scrop:SetInput("KeepCentered", 0) end)
            pcall(function() scrop:SetInput("KeepAspect", 0) end)
            pcall(function() scrop:SetInput("XOffset", x_off) end)
            pcall(function() scrop:SetInput("YOffset", y_off) end)
            pcall(function() scrop:SetInput("XSize", crop_w) end)
            pcall(function() scrop:SetInput("YSize", crop_h) end)
            inner_input_out = scrop:FindMainOutput(1)
            eff_w = crop_w
            eff_h = crop_h
          end

          -- 1. Inner pan & zoom Transform (shifts face/screen inside fixed shape mask).
          -- Kept as topological anchor for Screen Focus; snap exact identity when untouched to prevent sub-pixel drift.
          local inner_xf = comp:AddTool("Transform", -32768, -32768)
          if not inner_xf then error("Failed to add SilenceCut_FM_InnerXF") end
          pcall(function() inner_xf:SetAttrs({ TOOLS_Name = "SilenceCut_FM_InnerXF" }) end)
          inner_xf:FindMainInput(1):ConnectTo(inner_input_out)
          local is_inner_identity = (math.abs(inner_cx - 0.5) < 0.0001) and (math.abs(inner_cy - 0.5) < 0.0001) and (math.abs(inner_zoom - 1.0) < 0.0001)
          pcall(function() inner_xf:SetInput("Center", is_inner_identity and { 0.5, 0.5 } or { inner_cx, inner_cy }) end)
          pcall(function() inner_xf:SetInput("Size", is_inner_identity and 1.0 or inner_zoom) end)
          pcall(function() inner_xf:SetInput("Edges", 0) end)
          _set_lanczos_filter(inner_xf)

          -- Auto-fit RectangleMask & Merge scale to the cropped/source pixel dimensions so
          -- Fusion Merge scales the cropped screen cleanly into the timeline canvas and
          -- the 4 rounded corners hug the exact cropped edges on any timeline resolution.
          local clip_type_low = type(props) == "table" and string.lower(safe_str(props["Type"], "")) or ""
          local clip_fp_low = type(props) == "table" and string.lower(safe_str(props["File Path"], "")) or ""
          local is_still_img = (clip_type_low == "still")
            or (clip_fp_low:match("%.png$") ~= nil)
            or (clip_fp_low:match("%.jpe?g$") ~= nil)
            or (clip_fp_low:match("%.webp$") ~= nil)
            or (clip_fp_low:match("%.heic$") ~= nil)
            or (clip_fp_low:match("%.heif$") ~= nil)
            or (clip_fp_low:match("%.tiff?$") ~= nil)
            or (clip_fp_low:match("%.bmp$") ~= nil)
            or (clip_fp_low:match("%.gif$") ~= nil)

          local eff_mask_w = mask_w
          local eff_mask_h = mask_h
          local fit_merge_scale = 1.0
          if eff_w and eff_h and eff_w > 0 and eff_h > 0 then
            if clip_src_crop_enabled or is_still_img or (fit_to_source and mask_tool_id == "RectangleMask") then
              fit_merge_scale = math.min(tl_width / eff_w, tl_height / eff_h)
            end
            if fit_to_source and mask_tool_id == "RectangleMask" then
              local clip_aspect = eff_w / eff_h
              if tl_aspect >= clip_aspect then
                eff_mask_w = math.max(0.10, math.min(1.0, (clip_aspect / tl_aspect) * raw_mask_w))
                eff_mask_h = math.max(0.10, math.min(1.0, raw_mask_h))
              else
                eff_mask_w = math.max(0.10, math.min(1.0, raw_mask_w))
                eff_mask_h = math.max(0.10, math.min(1.0, (tl_aspect / clip_aspect) * raw_mask_h))
              end
            end
          end

          -- ALWAYS fold outer_scale & placement directly into SilenceCut_FM_Cutout / Shape / Border
          -- and keep SilenceCut_FM_PlaceXF at exact identity (1.0x @ 0.5, 0.5, Pivot={place_cx, place_cy})
          -- during the entire static hold phase. Because Merge(EffectMask) breaks Fusion concatenation,
          -- this eliminates double-resampling blur on 1px macOS UI text EVEN when Pop-In/Pop-Out is enabled.
          local is_static_placement = not (anim_enabled and anim_style ~= "none" and (active_end - active_start) >= 6)
          local cutout_cx = place_cx
          local cutout_cy = place_cy
          local cutout_scale = fit_merge_scale * outer_scale
          local shape_w = eff_mask_w * outer_scale
          local shape_h = eff_mask_h * outer_scale
          local shape_soft = soft_edge * outer_scale
          local border_w_eff = border_w * outer_scale
          local border_soft_eff = 0.0008 * outer_scale

          -- 2. Shape Mask (RectangleMask with CornerRadius or EllipseMask)
          local shape = comp:AddTool(mask_tool_id, -32768, -32768)
          if not shape then error("Failed to add " .. mask_tool_id) end
          pcall(function() shape:SetAttrs({ TOOLS_Name = "SilenceCut_FM_Shape" }) end)
          pcall(function() shape:SetInput("Center", { cutout_cx, cutout_cy }) end)
          pcall(function() shape:SetInput("Width", shape_w) end)
          pcall(function() shape:SetInput("Height", shape_h) end)
          if mask_tool_id == "RectangleMask" then
            pcall(function() shape:SetInput("CornerRadius", corner_r) end)
          end
          pcall(function() shape:SetInput("SoftEdge", shape_soft) end)
          pcall(function() shape:SetInput("Solid", 1) end)

          -- 3. Transparent 32-bit float canvas pinned to exact timeline resolution + masked Merge cutout
          -- (Depth=4 preserves full 10-bit/float color fidelity; numeric Lanczos=8 prevents scaling softness)
          local clear_bg = comp:AddTool("Background", -32768, -32768)
          if not clear_bg then error("Failed to add SilenceCut_FM_ClearBG") end
          pcall(function() clear_bg:SetAttrs({ TOOLS_Name = "SilenceCut_FM_ClearBG" }) end)
          pcall(function() clear_bg:SetInput("UseFrameFormatSettings", 0) end)
          pcall(function() clear_bg:SetInput("Depth", 4) end)
          pcall(function() clear_bg:SetInput("Width", tl_width) end)
          pcall(function() clear_bg:SetInput("Height", tl_height) end)
          pcall(function() clear_bg:SetInput("TopLeftRed", 0.0) end)
          pcall(function() clear_bg:SetInput("TopLeftGreen", 0.0) end)
          pcall(function() clear_bg:SetInput("TopLeftBlue", 0.0) end)
          pcall(function() clear_bg:SetInput("TopLeftAlpha", 0.0) end)

          local cutout = comp:AddTool("Merge", -32768, -32768)
          if not cutout then error("Failed to add SilenceCut_FM_Cutout") end
          pcall(function() cutout:SetAttrs({ TOOLS_Name = "SilenceCut_FM_Cutout" }) end)
          cutout:FindMainInput(1):ConnectTo(clear_bg:FindMainOutput(1))
          if existing_sf_first and existing_sf_tail then
            -- Splice existing Screen Focus chain inside Frame & Mask: FM_InnerXF -> [SF_*] -> FM_Cutout
            local inner_out = inner_xf:FindMainOutput(1)
            pcall(function() existing_sf_first:FindMainInput(1):ConnectTo(inner_out) end)
            local sf_rmix = comp:FindTool("SilenceCut_SF_RangeMix")
            if sf_rmix then
              local rmix_in = sf_rmix:FindMainInput(1)
              if rmix_in then pcall(function() rmix_in:ConnectTo(inner_out) end) end
            end
            cutout:FindMainInput(2):ConnectTo(existing_sf_tail:FindMainOutput(1))
          else
            cutout:FindMainInput(2):ConnectTo(inner_xf:FindMainOutput(1))
          end
          _set_lanczos_filter(cutout)
          pcall(function() cutout:SetInput("Center", { cutout_cx, cutout_cy }) end)
          if math.abs(cutout_scale - 1.0) > 0.0005 then
            pcall(function() cutout:SetInput("Size", cutout_scale) end)
          end
          local cutout_mask_in = _find_tool_input(cutout, "EffectMask")
          if cutout_mask_in then
            cutout_mask_in:ConnectTo(shape:FindMainOutput(1))
          end

          local current_out = cutout:FindMainOutput(1)

          -- 4. Optional Border / Outline Ring (32-bit float)
          if border_enabled and border_w > 0.0001 then
            local b_shape = comp:AddTool(mask_tool_id, -32768, -32768)
            local border_bg = comp:AddTool("Background", -32768, -32768)
            local b_merge = comp:AddTool("Merge", -32768, -32768)
            if b_shape and border_bg and b_merge then
              pcall(function() b_shape:SetAttrs({ TOOLS_Name = "SilenceCut_FM_BorderShape" }) end)
              pcall(function() border_bg:SetAttrs({ TOOLS_Name = "SilenceCut_FM_BorderBG" }) end)
              pcall(function() b_merge:SetAttrs({ TOOLS_Name = "SilenceCut_FM_BorderMerge" }) end)

              pcall(function() b_shape:SetInput("Center", { cutout_cx, cutout_cy }) end)
              pcall(function() b_shape:SetInput("Width", shape_w) end)
              pcall(function() b_shape:SetInput("Height", shape_h) end)
              if mask_tool_id == "RectangleMask" then
                pcall(function() b_shape:SetInput("CornerRadius", corner_r) end)
              end
              pcall(function() b_shape:SetInput("Solid", 0) end)
              pcall(function() b_shape:SetInput("BorderWidth", border_w_eff) end)
              pcall(function() b_shape:SetInput("SoftEdge", border_soft_eff) end)

              pcall(function() border_bg:SetInput("UseFrameFormatSettings", 0) end)
              pcall(function() border_bg:SetInput("Depth", 4) end)
              pcall(function() border_bg:SetInput("Width", tl_width) end)
              pcall(function() border_bg:SetInput("Height", tl_height) end)
              pcall(function() border_bg:SetInput("TopLeftRed", tonumber(border_rgb[1]) or 1.0) end)
              pcall(function() border_bg:SetInput("TopLeftGreen", tonumber(border_rgb[2]) or 1.0) end)
              pcall(function() border_bg:SetInput("TopLeftBlue", tonumber(border_rgb[3]) or 1.0) end)
              pcall(function() border_bg:SetInput("TopLeftAlpha", border_opacity) end)

              b_merge:FindMainInput(1):ConnectTo(current_out)
              b_merge:FindMainInput(2):ConnectTo(border_bg:FindMainOutput(1))
              _set_lanczos_filter(b_merge)
              local bm_mask = _find_tool_input(b_merge, "EffectMask")
              if bm_mask then bm_mask:ConnectTo(b_shape:FindMainOutput(1)) end
              current_out = b_merge:FindMainOutput(1)
            end
          end

          -- 5. Outer Screen Placement Transform (+ optional smooth Pop-In / Pop-Out)
          -- Placement & outer_scale are already baked into Cutout, so PlaceXF stays at exact identity
          -- (Center={0.5, 0.5}, Size=1.0) during the entire hold phase and pivots around {place_cx, place_cy}.
          local place_xf = comp:AddTool("Transform", -32768, -32768)
          if not place_xf then error("Failed to add SilenceCut_FM_PlaceXF") end
          pcall(function() place_xf:SetAttrs({ TOOLS_Name = "SilenceCut_FM_PlaceXF" }) end)
          place_xf:FindMainInput(1):ConnectTo(current_out)
          pcall(function() place_xf:SetInput("Center", { 0.5, 0.5 }) end)
          pcall(function() place_xf:SetInput("Pivot", { place_cx, place_cy }) end)
          pcall(function() place_xf:SetInput("Size", 1.0) end)
          pcall(function() place_xf:SetInput("Edges", 0) end)
          _set_lanczos_filter(place_xf)

          if not is_static_placement then
            local in_f = math.max(2, math.floor(pop_in_sec * tl_fps + 0.5))
            local out_f = math.max(2, math.floor(pop_out_sec * tl_fps + 0.5))
            local span = active_end - active_start
            if in_f + out_f > span - 2 then
              in_f = math.max(1, math.floor(span * 0.4))
              out_f = math.max(1, math.floor(span * 0.4))
            end

            local start_ratio = (anim_style == "smooth_zoom") and 0.82 or 0.0
            local h_in = in_f * 0.42
            local h_out = out_f * 0.42
            local kf = {}
            kf[active_start] = { start_ratio, RH = { h_in, 0.0 } }
            kf[active_start + in_f] = { 1.0, LH = { -h_in, 0.0 }, RH = { 0.0, 0.0 } }
            kf[active_end - out_f] = { 1.0, LH = { 0.0, 0.0 }, RH = { h_out, 0.0 } }
            kf[active_end] = { start_ratio, LH = { -h_out, 0.0 } }

            pcall(function()
              local sp = comp:BezierSpline()
              if sp then
                place_xf.Size = sp
                sp:SetKeyFrames(kf)
              end
            end)
          end

          local final_out = place_xf:FindMainOutput(1)

          -- 6. Optional Soft Drop Shadow (applied AFTER PlaceXF so full-bleed macOS 13" frames
          -- never clip their shadow and ShadowOffset/Softness match screen space 1:1)
          if shadow_enabled and shadow_opacity > 0.01 then
            local sh = comp:AddTool("Shadow", -32768, -32768)
            if sh then
              pcall(function() sh:SetAttrs({ TOOLS_Name = "SilenceCut_FM_Shadow" }) end)
              sh:FindMainInput(1):ConnectTo(final_out)
              pcall(function() sh:SetInput("ShadowOffset", { shadow_ox, shadow_oy }) end)
              pcall(function() sh:SetInput("Softness", shadow_blur) end)
              pcall(function() sh:SetInput("Red", 0.0) end)
              pcall(function() sh:SetInput("Green", 0.0) end)
              pcall(function() sh:SetInput("Blue", 0.0) end)
              pcall(function() sh:SetInput("Alpha", shadow_opacity) end)
              final_out = sh:FindMainOutput(1)
            end
          end

          -- 7. If Mark In/Out targets only a sub-window of a single long clip, Dissolve cleanly!
          if is_partial_subrange then
            local mix = comp:AddTool("Dissolve", -32768, -32768)
            if mix then
              pcall(function() mix:SetAttrs({ TOOLS_Name = "SilenceCut_FM_RangeMix" }) end)
              mix:FindMainInput(1):ConnectTo(upstream_out)
              mix:FindMainInput(2):ConnectTo(final_out)
              local mkf = {}
              mkf[math.max(render_start, active_start - 1)] = { 0.0 }
              mkf[active_start] = { 1.0 }
              mkf[active_end] = { 1.0 }
              mkf[math.min(render_end, active_end + 1)] = { 0.0 }
              pcall(function()
                local msp = comp:BezierSpline()
                if msp then
                  mix.Mix = msp
                  msp:SetKeyFrames(mkf)
                end
              end)
              final_out = mix:FindMainOutput(1)
            end
          end

          target_downstream_in:ConnectTo(final_out)
        end)
        pcall(function() comp:Unlock() end)

        local persist_comp_path = nil
        if #persist_comp_dir > 0 then
          persist_comp_path = persist_comp_dir .. "/v" .. tostring(track_idx) .. "_c" .. tostring(idx - 1) .. ".comp"
        end
        local commit_status = "skipped"
        if ok_build then
          local committed_comp, _, c_status = _commit_fusion_comp(
            item,
            comp,
            export_comp_path,
            { "SilenceCut_FM_Shape", "SilenceCut_FM_PlaceXF" },
            "fm",
            persist_comp_path
          )
          if committed_comp then comp = committed_comp end
          commit_status = tostring(c_status or "unknown")
        end

        local cc_after = 0
        pcall(function() cc_after = item:GetFusionCompCount() or 0 end)
        http_request("POST", "/bridge/debug", {
          event = "apply_frame_mask_clip",
          clip_index = idx - 1,
          clip_name = safe_str(item:GetName(), ""),
          primed_method = primed_method,
          commit_status = commit_status,
          comp_count_after = cc_after,
          tl_width = tl_width,
          tl_height = tl_height,
          render_start = render_start,
          render_end = render_end,
          is_partial_subrange = is_partial_subrange,
          ok_build = ok_build,
          err = ok_build and "" or tostring(build_err),
        })

        if ok_build then
          applied = applied + 1
          local s_f = safe_num(item:GetStart(), tl_start_frame)
          local e_f = safe_num(item:GetEnd(), tl_start_frame)
          applied_items[#applied_items + 1] = {
            clip_index = idx - 1,
            name = safe_str(item:GetName(), ""),
            tl_start = math.max(0.0, (s_f - tl_start_frame) / tl_fps),
            tl_end = math.max(0.0, (e_f - tl_start_frame) / tl_fps),
            comp_path = persist_comp_path or "",
          }
        else
          skipped = skipped + 1
          last_err = tostring(build_err)
        end
      else
        skipped = skipped + 1
        last_err = "_ensure_active_fusion_comp() returned nil"
      end
      wait_sec(0.01)
    end
  end

  if applied == 0 then
    error(
      "Could not apply Frame & Mask to any clip on Track V"
        .. tostring(track_idx)
        .. (last_err and (" (" .. tostring(last_err) .. ")") or "")
    )
  end

  local project_saved = false
  if pm and pm.SaveProject then
    local ok_sp, res_sp = pcall(function() return pm:SaveProject() end)
    project_saved = (ok_sp and res_sp == true)
  end

  return {
    timeline_name = safe_str(tl:GetName(), ""),
    track_index = track_idx,
    applied_clips = applied,
    skipped_clips = skipped,
    scoped_to_mark_in_out = has_mark,
    project_saved = project_saved,
    applied_items = applied_items,
  }
end

local function handle_remove_frame_mask(payload)
  local pm, proj, _, tl = get_context()
  if not proj or not tl then
    error("Active project or timeline unavailable.")
  end

  local track_idx = math.max(1, math.floor(safe_num(payload.trackIndex, 2)))
  local clip_indices = type(payload.clipIndices) == "table" and payload.clipIndices or {}
  local export_comp_path = safe_str(payload.exportCompPath, "")
  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local use_range, range_start_f, range_end_f = _resolve_range_frames(tl, payload, tl_fps, tl_start_frame)
  local v_items = tl:GetItemListInTrack("video", track_idx) or {}
  local target_set = {}
  if #clip_indices > 0 then
    for _, c_idx in ipairs(clip_indices) do
      target_set[math.floor(safe_num(c_idx, -1)) + 1] = true
    end
  elseif use_range then
    for idx, it in ipairs(v_items) do
      if _item_overlaps_frame_range(it, range_start_f, range_end_f) then
        target_set[idx] = true
      end
    end
  else
    for idx = 1, #v_items do target_set[idx] = true end
  end

  local removed = 0
  local removed_clip_indices = json.arr({})
  for idx, item in ipairs(v_items) do
    if target_set[idx] then
      local ok_cc, cc = pcall(function() return item:GetFusionCompCount() end)
      if ok_cc and type(cc) == "number" and cc > 0 then
        local clip_cleaned = false
        local last_cleaned_comp = nil
        for ci = 1, cc do
          local ok_g, comp = pcall(function() return item:GetFusionCompByIndex(ci) end)
          if ok_g and comp then
            pcall(function() comp:Lock() end)
            local ok_r, did_r = pcall(_remove_frame_mask_nodes, comp)
            pcall(function() comp:Unlock() end)
            if ok_r and did_r == true then
              clip_cleaned = true
              last_cleaned_comp = comp
            end
            local ok_orig, orig_tf = pcall(function() return comp:GetData("SilenceCut.FM.OrigEditTransform") end)
            if ok_orig and type(orig_tf) == "table" then
              _set_edit_transform(item, orig_tf)
              pcall(function() comp:SetData("SilenceCut.FM.OrigEditTransform", nil) end)
            end
          end
        end
        if clip_cleaned then
          if last_cleaned_comp then
            _commit_fusion_comp(item, last_cleaned_comp, export_comp_path, {}, "rm_fm")
          end
          removed = removed + 1
          removed_clip_indices[#removed_clip_indices + 1] = idx - 1
        end
      end
      wait_sec(0.01)
    end
  end

  local project_saved = false
  if removed > 0 and pm and pm.SaveProject then
    local ok_sp, res_sp = pcall(function() return pm:SaveProject() end)
    project_saved = (ok_sp and res_sp == true)
  end

  return {
    timeline_name = safe_str(tl:GetName(), ""),
    track_index = track_idx,
    removed_clips = removed,
    removed_clip_indices = removed_clip_indices,
    project_saved = project_saved,
  }
end

local function handle_restore_frame_mask_comp(payload)
  local pm, proj, _, tl = get_context()
  if not proj or not tl then
    error("Active project or timeline unavailable.")
  end

  local track_idx = math.max(1, math.floor(safe_num(payload.trackIndex, 2)))
  local clip_idx = math.max(0, math.floor(safe_num(payload.clipIndex, 0)))
  local comp_path = safe_str(payload.compPath, "")
  if #comp_path == 0 or not _safe_file_exists(comp_path) then
    error("Persistent .comp backup file not found: " .. comp_path)
  end

  local v_items = tl:GetItemListInTrack("video", track_idx) or {}
  local item = v_items[clip_idx + 1]
  if not item then
    error("Clip index " .. tostring(clip_idx) .. " not found on Track V" .. tostring(track_idx))
  end

  local names_before = _get_fusion_comp_names(item)
  local before_set = {}
  for _, nm in ipairs(names_before) do before_set[tostring(nm)] = true end
  local orig_name = names_before[1] and tostring(names_before[1]) or nil

  local ok_imp, imp_comp = pcall(function() return item:ImportFusionComp(comp_path) end)
  if not (ok_imp and imp_comp) then
    error("Failed to restore Fusion comp from backup: " .. comp_path)
  end

  local names_after = _get_fusion_comp_names(item)
  local new_name = nil
  for _, nm in ipairs(names_after) do
    local s = tostring(nm)
    if not before_set[s] then new_name = s end
  end
  if not new_name and #names_after > 0 then
    new_name = tostring(names_after[#names_after])
  end

  local loaded_comp = imp_comp
  if new_name and #new_name > 0 then
    local ok_ld, loaded = pcall(function() return item:LoadFusionCompByName(new_name) end)
    if ok_ld and loaded then loaded_comp = loaded end
    for _, old_nm in ipairs(names_before) do
      local os_nm = tostring(old_nm)
      if os_nm ~= new_name then
        pcall(function() item:DeleteFusionCompByName(os_nm) end)
      end
    end
  end

  if orig_name and #orig_name > 0 and new_name and new_name ~= orig_name and item.RenameFusionCompByName then
    local ok_rn, rn_res = pcall(function() return item:RenameFusionCompByName(new_name, orig_name) end)
    if ok_rn and rn_res == true then
      local ok_rl, reloaded = pcall(function() return item:LoadFusionCompByName(orig_name) end)
      if ok_rl and reloaded then loaded_comp = reloaded end
    end
  end

  pcall(function() loaded_comp:SetData("SilenceCut.FM.Primed", true) end)
  pcall(function() loaded_comp:SetData("SilenceCut.SC.Primed", true) end)
  pcall(function() loaded_comp:Save() end)
  wait_sec(0.05)

  local project_saved = false
  if pm and pm.SaveProject then
    local ok_sp, res_sp = pcall(function() return pm:SaveProject() end)
    project_saved = (ok_sp and res_sp == true)
  end

  return {
    timeline_name = safe_str(tl:GetName(), ""),
    track_index = track_idx,
    clip_index = clip_idx,
    restored_clips = 1,
    project_saved = project_saved,
  }
end

local function _frames_to_timecode(total_frames, fps)
  local r_fps = math.max(1, math.floor(safe_num(fps, 24.0) + 0.5))
  local f_tot = math.max(0, math.floor(safe_num(total_frames, 0) + 0.5))
  local frames = f_tot % r_fps
  local total_sec = math.floor(f_tot / r_fps)
  local secs = total_sec % 60
  local mins = math.floor(total_sec / 60) % 60
  local hrs = math.floor(total_sec / 3600)
  return string.format("%02d:%02d:%02d:%02d", hrs, mins, secs, frames)
end

local function handle_export_frame_mask_stills(payload)
  local _, proj, _, tl = get_context()
  if not proj or not tl then
    error("Active project or timeline unavailable.")
  end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local v_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("video"), 1)))

  local track_idx = math.max(1, math.floor(safe_num(payload.trackIndex, 2)))
  local bg_track_idx = math.max(0, math.floor(safe_num(payload.bgTrackIndex, 0)))
  local sample_sec = math.max(0.0, safe_num(payload.sampleTimeSec, 0.0))
  local fg_path = safe_str(payload.fgPath, "")
  local bg_path = safe_str(payload.bgPath, "")

  local orig_tc = safe_str(tl:GetCurrentTimecode(), "")
  local orig_enabled = {}
  for i = 1, v_count do
    local ok_e, en = pcall(function() return tl:GetIsTrackEnabled("video", i) end)
    orig_enabled[i] = (not ok_e) or (en ~= false)
  end

  local target_frame = tl_start_frame + math.floor(sample_sec * tl_fps + 0.5)
  local target_tc = _frames_to_timecode(target_frame, tl_fps)
  local fg_ok = false
  local bg_ok = false
  local export_err = nil

  local bypassed_comps = {}
  local bypassed_transforms = {}
  local function _restore_bypassed()
    for _, rec in ipairs(bypassed_comps) do
      pcall(function()
        rec.comp:Lock()
        rec.m_in:ConnectTo(rec.prev_out)
        rec.comp:Unlock()
      end)
    end
    bypassed_comps = {}
    for _, trec in ipairs(bypassed_transforms) do
      _set_edit_transform(trec.item, trec.orig_tf)
    end
    bypassed_transforms = {}
  end

  if #fg_path > 0 then _safe_remove_file(fg_path) end
  if #bg_path > 0 then _safe_remove_file(bg_path) end

  local ok_run, run_err = pcall(function()
    pcall(function() tl:SetCurrentTimecode(target_tc) end)
    wait_sec(0.15)

    if #fg_path > 0 then
      -- Temporarily bypass existing SilenceCut_FM_* nodes AND Edit-page Transform
      -- (e.g. Zoom 0.820) on the sampled clip so Pull Live Frame previews the exact
      -- 1:1 raw MediaIn1 frame that Fusion receives.
      local track_items = tl:GetItemListInTrack("video", track_idx) or {}
      for _, it in ipairs(track_items) do
        local sf = safe_num(it:GetStart(), tl_start_frame)
        local ef = safe_num(it:GetEnd(), tl_start_frame)
        if target_frame >= sf - 1 and target_frame <= ef + 1 then
          local orig_tf = _get_edit_transform(it)
          if _is_non_identity_edit_transform(orig_tf) then
            _reset_edit_transform(it)
            bypassed_transforms[#bypassed_transforms + 1] = { item = it, orig_tf = orig_tf }
          end
          local ok_cc, cc = pcall(function() return it:GetFusionCompCount() end)
          if ok_cc and type(cc) == "number" and cc > 0 then
            local comp = _get_best_fusion_comp(it)
            if comp and #_find_frame_mask_tools(comp) > 0 then
              local media_out = comp:FindTool("MediaOut1") or _find_fusion_tool_by_id(comp, "MediaOut")
              local m_in = media_out and media_out:FindMainInput(1) or nil
              local prev_out = m_in and m_in:GetConnectedOutput() or nil
              local raw_up = _find_frame_mask_upstream(comp)
              if m_in and prev_out and raw_up and prev_out ~= raw_up then
                pcall(function()
                  comp:Lock()
                  m_in:ConnectTo(raw_up)
                  comp:Unlock()
                end)
                bypassed_comps[#bypassed_comps + 1] = { comp = comp, m_in = m_in, prev_out = prev_out }
              end
            end
          end
        end
      end

      for i = 1, v_count do
        pcall(function() tl:SetTrackEnable("video", i, i == track_idx) end)
      end
      wait_sec(0.12)
      local ok_ex, res_ex = pcall(function() return proj:ExportCurrentFrameAsStill(fg_path) end)
      fg_ok = (ok_ex and res_ex == true)
      _restore_bypassed()
    end

    if #bg_path > 0 and bg_track_idx >= 1 and bg_track_idx <= v_count then
      for i = 1, v_count do
        pcall(function() tl:SetTrackEnable("video", i, i == bg_track_idx) end)
      end
      wait_sec(0.10)
      local ok_ex, res_ex = pcall(function() return proj:ExportCurrentFrameAsStill(bg_path) end)
      bg_ok = (ok_ex and res_ex == true)
    end
  end)

  _restore_bypassed()

  if not ok_run then export_err = tostring(run_err) end

  -- Always restore original video track enable states & playhead timecode
  for i = 1, v_count do
    pcall(function() tl:SetTrackEnable("video", i, orig_enabled[i]) end)
  end
  if #orig_tc > 0 then
    pcall(function() tl:SetCurrentTimecode(orig_tc) end)
  end

  return {
    fg_exported = fg_ok,
    bg_exported = bg_ok,
    sample_timecode = target_tc,
    error = export_err,
  }
end

local function handle_export_facecam_stills(payload)
  local _, proj, _, tl = get_context()
  if not proj or not tl then
    error("Active project or timeline unavailable.")
  end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local v_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("video"), 1)))

  local p = type(payload) == "table" and payload or {}
  local track_idx = math.max(1, math.floor(safe_num(p.trackIndex, 1)))
  local sample_times = type(p.sampleTimesSec) == "table" and p.sampleTimesSec or {}
  local output_paths = type(p.outputPaths) == "table" and p.outputPaths or {}

  if #sample_times == 0 or #output_paths == 0 then
    error("sampleTimesSec and outputPaths must be non-empty lists.")
  end

  local orig_tc = safe_str(tl:GetCurrentTimecode(), "")
  local orig_enabled = {}
  for i = 1, v_count do
    local ok_e, en = pcall(function() return tl:GetIsTrackEnabled("video", i) end)
    orig_enabled[i] = (not ok_e) or (en ~= false)
  end

  local exported_paths = json.arr({})
  local export_err = nil

  local ok_run, run_err = pcall(function()
    -- Isolate target FaceCam track (keeping Frame & Mask / Compound Clip effects intact)
    for i = 1, v_count do
      pcall(function() tl:SetTrackEnable("video", i, i == track_idx) end)
    end
    wait_sec(0.12)

    local count = math.min(#sample_times, #output_paths)
    for k = 1, count do
      local t_sec = math.max(0.0, safe_num(sample_times[k], 0.0))
      local out_path = safe_str(output_paths[k], "")
      if #out_path > 0 then
        _safe_remove_file(out_path)
        local target_frame = tl_start_frame + math.floor(t_sec * tl_fps + 0.5)
        local target_tc = _frames_to_timecode(target_frame, tl_fps)
        pcall(function() tl:SetCurrentTimecode(target_tc) end)
        wait_sec(0.12)
        local ok_ex, res_ex = pcall(function() return proj:ExportCurrentFrameAsStill(out_path) end)
        if ok_ex and res_ex == true then
          exported_paths[#exported_paths + 1] = out_path
        end
      end
    end
  end)

  if not ok_run then export_err = tostring(run_err) end

  -- Always restore original video track enable states & playhead timecode
  for i = 1, v_count do
    pcall(function() tl:SetTrackEnable("video", i, orig_enabled[i]) end)
  end
  if #orig_tc > 0 then
    pcall(function() tl:SetCurrentTimecode(orig_tc) end)
  end

  return {
    exported_paths = exported_paths,
    exported_count = #exported_paths,
    track_index = track_idx,
    error = export_err,
  }
end

local function handle_get_all_audio_tracks_snapshot(payload)
  local _, proj, _, tl = get_context()
  if not proj then error("No active Resolve project.") end
  if not tl then error("No active Resolve timeline.") end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local audio_track_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("audio"), 1)))
  local tracks = json.arr({})

  for t_idx = 1, audio_track_count do
    local ok_tn, tn = pcall(function() return tl:GetTrackName("audio", t_idx) end)
    local track_name = (ok_tn and tn and #tostring(tn) > 0) and tostring(tn) or ("Audio " .. tostring(t_idx))
    local ok_en, en = pcall(function() return tl:GetIsTrackEnabled("audio", t_idx) end)
    local track_enabled = (not ok_en) or (en ~= false)

    local a_items = tl:GetItemListInTrack("audio", t_idx) or {}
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
      local ok_ce, ce = pcall(function() return it:GetClipEnabled() end)
      local clip_enabled = (not ok_ce) or (ce ~= false)

      items[#items + 1] = {
        clip_index = idx - 1,
        media_pool_item_id = media_id,
        name = safe_str(it:GetName(), "Audio Clip " .. idx),
        file_path = file_path,
        tl_start = (s_frame - tl_start_frame) / tl_fps,
        tl_end = (e_frame - tl_start_frame) / tl_fps,
        tl_start_frame = math.floor(s_frame - tl_start_frame + 0.5),
        tl_end_frame = math.floor(e_frame - tl_start_frame + 0.5),
        src_start_frame = safe_num(it:GetSourceStartFrame(), 0),
        src_end_frame = safe_num(it:GetSourceEndFrame(), 0),
        clip_fps = clip_fps,
        enabled = clip_enabled,
      }
    end

    tracks[#tracks + 1] = {
      track_index = t_idx,
      track_name = track_name,
      enabled = track_enabled,
      items = items,
    }
  end

  local mio = _get_mark_in_out_info(tl, tl_fps, tl_start_frame)
  return {
    project_name = safe_str(proj:GetName(), ""),
    timeline_name = safe_str(tl:GetName(), ""),
    timeline_fps = tl_fps,
    timeline_start_frame = tl_start_frame,
    audio_track_count = audio_track_count,
    has_mark_in_out = mio.has_mark_in_out,
    mark_in_sec = mio.mark_in_sec,
    mark_out_sec = mio.mark_out_sec,
    tracks = tracks,
  }
end

_append_audio_wav_safe = function(mp, mpi, track_idx, rec_frame, clip, tl_fps)
  local end_frame = _get_audio_clip_end_frame(mpi, clip, tl_fps)
  local mpi_frames = 0
  local mpi_ch = ""
  local ok_pr, props = pcall(function() return mpi:GetClipProperty() end)
  if ok_pr and type(props) == "table" then
    mpi_frames = safe_num(props["Frames"], 0)
    mpi_ch = safe_str(props["Audio Ch"], "")
  end

  local strategies = {
    {
      name = "mt2_full",
      info = {
        mediaPoolItem = mpi,
        mediaType = 2,
        trackIndex = track_idx,
        recordFrame = rec_frame,
      },
    },
    {
      name = "mt2_framed",
      info = {
        mediaPoolItem = mpi,
        mediaType = 2,
        trackIndex = track_idx,
        recordFrame = rec_frame,
        startFrame = 0,
        endFrame = end_frame,
      },
    },
    {
      name = "nomt_full",
      info = {
        mediaPoolItem = mpi,
        trackIndex = track_idx,
        recordFrame = rec_frame,
      },
    },
    {
      name = "nomt_framed",
      info = {
        mediaPoolItem = mpi,
        trackIndex = track_idx,
        recordFrame = rec_frame,
        startFrame = 0,
        endFrame = end_frame,
      },
    },
  }

  local diag = {
    end_frame = end_frame,
    mpi_frames = mpi_frames,
    mpi_ch = mpi_ch,
  }

  for _, strat in ipairs(strategies) do
    local ok_a, items_a = pcall(function() return mp:AppendToTimeline({ strat.info }) end)
    diag[strat.name .. "_ok"] = ok_a
    diag[strat.name .. "_n"] = (ok_a and type(items_a) == "table") and #items_a or 0
    if ok_a and type(items_a) == "table" and items_a[1] then
      pcall(function() items_a[1]:SetClipEnabled(true) end)
      return items_a[1], strat.name
    end
  end

  return nil, diag
end

_delete_timeline_items_robust = function(tl, track_idx, to_delete)
  if not tl or not to_delete or #to_delete == 0 then
    return 0, 0, true
  end

  local before_list = tl:GetItemListInTrack("audio", track_idx) or {}
  local items_before = #before_list
  local expected_after = math.max(0, items_before - #to_delete)

  -- Strategy 1: Batch delete in chunks of 25 with ripple=false
  local batch_size = 25
  for i = 1, #to_delete, batch_size do
    local batch = {}
    for j = i, math.min(#to_delete, i + batch_size - 1) do
      batch[#batch + 1] = to_delete[j]
    end
    pcall(function() return tl:DeleteClips(batch, false) end)
  end
  wait_sec(0.05)

  local after_list = tl:GetItemListInTrack("audio", track_idx) or {}
  local items_after = #after_list
  if items_after <= expected_after then
    return items_before, items_after, true
  end

  -- Strategy 2: Retry 1-arg DeleteClips(batch) in chunks of 25
  for i = 1, #to_delete, batch_size do
    local batch = {}
    for j = i, math.min(#to_delete, i + batch_size - 1) do
      batch[#batch + 1] = to_delete[j]
    end
    pcall(function() return tl:DeleteClips(batch) end)
  end
  wait_sec(0.05)

  after_list = tl:GetItemListInTrack("audio", track_idx) or {}
  items_after = #after_list
  if items_after <= expected_after then
    return items_before, items_after, true
  end

  -- Strategy 3: Per-item deletion fallback
  for _, it in ipairs(to_delete) do
    local ok1, res1 = pcall(function() return tl:DeleteClips({ it }, false) end)
    if not (ok1 and res1) then
      pcall(function() return tl:DeleteClips({ it }) end)
    end
  end
  wait_sec(0.05)

  after_list = tl:GetItemListInTrack("audio", track_idx) or {}
  items_after = #after_list
  return items_before, items_after, (items_after <= expected_after)
end

local function handle_apply_audio_master(payload)
  local _, proj, mp, tl = get_context()
  if not proj or not mp or not tl then
    error("Active project, MediaPool, or timeline unavailable.")
  end

  local clips = payload.clips or {}
  if #clips == 0 then error("clips is empty.") end

  -- Ensure Resolve is on the Edit page so DuplicateTimeline, DeleteClips, and AppendToTimeline work reliably
  local cur_page = ""
  local ok_pg, pg = pcall(function() return r:GetCurrentPage() end)
  if ok_pg and pg then cur_page = tostring(pg) end
  if cur_page ~= "edit" then
    pcall(function() r:OpenPage("edit") end)
    wait_sec(0.15)
    local ok_pg2, pg2 = pcall(function() return r:GetCurrentPage() end)
    if ok_pg2 and pg2 then cur_page = tostring(pg2) end
  end

  local output_mode = safe_str(payload.outputMode, "in_place_duplicated_timeline")
  local source_timeline_name = safe_str(tl:GetName(), "Timeline")
  local duplicated_timeline = false

  -- Non-destructive safety: duplicate the active timeline first so the original timeline
  -- is 100% preserved and all V-tracks, Fusion comps, Color grades, captions, and markers stay ditto.
  if payload.duplicateTimeline ~= false then
    local suffix_tag = safe_str(payload.newTimelineSuffix, "AudioMaster")
    if #suffix_tag == 0 then suffix_tag = "AudioMaster" end
    local base_name = source_timeline_name .. "_" .. suffix_tag

    local existing_names = {}
    local tl_count = math.max(0, math.floor(safe_num(proj:GetTimelineCount(), 0)))
    for i = 1, tl_count do
      local t = proj:GetTimelineByIndex(i)
      if t then existing_names[safe_str(t:GetName(), "")] = true end
    end

    local target_name = base_name
    local idx = 1
    while existing_names[target_name] and idx <= 100 do
      target_name = base_name .. "_" .. tostring(idx)
      idx = idx + 1
    end

    local new_tl = tl:DuplicateTimeline(target_name)
    if not new_tl then
      error("Resolve DuplicateTimeline failed for: " .. tostring(target_name) .. " (original timeline left untouched).")
    end
    local expected_name = safe_str(new_tl:GetName(), target_name)

    -- Activate the duplicated timeline and re-fetch fresh MediaPool + Timeline handles so
    -- AppendToTimeline targets the new timeline instead of the original one.
    pcall(function() proj:SetCurrentTimeline(new_tl) end)
    wait_sec(0.25)
    _, proj, mp, tl = get_context()

    if not tl or safe_str(tl:GetName(), "") ~= expected_name then
      pcall(function() proj:SetCurrentTimeline(new_tl) end)
      wait_sec(0.35)
      _, proj, mp, tl = get_context()
    end

    if not tl or safe_str(tl:GetName(), "") ~= expected_name then
      error(
        "Resolve did not switch active timeline to duplicated '"
          .. expected_name
          .. "' (active is '"
          .. (tl and safe_str(tl:GetName(), "") or "nil")
          .. "'). Original timeline left untouched."
      )
    end

    duplicated_timeline = true
  end

  local bin_name = safe_str(payload.binName, "SilenceCut_AudioMaster")
  if #bin_name == 0 then bin_name = "SilenceCut_AudioMaster" end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), safe_num(payload.timelineFps, 24.0))
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)

  local prev_folder = nil
  pcall(function() prev_folder = mp:GetCurrentFolder() end)
  local master_bin = _find_or_create_bin(mp, bin_name)
  if master_bin then
    pcall(function() mp:SetCurrentFolder(master_bin) end)
  end

  -- -------------------------------------------------------------------------
  -- Mode A (Default): In-place same-track clip replacement on duplicated timeline
  -- Keeps Track A1 (Voiceover) 100% untouched and replaces each A2+ clip at its
  -- exact original trackIndex and timestamp with its leveled + ducked WAV.
  -- -------------------------------------------------------------------------
  if output_mode == "in_place_duplicated_timeline" then
    local by_track = {}
    local track_order = {}
    for _, clip in ipairs(clips) do
      local t_idx = math.floor(safe_num(clip.trackIndex, 0))
      -- Hard safety lock: NEVER touch Track A1 (Voiceover + linked V1)
      if t_idx >= 2 and #safe_str(clip.filePath, "") > 0 then
        if not by_track[t_idx] then
          by_track[t_idx] = {}
          track_order[#track_order + 1] = t_idx
        end
        by_track[t_idx][#by_track[t_idx] + 1] = clip
      end
    end
    table.sort(track_order)

    local cur_a_tracks = math.max(1, math.floor(safe_num(tl:GetTrackCount("audio"), 1)))
    local replaced_clips = 0
    local failed_clips = 0
    local placed_tracks = json.arr({})
    local first_fail_summary = nil

    for _, t_idx in ipairs(track_order) do
      local track_clips = by_track[t_idx]
      while cur_a_tracks < t_idx do
        local ok_add, added = pcall(function() return tl:AddTrack("audio", "stereo") end)
        if not ok_add or not added then pcall(function() return tl:AddTrack("audio") end) end
        cur_a_tracks = cur_a_tracks + 1
      end

      -- Unlock track if locked (restored after track finishes) and ensure enabled
      local was_locked = false
      local ok_lk, lk_val = pcall(function() return tl:GetIsTrackLocked("audio", t_idx) end)
      if ok_lk and lk_val == true then
        was_locked = true
        pcall(function() tl:SetTrackLock("audio", t_idx, false) end)
      end
      pcall(function() tl:SetTrackEnable("audio", t_idx, true) end)

      local track_subtype = ""
      local ok_st, st_val = pcall(function() return tl:GetTrackSubType("audio", t_idx) end)
      if ok_st and st_val then track_subtype = tostring(st_val) end

      -- Locate the exact existing audio clips on this track and unlink any linked video clips
      -- BEFORE deleting, so B-Roll video on V2+ is NEVER deleted!
      local existing_items = tl:GetItemListInTrack("audio", t_idx) or {}
      local to_delete = {}
      local seen_del = {}

      for _, clip in ipairs(track_clips) do
        local c_idx = math.floor(safe_num(clip.clipIndex, -1))
        local target_item = nil
        if c_idx >= 0 and existing_items[c_idx + 1] then
          target_item = existing_items[c_idx + 1]
        else
          local want_abs = tl_start_frame + math.floor(safe_num(clip.tlStartFrame, 0))
          local best_diff = 1e9
          for _, it in ipairs(existing_items) do
            local diff = math.abs(safe_num(it:GetStart(), 0) - want_abs)
            if diff < best_diff and diff <= math.max(3, math.floor(tl_fps * 0.25)) then
              best_diff = diff
              target_item = it
            end
          end
        end

        if target_item and not seen_del[target_item] then
          seen_del[target_item] = true
          local ok_l, linked = pcall(function() return target_item:GetLinkedItems() end)
          if ok_l and type(linked) == "table" and #linked > 1 then
            pcall(function() tl:SetClipsLinked(linked, false) end)
          end
          to_delete[#to_delete + 1] = target_item
        end
      end

      local items_before_del, items_after_del, del_cleared = _delete_timeline_items_robust(tl, t_idx, to_delete)
      http_request("POST", "/bridge/debug", {
        event = "apply_audio_master_track_cleared",
        track_index = t_idx,
        track_subtype = track_subtype,
        was_locked = was_locked,
        to_delete = #to_delete,
        items_before_del = items_before_del,
        items_after_del = items_after_del,
        del_cleared = del_cleared,
        cur_page = cur_page,
        cur_tl_name = safe_str(tl:GetName(), ""),
      })

      -- Batch-import rendered WAVs for this track in chunks of 25 for speed & stability
      local mpi_by_path = {}
      local unique_paths = {}
      local seen_paths = {}
      for _, clip in ipairs(track_clips) do
        local fp = safe_str(clip.filePath, "")
        if #fp > 0 and not seen_paths[fp] then
          seen_paths[fp] = true
          unique_paths[#unique_paths + 1] = fp
        end
      end

      local import_batch_size = 25
      for i = 1, #unique_paths, import_batch_size do
        local chunk = {}
        for j = i, math.min(#unique_paths, i + import_batch_size - 1) do
          chunk[#chunk + 1] = unique_paths[j]
        end
        local ok_imp, imported = pcall(function() return mp:ImportMedia(chunk) end)
        if ok_imp and type(imported) == "table" then
          for _, m in ipairs(imported) do
            local ok_p, pr = pcall(function() return m:GetClipProperty() end)
            if ok_p and type(pr) == "table" and pr["File Path"] and #tostring(pr["File Path"]) > 0 then
              mpi_by_path[tostring(pr["File Path"])] = m
            end
          end
        end
      end

      -- Fallback MediaPool lookup for any WAV already present in MediaPool
      local need_lookup = false
      for _, fp in ipairs(unique_paths) do
        if not mpi_by_path[fp] then
          need_lookup = true
          break
        end
      end
      if need_lookup then
        local _, by_path = collect_media_lookup(mp, tl)
        for _, fp in ipairs(unique_paths) do
          if not mpi_by_path[fp] and by_path[fp] then
            mpi_by_path[fp] = by_path[fp]
          end
        end
      end

      local track_replaced = 0
      local track_fail_logs = 0
      for _, clip in ipairs(track_clips) do
        local file_path = safe_str(clip.filePath, "")
        local mpi = mpi_by_path[file_path]
        if not mpi and #file_path > 0 then
          local imported_one = mp:ImportMedia({ file_path }) or {}
          mpi = imported_one[1]
          if mpi then mpi_by_path[file_path] = mpi end
        end

        if mpi then
          local rec_frame
          if clip.tlStartFrame ~= nil then
            rec_frame = tl_start_frame + math.floor(safe_num(clip.tlStartFrame, 0) + 0.5)
          else
            rec_frame = tl_start_frame + math.floor(math.max(0.0, safe_num(clip.tlStart, 0.0)) * tl_fps + 0.5)
          end

          local placed_item, strat_or_diag = _append_audio_wav_safe(mp, mpi, t_idx, rec_frame, clip, tl_fps)
          if placed_item then
            replaced_clips = replaced_clips + 1
            track_replaced = track_replaced + 1
          else
            failed_clips = failed_clips + 1
            if track_fail_logs < 3 then
              track_fail_logs = track_fail_logs + 1
              http_request("POST", "/bridge/debug", {
                event = "apply_audio_master_clip_failed",
                track_index = t_idx,
                track_subtype = track_subtype,
                clip_index = clip.clipIndex,
                file = file_path,
                rec_frame = rec_frame,
                items_before_del = items_before_del,
                items_after_del = items_after_del,
                cur_page = cur_page,
                cur_tl_name = safe_str(tl:GetName(), ""),
                diag = strat_or_diag,
              })
            end
            if not first_fail_summary then
              local d = type(strat_or_diag) == "table" and strat_or_diag or {}
              first_fail_summary = string.format(
                "A%d (subtype=%s, page=%s, items=%d->%d, rec=%d, mpi_frames=%s, mpi_ch=%s)",
                t_idx,
                track_subtype,
                cur_page,
                items_before_del,
                items_after_del,
                rec_frame,
                tostring(d.mpi_frames or "?"),
                tostring(d.mpi_ch or "?")
              )
            end
          end
        else
          failed_clips = failed_clips + 1
          if not first_fail_summary then
            first_fail_summary = "ImportMedia returned nil for " .. file_path
          end
        end
        wait_sec(0.002)
      end

      if was_locked then
        pcall(function() tl:SetTrackLock("audio", t_idx, true) end)
      end

      if track_replaced > 0 then
        local ok_tn, tn = pcall(function() return tl:GetTrackName("audio", t_idx) end)
        placed_tracks[#placed_tracks + 1] = {
          role = safe_str(track_clips[1].role, "audio"),
          label = (ok_tn and tn and #tostring(tn) > 0) and tostring(tn) or ("Audio " .. tostring(t_idx)),
          track_index = t_idx,
          replaced_clips = track_replaced,
        }
      end
    end

    if prev_folder then
      pcall(function() mp:SetCurrentFolder(prev_folder) end)
    end

    if replaced_clips == 0 then
      local detail = first_fail_summary and (" [" .. first_fail_summary .. "]") or ""
      error("Failed to replace any A2+ audio clips on duplicated timeline '" .. safe_str(tl:GetName(), "") .. "'." .. detail)
    end

    return {
      source_timeline_name = source_timeline_name,
      timeline_name = safe_str(tl:GetName(), ""),
      duplicated_timeline = duplicated_timeline,
      bin_name = bin_name,
      output_mode = output_mode,
      replaced_clips = replaced_clips,
      failed_clips = failed_clips,
      untouched_tracks = json.arr({ 1 }),
      placed_tracks = placed_tracks,
      muted_source_tracks = json.arr({}),
      removed_previous = 0,
    }
  end

  -- -------------------------------------------------------------------------
  -- Mode B & C: Per-Role Stems or Single Final Master Mix (on duplicated timeline)
  -- -------------------------------------------------------------------------
  local removed_prev = 0
  local cur_a_tracks = math.max(1, math.floor(safe_num(tl:GetTrackCount("audio"), 1)))
  if payload.replaceExisting == true then
    for t_idx = 1, cur_a_tracks do
      local existing = tl:GetItemListInTrack("audio", t_idx) or {}
      local to_delete = {}
      for _, item in ipairs(existing) do
        local ok_n, nm = pcall(function() return item:GetName() end)
        if ok_n and nm and tostring(nm):find("SilenceCut_Master_", 1, true) then
          to_delete[#to_delete + 1] = item
        end
      end
      if #to_delete > 0 then
        local ok_del, deleted = pcall(function() return tl:DeleteClips(to_delete, false) end)
        if ok_del and deleted then
          removed_prev = removed_prev + #to_delete
        end
      end
    end
  end

  local max_used_track = 0
  for t_idx = 1, cur_a_tracks do
    local existing = tl:GetItemListInTrack("audio", t_idx) or {}
    if #existing > 0 then
      max_used_track = t_idx
    end
  end

  local placed_tracks = json.arr({})
  local placed_track_set = {}
  local next_track_idx = max_used_track + 1

  for _, clip in ipairs(clips) do
    local file_path = safe_str(clip.filePath, "")
    local label = safe_str(clip.label, "Master Audio")
    local role = safe_str(clip.role, "final_mix")

    if #file_path > 0 then
      while cur_a_tracks < next_track_idx do
        local ok_add, added = pcall(function() return tl:AddTrack("audio", "stereo") end)
        if not ok_add or not added then
          pcall(function() return tl:AddTrack("audio") end)
        end
        cur_a_tracks = cur_a_tracks + 1
      end

      local imported = mp:ImportMedia({ file_path }) or {}
      local mpi = imported[1]
      if not mpi then
        local _, by_path = collect_media_lookup(mp, tl)
        mpi = by_path[file_path]
      end

      if mpi then
        local placed_item = _append_audio_wav_safe(mp, mpi, next_track_idx, tl_start_frame, clip, tl_fps)
        if placed_item then
          pcall(function() tl:SetTrackName("audio", next_track_idx, label) end)
          pcall(function() tl:SetTrackEnable("audio", next_track_idx, true) end)
          placed_tracks[#placed_tracks + 1] = {
            role = role,
            label = label,
            track_index = next_track_idx,
            file_path = file_path,
          }
          placed_track_set[next_track_idx] = true
          next_track_idx = next_track_idx + 1
        end
      end
      wait_sec(0.01)
    end
  end

  local muted_tracks = json.arr({})
  if #placed_tracks > 0 and payload.muteSourceTracks == true and type(payload.sourceTrackIndices) == "table" then
    for _, raw_idx in ipairs(payload.sourceTrackIndices) do
      local src_idx = math.floor(safe_num(raw_idx, 0))
      if src_idx >= 1 and not placed_track_set[src_idx] then
        local ok_m, res_m = pcall(function() return tl:SetTrackEnable("audio", src_idx, false) end)
        if ok_m and res_m then
          muted_tracks[#muted_tracks + 1] = src_idx
        end
      end
    end
  end

  if prev_folder then
    pcall(function() mp:SetCurrentFolder(prev_folder) end)
  end

  if #placed_tracks == 0 then
    error("Failed to place any Audio Master tracks onto Resolve timeline.")
  end

  return {
    source_timeline_name = source_timeline_name,
    timeline_name = safe_str(tl:GetName(), ""),
    duplicated_timeline = duplicated_timeline,
    bin_name = bin_name,
    output_mode = output_mode,
    replaced_clips = 0,
    failed_clips = 0,
    untouched_tracks = json.arr({}),
    placed_tracks = placed_tracks,
    muted_source_tracks = muted_tracks,
    removed_previous = removed_prev,
  }
end

local function _collect_media_pool_stats(folder)
  local clip_count = 0
  local folder_count = 0
  if not folder then return 0, 0 end
  local clips = folder:GetClipList() or {}
  clip_count = clip_count + #clips
  local subs = folder:GetSubFolderList() or {}
  for _, sub in ipairs(subs) do
    folder_count = folder_count + 1
    local sc, sf = _collect_media_pool_stats(sub)
    clip_count = clip_count + sc
    folder_count = folder_count + sf
  end
  return clip_count, folder_count
end

local function _detect_cache_clip_path(proj)
  if not proj then return "" end
  local candidate_keys = {
    "cacheFilesLocation",
    "workingFolder",
    "renderCacheLocation",
    "proxyMediaLocation",
  }
  for _, key in ipairs(candidate_keys) do
    local ok_k, val = pcall(function() return proj:GetSetting(key) end)
    if ok_k and type(val) == "string" and val:sub(1, 1) == "/" then
      return val
    end
  end
  local ok_all, all_settings = pcall(function() return proj:GetSetting() end)
  if ok_all and type(all_settings) == "table" then
    for k, v in pairs(all_settings) do
      if type(k) == "string" and type(v) == "string" and v:sub(1, 1) == "/" then
        local lk = k:lower()
        if lk:find("cache", 1, true) and (lk:find("loc", 1, true) or lk:find("path", 1, true) or lk:find("dir", 1, true) or lk:find("folder", 1, true)) then
          return v
        end
      end
    end
  end
  return ""
end

local function _clear_media_pool_folder_recursive(mp, folder, is_root)
  if not mp or not folder then return 0, 0 end
  local deleted_clips = 0
  local deleted_folders = 0

  local subs = folder:GetSubFolderList() or {}
  for _, sub in ipairs(subs) do
    local dc, df = _clear_media_pool_folder_recursive(mp, sub, false)
    deleted_clips = deleted_clips + dc
    deleted_folders = deleted_folders + df
  end

  local clips = folder:GetClipList() or {}
  if #clips > 0 then
    pcall(function() mp:SetCurrentFolder(folder) end)
    local ok_del, del_res = pcall(function() return mp:DeleteClips(clips) end)
    if ok_del and del_res then
      deleted_clips = deleted_clips + #clips
    else
      for _, c in ipairs(clips) do
        local ok_one, one_res = pcall(function() return mp:DeleteClips({ c }) end)
        if ok_one and one_res then
          deleted_clips = deleted_clips + 1
        end
      end
    end
  end

  local rem_subs = folder:GetSubFolderList() or {}
  if #rem_subs > 0 then
    pcall(function() mp:SetCurrentFolder(folder) end)
    local ok_df, df_res = pcall(function() return mp:DeleteFolders(rem_subs) end)
    if ok_df and df_res then
      deleted_folders = deleted_folders + #rem_subs
    else
      for _, sub in ipairs(rem_subs) do
        local ok_one, one_res = pcall(function() return mp:DeleteFolders({ sub }) end)
        if ok_one and one_res then
          deleted_folders = deleted_folders + 1
        end
      end
    end
  end

  if is_root then
    pcall(function() mp:SetCurrentFolder(folder) end)
  end
  return deleted_clips, deleted_folders
end

local function handle_inspect_project_cleanup()
  local _, proj, mp = get_context()
  if not proj then error("No active Resolve project.") end

  local proj_name = safe_str(proj:GetName(), "")
  local ok_uid, uid = pcall(function() return proj:GetUniqueId() end)
  local proj_uid = (ok_uid and uid ~= nil) and safe_str(uid, "") or ""

  local tl_count = math.max(0, math.floor(safe_num(proj:GetTimelineCount(), 0)))
  local tl_names = json.arr({})
  for i = 1, tl_count do
    local tl = proj:GetTimelineByIndex(i)
    if tl then
      tl_names[#tl_names + 1] = safe_str(tl:GetName(), "Timeline " .. tostring(i))
    end
  end

  local clip_count, folder_count = 0, 0
  if mp then
    local ok_root, root = pcall(function() return mp:GetRootFolder() end)
    if ok_root and root then
      clip_count, folder_count = _collect_media_pool_stats(root)
    end
  end

  local render_job_count = 0
  local ok_rj, rjobs = pcall(function() return proj:GetRenderJobList() end)
  if ok_rj and type(rjobs) == "table" then
    render_job_count = #rjobs
  end

  local cache_clip_path = _detect_cache_clip_path(proj)

  return {
    project_name = proj_name,
    project_unique_id = proj_uid,
    timeline_count = tl_count,
    timeline_names = tl_names,
    media_pool_clip_count = clip_count,
    media_pool_folder_count = folder_count,
    render_job_count = render_job_count,
    cache_clip_path = cache_clip_path,
  }
end

local function handle_clean_project(payload)
  local _, proj, mp = get_context()
  if not proj or not mp then
    error("Active Resolve project or MediaPool unavailable.")
  end

  local proj_name = safe_str(proj:GetName(), "")
  local ok_uid, uid = pcall(function() return proj:GetUniqueId() end)
  local proj_uid = (ok_uid and uid ~= nil) and safe_str(uid, "") or ""
  local cache_clip_path = _detect_cache_clip_path(proj)

  -- 1. Delete ALL timelines (leaves 0 timelines; Resolve creates one on next drag & drop)
  local initial_tl_count = math.max(0, math.floor(safe_num(proj:GetTimelineCount(), 0)))
  local timelines = {}
  for i = 1, initial_tl_count do
    local tl = proj:GetTimelineByIndex(i)
    if tl then
      timelines[#timelines + 1] = tl
    end
  end
  if #timelines > 0 then
    local ok_dt, dt_res = pcall(function() return mp:DeleteTimelines(timelines) end)
    if not (ok_dt and dt_res) then
      for _, tl in ipairs(timelines) do
        pcall(function() mp:DeleteTimelines({ tl }) end)
      end
    end
    wait_sec(0.05)
    -- Retry individually if any timeline survived batch deletion
    local rem_count = math.max(0, math.floor(safe_num(proj:GetTimelineCount(), 0)))
    local guard = 0
    while rem_count > 0 and guard < 20 do
      guard = guard + 1
      local tl_rem = proj:GetTimelineByIndex(1)
      if not tl_rem then break end
      local ok_one, one_res = pcall(function() return mp:DeleteTimelines({ tl_rem }) end)
      if not (ok_one and one_res) then break end
      rem_count = math.max(0, math.floor(safe_num(proj:GetTimelineCount(), 0)))
    end
  end
  local remaining_timelines = math.max(0, math.floor(safe_num(proj:GetTimelineCount(), 0)))
  local deleted_timelines = math.max(0, initial_tl_count - remaining_timelines)

  -- 2. Delete ALL Media Pool clips and bins/subfolders recursively (Project Settings stay untouched)
  local initial_clips, initial_folders = 0, 0
  local remaining_clips, remaining_folders = 0, 0
  local ok_root, root = pcall(function() return mp:GetRootFolder() end)
  if ok_root and root then
    initial_clips, initial_folders = _collect_media_pool_stats(root)
    _clear_media_pool_folder_recursive(mp, root, true)
    wait_sec(0.05)
    remaining_clips, remaining_folders = _collect_media_pool_stats(root)
  end
  local deleted_clips = math.max(0, initial_clips - remaining_clips)
  local deleted_folders = math.max(0, initial_folders - remaining_folders)

  -- 3. Clear all Deliver render queue jobs
  local initial_rjobs = 0
  local ok_rj1, rjobs1 = pcall(function() return proj:GetRenderJobList() end)
  if ok_rj1 and type(rjobs1) == "table" then
    initial_rjobs = #rjobs1
  end
  if initial_rjobs > 0 then
    pcall(function() proj:DeleteAllRenderJobs() end)
  end
  local remaining_rjobs = 0
  local ok_rj2, rjobs2 = pcall(function() return proj:GetRenderJobList() end)
  if ok_rj2 and type(rjobs2) == "table" then
    remaining_rjobs = #rjobs2
  end
  local deleted_rjobs = math.max(0, initial_rjobs - remaining_rjobs)

  return {
    project_name = proj_name,
    project_unique_id = proj_uid,
    timeline_name = "",
    cache_clip_path = cache_clip_path,
    deleted_timelines = deleted_timelines,
    remaining_timelines = remaining_timelines,
    deleted_clips = deleted_clips,
    remaining_clips = remaining_clips,
    deleted_folders = deleted_folders,
    remaining_folders = remaining_folders,
    deleted_render_jobs = deleted_rjobs,
    remaining_render_jobs = remaining_rjobs,
    project_settings_preserved = true,
  }
end

local function handle_close_timeline_gaps(payload)
  local _, proj, mp, tl = get_context()
  if not proj or not mp or not tl then
    error("Active project, MediaPool, or timeline unavailable.")
  end

  local p = type(payload) == "table" and payload or {}
  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local v_track_idx = math.max(1, math.floor(safe_num(p.videoTrackIndex or p.video_track_index, 1)))
  local a_track_idx = math.max(1, math.floor(safe_num(p.audioTrackIndex or p.audio_track_index, 1)))
  local use_range, range_start_f, range_end_f = _resolve_range_frames(tl, p, tl_fps, tl_start_frame)

  local v_items = tl:GetItemListInTrack("video", v_track_idx) or {}

  if #v_items == 0 then
    return {
      project_name = safe_str(proj:GetName(), ""),
      timeline_name = safe_str(tl:GetName(), ""),
      timeline_fps = tl_fps,
      video_track_index = v_track_idx,
      clips_total = 0,
      stacked_clips = 0,
      gaps_found = 0,
      removed_gap_frames = 0,
      removed_gap_sec = 0.0,
      already_clean = true,
    }
  end

  -- Sort target track items chronologically, optionally filtered to Mark In/Out range
  local ordered = {}
  local items_to_delete = {}
  for idx, it in ipairs(v_items) do
    if (not use_range) or _item_overlaps_frame_range(it, range_start_f, range_end_f) then
      ordered[#ordered + 1] = {
        item = it,
        tl_start = safe_num(it:GetStart(), tl_start_frame),
        tl_end = safe_num(it:GetEnd(), tl_start_frame),
        orig_idx = idx,
      }
      items_to_delete[#items_to_delete + 1] = it
    end
  end
  if #ordered == 0 then
    return {
      project_name = safe_str(proj:GetName(), ""),
      timeline_name = safe_str(tl:GetName(), ""),
      timeline_fps = tl_fps,
      video_track_index = v_track_idx,
      clips_total = 0,
      stacked_clips = 0,
      gaps_found = 0,
      removed_gap_frames = 0,
      removed_gap_sec = 0.0,
      already_clean = true,
    }
  end

  table.sort(ordered, function(a, b)
    if a.tl_start == b.tl_start then return a.orig_idx < b.orig_idx end
    return a.tl_start < b.tl_start
  end)

  -- Snapshot every clip's MediaPoolItem & exact source frame bounds BEFORE modifying timeline
  local subclips = {}
  local gaps_found = 0
  local total_gap_frames = 0
  local anchor_start = use_range and ordered[1].tl_start or tl_start_frame
  local prev_end = anchor_start
  local write_cursor = anchor_start

  for i, entry in ipairs(ordered) do
    local it = entry.item
    local mpi = it:GetMediaPoolItem()
    if not mpi then
      error(
        "Cannot close gaps safely: V" .. tostring(v_track_idx) .. " clip #"
          .. tostring(i)
          .. " ("
          .. safe_str(it:GetName(), "unnamed")
          .. ") has no MediaPoolItem reference. Timeline was left untouched."
      )
    end

    local gap_frames = math.floor(entry.tl_start - prev_end + 0.5)
    if gap_frames > 1 then
      gaps_found = gaps_found + 1
      total_gap_frames = total_gap_frames + gap_frames
    end
    prev_end = entry.tl_end

    local src_sf = math.floor(safe_num(it:GetSourceStartFrame(), 0))
    local src_ef = math.floor(safe_num(it:GetSourceEndFrame(), 0))
    local dur_f = math.max(1, math.floor(entry.tl_end - entry.tl_start + 0.5))
    if src_ef <= src_sf then
      src_ef = src_sf + dur_f
    end

    local sc = {
      mediaPoolItem = mpi,
      startFrame = src_sf,
      endFrame = src_ef,
    }
    if use_range or v_track_idx > 1 then
      sc.trackIndex = v_track_idx
      sc.recordFrame = math.floor(write_cursor + 0.5)
    end
    write_cursor = write_cursor + dur_f
    subclips[#subclips + 1] = sc
  end

  -- Fast path: target scope already has zero gaps
  if gaps_found == 0 then
    return {
      project_name = safe_str(proj:GetName(), ""),
      timeline_name = safe_str(tl:GetName(), ""),
      timeline_fps = tl_fps,
      video_track_index = v_track_idx,
      clips_total = #ordered,
      stacked_clips = #ordered,
      gaps_found = 0,
      removed_gap_frames = 0,
      removed_gap_sec = 0.0,
      already_clean = true,
    }
  end

  -- Clear target video clips (only in-range when Mark In/Out is active)
  local ok_del_v, del_v_res = pcall(function() return tl:DeleteClips(items_to_delete, false) end)
  if not (ok_del_v and del_v_res) then
    error("Failed to remove existing V" .. tostring(v_track_idx) .. " clips before in-place restacking.")
  end
  wait_sec(0.03)

  local rem_a = tl:GetItemListInTrack("audio", a_track_idx) or {}
  local a_to_del = {}
  for _, ait in ipairs(rem_a) do
    if (not use_range) or _item_overlaps_frame_range(ait, range_start_f, range_end_f) then
      a_to_del[#a_to_del + 1] = ait
    end
  end
  if #a_to_del > 0 then
    pcall(function() tl:DeleteClips(a_to_del, false) end)
    wait_sec(0.03)
  end

  -- Re-append all kept clips tightly back-to-back
  local stacked_count = 0
  local chunk_size = 50
  for i = 1, #subclips, chunk_size do
    local batch = {}
    for j = i, math.min(#subclips, i + chunk_size - 1) do
      batch[#batch + 1] = subclips[j]
    end
    local ok_app, res = pcall(function() return mp:AppendToTimeline(batch) end)
    if ok_app and type(res) == "table" then
      stacked_count = stacked_count + #res
    end
    wait_sec(0.01)
  end

  return {
    project_name = safe_str(proj:GetName(), ""),
    timeline_name = safe_str(tl:GetName(), ""),
    timeline_fps = tl_fps,
    clips_total = #ordered,
    stacked_clips = stacked_count,
    gaps_found = gaps_found,
    removed_gap_frames = total_gap_frames,
    removed_gap_sec = math.floor((total_gap_frames / tl_fps) * 1000 + 0.5) / 1000.0,
    already_clean = false,
  }
end

local function _collect_all_media_pool_folders(folder, out)
  if not folder then return end
  out[#out + 1] = folder
  local subs = folder:GetSubFolderList() or {}
  for _, sub in ipairs(subs) do
    _collect_all_media_pool_folders(sub, out)
  end
end

local function handle_get_speed_context(payload)
  local _, proj, _, tl = get_context()
  if not proj then error("No active Resolve project.") end
  if not tl then error("No active Resolve timeline.") end

  local p = type(payload) == "table" and payload or {}
  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local video_track_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("video"), 1)))
  local audio_track_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("audio"), 1)))
  local v_track_idx = math.max(1, math.floor(safe_num(p.video_track_index, 1)))
  local a_track_idx = math.max(1, math.floor(safe_num(p.audio_track_index, 1)))

  local has_mark = false
  local mark_in_sec = nil
  local mark_out_sec = nil
  local in_abs = nil
  local out_abs = nil

  local ok_io, marks = pcall(function() return tl:GetMarkInOut() end)
  if ok_io and type(marks) == "table" then
    local vm = marks["video"] or marks["audio"]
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

  local v_items = tl:GetItemListInTrack("video", v_track_idx) or {}
  local video_items = json.arr({})
  for idx, it in ipairs(v_items) do
    local s_frame = safe_num(it:GetStart(), tl_start_frame)
    local e_frame = safe_num(it:GetEnd(), tl_start_frame)
    local in_range = true
    if has_mark and in_abs and out_abs then
      in_range = (e_frame > in_abs) and (s_frame < out_abs)
    end
    video_items[#video_items + 1] = {
      clip_index = idx - 1,
      name = safe_str(it:GetName(), "Clip " .. idx),
      tl_start = (s_frame - tl_start_frame) / tl_fps,
      tl_end = (e_frame - tl_start_frame) / tl_fps,
      in_marked_range = in_range,
    }
  end

  local a_items = tl:GetItemListInTrack("audio", a_track_idx) or {}

  return {
    project_name = safe_str(proj:GetName(), ""),
    timeline_name = safe_str(tl:GetName(), ""),
    timeline_fps = tl_fps,
    timeline_start_frame = tl_start_frame,
    video_track_index = v_track_idx,
    audio_track_index = a_track_idx,
    video_track_count = video_track_count,
    audio_track_count = audio_track_count,
    has_mark_in_out = has_mark,
    mark_in_sec = mark_in_sec,
    mark_out_sec = mark_out_sec,
    video_items = video_items,
    audio_clip_count = #a_items,
  }
end

local function handle_export_timeline_otio(payload)
  local _, proj, _, tl = get_context()
  if not proj then error("No active Resolve project.") end
  if not tl then error("No active Resolve timeline.") end

  local export_path = safe_str(payload and payload.exportPath, "")
  if #export_path == 0 then error("exportPath is required.") end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  if tl_fps <= 0 then tl_fps = 24.0 end

  local ok_exp, res_exp = pcall(function()
    if r.EXPORT_NONE ~= nil then
      return tl:Export(export_path, r.EXPORT_OTIO, r.EXPORT_NONE)
    end
    return tl:Export(export_path, r.EXPORT_OTIO)
  end)
  if not (ok_exp and res_exp == true) then
    local ok_exp2, res_exp2 = pcall(function()
      return tl:Export(export_path, r.EXPORT_OTIO)
    end)
    if not (ok_exp2 and res_exp2 == true) then
      error("DaVinci Resolve failed to export timeline to OTIO at: " .. export_path)
    end
  end

  return {
    project_name = safe_str(proj:GetName(), ""),
    timeline_name = safe_str(tl:GetName(), ""),
    timeline_fps = tl_fps,
    export_path = export_path,
    exported = true,
  }
end

local function handle_import_timeline_otio(payload)
  local _, proj, mp, cur_tl = get_context()
  if not proj or not mp then
    error("Active project or MediaPool unavailable.")
  end

  local otio_path = safe_str(payload and payload.otioPath, "")
  if #otio_path == 0 then error("otioPath is required.") end

  local src_name = cur_tl and safe_str(cur_tl:GetName(), "Timeline") or "Timeline"
  local base_name = safe_str(payload and payload.timelineName, src_name .. "_Fast")
  if #base_name == 0 then base_name = src_name .. "_Fast" end

  -- Guarantee a unique timeline name so Resolve creates a new non-destructive timeline
  local existing = {}
  local tl_count = math.max(0, math.floor(safe_num(proj:GetTimelineCount(), 0)))
  for i = 1, tl_count do
    local t = proj:GetTimelineByIndex(i)
    if t then existing[safe_str(t:GetName(), "")] = true end
  end
  local target_name = base_name
  local suffix = 1
  while existing[target_name] and suffix <= 100 do
    target_name = base_name .. "_" .. tostring(suffix)
    suffix = suffix + 1
  end

  -- Collect all Media Pool folders so existing clips relink without creating duplicates
  local all_folders = {}
  local ok_root, root = pcall(function() return mp:GetRootFolder() end)
  if ok_root and root then
    _collect_all_media_pool_folders(root, all_folders)
  end

  local import_opts = {
    timelineName = target_name,
    importSourceClips = false,
  }
  if #all_folders > 0 then
    import_opts.sourceClipsFolders = all_folders
  end

  local ok_imp, new_tl = pcall(function()
    return mp:ImportTimelineFromFile(otio_path, import_opts)
  end)

  -- Safe fallback if MediaPool relink requires importSourceClips = true
  if not (ok_imp and new_tl) then
    local fallback_opts = {
      timelineName = target_name,
      importSourceClips = true,
    }
    ok_imp, new_tl = pcall(function()
      return mp:ImportTimelineFromFile(otio_path, fallback_opts)
    end)
  end

  if not (ok_imp and new_tl) then
    error("DaVinci Resolve ImportTimelineFromFile failed for: " .. otio_path)
  end

  -- Rename if Resolve kept the internal OTIO name colliding with base_name
  local actual_name = safe_str(new_tl:GetName(), target_name)
  if actual_name ~= target_name then
    pcall(function() new_tl:SetName(target_name) end)
    actual_name = safe_str(new_tl:GetName(), target_name)
  end

  pcall(function() proj:SetCurrentTimeline(new_tl) end)

  local v_track_idx = math.max(1, math.floor(safe_num(payload and payload.videoTrackIndex, 1)))
  local a_track_idx = math.max(1, math.floor(safe_num(payload and payload.audioTrackIndex, 1)))
  local new_v = new_tl:GetItemListInTrack("video", v_track_idx) or {}
  local new_a = new_tl:GetItemListInTrack("audio", a_track_idx) or {}

  return {
    project_name = safe_str(proj:GetName(), ""),
    source_timeline = src_name,
    timeline_name = actual_name,
    video_clips = #new_v,
    audio_clips = #new_a,
    timeline_fps = safe_num(new_tl:GetSetting("timelineFrameRate"), 24.0),
  }
end

local function handle_export_timeline_audio(payload)
  local _, proj, _, tl = get_context()
  if not proj then error("No active Resolve project.") end
  if not tl then error("No active Resolve timeline.") end

  local p = type(payload) == "table" and payload or {}
  local output_dir = safe_str(p.outputDir, "")
  if #output_dir == 0 then error("outputDir is required.") end
  local custom_name = safe_str(p.customName, "resolve_timeline_audio")
  if #custom_name == 0 then custom_name = "resolve_timeline_audio" end
  local target_track = math.floor(safe_num(p.audioTrackIndex, 0))

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start_frame = math.floor(safe_num(tl:GetStartFrame(), 0))
  local tl_end_frame = math.floor(safe_num(tl:GetEndFrame(), tl_start_frame))
  -- AutoSubs Issue #1061 fix: GetEndFrame() is exclusive; MarkOut must be end_frame - 1
  local mark_in = tl_start_frame
  local mark_out = tl_end_frame - 1
  local use_range, range_start_f, range_end_f, range_in_sec, range_out_sec = _resolve_range_frames(tl, p, tl_fps, tl_start_frame)
  if use_range and range_start_f and range_end_f then
    mark_in = math.max(tl_start_frame, math.floor(range_start_f))
    mark_out = math.min(tl_end_frame - 1, math.floor(range_end_f) - 1)
  end
  if mark_out < mark_in then
    error("Active timeline (or Mark In/Out range) has no frames to export.")
  end

  local export_offset_sec = math.max(0.0, (mark_in - tl_start_frame) / tl_fps)
  local duration_sec = (mark_out - mark_in + 1) / tl_fps
  local prev_page = nil
  pcall(function() prev_page = r:GetCurrentPage() end)

  -- Optionally isolate a single audio track, restoring all track enable states afterward
  local audio_count = math.max(0, math.floor(safe_num(tl:GetTrackCount("audio"), 0)))
  local orig_audio_enabled = {}
  local isolated_tracks = false
  if target_track >= 1 and target_track <= audio_count then
    for i = 1, audio_count do
      local ok_e, en = pcall(function() return tl:GetIsTrackEnabled("audio", i) end)
      orig_audio_enabled[i] = (not ok_e) or (en ~= false)
      pcall(function() tl:SetTrackEnable("audio", i, i == target_track) end)
    end
    isolated_tracks = true
  end

  local pid = nil
  local render_err = nil
  local ok_run, run_err = pcall(function()
    local ok_fmt, fmt_res = pcall(function()
      return proj:SetCurrentRenderFormatAndCodec("wav", "LinearPCM")
    end)
    if not (ok_fmt and fmt_res == true) then
      pcall(function() proj:SetCurrentRenderFormatAndCodec("wav", "lpcm") end)
    end

    local settings = {
      SelectAllFrames = false,
      MarkIn = mark_in,
      MarkOut = mark_out,
      TargetDir = output_dir,
      CustomName = custom_name,
      ExportVideo = false,
      ExportAudio = true,
      AudioCodec = "LinearPCM",
      AudioBitDepth = 16,
      AudioSampleRate = 48000,
    }
    local ok_set, set_res = pcall(function() return proj:SetRenderSettings(settings) end)
    if not (ok_set and set_res == true) then
      error("Resolve SetRenderSettings failed for audio-only WAV export.")
    end

    local ok_add, job_id = pcall(function() return proj:AddRenderJob() end)
    if not ok_add or job_id == nil or tostring(job_id) == "" then
      error("Resolve AddRenderJob returned empty job ID (check timeline bounds or render permissions).")
    end
    pid = tostring(job_id)

    local ok_start, start_res = pcall(function() return proj:StartRendering(pid) end)
    if not (ok_start and start_res == true) then
      error("Resolve StartRendering failed for audio-only WAV export.")
    end

    local guard = 0
    while guard < 1800 do
      local ok_prog, in_prog = pcall(function() return proj:IsRenderingInProgress() end)
      if not ok_prog or in_prog ~= true then
        break
      end
      wait_sec(0.25)
      guard = guard + 1
    end

    local ok_st, st = pcall(function() return proj:GetRenderJobStatus(pid) end)
    if ok_st and type(st) == "table" then
      local job_status = safe_str(st["JobStatus"], "")
      if job_status == "Failed" or job_status == "Cancelled" then
        error("Resolve audio export " .. job_status .. ": " .. safe_str(st["Error"], "unknown error"))
      end
    end
  end)

  if pid and #pid > 0 then
    pcall(function() proj:DeleteRenderJob(pid) end)
  end
  if isolated_tracks then
    for i = 1, audio_count do
      pcall(function() tl:SetTrackEnable("audio", i, orig_audio_enabled[i]) end)
    end
  end
  if prev_page and #tostring(prev_page) > 0 then
    pcall(function() r:OpenPage(tostring(prev_page)) end)
  end

  if not ok_run then
    render_err = tostring(run_err)
    error(render_err)
  end

  local sep = output_dir:sub(-1) == "/" and "" or "/"
  local wav_path = output_dir .. sep .. custom_name .. ".wav"

  return {
    project_name = safe_str(proj:GetName(), ""),
    timeline_name = safe_str(tl:GetName(), ""),
    timeline_fps = tl_fps,
    timeline_start_frame = tl_start_frame,
    timeline_end_frame = tl_end_frame,
    duration_sec = duration_sec,
    export_offset_sec = math.floor(export_offset_sec * 10000 + 0.5) / 10000.0,
    mark_in_sec = range_in_sec,
    mark_out_sec = range_out_sec,
    output_dir = output_dir,
    custom_name = custom_name,
    wav_path = wav_path,
  }
end

local _IMGANIM_NODE_NAMES = {
  "SilenceCut_ImgAnim_Fade",
  "SilenceCut_ImgAnim_XF",
  "SilenceCut_ImgAnim_CropMerge",
  "SilenceCut_ImgAnim_CropBG",
  "SilenceCut_ImgAnim_CropMask",
}

local function _find_imganim_tools(comp)
  local found = {}
  local seen = {}
  if not comp then return found end
  local ok_all, all_tools = pcall(function() return comp:GetToolList(false) end)
  if ok_all and type(all_tools) == "table" then
    for _, t in pairs(all_tools) do
      local ok_a, attrs = pcall(function() return t:GetAttrs() end)
      local tname = (ok_a and type(attrs) == "table" and attrs.TOOLS_Name) and tostring(attrs.TOOLS_Name) or ""
      if tname:sub(1, 19) == "SilenceCut_ImgAnim_" then
        found[#found + 1] = t
        seen[tname] = true
      end
    end
  end
  for _, nm in ipairs(_IMGANIM_NODE_NAMES) do
    if not seen[nm] then
      local t = comp:FindTool(nm)
      if t then
        found[#found + 1] = t
        seen[nm] = true
      end
    end
  end
  return found
end

local function _find_imganim_upstream(comp)
  if not comp then return nil end
  local crop_m = comp:FindTool("SilenceCut_ImgAnim_CropMerge")
  if crop_m then
    local fg_in = crop_m:FindMainInput(2)
    if fg_in then
      local up = fg_in:GetConnectedOutput()
      if up then return up end
    end
  end
  local xf = comp:FindTool("SilenceCut_ImgAnim_XF")
  if xf then
    local inp = xf:FindMainInput(1)
    if inp then
      local up = inp:GetConnectedOutput()
      if up then return up end
    end
  end
  local fade = comp:FindTool("SilenceCut_ImgAnim_Fade")
  if fade then
    local inp = fade:FindMainInput(1)
    if inp then
      local up = inp:GetConnectedOutput()
      if up then return up end
    end
  end
  local media_in = comp:FindTool("MediaIn1") or _find_fusion_tool_by_id(comp, "MediaIn")
  if media_in then return media_in:FindMainOutput(1) end
  return nil
end

local function _remove_imganim_nodes(comp)
  if not comp then return 0 end
  local tools = _find_imganim_tools(comp)
  if #tools == 0 then return 0 end

  local upstream_out = _find_imganim_upstream(comp)
  local media_out = comp:FindTool("MediaOut1") or _find_fusion_tool_by_id(comp, "MediaOut")
  if upstream_out and media_out then
    local m_in = media_out:FindMainInput(1)
    if m_in then m_in:ConnectTo(upstream_out) end
  end

  local count = 0
  for _, t in ipairs(tools) do
    local ok_d = pcall(function() t:Delete() end)
    if ok_d then count = count + 1 end
  end
  return count
end

local function _get_edit_crop(item)
  if not item then return { CropLeft = 0.0, CropRight = 0.0, CropTop = 0.0, CropBottom = 0.0 } end
  local function gp(k)
    local ok, v = pcall(function() return item:GetProperty(k) end)
    if ok and type(v) == "number" then return v end
    return 0.0
  end
  return {
    CropLeft = gp("CropLeft"),
    CropRight = gp("CropRight"),
    CropTop = gp("CropTop"),
    CropBottom = gp("CropBottom"),
  }
end

local function _has_edit_crop(crop)
  if type(crop) ~= "table" then return false end
  return (crop.CropLeft or 0) > 0.05
    or (crop.CropRight or 0) > 0.05
    or (crop.CropTop or 0) > 0.05
    or (crop.CropBottom or 0) > 0.05
end

local function _set_edit_crop(item, crop)
  if not item or type(crop) ~= "table" then return end
  if crop.CropLeft ~= nil then pcall(function() item:SetProperty("CropLeft", crop.CropLeft) end) end
  if crop.CropRight ~= nil then pcall(function() item:SetProperty("CropRight", crop.CropRight) end) end
  if crop.CropTop ~= nil then pcall(function() item:SetProperty("CropTop", crop.CropTop) end) end
  if crop.CropBottom ~= nil then pcall(function() item:SetProperty("CropBottom", crop.CropBottom) end) end
end

local function _delete_tagged_sfx_clips(tl, sfx_tag, preferred_track_idx)
  if not tl or not sfx_tag or #tostring(sfx_tag) == 0 then return 0 end
  local needle = tostring(sfx_tag)
  local a_count = math.max(0, math.floor(safe_num(tl:GetTrackCount("audio"), 0)))
  local removed = 0

  local tracks_to_check = {}
  if preferred_track_idx and preferred_track_idx >= 1 and preferred_track_idx <= a_count then
    tracks_to_check[#tracks_to_check + 1] = preferred_track_idx
  end
  for t_idx = 1, a_count do
    if t_idx ~= preferred_track_idx then
      tracks_to_check[#tracks_to_check + 1] = t_idx
    end
  end

  for _, t_idx in ipairs(tracks_to_check) do
    local a_items = tl:GetItemListInTrack("audio", t_idx) or {}
    local to_delete = {}
    for _, ait in ipairs(a_items) do
      local ok_n, nm = pcall(function() return ait:GetName() end)
      if ok_n and nm and tostring(nm):find(needle, 1, true) then
        to_delete[#to_delete + 1] = ait
      end
    end
    if #to_delete > 0 then
      local ok_del, del_res = pcall(function() return tl:DeleteClips(to_delete, false) end)
      if ok_del and del_res then
        removed = removed + #to_delete
      end
    end
  end
  return removed
end

local function _build_smooth_kf_table(pairs_list, render_start)
  local kf = {}
  local n = #pairs_list
  for i = 1, n do
    local f_off = math.floor(safe_num(pairs_list[i][1], 0) + 0.5)
    local val = safe_num(pairs_list[i][2], 0.0)
    local f = render_start + f_off
    local entry = { val }
    if i > 1 then
      local prev_f = render_start + math.floor(safe_num(pairs_list[i - 1][1], 0) + 0.5)
      local span_l = math.max(0, f - prev_f)
      entry.LH = { -span_l * 0.35, 0.0 }
    end
    if i < n then
      local next_f = render_start + math.floor(safe_num(pairs_list[i + 1][1], 0) + 0.5)
      local span_r = math.max(0, next_f - f)
      entry.RH = { span_r * 0.35, 0.0 }
    end
    kf[f] = entry
  end
  return kf
end

local function _apply_bezier_keyframes(comp, tool, input_name, pairs_list, render_start)
  if not pairs_list or #pairs_list == 0 then return true end
  local kf_table = _build_smooth_kf_table(pairs_list, render_start)
  local ok_sp = pcall(function()
    local sp = comp:BezierSpline()
    if not sp then error("BezierSpline nil") end
    tool[input_name] = sp
    sp:SetKeyFrames(kf_table)
  end)
  if ok_sp then return true end
  -- Fallback: per-frame SetInput
  local ok_fb = pcall(function()
    for _, pair in ipairs(pairs_list) do
      local f = render_start + math.floor(safe_num(pair[1], 0) + 0.5)
      local v = safe_num(pair[2], 0.0)
      tool:SetInput(input_name, v, f)
    end
  end)
  return ok_fb
end

local function _apply_center_keyframes(comp, xf, cx_pairs, cy_pairs, render_start)
  local has_x = type(cx_pairs) == "table" and #cx_pairs > 0
  local has_y = type(cy_pairs) == "table" and #cy_pairs > 0
  if not has_x and not has_y then
    pcall(function() xf:SetInput("Center", { 0.5, 0.5 }) end)
    return true
  end

  local ok_xy = pcall(function()
    local xy = comp:XYPath()
    if not xy then error("XYPath nil") end
    xf.Center = xy
    if has_x then
      local spx = comp:BezierSpline()
      if spx then
        xy.X = spx
        spx:SetKeyFrames(_build_smooth_kf_table(cx_pairs, render_start))
      end
    else
      xy:SetInput("X", 0.5)
    end
    if has_y then
      local spy = comp:BezierSpline()
      if spy then
        xy.Y = spy
        spy:SetKeyFrames(_build_smooth_kf_table(cy_pairs, render_start))
      end
    else
      xy:SetInput("Y", 0.5)
    end
  end)
  if ok_xy then return true end

  -- Fallback: sample combined frames via SetInput("Center", {x, y}, frame)
  local frame_set = {}
  local x_map, y_map = {}, {}
  if has_x then
    for _, p in ipairs(cx_pairs) do
      local f = math.floor(safe_num(p[1], 0) + 0.5)
      frame_set[f] = true
      x_map[f] = safe_num(p[2], 0.5)
    end
  end
  if has_y then
    for _, p in ipairs(cy_pairs) do
      local f = math.floor(safe_num(p[1], 0) + 0.5)
      frame_set[f] = true
      y_map[f] = safe_num(p[2], 0.5)
    end
  end
  local sorted_f = {}
  for f, _ in pairs(frame_set) do sorted_f[#sorted_f + 1] = f end
  table.sort(sorted_f)
  local last_x, last_y = 0.5, 0.5
  for _, f in ipairs(sorted_f) do
    if x_map[f] ~= nil then last_x = x_map[f] end
    if y_map[f] ~= nil then last_y = y_map[f] end
    pcall(function() xf:SetInput("Center", { last_x, last_y }, render_start + f) end)
  end
  return true
end

local function handle_get_image_anim_context(payload)
  local _, proj, _, tl = get_context()
  if not proj then error("No active Resolve project.") end
  if not tl then error("No active Resolve timeline.") end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local tl_width = math.max(320, math.floor(safe_num(tl:GetSetting("timelineResolutionWidth"), 1920)))
  local tl_height = math.max(240, math.floor(safe_num(tl:GetSetting("timelineResolutionHeight"), 1080)))
  local v_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("video"), 1)))
  local a_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("audio"), 1)))

  local tc = safe_str(tl:GetCurrentTimecode(), "")
  local cur_frame = _timecode_to_frames(tc, tl_fps) or tl_start_frame
  local playhead_sec = math.max(0.0, (cur_frame - tl_start_frame) / tl_fps)

  local cur_vid_item = nil
  local ok_cv, cv = pcall(function() return tl:GetCurrentVideoItem() end)
  if ok_cv and cv then cur_vid_item = cv end
  local cur_vid_start = cur_vid_item and safe_num(cur_vid_item:GetStart(), -999999) or -999999
  local cur_vid_name = cur_vid_item and safe_str(cur_vid_item:GetName(), "") or ""

  local clips = json.arr({})
  local active_clip = nil

  for t_idx = 1, v_count do
    local v_items = tl:GetItemListInTrack("video", t_idx) or {}
    for idx, it in ipairs(v_items) do
      local mpi = it:GetMediaPoolItem()
      local props = mpi and mpi:GetClipProperty() or {}
      if type(props) ~= "table" then props = {} end
      local file_path = safe_str(props["File Path"], "")
      local s_frame = math.floor(safe_num(it:GetStart(), tl_start_frame) + 0.5)
      local e_frame = math.floor(safe_num(it:GetEnd(), tl_start_frame) + 0.5)
      local dur_frames = math.max(1, e_frame - s_frame)
      local under_ph = (cur_frame >= s_frame and cur_frame < e_frame)

      local comp_count = 0
      local has_dk = false
      local has_ia = false
      local applied_preset = nil
      local applied_sfx_tag = nil
      local applied_sfx_track = nil

      local ok_cc, cc = pcall(function() return it:GetFusionCompCount() end)
      if ok_cc and type(cc) == "number" then comp_count = cc end
      if comp_count > 0 then
        local comp = _get_best_fusion_comp(it)
        if comp then
          if _find_fusion_tool_by_id(comp, "DeltaKeyer") ~= nil then has_dk = true end
          local ok_xf, xf_tool = pcall(function() return comp:FindTool("SilenceCut_ImgAnim_XF") end)
          if ok_xf and xf_tool then has_ia = true end
          local ok_m, meta = pcall(function() return comp:GetData("SilenceCut.ImgAnim.Meta") end)
          if ok_m and type(meta) == "table" then
            applied_preset = meta.preset_id
            applied_sfx_tag = meta.sfx_tag
            applied_sfx_track = meta.sfx_track
          end
        end
      end

      local tf = _get_edit_transform(it) or {}
      local cr = _get_edit_crop(it)
      local clip_name = safe_str(it:GetName(), "Clip " .. idx)

      local entry = {
        track_index = t_idx,
        clip_index = idx - 1,
        name = clip_name,
        file_path = file_path,
        tl_start = (s_frame - tl_start_frame) / tl_fps,
        tl_end = (e_frame - tl_start_frame) / tl_fps,
        tl_start_frame = s_frame - tl_start_frame,
        tl_end_frame = e_frame - tl_start_frame,
        duration_frames = dur_frames,
        is_under_playhead = under_ph,
        has_fusion_comp = comp_count > 0,
        has_delta_keyer = has_dk,
        has_image_anim = has_ia,
        applied_preset_id = applied_preset,
        applied_sfx_tag = applied_sfx_tag,
        applied_sfx_track = applied_sfx_track,
        edit_transform = {
          zoom_x = tf.ZoomX or 1.0,
          zoom_y = tf.ZoomY or 1.0,
          pan = tf.Pan or 0.0,
          tilt = tf.Tilt or 0.0,
          crop_left = cr.CropLeft or 0.0,
          crop_right = cr.CropRight or 0.0,
          crop_top = cr.CropTop or 0.0,
          crop_bottom = cr.CropBottom or 0.0,
        },
      }
      clips[#clips + 1] = entry

      if cur_vid_item and s_frame == math.floor(cur_vid_start + 0.5) and clip_name == cur_vid_name then
        active_clip = entry
      elseif under_ph and (active_clip == nil or t_idx >= active_clip.track_index) then
        active_clip = entry
      end
    end
  end

  return {
    project_name = safe_str(proj:GetName(), ""),
    timeline_name = safe_str(tl:GetName(), ""),
    timeline_fps = tl_fps,
    timeline_start_frame = tl_start_frame,
    timeline_width = tl_width,
    timeline_height = tl_height,
    video_track_count = v_count,
    audio_track_count = a_count,
    playhead_sec = playhead_sec,
    playhead_frame = math.max(0, cur_frame - tl_start_frame),
    has_mark_in_out = _get_mark_in_out_info(tl, tl_fps, tl_start_frame).has_mark_in_out,
    mark_in_sec = _get_mark_in_out_info(tl, tl_fps, tl_start_frame).mark_in_sec,
    mark_out_sec = _get_mark_in_out_info(tl, tl_fps, tl_start_frame).mark_out_sec,
    active_clip = active_clip,
    clips = clips,
  }
end

local function handle_export_image_anim_still(payload)
  local _, proj, _, tl = get_context()
  if not proj or not tl then
    error("Active project or timeline unavailable.")
  end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local v_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("video"), 1)))
  local track_idx = math.max(1, math.floor(safe_num(payload.trackIndex, 2)))
  local clip_idx = math.max(0, math.floor(safe_num(payload.clipIndex, 0)))
  local sample_sec = math.max(0.0, safe_num(payload.sampleTimeSec, 0.0))
  local out_path = safe_str(payload.outPath, "")
  if #out_path == 0 then error("outPath is required.") end

  local orig_tc = safe_str(tl:GetCurrentTimecode(), "")
  local orig_enabled = {}
  for i = 1, v_count do
    local ok_e, en = pcall(function() return tl:GetIsTrackEnabled("video", i) end)
    orig_enabled[i] = (not ok_e) or (en ~= false)
  end

  local target_frame = tl_start_frame + math.floor(sample_sec * tl_fps + 0.5)
  local target_tc = _frames_to_timecode(target_frame, tl_fps)
  local exported = false

  pcall(function()
    pcall(function() tl:SetCurrentTimecode(target_tc) end)
    for i = 1, v_count do
      pcall(function() tl:SetTrackEnable("video", i, i == track_idx) end)
    end
    wait_sec(0.12)
    local ok_ex, res_ex = pcall(function() return proj:ExportCurrentFrameAsStill(out_path) end)
    exported = (ok_ex and res_ex == true)
  end)

  for i = 1, v_count do
    pcall(function() tl:SetTrackEnable("video", i, orig_enabled[i]) end)
  end
  if #orig_tc > 0 then
    pcall(function() tl:SetCurrentTimecode(orig_tc) end)
  end

  return {
    exported = exported,
    sample_timecode = target_tc,
    track_index = track_idx,
    clip_index = clip_idx,
  }
end

local function handle_apply_image_anim(payload)
  local _, proj, mp, tl = get_context()
  if not proj or not mp or not tl then
    error("Active project, MediaPool, or timeline unavailable.")
  end

  local track_idx = math.max(1, math.floor(safe_num(payload.trackIndex, 2)))
  local clip_idx = math.max(0, math.floor(safe_num(payload.clipIndex, 0)))
  local v_items = tl:GetItemListInTrack("video", track_idx) or {}
  local item = v_items[clip_idx + 1]
  if not item then
    error("Clip index " .. tostring(clip_idx) .. " not found on Track V" .. tostring(track_idx))
  end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), safe_num(payload.fps, 24.0))
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local tl_width = math.max(320, math.floor(safe_num(tl:GetSetting("timelineResolutionWidth"), 1920)))
  local tl_height = math.max(240, math.floor(safe_num(tl:GetSetting("timelineResolutionHeight"), 1080)))

  local base_comp_path = safe_str(payload.baseCompPath, "")
  local export_comp_path = safe_str(payload.exportCompPath, "")
  local preset_id = safe_str(payload.presetId, "pop_up")
  local anim = type(payload.animation) == "table" and payload.animation or {}
  local kfs = type(anim.keyframes) == "table" and anim.keyframes or {}
  local sfx = type(payload.sfx) == "table" and payload.sfx or {}

  -- Remove any previously linked SFX clip before re-applying
  local removed_old_sfx = 0
  local ok_cc0, cc0 = pcall(function() return item:GetFusionCompCount() end)
  if ok_cc0 and type(cc0) == "number" and cc0 > 0 then
    local c0 = _get_best_fusion_comp(item)
    if c0 then
      local ok_m0, old_meta = pcall(function() return c0:GetData("SilenceCut.ImgAnim.Meta") end)
      if ok_m0 and type(old_meta) == "table" and old_meta.sfx_tag then
        removed_old_sfx = _delete_tagged_sfx_clips(tl, old_meta.sfx_tag, old_meta.sfx_track)
      end
    end
  end

  -- Prime/reuse Fusion comp WITHOUT touching DeltaKeyer or Frame & Mask nodes
  local comp, primed_method = _ensure_active_fusion_comp(item, base_comp_path, export_comp_path, true)
  if not comp then
    error("Could not access or create Fusion comp for clip: " .. safe_str(item:GetName(), ""))
  end

  local render_start = 0
  local ok_ca, cattrs = pcall(function() return comp:GetAttrs() end)
  if ok_ca and type(cattrs) == "table" then
    local rs = cattrs.COMPN_RenderStart or cattrs.COMPN_GlobalStart
    if type(rs) == "number" then render_start = math.floor(rs + 0.5) end
  end

  -- Preserve Edit-page Crop by converting it into an upstream Fusion RectangleMask
  -- so animated motion never clips against static Edit-page crop walls!
  local saved_crop = nil
  local ok_sc, prev_crop = pcall(function() return comp:GetData("SilenceCut.ImgAnim.OrigEditCrop") end)
  if ok_sc and type(prev_crop) == "table" and _has_edit_crop(prev_crop) then
    saved_crop = prev_crop
  else
    local cur_crop = _get_edit_crop(item)
    if _has_edit_crop(cur_crop) then
      saved_crop = cur_crop
      pcall(function() comp:SetData("SilenceCut.ImgAnim.OrigEditCrop", cur_crop) end)
      _set_edit_crop(item, { CropLeft = 0.0, CropRight = 0.0, CropTop = 0.0, CropBottom = 0.0 })
    end
  end

  pcall(function() comp:Lock() end)
  local ok_build, build_err = pcall(function()
    -- Idempotently remove only previous SilenceCut_ImgAnim_* nodes (preserves DeltaKeyer!)
    _remove_imganim_nodes(comp)

    local media_out = comp:FindTool("MediaOut1") or _find_fusion_tool_by_id(comp, "MediaOut")
    if not media_out then error("MediaOut1 not found in Fusion comp") end

    local m_in = media_out:FindMainInput(1)
    local upstream_out = m_in and m_in:GetConnectedOutput() or nil
    if not upstream_out then
      local media_in = comp:FindTool("MediaIn1") or _find_fusion_tool_by_id(comp, "MediaIn")
      if media_in then upstream_out = media_in:FindMainOutput(1) end
    end
    if not upstream_out then error("No upstream node found for Image Animation") end

    local current_out = upstream_out

    -- Optional upstream Crop Mask (from saved Edit-page Crop)
    if saved_crop and _has_edit_crop(saved_crop) then
      local src_w, src_h = tl_width, tl_height
      local mpi = item:GetMediaPoolItem()
      local props = mpi and mpi:GetClipProperty() or nil
      if type(props) == "table" and props["Resolution"] then
        local rw, rh = tostring(props["Resolution"]):match("(%d+)%s*[xX×]%s*(%d+)")
        if tonumber(rw) and tonumber(rh) and tonumber(rw) > 0 and tonumber(rh) > 0 then
          src_w, src_h = tonumber(rw), tonumber(rh)
        end
      end

      local l_frac = math.max(0.0, math.min(0.49, (saved_crop.CropLeft or 0.0) / math.max(1, src_w)))
      local r_frac = math.max(0.0, math.min(0.49, (saved_crop.CropRight or 0.0) / math.max(1, src_w)))
      local t_frac = math.max(0.0, math.min(0.49, (saved_crop.CropTop or 0.0) / math.max(1, src_h)))
      local b_frac = math.max(0.0, math.min(0.49, (saved_crop.CropBottom or 0.0) / math.max(1, src_h)))
      local cw = math.max(0.02, 1.0 - l_frac - r_frac)
      local ch = math.max(0.02, 1.0 - t_frac - b_frac)
      local cx = l_frac + cw * 0.5
      local cy = b_frac + ch * 0.5

      local cmask = comp:AddTool("RectangleMask", -32768, -32768)
      local cbg = comp:AddTool("Background", -32768, -32768)
      local cmerge = comp:AddTool("Merge", -32768, -32768)
      if cmask and cbg and cmerge then
        pcall(function() cmask:SetAttrs({ TOOLS_Name = "SilenceCut_ImgAnim_CropMask" }) end)
        pcall(function() cbg:SetAttrs({ TOOLS_Name = "SilenceCut_ImgAnim_CropBG" }) end)
        pcall(function() cmerge:SetAttrs({ TOOLS_Name = "SilenceCut_ImgAnim_CropMerge" }) end)

        pcall(function() cmask:SetInput("Center", { cx, cy }) end)
        pcall(function() cmask:SetInput("Width", cw) end)
        pcall(function() cmask:SetInput("Height", ch) end)
        pcall(function() cmask:SetInput("SoftEdge", 0.0005) end)

        pcall(function() cbg:SetInput("UseFrameFormatSettings", 0) end)
        pcall(function() cbg:SetInput("Depth", 4) end)
        pcall(function() cbg:SetInput("Width", src_w) end)
        pcall(function() cbg:SetInput("Height", src_h) end)
        pcall(function() cbg:SetInput("TopLeftRed", 0.0) end)
        pcall(function() cbg:SetInput("TopLeftGreen", 0.0) end)
        pcall(function() cbg:SetInput("TopLeftBlue", 0.0) end)
        pcall(function() cbg:SetInput("TopLeftAlpha", 0.0) end)

        cmerge:FindMainInput(1):ConnectTo(cbg:FindMainOutput(1))
        cmerge:FindMainInput(2):ConnectTo(current_out)
        _set_lanczos_filter(cmerge)
        local cm_in = _find_tool_input(cmerge, "EffectMask")
        if cm_in then cm_in:ConnectTo(cmask:FindMainOutput(1)) end
        current_out = cmerge:FindMainOutput(1)
      end
    end

    -- Core GPU-accelerated Transform node
    local xf = comp:AddTool("Transform", -32768, -32768)
    if not xf then error("Failed to add SilenceCut_ImgAnim_XF") end
    pcall(function() xf:SetAttrs({ TOOLS_Name = "SilenceCut_ImgAnim_XF" }) end)
    xf:FindMainInput(1):ConnectTo(current_out)

    pcall(function() xf:SetInput("Edges", 0) end)
    pcall(function() xf:SetInput("Pivot", { 0.5, 0.5 }) end)
    _set_lanczos_filter(xf)

    local use_aspect = (anim.use_size_and_aspect ~= false)
    pcall(function() xf:SetInput("UseSizeAndAspect", use_aspect and 1 or 0) end)

    if anim.motion_blur == true then
      pcall(function() xf:SetInput("MotionBlur", 1) end)
      pcall(function() xf:SetInput("Quality", 4) end)
      pcall(function() xf:SetInput("ShutterAngle", 180) end)
    else
      pcall(function() xf:SetInput("MotionBlur", 0) end)
    end

    if use_aspect then
      if type(kfs.size) == "table" and #kfs.size > 0 then
        _apply_bezier_keyframes(comp, xf, "Size", kfs.size, render_start)
      else
        pcall(function() xf:SetInput("Size", 1.0) end)
      end
    else
      if type(kfs.x_size) == "table" and #kfs.x_size > 0 then
        _apply_bezier_keyframes(comp, xf, "XSize", kfs.x_size, render_start)
      else
        pcall(function() xf:SetInput("XSize", 1.0) end)
      end
      if type(kfs.y_size) == "table" and #kfs.y_size > 0 then
        _apply_bezier_keyframes(comp, xf, "YSize", kfs.y_size, render_start)
      else
        pcall(function() xf:SetInput("YSize", 1.0) end)
      end
    end

    _apply_center_keyframes(comp, xf, kfs.center_x, kfs.center_y, render_start)

    if type(kfs.angle) == "table" and #kfs.angle > 0 then
      _apply_bezier_keyframes(comp, xf, "Angle", kfs.angle, render_start)
    else
      pcall(function() xf:SetInput("Angle", 0.0) end)
    end

    current_out = xf:FindMainOutput(1)

    -- Optional Opacity / Glitch Flicker via BrightnessContrast (Gain on RGBA)
    if type(kfs.opacity) == "table" and #kfs.opacity > 0 then
      local fade = comp:AddTool("BrightnessContrast", -32768, -32768)
      if fade then
        pcall(function() fade:SetAttrs({ TOOLS_Name = "SilenceCut_ImgAnim_Fade" }) end)
        fade:FindMainInput(1):ConnectTo(current_out)
        pcall(function() fade:SetInput("Alpha", 1) end)
        pcall(function() fade:SetInput("Red", 1) end)
        pcall(function() fade:SetInput("Green", 1) end)
        pcall(function() fade:SetInput("Blue", 1) end)
        _apply_bezier_keyframes(comp, fade, "Gain", kfs.opacity, render_start)
        current_out = fade:FindMainOutput(1)
      end
    end

    m_in:ConnectTo(current_out)
  end)
  pcall(function() comp:Unlock() end)

  if not ok_build then
    error("Failed to build Image Animation nodes: " .. tostring(build_err))
  end

  -- Place synced, zero-silence SFX clip on target audio track
  local sfx_placed = false
  local sfx_tag = safe_str(sfx.tag, "")
  local sfx_track = math.max(1, math.floor(safe_num(sfx.audioTrackIndex, 3)))
  if sfx.enabled == true and #safe_str(sfx.wavPath, "") > 0 then
    local wav_path = safe_str(sfx.wavPath, "")
    local prev_folder = nil
    pcall(function() prev_folder = mp:GetCurrentFolder() end)
    local sfx_bin = _find_or_create_bin(mp, "SilenceCut_ImgAnim_SFX")
    if sfx_bin then pcall(function() mp:SetCurrentFolder(sfx_bin) end) end

    local cur_a = math.max(1, math.floor(safe_num(tl:GetTrackCount("audio"), 1)))
    while cur_a < sfx_track do
      local ok_add, added = pcall(function() return tl:AddTrack("audio", "stereo") end)
      if not ok_add or not added then pcall(function() tl:AddTrack("audio") end) end
      cur_a = cur_a + 1
    end

    -- Ensure target audio track is enabled so SFX is never silently placed on a disabled track
    pcall(function() tl:SetTrackEnable("audio", sfx_track, true) end)

    local imported = mp:ImportMedia({ wav_path }) or {}
    local mpi = imported[1]
    if not mpi then
      local _, by_path = collect_media_lookup(mp, tl)
      mpi = by_path[wav_path]
    end
    if mpi then
      local start_sec = math.max(0.0, safe_num(sfx.startSec, 0.0))
      local rec_frame = tl_start_frame + math.floor(start_sec * tl_fps + 0.5)
      -- Primary: omit startFrame/endFrame so Resolve appends the full pre-trimmed 48 kHz WAV
      -- without frame-rounding truncation on short 120ms pops
      local clip_info_full = {
        mediaPoolItem = mpi,
        mediaType = 2,
        trackIndex = sfx_track,
        recordFrame = rec_frame,
      }
      local ok_app, app_items = pcall(function() return mp:AppendToTimeline({ clip_info_full }) end)
      local placed_item = (ok_app and type(app_items) == "table" and app_items[1]) and app_items[1] or nil
      local used_fallback = false
      local end_frame = 0
      if not placed_item then
        used_fallback = true
        local dur_ms = safe_num(sfx.durationMs, 300)
        end_frame = math.max(2, math.ceil((dur_ms / 1000.0) * tl_fps))
        local clip_info_fb = {
          mediaPoolItem = mpi,
          mediaType = 2,
          trackIndex = sfx_track,
          recordFrame = rec_frame,
          startFrame = 0,
          endFrame = end_frame,
        }
        ok_app, app_items = pcall(function() return mp:AppendToTimeline({ clip_info_fb }) end)
        placed_item = (ok_app and type(app_items) == "table" and app_items[1]) and app_items[1] or nil
      end
      if placed_item then
        sfx_placed = true
        pcall(function() placed_item:SetClipEnabled(true) end)
      end
      http_request("POST", "/bridge/debug", {
        event = "apply_image_anim_sfx",
        wav_path = wav_path,
        sfx_track = sfx_track,
        rec_frame = rec_frame,
        used_fallback = used_fallback,
        end_frame = end_frame,
        sfx_placed = sfx_placed,
      })
    end

    if prev_folder then pcall(function() mp:SetCurrentFolder(prev_folder) end) end
  end

  pcall(function()
    comp:SetData("SilenceCut.ImgAnim.Meta", {
      preset_id = preset_id,
      sfx_tag = sfx_placed and sfx_tag or "",
      sfx_track = sfx_placed and sfx_track or 0,
    })
  end)

  local committed_ia = _commit_fusion_comp(item, comp, export_comp_path, { "SilenceCut_ImgAnim_XF" }, "ia")
  if committed_ia then comp = committed_ia end

  return {
    applied = true,
    primed_method = primed_method,
    preset_id = preset_id,
    sfx_placed = sfx_placed,
    sfx_tag = sfx_placed and sfx_tag or "",
    sfx_track = sfx_placed and sfx_track or 0,
    removed_old_sfx = removed_old_sfx,
    crop_preserved = (saved_crop ~= nil),
  }
end

local function handle_remove_image_anim(payload)
  local _, proj, _, tl = get_context()
  if not proj or not tl then
    error("Active project or timeline unavailable.")
  end

  local track_idx = math.max(1, math.floor(safe_num(payload.trackIndex, 2)))
  local clip_idx = math.max(0, math.floor(safe_num(payload.clipIndex, 0)))
  local pref_audio = math.floor(safe_num(payload.audioTrackIndex, 0))
  local export_comp_path = safe_str(payload.exportCompPath, "")
  local v_items = tl:GetItemListInTrack("video", track_idx) or {}
  local item = v_items[clip_idx + 1]
  if not item then
    error("Clip index " .. tostring(clip_idx) .. " not found on Track V" .. tostring(track_idx))
  end

  local removed_nodes = 0
  local removed_sfx = 0
  local restored_crop = false

  local ok_cc, cc = pcall(function() return item:GetFusionCompCount() end)
  if ok_cc and type(cc) == "number" and cc > 0 then
    for ci = 1, cc do
      local ok_g, comp = pcall(function() return item:GetFusionCompByIndex(ci) end)
      if ok_g and comp then
        local ok_m, meta = pcall(function() return comp:GetData("SilenceCut.ImgAnim.Meta") end)
        if ok_m and type(meta) == "table" and meta.sfx_tag and #tostring(meta.sfx_tag) > 0 then
          local trk = (meta.sfx_track and meta.sfx_track >= 1) and meta.sfx_track or pref_audio
          removed_sfx = removed_sfx + _delete_tagged_sfx_clips(tl, meta.sfx_tag, trk)
        end

        pcall(function() comp:Lock() end)
        local ok_r, cnt = pcall(_remove_imganim_nodes, comp)
        pcall(function() comp:Unlock() end)
        if ok_r and type(cnt) == "number" then
          removed_nodes = removed_nodes + cnt
        end

        local ok_cr, orig_crop = pcall(function() return comp:GetData("SilenceCut.ImgAnim.OrigEditCrop") end)
        if ok_cr and type(orig_crop) == "table" then
          _set_edit_crop(item, orig_crop)
          pcall(function() comp:SetData("SilenceCut.ImgAnim.OrigEditCrop", nil) end)
          restored_crop = true
        end

        pcall(function() comp:SetData("SilenceCut.ImgAnim.Meta", nil) end)
        if ok_r and type(cnt) == "number" and cnt > 0 and #export_comp_path > 0 then
          _commit_fusion_comp(item, comp, export_comp_path, {}, "rm_ia")
        end
      end
    end
  end

  return {
    timeline_name = safe_str(tl:GetName(), ""),
    track_index = track_idx,
    clip_index = clip_idx,
    removed_nodes = removed_nodes,
    removed_sfx_clips = removed_sfx,
    restored_crop = restored_crop,
  }
end

local function handle_apply_auto_images(payload)
  local _, proj, mp, tl = get_context()
  if not proj or not mp or not tl then
    error("Active project, MediaPool, or timeline unavailable.")
  end

  local clips = payload.clips or {}
  if #clips == 0 then error("clips is empty.") end

  local bin_name = safe_str(payload.binName, "SilenceCut_Images")
  if #bin_name == 0 then bin_name = "SilenceCut_Images" end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), safe_num(payload.timelineFps, 24.0))
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local v_track_idx = math.max(2, math.floor(safe_num(payload.videoTrackIndex, 3)))
  local add_markers = (payload.addMarkers == true)
  local apply_dk = (payload.applyDeltaKeyer == true)
  local base_comp_path = safe_str(payload.baseCompPath, "")
  local export_comp_path = safe_str(payload.exportCompPath, "")
  local key_rgb = type(payload.chromaKeyRgb) == "table" and payload.chromaKeyRgb or { 0.0, 0.6941, 0.251 }
  local key_r = safe_num(key_rgb[1], 0.0)
  local key_g = safe_num(key_rgb[2], 0.6941)
  local key_b = safe_num(key_rgb[3], 0.251)

  local prev_folder = nil
  pcall(function() prev_folder = mp:GetCurrentFolder() end)
  local img_bin = _find_or_create_bin(mp, bin_name)
  if img_bin then
    pcall(function() mp:SetCurrentFolder(img_bin) end)
  end

  -- Ensure target video track exists and is enabled
  local cur_v_tracks = safe_num(tl:GetTrackCount("video"), 1)
  while cur_v_tracks < v_track_idx do
    pcall(function() tl:AddTrack("video") end)
    cur_v_tracks = cur_v_tracks + 1
  end
  pcall(function() tl:SetTrackEnable("video", v_track_idx, true) end)

  local use_range, range_start_f, range_end_f = _resolve_range_frames(tl, payload, tl_fps, tl_start_frame)
  -- Optionally clear existing clips on the target video track (scoped to range when active)
  local removed_prev = 0
  if payload.replaceExisting == true then
    local existing_v = tl:GetItemListInTrack("video", v_track_idx) or {}
    local to_del = {}
    for _, item in ipairs(existing_v) do
      if not use_range or _item_overlaps_frame_range(item, range_start_f, range_end_f) then
        to_del[#to_del + 1] = item
      end
    end
    if #to_del > 0 then
      local ok_del, deleted = pcall(function() return tl:DeleteClips(to_del, false) end)
      if ok_del and deleted then
        removed_prev = #to_del
      end
    end
  end

  local _, by_path = collect_media_lookup(mp, tl)
  local placed_images = 0
  local deltakeyer_applied = 0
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
      -- Hard cap at 5.0 seconds per user preference
      local dur_sec = math.min(5.0, math.max(0.05, safe_num(clip.durationSec, 2.0)))
      local desired_frames = math.max(2, math.floor(dur_sec * tl_fps + 0.5))
      local end_frame = math.max(1, desired_frames - 1)

      -- Respect still's imported MediaPool frame ceiling if present
      local ok_props, props = pcall(function() return mpi:GetClipProperty() end)
      if ok_props and type(props) == "table" then
        local max_frames = safe_num(props["Frames"], 0)
        if max_frames > 1 and end_frame > (math.floor(max_frames) - 1) then
          end_frame = math.max(1, math.floor(max_frames) - 1)
        end
      end

      local offset_sec = math.max(0.0, safe_num(clip.offsetSec, 0.0))
      local rec_frame = tl_start_frame + math.floor(offset_sec * tl_fps + 0.5)

      local v_info = {
        mediaPoolItem = mpi,
        mediaType = 1,
        trackIndex = v_track_idx,
        recordFrame = rec_frame,
        startFrame = 0,
        endFrame = end_frame,
      }
      local ok_v, items_v = pcall(function() return mp:AppendToTimeline({ v_info }) end)
      local placed_item = (ok_v and type(items_v) == "table" and items_v[1]) and items_v[1] or nil
      if placed_item then
        placed_images = placed_images + 1
        pcall(function() placed_item:SetClipEnabled(true) end)

        -- Optional native Fusion DeltaKeyer wiring (Mode B)
        if apply_dk then
          local comp = _ensure_active_fusion_comp(placed_item, base_comp_path, export_comp_path, true)
          if comp then
            pcall(function() comp:Lock() end)
            local ok_dk = pcall(function()
              local media_out = comp:FindTool("MediaOut1") or _find_fusion_tool_by_id(comp, "MediaOut")
              if not media_out then error("MediaOut1 not found") end
              local m_in = media_out:FindMainInput(1)
              local upstream_out = m_in and m_in:GetConnectedOutput() or nil
              if not upstream_out then
                local media_in = comp:FindTool("MediaIn1") or _find_fusion_tool_by_id(comp, "MediaIn")
                if media_in then upstream_out = media_in:FindMainOutput(1) end
              end
              if not upstream_out then error("MediaIn1 not found") end

              local dk = comp:FindTool("SilenceCut_AutoImg_DeltaKeyer") or _find_fusion_tool_by_id(comp, "DeltaKeyer")
              if not dk then
                dk = comp:AddTool("DeltaKeyer", -32768, -32768)
                if not dk then error("Failed to add DeltaKeyer") end
                pcall(function() dk:SetAttrs({ TOOLS_Name = "SilenceCut_AutoImg_DeltaKeyer" }) end)
                local dk_in = dk:FindMainInput(1)
                if dk_in then dk_in:ConnectTo(upstream_out) end
                if m_in then m_in:ConnectTo(dk:FindMainOutput(1)) end
              end
              pcall(function() dk:SetInput("BackgroundRed", key_r) end)
              pcall(function() dk:SetInput("BackgroundGreen", key_g) end)
              pcall(function() dk:SetInput("BackgroundBlue", key_b) end)
            end)
            pcall(function() comp:Unlock() end)
            if ok_dk then
              _commit_fusion_comp(placed_item, comp, export_comp_path, { "SilenceCut_AutoImg_DeltaKeyer" }, "dk")
              deltakeyer_applied = deltakeyer_applied + 1
            end
          end
        end

        if add_markers then
          local frame_off = math.max(0, rec_frame - tl_start_frame)
          local m_name = "Img: " .. safe_str(clip.title, "Image")
          local note_parts = {}
          local c_mode = safe_str(clip.mode, "")
          local c_anim = safe_str(clip.animPreset, "")
          local c_cue = safe_str(clip.spokenCue, "")
          if #c_mode > 0 then note_parts[#note_parts + 1] = c_mode end
          if #c_anim > 0 then note_parts[#note_parts + 1] = "anim:" .. c_anim end
          if #c_cue > 0 then note_parts[#note_parts + 1] = c_cue end
          local m_note = table.concat(note_parts, " | ")
          local ok_m, added_m = pcall(function() return tl:AddMarker(frame_off, "Green", m_name, m_note, 1) end)
          if ok_m and added_m then
            markers_added = markers_added + 1
          end
        end
      else
        failed = failed + 1
        http_request("POST", "/bridge/debug", {
          event = "apply_auto_images_append_failed",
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

  if placed_images == 0 then
    error("AppendToTimeline failed for all Auto Images on Track V" .. tostring(v_track_idx))
  end

  return {
    timeline_name = safe_str(tl:GetName(), ""),
    bin_name = bin_name,
    video_track_index = v_track_idx,
    requested_clips = #clips,
    placed_clips = placed_images,
    deltakeyer_applied = deltakeyer_applied,
    markers_added = markers_added,
    removed_previous = removed_prev,
    missing_files = missing,
    failed_clips = failed,
    timeline_start_frame = tl_start_frame,
    timeline_fps = tl_fps,
  }
end

-- ═══════════════════════════════════════════════════════════════════════════
-- FEATURE 1 (TAB 20): SCREEN ZOOM & PAN FOCUS ANIMATOR (macOS Screen Focus)
-- ═══════════════════════════════════════════════════════════════════════════

local _SF_TOOL_NAMES = {
  "SilenceCut_SF_DimBG",
  "SilenceCut_SF_SpotMask",
  "SilenceCut_SF_DimMerge",
  "SilenceCut_SF_BorderBG",
  "SilenceCut_SF_BorderMask",
  "SilenceCut_SF_BorderMerge",
  "SilenceCut_SF_ZoomXF",
  "SilenceCut_SF_RangeMix",
}

local function _find_screen_focus_tools(comp)
  local found = {}
  if not comp then return found end
  for _, nm in ipairs(_SF_TOOL_NAMES) do
    local t = comp:FindTool(nm)
    if t then found[#found + 1] = t end
  end
  return found
end

local function _remove_screen_focus_nodes(comp)
  if not comp then return false end
  local tools = _find_screen_focus_tools(comp)
  if #tools == 0 then return false end

  local sf_set = {}
  for _, t in ipairs(tools) do sf_set[t] = true end

  local media_in = comp:FindTool("MediaIn1") or _find_fusion_tool_by_id(comp, "MediaIn")
  local media_out = comp:FindTool("MediaOut1") or _find_fusion_tool_by_id(comp, "MediaOut")
  local m_out_in = media_out and media_out:FindMainInput(1) or nil
  local raw_up = media_in and media_in:FindMainOutput(1) or nil

  local first_sf = comp:FindTool("SilenceCut_SF_DimMerge")
    or comp:FindTool("SilenceCut_SF_BorderMerge")
    or comp:FindTool("SilenceCut_SF_ZoomXF")
    or comp:FindTool("SilenceCut_SF_RangeMix")
  if first_sf then
    local f_in = first_sf:FindMainInput(1)
    local f_up = f_in and f_in:GetConnectedOutput() or nil
    if f_up then raw_up = f_up end
  end

  local tail_sf = comp:FindTool("SilenceCut_SF_RangeMix")
    or comp:FindTool("SilenceCut_SF_ZoomXF")
    or comp:FindTool("SilenceCut_SF_BorderMerge")
    or comp:FindTool("SilenceCut_SF_DimMerge")

  local reconnected = false
  if raw_up and tail_sf then
    local downstream_inputs = _find_downstream_inputs(comp, tail_sf)
    for _, d_in in ipairs(downstream_inputs) do
      local ok_dt, d_tool = pcall(function() return d_in:GetTool() end)
      if not (ok_dt and d_tool and sf_set[d_tool]) then
        pcall(function() d_in:ConnectTo(raw_up) end)
        reconnected = true
      end
    end
  end

  if m_out_in and raw_up and not reconnected then
    local cur_up = m_out_in:GetConnectedOutput()
    local cur_tool = nil
    if cur_up then
      local ok_ct, ct = pcall(function() return cur_up:GetTool() end)
      if ok_ct then cur_tool = ct end
    end
    if (not cur_tool) or sf_set[cur_tool] then
      pcall(function() m_out_in:ConnectTo(raw_up) end)
    end
  end
  for _, t in ipairs(tools) do
    pcall(function() t:Delete() end)
  end
  return true
end

local function _set_smooth_spline_keyframes(comp, tool, input_name, kfs, base_frame)
  if not comp or not tool or type(kfs) ~= "table" or #kfs == 0 then return end
  local tbl = {}
  for i, k in ipairs(kfs) do
    local f = base_frame + math.floor(safe_num(k.frame, 0) + 0.5)
    local val = safe_num(k.value, 1.0)
    local prev_f = (i > 1) and (base_frame + math.floor(safe_num(kfs[i - 1].frame, 0) + 0.5)) or f
    local next_f = (i < #kfs) and (base_frame + math.floor(safe_num(kfs[i + 1].frame, 0) + 0.5)) or f
    local lh_x = (i > 1) and (-math.max(1.0, (f - prev_f) * 0.42)) or 0.0
    local rh_x = (i < #kfs) and (math.max(1.0, (next_f - f) * 0.42)) or 0.0
    tbl[f] = { val, LH = { lh_x, 0.0 }, RH = { rh_x, 0.0 } }
  end
  pcall(function()
    local sp = comp:BezierSpline()
    if sp then
      tool[input_name] = sp
      sp:SetKeyFrames(tbl)
    end
  end)
end

local function _set_smooth_xy_keyframes(comp, tool, input_name, kfs, base_frame)
  if not comp or not tool or type(kfs) ~= "table" or #kfs == 0 then return end
  local x_tbl = {}
  local y_tbl = {}
  for i, k in ipairs(kfs) do
    local f = base_frame + math.floor(safe_num(k.frame, 0) + 0.5)
    local xv = safe_num(k.x, 0.5)
    local yv = safe_num(k.y, 0.5)
    local prev_f = (i > 1) and (base_frame + math.floor(safe_num(kfs[i - 1].frame, 0) + 0.5)) or f
    local next_f = (i < #kfs) and (base_frame + math.floor(safe_num(kfs[i + 1].frame, 0) + 0.5)) or f
    local lh_x = (i > 1) and (-math.max(1.0, (f - prev_f) * 0.42)) or 0.0
    local rh_x = (i < #kfs) and (math.max(1.0, (next_f - f) * 0.42)) or 0.0
    x_tbl[f] = { xv, LH = { lh_x, 0.0 }, RH = { rh_x, 0.0 } }
    y_tbl[f] = { yv, LH = { lh_x, 0.0 }, RH = { rh_x, 0.0 } }
  end
  pcall(function()
    local xy = comp:XYPath()
    local sx = comp:BezierSpline()
    local sy = comp:BezierSpline()
    if xy and sx and sy then
      xy.X = sx
      xy.Y = sy
      sx:SetKeyFrames(x_tbl)
      sy:SetKeyFrames(y_tbl)
      tool[input_name] = xy
    end
  end)
end

local function handle_get_screen_focus_context(payload)
  local _, proj, _, tl = get_context()
  if not proj then error("No active Resolve project.") end
  if not tl then error("No active Resolve timeline.") end

  local p = type(payload) == "table" and payload or {}
  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local tl_width = math.max(320, math.floor(safe_num(tl:GetSetting("timelineResolutionWidth"), 1920)))
  local tl_height = math.max(240, math.floor(safe_num(tl:GetSetting("timelineResolutionHeight"), 1080)))
  local v_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("video"), 1)))
  local a_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("audio"), 1)))
  local track_idx = math.max(1, math.floor(safe_num(p.track_index, 2)))
  local audio_track_idx = math.max(1, math.floor(safe_num(p.audio_track_index, 3)))

  local tc = safe_str(tl:GetCurrentTimecode(), "")
  local cur_frame = _timecode_to_frames(tc, tl_fps) or tl_start_frame
  local playhead_sec = math.max(0.0, (cur_frame - tl_start_frame) / tl_fps)

  local mio = _get_mark_in_out_info(tl, tl_fps, tl_start_frame)
  local has_mark = (mio.has_mark_in_out == true)
  local in_abs = mio.mark_in_frame
  local out_abs = mio.mark_out_frame

  local v_items = tl:GetItemListInTrack("video", track_idx) or {}
  local items = json.arr({})
  for idx, it in ipairs(v_items) do
    local mpi = it:GetMediaPoolItem()
    local props = mpi and mpi:GetClipProperty() or {}
    if type(props) ~= "table" then props = {} end
    local s_frame = safe_num(it:GetStart(), tl_start_frame)
    local e_frame = safe_num(it:GetEnd(), tl_start_frame)
    local in_range = true
    if has_mark and in_abs and out_abs then
      in_range = (e_frame > in_abs and s_frame < out_abs)
    end
    local has_sf = false
    local src_w, src_h = nil, nil
    local ok_cc, cc = pcall(function() return it:GetFusionCompCount() end)
    local best_comp = nil
    if ok_cc and type(cc) == "number" and cc > 0 then
      best_comp = _get_best_fusion_comp(it)
      if best_comp and #_find_screen_focus_tools(best_comp) > 0 then has_sf = true end
      if best_comp then
        local scrop = best_comp:FindTool("SilenceCut_FM_SourceCrop")
        if scrop then
          local ok_cw, cw = pcall(function() return scrop:GetInput("XSize") end)
          local ok_ch, ch = pcall(function() return scrop:GetInput("YSize") end)
          if ok_cw and ok_ch and tonumber(cw) and tonumber(ch) and tonumber(cw) > 0 and tonumber(ch) > 0 then
            src_w = math.floor(tonumber(cw) + 0.5)
            src_h = math.floor(tonumber(ch) + 0.5)
          end
        end
      end
    end
    if not (src_w and src_h) and props["Resolution"] then
      local rw, rh = tostring(props["Resolution"]):match("(%d+)%s*[xX×]%s*(%d+)")
      local nw, nh = tonumber(rw), tonumber(rh)
      if nw and nh and nw > 0 and nh > 0 then
        src_w = math.floor(nw)
        src_h = math.floor(nh)
      end
    end
    if not (src_w and src_h) and best_comp then
      local mi = best_comp:FindTool("MediaIn1") or _find_fusion_tool_by_id(best_comp, "MediaIn")
      if mi then
        local ok_ma, mattrs = pcall(function() return mi:GetAttrs() end)
        if ok_ma and type(mattrs) == "table" then
          local nw = tonumber(mattrs.TOOLI_ImageWidth)
          local nh = tonumber(mattrs.TOOLI_ImageHeight)
          if nw and nh and nw > 0 and nh > 0 then
            src_w = math.floor(nw)
            src_h = math.floor(nh)
          end
        end
      end
    end
    local left_off = 0
    local ok_lo, lo_val = pcall(function() return it:GetLeftOffset() end)
    if ok_lo and type(lo_val) == "number" and lo_val > 0 then left_off = lo_val end
    local src_fps = safe_num(props["FPS"], tl_fps)
    if src_fps <= 0 then src_fps = tl_fps end
    local source_start_sec = left_off / src_fps
    items[#items + 1] = {
      clip_index = idx - 1,
      name = safe_str(it:GetName(), "Clip " .. tostring(idx)),
      file_path = safe_str(props["File Path"], ""),
      tl_start = math.max(0.0, (s_frame - tl_start_frame) / tl_fps),
      tl_end = math.max(0.0, (e_frame - tl_start_frame) / tl_fps),
      source_start_sec = source_start_sec,
      source_width = src_w,
      source_height = src_h,
      in_marked_range = in_range,
      has_screen_focus = has_sf,
    }
  end

  return {
    project_name = safe_str(proj:GetName(), ""),
    timeline_name = safe_str(tl:GetName(), ""),
    timeline_fps = tl_fps,
    timeline_width = tl_width,
    timeline_height = tl_height,
    track_index = track_idx,
    audio_track_index = audio_track_idx,
    video_track_count = v_count,
    audio_track_count = a_count,
    playhead_sec = playhead_sec,
    has_mark_in_out = has_mark,
    mark_in_sec = mio.mark_in_sec,
    mark_out_sec = mio.mark_out_sec,
    items = items,
  }
end

local function handle_export_screen_focus_video_preview(payload)
  local _, proj, _, tl = get_context()
  if not proj or not tl then
    error("Active project or timeline unavailable.")
  end

  local p = type(payload) == "table" and payload or {}
  local track_idx = math.max(1, math.floor(safe_num(p.trackIndex, 2)))
  local output_dir = safe_str(p.outputDir, "")
  local custom_name = safe_str(p.customName, "sf_preview")
  if #output_dir == 0 then error("Missing outputDir for video preview render.") end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local tl_end_frame = safe_num(tl:GetEndFrame(), tl_start_frame + math.floor(tl_fps * 5))
  local tl_width = math.max(320, math.floor(safe_num(tl:GetSetting("timelineResolutionWidth"), 1920)))
  local tl_height = math.max(240, math.floor(safe_num(tl:GetSetting("timelineResolutionHeight"), 1080)))

  local in_sec = safe_num(p.markInSec, 0.0)
  local out_sec = safe_num(p.markOutSec, in_sec + 2.0)
  local mark_in = math.max(tl_start_frame, tl_start_frame + math.floor(in_sec * tl_fps + 0.5))
  local mark_out = math.min(tl_end_frame, tl_start_frame + math.floor(out_sec * tl_fps + 0.5))
  if mark_out <= mark_in then
    mark_out = math.min(tl_end_frame, mark_in + math.max(6, math.floor(tl_fps)))
  end

  local out_w, out_h = 1280, 720
  if tl_height > tl_width then
    out_w, out_h = 720, 1280
  end

  local orig_page = nil
  pcall(function() orig_page = resolve:GetCurrentPage() end)

  local v_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("video"), 1)))
  local orig_enabled = {}
  for i = 1, v_count do
    local ok_e, en = pcall(function() return tl:GetIsTrackEnabled("video", i) end)
    orig_enabled[i] = (not ok_e) or (en ~= false)
  end

  local pid = nil
  local rendered_path = ""
  local render_err = nil
  local bypassed_comps = {}
  local function _restore_bypassed()
    for _, rec in ipairs(bypassed_comps) do
      pcall(function()
        rec.comp:Lock()
        rec.m_in:ConnectTo(rec.prev_out)
        rec.comp:Unlock()
      end)
    end
    bypassed_comps = {}
  end

  local ok_run, run_err = pcall(function()
    -- Temporarily bypass Frame & Mask outer placement (FM_Cutout..FM_Shadow) and existing Screen Focus
    -- nodes on clips inside the marked range so the preview video matches the 1:1 unmasked macOS screen
    -- content entering SilenceCut_SF_* (preserving FM_SourceCrop / FM_InnerXF if present).
    local track_items = tl:GetItemListInTrack("video", track_idx) or {}
    for _, it in ipairs(track_items) do
      local sf = safe_num(it:GetStart(), tl_start_frame)
      local ef = safe_num(it:GetEnd(), tl_start_frame)
      if ef > mark_in and sf < mark_out then
        local ok_cc, cc = pcall(function() return it:GetFusionCompCount() end)
        if ok_cc and type(cc) == "number" and cc > 0 then
          local comp = _get_best_fusion_comp(it)
          if comp and (#_find_frame_mask_tools(comp) > 0 or #_find_screen_focus_tools(comp) > 0) then
            local media_out = comp:FindTool("MediaOut1") or _find_fusion_tool_by_id(comp, "MediaOut")
            local m_in = media_out and media_out:FindMainInput(1) or nil
            local prev_out = m_in and m_in:GetConnectedOutput() or nil
            local fm_inner = comp:FindTool("SilenceCut_FM_InnerXF")
            local raw_up = nil
            if fm_inner then
              raw_up = fm_inner:FindMainOutput(1)
            else
              local first_sf = comp:FindTool("SilenceCut_SF_DimMerge")
                or comp:FindTool("SilenceCut_SF_BorderMerge")
                or comp:FindTool("SilenceCut_SF_ZoomXF")
                or comp:FindTool("SilenceCut_SF_RangeMix")
              if first_sf then
                local fin = first_sf:FindMainInput(1)
                raw_up = fin and fin:GetConnectedOutput() or nil
              end
              if not raw_up then
                raw_up = _find_frame_mask_upstream(comp)
              end
            end
            if m_in and prev_out and raw_up and prev_out ~= raw_up then
              pcall(function()
                comp:Lock()
                m_in:ConnectTo(raw_up)
                comp:Unlock()
              end)
              bypassed_comps[#bypassed_comps + 1] = { comp = comp, m_in = m_in, prev_out = prev_out }
            end
          end
        end
      end
    end

    -- Solo the selected track so compound clips / multi-image tracks render cleanly
    for i = 1, v_count do
      pcall(function() tl:SetTrackEnable("video", i, i == track_idx) end)
    end

    local ext = "mp4"
    local ok_fmt, fmt_res = pcall(function()
      return proj:SetCurrentRenderFormatAndCodec("mp4", "H264")
    end)
    if not (ok_fmt and fmt_res == true) then
      local ok_qt, qt_res = pcall(function()
        return proj:SetCurrentRenderFormatAndCodec("QuickTime", "H264")
      end)
      if ok_qt and qt_res == true then
        ext = "mov"
      end
    end

    local settings = {
      SelectAllFrames = false,
      MarkIn = mark_in,
      MarkOut = mark_out,
      TargetDir = output_dir,
      CustomName = custom_name,
      ExportVideo = true,
      ExportAudio = false,
      FormatWidth = out_w,
      FormatHeight = out_h,
    }
    local ok_set, set_res = pcall(function() return proj:SetRenderSettings(settings) end)
    if not (ok_set and set_res == true) then
      error("Resolve SetRenderSettings failed for Screen Focus video preview.")
    end

    local ok_add, job_id = pcall(function() return proj:AddRenderJob() end)
    if not ok_add or job_id == nil or tostring(job_id) == "" then
      error("Resolve AddRenderJob returned empty job ID.")
    end
    pid = tostring(job_id)

    local ok_start, start_res = pcall(function() return proj:StartRendering(pid) end)
    if not (ok_start and start_res == true) then
      error("Resolve StartRendering failed for Screen Focus video preview.")
    end

    local guard = 0
    while guard < 600 do
      local ok_prog, in_prog = pcall(function() return proj:IsRenderingInProgress() end)
      if not ok_prog or in_prog ~= true then
        break
      end
      wait_sec(0.2)
      guard = guard + 1
    end

    local ok_st, st = pcall(function() return proj:GetRenderJobStatus(pid) end)
    if ok_st and type(st) == "table" then
      local job_status = safe_str(st["JobStatus"], "")
      if job_status == "Failed" or job_status == "Cancelled" then
        error("Resolve video preview render " .. job_status .. ": " .. safe_str(st["Error"], "unknown error"))
      end
    end

    local cand_mp4 = output_dir .. "/" .. custom_name .. ".mp4"
    local cand_mov = output_dir .. "/" .. custom_name .. ".mov"
    if _safe_file_exists(cand_mp4) then
      rendered_path = cand_mp4
    elseif _safe_file_exists(cand_mov) then
      rendered_path = cand_mov
    else
      rendered_path = output_dir .. "/" .. custom_name .. "." .. ext
    end
  end)

  _restore_bypassed()
  if pid and #pid > 0 then
    pcall(function() proj:DeleteRenderJob(pid) end)
  end
  for i = 1, v_count do
    pcall(function() tl:SetTrackEnable("video", i, orig_enabled[i]) end)
  end
  if orig_page and #tostring(orig_page) > 0 then
    pcall(function() resolve:OpenPage(orig_page) end)
  end

  if not ok_run then
    render_err = tostring(run_err)
    error(render_err)
  end

  return {
    rendered = true,
    video_path = rendered_path,
    track_index = track_idx,
  }
end

local function handle_apply_screen_focus(payload)
  local pm, proj, mp, tl = get_context()
  if not proj or not tl then
    error("Active project or timeline unavailable.")
  end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local tl_width = math.max(320, math.floor(safe_num(tl:GetSetting("timelineResolutionWidth"), 1920)))
  local tl_height = math.max(240, math.floor(safe_num(tl:GetSetting("timelineResolutionHeight"), 1080)))

  local source_mode = safe_str(payload.sourceMode, "timeline_clip")
  local attached_img_path = safe_str(payload.attachedImagePath, "")
  local track_idx = math.max(1, math.floor(safe_num(payload.trackIndex, 2)))
  local audio_track_idx = math.max(1, math.floor(safe_num(payload.audioTrackIndex, 3)))
  local use_mark = (payload.useMarkInOut ~= false)
  local clip_indices = type(payload.clipIndices) == "table" and payload.clipIndices or {}
  local duration_sec = math.max(0.5, safe_num(payload.durationSec, 3.5))

  local emphasis_mode = safe_str(payload.emphasisMode, "spotlight_dim")
  local focus_box_w = safe_num(payload.focusBoxWidth, 0.34)
  local focus_box_h = safe_num(payload.focusBoxHeight, 0.20)
  local focus_box_r = safe_num(payload.focusBoxCornerRadius, 0.08)
  local highlight_rgb = type(payload.highlightRGB) == "table" and payload.highlightRGB or { 0.96, 0.62, 0.04 }
  local highlight_bw = safe_num(payload.highlightBorderWidth, 0.0045)

  local base_comp_path = safe_str(payload.baseCompPath, "")
  local export_comp_path = safe_str(payload.exportCompPath, "")
  local persist_comp_dir = safe_str(payload.persistCompDir, "")
  local kfs = type(payload.keyframes) == "table" and payload.keyframes or {}
  local sfx_cues = type(payload.sfxCues) == "table" and payload.sfxCues or {}

  local has_mark = false
  local in_abs = nil
  local out_abs = nil
  if use_mark then
    if payload.markInSec ~= nil and payload.markOutSec ~= nil and safe_num(payload.markOutSec, 0) > safe_num(payload.markInSec, 0) then
      has_mark = true
      in_abs = tl_start_frame + math.floor(safe_num(payload.markInSec, 0) * tl_fps + 0.5)
      out_abs = tl_start_frame + math.floor(safe_num(payload.markOutSec, 0) * tl_fps + 0.5)
    else
      local mio = _get_mark_in_out_info(tl, tl_fps, tl_start_frame)
      if mio.has_mark_in_out then
        has_mark = true
        in_abs = mio.mark_in_frame
        out_abs = mio.mark_out_frame
      end
    end
  end

  local target_items = {}
  local segment_start_frame = in_abs

  if source_mode == "attached_image" then
    if #attached_img_path == 0 or not _safe_file_exists(attached_img_path) then
      error("Attached image file not found: " .. attached_img_path)
    end
    local v_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("video"), 1)))
    while v_count < track_idx do
      tl:AddTrack("video")
      v_count = v_count + 1
    end
    local rec_frame = in_abs
    if not rec_frame then
      local tc = safe_str(tl:GetCurrentTimecode(), "")
      rec_frame = _timecode_to_frames(tc, tl_fps) or tl_start_frame
    end
    local dur_frames = (has_mark and in_abs and out_abs and out_abs > in_abs) and (out_abs - in_abs) or math.max(12, math.floor(duration_sec * tl_fps + 0.5))
    segment_start_frame = rec_frame

    local root = mp:GetRootFolder()
    local sf_bin = nil
    for _, sub in ipairs(root:GetSubFolderList() or {}) do
      if sub:GetName() == "SilenceCut Screen Focus" then sf_bin = sub break end
    end
    if not sf_bin then sf_bin = mp:AddSubFolder(root, "SilenceCut Screen Focus") end
    if sf_bin then mp:SetCurrentFolder(sf_bin) end

    local imported = mp:ImportMedia({ attached_img_path })
    local mpi = (type(imported) == "table" and #imported > 0) and imported[1] or nil
    if not mpi then error("Failed to import attached image into Resolve Media Pool.") end

    local clip_info = {
      mediaPoolItem = mpi,
      startFrame = 0,
      endFrame = dur_frames - 1,
      trackIndex = track_idx,
      recordFrame = rec_frame,
      mediaType = 1,
    }
    local ok_app, added = pcall(function() return mp:AppendToTimeline({ clip_info }) end)
    if not (ok_app and type(added) == "table" and #added > 0) then
      error("Failed to place attached image on Track V" .. tostring(track_idx))
    end
    target_items[#target_items + 1] = { idx = 0, item = added[1] }
  else
    local v_items = tl:GetItemListInTrack("video", track_idx) or {}
    if #v_items == 0 then
      error("No video clips found on Track V" .. tostring(track_idx))
    end
    local target_set = {}
    if #clip_indices > 0 then
      for _, c_idx in ipairs(clip_indices) do
        target_set[math.floor(safe_num(c_idx, -1)) + 1] = true
      end
    elseif has_mark and in_abs and out_abs then
      for idx, item in ipairs(v_items) do
        local sf = safe_num(item:GetStart(), tl_start_frame)
        local ef = safe_num(item:GetEnd(), tl_start_frame)
        if ef > in_abs and sf < out_abs then
          target_set[idx] = true
        end
      end
    else
      for idx = 1, #v_items do target_set[idx] = true end
    end
    for idx, item in ipairs(v_items) do
      if target_set[idx] then
        target_items[#target_items + 1] = { idx = idx - 1, item = item }
        if not segment_start_frame then
          segment_start_frame = safe_num(item:GetStart(), tl_start_frame)
        end
      end
    end
  end

  if #target_items == 0 then
    error("No matching clips found on Track V" .. tostring(track_idx))
  end

  local applied = 0
  local last_err = nil

  for _, entry in ipairs(target_items) do
    local item = entry.item
    local clip_idx = entry.idx
    local comp, _ = _ensure_active_fusion_comp(item, base_comp_path, export_comp_path, true)
    if comp then
      local ok_build, build_err = pcall(function()
        comp:Lock()
        _remove_screen_focus_nodes(comp)

        local attrs = comp:GetAttrs() or {}
        local render_start = safe_num(attrs.COMPN_RenderStart, 0)
        local render_end = safe_num(attrs.COMPN_RenderEnd, 1000)
        local clip_s_f = safe_num(item:GetStart(), tl_start_frame)
        local clip_e_f = safe_num(item:GetEnd(), clip_s_f + 1)
        local active_start = render_start
        local active_end = render_end
        local is_partial_subrange = false

        if source_mode == "timeline_clip" and has_mark and in_abs and out_abs then
          local sub_in = math.max(clip_s_f, in_abs)
          local sub_out = math.min(clip_e_f, out_abs)
          if sub_out > sub_in and (sub_in > clip_s_f + 1 or sub_out < clip_e_f - 1) then
            is_partial_subrange = true
            active_start = render_start + (sub_in - clip_s_f)
            active_end = render_start + (sub_out - clip_s_f)
          end
        end

        local media_in = comp:FindTool("MediaIn1") or _find_fusion_tool_by_id(comp, "MediaIn")
        local media_out = comp:FindTool("MediaOut1") or _find_fusion_tool_by_id(comp, "MediaOut")
        if not media_in or not media_out then
          error("Missing MediaIn1 or MediaOut1 in Fusion comp")
        end

        local m_out_in = media_out:FindMainInput(1)
        -- Golden topology invariant with Frame & Mask:
        -- MediaIn1 -> [FM_SourceCrop] -> FM_InnerXF -> [SilenceCut_SF_*] -> FM_Cutout(FG=input2, Mask=FM_Shape)
        --   -> [FM_BorderMerge] -> FM_PlaceXF -> [FM_Shadow] -> [FM_RangeMix] -> MediaOut1.
        -- Splicing Screen Focus UPSTREAM of SilenceCut_FM_Cutout guarantees that zoom, pan, spotlight dim,
        -- and highlight borders are strictly clipped inside the rounded macOS screen frame and never bleed
        -- onto the outer wallpaper or distort the frame border/shadow.
        local fm_cutout = comp:FindTool("SilenceCut_FM_Cutout")
        local fm_fg_in = fm_cutout and fm_cutout:FindMainInput(2) or nil
        local target_downstream_in = fm_fg_in or m_out_in
        if not target_downstream_in then
          error("No downstream input found for Screen Focus in Fusion comp")
        end

        local upstream_out = target_downstream_in:GetConnectedOutput()
        if not upstream_out and fm_fg_in then
          local fm_inner = comp:FindTool("SilenceCut_FM_InnerXF")
          if fm_inner then upstream_out = fm_inner:FindMainOutput(1) end
        end
        if not upstream_out then upstream_out = media_in:FindMainOutput(1) end
        local current_out = upstream_out

        -- Match DimBG & BorderBG pixel dimensions to the exact upstream image (e.g. cropped OBS region
        -- or native 2940x1912 Retina screenshot) so spotlight dimming covers 100% of the screen edge-to-edge.
        local sf_w, sf_h = tl_width, tl_height
        local scrop = comp:FindTool("SilenceCut_FM_SourceCrop")
        local resolved_sf_dim = false
        if scrop then
          local ok_cw, cw = pcall(function() return scrop:GetInput("XSize") end)
          local ok_ch, ch = pcall(function() return scrop:GetInput("YSize") end)
          if ok_cw and ok_ch and tonumber(cw) and tonumber(ch) and tonumber(cw) > 0 and tonumber(ch) > 0 then
            sf_w = math.floor(tonumber(cw) + 0.5)
            sf_h = math.floor(tonumber(ch) + 0.5)
            resolved_sf_dim = true
          end
        end
        if not resolved_sf_dim then
          local mpi = item:GetMediaPoolItem()
          local props = mpi and mpi:GetClipProperty() or nil
          if type(props) == "table" and props["Resolution"] then
            local rw, rh = tostring(props["Resolution"]):match("(%d+)%s*[xX×]%s*(%d+)")
            local nw, nh = tonumber(rw), tonumber(rh)
            if nw and nh and nw > 0 and nh > 0 then
              sf_w, sf_h = math.floor(nw), math.floor(nh)
              resolved_sf_dim = true
            end
          end
        end
        if not resolved_sf_dim then
          local ok_ma, mattrs = pcall(function() return media_in:GetAttrs() end)
          if ok_ma and type(mattrs) == "table" then
            local nw = tonumber(mattrs.TOOLI_ImageWidth)
            local nh = tonumber(mattrs.TOOLI_ImageHeight)
            if nw and nh and nw > 0 and nh > 0 then
              sf_w, sf_h = math.floor(nw), math.floor(nh)
            end
          end
        end

        local has_spotlight = (payload.hasSpotlight == true) or (payload.hasSpotlight == nil and emphasis_mode == "spotlight_dim")
        local has_highlight = (payload.hasHighlight == true) or (payload.hasHighlight == nil and emphasis_mode == "highlight_box")

        if has_spotlight then
          local dim_bg = comp:AddTool("Background", -32768, -32768)
          local spot_mask = comp:AddTool("RectangleMask", -32768, -32768)
          local dim_merge = comp:AddTool("Merge", -32768, -32768)
          if dim_bg and spot_mask and dim_merge then
            pcall(function() dim_bg:SetAttrs({ TOOLS_Name = "SilenceCut_SF_DimBG" }) end)
            pcall(function() spot_mask:SetAttrs({ TOOLS_Name = "SilenceCut_SF_SpotMask" }) end)
            pcall(function() dim_merge:SetAttrs({ TOOLS_Name = "SilenceCut_SF_DimMerge" }) end)

            pcall(function() dim_bg:SetInput("UseFrameFormatSettings", 0) end)
            pcall(function() dim_bg:SetInput("Depth", 4) end)
            pcall(function() dim_bg:SetInput("Width", sf_w) end)
            pcall(function() dim_bg:SetInput("Height", sf_h) end)
            pcall(function() dim_bg:SetInput("TopLeftRed", 0.0) end)
            pcall(function() dim_bg:SetInput("TopLeftGreen", 0.0) end)
            pcall(function() dim_bg:SetInput("TopLeftBlue", 0.0) end)
            _set_smooth_spline_keyframes(comp, dim_bg, "TopLeftAlpha", kfs.spotlight_keyframes or kfs.emphasis_keyframes, active_start)

            if type(kfs.width_keyframes) == "table" and #kfs.width_keyframes > 0 then
              _set_smooth_spline_keyframes(comp, spot_mask, "Width", kfs.width_keyframes, active_start)
            else
              pcall(function() spot_mask:SetInput("Width", focus_box_w) end)
            end
            if type(kfs.height_keyframes) == "table" and #kfs.height_keyframes > 0 then
              _set_smooth_spline_keyframes(comp, spot_mask, "Height", kfs.height_keyframes, active_start)
            else
              pcall(function() spot_mask:SetInput("Height", focus_box_h) end)
            end
            if type(kfs.corner_radius_keyframes) == "table" and #kfs.corner_radius_keyframes > 0 then
              _set_smooth_spline_keyframes(comp, spot_mask, "CornerRadius", kfs.corner_radius_keyframes, active_start)
            else
              pcall(function() spot_mask:SetInput("CornerRadius", focus_box_r) end)
            end
            pcall(function() spot_mask:SetInput("SoftEdge", 0.014) end)
            pcall(function() spot_mask:SetInput("Invert", 1) end)
            _set_smooth_xy_keyframes(comp, spot_mask, "Center", kfs.focus_keyframes, active_start)

            dim_merge:FindMainInput(1):ConnectTo(current_out)
            dim_merge:FindMainInput(2):ConnectTo(dim_bg:FindMainOutput(1))
            _set_lanczos_filter(dim_merge)
            local dm_mask = _find_tool_input(dim_merge, "EffectMask")
            if dm_mask then dm_mask:ConnectTo(spot_mask:FindMainOutput(1)) end
            current_out = dim_merge:FindMainOutput(1)
          end
        end

        if has_highlight then
          local b_bg = comp:AddTool("Background", -32768, -32768)
          local b_mask = comp:AddTool("RectangleMask", -32768, -32768)
          local b_merge = comp:AddTool("Merge", -32768, -32768)
          if b_bg and b_mask and b_merge then
            pcall(function() b_bg:SetAttrs({ TOOLS_Name = "SilenceCut_SF_BorderBG" }) end)
            pcall(function() b_mask:SetAttrs({ TOOLS_Name = "SilenceCut_SF_BorderMask" }) end)
            pcall(function() b_merge:SetAttrs({ TOOLS_Name = "SilenceCut_SF_BorderMerge" }) end)

            pcall(function() b_bg:SetInput("UseFrameFormatSettings", 0) end)
            pcall(function() b_bg:SetInput("Depth", 4) end)
            pcall(function() b_bg:SetInput("Width", sf_w) end)
            pcall(function() b_bg:SetInput("Height", sf_h) end)
            pcall(function() b_bg:SetInput("TopLeftRed", tonumber(highlight_rgb[1]) or 0.96) end)
            pcall(function() b_bg:SetInput("TopLeftGreen", tonumber(highlight_rgb[2]) or 0.62) end)
            pcall(function() b_bg:SetInput("TopLeftBlue", tonumber(highlight_rgb[3]) or 0.04) end)
            _set_smooth_spline_keyframes(comp, b_bg, "TopLeftAlpha", kfs.highlight_keyframes or kfs.emphasis_keyframes, active_start)

            if type(kfs.width_keyframes) == "table" and #kfs.width_keyframes > 0 then
              _set_smooth_spline_keyframes(comp, b_mask, "Width", kfs.width_keyframes, active_start)
            else
              pcall(function() b_mask:SetInput("Width", focus_box_w) end)
            end
            if type(kfs.height_keyframes) == "table" and #kfs.height_keyframes > 0 then
              _set_smooth_spline_keyframes(comp, b_mask, "Height", kfs.height_keyframes, active_start)
            else
              pcall(function() b_mask:SetInput("Height", focus_box_h) end)
            end
            if type(kfs.corner_radius_keyframes) == "table" and #kfs.corner_radius_keyframes > 0 then
              _set_smooth_spline_keyframes(comp, b_mask, "CornerRadius", kfs.corner_radius_keyframes, active_start)
            else
              pcall(function() b_mask:SetInput("CornerRadius", focus_box_r) end)
            end
            pcall(function() b_mask:SetInput("Solid", 0) end)
            pcall(function() b_mask:SetInput("BorderWidth", highlight_bw) end)
            pcall(function() b_mask:SetInput("SoftEdge", 0.001) end)
            _set_smooth_xy_keyframes(comp, b_mask, "Center", kfs.focus_keyframes, active_start)

            b_merge:FindMainInput(1):ConnectTo(current_out)
            b_merge:FindMainInput(2):ConnectTo(b_bg:FindMainOutput(1))
            _set_lanczos_filter(b_merge)
            local bm_mask = _find_tool_input(b_merge, "EffectMask")
            if bm_mask then bm_mask:ConnectTo(b_mask:FindMainOutput(1)) end
            current_out = b_merge:FindMainOutput(1)
          end
        end

        local zoom_xf = comp:AddTool("Transform", -32768, -32768)
        if not zoom_xf then error("Failed to add SilenceCut_SF_ZoomXF") end
        pcall(function() zoom_xf:SetAttrs({ TOOLS_Name = "SilenceCut_SF_ZoomXF" }) end)
        zoom_xf:FindMainInput(1):ConnectTo(current_out)
        pcall(function() zoom_xf:SetInput("Pivot", { 0.5, 0.5 }) end)
        pcall(function() zoom_xf:SetInput("Edges", 0) end)
        _set_lanczos_filter(zoom_xf)
        _set_smooth_spline_keyframes(comp, zoom_xf, "Size", kfs.size_keyframes, active_start)
        _set_smooth_xy_keyframes(comp, zoom_xf, "Center", kfs.center_keyframes, active_start)

        local final_out = zoom_xf:FindMainOutput(1)
        if is_partial_subrange then
          local mix = comp:AddTool("Dissolve", -32768, -32768)
          if mix then
            pcall(function() mix:SetAttrs({ TOOLS_Name = "SilenceCut_SF_RangeMix" }) end)
            mix:FindMainInput(1):ConnectTo(upstream_out)
            mix:FindMainInput(2):ConnectTo(final_out)
            local mkf = {}
            mkf[math.max(render_start, active_start - 1)] = { 0.0 }
            mkf[active_start] = { 1.0 }
            mkf[active_end] = { 1.0 }
            mkf[math.min(render_end, active_end + 1)] = { 0.0 }
            pcall(function()
              local msp = comp:BezierSpline()
              if msp then mix.Mix = msp; msp:SetKeyFrames(mkf) end
            end)
            final_out = mix:FindMainOutput(1)
          end
        end

        target_downstream_in:ConnectTo(final_out)
      end)
      pcall(function() comp:Unlock() end)

      if ok_build then
        local persist_path = nil
        if #persist_comp_dir > 0 then
          persist_path = persist_comp_dir .. "/sf_v" .. tostring(track_idx) .. "_c" .. tostring(clip_idx) .. ".comp"
        end
        _commit_fusion_comp(item, comp, export_comp_path, { "SilenceCut_SF_ZoomXF" }, "sf", persist_path)
        applied = applied + 1
      else
        last_err = tostring(build_err)
      end
    end
  end

  if applied == 0 then
    error("Could not apply Screen Focus on Track V" .. tostring(track_idx) .. (last_err and (" (" .. last_err .. ")") or ""))
  end

  local sfx_added = 0
  if #sfx_cues > 0 and segment_start_frame then
    local a_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("audio"), 1)))
    while a_count < audio_track_idx do
      tl:AddTrack("audio")
      a_count = a_count + 1
    end
    local root = mp:GetRootFolder()
    local sf_bin = nil
    for _, sub in ipairs(root:GetSubFolderList() or {}) do
      if sub:GetName() == "SilenceCut Screen Focus" then sf_bin = sub break end
    end
    if not sf_bin then sf_bin = mp:AddSubFolder(root, "SilenceCut Screen Focus") end
    if sf_bin then mp:SetCurrentFolder(sf_bin) end

    for _, cue in ipairs(sfx_cues) do
      local fpath = safe_str(cue.file_path, "")
      if #fpath > 0 and _safe_file_exists(fpath) then
        local imp = mp:ImportMedia({ fpath })
        local mpi = (type(imp) == "table" and #imp > 0) and imp[1] or nil
        if mpi then
          local rec_f = segment_start_frame + math.floor(safe_num(cue.offset_sec, 0) * tl_fps + 0.5)
          local dur_f = math.max(4, math.floor(safe_num(cue.duration_sec, 0.5) * tl_fps + 0.5))
          local a_info = {
            mediaPoolItem = mpi,
            startFrame = 0,
            endFrame = dur_f - 1,
            trackIndex = audio_track_idx,
            recordFrame = rec_f,
            mediaType = 2,
          }
          local ok_a, res_a = pcall(function() return mp:AppendToTimeline({ a_info }) end)
          if ok_a and type(res_a) == "table" and #res_a > 0 then
            sfx_added = sfx_added + 1
          end
        end
      end
    end
  end

  local project_saved = false
  if pm and pm.SaveProject then
    local ok_sp, res_sp = pcall(function() return pm:SaveProject() end)
    project_saved = (ok_sp and res_sp == true)
  end

  return {
    timeline_name = safe_str(tl:GetName(), ""),
    track_index = track_idx,
    audio_track_index = audio_track_idx,
    applied_clips = applied,
    sfx_clips_added = sfx_added,
    project_saved = project_saved,
  }
end

local function handle_remove_screen_focus(payload)
  local pm, proj, _, tl = get_context()
  if not proj or not tl then
    error("Active project or timeline unavailable.")
  end

  local track_idx = math.max(1, math.floor(safe_num(payload.trackIndex, 2)))
  local audio_track_idx = math.max(1, math.floor(safe_num(payload.audioTrackIndex, 3)))
  local clip_indices = type(payload.clipIndices) == "table" and payload.clipIndices or {}
  local export_comp_path = safe_str(payload.exportCompPath, "")
  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start_frame = safe_num(tl:GetStartFrame(), 0)
  local use_range, range_start_f, range_end_f = _resolve_range_frames(tl, payload, tl_fps, tl_start_frame)

  local v_items = tl:GetItemListInTrack("video", track_idx) or {}
  local target_set = {}
  if #clip_indices > 0 then
    for _, c_idx in ipairs(clip_indices) do
      target_set[math.floor(safe_num(c_idx, -1)) + 1] = true
    end
  elseif use_range then
    for idx, it in ipairs(v_items) do
      if _item_overlaps_frame_range(it, range_start_f, range_end_f) then
        target_set[idx] = true
      end
    end
  else
    for idx = 1, #v_items do target_set[idx] = true end
  end

  local removed = 0
  for idx, item in ipairs(v_items) do
    if target_set[idx] then
      local ok_cc, cc = pcall(function() return item:GetFusionCompCount() end)
      if ok_cc and type(cc) == "number" and cc > 0 then
        local cleaned = false
        local last_comp = nil
        for ci = 1, cc do
          local ok_g, comp = pcall(function() return item:GetFusionCompByIndex(ci) end)
          if ok_g and comp then
            pcall(function() comp:Lock() end)
            local ok_r, did_r = pcall(_remove_screen_focus_nodes, comp)
            pcall(function() comp:Unlock() end)
            if ok_r and did_r == true then
              cleaned = true
              last_comp = comp
            end
          end
        end
        if cleaned then
          if last_comp then
            _commit_fusion_comp(item, last_comp, export_comp_path, {}, "rm_sf")
          end
          removed = removed + 1
        end
      end
    end
  end

  local removed_sfx = 0
  local a_items = tl:GetItemListInTrack("audio", audio_track_idx) or {}
  local to_del = {}
  for _, ait in ipairs(a_items) do
    local nm = safe_str(ait:GetName(), "")
    if string.sub(nm, 1, 3) == "sf_" then
      if (not use_range) or _item_overlaps_frame_range(ait, range_start_f, range_end_f) then
        to_del[#to_del + 1] = ait
      end
    end
  end
  if #to_del > 0 and tl.DeleteClips then
    local ok_d = pcall(function() tl:DeleteClips(to_del, false) end)
    if ok_d then removed_sfx = #to_del end
  end

  local project_saved = false
  if (removed > 0 or removed_sfx > 0) and pm and pm.SaveProject then
    local ok_sp, res_sp = pcall(function() return pm:SaveProject() end)
    project_saved = (ok_sp and res_sp == true)
  end

  return {
    timeline_name = safe_str(tl:GetName(), ""),
    track_index = track_idx,
    removed_clips = removed,
    removed_sfx_clips = removed_sfx,
    project_saved = project_saved,
  }
end

-- ===========================================================================
-- Background Wallpaper (V1 Auto-Loop + Smart Track Shift + Compound Preview)
-- ===========================================================================

local _WALLPAPER_ITEM_PROPS = {
  "Pan", "Tilt", "ZoomX", "ZoomY", "ZoomGang", "RotationAngle",
  "AnchorPointX", "AnchorPointY", "Pitch", "Yaw", "FlipX", "FlipY",
  "CropLeft", "CropRight", "CropTop", "CropBottom", "CropSoftness", "CropRetain",
  "Scaling", "ResizeFilter",
  "DynamicZoomEase", "CompositeMode", "Opacity", "Distortion",
  "RetimeProcess", "MotionEstimation",
}

local function _parse_tc_to_frames(tc_str, fps)
  if type(tc_str) ~= "string" or #tc_str == 0 then return 0 end
  local hh, mm, ss, ff = tc_str:match("(%d+):(%d+):(%d+)[:;](%d+)")
  if not hh then return 0 end
  local f = math.max(1, math.floor(safe_num(fps, 24) + 0.5))
  return ((tonumber(hh) * 3600 + tonumber(mm) * 60 + tonumber(ss)) * f) + tonumber(ff)
end

local function _parse_resolution_wh(res_str)
  if type(res_str) ~= "string" then return 0, 0 end
  local w, h = res_str:match("(%d+)%s*[xX]%s*(%d+)")
  if w and h then
    return tonumber(w) or 0, tonumber(h) or 0
  end
  return 0, 0
end

local function _mpi_to_wallpaper_info(mpi, bin_path)
  if not mpi then return nil end
  local ok_p, props = pcall(function() return mpi:GetClipProperty() end)
  if not ok_p or type(props) ~= "table" then props = {} end

  local clip_type = safe_str(props["Type"], "")
  local type_lower = string.lower(clip_type)
  if type_lower == "audio" or type_lower == "timeline" then
    return nil
  end

  local name = safe_str(mpi.GetName and mpi:GetName(), safe_str(props["Clip Name"], ""))
  if #name == 0 then return nil end

  local file_path = safe_str(props["File Path"], "")
  local w, h = _parse_resolution_wh(safe_str(props["Resolution"], ""))
  local is_compound = (string.find(type_lower, "compound", 1, true) ~= nil)
    or (string.find(type_lower, "fusion", 1, true) ~= nil)
    or (#file_path == 0)

  -- Skip non-compound items that have neither video resolution nor video type
  if not is_compound and w == 0 and h == 0 and string.find(type_lower, "video", 1, true) == nil then
    return nil
  end

  local fps = safe_num(props["FPS"], 0)
  if fps <= 0 then fps = 24.0 end

  local frames = safe_num(props["Frames"], 0)
  if frames <= 0 then
    frames = _parse_tc_to_frames(safe_str(props["Duration"], ""), fps)
  end
  local duration_sec = (frames > 0 and fps > 0) and (frames / fps) or 0

  local media_id = ""
  if mpi.GetMediaId then
    local ok_id, mid = pcall(function() return mpi:GetMediaId() end)
    if ok_id and mid then media_id = tostring(mid) end
  end

  return {
    media_id = media_id,
    name = name,
    bin_path = bin_path or "Master",
    file_path = file_path,
    duration_sec = duration_sec,
    fps = fps,
    frames = math.floor(frames + 0.5),
    width = w,
    height = h,
    is_compound = is_compound,
    clip_type = clip_type,
  }
end

local function _collect_wallpaper_media_pool_clips(mp)
  local clips = {}
  local mpi_list = {}
  if not mp then return clips, mpi_list end
  local root = mp:GetRootFolder()
  if not root then return clips, mpi_list end

  local function walk(folder, prefix)
    if not folder then return end
    local fname = safe_str(folder.GetName and folder:GetName(), "Master")
    local cur_path = (prefix and #prefix > 0) and (prefix .. "/" .. fname) or fname

    local ok_cl, items = pcall(function() return folder:GetClipList() end)
    if ok_cl and type(items) == "table" then
      for _, mpi in ipairs(items) do
        local info = _mpi_to_wallpaper_info(mpi, cur_path)
        if info then
          clips[#clips + 1] = info
          mpi_list[#mpi_list + 1] = { mpi = mpi, info = info }
        end
      end
    end

    local ok_sf, subs = pcall(function() return folder:GetSubFolderList() end)
    if ok_sf and type(subs) == "table" then
      for _, sub in ipairs(subs) do
        walk(sub, cur_path)
      end
    end
  end

  walk(root, "")
  return clips, mpi_list
end

local function _find_wallpaper_mpi(mp, clip_name, clip_media_id)
  local _, entries = _collect_wallpaper_media_pool_clips(mp)
  local target_id = safe_str(clip_media_id, "")
  local target_name = safe_str(clip_name, "")
  local target_lower = string.lower(target_name)

  if #target_id > 0 then
    for _, e in ipairs(entries) do
      if e.info.media_id == target_id then
        return e.mpi, e.info
      end
    end
  end

  if #target_name > 0 then
    for _, e in ipairs(entries) do
      if e.info.name == target_name then
        return e.mpi, e.info
      end
    end
    for _, e in ipairs(entries) do
      if string.lower(e.info.name) == target_lower then
        return e.mpi, e.info
      end
    end
    local best = nil
    for _, e in ipairs(entries) do
      if string.find(string.lower(e.info.name), target_lower, 1, true) ~= nil then
        if best == nil or #e.info.name < #best.info.name then
          best = e
        end
      end
    end
    if best then
      return best.mpi, best.info
    end
  end

  return nil, nil
end

local function _snapshot_item_properties(item)
  local snap = { props = {}, clip_color = nil }
  for _, key in ipairs(_WALLPAPER_ITEM_PROPS) do
    local ok_v, val = pcall(function() return item:GetProperty(key) end)
    if ok_v and val ~= nil then
      snap.props[key] = val
    end
  end
  local ok_c, col = pcall(function() return item:GetClipColor() end)
  if ok_c and type(col) == "string" and #col > 0 then
    snap.clip_color = col
  end
  return snap
end

local function _restore_item_properties(item, snap)
  if not item or not snap then return end
  for key, val in pairs(snap.props or {}) do
    pcall(function() item:SetProperty(key, val) end)
  end
  if snap.clip_color then
    pcall(function() item:SetClipColor(snap.clip_color) end)
  end
end

local function _compute_timeline_max_end_frame(tl)
  local tl_start = safe_num(tl:GetStartFrame(), 0)
  local tl_end = safe_num(tl:GetEndFrame(), tl_start)
  local v_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("video"), 1)))
  local a_count = math.max(0, math.floor(safe_num(tl:GetTrackCount("audio"), 0)))
  for i = 1, v_count do
    local items = tl:GetItemListInTrack("video", i) or {}
    for _, it in ipairs(items) do
      local ef = safe_num(it:GetEnd(), tl_start)
      if ef > tl_end then tl_end = ef end
    end
  end
  for i = 1, a_count do
    local items = tl:GetItemListInTrack("audio", i) or {}
    for _, it in ipairs(items) do
      local ef = safe_num(it:GetEnd(), tl_start)
      if ef > tl_end then tl_end = ef end
    end
  end
  return math.floor(tl_start + 0.5), math.floor(tl_end + 0.5)
end

local function _shift_video_track_items(tl, mp, from_track, to_track, tl_fps)
  while math.floor(safe_num(tl:GetTrackCount("video"), 1)) < to_track do
    local ok_add, res_add = pcall(function() return tl:AddTrack("video") end)
    if not ok_add or not res_add then
      error("Could not add Video Track V" .. tostring(to_track) .. " in Resolve.")
    end
  end

  local was_from_locked = false
  local was_to_locked = false
  pcall(function() was_from_locked = (tl:GetIsTrackLocked("video", from_track) == true) end)
  pcall(function() was_to_locked = (tl:GetIsTrackLocked("video", to_track) == true) end)
  if was_from_locked then pcall(function() tl:SetTrackLock("video", from_track, false) end) end
  if was_to_locked then pcall(function() tl:SetTrackLock("video", to_track, false) end) end

  local src_items = tl:GetItemListInTrack("video", from_track) or {}
  if #src_items == 0 then
    if was_from_locked then pcall(function() tl:SetTrackLock("video", from_track, true) end) end
    if was_to_locked then pcall(function() tl:SetTrackLock("video", to_track, true) end) end
    return 0
  end

  local moved_count = 0
  for _, item in ipairs(src_items) do
    local ok_m, mpi = pcall(function() return item:GetMediaPoolItem() end)
    if not ok_m or not mpi then
      error("Track V" .. tostring(from_track) .. " contains a generator/item without a MediaPoolItem; cannot safely shift without losing it.")
    end

    local rec_start = math.floor(safe_num(item:GetStart(), 0) + 0.5)
    local rec_end = math.floor(safe_num(item:GetEnd(), rec_start) + 0.5)
    local dur_tl_frames = math.max(1, rec_end - rec_start)
    local left_off = math.floor(safe_num(item.GetLeftOffset and item:GetLeftOffset(), 0) + 0.5)

    local ok_cp, cprops = pcall(function() return mpi:GetClipProperty() end)
    local clip_fps = (ok_cp and type(cprops) == "table") and safe_num(cprops["FPS"], tl_fps) or tl_fps
    if clip_fps <= 0 then clip_fps = tl_fps end

    local dur_src_frames = math.max(1, math.floor((dur_tl_frames / tl_fps) * clip_fps + 0.5))
    local src_start = math.max(0, left_off)
    local src_end = src_start + dur_src_frames - 1
    local prop_snap = _snapshot_item_properties(item)

    local appended = mp:AppendToTimeline({
      {
        mediaPoolItem = mpi,
        startFrame = src_start,
        endFrame = src_end,
        trackIndex = to_track,
        recordFrame = rec_start,
        mediaType = 1,
      },
    })
    local new_item = (type(appended) == "table" and appended[1]) or nil
    if not new_item then
      -- Fallback: locate the newly placed item on to_track at rec_start
      local check_items = tl:GetItemListInTrack("video", to_track) or {}
      for _, ci in ipairs(check_items) do
        if math.abs(safe_num(ci:GetStart(), -999999) - rec_start) <= 1 then
          new_item = ci
          break
        end
      end
    end
    if not new_item then
      error("Failed to move clip '" .. safe_str(item:GetName(), "clip") .. "' from V" .. tostring(from_track) .. " to V" .. tostring(to_track) .. ". Original clip was preserved.")
    end

    _restore_item_properties(new_item, prop_snap)
    pcall(function() tl:DeleteClips({ item }, false) end)
    moved_count = moved_count + 1
  end

  if was_from_locked then pcall(function() tl:SetTrackLock("video", from_track, true) end) end
  if was_to_locked then pcall(function() tl:SetTrackLock("video", to_track, true) end) end
  return moved_count
end

local function handle_get_wallpaper_context(payload)
  local _, proj, mp, tl = get_context()
  if not proj or not mp or not tl then
    error("No active project/timeline open in DaVinci Resolve.")
  end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start, tl_end = _compute_timeline_max_end_frame(tl)
  local dur_sec = math.max(0, (tl_end - tl_start) / tl_fps)
  local v_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("video"), 1)))

  local tracks = {}
  for i = 1, v_count do
    local items = tl:GetItemListInTrack("video", i) or {}
    local names = {}
    local seen = {}
    for _, it in ipairs(items) do
      local nm = safe_str(it:GetName(), "")
      if #nm > 0 and not seen[nm] then
        seen[nm] = true
        names[#names + 1] = nm
      end
    end
    local locked = false
    pcall(function() locked = (tl:GetIsTrackLocked("video", i) == true) end)
    tracks[#tracks + 1] = {
      track_index = i,
      clip_count = #items,
      clip_names = names,
      is_locked = locked,
    }
  end

  local clips = _collect_wallpaper_media_pool_clips(mp)

  return {
    project_name = safe_str(proj:GetName(), ""),
    timeline_name = safe_str(tl:GetName(), ""),
    timeline_fps = tl_fps,
    timeline_start_frame = tl_start,
    timeline_end_frame = tl_end,
    timeline_duration_sec = dur_sec,
    video_track_count = v_count,
    tracks = tracks,
    clips = clips,
  }
end

local function handle_import_wallpaper_local(payload)
  local _, proj, mp = get_context()
  if not proj or not mp then
    error("No active project open in DaVinci Resolve.")
  end
  local file_path = safe_str(payload.filePath, "")
  if #file_path == 0 or not _safe_file_exists(file_path) then
    error("Local wallpaper file does not exist: " .. file_path)
  end

  local bin_name = safe_str(payload.binName, "SilenceCut Wallpaper")
  local root = mp:GetRootFolder()
  local target_folder = root
  if root and #bin_name > 0 then
    local found = nil
    local ok_sf, subs = pcall(function() return root:GetSubFolderList() end)
    if ok_sf and type(subs) == "table" then
      for _, sf in ipairs(subs) do
        if safe_str(sf:GetName(), "") == bin_name then
          found = sf
          break
        end
      end
    end
    if not found then
      local ok_add, created = pcall(function() return mp:AddSubFolder(root, bin_name) end)
      if ok_add and created then found = created end
    end
    if found then
      pcall(function() mp:SetCurrentFolder(found) end)
      target_folder = found
    end
  end

  local imported = mp:ImportMedia({ file_path })
  local mpi = (type(imported) == "table" and imported[1]) or nil
  if not mpi then
    error("Resolve failed to import local file into Media Pool: " .. file_path)
  end

  local bin_path = "Master"
  if target_folder and target_folder ~= root then
    bin_path = "Master/" .. safe_str(target_folder:GetName(), bin_name)
  end
  local info = _mpi_to_wallpaper_info(mpi, bin_path)
  return {
    clip = info,
  }
end

local function handle_render_wallpaper_preview(payload)
  local _, proj, mp, orig_tl = get_context()
  if not proj or not mp then
    error("No active project open in DaVinci Resolve.")
  end
  local clip_name = safe_str(payload.clipName, "")
  local clip_media_id = safe_str(payload.clipMediaId, "")
  local output_dir = safe_str(payload.outputDir, "")
  local custom_name = safe_str(payload.customName, "wallpaper_preview")
  local max_dur = safe_num(payload.maxDurationSec, 20.0)
  local out_w = math.floor(safe_num(payload.width, 640))
  local out_h = math.floor(safe_num(payload.height, 360))

  local mpi, info = _find_wallpaper_mpi(mp, clip_name, clip_media_id)
  if not mpi or not info then
    error("Could not find wallpaper clip '" .. clip_name .. "' in Media Pool.")
  end

  local orig_page = nil
  pcall(function() orig_page = resolve:GetCurrentPage() end)
  local tmp_name = "__SilenceCut_WP_Prev_" .. tostring(os.time())
  local tmp_tl = nil
  local pid = nil
  local rendered_path = ""
  local preview_dur = math.min(max_dur, info.duration_sec > 0 and info.duration_sec or max_dur)

  local ok_run, run_err = pcall(function()
    tmp_tl = mp:CreateEmptyTimeline(tmp_name)
    if not tmp_tl then
      error("Could not create temporary preview timeline in Resolve.")
    end
    proj:SetCurrentTimeline(tmp_tl)

    local clip_fps = (info.fps and info.fps > 0) and info.fps or 24.0
    local src_frames = math.max(1, math.floor(preview_dur * clip_fps + 0.5))
    local tl_start = safe_num(tmp_tl:GetStartFrame(), 0)
    local appended = mp:AppendToTimeline({
      {
        mediaPoolItem = mpi,
        startFrame = 0,
        endFrame = src_frames - 1,
        trackIndex = 1,
        recordFrame = math.floor(tl_start + 0.5),
        mediaType = 1,
      },
    })
    if not appended then
      error("Could not append Compound Clip to preview timeline.")
    end

    local ext = "mp4"
    local ok_fmt, fmt_res = pcall(function() return proj:SetCurrentRenderFormatAndCodec("mp4", "H264") end)
    if not (ok_fmt and fmt_res == true) then
      local ok_qt, qt_res = pcall(function() return proj:SetCurrentRenderFormatAndCodec("QuickTime", "H264") end)
      if ok_qt and qt_res == true then ext = "mov" end
    end

    local ok_set, set_res = pcall(function()
      return proj:SetRenderSettings({
        SelectAllFrames = true,
        TargetDir = output_dir,
        CustomName = custom_name,
        ExportVideo = true,
        ExportAudio = false,
        FormatWidth = out_w,
        FormatHeight = out_h,
      })
    end)
    if not (ok_set and set_res == true) then
      error("Resolve SetRenderSettings failed for wallpaper preview.")
    end

    local ok_add, job_id = pcall(function() return proj:AddRenderJob() end)
    if not ok_add or not job_id or tostring(job_id) == "" then
      error("Resolve AddRenderJob returned empty job ID.")
    end
    pid = tostring(job_id)

    local ok_start, start_res = pcall(function() return proj:StartRendering(pid) end)
    if not (ok_start and start_res == true) then
      error("Resolve StartRendering failed for wallpaper preview.")
    end

    local guard = 0
    while guard < 600 do
      local ok_prog, in_prog = pcall(function() return proj:IsRenderingInProgress() end)
      if not ok_prog or in_prog ~= true then break end
      wait_sec(0.2)
      guard = guard + 1
    end

    local cand_mp4 = output_dir .. "/" .. custom_name .. ".mp4"
    local cand_mov = output_dir .. "/" .. custom_name .. ".mov"
    if _safe_file_exists(cand_mp4) then
      rendered_path = cand_mp4
    elseif _safe_file_exists(cand_mov) then
      rendered_path = cand_mov
    else
      rendered_path = output_dir .. "/" .. custom_name .. "." .. ext
    end
  end)

  if pid and #pid > 0 then pcall(function() proj:DeleteRenderJob(pid) end) end
  if orig_tl then pcall(function() proj:SetCurrentTimeline(orig_tl) end) end
  if tmp_tl then pcall(function() mp:DeleteTimelines({ tmp_tl }) end) end
  if orig_page and #tostring(orig_page) > 0 then pcall(function() resolve:OpenPage(orig_page) end) end

  if not ok_run then error(tostring(run_err)) end
  return {
    clip_name = info.name,
    rendered_path = rendered_path,
    duration_sec = preview_dur,
  }
end

local function handle_apply_wallpaper_bg(payload)
  local _, proj, mp, tl = get_context()
  if not proj or not mp or not tl then
    error("No active project/timeline open in DaVinci Resolve.")
  end

  local clip_name = safe_str(payload.clipName, "")
  local clip_media_id = safe_str(payload.clipMediaId, "")
  local smart_shift = (payload.smartShift ~= false)
  local lock_v1 = (payload.lockV1 ~= false)
  local force_replace = payload.replaceExistingV1

  local mpi, info = _find_wallpaper_mpi(mp, clip_name, clip_media_id)
  if not mpi or not info then
    error("Wallpaper clip '" .. clip_name .. "' was not found in Resolve Media Pool.")
  end
  if not info.duration_sec or info.duration_sec <= 0 then
    error("Wallpaper clip '" .. info.name .. "' has 0s duration.")
  end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_start, tl_end = _compute_timeline_max_end_frame(tl)
  local total_tl_frames = math.max(0, tl_end - tl_start)
  if total_tl_frames <= 0 then
    error("Active timeline is empty (0 frames). Add your clips before applying Background Wallpaper.")
  end

  local v_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("video"), 1)))
  local v1_items = tl:GetItemListInTrack("video", 1) or {}
  local target_lower = string.lower(info.name)

  local v1_is_wallpaper = false
  if #v1_items > 0 then
    v1_is_wallpaper = true
    for _, it in ipairs(v1_items) do
      local nm = string.lower(safe_str(it:GetName(), ""))
      if nm ~= target_lower and string.find(nm, target_lower, 1, true) == nil then
        v1_is_wallpaper = false
        break
      end
    end
  end

  local shifted_tracks = false
  local shifted_clips = 0
  local replaced_existing_v1 = false

  if force_replace == true or v1_is_wallpaper then
    pcall(function() tl:SetTrackLock("video", 1, false) end)
    if #v1_items > 0 then
      pcall(function() tl:DeleteClips(v1_items, false) end)
      replaced_existing_v1 = true
    end
  elseif #v1_items > 0 and smart_shift then
    -- Shift highest video track first (e.g. V3->V4, V2->V3, V1->V2) so nothing is overwritten
    for idx = v_count, 1, -1 do
      local moved = _shift_video_track_items(tl, mp, idx, idx + 1, tl_fps)
      shifted_clips = shifted_clips + moved
    end
    shifted_tracks = (shifted_clips > 0)
  end

  pcall(function() tl:SetTrackLock("video", 1, false) end)

  local clip_fps = (info.fps and info.fps > 0) and info.fps or tl_fps
  local full_clip_tl_frames = math.max(1, math.floor(info.duration_sec * tl_fps + 0.5))
  local full_clip_src_frames = math.max(1, math.floor(info.duration_sec * clip_fps + 0.5))

  local tiles = {}
  local placed_tl_frames = 0
  local max_tiles = 2000
  while placed_tl_frames < total_tl_frames and #tiles < max_tiles do
    local rem = total_tl_frames - placed_tl_frames
    local tile_tl_frames = full_clip_tl_frames
    local src_end = full_clip_src_frames - 1
    if rem < full_clip_tl_frames then
      tile_tl_frames = rem
      local rem_src = math.max(1, math.min(full_clip_src_frames, math.floor((rem / tl_fps) * clip_fps + 0.5)))
      src_end = rem_src - 1
    end
    tiles[#tiles + 1] = {
      mediaPoolItem = mpi,
      startFrame = 0,
      endFrame = math.max(0, src_end),
      trackIndex = 1,
      recordFrame = tl_start + placed_tl_frames,
      mediaType = 1,
    }
    placed_tl_frames = placed_tl_frames + tile_tl_frames
  end

  local placed_count = 0
  local batch_size = 40
  for start_i = 1, #tiles, batch_size do
    local chunk = {}
    for j = start_i, math.min(#tiles, start_i + batch_size - 1) do
      chunk[#chunk + 1] = tiles[j]
    end
    local ok_a, res_a = pcall(function() return mp:AppendToTimeline(chunk) end)
    if not ok_a or not res_a then
      error("Resolve AppendToTimeline failed while tiling wallpaper onto Track V1.")
    end
    placed_count = placed_count + #chunk
  end

  local locked_ok = false
  if lock_v1 then
    local ok_l, res_l = pcall(function() return tl:SetTrackLock("video", 1, true) end)
    locked_ok = (ok_l and res_l == true)
  end

  return {
    clip_name = info.name,
    tiles_placed = placed_count,
    shifted_tracks = shifted_tracks,
    shifted_clips = shifted_clips,
    replaced_existing_v1 = replaced_existing_v1,
    v1_locked = locked_ok,
    timeline_duration_sec = total_tl_frames / tl_fps,
  }
end

local function handle_remove_wallpaper_bg(payload)
  local _, proj, mp, tl = get_context()
  if not proj or not mp or not tl then
    error("No active project/timeline open in DaVinci Resolve.")
  end
  local unshift = (payload.unshiftTracks ~= false)
  local unlock_v1 = (payload.unlockV1 ~= false)
  local clip_name = string.lower(safe_str(payload.clipName, ""))
  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  if tl_fps <= 0 then tl_fps = 24.0 end

  pcall(function() tl:SetTrackLock("video", 1, false) end)
  local v1_items = tl:GetItemListInTrack("video", 1) or {}
  local to_delete = {}
  for _, it in ipairs(v1_items) do
    if #clip_name == 0 then
      to_delete[#to_delete + 1] = it
    else
      local nm = string.lower(safe_str(it:GetName(), ""))
      if nm == clip_name or string.find(nm, clip_name, 1, true) ~= nil then
        to_delete[#to_delete + 1] = it
      end
    end
  end

  local removed = 0
  if #to_delete > 0 then
    local ok_d, res_d = pcall(function() return tl:DeleteClips(to_delete, false) end)
    if ok_d and res_d ~= false then
      removed = #to_delete
    end
  end

  local unshifted_tracks = false
  local remaining_v1 = tl:GetItemListInTrack("video", 1) or {}
  local v_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("video"), 1)))
  if unshift and removed > 0 and #remaining_v1 == 0 and v_count >= 2 then
    local total_moved = 0
    for idx = 2, v_count do
      total_moved = total_moved + _shift_video_track_items(tl, mp, idx, idx - 1, tl_fps)
    end
    unshifted_tracks = (total_moved > 0)
  end

  if not unlock_v1 then
    pcall(function() tl:SetTrackLock("video", 1, true) end)
  end

  return {
    removed_clips = removed,
    unshifted_tracks = unshifted_tracks,
    v1_unlocked = unlock_v1,
  }
end

-- ==========================================================================
-- Step 22: Track Split & Compound (V2 -> V3 Duplicate + Compound/Fusion Clips)
-- ==========================================================================
local function _classify_wrapper_type(clip_type_str)
  local low = string.lower(safe_str(clip_type_str, ""))
  if string.find(low, "compound", 1, true) ~= nil then
    return "Compound"
  end
  if string.find(low, "fusion", 1, true) ~= nil then
    return "Fusion"
  end
  return nil
end

local function _collect_pool_compound_clips(mp)
  local out = {}
  local existing_names = {}
  if not mp then return out, existing_names end
  local all_clips = _collect_wallpaper_media_pool_clips(mp) or {}
  for _, info in ipairs(all_clips) do
    local kind = _classify_wrapper_type(info.clip_type)
    if kind then
      out[#out + 1] = {
        media_id = safe_str(info.media_id, ""),
        name = safe_str(info.name, "Compound Clip"),
        clip_type = kind,
        location = "media_pool",
        bin_path = safe_str(info.bin_path, "Master"),
        track_index = nil,
        duration_sec = safe_num(info.duration_sec, 0),
        fps = safe_num(info.fps, 24.0),
        width = math.floor(safe_num(info.width, 0)),
        height = math.floor(safe_num(info.height, 0)),
      }
      existing_names[string.lower(safe_str(info.name, ""))] = true
    end
  end
  return out, existing_names
end

local function _resolve_unique_compound_name(base_name, timeline_name, append_prefix, existing_set)
  local cleaned = safe_str(base_name, ""):gsub("^%s+", ""):gsub("%s+$", "")
  if #cleaned == 0 then cleaned = "Compound_Clip" end
  local candidate = cleaned
  if append_prefix and timeline_name and #timeline_name > 0 then
    local pref = safe_str(timeline_name, ""):gsub("[^%w_%-]+", "_"):gsub("_+", "_"):gsub("^_", ""):gsub("_$", ""):sub(1, 48)
    if #pref > 0 then
      candidate = pref .. "_" .. cleaned
    end
  end
  if not existing_set[string.lower(candidate)] then
    existing_set[string.lower(candidate)] = true
    return candidate
  end
  local idx = 2
  while existing_set[string.lower(candidate .. "_" .. tostring(idx))] and idx < 999 do
    idx = idx + 1
  end
  local final_name = candidate .. "_" .. tostring(idx)
  existing_set[string.lower(final_name)] = true
  return final_name
end

local function _duplicate_video_track_items(tl, mp, from_track, to_track, tl_fps)
  while math.floor(safe_num(tl:GetTrackCount("video"), 1)) < to_track do
    local ok_add, res_add = pcall(function() return tl:AddTrack("video") end)
    if not ok_add or not res_add then
      error("Could not add Video Track V" .. tostring(to_track) .. " in Resolve.")
    end
  end

  local was_from_locked = false
  local was_to_locked = false
  pcall(function() was_from_locked = (tl:GetIsTrackLocked("video", from_track) == true) end)
  pcall(function() was_to_locked = (tl:GetIsTrackLocked("video", to_track) == true) end)
  if was_from_locked then pcall(function() tl:SetTrackLock("video", from_track, false) end) end
  if was_to_locked then pcall(function() tl:SetTrackLock("video", to_track, false) end) end

  local src_items = tl:GetItemListInTrack("video", from_track) or {}
  if #src_items == 0 then
    if was_from_locked then pcall(function() tl:SetTrackLock("video", from_track, true) end) end
    if was_to_locked then pcall(function() tl:SetTrackLock("video", to_track, true) end) end
    return 0
  end

  local dup_count = 0
  for _, item in ipairs(src_items) do
    local ok_m, mpi = pcall(function() return item:GetMediaPoolItem() end)
    if not ok_m or not mpi then
      if was_from_locked then pcall(function() tl:SetTrackLock("video", from_track, true) end) end
      if was_to_locked then pcall(function() tl:SetTrackLock("video", to_track, true) end) end
      error("Track V" .. tostring(from_track) .. " contains a clip without a MediaPoolItem; cannot safely duplicate.")
    end

    local rec_start = math.floor(safe_num(item:GetStart(), 0) + 0.5)
    local rec_end = math.floor(safe_num(item:GetEnd(), rec_start) + 0.5)
    local dur_tl_frames = math.max(1, rec_end - rec_start)
    local left_off = math.floor(safe_num(item.GetLeftOffset and item:GetLeftOffset(), 0) + 0.5)

    local ok_cp, cprops = pcall(function() return mpi:GetClipProperty() end)
    local clip_fps = (ok_cp and type(cprops) == "table") and safe_num(cprops["FPS"], tl_fps) or tl_fps
    if clip_fps <= 0 then clip_fps = tl_fps end

    local dur_src_frames = math.max(1, math.floor((dur_tl_frames / tl_fps) * clip_fps + 0.5))
    local src_start = math.max(0, left_off)
    local src_end = src_start + dur_src_frames - 1
    local prop_snap = _snapshot_item_properties(item)

    local appended = mp:AppendToTimeline({
      {
        mediaPoolItem = mpi,
        startFrame = src_start,
        endFrame = src_end,
        trackIndex = to_track,
        recordFrame = rec_start,
        mediaType = 1,
      },
    })
    local new_item = (type(appended) == "table" and appended[1]) or nil
    if not new_item then
      local check_items = tl:GetItemListInTrack("video", to_track) or {}
      for _, ci in ipairs(check_items) do
        if math.abs(safe_num(ci:GetStart(), -999999) - rec_start) <= 1 then
          new_item = ci
          break
        end
      end
    end
    if not new_item then
      if was_from_locked then pcall(function() tl:SetTrackLock("video", from_track, true) end) end
      if was_to_locked then pcall(function() tl:SetTrackLock("video", to_track, true) end) end
      error("Failed to duplicate clip '" .. safe_str(item:GetName(), "clip") .. "' from V" .. tostring(from_track) .. " to V" .. tostring(to_track) .. ".")
    end

    _restore_item_properties(new_item, prop_snap)
    dup_count = dup_count + 1
  end

  if was_from_locked then pcall(function() tl:SetTrackLock("video", from_track, true) end) end
  if was_to_locked then pcall(function() tl:SetTrackLock("video", to_track, true) end) end
  return dup_count
end

local function _wrap_track_items(tl, track_idx, clip_type, clip_name)
  local was_locked = false
  pcall(function() was_locked = (tl:GetIsTrackLocked("video", track_idx) == true) end)
  if was_locked then pcall(function() tl:SetTrackLock("video", track_idx, false) end) end

  local items = tl:GetItemListInTrack("video", track_idx) or {}
  if #items == 0 then
    if was_locked then pcall(function() tl:SetTrackLock("video", track_idx, true) end) end
    return false, nil
  end

  local created = nil
  if clip_type == "fusion" then
    local ok_f, res_f = pcall(function() return tl:CreateFusionClip(items) end)
    if ok_f and res_f then
      created = res_f
      pcall(function()
        local mpi = created:GetMediaPoolItem()
        if mpi and clip_name and #clip_name > 0 then
          mpi:SetClipProperty("Clip Name", clip_name)
        end
      end)
    end
  else
    local ok_c, res_c = pcall(function() return tl:CreateCompoundClip(items, { name = clip_name }) end)
    if ok_c and res_c then
      created = res_c
    else
      local ok_c2, res_c2 = pcall(function() return tl:CreateCompoundClip(items) end)
      if ok_c2 and res_c2 then
        created = res_c2
        pcall(function()
          local mpi = created:GetMediaPoolItem()
          if mpi and clip_name and #clip_name > 0 then
            mpi:SetClipProperty("Clip Name", clip_name)
          end
        end)
      end
    end
  end

  if was_locked then pcall(function() tl:SetTrackLock("video", track_idx, true) end) end
  return (created ~= nil), created
end

local function _is_track_wrapped_like(tl, track_idx, expected_name)
  local items = tl:GetItemListInTrack("video", track_idx) or {}
  if #items ~= 1 then return false end
  local it = items[1]
  local ok_m, mpi = pcall(function() return it:GetMediaPoolItem() end)
  local kind = nil
  if ok_m and mpi then
    local ok_cp, cprops = pcall(function() return mpi:GetClipProperty() end)
    if ok_cp and type(cprops) == "table" then
      kind = _classify_wrapper_type(cprops["Type"])
    end
  end
  if not kind then return false end
  if not expected_name or #expected_name == 0 then return true end
  local nm = string.lower(safe_str(it:GetName(), ""))
  return string.find(nm, string.lower(expected_name), 1, true) ~= nil
end

local function handle_get_compound_split_context(payload)
  local _, proj, mp, tl = get_context()
  if not proj or not mp or not tl then
    error("No active project/timeline open in DaVinci Resolve.")
  end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  if tl_fps <= 0 then tl_fps = 24.0 end
local _LOSSLESS_SPLIT_TAG = "silencecut_split_v2=lossless_crop"

local function _is_lossless_split_compound(cprops)
  if type(cprops) ~= "table" then return false end
  local comments = safe_str(cprops["Comments"], "")
  return string.find(comments, _LOSSLESS_SPLIT_TAG, 1, true) ~= nil
end

local function _get_item_source_dims(it)
  if not it then return 0, 0, false, nil end
  local ok_m, mpi = pcall(function() return it:GetMediaPoolItem() end)
  if not ok_m or not mpi then return 0, 0, false, nil end
  local ok_cp, cprops = pcall(function() return mpi:GetClipProperty() end)
  if not ok_cp or type(cprops) ~= "table" then return 0, 0, false, nil end
  local kind = _classify_wrapper_type(cprops["Type"])
  if kind then
    return 0, 0, false, kind
  end
  local res_str = safe_str(cprops["Resolution"], "")
  local rw, rh = res_str:match("(%d+)%s*[xX×]%s*(%d+)")
  local w, h = tonumber(rw) or 0, tonumber(rh) or 0
  local is_uw = (w > 0 and h > 0 and (w / h) >= 2.4)
  return w, h, is_uw, nil
end

local function _preframe_dual_stream_track(tl, track_idx, side, tl_width, tl_height)
  if side ~= "right" and side ~= "left" then return 0, {} end
  local was_locked = false
  pcall(function() was_locked = (tl:GetIsTrackLocked("video", track_idx) == true) end)
  if was_locked then pcall(function() tl:SetTrackLock("video", track_idx, false) end) end

  local items = tl:GetItemListInTrack("video", track_idx) or {}
  local scale_crop = (resolve and resolve.SCALE_CROP) or 1
  local sharp_filter = (resolve and (resolve.RESIZE_FILTER_LANCZOS or resolve.RESIZE_FILTER_CATMULL_ROM or resolve.RESIZE_FILTER_SHARPER)) or nil
  local framed_count = 0
  local rollback_snaps = {}

  for _, it in ipairs(items) do
    local src_w, src_h, is_uw = _get_item_source_dims(it)
    if is_uw and src_w > 0 and src_h > 0 then
      rollback_snaps[#rollback_snaps + 1] = { item = it, snap = _snapshot_item_properties(it) }
      local fit_h = tl_height / src_h
      if math.abs(fit_h - 1.0) < 0.0001 then fit_h = 1.0 end
      local offset = ((src_w * fit_h) - tl_width) / 2.0
      if math.abs(offset - math.floor(offset + 0.5)) < 0.001 then
        offset = math.floor(offset + 0.5)
      end
      local pan_val = (side == "right") and (-offset) or offset

      pcall(function() it:SetProperty("Scaling", scale_crop) end)
      pcall(function() it:SetProperty("ZoomGang", true) end)
      pcall(function() it:SetProperty("ZoomX", fit_h) end)
      pcall(function() it:SetProperty("ZoomY", fit_h) end)
      pcall(function() it:SetProperty("Pan", pan_val) end)
      pcall(function() it:SetProperty("Tilt", 0.0) end)
      pcall(function() it:SetProperty("CropLeft", 0.0) end)
      pcall(function() it:SetProperty("CropRight", 0.0) end)
      pcall(function() it:SetProperty("CropTop", 0.0) end)
      pcall(function() it:SetProperty("CropBottom", 0.0) end)
      if sharp_filter ~= nil then
        pcall(function() it:SetProperty("ResizeFilter", sharp_filter) end)
      end
      framed_count = framed_count + 1
    end
  end

  if was_locked then pcall(function() tl:SetTrackLock("video", track_idx, true) end) end
  return framed_count, rollback_snaps
end

local function _stamp_lossless_compound(created_item, side)
  if not created_item then return end
  local sharp_filter = (resolve and (resolve.RESIZE_FILTER_LANCZOS or resolve.RESIZE_FILTER_CATMULL_ROM or resolve.RESIZE_FILTER_SHARPER)) or nil
  if sharp_filter ~= nil then
    pcall(function() created_item:SetProperty("ResizeFilter", sharp_filter) end)
  end
  pcall(function()
    local mpi = created_item:GetMediaPoolItem()
    if mpi then
      local existing = safe_str(mpi:GetClipProperty("Comments"), "")
      if string.find(existing, _LOSSLESS_SPLIT_TAG, 1, true) == nil then
        local tag = _LOSSLESS_SPLIT_TAG .. ";side=" .. tostring(side or "native")
        local merged = (#existing > 0) and (existing .. " | " .. tag) or tag
        mpi:SetClipProperty("Comments", merged)
      end
    end
  end)
end

local function _rollback_preframe_snaps(snaps)
  if type(snaps) ~= "table" then return end
  for _, entry in ipairs(snaps) do
    if entry.item and entry.snap then
      _restore_item_properties(entry.item, entry.snap)
    end
  end
end

  local v_count = math.max(1, math.floor(safe_num(tl:GetTrackCount("video"), 1)))
  local tl_width = math.max(320, math.floor(safe_num(tl:GetSetting("timelineResolutionWidth"), 1920)))
  local tl_height = math.max(240, math.floor(safe_num(tl:GetSetting("timelineResolutionHeight"), 1080)))

  local pool_compounds = _collect_pool_compound_clips(mp)
  local compound_clips = {}
  local tracks = {}

  for i = 1, v_count do
    local items = tl:GetItemListInTrack("video", i) or {}
    local names = {}
    local seen = {}
    local has_compound = false
    local has_fusion = false
    local ultrawide_count = 0
    local has_legacy_compound = false
    for _, it in ipairs(items) do
      local nm = safe_str(it:GetName(), "")
      if #nm > 0 and not seen[nm] then
        seen[nm] = true
        names[#names + 1] = nm
      end
      local _, _, is_uw = _get_item_source_dims(it)
      if is_uw then ultrawide_count = ultrawide_count + 1 end
      local ok_m, mpi = pcall(function() return it:GetMediaPoolItem() end)
      if ok_m and mpi then
        local ok_cp, cprops = pcall(function() return mpi:GetClipProperty() end)
        if ok_cp and type(cprops) == "table" then
          local kind = _classify_wrapper_type(cprops["Type"])
          if kind == "Compound" then has_compound = true end
          if kind == "Fusion" then has_fusion = true end
          if kind then
            local is_lossless = _is_lossless_split_compound(cprops)
            if not is_lossless then has_legacy_compound = true end
            local mid = ""
            pcall(function() mid = safe_str(mpi:GetMediaId(), "") end)
            local sf = safe_num(it:GetStart(), 0)
            local ef = safe_num(it:GetEnd(), sf)
            local w, h = 0, 0
            local res_str = safe_str(cprops["Resolution"], "")
            local rw, rh = res_str:match("(%d+)%s*[xX]%s*(%d+)")
            if rw and rh then w, h = tonumber(rw) or 0, tonumber(rh) or 0 end
            compound_clips[#compound_clips + 1] = {
              media_id = mid,
              name = #nm > 0 and nm or safe_str(cprops["Clip Name"], kind .. " Clip"),
              clip_type = kind,
              location = "timeline",
              bin_path = "Timeline V" .. tostring(i),
              track_index = i,
              duration_sec = math.max(0, (ef - sf) / tl_fps),
              fps = safe_num(cprops["FPS"], tl_fps),
              width = w,
              height = h,
              is_lossless_split = is_lossless,
            }
          end
        end
      end
    end
    local locked = false
    pcall(function() locked = (tl:GetIsTrackLocked("video", i) == true) end)
    tracks[#tracks + 1] = {
      track_index = i,
      clip_count = #items,
      clip_names = names,
      is_locked = locked,
      has_compound_clip = has_compound,
      has_fusion_clip = has_fusion,
      ultrawide_clip_count = ultrawide_count,
      has_legacy_compound = has_legacy_compound,
    }
  end

  for _, pc in ipairs(pool_compounds) do
    compound_clips[#compound_clips + 1] = pc
  end

  return {
    project_name = safe_str(proj:GetName(), ""),
    timeline_name = safe_str(tl:GetName(), ""),
    timeline_fps = tl_fps,
    timeline_width = tl_width,
    timeline_height = tl_height,
    video_track_count = v_count,
    tracks = tracks,
    compound_clips = compound_clips,
  }
end

local function handle_apply_compound_split(payload)
  local _, proj, mp, tl = get_context()
  if not proj or not mp or not tl then
    error("No active project/timeline open in DaVinci Resolve.")
  end

  local source_track = math.max(1, math.floor(safe_num(payload.sourceTrack, 2)))
  local target_track = math.max(1, math.floor(safe_num(payload.targetTrack, 3)))
  local source_name = safe_str(payload.sourceName, "macOS_screen")
  local target_name = safe_str(payload.targetName, "facecam")
  local clip_type = safe_str(payload.clipType, "compound")
  local dup_to_target = (payload.duplicateToTarget ~= false)
  local wrap_source = (payload.wrapSource ~= false)
  local wrap_target = (payload.wrapTarget ~= false)
  local append_prefix = (payload.appendTimelinePrefix == true)
  local skip_if_already = (payload.skipIfAlreadyCompound ~= false)
  local dual_mode = safe_str(payload.dualStreamSplitMode, "auto")

  if dup_to_target and source_track == target_track then
    error("Source track and Target track must be different (e.g. V2 -> V3).")
  end

  local tl_fps = safe_num(tl:GetSetting("timelineFrameRate"), 24.0)
  if tl_fps <= 0 then tl_fps = 24.0 end
  local tl_width = math.max(320, math.floor(safe_num(tl:GetSetting("timelineResolutionWidth"), 1920)))
  local tl_height = math.max(240, math.floor(safe_num(tl:GetSetting("timelineResolutionHeight"), 1080)))
  local tl_name = safe_str(tl:GetName(), "")

  local src_items = tl:GetItemListInTrack("video", source_track) or {}
  if #src_items == 0 then
    error("Track V" .. tostring(source_track) .. " has no video clips to duplicate or wrap.")
  end

  local _, existing_names = _collect_pool_compound_clips(mp)
  local src_already = skip_if_already and _is_track_wrapped_like(tl, source_track, source_name)
  local dst_already = skip_if_already and _is_track_wrapped_like(tl, target_track, target_name)

  local final_src_name = src_already and safe_str(src_items[1]:GetName(), source_name)
    or _resolve_unique_compound_name(source_name, tl_name, append_prefix, existing_names)
  local final_dst_name = target_name
  if dst_already then
    local dst_existing = tl:GetItemListInTrack("video", target_track) or {}
    final_dst_name = (#dst_existing > 0) and safe_str(dst_existing[1]:GetName(), target_name) or target_name
  else
    final_dst_name = _resolve_unique_compound_name(target_name, tl_name, append_prefix, existing_names)
  end

  -- Step 1: Duplicate V2 -> V3 FIRST while source clips are still unmodified.
  local duplicated_clips = 0
  if dup_to_target and not dst_already then
    local cur_dst_items = tl:GetItemListInTrack("video", target_track) or {}
    if #cur_dst_items == 0 then
      duplicated_clips = _duplicate_video_track_items(tl, mp, source_track, target_track, tl_fps)
    end
  end

  -- Step 2: Determine 1:1 lossless dual-stream pre-framing sides for ultrawide (e.g. 3840x1080) clips.
  -- Without Scaling=SCALE_CROP + Pan=+-960 before CreateCompoundClip, Resolve bakes 3840x1080 into
  -- a 1920x540 letterboxed Compound Clip (crushing each half to 960x540 = permanent 75% pixel loss!).
  local src_side, dst_side = nil, nil
  if dual_mode == "left_on_source_right_on_target" then
    src_side, dst_side = "left", "right"
  elseif dual_mode ~= "off" then
    -- "auto" or "right_on_source_left_on_target": V2 = macOS_screen (right half), V3 = facecam (left half)
    src_side, dst_side = "right", "left"
  end

  local preframed_source = 0
  local preframed_target = 0

  local source_wrapped = false
  if wrap_source and not src_already then
    local src_snaps = {}
    if src_side then
      preframed_source, src_snaps = _preframe_dual_stream_track(tl, source_track, src_side, tl_width, tl_height)
    end
    local ok_w, created_src = _wrap_track_items(tl, source_track, clip_type, final_src_name)
    source_wrapped = ok_w
    if ok_w and created_src and preframed_source > 0 then
      _stamp_lossless_compound(created_src, src_side)
    elseif not ok_w and #src_snaps > 0 then
      _rollback_preframe_snaps(src_snaps)
      preframed_source = 0
    end
  end

  local target_wrapped = false
  if wrap_target and not dst_already then
    local dst_after = tl:GetItemListInTrack("video", target_track) or {}
    if #dst_after > 0 then
      local dst_snaps = {}
      if dst_side then
        preframed_target, dst_snaps = _preframe_dual_stream_track(tl, target_track, dst_side, tl_width, tl_height)
      end
      local ok_w, created_dst = _wrap_track_items(tl, target_track, clip_type, final_dst_name)
      target_wrapped = ok_w
      if ok_w and created_dst and preframed_target > 0 then
        _stamp_lossless_compound(created_dst, dst_side)
      elseif not ok_w and #dst_snaps > 0 then
        _rollback_preframe_snaps(dst_snaps)
        preframed_target = 0
      end
    end
  end

  return {
    duplicated_clips = duplicated_clips,
    source_wrapped = source_wrapped,
    target_wrapped = target_wrapped,
    source_compound_name = final_src_name,
    target_compound_name = final_dst_name,
    skipped_existing = (src_already and (not dup_to_target or dst_already)),
    preframed_source_clips = preframed_source,
    preframed_target_clips = preframed_target,
    effective_dual_stream_mode = (preframed_source > 0 or preframed_target > 0) and dual_mode or "off",
  }
end

local function handle_remove_compound_split(payload)
  local _, proj, _, tl = get_context()
  if not proj or not tl then
    error("No active project/timeline open in DaVinci Resolve.")
  end

  local target_track = math.max(1, math.floor(safe_num(payload.targetTrack, 3)))
  local target_name = string.lower(safe_str(payload.targetName, ""))

  local was_locked = false
  pcall(function() was_locked = (tl:GetIsTrackLocked("video", target_track) == true) end)
  if was_locked then pcall(function() tl:SetTrackLock("video", target_track, false) end) end

  local items = tl:GetItemListInTrack("video", target_track) or {}
  local to_delete = {}
  for _, it in ipairs(items) do
    if #target_name == 0 then
      to_delete[#to_delete + 1] = it
    else
      local nm = string.lower(safe_str(it:GetName(), ""))
      if string.find(nm, target_name, 1, true) ~= nil then
        to_delete[#to_delete + 1] = it
      end
    end
  end

  local removed = 0
  if #to_delete > 0 then
    local ok_del, del_res = pcall(function() return tl:DeleteClips(to_delete, false) end)
    if ok_del and del_res then
      removed = #to_delete
    else
      for _, it in ipairs(to_delete) do
        local ok_one = pcall(function() return tl:DeleteClips({ it }, false) end)
        if ok_one then removed = removed + 1 end
      end
    end
  end

  if was_locked then pcall(function() tl:SetTrackLock("video", target_track, true) end) end

  return {
    removed_clips = removed,
    target_track = target_track,
  }
end

local _MUTATING_ACTIONS = {
  create_cut_timeline = true,
  duplicate_timeline = true,
  close_timeline_gaps = true,
  import_timeline_otio = true,
  insert_captions = true,
  apply_sfx = true,
  apply_bgm = true,
  apply_voice = true,
  apply_markings = true,
  apply_broll = true,
  apply_auto_images = true,
  apply_audio_fx = true,
  apply_native_transitions = true,
  apply_overlay_transitions = true,
  apply_facecam_color_grade = true,
  apply_facecam_video_overlay = true,
  apply_dynamic_zoom = true,
  remove_dynamic_zoom = true,
  apply_frame_mask = true,
  remove_frame_mask = true,
  restore_frame_mask_comp = true,
  apply_screen_focus = true,
  remove_screen_focus = true,
  apply_image_anim = true,
  remove_image_anim = true,
  apply_audio_master = true,
  clean_project = true,
  import_wallpaper_local = true,
  apply_wallpaper_bg = true,
  remove_wallpaper_bg = true,
  apply_compound_split = true,
  remove_compound_split = true,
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
  elseif action == "get_full_timeline_inspect" then
    return handle_get_full_timeline_inspect(payload)
  elseif action == "get_audio_track_snapshot" then
    return handle_get_audio_track_snapshot(payload)
  elseif action == "get_all_audio_tracks_snapshot" then
    return handle_get_all_audio_tracks_snapshot(payload)
  elseif action == "get_playhead_info" then
    return handle_get_playhead_info()
  elseif action == "get_mark_in_out" then
    return handle_get_mark_in_out(payload)
  elseif action == "get_speed_context" then
    return handle_get_speed_context(payload)
  elseif action == "export_timeline_audio" then
    return handle_export_timeline_audio(payload)
  elseif action == "export_timeline_otio" then
    return handle_export_timeline_otio(payload)
  elseif action == "import_timeline_otio" then
    return handle_import_timeline_otio(payload)
  elseif action == "create_cut_timeline" then
    return handle_create_cut_timeline(payload)
  elseif action == "duplicate_timeline" then
    return handle_duplicate_timeline(payload)
  elseif action == "close_timeline_gaps" then
    return handle_close_timeline_gaps(payload)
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
  elseif action == "apply_auto_images" then
    return handle_apply_auto_images(payload)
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
  elseif action == "get_dynamic_zoom_context" then
    return handle_get_dynamic_zoom_context(payload)
  elseif action == "apply_dynamic_zoom" then
    return handle_apply_dynamic_zoom(payload)
  elseif action == "remove_dynamic_zoom" then
    return handle_remove_dynamic_zoom(payload)
  elseif action == "get_frame_mask_context" then
    return handle_get_frame_mask_context(payload)
  elseif action == "apply_frame_mask" then
    return handle_apply_frame_mask(payload)
  elseif action == "remove_frame_mask" then
    return handle_remove_frame_mask(payload)
  elseif action == "restore_frame_mask_comp" then
    return handle_restore_frame_mask_comp(payload)
  elseif action == "get_screen_focus_context" then
    return handle_get_screen_focus_context(payload)
  elseif action == "export_screen_focus_video_preview" then
    return handle_export_screen_focus_video_preview(payload)
  elseif action == "apply_screen_focus" then
    return handle_apply_screen_focus(payload)
  elseif action == "remove_screen_focus" then
    return handle_remove_screen_focus(payload)
  elseif action == "export_frame_mask_stills" then
    return handle_export_frame_mask_stills(payload)
  elseif action == "export_facecam_stills" then
    return handle_export_facecam_stills(payload)
  elseif action == "get_image_anim_context" then
    return handle_get_image_anim_context(payload)
  elseif action == "export_image_anim_still" then
    return handle_export_image_anim_still(payload)
  elseif action == "apply_image_anim" then
    return handle_apply_image_anim(payload)
  elseif action == "remove_image_anim" then
    return handle_remove_image_anim(payload)
  elseif action == "apply_audio_master" then
    return handle_apply_audio_master(payload)
  elseif action == "inspect_project_cleanup" then
    return handle_inspect_project_cleanup()
  elseif action == "clean_project" then
    return handle_clean_project(payload)
  elseif action == "get_wallpaper_context" then
    return handle_get_wallpaper_context(payload)
  elseif action == "import_wallpaper_local" then
    return handle_import_wallpaper_local(payload)
  elseif action == "render_wallpaper_preview" then
    return handle_render_wallpaper_preview(payload)
  elseif action == "apply_wallpaper_bg" then
    return handle_apply_wallpaper_bg(payload)
  elseif action == "remove_wallpaper_bg" then
    return handle_remove_wallpaper_bg(payload)
  elseif action == "get_compound_split_context" then
    return handle_get_compound_split_context(payload)
  elseif action == "apply_compound_split" then
    return handle_apply_compound_split(payload)
  elseif action == "remove_compound_split" then
    return handle_remove_compound_split(payload)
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
