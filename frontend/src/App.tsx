import React, { useCallback, useEffect, useState } from 'react';
import { api, setUnauthorizedHandler } from './api/client';
import { DashboardTab } from './components/DashboardTab';
import { DuplicateFinderTab } from './components/DuplicateFinderTab';
import { ExternalLibraryTab } from './components/ExternalLibraryTab';
import { ExternalTrashTab } from './components/ExternalTrashTab';
import { HistoryTab } from './components/HistoryTab';
import { InternalLibraryTab } from './components/InternalLibraryTab';
import { InternalTrashTab } from './components/InternalTrashTab';
import { LiveStripConfirmModal } from './components/LiveStripConfirmModal';
import { LoginScreen } from './components/LoginScreen';
import { MetadataInspectorTab } from './components/MetadataInspectorTab';
import { ProcessingStudioTab } from './components/ProcessingStudioTab';
import { SettingsTab } from './components/SettingsTab';
import { Sidebar } from './components/Sidebar';
import { TopBar } from './components/TopBar';
import type {
  AuthStatus,
  CandidateItem,
  ConversionProfile,
  HistoryRecord,
  LoadReading,
  PipelineState,
  RootConfig,
  ScanState,
  TabId,
  TempStats,
} from './types';

const makeDefaultScanState = (mode: 'internal' | 'external' | 'duplicates'): ScanState => ({
  mode,
  status: 'idle',
  running: false,
  scan_id: '',
  started_at: '',
  finished_at: '',
  params: {},
  total_targets: 0,
  completed_targets: 0,
  current_target: '',
  message: '',
  candidates: [],
  count: 0,
  total_bytes: 0,
  live_mov_reclaimable_bytes: 0,
  live_verified_count: 0,
  live_warning_count: 0,
  errors: [],
});

const DEFAULT_LOAD: LoadReading = {
  load_1m: null,
  load_5m: null,
  load_15m: null,
  status: 'unknown',
  paused: false,
  method: 'http',
  error: '',
  checked_at: '',
};

const DEFAULT_TEMP: TempStats = {
  temp_dir: './.temp',
  bytes_used: 0,
  human_size: '0 B',
  file_count: 0,
  dir_count: 0,
};

const DEFAULT_PIPELINE: PipelineState = {
  running: false,
  paused_by_user: false,
  paused_by_load: false,
  job_id: '',
  mode: '',
  profile_id: 'immichslim_default',
  dry_run: true,
  total: 0,
  processed: 0,
  succeeded: 0,
  skipped: 0,
  failed: 0,
  bytes_saved: 0,
  workers: [],
};

const TAB_ORDER: TabId[] = [
  'dashboard',
  'internal',
  'internal_trash',
  'external',
  'external_trash',
  'duplicates',
  'studio',
  'inspector',
  'settings',
  'history',
];

const TAB_LABELS: Record<TabId, string> = {
  dashboard: 'Dashboard',
  internal: 'Internal Library',
  internal_trash: 'Internal Trash',
  external: 'External Library',
  external_trash: 'External Trash',
  duplicates: 'Duplicates',
  studio: 'Processing Studio',
  inspector: 'Inspector',
  settings: 'Settings',
  history: 'History',
};

const SETTINGS_SUBTABS = [
  'profiles',
  'performance',
  'instances',
  'external',
  'notifications',
  'auth',
] as const;

function parseRoute(pathname: string): { tab: TabId; subTab: string } {
  const parts = pathname.replace(/^\/+|\/+$/g, '').split('/').filter(Boolean);
  if (parts[0] === 'internal' && parts[1] === 'trash') {
    return { tab: 'internal_trash', subTab: 'profiles' };
  }
  if (parts[0] === 'external' && parts[1] === 'trash') {
    return { tab: 'external_trash', subTab: 'profiles' };
  }
  const first = parts[0] as TabId | undefined;
  const tab: TabId = first && TAB_ORDER.includes(first) ? first : 'dashboard';
  const rawSub = parts[1];
  const sub = rawSub === 'users' || rawSub === 'load_guard' ? 'instances' : rawSub;
  const subTab =
    tab === 'settings' && sub && (SETTINGS_SUBTABS as readonly string[]).includes(sub)
      ? sub
      : 'profiles';
  return { tab, subTab };
}

