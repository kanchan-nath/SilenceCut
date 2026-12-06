-- Phase 0 Smoke Test: DaVinci Resolve 21.2 Free Color Page API Probe
-- Safe & non-destructive: zero UIManager (no Studio paywall), zero io/os.execute/require.
-- Writes Lua table results via bmd.writefile to /Users/kanchannath/Coding/SilenceCut/tests/color_probe_result.txt

local OUT_PATH = "/Users/kanchannath/Coding/SilenceCut/tests/color_probe_result.txt"
local DRX_DIR = "/tmp"

local r = resolve or (type(Resolve) == "function" and Resolve()) or nil
if not r then
  print("[FacecamProbe] ERROR: Resolve handle unavailable.")
  return
end

local function probe_call(fn)
  local ok, res = pcall(fn)
  if not ok then
    return false, nil, tostring(res)
  end
  return true, res, nil
end

local report = {
  product = "",
  version = "",
  project_name = "",
  timeline_name = "",
  timeline_fps = 0,
  timeline_start_frame = 0,
  video_track_count = 0,
  mark_in_out = {},
  mark_in_out_ok = false,
  mark_in_out_err = "",
  tested_track = 1,
  tested_clip_name = "",
  tested_clip_path = "",
  overlapping_clips = 0,
  api = {},
}

local ok_p, prod = probe_call(function() return r:GetProductName() end)
if ok_p and prod then report.product = tostring(prod) end
local ok_v, ver = probe_call(function() return r:GetVersionString() end)
if ok_v and ver then report.version = tostring(ver) end

local pm = r:GetProjectManager()
local proj = pm and pm:GetCurrentProject()
local tl = proj and proj:GetCurrentTimeline()

if not proj or not tl then
  report.error = "No active project or timeline."
  if bmd and bmd.writefile then pcall(function() bmd.writefile(OUT_PATH, report) end) end
  return
end

report.project_name = tostring(proj:GetName() or "")
report.timeline_name = tostring(tl:GetName() or "")
report.timeline_fps = tonumber(tl:GetSetting("timelineFrameRate")) or 24.0
report.timeline_start_frame = tonumber(tl:GetStartFrame()) or 0
report.video_track_count = tonumber(tl:GetTrackCount("video")) or 1

-- 1. Probe Timeline:GetMarkInOut()
local ok_io, marks, err_io = probe_call(function() return tl:GetMarkInOut() end)
report.mark_in_out_ok = ok_io and (type(marks) == "table")
if ok_io and type(marks) == "table" then
  local v_mark = marks["video"]
  local a_mark = marks["audio"]
  report.mark_in_out = {
    has_video = (type(v_mark) == "table"),
    video_in = (type(v_mark) == "table") and v_mark["in"] or -1,
    video_out = (type(v_mark) == "table") and v_mark["out"] or -1,
    has_audio = (type(a_mark) == "table"),
    audio_in = (type(a_mark) == "table") and a_mark["in"] or -1,
    audio_out = (type(a_mark) == "table") and a_mark["out"] or -1,
  }
elseif err_io then
  report.mark_in_out_err = err_io
end

-- 2. Find first video track with clips (prefer V1)
local target_item = nil
local in_abs = nil
local out_abs = nil
if report.mark_in_out.has_video and report.mark_in_out.video_in >= 0 and report.mark_in_out.video_out >= 0 then
  in_abs = report.timeline_start_frame + report.mark_in_out.video_in
  out_abs = report.timeline_start_frame + report.mark_in_out.video_out
end

for t = 1, report.video_track_count do
  local items = tl:GetItemListInTrack("video", t) or {}
  if #items > 0 then
    report.tested_track = t
    for _, it in ipairs(items) do
      local s = tonumber(it:GetStart()) or 0
      local e = tonumber(it:GetEnd()) or 0
      local overlaps = true
      if in_abs and out_abs then
        overlaps = (e > in_abs) and (s < out_abs)
      end
      if overlaps then
        report.overlapping_clips = report.overlapping_clips + 1
        if not target_item then target_item = it end
      end
    end
    if not target_item then target_item = items[1] end
    break
  end
end

if not target_item then
  report.error = "No video clips found on any video track."
  if bmd and bmd.writefile then pcall(function() bmd.writefile(OUT_PATH, report) end) end
  return
end

report.tested_clip_name = tostring(target_item:GetName() or "")
local mpi = target_item:GetMediaPoolItem()
if mpi then
  local ok_pr, props = probe_call(function() return mpi:GetClipProperty() end)
  if ok_pr and type(props) == "table" and props["File Path"] then
    report.tested_clip_path = tostring(props["File Path"])
  end
