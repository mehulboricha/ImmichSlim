import React, { useCallback, useEffect, useState } from 'react';
import { api, setUnauthorizedHandler } from './api/client';
import { DashboardTab } from './components/DashboardTab';
import { ExternalLibraryTab } from './components/ExternalLibraryTab';
import { HistoryTab } from './components/HistoryTab';
import { InternalLibraryTab } from './components/InternalLibraryTab';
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
  TabId,
  TempStats,
} from './types';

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
  'external',
  'studio',
  'inspector',
  'settings',
  'history',
];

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
      const [cfgRes, preRes, dashRes, histRes, loadRes, jobsRes] = await Promise.all([
        api.getConfig(),
        api.getPreflight(),
        api.getDashboardStats(),
        api.getHistory({ limit: '300' }),
        api.getLoadStatus(),
        api.listJobs(25),
      ]);
      setConfig(cfgRes.config);
      setProfiles(cfgRes.profiles);
      setPreflight(preRes);
      setStats(dashRes);
      setHistory(histRes);
      setJobs(jobsRes || []);
      setLoadSamples(loadRes.samples || []);
      setPipeline((p) => ({
        ...p,
        temp: dashRes.temp || DEFAULT_TEMP,
        load: loadRes.reading || DEFAULT_LOAD,
      }));
    } catch {
      // Backend still starting
    }
  }, [authStatus?.authenticated]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  // Real-time WebSocket stream (only when authenticated)
  useEffect(() => {
    if (!authStatus?.authenticated) return;
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(`${proto}//${window.location.host}/ws/events`);
    ws.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg.type === 'state') {
          setPipeline(msg.data);
          if (!msg.data.running && msg.data.processed > 0) {
            api.getDashboardStats().then(setStats).catch(() => {});
            api.getHistory({ limit: '300' }).then(setHistory).catch(() => {});
          }
        } else if (msg.type === 'log') {
          setLogs((prev) => [...prev.slice(-300), msg.data]);
        }
      } catch {
        // ignore parse errors
      }
    };
    return () => ws.close();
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

  const activeProfile =
    profiles.find((p) => p.id === config.app.active_profile_id) || profiles[0];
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
        load={pipeline.load || DEFAULT_LOAD}
        loadThreshold={primaryLoadGuard.max_load_threshold}
        loadGuardEnabled={primaryLoadGuard.enabled}
        instanceLoads={pipeline.instance_loads}
        activeProfile={activeProfile}
        defaultEncoder={preflight?.default_video_encoder || 'hevc_videotoolbox'}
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
        />

        <main className="flex-1 p-5 md:p-7 overflow-y-auto max-w-[1600px] w-full mx-auto">
          {/* Mobile Tab Bar */}
          <div className="flex lg:hidden gap-1.5 overflow-x-auto pb-3 mb-4 border-b border-slate-800">
            {TAB_ORDER.map((t) => (
              <button
                key={t}
                onClick={() => setActiveTab(t)}
                className={`px-3 py-1.5 rounded-lg text-xs font-medium capitalize whitespace-nowrap ${
                  activeTab === t ? 'bg-indigo-600 text-white' : 'bg-slate-900 text-slate-400'
                }`}
              >
                {t}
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
              globalAgeDays={config.performance.global_age_days}
              dryRun={config.app.dry_run}
              onStartJob={(opts) => handleStartJob('internal', opts)}
              onRequireLiveConfirm={(cb) => setLiveConfirmAction(() => cb)}
              onVisualCompare={(item, profileId) => {
                setVisualTarget({ item, profileId });
                setActiveTab('inspector');
              }}
            />
          )}

          {activeTab === 'external' && (
            <ExternalLibraryTab
              sources={config.external_sources}
              instances={config.immich_instances || []}
              profiles={profiles}
              activeProfileId={config.app.active_profile_id}
              globalAgeDays={config.performance.global_age_days}
              dryRun={config.app.dry_run}
              onToggleExclusion={async (sourceId, folderName) => {
                const updatedSources = config.external_sources.map((s) => {
                  if (s.id !== sourceId) return s;
                  const exists = s.exclusions.includes(folderName);
                  return {
                    ...s,
                    exclusions: exists
                      ? s.exclusions.filter((x) => x !== folderName)
                      : [...s.exclusions, folderName],
                  };
                });
                const saved = await api.saveConfig({ ...config, external_sources: updatedSources });
                setConfig(saved.config);
              }}
              onStartJob={(opts) => handleStartJob('external', opts)}
              onRequireLiveConfirm={(cb) => setLiveConfirmAction(() => cb)}
              onVisualCompare={(item, profileId) => {
                setVisualTarget({ item, profileId });
                setActiveTab('inspector');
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
                  .map((f) => ({
                    id: f.original_id || f.original_path,
                    mode: firstMode,
                    user_id: allUsers.find((u) => u.name === f.user_or_share)?.id,
                    user_name: f.user_or_share,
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
                  }));
                await handleStartJob(firstMode, {
                  items: retryItems,
                  profileId: config.app.active_profile_id,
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
