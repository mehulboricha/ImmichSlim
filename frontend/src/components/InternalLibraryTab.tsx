import React, { useEffect, useMemo, useState } from 'react';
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
  XCircle,
} from 'lucide-react';
import { formatBytes } from '../api/client';
import { LibraryControls, PaginationBar } from './LibraryPagination';
import { filterAndSortCandidates, type SortMode } from '../utils/libraryView';
import type {
  CandidateItem,
  ConversionProfile,
  ImmichInstanceConfig,
  InstanceLoadReading,
  ScanState,
} from '../types';

interface InternalLibraryTabProps {
  instances: ImmichInstanceConfig[];
  profiles: ConversionProfile[];
  activeProfileId: string;
  dryRun: boolean;
  scanState: ScanState;
  instanceLoads?: InstanceLoadReading[];
  selectedInstance: string;
  onSelectInstance: (id: string) => void;
  selectedUser: string;
  onSelectUser: (id: string) => void;
  mediaFilter: string;
  onSelectMediaFilter: (f: string) => void;
  includePreviouslySkipped: boolean;
  onToggleIncludePreviouslySkipped: (v: boolean) => void;
  selectedIds: Set<string>;
  onChangeSelectedIds: React.Dispatch<React.SetStateAction<Set<string>>>;
  onStartScan: () => void;
  onCancelScan: () => void;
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
  scanState,
  instanceLoads,
  selectedInstance,
  onSelectInstance,
  selectedUser,
  onSelectUser,
  mediaFilter,
  onSelectMediaFilter,
  includePreviouslySkipped,
  onToggleIncludePreviouslySkipped,
  selectedIds,
  onChangeSelectedIds,
  onStartScan,
  onCancelScan,
  onStartJob,
  onRequireLiveConfirm,
  onVisualCompare,
}) => {
  const [viewMode, setViewMode] = useState<'grid' | 'list'>('grid');
  const [searchQuery, setSearchQuery] = useState('');
  const [sortMode, setSortMode] = useState<SortMode>('size_desc');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(50);

  const loading = scanState.running;
  const candidates = scanState.candidates || [];
  const filteredCandidates = useMemo(
    () => filterAndSortCandidates(candidates, searchQuery, sortMode),
    [candidates, searchQuery, sortMode]
  );
  const totalPages = Math.max(1, Math.ceil(filteredCandidates.length / pageSize));
  const safePage = Math.min(page, totalPages);
  const pagedCandidates = useMemo(
    () => filteredCandidates.slice((safePage - 1) * pageSize, safePage * pageSize),
    [filteredCandidates, safePage, pageSize]
  );

  useEffect(() => {
    setPage(1);
  }, [searchQuery, sortMode, candidates.length]);

  const scanErrors = scanState.errors || [];
  const liveMovBytes = scanState.live_mov_reclaimable_bytes || 0;
  const activeScanLoad = scanState.current_instance_id
    ? (instanceLoads || []).find((l) => l.instance_id === scanState.current_instance_id && l.enabled)
    : undefined;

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
  const effectiveProfileId = '__instance__';

  const getItemProfile = (c?: CandidateItem): ConversionProfile | undefined => {
    const inst = c ? instances.find((i) => i.id === c.instance_id) : undefined;
    if (inst?.profile_override) return inst.profile_override;
    const pid = inst?.active_profile_id || activeProfileId;
    return profiles.find((p) => p.id === pid) || profiles[0];
  };

  const toggleOne = (id: string) => {
    onChangeSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const selectFirstN = (n: number) => {
    onChangeSelectedIds(new Set(filteredCandidates.slice(0, n).map((c) => c.id)));
  };

  const selectedItems =
    selectedIds.size > 0 ? filteredCandidates.filter((c) => selectedIds.has(c.id)) : filteredCandidates;

  const triggerRun = (runDry: boolean, stripLiveOnly: boolean) => {
    if (selectedItems.length === 0) return;
    const needsLiveConfirm = selectedItems.some((item) => {
      const prof = getItemProfile(item);
      return (stripLiveOnly || prof?.live_photo.policy === 'strip') && !prof?.live_photo.strip_confirmed;
    });

    const launch = () =>
      onStartJob({
        items: selectedItems,
        profileId: effectiveProfileId,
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
        </div>

        <div className="flex items-center gap-2">
          {loading && (
            <button onClick={onCancelScan} className="btn-secondary text-rose-300 border-rose-500/30">
              <XCircle className="w-3.5 h-3.5" /> Cancel Scan
            </button>
          )}
          <button onClick={onStartScan} disabled={loading} className="btn-primary">
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            {loading ? 'Scanning in Background...' : 'Scan Internal Assets'}
          </button>
        </div>
      </div>

      {loading && (
        <div className="p-3.5 rounded-xl bg-indigo-500/10 border border-indigo-500/30 text-xs text-indigo-200 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <RefreshCw className="w-4 h-4 animate-spin text-indigo-400 shrink-0" />
            <span>
              {scanState.message || 'Scanning internal assets in background...'} (continues even if you switch pages)
            </span>
          </div>
          <div className="flex items-center gap-3 flex-wrap">
            {activeScanLoad && (
              <span
                className={`px-2.5 py-1 rounded-lg border text-[11px] font-medium ${
                  activeScanLoad.reading.status === 'red'
                    ? 'bg-rose-500/15 border-rose-500/40 text-rose-200'
                    : activeScanLoad.reading.status === 'amber'
                    ? 'bg-amber-500/15 border-amber-500/40 text-amber-200'
                    : 'bg-emerald-500/15 border-emerald-500/40 text-emerald-200'
                }`}
              >
                {activeScanLoad.instance_name} Load:{' '}
                <strong>
                  {activeScanLoad.reading.load_1m !== null ? activeScanLoad.reading.load_1m.toFixed(2) : '—'}
                </strong>{' '}
                / {activeScanLoad.threshold.toFixed(1)}
              </span>
            )}
            {scanState.total_targets > 0 && (
              <span className="font-mono text-[11px] text-indigo-300">
                {scanState.completed_targets}/{scanState.total_targets} targets · {candidates.length} found
              </span>
            )}
          </div>
        </div>
      )}

      {/* Instance First -> Then User -> Media Filter */}
      <div className="glass-card p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="space-y-2.5 flex-1 min-w-[260px]">
            {/* Step 1: Immich Instance Selection */}
            <div className="flex items-center gap-1.5 flex-wrap">
              <span className="text-xs text-slate-400 font-medium mr-1">Instance:</span>
              {instances.length === 0 ? (
                <span className="text-xs text-amber-300">No Immich Instances configured in Settings</span>
              ) : (
                <>
                  <button
                    onClick={() => {
                      onSelectInstance('all');
                      onSelectUser('all');
                    }}
                    className={`px-3 py-1 rounded-full text-xs font-medium transition ${
                      selectedInstance === 'all'
                        ? 'bg-cyan-600 text-white'
                        : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
                    }`}
                  >
                    All Instances ({enabledInstances.length})
                  </button>
                  {instances.map((inst) => (
                    <button
                      key={inst.id}
                      onClick={() => {
                        onSelectInstance(inst.id);
                        onSelectUser('all');
                      }}
                      className={`px-3 py-1 rounded-full text-xs font-medium transition ${
                        selectedInstance === inst.id
                          ? 'bg-cyan-600 text-white'
                          : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
                      }`}
                    >
                      {inst.name}
                    </button>
                  ))}
                </>
              )}
            </div>

            {/* Step 2: User Selection (scoped to selected Instance) */}
            <div className="flex items-center gap-1.5 flex-wrap pt-2 border-t border-slate-800/70">
              <span className="text-xs text-slate-400 font-medium mr-1">User:</span>
              <button
                onClick={() => onSelectUser('all')}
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
                  onClick={() => onSelectUser(u.id)}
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
          </div>

          {/* Media Type Filter & Skip Toggle */}
          <div className="flex flex-col items-end gap-2">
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
                  onClick={() => onSelectMediaFilter(m.id)}
                  className={`px-2.5 py-1 rounded-lg text-xs font-medium transition ${
                    mediaFilter === m.id ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  {m.label}
                </button>
              ))}
            </div>
            <label
              className="flex items-center gap-1.5 text-[11px] text-slate-400 cursor-pointer select-none"
              title="By default, files already converted or skipped under current settings are hidden on scan."
            >
              <input
                type="checkbox"
                checked={includePreviouslySkipped}
                onChange={(e) => onToggleIncludePreviouslySkipped(e.target.checked)}
              />
              Show previously skipped files
            </label>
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

      {/* Action Bar & Search / Sort */}
      <div className="glass-card p-3.5 space-y-3">
        <LibraryControls
          search={searchQuery}
          onSearchChange={setSearchQuery}
          sortMode={sortMode}
          onSortChange={setSortMode}
          totalFiltered={filteredCandidates.length}
          selectedCount={selectedIds.size}
          onSelectTopN={selectFirstN}
          allFilteredSelected={
            filteredCandidates.length > 0 && filteredCandidates.every((c) => selectedIds.has(c.id))
          }
          onToggleSelectAll={() =>
            onChangeSelectedIds(
              filteredCandidates.length > 0 && filteredCandidates.every((c) => selectedIds.has(c.id))
                ? new Set()
                : new Set(filteredCandidates.map((c) => c.id))
            )
          }
          onClearSelection={() => onChangeSelectedIds(new Set())}
        />

        <div className="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-slate-800/70">
          <div className="flex items-center gap-2 text-xs text-slate-300">
            <span>
              <strong>{filteredCandidates.length}</strong>
              {filteredCandidates.length !== candidates.length ? ` of ${candidates.length}` : ''} eligible
              {(scanState.skipped_history_count || 0) > 0 && (
                <span className="text-slate-400">
                  {' '}
                  (<strong>{scanState.skipped_history_count}</strong> previously done/skipped hidden)
                </span>
              )}{' '}
              · Live .MOV reclaimable:{' '}
              <strong className="text-amber-300">{formatBytes(liveMovBytes)}</strong>
            </span>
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
      </div>

      {/* Results Grid or List */}
      {filteredCandidates.length === 0 ? (
        <div className="glass-card p-12 text-center text-sm text-slate-500">
          {candidates.length === 0
            ? 'Configure an Immich Instance & user in Settings and click Scan Internal Assets to preview eligible media.'
            : 'No assets match your search filter.'}
        </div>
      ) : viewMode === 'grid' ? (
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 xl:grid-cols-5 gap-3">
          {pagedCandidates.map((c) => {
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
                  {c.previously_skipped && (
                    <span
                      title={c.skip_reason || 'Previously skipped with same settings'}
                      className="absolute bottom-2 left-2 px-2 py-0.5 rounded-full bg-amber-500/90 text-slate-950 text-[10px] font-bold"
                    >
                      PREV SKIPPED
                    </span>
                  )}
                  {c.is_live_photo && !c.previously_skipped && (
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
                            onVisualCompare(c, effectiveProfileId);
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
              {pagedCandidates.map((c) => (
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

      <PaginationBar
        page={safePage}
        pageSize={pageSize}
        totalItems={filteredCandidates.length}
        onPageChange={setPage}
        onPageSizeChange={(s) => {
          setPageSize(s);
          setPage(1);
        }}
      />
    </div>
  );
};
