import type {
  AuthStatus,
  ConversionProfile,
  ExternalSourceConfig,
  ImmichInstanceConfig,
  ImmichUserConfig,
  LoadGuardConfig,
  RootConfig,
} from '../types';

let unauthorizedHandler: (() => void) | null = null;

export function setUnauthorizedHandler(cb: () => void) {
  unauthorizedHandler = cb;
}

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', ...(options?.headers || {}) },
    ...options,
  });
  if (res.status === 401 && !url.startsWith('/api/auth/login')) {
    unauthorizedHandler?.();
  }
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const raw = await res.text();
      if (raw) {
        try {
          const data = JSON.parse(raw);
          msg = data.detail || data.message || raw;
        } catch {
          msg = raw;
        }
      }
    } catch {
      // Keep default HTTP status message
    }
    throw new Error(msg);
  }
  return res.json();
}

export const api = {
  getAuthStatus: () => request<AuthStatus>('/api/auth/status'),
  login: (username: string, password: string) =>
    request<{ ok: boolean; username: string; is_default_password: boolean }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
    }),
  logout: () => request<{ ok: boolean }>('/api/auth/logout', { method: 'POST' }),
  changeCredentials: (payload: {
    current_password: string;
    new_username?: string;
    new_password?: string;
  }) =>
    request<{ ok: boolean; username: string; is_default_password: boolean }>(
      '/api/auth/change-credentials',
      { method: 'POST', body: JSON.stringify(payload) }
    ),
  getPreflight: () => request<any>('/api/preflight'),
  getConfig: () => request<{ config: RootConfig; profiles: ConversionProfile[] }>('/api/config'),
  saveConfig: (cfg: RootConfig) =>
    request<{ config: RootConfig; profiles: ConversionProfile[] }>('/api/config', {
      method: 'PUT',
      body: JSON.stringify(cfg),
    }),
  saveProfile: (profile: ConversionProfile) =>
    request<{ ok: boolean; profile: ConversionProfile }>('/api/profiles', {
      method: 'POST',
      body: JSON.stringify(profile),
    }),
  deleteProfile: (profileId: string) =>
    request<{ ok: boolean }>(`/api/profiles/${encodeURIComponent(profileId)}`, {
      method: 'DELETE',
    }),
  previewFilename: (filename: string, mediaType: 'photo' | 'video', profile: ConversionProfile) =>
    request<{ output_filename: string }>('/api/profiles/preview-filename', {
      method: 'POST',
      body: JSON.stringify({ filename, media_type: mediaType, profile }),
    }),
  getTempStats: () => request<any>('/api/temp/stats'),
  cleanTemp: () => request<any>('/api/temp/clean', { method: 'POST' }),
  getLoadStatus: () => request<any>('/api/load/status'),
  testLoadGuard: (
    payload:
      | LoadGuardConfig
      | {
          instance_id?: string;
          instance?: ImmichInstanceConfig;
          external_source_id?: string;
          external_source?: ExternalSourceConfig;
          load_guard?: LoadGuardConfig;
        }
  ) =>
    request<any>('/api/load/test', { method: 'POST', body: JSON.stringify(payload) }),
  getDashboardStats: () => request<any>('/api/dashboard/stats'),
  testImmichUser: (user: ImmichUserConfig) =>
    request<any>('/api/internal/users/test', { method: 'POST', body: JSON.stringify(user) }),
  getScanStatus: () => request<any>('/api/scan/status'),
  startInternalScan: (payload: {
    instance_id?: string;
    user_id?: string;
    media_filter?: string;
    profile_id?: string;
    include_previously_skipped?: boolean;
  }) => request<any>('/api/internal/scan/start', { method: 'POST', body: JSON.stringify(payload) }),
  startExternalScan: (payload: {
    source_id?: string;
    media_filter?: string;
    profile_id?: string;
    include_previously_skipped?: boolean;
  }) => request<any>('/api/external/scan/start', { method: 'POST', body: JSON.stringify(payload) }),
  startDuplicateScan: (payload: {
    source_keys: string[];
    match_mode: 'metadata' | 'exact' | 'smart' | 'immich_ml';
    match_same_name_size?: boolean;
    match_optimized_suffix?: boolean;
    match_diff_extension?: boolean;
    scope: 'all' | 'same_source' | 'cross_source';
    include_immich_external: boolean;
  }) => request<any>('/api/duplicates/scan/start', { method: 'POST', body: JSON.stringify(payload) }),
  verifyDuplicateGroup: (group: any) =>
    request<{ ok: boolean; all_match: boolean; hashes: Record<string, string>; detail: string }>(
      '/api/duplicates/verify-group',
      { method: 'POST', body: JSON.stringify({ group_id: group.group_id, group }) }
    ),
  trashDuplicates: (payload: {
    selections: any[];
    groups?: any[];
    rescue_metadata?: boolean;
    allow_delete_all?: boolean;
  }) =>
    request<{
      ok: boolean;
      job_id: string;
      trashed_count: number;
      rescued_count: number;
      freed_bytes: number;
      trashed_uids: string[];
      errors: any[];
    }>('/api/duplicates/trash', { method: 'POST', body: JSON.stringify(payload) }),
  cancelScan: (mode: 'internal' | 'external' | 'duplicates') =>
    request<any>(`/api/scan/cancel/${mode}`, { method: 'POST' }),
  scanInternal: (params: Record<string, string | number>) => {
    const qs = new URLSearchParams(Object.entries(params).map(([k, v]) => [k, String(v)])).toString();
    return request<any>(`/api/internal/scan?${qs}`);
  },
  listInternalTrash: (instanceId = 'all', userId = 'all') =>
    request<{ items: any[]; count: number; total_bytes: number; errors: any[] }>(
      `/api/internal/trash?instance_id=${encodeURIComponent(instanceId)}&user_id=${encodeURIComponent(userId)}`
    ),
  restoreFromTrash: (user_id: string, asset_ids: string[]) =>
    request<any>('/api/internal/restore-trash', {
      method: 'POST',
      body: JSON.stringify({ user_id, asset_ids }),
    }),
  deleteInternalTrash: (user_id: string, asset_ids: string[]) =>
    request<any>('/api/internal/trash/delete', {
      method: 'POST',
      body: JSON.stringify({ user_id, asset_ids }),
    }),
  emptyInternalTrash: (instance_id = 'all', user_id = 'all') =>
    request<any>('/api/internal/trash/empty', {
      method: 'POST',
      body: JSON.stringify({ instance_id, user_id }),
    }),
  testExternalSource: (source: ExternalSourceConfig) =>
    request<any>('/api/external/test', { method: 'POST', body: JSON.stringify(source) }),
  browseExternalLocation: (payload: {
    source_type: 'smb' | 'volume';
    source_id?: string;
    smb_host?: string;
    smb_port?: number;
    smb_username?: string;
    smb_password?: string;
    smb_share?: string;
    rel_path?: string;
    volume_path?: string;
  }) =>
    request<any>('/api/external/browse', { method: 'POST', body: JSON.stringify(payload) }),
  pickMacosFolder: () => request<{ ok: boolean; cancelled: boolean; path: string }>('/api/external/pick-folder', { method: 'POST' }),
  getExternalTree: (sourceId: string, relPath = '') =>
    request<any[]>(`/api/external/tree?source_id=${encodeURIComponent(sourceId)}&rel_path=${encodeURIComponent(relPath)}`),
  scanExternal: (params: Record<string, string | number>) => {
    const qs = new URLSearchParams(Object.entries(params).map(([k, v]) => [k, String(v)])).toString();
    return request<any>(`/api/external/scan?${qs}`);
  },
  listExternalTrash: (sourceId = 'all') =>
    request<{ source_id: string; items: any[]; count: number; total_bytes: number; errors?: any[] }>(
      `/api/external/trash?source_id=${encodeURIComponent(sourceId)}`
    ),
  restoreExternalTrash: (source_id: string, rel_paths: string[]) =>
    request<{ ok: boolean; restored: string[] }>('/api/external/trash/restore', {
      method: 'POST',
      body: JSON.stringify({ source_id, rel_paths }),
    }),
  deleteExternalTrash: (source_id: string, rel_paths: string[]) =>
    request<{ ok: boolean; deleted: number }>('/api/external/trash/delete', {
      method: 'POST',
      body: JSON.stringify({ source_id, rel_paths }),
    }),
  purgeExternalTrash: (source_id: string, older_than_days: number | null) =>
    request<{ ok: boolean; deleted_files: number; freed_bytes: number }>('/api/external/trash/purge', {
      method: 'POST',
      body: JSON.stringify({ source_id, older_than_days }),
    }),
  trashExternalDuplicates: (items: { source_id: string; rel_path: string; duplicate_output_path?: string }[]) =>
    request<{ ok: boolean; moved: any[]; moved_count: number; errors: any[] }>('/api/external/trash-duplicates', {
      method: 'POST',
      body: JSON.stringify({ items }),
    }),
  testWebhook: (webhook_url: string) =>
    request<{ ok: boolean; status_code?: number; detail: string }>('/api/notifications/test', {
      method: 'POST',
      body: JSON.stringify({ webhook_url }),
    }),
  startJob: (payload: {
    mode: 'internal' | 'external';
    items: any[];
    profile_id?: string;
    dry_run?: boolean;
    strip_live_only?: boolean;
    trigger_external_scan?: boolean;
    source_name?: string;
  }) => request<{ ok: boolean; job_id: string }>('/api/jobs/start', { method: 'POST', body: JSON.stringify(payload) }),
  pauseJob: () => request('/api/jobs/pause', { method: 'POST' }),
  resumeJob: () => request('/api/jobs/resume', { method: 'POST' }),
  stopJob: () => request('/api/jobs/stop', { method: 'POST' }),
  getHistory: (params: Record<string, string> = {}) => {
    const qs = new URLSearchParams(params).toString();
    return request<any[]>(`/api/history${qs ? `?${qs}` : ''}`);
  },
  generateSchedule: (params: Record<string, string | number | boolean>) => {
    const qs = new URLSearchParams(Object.entries(params).map(([k, v]) => [k, String(v)])).toString();
    return request<{ launchd_plist: string; cron_line: string; install_hint: string }>(`/api/schedule/generate?${qs}`);
  },
  listJobs: (limit = 30) => request<any[]>(`/api/jobs?limit=${limit}`),
  undoJob: (jobId: string) =>
    request<{ ok: boolean; job_id: string; restored_count: number; errors: string[] }>(
      `/api/jobs/${encodeURIComponent(jobId)}/undo`,
      { method: 'POST' }
    ),
  visualPreview: (payload: {
    mode: 'internal' | 'external';
    item_id: string;
    media_type: 'photo' | 'video';
    user_id?: string;
    source_id?: string;
    filename: string;
    profile_id?: string;
  }) =>
    request<any>('/api/inspector/visual-preview', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  runBenchmark: (payload: {
    mode: 'internal' | 'external';
    item_id: string;
    filename: string;
    user_id?: string;
    source_id?: string;
    profile_ids?: string[];
  }) =>
    request<any>('/api/inspector/benchmark', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  getInterruptedJobs: () => request<any[]>('/api/jobs/interrupted'),
  resumeInterruptedJob: (jobId: string) =>
    request<{ ok: boolean; job_id: string; resumed_from: string }>(
      `/api/jobs/${encodeURIComponent(jobId)}/resume`,
      { method: 'POST' }
    ),
  downloadBackup: async () => {
    const res = await fetch('/api/system/backup', { method: 'POST', credentials: 'include' });
    if (!res.ok) throw new Error(`Backup failed (${res.status})`);
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'immichslim_backup.zip';
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  },
};

export function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let val = bytes;
  let idx = 0;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  return `${val.toFixed(idx === 0 ? 0 : 2)} ${units[idx]}`;
}
