export type MotionStyle = "kinetic" | "motion_graphics" | "eclipse";
export type MotionTheme = "auto" | "light" | "dark";
export type MotionDensity = "subtle" | "balanced" | "dense";
export type AspectRatio = "9:16" | "16:9" | "1:1";

export interface MotionWord {
  word: string;
  start: number;
  end: number;
}

export interface MotionSlot {
  id: string;
  index: number;
  start_sec: number;
  end_sec: number;
  duration_sec: number;
  style: MotionStyle;
  world: "light" | "dark";
  headline: string;
  subtext: string;
  kicker: string;
  art_asset?: string | null;
  words: MotionWord[];
  spoken_cue: string;
}

export interface MotionPlanResponse {
  style: MotionStyle;
  theme: MotionTheme;
  density: MotionDensity;
  aspect_ratio: AspectRatio;
  width: number;
  height: number;
  fps: number;
  total_duration_sec: number;
  timeline_fps: number;
  timeline_name: string;
  slots: MotionSlot[];
  plan_js: string;
  warnings: string[];
}

export interface MotionRenderClip {
  id: string;
  index: number;
  title: string;
  file_path: string;
  filename: string;
  preview_url: string;
  start_sec: number;
  end_sec: number;
  duration_sec: number;
  width: number;
  height: number;
  fps: number;
  style: MotionStyle;
  spoken_cue: string;
  keyframe_at_zero: boolean;
}

export interface MotionRenderApplyResponse {
  job_id: string;
  style: MotionStyle;
  renderer_used: "hyperframes" | "ffmpeg_fast";
  output_dir: string;
  master_mp4_path?: string | null;
  clips: MotionRenderClip[];
  plan_js: string;
  dispatched: boolean;
  bridge_result?: Record<string, unknown> | null;
  warnings: string[];
}

async function motionJson<T>(url: string, body: unknown): Promise<T> {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (data?.detail) detail = String(data.detail);
    } catch {
      // ignore non-json error body
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export function planMotionBroll(payload: {
  style: MotionStyle;
  theme: MotionTheme;
  density: MotionDensity;
  aspect_ratio: AspectRatio;
  accent_color?: string;
  source_mode: "resolve_timeline" | "words" | "script";
  words?: MotionWord[];
  script_text?: string | null;
  total_duration_sec?: number | null;
  audio_track_index?: number;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}): Promise<MotionPlanResponse> {
  return motionJson<MotionPlanResponse>("/api/motion/plan", payload);
}

export function renderAndApplyMotionBroll(payload: {
  style: MotionStyle;
  theme: MotionTheme;
  density: MotionDensity;
  aspect_ratio: AspectRatio;
  accent_color?: string;
  source_mode: "resolve_timeline" | "words" | "script";
  words?: MotionWord[];
  script_text?: string | null;
  slots?: MotionSlot[];
  plan_js?: string | null;
  apply_to_resolve: boolean;
  video_track_index: number;
  audio_track_index?: number;
  add_markers: boolean;
  replace_existing: boolean;
  timeline_fps: number;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}): Promise<MotionRenderApplyResponse> {
  return motionJson<MotionRenderApplyResponse>("/api/motion/render-and-apply", payload);
}