end

-- 3. Probe Color Page Graph API
local ok_g, graph, err_g = probe_call(function() return target_item:GetNodeGraph() end)
report.api.get_node_graph = { ok = ok_g and (graph ~= nil), err = err_g or "" }

if graph then
  local ok_nn, num_nodes, err_nn = probe_call(function() return graph:GetNumNodes() end)
  report.api.get_num_nodes = { ok = ok_nn and (num_nodes ~= nil), value = num_nodes or 0, err = err_nn or "" }

  local ok_lbl, lbl, err_lbl = probe_call(function() return graph:GetNodeLabel(1) end)
  report.api.get_node_label = { ok = ok_lbl, value = tostring(lbl or ""), err = err_lbl or "" }

  local ok_lut, lut, err_lut = probe_call(function() return graph:GetLUT(1) end)
  report.api.get_lut = { ok = ok_lut, value = tostring(lut or ""), err = err_lut or "" }

  local ok_en, en_res, err_en = probe_call(function() return graph:SetNodeEnabled(1, true) end)
  report.api.set_node_enabled = { ok = ok_en and (en_res == true), err = err_en or "" }
end

-- 4. Probe Color Versions
local ok_cv, cur_ver, err_cv = probe_call(function() return target_item:GetCurrentVersion() end)
local orig_ver_name = (ok_cv and type(cur_ver) == "table" and cur_ver.versionName) or nil
report.api.get_current_version = { ok = ok_cv and (orig_ver_name ~= nil), value = tostring(orig_ver_name or ""), err = err_cv or "" }

local created_test_ver = false
local ok_av, av_res, err_av = probe_call(function() return target_item:AddVersion("SilenceCut_Probe_Temp", 0) end)
report.api.add_version = { ok = ok_av and (av_res == true), err = err_av or "" }
if ok_av and av_res == true then
  created_test_ver = true
end

-- 5. Probe TimelineItem:SetCDL()
local ok_cdl, cdl_res, err_cdl = probe_call(function()
  return target_item:SetCDL({
    NodeIndex = "1",
    Slope = "1.02 1.00 0.99",
    Offset = "0.005 0.005 0.005",
    Power = "0.98 0.98 0.98",
    Saturation = "1.04",
  })
end)
report.api.set_cdl = { ok = ok_cdl and (cdl_res == true), err = err_cdl or "" }

-- 6. Probe Gallery Still -> Export .drx -> Graph:ApplyGradeFromDRX()
local ok_gal, gallery, err_gal = probe_call(function() return proj:GetGallery() end)
report.api.get_gallery = { ok = ok_gal and (gallery ~= nil), err = err_gal or "" }

if gallery then
  local ok_alb, album, err_alb = probe_call(function() return gallery:GetCurrentStillAlbum() end)
  report.api.get_still_album = { ok = ok_alb and (album ~= nil), err = err_alb or "" }

  if album then
    local ok_grab, still, err_grab = probe_call(function() return tl:GrabStill() end)
    report.api.grab_still = { ok = ok_grab and (still ~= nil), err = err_grab or "" }

    if still then
      local ok_exp, exp_res, err_exp = probe_call(function()
        return album:ExportStills({ still }, DRX_DIR, "silencecut_probe", "drx")
      end)
      report.api.export_drx = { ok = ok_exp and (exp_res == true), err = err_exp or "" }

      if ok_exp and exp_res == true and graph then
        local candidate = DRX_DIR .. "/silencecut_probe_1.1.1.drx"
        local exists = bmd and bmd.fileexists and bmd.fileexists(candidate) or false
        report.api.drx_file_found = { ok = exists, path = candidate }
        if exists then
          local ok_app, app_res, err_app = probe_call(function()
            return graph:ApplyGradeFromDRX(candidate, 0)
          end)
          report.api.apply_grade_from_drx = { ok = ok_app and (app_res == true), err = err_app or "" }
        end
      end

      pcall(function() album:DeleteStills({ still }) end)
    end
  end
end

-- 7. Restore original Color Version
if created_test_ver and orig_ver_name then
  pcall(function() target_item:LoadVersionByName(orig_ver_name, 0) end)
  pcall(function() target_item:DeleteVersionByName("SilenceCut_Probe_Temp", 0) end)
elseif graph then
  pcall(function()
    target_item:SetCDL({
      NodeIndex = "1",
      Slope = "1.0 1.0 1.0",
      Offset = "0.0 0.0 0.0",
      Power = "1.0 1.0 1.0",
      Saturation = "1.0",
    })
  end)
end

if bmd and bmd.writefile then
  pcall(function() bmd.writefile(OUT_PATH, report) end)
end
