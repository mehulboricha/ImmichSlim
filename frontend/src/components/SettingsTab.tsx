import React, { useEffect, useState } from 'react';
import {
  Activity,
  Bell,
  CalendarClock,
  Cpu,
  FolderKanban,
  HardDrive,
  Lock,
  Plus,
  Save,
  Server,
  Sliders,
  Trash2,
  Users,
} from 'lucide-react';
import { api } from '../api/client';
import { ProfileOptionsEditor } from './ProfileOptionsEditor';
import type {
  ConversionProfile,
  ExternalSourceConfig,
  ImmichInstanceConfig,
  ImmichUserConfig,
  LoadGuardConfig,
  RootConfig,
  TempStats,
} from '../types';

type SubTab =
  | 'profiles'
  | 'performance'
  | 'instances'
  | 'external'
  | 'notifications'
  | 'auth';

interface SettingsTabProps {
  config: RootConfig;
  profiles: ConversionProfile[];
  tempStats: TempStats;
  initialSubTab?: SubTab;
  onSaveConfig: (cfg: RootConfig) => Promise<void>;
  onProfilesChanged: () => Promise<void>;
  onCleanTemp: () => Promise<void>;
  onRequireLiveConfirm: (cb: () => void) => void;
  onAuthChanged?: (status: { username: string; is_default_password: boolean }) => void;
  onSubTabChange?: (subTab: SubTab) => void;
}

interface LoadGuardEditorProps {
  title: string;
  lg: LoadGuardConfig;
  adminUser?: ImmichUserConfig;
  showImmichJobsOption?: boolean;
  onChange: (next: LoadGuardConfig) => void;
  onTest: () => Promise<void>;
}

const DEFAULT_LOAD_GUARD = (): LoadGuardConfig => ({
  enabled: true,
  method: 'http',
  http_url: 'http://YOUR_SERVER_IP:9095/load',
  ssh_host: '',
  ssh_port: 22,
  ssh_user: '',
  ssh_key_path: '~/.ssh/id_ed25519',
  ssh_password: '',
  max_load_threshold: 8.0,
  poll_interval_sec: 10,
  check_immich_jobs: false,
  max_immich_queued_jobs: 50,
});

const LoadGuardEditor: React.FC<LoadGuardEditorProps> = ({
  title,
  lg,
  adminUser,
  showImmichJobsOption = true,
  onChange,
  onTest,
}) => (
  <div className="rounded-xl bg-slate-900/60 border border-slate-800 p-4 space-y-3 text-xs">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div className="flex items-center gap-2">
        <Activity className="w-4 h-4 text-emerald-400" />
        <h4 className="font-semibold text-slate-200">{title}</h4>
      </div>
      <label className="flex items-center gap-2 text-slate-200 cursor-pointer">
        <input
          type="checkbox"
          checked={lg.enabled}
          onChange={(e) => onChange({ ...lg, enabled: e.target.checked })}
        />
        Enable Load Guard
      </label>
    </div>

    <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
      <div>
        <label className="text-slate-400 block mb-1">Polling Method</label>
        <select
          value={lg.method}
          onChange={(e) => onChange({ ...lg, method: e.target.value as 'http' | 'ssh' })}
          className="input-field"
        >
          <option value="http">HTTP Endpoint (/load)</option>
          <option value="ssh">SSH (/proc/loadavg)</option>
        </select>
      </div>
      <div>
        <label className="text-slate-400 block mb-1">Max 1m Load Threshold</label>
        <input
          type="number"
          step="0.5"
          value={lg.max_load_threshold}
          onChange={(e) => onChange({ ...lg, max_load_threshold: Number(e.target.value) })}
          className="input-field"
        />
      </div>
      <div>
        <label className="text-slate-400 block mb-1">Poll Interval (Seconds)</label>
        <input
          type="number"
          min={2}
          value={lg.poll_interval_sec}
          onChange={(e) => onChange({ ...lg, poll_interval_sec: Number(e.target.value) })}
          className="input-field"
        />
      </div>
    </div>

    {lg.method === 'http' ? (
      <div>
        <label className="text-slate-400 block mb-1">HTTP Endpoint URL</label>
        <input
          type="text"
          value={lg.http_url}
          onChange={(e) => onChange({ ...lg, http_url: e.target.value })}
          placeholder="http://YOUR_SERVER_IP:9095/load"
          className="input-field"
        />
      </div>
    ) : (
      <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
        <input
          type="text"
          placeholder="SSH Host / IP"
          value={lg.ssh_host}
          onChange={(e) => onChange({ ...lg, ssh_host: e.target.value })}
          className="input-field"
        />
        <input
          type="text"
          placeholder="SSH User"
          value={lg.ssh_user}
          onChange={(e) => onChange({ ...lg, ssh_user: e.target.value })}
          className="input-field"
        />
        <input
          type="text"
          placeholder="SSH Key Path (~/.ssh/id_ed25519)"
          value={lg.ssh_key_path}
          onChange={(e) => onChange({ ...lg, ssh_key_path: e.target.value })}
          className="input-field"
        />
        <input
          type="password"
          placeholder="SSH Password (optional)"
          value={lg.ssh_password}
          onChange={(e) => onChange({ ...lg, ssh_password: e.target.value })}
          className="input-field"
        />
      </div>
    )}

    {showImmichJobsOption && (
      <div className="flex flex-wrap items-center gap-3 pt-2 border-t border-slate-800/80">
        <label className="flex items-center gap-2 text-slate-200 cursor-pointer">
          <input
            type="checkbox"
            checked={lg.check_immich_jobs}
            onChange={(e) => onChange({ ...lg, check_immich_jobs: e.target.checked })}
          />
          Also monitor Immich Server Job Queue (<code>/api/jobs</code>)
        </label>
        {lg.check_immich_jobs && (
          <>
            <span className="text-slate-400">Max queued jobs:</span>
            <input
              type="number"
              min={1}
              value={lg.max_immich_queued_jobs}
              onChange={(e) => onChange({ ...lg, max_immich_queued_jobs: Number(e.target.value) })}
              className="input-field w-24"
            />
            <span
              className={`px-2.5 py-1 rounded-lg text-[11px] ${
                adminUser
                  ? 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30'
                  : 'bg-amber-500/15 text-amber-300 border border-amber-500/30'
              }`}
            >
              {adminUser
                ? `Using Instance Admin User: ${adminUser.name}`
                : 'Add an enabled Admin user above to poll /api/jobs'}
            </span>
          </>
        )}
      </div>
    )}

    <div>
      <button onClick={onTest} className="btn-secondary">
        Test Load Guard Probe
      </button>
    </div>
  </div>
);

