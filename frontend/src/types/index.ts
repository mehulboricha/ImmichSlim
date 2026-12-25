export type TabId =
  | 'dashboard'
  | 'internal'
  | 'internal_trash'
  | 'external'
  | 'external_trash'
  | 'duplicates'
  | 'studio'
  | 'inspector'
  | 'settings'
  | 'history';

export interface PhotoOptions {
  enabled: boolean;
  target_format: 'heic' | 'avif' | 'webp' | 'jpg';
  quality: number;
  lossless: boolean;
  max_resolution: 'original' | '4k' | '12mp' | '2560' | '1080p' | 'custom';
  custom_max_px: number;
  source_formats: string[];
  raw_policy: 'skip' | 'convert';
  color_profile: 'preserve' | 'srgb';
  filename_suffix: string;
  skip_hdr_gain_map_photos?: boolean;
}

export interface VideoOptions {
  enabled: boolean;
  target_codec: 'h265' | 'av1' | 'h264';
  target_container: 'mp4' | 'mkv' | 'mov';
  encoder_engine: 'videotoolbox' | 'software';
  vt_quality: number;
  vt_bitrate_fallback: string;
  crf: number;
  software_preset: 'fast' | 'medium' | 'slow';
  max_bitrate_mbps: number | null;
  max_resolution: '1080p' | 'original' | '4k' | '1440p' | '720p' | 'custom';
  custom_max_height: number;
  max_fps: number | null;
  hdr_mode: 'preserve_10bit' | 'tonemap_sdr';
  audio_mode: 'copy' | 'aac_128' | 'aac_192' | 'aac_256' | 'opus_96' | 'opus_128';
  stereo_downmix: boolean;
  suffix_mode: 'codec_dynamic' | 'custom' | 'none';
  custom_suffix: string;
  skip_optimized_suffixes: string[];
  skip_if_already_target_codec: boolean;
  skip_if_max_bitrate_mbps: number | null;
  skip_high_fps_slowmo?: boolean;
  slowmo_fps_threshold?: number;
}

export interface LivePhotoOptions {
  policy: 'keep' | 'strip' | 'compress_mov';
  age_mode: 'same_as_global' | 'immediate' | 'custom_days';
  custom_age_days: number;
  external_max_duration_sec: number;
  paired_still_extensions: string[];
  include_android_motion_photos: boolean;
  strip_confirmed: boolean;
}

export interface ConversionProfile {
  id: string;
  name: string;
  description: string;
  builtin: boolean;
  conversion_age_days?: number | null;
  photo: PhotoOptions;
  video: VideoOptions;
  live_photo: LivePhotoOptions;
}

export interface LoadGuardConfig {
  enabled: boolean;
  method: 'http' | 'ssh';
  http_url: string;
  ssh_host: string;
  ssh_port: number;
  ssh_user: string;
  ssh_key_path: string;
  ssh_password: string;
  max_load_threshold: number;
  poll_interval_sec: number;
  check_immich_jobs: boolean;
  max_immich_queued_jobs: number;
}

export interface ImmichUserConfig {
  id: string;
  name: string;
  user_type: 'admin' | 'standard';
  api_key: string;
  enabled: boolean;
  server_url?: string;
  instance_id?: string;
  instance_name?: string;
  is_admin?: boolean | null;
}

export interface ImmichInstanceConfig {
  id: string;
  name: string;
  server_url: string;
  enabled: boolean;
  active_profile_id: string;
  profile_override?: ConversionProfile | null;
  load_guard: LoadGuardConfig;
  users: ImmichUserConfig[];
}

export interface ExternalSourceConfig {
  id: string;
  name: string;
  source_type: 'volume' | 'smb';
  volume_path: string;
  smb_host: string;
  smb_port: number;
  smb_share: string;
  smb_username: string;
  smb_password: string;
  smb_base_path: string;
  exclusions: string[];
  trash_mode: 'mirror_trash' | 'direct_delete';
  immich_instance_id?: string;
  immich_library_id: string;
  trigger_immich_scan: boolean;
  immich_admin_url: string;
  immich_admin_api_key: string;
  active_profile_id?: string;
  profile_override?: ConversionProfile | null;
  load_guard?: LoadGuardConfig;
  enabled: boolean;
}

export interface AuthStatus {
  auth_enabled: boolean;
  authenticated: boolean;
  username: string;
  is_default_password: boolean;
}

export interface RootConfig {
  app: {
    host: string;
    port: number;
    dry_run: boolean;
    active_profile_id: string;
    temp_dir: string;
    db_path: string;
  };
  auth: {
    enabled: boolean;
    username: string;
    password_hash: string;
    session_secret: string;
    session_ttl_hours: number;
    is_default_password: boolean;
  };
  performance: {
    photo_workers: number;
    video_workers: number;
    min_savings_percent: number;
    global_age_days: number;
    prevent_mac_sleep: boolean;
    pause_on_low_battery: boolean;
    min_battery_percent: number;
    skip_edited_assets?: boolean;
    skip_manual_faces?: boolean;
    min_temp_free_gb?: number;
  };
  load_guard: LoadGuardConfig;
  immich_instances: ImmichInstanceConfig[];
  external_sources: ExternalSourceConfig[];
  notifications: {
    webhook_enabled: boolean;
    webhook_url: string;
    notify_on_complete: boolean;
    notify_on_error: boolean;
  };
  custom_profiles: ConversionProfile[];
}

export interface LoadReading {
  load_1m: number | null;
  load_5m: number | null;
  load_15m: number | null;
  status: 'green' | 'amber' | 'red' | 'disabled' | 'error' | 'unknown';
  paused: boolean;
  method: string;
  error: string;
  checked_at: string;
}

