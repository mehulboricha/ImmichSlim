import React, { useState } from 'react';
import {
  CheckSquare,
  Cloud,
  Grid,
  List,
  Play,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Square,
} from 'lucide-react';
import { api, formatBytes } from '../api/client';
import type { CandidateItem, ConversionProfile, ImmichInstanceConfig } from '../types';

interface InternalLibraryTabProps {
  instances: ImmichInstanceConfig[];
  profiles: ConversionProfile[];
  activeProfileId: string;
  dryRun: boolean;
  onStartJob: (opts: {
    items: CandidateItem[];
    profileId: string;
    dryRun: boolean;
    stripLiveOnly: boolean;
  }) => void;
  onRequireLiveConfirm: (action: () => void) => void;
  onVisualCompare?: (item: CandidateItem, profileId: string) => void;
}

export const InternalLibraryTab: React.FC<InternalLibraryTabProps> = ({
  instances,
  profiles,
  activeProfileId,
  dryRun,
  onStartJob,
  onRequireLiveConfirm,
  onVisualCompare,
}) => {
  const [selectedInstance, setSelectedInstance] = useState('all');
  const [selectedUser, setSelectedUser] = useState('all');
  const [mediaFilter, setMediaFilter] = useState('all');
  const [globalAgeDays, setGlobalAgeDays] = useState(365);
  const [liveAgeMode, setLiveAgeMode] = useState<'same_as_global' | 'immediate' | 'custom_days'>('same_as_global');
  const [liveCustomDays, setLiveCustomDays] = useState(30);
  const [profileId, setProfileId] = useState(instances.length > 0 ? '__instance__' : activeProfileId);
  const [viewMode, setViewMode] = useState<'grid' | 'list'>('grid');
  const [loading, setLoading] = useState(false);
  const [candidates, setCandidates] = useState<CandidateItem[]>([]);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [scanErrors, setScanErrors] = useState<any[]>([]);
  const [liveMovBytes, setLiveMovBytes] = useState(0);

  const enabledInstances = instances.filter((i) => i.enabled);
  const users = instances.flatMap((inst) =>
    (inst.users || []).map((u) => ({
      ...u,
      instance_id: inst.id,
      instance_name: inst.name,
      instance_enabled: inst.enabled,
    }))
  );
  const visibleUsers =
    selectedInstance === 'all' ? users : users.filter((u) => u.instance_id === selectedInstance);
  const selectedProfile = profiles.find((p) => p.id === profileId) || profiles[0];

  const handleScan = async () => {
    setLoading(true);
    setScanErrors([]);
    try {
      const res = await api.scanInternal({
        instance_id: selectedInstance,
        user_id: selectedUser,
        media_filter: mediaFilter,
        global_age_days: globalAgeDays,
        live_age_mode: liveAgeMode,
        live_custom_days: liveCustomDays,
        profile_id: profileId,
      });
      setCandidates(res.candidates || []);
      setScanErrors(res.errors || []);
      setLiveMovBytes(res.live_mov_reclaimable_bytes || 0);
      setSelectedIds(new Set());
    } catch (err: any) {
      setScanErrors([{ user: 'Scan', error: err.message }]);
    } finally {
      setLoading(false);
    }
  };

  const toggleOne = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const selectFirstN = (n: number) => {
    setSelectedIds(new Set(candidates.slice(0, n).map((c) => c.id)));
  };

  const selectedItems =
    selectedIds.size > 0 ? candidates.filter((c) => selectedIds.has(c.id)) : candidates;

  const triggerRun = (runDry: boolean, stripLiveOnly: boolean) => {
    if (selectedItems.length === 0) return;
    const needsLiveConfirm =
      (stripLiveOnly || selectedProfile?.live_photo.policy === 'strip') &&
      !selectedProfile?.live_photo.strip_confirmed;

    const launch = () =>
      onStartJob({
        items: selectedItems,
        profileId,
        dryRun: runDry,
        stripLiveOnly,
      });

    if (needsLiveConfirm) onRequireLiveConfirm(launch);
    else launch();
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-white flex items-center gap-2">
            <Cloud className="w-5 h-5 text-indigo-400" /> Internal Library (Immich REST API)
          </h1>
          <p className="text-xs text-slate-400">
            Strict internal-only filter · External Library assets are automatically excluded
          </p>
        </div>

        <div className="flex items-center gap-2">
          <select
            value={profileId}
            onChange={(e) => setProfileId(e.target.value)}
            className="input-field w-auto py-1.5 text-xs"
          >
            {instances.length > 0 && (
              <option value="__instance__">Profile: Auto (Per-Instance)</option>
            )}
            {profiles.map((p) => (
              <option key={p.id} value={p.id}>
                Profile: {p.name}
              </option>
            ))}
          </select>
          <button onClick={handleScan} disabled={loading} className="btn-primary">
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            {loading ? 'Scanning...' : 'Scan Internal Assets'}
          </button>
        </div>
      </div>

      {/* Filters & Age Controls */}
      <div className="glass-card p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          {/* Instance & User Filter Pills */}
          <div className="flex items-center gap-2 flex-wrap">
            {instances.length > 1 && (
              <div className="flex items-center gap-1.5 flex-wrap pr-2 border-r border-slate-800">
                <span className="text-xs text-slate-400">Instances:</span>
                <button
                  onClick={() => {
                    setSelectedInstance('all');
                    setSelectedUser('all');
                  }}
                  className={`px-2.5 py-1 rounded-full text-xs font-medium transition ${
                    selectedInstance === 'all'
                      ? 'bg-cyan-600 text-white'
                      : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
                  }`}
                >
                  All ({enabledInstances.length})
                </button>
                {instances.map((inst) => (
                  <button
                    key={inst.id}
                    onClick={() => {
                      setSelectedInstance(inst.id);
                      setSelectedUser('all');
                    }}
                    className={`px-2.5 py-1 rounded-full text-xs font-medium transition ${
                      selectedInstance === inst.id
                        ? 'bg-cyan-600 text-white'
                        : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
                    }`}
                  >
                    {inst.name}
                  </button>
                ))}
              </div>
            )}

            <span className="text-xs text-slate-400 mr-1">Users:</span>
            <button
              onClick={() => setSelectedUser('all')}
              className={`px-3 py-1 rounded-full text-xs font-medium transition ${
                selectedUser === 'all'
                  ? 'bg-indigo-600 text-white'
                  : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
              }`}
            >
              All Users ({visibleUsers.filter((u) => u.enabled && u.instance_enabled).length})
            </button>
            {visibleUsers.map((u) => (
              <button
                key={u.id}
                onClick={() => setSelectedUser(u.id)}
                className={`px-3 py-1 rounded-full text-xs font-medium transition ${
                  selectedUser === u.id
                    ? 'bg-indigo-600 text-white'
                    : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
                }`}
              >
                {instances.length > 1 && selectedInstance === 'all' ? `${u.instance_name} · ` : ''}
                {u.name}
              </button>
            ))}
          </div>

          {/* Media Type Filter */}
          <div className="flex items-center gap-1 bg-slate-900/90 p-1 rounded-xl border border-slate-800">
            {[
              { id: 'all', label: 'All' },
              { id: 'photos', label: 'Photos' },
              { id: 'videos', label: 'Videos' },
              { id: 'hdr', label: 'HDR Videos' },
              { id: 'live', label: 'Live Photos' },
            ].map((m) => (
              <button
                key={m.id}
                onClick={() => setMediaFilter(m.id)}
                className={`px-2.5 py-1 rounded-lg text-xs font-medium transition ${
                  mediaFilter === m.id ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                {m.label}
              </button>
            ))}
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-slate-800/80">
          {/* Global Age Threshold */}
          <div className="flex items-center gap-2 flex-wrap text-xs">
            <span className="text-slate-400">Global Age:</span>
            {[
              { days: 180, label: '6 Months' },
              { days: 365, label: '1 Year (Default)' },
              { days: 730, label: '2 Years' },
            ].map((opt) => (
              <button
                key={opt.days}
                onClick={() => setGlobalAgeDays(opt.days)}
                className={`px-2.5 py-1 rounded-lg border transition ${
                  globalAgeDays === opt.days
                    ? 'bg-indigo-500/20 border-indigo-500/40 text-indigo-300'
                    : 'bg-slate-900 border-slate-700 text-slate-400'
                }`}
              >
                {opt.label}
              </button>
            ))}
            <input
              type="number"
              min={0}
              value={globalAgeDays}
              onChange={(e) => setGlobalAgeDays(Math.max(0, Number(e.target.value)))}
              className="w-20 bg-slate-900 border border-slate-700 rounded-lg px-2 py-1 text-xs text-slate-200"
              title="Custom global age days"
            />
            <span className="text-slate-500">days</span>
          </div>

          {/* Inline Live Photo Age Override Pill */}
          <div className="flex items-center gap-2 text-xs bg-amber-500/10 border border-amber-500/25 px-3 py-1.5 rounded-xl">
            <Sparkles className="w-3.5 h-3.5 text-amber-400" />
            <span className="text-amber-200 font-medium">Live Photo Age:</span>
            <select
              value={liveAgeMode}
              onChange={(e) => setLiveAgeMode(e.target.value as any)}
              className="bg-slate-900 border border-slate-700 rounded-lg px-2 py-0.5 text-xs text-slate-200"
            >
              <option value="same_as_global">Same as Global ({globalAgeDays}d)</option>
              <option value="immediate">Immediate (0 days)</option>
              <option value="custom_days">Custom Days</option>
            </select>
            {liveAgeMode === 'custom_days' && (
              <input
                type="number"
                min={0}
                value={liveCustomDays}
                onChange={(e) => setLiveCustomDays(Math.max(0, Number(e.target.value)))}
                className="w-16 bg-slate-900 border border-slate-700 rounded-lg px-2 py-0.5 text-xs text-slate-200"
              />
            )}
          </div>
        </div>
      </div>

      {scanErrors.length > 0 && (
        <div className="p-3 rounded-xl bg-rose-500/10 border border-rose-500/30 text-xs text-rose-300 space-y-1">
          {scanErrors.map((e, idx) => (
            <div key={idx}>
              <strong>{e.user}:</strong> {e.error}
            </div>
          ))}
        </div>
      )}

      {/* Action Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2 text-xs text-slate-300">
          <span>
            <strong>{candidates.length}</strong> eligible · Live .MOV reclaimable:{' '}
            <strong className="text-amber-300">{formatBytes(liveMovBytes)}</strong>
          </span>
          {candidates.length > 0 && (
            <>
              <button onClick={() => selectFirstN(5)} className="btn-secondary py-1 px-2.5 text-xs">
                Select 5 to Test
              </button>
              <button
                onClick={() =>
                  setSelectedIds(
                    selectedIds.size === candidates.length
                      ? new Set()
                      : new Set(candidates.map((c) => c.id))
                  )
                }
                className="btn-secondary py-1 px-2.5 text-xs"
              >
                {selectedIds.size === candidates.length ? 'Clear All' : 'Select All'}
              </button>
            </>
          )}
          <div className="flex items-center border border-slate-700 rounded-lg overflow-hidden ml-2">
            <button
              onClick={() => setViewMode('grid')}
              className={`p-1.5 ${viewMode === 'grid' ? 'bg-indigo-600 text-white' : 'bg-slate-900 text-slate-400'}`}
            >
              <Grid className="w-3.5 h-3.5" />
            </button>
            <button
              onClick={() => setViewMode('list')}
              className={`p-1.5 ${viewMode === 'list' ? 'bg-indigo-600 text-white' : 'bg-slate-900 text-slate-400'}`}
            >
              <List className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          <button
            onClick={() => triggerRun(true, false)}
            disabled={selectedItems.length === 0}
            className="btn-secondary"
          >
            <ShieldCheck className="w-3.5 h-3.5 text-amber-400" /> Dry-Run ({selectedItems.length})
          </button>
          <button
            onClick={() => triggerRun(dryRun, true)}
            disabled={selectedItems.filter((i) => i.eligible_live_strip).length === 0}
            className="btn-secondary border-amber-500/40 text-amber-300 hover:bg-amber-500/15"
          >
            <Sparkles className="w-3.5 h-3.5" /> Strip Live Photos Only (
            {selectedItems.filter((i) => i.eligible_live_strip).length})
          </button>
          <button
            onClick={() => triggerRun(dryRun, false)}
            disabled={selectedItems.length === 0}
            className="btn-primary"
          >
            <Play className="w-3.5 h-3.5" /> {dryRun ? 'Run Dry-Run' : 'Run Optimization'} (
            {selectedItems.length})
          </button>
        </div>
      </div>

      {/* Results Grid or List */}
      {candidates.length === 0 ? (
        <div className="glass-card p-12 text-center text-sm text-slate-500">
          Configure an Immich Instance &amp; user in Settings and click <strong>Scan Internal Assets</strong> to preview eligible media.
        </div>
      ) : viewMode === 'grid' ? (
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 xl:grid-cols-5 gap-3">
          {candidates.map((c) => {
            const checked = selectedIds.has(c.id);
            return (
              <div
                key={c.id}
                onClick={() => toggleOne(c.id)}
                className={`glass-card overflow-hidden cursor-pointer transition border ${
                  checked ? 'border-indigo-500 ring-2 ring-indigo-500/30' : 'border-slate-800 hover:border-slate-700'
                }`}
              >
                <div className="aspect-square bg-slate-900 relative overflow-hidden">
                  <img
                    src={`/api/internal/thumbnail/${c.user_id}/${c.id}`}
                    alt={c.filename}
                    loading="lazy"
                    className="w-full h-full object-cover"
                  />
                  <div className="absolute top-2 left-2">
                    {checked ? (
                      <CheckSquare className="w-5 h-5 text-indigo-400 bg-slate-950/80 rounded" />
                    ) : (
                      <Square className="w-5 h-5 text-slate-300 bg-slate-950/60 rounded" />
                    )}
                  </div>
                  {c.is_live_photo && (
                    <span className="absolute bottom-2 left-2 px-2 py-0.5 rounded-full bg-amber-500/90 text-slate-950 text-[10px] font-bold">
                      LIVE · {formatBytes(c.live_photo_video_size || 0)} .MOV
                    </span>
                  )}
                  {c.is_android_motion_photo && (
                    <span className="absolute bottom-2 left-2 px-2 py-0.5 rounded-full bg-emerald-500/90 text-slate-950 text-[10px] font-bold">
                      MOTION .MP.JPG
                    </span>
                  )}
                  {c.is_hdr && (
                    <span className="absolute top-2 right-2 px-1.5 py-0.5 rounded bg-cyan-500/90 text-slate-950 text-[10px] font-bold">
                      HDR
                    </span>
                  )}
                  {(c.is_stacked || c.has_sidecar) && (
                    <span className="absolute bottom-2 right-2 px-1.5 py-0.5 rounded bg-slate-950/80 text-indigo-300 text-[9px] font-semibold">
                      {c.is_stacked ? 'STACK' : ''} {c.has_sidecar ? 'XMP' : ''}
                    </span>
                  )}
                </div>
                <div className="p-2.5 space-y-1">
                  <p className="text-xs font-medium text-slate-200 truncate">{c.filename}</p>
                  <div className="flex justify-between items-center text-[11px] text-slate-400">
                    <span>
                      {instances.length > 1 && c.instance_name ? `${c.instance_name} · ` : ''}
                      {c.user_name} {c.rating ? `· ★${c.rating}` : ''}
                    </span>
                    <div className="flex items-center gap-1.5">
                      <span>{formatBytes(c.size_bytes)}</span>
                      {onVisualCompare && (
                        <button
                          onClick={(e) => {
                            e.stopPropagation();
                            onVisualCompare(c, profileId);
                          }}
                          className="text-[10px] text-indigo-300 hover:text-indigo-200 underline"
                        >
                          Test
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        <div className="glass-card overflow-x-auto">
          <table className="w-full text-xs text-left">
            <thead className="border-b border-slate-800 text-slate-400">
              <tr>
                <th className="p-3 w-8" />
                <th className="p-3">Filename</th>
                <th className="p-3">User</th>
                <th className="p-3">Type</th>
                <th className="p-3">Age</th>
                <th className="p-3">Size</th>
                <th className="p-3">Live Photo</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {candidates.map((c) => (
                <tr
                  key={c.id}
                  onClick={() => toggleOne(c.id)}
                  className="hover:bg-slate-800/40 cursor-pointer"
                >
                  <td className="p-3">
                    <input type="checkbox" checked={selectedIds.has(c.id)} readOnly />
                  </td>
                  <td className="p-3 font-medium text-slate-200">{c.filename}</td>
                  <td className="p-3 text-slate-400">{c.user_name}</td>
                  <td className="p-3 uppercase text-slate-300">
                    {c.media_type} {c.is_hdr ? '· HDR' : ''}
                  </td>
                  <td className="p-3 text-slate-400">{c.age_days}d</td>
                  <td className="p-3 text-slate-300">{formatBytes(c.size_bytes)}</td>
                  <td className="p-3">
                    {c.is_live_photo ? (
                      <span className="px-2 py-0.5 rounded-full bg-amber-500/15 text-amber-300 border border-amber-500/30">
                        Reclaim {formatBytes(c.live_photo_video_size || 0)}
                      </span>
                    ) : (
                      '—'
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};