function buildRoutePath(tab: TabId, subTab: string): string {
  if (tab === 'settings') {
    return `/settings/${subTab || 'profiles'}`;
  }
  if (tab === 'internal_trash') {
    return '/internal/trash';
  }
  if (tab === 'external_trash') {
    return '/external/trash';
  }
  return `/${tab}`;
}

export default function App() {
  const initialRoute = parseRoute(window.location.pathname);
  const [authStatus, setAuthStatus] = useState<AuthStatus | null>(null);
  const [activeTab, setActiveTabState] = useState<TabId>(initialRoute.tab);
  const [settingsSubTab, setSettingsSubTabState] = useState<any>(initialRoute.subTab);

  const navigate = useCallback(
    (tab: TabId, subTab?: string) => {
      const nextSub = subTab ?? settingsSubTab;
      setActiveTabState(tab);
      if (subTab !== undefined) {
        setSettingsSubTabState(subTab);
      }
      const nextPath = buildRoutePath(tab, nextSub);
      if (window.location.pathname !== nextPath) {
        window.history.pushState(null, '', nextPath);
      }
    },
    [settingsSubTab]
  );

  const setActiveTab = useCallback(
    (tab: TabId) => navigate(tab),
    [navigate]
  );

  const setSettingsSubTab = useCallback(
    (subTab: string) => {
      setSettingsSubTabState(subTab);
      const nextPath = buildRoutePath('settings', subTab);
      if (window.location.pathname !== nextPath) {
        window.history.pushState(null, '', nextPath);
      }
    },
    []
  );

  useEffect(() => {
    const onPopState = () => {
      const parsed = parseRoute(window.location.pathname);
      setActiveTabState(parsed.tab);
      setSettingsSubTabState(parsed.subTab);
    };
    window.addEventListener('popstate', onPopState);
    if (window.location.pathname === '/' || window.location.pathname === '') {
      window.history.replaceState(null, '', buildRoutePath(initialRoute.tab, initialRoute.subTab));
    }
    return () => window.removeEventListener('popstate', onPopState);
  }, []);
  const [config, setConfig] = useState<RootConfig | null>(null);
  const [profiles, setProfiles] = useState<ConversionProfile[]>([]);
  const [preflight, setPreflight] = useState<any>(null);
  const [stats, setStats] = useState<any>(null);
  const [history, setHistory] = useState<HistoryRecord[]>([]);
  const [pipeline, setPipeline] = useState<PipelineState>(DEFAULT_PIPELINE);
  const [logs, setLogs] = useState<{ ts: string; level: string; message: string }[]>([]);
  const [loadSamples, setLoadSamples] = useState<any[]>([]);
  const [jobs, setJobs] = useState<any[]>([]);
  const [scanStates, setScanStates] = useState<{
    internal: ScanState;
    external: ScanState;
    duplicates: ScanState;
  }>({
    internal: makeDefaultScanState('internal'),
    external: makeDefaultScanState('external'),
    duplicates: makeDefaultScanState('duplicates'),
  });
  const [internalInstance, setInternalInstance] = useState('all');
  const [internalUser, setInternalUser] = useState('all');
  const [internalMediaFilter, setInternalMediaFilter] = useState('all');
  const [internalIncludeSkipped, setInternalIncludeSkipped] = useState(false);
  const [internalSelectedIds, setInternalSelectedIds] = useState<Set<string>>(new Set());

  const [externalSourceId, setExternalSourceId] = useState('all');
  const [externalMediaFilter, setExternalMediaFilter] = useState('all');
  const [externalIncludeSkipped, setExternalIncludeSkipped] = useState(false);
  const [externalSelectedIds, setExternalSelectedIds] = useState<Set<string>>(new Set());

  const [visualTarget, setVisualTarget] = useState<{ item: CandidateItem; profileId: string } | null>(null);
  const [liveConfirmAction, setLiveConfirmAction] = useState<(() => void) | null>(null);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setAuthStatus((prev) => (prev ? { ...prev, authenticated: false } : prev));
    });
    api
      .getAuthStatus()
      .then(setAuthStatus)
      .catch(() => setAuthStatus({ auth_enabled: true, authenticated: false, username: '', is_default_password: false }));
  }, []);

  const loadAll = useCallback(async () => {
    if (!authStatus?.authenticated) return;
    try {
      const [cfgRes, preRes, dashRes, histRes, loadRes, jobsRes, scanRes] = await Promise.all([
        api.getConfig(),
        api.getPreflight(),
        api.getDashboardStats(),
        api.getHistory({ limit: '300' }),
        api.getLoadStatus(),
        api.listJobs(25),
        api.getScanStatus(),
      ]);
      setConfig(cfgRes.config);
      setProfiles(cfgRes.profiles);
      setPreflight(preRes);
      setStats(dashRes);
      setHistory(histRes);
      setJobs(jobsRes || []);
      setLoadSamples(loadRes.samples || []);
      if (scanRes?.internal && scanRes?.external) {
        setScanStates((prev) => ({
          ...prev,
          internal: scanRes.internal,
          external: scanRes.external,
          duplicates: scanRes.duplicates || prev.duplicates,
        }));
      }
      setPipeline((p) => ({
        ...p,
        temp: dashRes.temp || DEFAULT_TEMP,
        load: loadRes.reading || DEFAULT_LOAD,
        mac_load: loadRes.mac_load || p.mac_load,
        instance_loads: loadRes.instances || p.instance_loads,
      }));
    } catch {
      // Backend still starting
    }
  }, [authStatus?.authenticated]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  // Real-time WebSocket stream with automatic exponential-backoff reconnect
  useEffect(() => {
    if (!authStatus?.authenticated) return;
    let cancelled = false;
    let ws: WebSocket | null = null;
    let retryTimer: number | undefined;
    let attempt = 0;

    const connect = () => {
      if (cancelled) return;
      const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      ws = new WebSocket(`${proto}//${window.location.host}/ws/events`);
      ws.onopen = () => {
        attempt = 0;
      };
      ws.onmessage = (evt) => {
        try {
          const msg = JSON.parse(evt.data);
          if (msg.type === 'state') {
            setPipeline(msg.data);
            if (!msg.data.running && msg.data.processed > 0) {
              api.getDashboardStats().then(setStats).catch(() => {});
              api.getHistory({ limit: '300' }).then(setHistory).catch(() => {});
            }
          } else if (msg.type === 'scan_state') {
            if (msg.data?.internal && msg.data?.external) {
              setScanStates((prev) => ({
                ...prev,
                internal: msg.data.internal,
                external: msg.data.external,
                duplicates: msg.data.duplicates || prev.duplicates,
              }));
            }
          } else if (msg.type === 'log') {
            setLogs((prev) => [...prev.slice(-300), msg.data]);
          }
        } catch {
          // ignore parse errors
        }
      };
      ws.onclose = () => {
        if (cancelled) return;
        const delayMs = Math.min(15000, 1000 * Math.pow(2, attempt));
        attempt += 1;
        retryTimer = window.setTimeout(connect, delayMs);
      };
    };

    connect();
    return () => {
      cancelled = true;
      if (retryTimer !== undefined) window.clearTimeout(retryTimer);
      ws?.close();
    };
  }, [authStatus?.authenticated]);

  // Keyboard shortcuts 1-7
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      const idx = Number(e.key) - 1;
      if (idx >= 0 && idx < TAB_ORDER.length) {
        setActiveTab(TAB_ORDER[idx]);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [setActiveTab]);

  if (!authStatus) {
    return (
      <div className="min-h-screen bg-obsidian flex items-center justify-center text-slate-400 text-sm">
        Connecting to ImmichSlim backend...
      </div>
    );
  }

  if (authStatus.auth_enabled && !authStatus.authenticated) {
    return (
      <LoginScreen
        onSuccess={({ username, is_default_password }) =>
          setAuthStatus({
            auth_enabled: true,
            authenticated: true,
            username,
            is_default_password,
          })
        }
      />
    );
  }

  if (!config) {
    return (
      <div className="min-h-screen bg-obsidian flex items-center justify-center text-slate-400 text-sm">
        Loading configuration...
      </div>
    );
  }

  const allUsers = (config.immich_instances || []).flatMap((inst) =>
    (inst.users || []).map((u) => ({
      ...u,
      server_url: inst.server_url,
      instance_id: inst.id,
      instance_name: inst.name,
    }))
  );
  const primaryInst =
    config.immich_instances?.find((i) => i.enabled && i.load_guard.enabled) ||
    config.immich_instances?.find((i) => i.enabled) ||
    config.immich_instances?.[0];
  const primaryLoadGuard = primaryInst ? primaryInst.load_guard : config.load_guard;

  const handleToggleDryRun = async () => {
    const next = { ...config, app: { ...config.app, dry_run: !config.app.dry_run } };
    const saved = await api.saveConfig(next);
    setConfig(saved.config);
  };

  const handleStartJob = async (
    mode: 'internal' | 'external',
    opts: {
      items: CandidateItem[];
      profileId: string;
      dryRun: boolean;
      stripLiveOnly: boolean;
      triggerExternalScan?: boolean;
      sourceName?: string;
    }
  ) => {
    await api.startJob({
      mode,
      items: opts.items,
      profile_id: opts.profileId,
      dry_run: opts.dryRun,
      strip_live_only: opts.stripLiveOnly,
      trigger_external_scan: opts.triggerExternalScan,
      source_name: opts.sourceName,
    });
    setActiveTab('studio');
  };

  return (
    <div className="min-h-screen flex flex-col bg-obsidian text-slate-100">
      <TopBar
        macLoad={pipeline.mac_load}
        tempStats={pipeline.temp || stats?.temp || DEFAULT_TEMP}
        dryRun={config.app.dry_run}
        pausedByLoad={pipeline.paused_by_load}
        authEnabled={authStatus.auth_enabled}
        username={authStatus.username || config.auth?.username || 'ImmichSlim'}
        onToggleDryRun={handleToggleDryRun}
        onGoTempSettings={() => navigate('settings', 'performance')}
        onLogout={async () => {
          await api.logout().catch(() => {});
          setAuthStatus((prev) => (prev ? { ...prev, authenticated: false } : prev));
        }}
      />

      {authStatus.auth_enabled && authStatus.is_default_password && (
        <div className="bg-amber-500/15 border-b border-amber-500/30 px-5 py-2 flex flex-wrap items-center justify-between gap-2 text-xs text-amber-200">
          <span>
            You are signed in with the default password (<code>ImmichSlim</code>). Change it in Account &amp; Security for better protection.
          </span>
          <button
            onClick={() => navigate('settings', 'auth')}
            className="px-2.5 py-1 rounded-lg bg-amber-500/20 hover:bg-amber-500/30 text-amber-100 font-semibold"
          >
            Change Password
          </button>
        </div>
      )}

      <div className="flex flex-1">
        <Sidebar
          activeTab={activeTab}
          onSelect={setActiveTab}
          pipelineRunning={pipeline.running}
          internalScanRunning={scanStates.internal.running}
          externalScanRunning={scanStates.external.running}
          duplicateScanRunning={scanStates.duplicates.running}
        />

        <main className="flex-1 p-5 md:p-7 overflow-y-auto max-w-[1600px] w-full mx-auto">
          {/* Mobile Tab Bar */}
          <div className="flex lg:hidden gap-1.5 overflow-x-auto pb-3 mb-4 border-b border-slate-800">
            {TAB_ORDER.map((t) => (
              <button
                key={t}
                onClick={() => setActiveTab(t)}
                className={`px-3 py-1.5 rounded-lg text-xs font-medium whitespace-nowrap ${
                  activeTab === t ? 'bg-indigo-600 text-white' : 'bg-slate-900 text-slate-400'
                }`}
              >
                {TAB_LABELS[t]}
              </button>
            ))}
          </div>

          {activeTab === 'dashboard' && (
            <DashboardTab stats={stats} preflight={preflight} onRefresh={loadAll} />
          )}

          {activeTab === 'internal' && (
            <InternalLibraryTab
              instances={config.immich_instances || []}
              profiles={profiles}
              activeProfileId={config.app.active_profile_id}
              dryRun={config.app.dry_run}
              scanState={scanStates.internal}
              instanceLoads={pipeline.instance_loads}
              selectedInstance={internalInstance}
              onSelectInstance={setInternalInstance}
              selectedUser={internalUser}
              onSelectUser={setInternalUser}
              mediaFilter={internalMediaFilter}
              onSelectMediaFilter={setInternalMediaFilter}
              includePreviouslySkipped={internalIncludeSkipped}
              onToggleIncludePreviouslySkipped={setInternalIncludeSkipped}
              selectedIds={internalSelectedIds}
              onChangeSelectedIds={setInternalSelectedIds}
              onStartScan={async () => {
                setInternalSelectedIds(new Set());
                const res = await api.startInternalScan({
                  instance_id: internalInstance,
                  user_id: internalUser,
                  media_filter: internalMediaFilter,
                  profile_id: '__instance__',
                  include_previously_skipped: internalIncludeSkipped,
                });
                if (res?.scan) {
                  setScanStates((prev) => ({ ...prev, internal: res.scan }));
                }
              }}
              onCancelScan={async () => {
                const res = await api.cancelScan('internal');
                if (res?.scans) setScanStates(res.scans);
              }}
              onStartJob={(opts) => handleStartJob('internal', opts)}
              onRequireLiveConfirm={(cb) => setLiveConfirmAction(() => cb)}
              onVisualCompare={(item, profileId) => {
                setVisualTarget({ item, profileId });
                setActiveTab('inspector');
              }}
            />
          )}

          {activeTab === 'internal_trash' && (
            <InternalTrashTab instances={config.immich_instances || []} />
          )}

          {activeTab === 'external' && (
            <ExternalLibraryTab
              sources={config.external_sources}
              instances={config.immich_instances || []}
              profiles={profiles}
              activeProfileId={config.app.active_profile_id}
              dryRun={config.app.dry_run}
              scanState={scanStates.external}
              instanceLoads={pipeline.instance_loads}
              selectedSourceId={externalSourceId}
              onSelectSourceId={setExternalSourceId}
              mediaFilter={externalMediaFilter}
              onSelectMediaFilter={setExternalMediaFilter}
              includePreviouslySkipped={externalIncludeSkipped}
              onToggleIncludePreviouslySkipped={setExternalIncludeSkipped}
              selectedIds={externalSelectedIds}
              onChangeSelectedIds={setExternalSelectedIds}
              onStartScan={async () => {
                setExternalSelectedIds(new Set());
                const res = await api.startExternalScan({
                  source_id: externalSourceId || 'all',
                  media_filter: externalMediaFilter,
                  profile_id: '__instance__',
                  include_previously_skipped: externalIncludeSkipped,
                });
                if (res?.scan) {
                  setScanStates((prev) => ({ ...prev, external: res.scan }));
                }
              }}
              onCancelScan={async () => {
                const res = await api.cancelScan('external');
                if (res?.scans) setScanStates(res.scans);
              }}
              onStartJob={(opts) => handleStartJob('external', opts)}
              onRequireLiveConfirm={(cb) => setLiveConfirmAction(() => cb)}
              onVisualCompare={(item, profileId) => {
                setVisualTarget({ item, profileId });
                setActiveTab('inspector');
              }}
            />
          )}

          {activeTab === 'external_trash' && (
            <ExternalTrashTab
              sources={config.external_sources}
              instances={config.immich_instances || []}
            />
          )}

          {activeTab === 'duplicates' && (
            <DuplicateFinderTab
              instances={config.immich_instances || []}
              externalSources={config.external_sources}
              scanState={scanStates.duplicates}
              onStartScan={async (opts) => {
                const res = await api.startDuplicateScan(opts);
                if (res?.scan) {
                  setScanStates((prev) => ({ ...prev, duplicates: res.scan }));
                }
              }}
              onCancelScan={async () => {
                const res = await api.cancelScan('duplicates');
                if (res?.scans) setScanStates((prev) => ({ ...prev, ...res.scans }));
              }}
              onTrashComplete={() => {
                api.getDashboardStats().then(setStats).catch(() => {});
                api.getHistory({ limit: '300' }).then(setHistory).catch(() => {});
              }}
            />
          )}

          {activeTab === 'studio' && (
            <ProcessingStudioTab
              pipeline={pipeline}
              logs={logs}
              loadSamples={loadSamples}
              loadThreshold={primaryLoadGuard.max_load_threshold}
            />
          )}

          {activeTab === 'inspector' && (
            <MetadataInspectorTab history={history} visualTarget={visualTarget} />
          )}

          {activeTab === 'settings' && (
            <SettingsTab
              config={config}
              profiles={profiles}
              tempStats={pipeline.temp || stats?.temp || DEFAULT_TEMP}
              initialSubTab={settingsSubTab}
              onSubTabChange={(st) => setSettingsSubTab(st)}
              onSaveConfig={async (cfg) => {
                const res = await api.saveConfig(cfg);
                setConfig(res.config);
                setProfiles(res.profiles);
              }}
              onProfilesChanged={loadAll}
              onCleanTemp={async () => {
                await api.cleanTemp();
                await loadAll();
              }}
              onRequireLiveConfirm={(cb) => setLiveConfirmAction(() => cb)}
              onAuthChanged={({ username, is_default_password }) =>
                setAuthStatus((prev) =>
                  prev ? { ...prev, username, is_default_password } : prev
                )
              }
            />
          )}

          {activeTab === 'history' && (
            <HistoryTab
              history={history}
              jobs={jobs}
              users={allUsers}
              onRefresh={loadAll}
              onRetryFailed={async (failed) => {
                if (failed.length === 0) return;
                const firstMode = failed[0].mode === 'external' ? 'external' : 'internal';
                const retryItems: CandidateItem[] = failed
                  .filter((f) => f.mode === firstMode)
                  .map((f) => {
                    const matchedUser = allUsers.find((u) => u.name === f.user_or_share);
                    return {
                      id: f.original_id || f.original_path,
                      mode: firstMode,
                      user_id: matchedUser?.id,
                      user_name: f.user_or_share,
                      instance_id: matchedUser?.instance_id,
                      source_id: config.external_sources.find((s) => s.name === f.user_or_share)?.id,
                      source_name: f.user_or_share,
                      filename: f.original_path.split('/').pop() || f.original_path,
                      original_path: f.original_path,
                      media_type: f.action_type === 'video_convert' ? 'video' : 'photo',
                      age_days: 999,
                      size_bytes: f.original_size,
                      is_live_photo: f.action_type === 'live_photo_strip',
                      eligible_live_strip: f.action_type === 'live_photo_strip',
                      eligible_convert: f.action_type !== 'live_photo_strip',
                    };
                  });
                await handleStartJob(firstMode, {
                  items: retryItems,
                  profileId: '__instance__',
                  dryRun: config.app.dry_run,
                  stripLiveOnly: false,
                });
              }}
            />
          )}
        </main>
      </div>

      <LiveStripConfirmModal
        open={Boolean(liveConfirmAction)}
        onCancel={() => setLiveConfirmAction(null)}
        onConfirm={() => {
          const fn = liveConfirmAction;
          setLiveConfirmAction(null);
          fn?.();
        }}
      />
    </div>
  );
}
