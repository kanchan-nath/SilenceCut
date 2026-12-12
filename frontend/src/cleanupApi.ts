export interface ResolveCleanupPreview {
  connected: boolean;
  project_name: string;
  project_unique_id: string;
  timeline_count: number;
  timeline_names: string[];
  media_pool_clip_count: number;
  media_pool_folder_count: number;
  render_job_count: number;
  cache_clip_path: string;
  error: string | null;
}

export interface DiskTargetPreview {
  found: boolean;
  path?: string | null;
  paths?: string[];
  file_count: number;
  size_bytes: number;
}

export interface DiskCleanupPreview {
  project_slug: string;
  resolve_cache_root: string | null;
  project_cache: DiskTargetPreview;
  all_resolve_cache: DiskTargetPreview;
  project_media: DiskTargetPreview;
  shared_media: DiskTargetPreview;
  temp_files: DiskTargetPreview;
  default_freed_bytes: number;
}

export interface CleanupPreviewResponse {
  resolve: ResolveCleanupPreview;
  disk: DiskCleanupPreview;
  preserves: string[];
}

export interface CleanupExecuteRequest {
  confirm: boolean;
  clean_resolve_project: boolean;
  clean_project_cache: boolean;
  clean_all_resolve_cache: boolean;
  clean_project_media: boolean;
  clean_shared_media: boolean;
  clean_temp_files: boolean;
}

export interface CleanupExecuteResponse {
  ok: boolean;
  project_name: string;
  project_settings_preserved: boolean;
  raw_footage_untouched: boolean;
  resolve: {
    project_name: string;
    deleted_timelines: number;
    remaining_timelines: number;
    deleted_clips: number;
    remaining_clips: number;
    deleted_folders: number;
    remaining_folders: number;
    deleted_render_jobs: number;
    remaining_render_jobs: number;
    project_saved?: boolean;
  } | null;
  disk: {
    project_slug: string;
    cache_files_deleted: number;
    cache_bytes_freed: number;
    project_media_files_deleted: number;
    project_media_bytes_freed: number;
    shared_media_files_deleted: number;
    shared_media_bytes_freed: number;
    temp_files_deleted: number;
    temp_bytes_freed: number;
    total_files_deleted: number;
    total_bytes_freed: number;
    paths_cleaned: string[];
    warnings: string[];
  };
  warnings: string[];
}

async function parseJson<T>(res: Response): Promise<T> {
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = (data as { detail?: string })?.detail || `HTTP ${res.status}`;
    throw new Error(detail);
  }
  return data as T;
}

export async function fetchCleanupPreview(): Promise<CleanupPreviewResponse> {
  const res = await fetch("/api/cleanup/preview");
  return parseJson<CleanupPreviewResponse>(res);
}

export async function executeProjectCleanup(
  payload: CleanupExecuteRequest
): Promise<CleanupExecuteResponse> {
  const res = await fetch("/api/cleanup/execute", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return parseJson<CleanupExecuteResponse>(res);
}