interface ExternalSourceCardProps {
  source: ExternalSourceConfig;
  instances: ImmichInstanceConfig[];
  hideInstanceSelector?: boolean;
  onChange: (next: ExternalSourceConfig) => void;
  onTest: () => Promise<void>;
  onDelete: () => void;
}

const ExternalSourceCard: React.FC<ExternalSourceCardProps> = ({
  source: s,
  instances,
  hideInstanceSelector = false,
  onChange,
  onTest,
  onDelete,
}) => (
  <div className="rounded-xl bg-slate-900/50 border border-slate-800 p-4 space-y-3 text-xs">
    <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
      <div>
        <label className="text-slate-400 block mb-1">Source Name</label>
        <input
          type="text"
          value={s.name}
          onChange={(e) => onChange({ ...s, name: e.target.value })}
          className="input-field"
        />
      </div>
      <div>
        <label className="text-slate-400 block mb-1">Connection Type</label>
        <select
          value={s.source_type}
          onChange={(e) => onChange({ ...s, source_type: e.target.value as 'volume' | 'smb' })}
          className="input-field"
        >
          <option value="volume">Mounted Volume (/Volumes/...)</option>
          <option value="smb">Direct Samba (SMB)</option>
        </select>
      </div>
      <div>
        <label className="text-slate-400 block mb-1">Original Handling</label>
        <select
          value={s.trash_mode}
          onChange={(e) =>
            onChange({ ...s, trash_mode: e.target.value as 'mirror_trash' | 'direct_delete' })
          }
          className="input-field"
        >
          <option value="mirror_trash">Move to _ImmichSlim_Trash (Safe Default)</option>
          <option value="direct_delete">Direct Delete After Verification</option>
        </select>
      </div>
      <div className="flex items-end justify-between gap-2">
        <label className="flex items-center gap-1.5 text-slate-300 cursor-pointer pb-2">
          <input
            type="checkbox"
            checked={s.enabled}
            onChange={(e) => onChange({ ...s, enabled: e.target.checked })}
          />
          On
        </label>
        <div className="flex items-center gap-2">
          <button onClick={onTest} className="btn-secondary">
            Test &amp; Browse
          </button>
          <button onClick={onDelete} className="p-2 rounded-xl bg-rose-500/10 text-rose-300 hover:bg-rose-500/20">
            <Trash2 className="w-4 h-4" />
          </button>
        </div>
      </div>
    </div>

    {s.source_type === 'volume' ? (
      <input
        type="text"
        placeholder="/Volumes/Photos"
        value={s.volume_path}
        onChange={(e) => onChange({ ...s, volume_path: e.target.value })}
        className="input-field"
      />
    ) : (
      <div className="grid grid-cols-2 md:grid-cols-5 gap-2">
        <input
          placeholder="SMB Host"
          value={s.smb_host}
          onChange={(e) => onChange({ ...s, smb_host: e.target.value })}
          className="input-field"
        />
        <input
          placeholder="Share Name"
          value={s.smb_share}
          onChange={(e) => onChange({ ...s, smb_share: e.target.value })}
          className="input-field"
        />
        <input
          placeholder="Base Subpath"
          value={s.smb_base_path}
          onChange={(e) => onChange({ ...s, smb_base_path: e.target.value })}
          className="input-field"
        />
        <input
          placeholder="Username"
          value={s.smb_username}
          onChange={(e) => onChange({ ...s, smb_username: e.target.value })}
          className="input-field"
        />
        <input
          type="password"
          placeholder="Password"
          value={s.smb_password}
          onChange={(e) => onChange({ ...s, smb_password: e.target.value })}
          className="input-field"
        />
      </div>
    )}

    <div className={`grid grid-cols-1 ${hideInstanceSelector ? 'md:grid-cols-2' : 'md:grid-cols-3'} gap-2`}>
      <input
        placeholder="Excluded folders (comma-separated)"
        value={s.exclusions.join(', ')}
        onChange={(e) =>
          onChange({
            ...s,
            exclusions: e.target.value
              .split(',')
              .map((x) => x.trim())
              .filter(Boolean),
          })
        }
        className="input-field"
      />
      {!hideInstanceSelector && (
        <select
          value={s.immich_instance_id || ''}
          onChange={(e) => onChange({ ...s, immich_instance_id: e.target.value })}
          className="input-field"
        >
          <option value="">Linked Immich Instance (Optional — for Scan, Profile &amp; Load Guard)</option>
          {instances.map((inst) => (
            <option key={inst.id} value={inst.id}>
              Instance: {inst.name}
            </option>
          ))}
        </select>
      )}
      <input
        placeholder="Immich External Library UUID (optional post-batch scan)"
        value={s.immich_library_id}
        onChange={(e) => onChange({ ...s, immich_library_id: e.target.value })}
        className="input-field"
      />
    </div>
  </div>
);