export interface InstanceLoadReading {
  instance_id: string;
  instance_name: string;
  reading: LoadReading;
  threshold: number;
  enabled: boolean;
}

export interface MacLoadReading {
  label: string;
  load_1m: number | null;
  load_5m: number | null;
  load_15m: number | null;
  cpu_count: number;
  status: 'green' | 'amber' | 'red' | 'unknown';
}
export interface TempStats {
  temp_dir: string;
  bytes_used: number;
  human_size: string;
  file_count: number;
  dir_count: number;
}

export interface WorkerState {
  worker_id: string;
  asset_name: string;
  media_type: string;
  stage: string;
  progress_pct: number;
  fps: number;
  status: string;
  instance_id?: string;
  instance_name?: string;
  load_threshold?: number;
  outcome?: 'success' | 'skipped' | 'failed' | '';
  reason?: string;
  bytes_saved?: number;
}

export interface BatchOutcomeItem {
  filename: string;
  original_path: string;
  new_path: string;
  action_type: string;
  user_or_share: string;
  original_size: number;
  new_size: number;
  bytes_saved: number;
  status: 'success' | 'skipped' | 'failed';
  reason: string;
  codec?: string;
  encoding_fps?: number;
}

export interface PipelineState {
  running: boolean;
  paused_by_user: boolean;
  paused_by_load: boolean;
  job_id: string;
  mode: string;
  profile_id: string;
  dry_run: boolean;
  total: number;
  processed: number;
  succeeded: number;
  skipped: number;
  failed: number;
  bytes_saved: number;
  workers: WorkerState[];
  outcomes?: BatchOutcomeItem[];
  temp?: TempStats;
  load?: LoadReading;
  mac_load?: MacLoadReading;
  instance_loads?: InstanceLoadReading[];
  report?: Record<string, any>;
}

export interface CandidateItem {
  id: string;
  mode: 'internal' | 'external';
  user_id?: string;
  user_name?: string;
  instance_id?: string;
  instance_name?: string;
  source_id?: string;
  source_name?: string;
  filename: string;
  original_path: string;
  media_type: 'photo' | 'video';
  age_days: number;
  size_bytes: number;
  is_live_photo: boolean;
  is_android_motion_photo?: boolean;
  live_photo_video_id?: string;
  live_photo_video_size?: number;
  live_verified?: boolean;
  live_photo_paired_still?: string;
  live_photo_duration_sec?: number;
  safety_badge?: string;
  safety_warning?: string;
  eligible_live_strip: boolean;
  eligible_convert: boolean;
  is_hdr?: boolean;
  is_stacked?: boolean;
  has_sidecar?: boolean;
  rating?: number | null;
  camera?: string;
  previously_skipped?: boolean;
  skip_reason?: string;
  duplicate_output_exists?: boolean;
  duplicate_output_path?: string;
  duplicate_output_size?: number;
}

export interface HistoryRecord {
  id: number;
  job_id: string;
  mode: string;
  action_type: string;
  user_or_share: string;
  profile_id: string;
  original_id: string;
  original_path: string;
  new_id: string;
  new_path: string;
  original_size: number;
  new_size: number;
  bytes_saved: number;
  hdr_flag: boolean;
  hdr_format: string;
  live_photo_paired_still: string;
  live_photo_duration_sec: number | null;
  codec: string;
  encoder: string;
  encoding_fps: number;
  original_meta: Record<string, any>;
  new_meta: Record<string, any>;
  status: string;
  dry_run: boolean;
  error_log: string;
  created_at: string;
}

export interface DuplicateItem {
  uid: string;
  source_key: string;
  source_kind: 'internal' | 'external';
  source_label: string;
  instance_id?: string;
  instance_name?: string;
  user_id?: string;
  user_name?: string;
  source_id?: string;
  source_name?: string;
  item_id: string;
  filename: string;
  path: string;
  media_type: 'photo' | 'video';
  ext: string;
  size_bytes: number;
  width: number;
  height: number;
  duration_sec?: number | null;
  created_at: string;
  sha1_hex: string;
  is_favorite: boolean;
  is_archived: boolean;
  is_hdr: boolean;
  is_live_photo: boolean;
  is_optimized: boolean;
  is_external_indexed?: boolean;
  thumbnail_url: string;
}

export interface DuplicateGroup {
  group_id: string;
  media_type: 'photo' | 'video';
  match_type: 'metadata' | 'exact' | 'smart';
  similarity: number;
  match_reason: string;
  date_mismatch_warning?: string;
  copy_count: number;
  has_same_source_dup: boolean;
  has_cross_source_dup: boolean;
  source_summary: { source_key: string; source_label: string; count: number }[];
  recommended_keep_uid: string;
  total_bytes: number;
  reclaimable_bytes: number;
  items: DuplicateItem[];
}

export interface ScanState {
  mode: 'internal' | 'external' | 'duplicates';
  status: 'idle' | 'running' | 'completed' | 'cancelled' | 'failed';
  running: boolean;
  scan_id: string;
  started_at: string;
  finished_at: string;
  params: Record<string, any>;
  total_targets: number;
  completed_targets: number;
  current_target: string;
  current_instance_id?: string;
  current_instance_name?: string;
  message: string;
  candidates: any[];
  count: number;
  total_bytes: number;
  live_mov_reclaimable_bytes: number;
  live_verified_count: number;
  live_warning_count: number;
  duplicate_count?: number;
  skipped_history_count?: number;
  errors: any[];
  extra?: Record<string, any>;
}
