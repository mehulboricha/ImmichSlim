import React, { useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  FolderOpen,
  FolderTree,
  Play,
  RefreshCw,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import { api, formatBytes } from '../api/client';
import type { CandidateItem, ConversionProfile, ExternalSourceConfig, ImmichInstanceConfig } from '../types';

interface ExternalLibraryTabProps {
  sources: ExternalSourceConfig[];
  instances: ImmichInstanceConfig[];
  profiles: ConversionProfile[];
  activeProfileId: string;
  dryRun: boolean;
  onToggleExclusion: (sourceId: string, folderName: string) => void;
  onStartJob: (opts: {
    items: CandidateItem[];
    profileId: string;
    dryRun: boolean;
    stripLiveOnly: boolean;
    triggerExternalScan: boolean;
    sourceName: string;
  }) => void;
  onRequireLiveConfirm: (action: () => void) => void;
  onVisualCompare?: (item: CandidateItem, profileId: string) => void;
}

export const ExternalLibraryTab: React.FC<ExternalLibraryTabProps> = ({
  sources,
  instances,
  profiles,
  activeProfileId,
  dryRun,
  onToggleExclusion,
  onStartJob,
  onRequireLiveConfirm,
  onVisualCompare,
}) => {
  const [selectedSourceId, setSelectedSourceId] = useState(sources[0]?.id || 'all');
  const [mediaFilter, setMediaFilter] = useState('all');
  const [globalAgeDays, setGlobalAgeDays] = useState(365);
  const [liveAgeMode, setLiveAgeMode] = useState<'same_as_global' | 'immediate' | 'custom_days'>('same_as_global');
  const [liveCustomDays, setLiveCustomDays] = useState(30);
  const [profileId, setProfileId] = useState(instances.length > 0 ? '__instance__' : activeProfileId);
  const [triggerScan, setTriggerScan] = useState(true);
  const [tree, setTree] = useState<any[]>([]);
  const [candidates, setCandidates] = useState<CandidateItem[]>([]);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [loading, setLoading] = useState(false);
  const [errors, setErrors] = useState<any[]>([]);
  const [trashOpen, setTrashOpen] = useState(false);
  const [trashItems, setTrashItems] = useState<any[]>([]);
  const [trashBytes, setTrashBytes] = useState(0);
  const [trashMsg, setTrashMsg] = useState('');

  const activeSource = sources.find((s) => s.id === selectedSourceId) || sources[0];
  const selectedProfile = profiles.find((p) => p.id === profileId) || profiles[0];

  const loadTrash = async () => {
    if (!activeSource) return;
    setTrashMsg('');
    try {
      const res = await api.listExternalTrash(activeSource.id);
      setTrashItems(res.items || []);
      setTrashBytes(res.total_bytes || 0);
      setTrashOpen(true);
    } catch (err: any) {
      setTrashMsg(`Failed to read _ImmichSlim_Trash: ${err.message}`);
    }
  };

  const handleLoadTree = async () => {
    if (!activeSource) return;
    try {
      const nodes = await api.getExternalTree(activeSource.id);
      setTree(nodes || []);
    } catch (err: any) {
      setErrors([{ source: activeSource.name, error: err.message }]);
    }
  };

  const handleScan = async () => {
    setLoading(true);
    setErrors([]);
    try {
      const res = await api.scanExternal({
        source_id: selectedSourceId || 'all',
        media_filter: mediaFilter,
        global_age_days: globalAgeDays,
        live_age_mode: liveAgeMode,
        live_custom_days: liveCustomDays,
        profile_id: profileId,
      });
      setCandidates(res.candidates || []);
      setErrors(res.errors || []);
      setSelectedIds(new Set());
    } catch (err: any) {
      setErrors([{ source: 'Scan', error: err.message }]);
    } finally {
      setLoading(false);
    }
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
        triggerExternalScan: triggerScan,
        sourceName: activeSource?.name || 'External Share',
      });

    if (needsLiveConfirm) onRequireLiveConfirm(launch);
    else launch();
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-white flex items-center gap-2">
            <FolderOpen className="w-5 h-5 text-cyan-400" /> External Library (SMB / Mounted Volume)
          </h1>
          <p className="text-xs text-slate-400">
            Double-verified Live Photo pairing + ffprobe duration safety guard · Safe mirror trash (_ImmichSlim_Trash)
          </p>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          <select
            value={selectedSourceId}
            onChange={(e) => setSelectedSourceId(e.target.value)}
            className="input-field w-auto py-1.5 text-xs"
          >
            <option value="all">All Enabled Sources ({sources.filter((s) => s.enabled).length})</option>
            {sources.map((s) => {
              const linked = instances.find((inst) => inst.id === s.immich_instance_id);
              return (
                <option key={s.id} value={s.id}>
                  {linked ? `[${linked.name}] ` : ''}
                  {s.name} ({s.source_type === 'smb' ? `SMB: ${s.smb_host}` : s.volume_path})
                </option>
              );
            })}
          </select>

          <select
            value={profileId}
            onChange={(e) => setProfileId(e.target.value)}
            className="input-field w-auto py-1.5 text-xs"
          >
            {instances.length > 0 && (
              <option value="__instance__">Profile: Auto (Instance / Global)</option>
            )}
            {profiles.map((p) => (
              <option key={p.id} value={p.id}>
                Profile: {p.name}
              </option>
            ))}
          </select>

          <button onClick={handleLoadTree} className="btn-secondary">
            <FolderTree className="w-3.5 h-3.5" /> Browse Folders
          </button>

          <button onClick={loadTrash} disabled={!activeSource} className="btn-secondary">
            Review _ImmichSlim_Trash
          </button>

          <button onClick={handleScan} disabled={loading} className="btn-primary">
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            {loading ? 'Scanning...' : 'Scan External Source'}
          </button>
        </div>
      </div>

      {/* Filters & Age Controls */}
      <div className="glass-card p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-1 bg-slate-900/90 p-1 rounded-xl border border-slate-800">
            {[
              { id: 'all', label: 'All' },
              { id: 'photos', label: 'Photos' },
              { id: 'videos', label: 'Videos' },
              { id: 'live', label: 'Live Photos (Double-Verified .MOV)' },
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

          <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              checked={triggerScan}
              onChange={(e) => setTriggerScan(e.target.checked)}
              className="rounded accent-indigo-500"
            />
            Trigger Immich External Scan after batch
          </label>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-slate-800/80">
          <div className="flex items-center gap-2 flex-wrap text-xs">
            <span className="text-slate-400">Global Age:</span>
            {[180, 365, 730].map((d) => (
              <button
                key={d}
                onClick={() => setGlobalAgeDays(d)}
                className={`px-2.5 py-1 rounded-lg border ${
                  globalAgeDays === d
                    ? 'bg-indigo-500/20 border-indigo-500/40 text-indigo-300'
                    : 'bg-slate-900 border-slate-700 text-slate-400'
                }`}
              >
                {d === 180 ? '6 Months' : d === 365 ? '1 Year (Default)' : '2 Years'}
              </button>
            ))}
            <input
              type="number"
              min={0}
              value={globalAgeDays}
              onChange={(e) => setGlobalAgeDays(Math.max(0, Number(e.target.value)))}
              className="w-20 bg-slate-900 border border-slate-700 rounded-lg px-2 py-1 text-xs text-slate-200"
            />
          </div>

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

      {/* Interactive Folder Tree with Exclusion Toggles */}
      {tree.length > 0 && activeSource && (
        <div className="glass-card p-4 space-y-2">
          <div className="text-xs font-semibold text-slate-300">
            Folder Tree ({activeSource.name}) — click a folder badge to toggle exclusion
          </div>
          <div className="flex flex-wrap gap-2">
            {tree.map((node) => {
              const excluded = activeSource.exclusions.includes(node.name);
              return (
                <button
                  key={node.rel_path}
                  onClick={() => onToggleExclusion(activeSource.id, node.name)}
                  className={`px-2.5 py-1 rounded-lg border text-xs transition ${
                    excluded
                      ? 'bg-rose-500/15 border-rose-500/40 text-rose-300 line-through'
                      : 'bg-slate-800/80 border-slate-700 text-slate-200 hover:border-indigo-500/50'
                  }`}
                >
                  {node.name} {excluded ? '(Excluded)' : ''}
                </button>
              );
            })}
          </div>
        </div>
      )}

      {trashOpen && activeSource && (
        <div className="glass-card p-4 space-y-3 border-amber-500/30">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div>
              <strong className="text-white">_ImmichSlim_Trash Manager ({activeSource.name})</strong> ·{' '}
              <span className="text-amber-300">
                {trashItems.length} files · {formatBytes(trashBytes)}
              </span>
            </div>
            <div className="flex items-center gap-2">
              <button
                onClick={async () => {
                  const res = await api.purgeExternalTrash(activeSource.id, 30);
                  setTrashMsg(`Purged ${res.deleted_files} files older than 30 days (${formatBytes(res.freed_bytes)} freed)`);
                  await loadTrash();
                }}
                className="btn-secondary text-amber-300 py-1 px-2.5 text-xs"
              >
                Purge &gt; 30 Days
              </button>
              <button
                onClick={async () => {
                  const res = await api.purgeExternalTrash(activeSource.id, null);
                  setTrashMsg(`Purged all ${res.deleted_files} files (${formatBytes(res.freed_bytes)} freed)`);
                  await loadTrash();
                }}
                className="btn-secondary text-rose-300 py-1 px-2.5 text-xs"
              >
                Empty Trash
              </button>
              <button onClick={() => setTrashOpen(false)} className="text-slate-400 hover:text-white text-xs">
                Close
              </button>
            </div>
          </div>
          {trashMsg && <p className="text-xs text-emerald-300">{trashMsg}</p>}
          {trashItems.length === 0 ? (
            <p className="text-xs text-slate-500">_ImmichSlim_Trash is empty.</p>
          ) : (
            <div className="max-h-48 overflow-y-auto divide-y divide-slate-800 text-xs">
              {trashItems.slice(0, 100).map((t) => (
                <div key={t.rel_path} className="py-1.5 flex items-center justify-between gap-2">
                  <span className="font-mono text-[11px] text-slate-300 truncate">{t.rel_path}</span>
                  <div className="flex items-center gap-3 shrink-0">
                    <span className="text-slate-400">
                      {t.age_days}d · {formatBytes(t.size_bytes)}
                    </span>
                    <button
                      onClick={async () => {
                        await api.restoreExternalTrash(activeSource.id, [t.rel_path]);
                        setTrashMsg(`Restored ${t.rel_path}`);
                        await loadTrash();
                      }}
                      className="text-cyan-300 hover:underline"
                    >
                      Restore
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {errors.length > 0 && (
        <div className="p-3 rounded-xl bg-rose-500/10 border border-rose-500/30 text-xs text-rose-300">
          {errors.map((e, i) => (
            <div key={i}>
              <strong>{e.source}:</strong> {e.error}
            </div>
          ))}
        </div>
      )}

      {/* Action Buttons */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="text-xs text-slate-400">
          Found <strong className="text-slate-200">{candidates.length}</strong> items ·{' '}
          <strong className="text-emerald-400">
            {candidates.filter((c) => c.live_verified).length} Double-Verified Live .MOV
          </strong>{' '}
          ·{' '}
          <strong className="text-amber-400">
            {candidates.filter((c) => c.safety_warning).length} Safety Warnings
          </strong>
        </div>

        <div className="flex items-center gap-2">
          <button
            onClick={() => triggerRun(true, false)}
            disabled={selectedItems.length === 0}
            className="btn-secondary"
          >
            <ShieldCheck className="w-3.5 h-3.5 text-amber-400" /> Dry-Run ({selectedItems.length})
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

      {/* Queue Table with Double-Safety Indicators */}
      <div className="glass-card overflow-x-auto">
        <table className="w-full text-xs text-left">
          <thead className="border-b border-slate-800 text-slate-400">
            <tr>
              <th className="p-3 w-8">
                <input
                  type="checkbox"
                  checked={candidates.length > 0 && selectedIds.size === candidates.length}
                  onChange={() =>
                    setSelectedIds(
                      selectedIds.size === candidates.length
                        ? new Set()
                        : new Set(candidates.map((c) => c.id))
                    )
                  }
                />
              </th>
              <th className="p-3">Path</th>
              <th className="p-3">Type</th>
              <th className="p-3">Age</th>
              <th className="p-3">Size</th>
              <th className="p-3">Live Photo Double-Safety Verification</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/70">
            {candidates.length === 0 ? (
              <tr>
                <td colSpan={6} className="p-10 text-center text-slate-500">
                  No scanned items yet. Configure a Mounted Volume or SMB share in Settings and click Scan.
                </td>
              </tr>
            ) : (
              candidates.map((c) => (
                <tr key={c.id} className="hover:bg-slate-800/40">
                  <td className="p-3">
                    <input
                      type="checkbox"
                      checked={selectedIds.has(c.id)}
                      onChange={() => {
                        setSelectedIds((prev) => {
                          const next = new Set(prev);
                          if (next.has(c.id)) next.delete(c.id);
                          else next.add(c.id);
                          return next;
                        });
                      }}
                    />
                  </td>
                  <td className="p-3 font-mono text-[11px] text-slate-200">{c.original_path}</td>
                  <td className="p-3 uppercase text-slate-300">{c.media_type}</td>
                  <td className="p-3 text-slate-400">{c.age_days}d</td>
                  <td className="p-3 text-slate-300">{formatBytes(c.size_bytes)}</td>
                  <td className="p-3">
                    {c.live_verified ? (
                      <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-emerald-500/15 border border-emerald-500/30 text-emerald-300">
                        <CheckCircle2 className="w-3.5 h-3.5" />
                        {c.safety_badge}
                      </span>
                    ) : c.safety_warning ? (
                      <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-amber-500/15 border border-amber-500/30 text-amber-300">
                        <AlertTriangle className="w-3.5 h-3.5" />
                        {c.safety_warning}
                      </span>
                    ) : (
                      <span className="text-slate-500">—</span>
                    )}
                    {onVisualCompare && (
                      <button
                        onClick={() => onVisualCompare(c, profileId)}
                        className="ml-2 text-[11px] text-indigo-300 hover:underline"
                      >
                        Visual Test
                      </button>
                    )}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};