export const SettingsTab: React.FC<SettingsTabProps> = ({
  config,
  profiles,
  tempStats,
  initialSubTab = 'profiles',
  onSaveConfig,
  onProfilesChanged,
  onCleanTemp,
  onRequireLiveConfirm,
  onAuthChanged,
  onSubTabChange,
}) => {
  const [subTab, setSubTab] = useState<SubTab>(initialSubTab);
  const [currPass, setCurrPass] = useState('');
  const [newUsername, setNewUsername] = useState(config.auth?.username || 'ImmichSlim');
  const [newPass, setNewPass] = useState('');
  const [confirmPass, setConfirmPass] = useState('');
  const [authMsg, setAuthMsg] = useState('');

  useEffect(() => {
    setSubTab(initialSubTab);
  }, [initialSubTab]);
  const [draft, setDraft] = useState<RootConfig>(structuredClone(config));
  const [saving, setSaving] = useState(false);
  const [statusMsg, setStatusMsg] = useState('');
  const [selectedInstId, setSelectedInstId] = useState<string>(config.immich_instances?.[0]?.id || '');
  const [instInnerTab, setInstInnerTab] = useState<'users' | 'profiles' | 'load_guard' | 'external'>('users');

  // Active editing profile state
  const activeProf =
    profiles.find((p) => p.id === draft.app.active_profile_id) || profiles[0];
  const [profDraft, setProfDraft] = useState<ConversionProfile>(structuredClone(activeProf));
  const [customName, setCustomName] = useState('');

  // Test feedback states
  const [testResult, setTestResult] = useState<string>('');
  const [scheduleOut, setScheduleOut] = useState<{ launchd_plist: string; cron_line: string; install_hint: string } | null>(null);
  const [schedHour, setSchedHour] = useState(2);
  const [schedMin, setSchedMin] = useState(30);

  useEffect(() => {
    setDraft(structuredClone(config));
    if (config.immich_instances?.length && !config.immich_instances.some((i) => i.id === selectedInstId)) {
      setSelectedInstId(config.immich_instances[0].id);
    }
  }, [config]);

  useEffect(() => {
    const found = profiles.find((p) => p.id === draft.app.active_profile_id) || profiles[0];
    if (found) setProfDraft(structuredClone(found));
  }, [draft.app.active_profile_id, profiles]);

  const handleSaveAll = async () => {
    setSaving(true);
    setStatusMsg('');
    try {
      // If editing a custom profile, persist it too
      if (!profDraft.builtin) {
        await api.saveProfile(profDraft);
      }
      await onSaveConfig(draft);
      await onProfilesChanged();
      setStatusMsg('Settings saved to ./data/config.yaml');
    } catch (err: any) {
      setStatusMsg(`Save failed: ${err.message}`);
    } finally {
      setSaving(false);
    }
  };

  const handleSaveAsCustomProfile = async () => {
    const name = (customName || `${profDraft.name} Custom`).trim();
    const id = `custom_${name.toLowerCase().replace(/[^a-z0-9]+/g, '_')}_${Date.now().toString().slice(-4)}`;
    const newProf: ConversionProfile = {
      ...structuredClone(profDraft),
      id,
      name,
      builtin: false,
      description: 'User-defined conversion profile',
    };
    await api.saveProfile(newProf);
    const updated = { ...draft, app: { ...draft.app, active_profile_id: id } };
    await onSaveConfig(updated);
    await onProfilesChanged();
    setCustomName('');
    setStatusMsg(`Saved custom profile "${name}"`);
  };

  const handleDeleteCustomProfile = async (id: string) => {
    await api.deleteProfile(id);
    await onProfilesChanged();
    setDraft((d) => ({ ...d, app: { ...d.app, active_profile_id: 'immichslim_default' } }));
  };

  const createBlankExternalSource = (instanceId = ''): ExternalSourceConfig => ({
    id: `ext-${Date.now().toString().slice(-6)}`,
    name: 'New Media Share',
    source_type: 'volume',
    volume_path: '/Volumes/Media',
    smb_host: '',
    smb_port: 445,
    smb_share: '',
    smb_username: '',
    smb_password: '',
    smb_base_path: '',
    exclusions: ['immich_data', '@eaDir', '.Trash', '_ImmichSlim_Trash'],
    trash_mode: 'mirror_trash',
    immich_instance_id: instanceId,
    immich_library_id: '',
    trigger_immich_scan: false,
    immich_admin_url: '',
    immich_admin_api_key: '',
    enabled: true,
  });

  const subTabs: { id: SubTab; label: string; icon: React.FC<any> }[] = [
    { id: 'profiles', label: 'Profiles & Conversion', icon: Sliders },
    { id: 'performance', label: 'Workers & .temp/', icon: Cpu },
    { id: 'instances', label: 'Immich Instances', icon: Server },
    { id: 'external', label: 'Samba / External', icon: HardDrive },
    { id: 'notifications', label: 'Webhooks & Schedule', icon: Bell },
    { id: 'auth', label: 'Account & Security', icon: Lock },
  ];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-white">Settings</h1>
          <p className="text-xs text-slate-400">
            Stored locally in <code className="text-indigo-300">./data/config.yaml</code> · Secrets masked in UI
          </p>
        </div>
        <div className="flex items-center gap-3">
          {statusMsg && <span className="text-xs text-emerald-400">{statusMsg}</span>}
          <button onClick={handleSaveAll} disabled={saving} className="btn-primary">
            <Save className="w-3.5 h-3.5" /> {saving ? 'Saving...' : 'Save Configuration'}
          </button>
        </div>
      </div>

      {/* Sub-Tabs */}
      <div className="flex flex-wrap gap-1.5 border-b border-slate-800 pb-3">
        {subTabs.map((t) => {
          const Icon = t.icon;
          return (
            <button
              key={t.id}
              onClick={() => {
                setSubTab(t.id);
                onSubTabChange?.(t.id);
              }}
              className={`px-3 py-2 rounded-xl text-xs font-medium inline-flex items-center gap-2 transition ${
                subTab === t.id
                  ? 'bg-indigo-600 text-white'
                  : 'bg-slate-900 text-slate-400 hover:text-slate-200 border border-slate-800'
              }`}
            >
              <Icon className="w-3.5 h-3.5" />
              {t.label}
            </button>
          );
        })}
      </div>

      {testResult && (
        <div className="p-3 rounded-xl bg-slate-900 border border-indigo-500/40 text-xs text-indigo-200">
          {testResult}
        </div>
      )}

      {/* 1. PROFILES & CONVERSION OPTIONS */}
      {subTab === 'profiles' && profDraft && (
        <div className="space-y-4">
          <div className="glass-card p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="space-y-1">
                <label className="text-xs text-slate-400">Active Conversion Profile</label>
                <div className="flex items-center gap-2 flex-wrap">
                  <select
                    value={draft.app.active_profile_id}
                    onChange={(e) =>
                      setDraft({ ...draft, app: { ...draft.app, active_profile_id: e.target.value } })
                    }
                    className="input-field w-auto text-xs"
                  >
                    {profiles.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name} {p.builtin ? '(Built-in)' : '(Custom)'}
                      </option>
                    ))}
                  </select>
                  {!profDraft.builtin && (
                    <button
                      onClick={() => handleDeleteCustomProfile(profDraft.id)}
                      className="btn-secondary text-rose-300 border-rose-500/30"
                    >
                      <Trash2 className="w-3.5 h-3.5" /> Delete Custom
                    </button>
                  )}
                </div>
                <p className="text-[11px] text-slate-400">{profDraft.description}</p>
              </div>

              <div className="flex items-center gap-2">
                <input
                  type="text"
                  placeholder="New custom profile name..."
                  value={customName}
                  onChange={(e) => setCustomName(e.target.value)}
                  className="input-field w-48 text-xs"
                />
                <button onClick={handleSaveAsCustomProfile} className="btn-secondary text-xs">
                  <Plus className="w-3.5 h-3.5" /> Save as Custom
                </button>
              </div>
            </div>

            <ProfileOptionsEditor
              profile={profDraft}
              onChange={(next) => setProfDraft(next)}
              onRequireLiveConfirm={onRequireLiveConfirm}
            />
          </div>
        </div>
      )}

      {/* 2. PERFORMANCE & .TEMP STORAGE */}
      {subTab === 'performance' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div className="glass-card p-5 space-y-4 text-xs">
            <h3 className="text-sm font-semibold text-white">Worker Concurrency &amp; Safety Guardrails</h3>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="text-slate-400 block mb-1">Parallel Photo Workers</label>
                <input
                  type="number"
                  min={1}
                  max={16}
                  value={draft.performance.photo_workers}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      performance: { ...draft.performance, photo_workers: Number(e.target.value) },
                    })
                  }
                  className="input-field"
                />
              </div>
              <div>
                <label className="text-slate-400 block mb-1">Parallel Video Workers</label>
                <input
                  type="number"
                  min={1}
                  max={8}
                  value={draft.performance.video_workers}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      performance: { ...draft.performance, video_workers: Number(e.target.value) },
                    })
                  }
                  className="input-field"
                />
              </div>
              <div>
                <label className="text-slate-400 block mb-1">Minimum Space Savings (%)</label>
                <input
                  type="number"
                  min={0}
                  max={90}
                  value={draft.performance.min_savings_percent}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      performance: { ...draft.performance, min_savings_percent: Number(e.target.value) },
                    })
                  }
                  className="input-field"
                />
              </div>
              <div>
                <label className="text-slate-400 block mb-1">Global Age Default (Days)</label>
                <input
                  type="number"
                  min={0}
                  value={draft.performance.global_age_days}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      performance: { ...draft.performance, global_age_days: Number(e.target.value) },
                    })
                  }
                  className="input-field"
                />
              </div>
            </div>
            <div className="pt-3 border-t border-slate-800 space-y-2">
              <label className="flex items-center gap-2 text-slate-200 cursor-pointer">
                <input
                  type="checkbox"
                  checked={draft.performance.prevent_mac_sleep}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      performance: { ...draft.performance, prevent_mac_sleep: e.target.checked },
                    })
                  }
                />
                Prevent macOS Sleep during batches (<code>caffeinate</code>)
              </label>
              <div className="flex items-center gap-3">
                <label className="flex items-center gap-2 text-slate-200 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={draft.performance.pause_on_low_battery}
                    onChange={(e) =>
                      setDraft({
                        ...draft,
                        performance: { ...draft.performance, pause_on_low_battery: e.target.checked },
                      })
                    }
                  />
                  Pause if on MacBook battery below (%)
                </label>
                <input
                  type="number"
                  min={5}
                  max={95}
                  value={draft.performance.min_battery_percent}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      performance: { ...draft.performance, min_battery_percent: Number(e.target.value) },
                    })
                  }
                  className="input-field w-20"
                />
              </div>
            </div>
          </div>

          <div className="glass-card p-5 space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                <FolderKanban className="w-4 h-4 text-cyan-400" /> Self-Contained .temp/ Scratch Storage
              </h3>
              <button onClick={onCleanTemp} className="btn-secondary text-xs">
                <Trash2 className="w-3.5 h-3.5 text-rose-400" /> Clean .temp Now
              </button>
            </div>
            <div className="p-4 rounded-xl bg-slate-900/80 border border-slate-800 space-y-1 text-xs">
              <div className="flex justify-between">
                <span className="text-slate-400">Scratch Path:</span>
                <code className="text-cyan-300">{tempStats.temp_dir}</code>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-400">Current Usage:</span>
                <strong className="text-white">{tempStats.human_size}</strong>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-400">Files / Dirs:</span>
                <span>
                  {tempStats.file_count} files / {tempStats.dir_count} dirs
                </span>
              </div>
            </div>
            <p className="text-[11px] text-slate-400">
              Automatic Lifecycle Cleanup sweeps <code>./.temp</code> on server/CLI startup, deletes each asset&apos;s scratch files immediately after completion/skip/error, and wipes <code>./.temp</code> on shutdown.
            </p>
          </div>
        </div>
      )}

      {/* 3. IMMICH INSTANCES WORKBENCH */}
      {subTab === 'instances' && (() => {
        const activeInstIdx = Math.max(
          0,
          draft.immich_instances.findIndex((i) => i.id === selectedInstId)
        );
        const activeInst = draft.immich_instances[activeInstIdx] || null;
        const updateActiveInstance = (nextInst: ImmichInstanceConfig) => {
          const next = [...draft.immich_instances];
          next[activeInstIdx] = nextInst;
          setDraft({ ...draft, immich_instances: next });
        };

        return (
          <div className="space-y-4">
            <div className="flex flex-wrap justify-between items-center gap-3">
              <div>
                <h3 className="text-sm font-semibold text-white">Immich Instances Studio</h3>
                <p className="text-xs text-slate-400">
                  Each Immich instance manages its own Users, Conversion Profile, Server Load Guard, and linked Samba / External shares.
                </p>
              </div>
              <button
                onClick={() => {
                  const newId = `inst-${Date.now().toString().slice(-6)}`;
                  const ni: ImmichInstanceConfig = {
                    id: newId,
                    name:
                      draft.immich_instances.length === 0
                        ? 'Primary Immich'
                        : `Immich Instance ${draft.immich_instances.length + 1}`,
                    server_url: 'http://YOUR_IMMICH_SERVER:2283',
                    enabled: true,
                    active_profile_id: draft.app.active_profile_id || 'immichslim_default',
                    profile_override: null,
                    load_guard: DEFAULT_LOAD_GUARD(),
                    users: [],
                  };
                  setDraft({ ...draft, immich_instances: [...draft.immich_instances, ni] });
                  setSelectedInstId(newId);
                  setInstInnerTab('users');
                }}
                className="btn-primary text-xs"
              >
                <Plus className="w-3.5 h-3.5" /> Add Immich Instance
              </button>
            </div>

            {/* Instance Switcher Cards */}
            {draft.immich_instances.length > 0 && (
              <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
                {draft.immich_instances.map((inst) => {
                  const isSelected = activeInst?.id === inst.id;
                  const shareCount = draft.external_sources.filter((s) => s.immich_instance_id === inst.id).length;
                  const baseProf = profiles.find((p) => p.id === (inst.active_profile_id || 'immichslim_default')) || profiles[0];
                  const profLabel = inst.profile_override ? `${baseProf?.name || 'Custom'} (Custom)` : baseProf?.name || 'Default';
                  return (
                    <button
                      key={inst.id}
                      type="button"
                      onClick={() => setSelectedInstId(inst.id)}
                      className={`text-left glass-card p-3.5 transition border ${
                        isSelected
                          ? 'border-indigo-500 ring-2 ring-indigo-500/25 bg-indigo-950/20'
                          : 'border-slate-800 hover:border-slate-700'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2 min-w-0">
                          <span
                            className={`w-2 h-2 rounded-full shrink-0 ${
                              inst.enabled ? 'bg-emerald-400' : 'bg-slate-600'
                            }`}
                          />
                          <span className="font-semibold text-xs text-white truncate">{inst.name || 'Unnamed Instance'}</span>
                        </div>
                        <span className="text-[10px] px-2 py-0.5 rounded-full bg-slate-800 text-slate-300 shrink-0">
                          {inst.users.length} users
                        </span>
                      </div>
                      <p className="text-[11px] text-slate-400 truncate mt-1">{inst.server_url}</p>
                      <div className="flex flex-wrap gap-1.5 mt-2.5 text-[10px]">
                        <span className="px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300 border border-indigo-500/30">
                          {profLabel}
                        </span>
                        <span
                          className={`px-2 py-0.5 rounded border ${
                            inst.load_guard.enabled
                              ? 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30'
                              : 'bg-slate-800 text-slate-400 border-slate-700'
                          }`}
                        >
                          {inst.load_guard.enabled
                            ? `Load < ${inst.load_guard.max_load_threshold}`
                            : 'Load Guard Off'}
                        </span>
                        {shareCount > 0 && (
                          <span className="px-2 py-0.5 rounded bg-cyan-500/15 text-cyan-300 border border-cyan-500/30">
                            {shareCount} Share{shareCount > 1 ? 's' : ''}
                          </span>
                        )}
                      </div>
                    </button>
                  );
                })}
              </div>
            )}

            {!activeInst ? (
              <div className="glass-card p-8 text-center space-y-2 text-xs text-slate-400">
                <p>No Immich Instances configured yet.</p>
                <p>Click <strong>Add Immich Instance</strong> above to create an instance with its own Users, Conversion Profile, Load Guard, and External Shares.</p>
              </div>
            ) : (
              (() => {
                const inst = activeInst;
                const adminForJobs = inst.users.find(
                  (u) => u.enabled && (u.user_type === 'admin' || u.is_admin === true) && u.is_admin !== false
                );
                const instShares = draft.external_sources
                  .map((s, globalIdx) => ({ s, globalIdx }))
                  .filter(({ s }) => s.immich_instance_id === inst.id);
                const selectedBaseProf =
                  profiles.find((p) => p.id === (inst.active_profile_id || 'immichslim_default')) || profiles[0];
                const effectiveInstProf = inst.profile_override || selectedBaseProf;

                return (
                  <div className="glass-card p-5 space-y-5 border border-indigo-500/30">
                    {/* Selected Instance Header */}
                    <div className="grid grid-cols-1 md:grid-cols-12 gap-3 items-end text-xs">
                      <div className="md:col-span-4">
                        <label className="text-slate-400 block mb-1">Instance Name</label>
                        <input
                          type="text"
                          value={inst.name}
                          onChange={(e) => updateActiveInstance({ ...inst, name: e.target.value })}
                          placeholder="Home Pi Immich"
                          className="input-field"
                        />
                      </div>
                      <div className="md:col-span-5">
                        <label className="text-slate-400 block mb-1">Immich Server URL</label>
                        <input
                          type="text"
                          value={inst.server_url}
                          onChange={(e) => updateActiveInstance({ ...inst, server_url: e.target.value })}
                          placeholder="http://YOUR_IMMICH_SERVER:2283"
                          className="input-field"
                        />
                      </div>
                      <div className="md:col-span-3 flex items-center justify-end gap-3">
                        <label className="flex items-center gap-1.5 text-slate-200 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={inst.enabled}
                            onChange={(e) => updateActiveInstance({ ...inst, enabled: e.target.checked })}
                          />
                          Enabled
                        </label>
                        <button
                          onClick={() => {
                            const remaining = draft.immich_instances.filter((i) => i.id !== inst.id);
                            setDraft({ ...draft, immich_instances: remaining });
                            setSelectedInstId(remaining[0]?.id || '');
                          }}
                          title="Delete Instance"
                          className="p-2 rounded-xl bg-rose-500/10 text-rose-300 hover:bg-rose-500/20"
                        >
                          <Trash2 className="w-4 h-4" />
                        </button>
                      </div>
                    </div>

                    {/* Inner Tabs for this Instance */}
                    <div className="flex flex-wrap gap-1.5 border-y border-slate-800/90 py-2.5">
                      {[
                        { id: 'users', label: `Users & Access (${inst.users.length})`, icon: Users },
                        { id: 'profiles', label: 'Profiles & Conversion', icon: Sliders },
                        { id: 'load_guard', label: 'Server Load Guard', icon: Activity },
                        { id: 'external', label: `Samba / External (${instShares.length})`, icon: HardDrive },
                      ].map((it) => {
                        const Icon = it.icon;
                        return (
                          <button
                            key={it.id}
                            type="button"
                            onClick={() => setInstInnerTab(it.id as any)}
                            className={`px-3 py-1.5 rounded-xl text-xs font-medium inline-flex items-center gap-1.5 transition ${
                              instInnerTab === it.id
                                ? 'bg-indigo-500/20 text-indigo-200 border border-indigo-500/40'
                                : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/60'
                            }`}
                          >
                            <Icon className="w-3.5 h-3.5" />
                            {it.label}
                          </button>
                        );
                      })}
                    </div>

                    {/* Inner Tab 1: Users */}
                    {instInnerTab === 'users' && (
                      <div className="space-y-2.5">
                        <div className="flex items-center justify-between">
                          <span className="text-xs text-slate-400">
                            All users below inherit <code className="text-slate-200">{inst.server_url}</code>
                          </span>
                          <button
                            onClick={() => {
                              const nu: ImmichUserConfig = {
                                id: `user-${Date.now().toString().slice(-6)}`,
                                name: 'New User',
                                user_type: 'standard',
                                api_key: '',
                                enabled: true,
                              };
                              updateActiveInstance({ ...inst, users: [...inst.users, nu] });
                            }}
                            className="btn-secondary text-xs"
                          >
                            <Plus className="w-3.5 h-3.5" /> Add User
                          </button>
                        </div>

                        {inst.users.length === 0 && (
                          <p className="text-xs text-slate-500 py-4 text-center rounded-xl bg-slate-900/40 border border-slate-800">
                            No users added yet. Click <strong>Add User</strong> to configure an Admin or Standard user API key.
                          </p>
                        )}

                        {inst.users.map((u, uIdx) => {
                          const updateUser = (nextUser: ImmichUserConfig) => {
                            const nextUsers = [...inst.users];
                            nextUsers[uIdx] = nextUser;
                            updateActiveInstance({ ...inst, users: nextUsers });
                          };
                          return (
                            <div
                              key={u.id}
                              className="rounded-xl bg-slate-900/50 border border-slate-800/90 p-3 grid grid-cols-1 md:grid-cols-12 gap-3 items-end text-xs"
                            >
                              <div className="md:col-span-3">
                                <div className="flex items-center justify-between mb-1">
                                  <label className="text-slate-400">Friendly Name</label>
                                  {u.is_admin === true && (
                                    <span className="px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 text-[10px] font-semibold">
                                      Verified Admin
                                    </span>
                                  )}
                                  {u.is_admin === false && (
                                    <span className="px-1.5 py-0.5 rounded bg-slate-800 text-slate-400 border border-slate-700 text-[10px]">
                                      Verified Standard
                                    </span>
                                  )}
                                </div>
                                <input
                                  type="text"
                                  value={u.name}
                                  onChange={(e) => updateUser({ ...u, name: e.target.value })}
                                  className="input-field"
                                />
                              </div>

                              <div className="md:col-span-2">
                                <label className="text-slate-400 block mb-1">User Type</label>
                                <select
                                  value={u.user_type || 'standard'}
                                  onChange={(e) =>
                                    updateUser({ ...u, user_type: e.target.value as 'admin' | 'standard' })
                                  }
                                  className="input-field"
                                >
                                  <option value="standard">Standard User</option>
                                  <option value="admin">Admin</option>
                                </select>
                              </div>

                              <div className="md:col-span-4">
                                <label className="text-slate-400 block mb-1">API Key</label>
                                <input
                                  type="password"
                                  value={u.api_key}
                                  onChange={(e) => updateUser({ ...u, api_key: e.target.value })}
                                  placeholder="Personal Immich API key"
                                  className="input-field"
                                />
                              </div>

                              <div className="md:col-span-3 flex items-center justify-end gap-2">
                                <label className="flex items-center gap-1 text-slate-300 cursor-pointer mr-1">
                                  <input
                                    type="checkbox"
                                    checked={u.enabled}
                                    onChange={(e) => updateUser({ ...u, enabled: e.target.checked })}
                                  />
                                  On
                                </label>
                                <button
                                  onClick={async () => {
                                    try {
                                      const res = await api.testImmichUser({
                                        ...u,
                                        server_url: inst.server_url,
                                        instance_id: inst.id,
                                        instance_name: inst.name,
                                      });
                                      const verifiedAdmin = Boolean(res.is_admin);
                                      const verifiedType: 'admin' | 'standard' = verifiedAdmin ? 'admin' : 'standard';
                                      updateUser({
                                        ...u,
                                        is_admin: verifiedAdmin,
                                        user_type: verifiedType,
                                      });
                                      const mismatchNote = res.role_mismatch
                                        ? ` (updated User Type to ${verifiedAdmin ? 'Admin' : 'Standard User'} to match Immich)`
                                        : '';
                                      setTestResult(
                                        `[${inst.name}] Connected to ${res.email || res.name} (Immich ${res.server_version}) · Role: ${
                                          verifiedAdmin ? 'Admin' : 'Standard User'
                                        }${mismatchNote}`
                                      );
                                    } catch (e: any) {
                                      setTestResult(`[${inst.name}] Connection failed for ${u.name}: ${e.message}`);
                                    }
                                  }}
                                  className="btn-secondary"
                                >
                                  Test
                                </button>
                                <button
                                  onClick={() =>
                                    updateActiveInstance({
                                      ...inst,
                                      users: inst.users.filter((_, i) => i !== uIdx),
                                    })
                                  }
                                  className="p-2 rounded-xl bg-rose-500/10 text-rose-300 hover:bg-rose-500/20"
                                >
                                  <Trash2 className="w-4 h-4" />
                                </button>
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    )}

                    {/* Inner Tab 2: Per-Instance Profiles & Conversion */}
                    {instInnerTab === 'profiles' && effectiveInstProf && (
                      <div className="space-y-4 text-xs">
                        <div className="flex flex-wrap items-end justify-between gap-4">
                          <div>
                            <label className="text-slate-400 block mb-1">
                              Instance Conversion Profile (used for this instance&apos;s Internal &amp; linked External scans)
                            </label>
                            <select
                              value={inst.active_profile_id || 'immichslim_default'}
                              onChange={(e) => {
                                const pid = e.target.value;
                                const nextBase = profiles.find((p) => p.id === pid);
                                updateActiveInstance({
                                  ...inst,
                                  active_profile_id: pid,
                                  profile_override: inst.profile_override && nextBase
                                    ? {
                                        ...structuredClone(nextBase),
                                        id: `${inst.id}_custom`,
                                        name: `${inst.name} Custom`,
                                        builtin: false,
                                      }
                                    : null,
                                });
                              }}
                              className="input-field w-auto"
                            >
                              {profiles.map((p) => (
                                <option key={p.id} value={p.id}>
                                  {p.name} {p.builtin ? '(Built-in)' : '(Custom)'}
                                </option>
                              ))}
                            </select>
                          </div>

                          <label className="flex items-center gap-2 text-slate-200 cursor-pointer pb-2">
                            <input
                              type="checkbox"
                              checked={Boolean(inst.profile_override)}
                              onChange={(e) => {
                                if (e.target.checked && selectedBaseProf) {
                                  updateActiveInstance({
                                    ...inst,
                                    profile_override: {
                                      ...structuredClone(selectedBaseProf),
                                      id: `${inst.id}_custom`,
                                      name: `${inst.name} Custom`,
                                      builtin: false,
                                      description: `Instance-specific conversion rules for ${inst.name}`,
                                    },
                                  });
                                } else {
                                  updateActiveInstance({ ...inst, profile_override: null });
                                }
                              }}
                            />
                            Customize Photo / Video / Live Photo settings exclusively for {inst.name}
                          </label>
                        </div>

                        {!inst.profile_override ? (
                          <div className="rounded-xl bg-slate-900/50 border border-slate-800 p-4 flex flex-wrap gap-3 text-xs">
                            <span className="px-2.5 py-1 rounded-lg bg-slate-800 text-slate-200">
                              Photos: {selectedBaseProf.photo.enabled ? `${selectedBaseProf.photo.target_format.toUpperCase()} Q${selectedBaseProf.photo.quality}` : 'Disabled'}
                            </span>
                            <span className="px-2.5 py-1 rounded-lg bg-slate-800 text-slate-200">
                              Videos: {selectedBaseProf.video.enabled ? `${selectedBaseProf.video.max_resolution} ${selectedBaseProf.video.target_codec.toUpperCase()} (${selectedBaseProf.video.encoder_engine})` : 'Disabled'}
                            </span>
                            <span className="px-2.5 py-1 rounded-lg bg-slate-800 text-slate-200">
                              HDR: {selectedBaseProf.video.hdr_mode === 'preserve_10bit' ? 'Preserve 10-bit' : 'Tone-map SDR'}
                            </span>
                            <span className="px-2.5 py-1 rounded-lg bg-slate-800 text-slate-200">
                              Live Photos: {selectedBaseProf.live_photo.policy} ({selectedBaseProf.live_photo.age_mode})
                            </span>
                          </div>
                        ) : (
                          <div className="rounded-xl bg-slate-900/50 border border-indigo-500/30 p-4">
                            <ProfileOptionsEditor
                              profile={inst.profile_override}
                              onChange={(nextProf) => updateActiveInstance({ ...inst, profile_override: nextProf })}
                              onRequireLiveConfirm={onRequireLiveConfirm}
                              defaultAdvancedOpen={true}
                            />
                          </div>
                        )}
                      </div>
                    )}

                    {/* Inner Tab 3: Instance Load Guard */}
                    {instInnerTab === 'load_guard' && (
                      <LoadGuardEditor
                        title={`Server Load Guard — ${inst.name || 'Instance'}`}
                        lg={inst.load_guard}
                        adminUser={adminForJobs}
                        onChange={(nextLg) => updateActiveInstance({ ...inst, load_guard: nextLg })}
                        onTest={async () => {
                          try {
                            const res = await api.testLoadGuard({ instance_id: inst.id, instance: inst });
                            const loadPart = res.error
                              ? `[${inst.name}] Load probe error: ${res.error}`
                              : `[${inst.name}] Load Probe OK -> 1m: ${res.load_1m} | 5m: ${res.load_5m ?? '—'} | Status: ${res.status}`;
                            const queuePart = res.immich_queue_status ? ` | Immich Jobs: ${res.immich_queue_status}` : '';
                            setTestResult(`${loadPart}${queuePart}`);
                          } catch (e: any) {
                            setTestResult(`[${inst.name}] Load probe failed: ${e.message}`);
                          }
                        }}
                      />
                    )}

                    {/* Inner Tab 4: Samba / External for this Instance */}
                    {instInnerTab === 'external' && (
                      <div className="space-y-3">
                        <div className="flex flex-wrap justify-between items-center gap-2 text-xs">
                          <span className="text-slate-400">
                            External shares here automatically inherit <strong>{inst.name}</strong>&apos;s Profile, Server Load Guard, and Admin API key for External Library Scans.
                          </span>
                          <button
                            onClick={() =>
                              setDraft({
                                ...draft,
                                external_sources: [...draft.external_sources, createBlankExternalSource(inst.id)],
                              })
                            }
                            className="btn-secondary text-xs"
                          >
                            <Plus className="w-3.5 h-3.5" /> Add Share to {inst.name}
                          </button>
                        </div>

                        {instShares.length === 0 && (
                          <p className="text-xs text-slate-500 py-4 text-center rounded-xl bg-slate-900/40 border border-slate-800">
                            No Samba or Mounted Volume shares linked to {inst.name} yet.
                          </p>
                        )}

                        {instShares.map(({ s, globalIdx }) => (
                          <ExternalSourceCard
                            key={s.id}
                            source={s}
                            instances={draft.immich_instances}
                            hideInstanceSelector={true}
                            onChange={(nextSrc) => {
                              const next = [...draft.external_sources];
                              next[globalIdx] = nextSrc;
                              setDraft({ ...draft, external_sources: next });
                            }}
                            onTest={async () => {
                              try {
                                const res = await api.testExternalSource(s);
                                setTestResult(`[${inst.name}] Source "${s.name}" OK (${res.top_entries} top-level entries)`);
                              } catch (e: any) {
                                setTestResult(`[${inst.name}] External test failed: ${e.message}`);
                              }
                            }}
                            onDelete={() =>
                              setDraft({
                                ...draft,
                                external_sources: draft.external_sources.filter((_, i) => i !== globalIdx),
                              })
                            }
                          />
                        ))}
                      </div>
                    )}
                  </div>
                );
              })()
            )}

            <details className="glass-card p-4 text-xs" open={draft.immich_instances.length === 0}>
              <summary className="cursor-pointer font-semibold text-slate-300">
                Fallback Server Load Guard (used only for External Sources not linked to an Immich Instance)
              </summary>
              <div className="mt-3">
                <LoadGuardEditor
                  title="Default Fallback Load Guard"
                  lg={draft.load_guard}
                  showImmichJobsOption={false}
                  onChange={(nextLg) => setDraft({ ...draft, load_guard: nextLg })}
                  onTest={async () => {
                    try {
                      const res = await api.testLoadGuard(draft.load_guard);
                      const loadPart = res.error
                        ? `Fallback Load probe error: ${res.error}`
                        : `Fallback Load Probe OK -> 1m: ${res.load_1m} | 5m: ${res.load_5m ?? '—'} | Status: ${res.status}`;
                      setTestResult(loadPart);
                    } catch (e: any) {
                      setTestResult(`Fallback Load probe failed: ${e.message}`);
                    }
                  }}
                />
              </div>
            </details>
          </div>
        );
      })()}

      {/* 4. ALL SAMBA / EXTERNAL SOURCES */}
      {subTab === 'external' && (
        <div className="space-y-3">
          <div className="flex justify-between items-center">
            <div>
              <h3 className="text-sm font-semibold text-white">All External Sources (SMB / Mounted Volumes)</h3>
              <p className="text-xs text-slate-400">
                Manage standalone shares or link a share to any Immich Instance (also editable inside each Instance tab).
              </p>
            </div>
            <button
              onClick={() =>
                setDraft({
                  ...draft,
                  external_sources: [
                    ...draft.external_sources,
                    createBlankExternalSource(draft.immich_instances[0]?.id || ''),
                  ],
                })
              }
              className="btn-secondary text-xs"
            >
              <Plus className="w-3.5 h-3.5" /> Add External Source
            </button>
          </div>

          {draft.external_sources.map((s, idx) => (
            <ExternalSourceCard
              key={s.id}
              source={s}
              instances={draft.immich_instances}
              onChange={(nextSrc) => {
                const next = [...draft.external_sources];
                next[idx] = nextSrc;
                setDraft({ ...draft, external_sources: next });
              }}
              onTest={async () => {
                try {
                  const res = await api.testExternalSource(s);
                  setTestResult(`Source "${s.name}" OK (${res.top_entries} top-level entries)`);
                } catch (e: any) {
                  setTestResult(`External test failed: ${e.message}`);
                }
              }}
              onDelete={() =>
                setDraft({
                  ...draft,
                  external_sources: draft.external_sources.filter((_, i) => i !== idx),
                })
              }
            />
          ))}
        </div>
      )}

      {/* 6. NOTIFICATIONS & SCHEDULE GENERATOR */}
      {subTab === 'notifications' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 text-xs">
          <div className="glass-card p-5 space-y-3">
            <h3 className="text-sm font-semibold text-white">Webhook Notifications (Home Assistant / Discord / ntfy)</h3>
            <label className="flex items-center gap-2 text-slate-200">
              <input
                type="checkbox"
                checked={draft.notifications.webhook_enabled}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    notifications: { ...draft.notifications, webhook_enabled: e.target.checked },
                  })
                }
              />
              Enable Webhook Notifications
            </label>
            <input
              type="text"
              placeholder="http://homeassistant.local:8123/api/webhook/immichslim"
              value={draft.notifications.webhook_url}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  notifications: { ...draft.notifications, webhook_url: e.target.value },
                })
              }
              className="input-field"
            />
          </div>

          <div className="glass-card p-5 space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                <CalendarClock className="w-4 h-4 text-indigo-400" /> macOS launchd / Cron Schedule Generator
              </h3>
              <button
                onClick={async () => {
                  const res = await api.generateSchedule({
                    mode: 'internal',
                    profile_id: draft.app.active_profile_id,
                    hour: schedHour,
                    minute: schedMin,
                  });
                  setScheduleOut(res);
                }}
                className="btn-secondary"
              >
                Generate Schedule
              </button>
            </div>
            <div className="flex items-center gap-3">
              <label className="text-slate-400">Daily Time:</label>
              <input
                type="number"
                min={0}
                max={23}
                value={schedHour}
                onChange={(e) => setSchedHour(Number(e.target.value))}
                className="input-field w-20"
              />
              <span>:</span>
              <input
                type="number"
                min={0}
                max={59}
                value={schedMin}
                onChange={(e) => setSchedMin(Number(e.target.value))}
                className="input-field w-20"
              />
            </div>
            {scheduleOut && (
              <div className="space-y-2">
                <pre className="p-2.5 rounded-xl bg-slate-950 border border-slate-800 overflow-x-auto text-[10px] text-emerald-300">
                  {scheduleOut.cron_line}
                </pre>
                <pre className="p-2.5 rounded-xl bg-slate-950 border border-slate-800 overflow-x-auto max-h-40 text-[10px] text-slate-300">
                  {scheduleOut.launchd_plist}
                </pre>
              </div>
            )}
          </div>
        </div>
      )}

      {/* 7. ACCOUNT & SECURITY */}
      {subTab === 'auth' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 text-xs">
          <div className="glass-card p-5 space-y-4">
            <h3 className="text-sm font-semibold text-white">Authentication Policy</h3>
            <label className="flex items-center gap-2 text-slate-200 cursor-pointer">
              <input
                type="checkbox"
                checked={draft.auth.enabled}
                onChange={(e) =>
                  setDraft({ ...draft, auth: { ...draft.auth, enabled: e.target.checked } })
                }
              />
              Require sign-in for Web GUI &amp; REST/WebSocket APIs
            </label>
            <div>
              <label className="text-slate-400 block mb-1">Session Lifetime (Hours)</label>
              <input
                type="number"
                min={1}
                max={8760}
                value={draft.auth.session_ttl_hours}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    auth: { ...draft.auth, session_ttl_hours: Number(e.target.value) },
                  })
                }
                className="input-field w-40"
              />
            </div>
            <p className="text-[11px] text-slate-400">
              Passwords are stored as salted PBKDF2-HMAC-SHA256 hashes in <code>./data/config.yaml</code>. Sessions use HttpOnly HMAC-SHA256 cookies.
            </p>
          </div>

          <div className="glass-card p-5 space-y-3">
            <h3 className="text-sm font-semibold text-white">Update Username &amp; Password</h3>
            <div>
              <label className="text-slate-400 block mb-1">Current Password</label>
              <input
                type="password"
                value={currPass}
                onChange={(e) => setCurrPass(e.target.value)}
                className="input-field"
                placeholder="Enter current password"
              />
            </div>
            <div>
              <label className="text-slate-400 block mb-1">Username</label>
              <input
                type="text"
                value={newUsername}
                onChange={(e) => setNewUsername(e.target.value)}
                className="input-field"
              />
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="text-slate-400 block mb-1">New Password (optional)</label>
                <input
                  type="password"
                  value={newPass}
                  onChange={(e) => setNewPass(e.target.value)}
                  className="input-field"
                  placeholder="Leave blank to keep"
                />
              </div>
              <div>
                <label className="text-slate-400 block mb-1">Confirm New Password</label>
                <input
                  type="password"
                  value={confirmPass}
                  onChange={(e) => setConfirmPass(e.target.value)}
                  className="input-field"
                />
              </div>
            </div>
            {authMsg && <div className="text-emerald-300">{authMsg}</div>}
            <button
              onClick={async () => {
                setAuthMsg('');
                if (newPass && newPass !== confirmPass) {
                  setAuthMsg('Error: New password and confirmation do not match');
                  return;
                }
                try {
                  const res = await api.changeCredentials({
                    current_password: currPass,
                    new_username: newUsername,
                    new_password: newPass || undefined,
                  });
                  setCurrPass('');
                  setNewPass('');
                  setConfirmPass('');
                  setAuthMsg(`Updated credentials for "${res.username}"`);
                  onAuthChanged?.({
                    username: res.username,
                    is_default_password: res.is_default_password,
                  });
                } catch (err: any) {
                  setAuthMsg(`Error: ${err.message}`);
                }
              }}
              className="btn-primary"
            >
              <Save className="w-3.5 h-3.5" /> Update Credentials
            </button>
          </div>
        </div>
      )}
    </div>
  );
};
