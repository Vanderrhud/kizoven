export type SourceType = "youtube_url" | "external_url" | "uploaded_media";
export type ProcessMode = "auto" | "review";
export type AnglePreset = "auto_viral" | "controversy" | "education" | "comedy";
export type FramingMode = "single_smart" | "fit_blur";
export type SubtitlePreset =
  "viral_pop" | "clean_karaoke" | "boxed_highlight" | "none";
export type OutputResolution = "720p" | "1080p";

export type JobStatus =
  | "created"
  | "queued"
  | "running"
  | "in_progress"
  | "awaiting_selection"
  | "completed"
  | "failed"
  | "cancelled";

export type BlockRunStatus =
  "pending" | "running" | "completed" | "failed" | "cancelled";

export type ClipRenderStatus = "ready" | "rendering" | "failed";

export interface JobConfig {
  process_mode: ProcessMode;
  min_clips: number;
  max_clips: number;
  min_clip_sec: number;
  max_clip_sec: number;
  angle_preset: AnglePreset;
  custom_brief: string;
  keyterms: string[];
  framing_mode: FramingMode;
  subtitle_preset: SubtitlePreset;
  output_resolution: OutputResolution;
  selected_clip_ids?: string[] | null;
}

export interface WordEdit {
  start_ms: number;
  end_ms: number;
  text: string;
}

export interface ClipOverrides {
  subtitle_preset?: SubtitlePreset | null;
  framing_mode?: FramingMode | null;
  output_resolution?: OutputResolution | null;
  trim_start_sec?: number | null;
  trim_end_sec?: number | null;
  word_edits: WordEdit[];
}

export interface ClipSpan {
  start: number;
  end: number;
  segment_ids: string[];
}

export interface BlockState {
  job_id: string;
  block_name: string;
  status: BlockRunStatus;
  adapter_name: string;
  mode: string;
  output_artifact: string;
  error_message: string | null;
  updated_at: string;
  duration_ms: number | null;
  error_code?: string;
  user_message?: string;
}

export interface ClipSummary {
  clip_id: string;
  job_id: string;
  user_id?: string | null;
  title: string;
  hook: string;
  reason?: string | null;
  virality_score: number;
  is_heatmap_peak: boolean;
  duration_sec: number;
  video_key: string;
  subtitle_key: string;
  poster_key?: string | null;
  social_caption?: string | null;
  hashtags: string[];
  file_size_bytes: number;
  overrides?: Partial<ClipOverrides>;
  render_status: ClipRenderStatus;
  render_error?: string | null;
  error_code?: string;
  user_message?: string;
  created_at: string;
  updated_at: string;
}

export interface JobSnapshot {
  job_id: string;
  user_id: string | null;
  source_type: SourceType;
  source_uri: string;
  title: string | null;
  min_clip_sec: number;
  max_clip_sec: number;
  job_config: JobConfig;
  status: JobStatus;
  created_at: string;
  updated_at: string;
  telemetry?: Record<string, unknown>;
  expires_at?: string | null;
  queue_position?: number;
  error_code?: string;
  user_message?: string;
  deduplicated?: boolean;
  blocks: BlockState[];
  clips: ClipSummary[];
  artifacts: string[];
}

export interface ClipRangeOption {
  id: string;
  min_clips: number;
  max_clips: number;
  label: string;
  recommended?: boolean;
}

export interface ProbeResponse {
  title: string | null;
  duration_sec: number;
  thumbnail_url: string | null;
  channel: string | null;
  clip_range_options: ClipRangeOption[];
}

export interface EditorWord {
  start_ms: number;
  end_ms: number;
  clip_start_sec: number;
  clip_end_sec: number;
  orig_word: string;
  text: string;
  speaker?: string | null;
}

export interface TrimBounds {
  source_duration_sec: number;
  min_trim_start_sec: number;
  max_trim_start_sec: number;
  min_trim_end_sec: number;
  max_trim_end_sec: number;
}

export interface ClipEditorPayload {
  job_id: string;
  clip_id: string;
  title: string;
  hook: string;
  reason?: string | null;
  virality_score: number;
  is_heatmap_peak: boolean;
  render_status: ClipRenderStatus;
  render_error?: string | null;
  start: number;
  end: number;
  spans: ClipSpan[];
  duration_sec: number;
  video_url: string;
  subtitle_url?: string;
  poster_url?: string | null;
  updated_at?: string | null;
  effective_settings: {
    subtitle_preset: SubtitlePreset;
    framing_mode: FramingMode;
    output_resolution: OutputResolution;
  };
  overrides: ClipOverrides;
  clip_words: EditorWord[];
  trim_bounds: TrimBounds;
  source_duration_sec: number;
  min_trim_start_sec: number;
  max_trim_start_sec: number;
  min_trim_end_sec: number;
  max_trim_end_sec: number;
  can_fast_rerender: boolean;
}

export interface PatchClipResponse {
  job_id: string;
  clip_id: string;
  overrides: ClipOverrides;
  required_blocks: string[];
}

export interface CuratedClipCandidate {
  clip_id: string;
  title: string;
  hook: string;
  virality_score: number;
  start: number;
  end: number;
  segment_ids: string[];
  suggested_framing?: FramingMode | null;
  reason?: string | null;
}

export interface ClipsPlanArtifact {
  provider: string;
  model: string;
  target_max_clips?: number | null;
  clips: CuratedClipCandidate[];
}
