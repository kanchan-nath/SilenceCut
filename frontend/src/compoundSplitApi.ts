export type ClipWrapperType = "compound" | "fusion";
export type DualStreamSplitMode =
  | "auto"
  | "right_on_source_left_on_target"
  | "left_on_source_right_on_target"
  | "off";

export interface CompoundSplitSettings {
  source_track: number;
  target_track: number;
  source_name: string;
  target_name: string;
  clip_type: ClipWrapperType;
  duplicate_to_target: boolean;
  wrap_source: boolean;
  wrap_target: boolean;
  append_timeline_prefix: boolean;
  dual_stream_split_mode: DualStreamSplitMode;
}

export interface CompoundTrackSummary {
  track_index: number;
  clip_count: number;
  clip_names: string[];
  is_locked: boolean;
  has_compound_clip: boolean;
  has_fusion_clip: boolean;
  ultrawide_clip_count: number;
  has_legacy_compound: boolean;
}

export interface CompoundClipEntry {
  media_id: string;
  name: string;
  clip_type: string;
  location: string;
  bin_path: string;
  track_index: number | null;
  duration_sec: number;
  fps: number;
  width: number;
  height: number;
  is_lossless_split: boolean;
}

export interface CompoundSplitPlan {
  can_run: boolean;
  will_duplicate: boolean;
  will_wrap_source: boolean;
  will_wrap_target: boolean;
  source_already_compound: boolean;
  target_already_compound: boolean;
  detected_dual_stream: boolean;
  ultrawide_clip_count: number;
  legacy_crushed_warning: boolean;
  resolved_source_name: string;
  resolved_target_name: string;
  summary: string;
}

export interface CompoundSplitContextResponse {
  connected: boolean;
  project_name: string;
  timeline_name: string;
  timeline_fps: number;
  timeline_width: number;
  timeline_height: number;
  video_track_count: number;
  tracks: CompoundTrackSummary[];
  compound_clips: CompoundClipEntry[];
  settings: CompoundSplitSettings;
  plan: CompoundSplitPlan;
}

export interface CompoundSplitApplyResponse {
  duplicated_clips: number;
  source_wrapped: boolean;
  target_wrapped: boolean;
  source_compound_name: string;
  target_compound_name: string;
  clip_type: ClipWrapperType;
  skipped_existing: boolean;
  preframed_source_clips: number;
  preframed_target_clips: number;
  bridge_result: Record<string, unknown>;
  message: string;
}

export interface CompoundSplitRemoveResponse {
  removed_clips: number;
  target_track: number;
  bridge_result: Record<string, unknown>;
  message: string;
}

async function reqJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (typeof body?.detail === "string" && body.detail) detail = body.detail;
    } catch {
      // ignore non-json
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export function fetchCompoundSplitContext(): Promise<CompoundSplitContextResponse> {
  return reqJson<CompoundSplitContextResponse>("/api/compound-split/context");
}

export function updateCompoundSplitSettings(
  payload: Partial<CompoundSplitSettings>
): Promise<CompoundSplitSettings> {
  return reqJson<CompoundSplitSettings>("/api/compound-split/settings", {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export function applyCompoundSplit(payload: {
  source_track: number;
  target_track: number;
  source_name: string;
  target_name: string;
  clip_type: ClipWrapperType;
  duplicate_to_target: boolean;
  wrap_source: boolean;
  wrap_target: boolean;
  append_timeline_prefix: boolean;
  skip_if_already_compound?: boolean;
  dual_stream_split_mode?: DualStreamSplitMode;
  save_as_default?: boolean;
}): Promise<CompoundSplitApplyResponse> {
  return reqJson<CompoundSplitApplyResponse>("/api/compound-split/apply", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function removeCompoundSplit(payload: {
  target_track: number;
  target_name?: string;
}): Promise<CompoundSplitRemoveResponse> {
  return reqJson<CompoundSplitRemoveResponse>("/api/compound-split/remove", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
