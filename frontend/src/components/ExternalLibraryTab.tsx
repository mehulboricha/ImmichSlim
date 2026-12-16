import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  CopyCheck,
  FolderOpen,
  Play,
  RefreshCw,
  ShieldCheck,
  Trash2,
  XCircle,
} from 'lucide-react';
import { api, formatBytes } from '../api/client';
import { LibraryControls, PaginationBar } from './LibraryPagination';
import { filterAndSortCandidates, type SortMode } from '../utils/libraryView';
import type {
  CandidateItem,
  ConversionProfile,
  ExternalSourceConfig,
  ImmichInstanceConfig,
  InstanceLoadReading,
  ScanState,
} from '../types';

interface ExternalLibraryTabProps {
  sources: ExternalSourceConfig[];
  instances: ImmichInstanceConfig[];
  profiles: ConversionProfile[];
  activeProfileId: string;
  dryRun: boolean;
  scanState: ScanState;
  instanceLoads?: InstanceLoadReading[];
  selectedSourceId: string;
  onSelectSourceId: (id: string) => void;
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
  scanState,
  instanceLoads,
  selectedSourceId,
  onSelectSourceId,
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
  const [searchQuery, setSearchQuery] = useState('');
  const [sortMode, setSortMode] = useState<SortMode>('size_desc');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(50);
  const [dupMsg, setDupMsg] = useState('');
  const [trashingDups, setTrashingDups] = useState(false);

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

  const errors = scanState.errors || [];
  const activeScanLoad = scanState.current_instance_id
    ? (instanceLoads || []).find((l) => l.instance_id === scanState.current_instance_id && l.enabled)
    : undefined;

  const activeSource = sources.find((s) => s.id === selectedSourceId) || sources[0];
  const effectiveProfileId = '__instance__';
  const itemKey = (c: CandidateItem) => `${c.source_id || 'ext'}::${c.id}`;

  const getItemProfile = (c?: CandidateItem): ConversionProfile | undefined => {
    const src = c ? sources.find((s) => s.id === c.source_id) : activeSource;
    const inst = src?.immich_instance_id
      ? instances.find((i) => i.id === src.immich_instance_id)
      : undefined;
    if (inst) {
      if (inst.profile_override) return inst.profile_override;
      return profiles.find((p) => p.id === (inst.active_profile_id || activeProfileId)) || profiles[0];
    }
    if (src?.profile_override) return src.profile_override;
    return profiles.find((p) => p.id === (src?.active_profile_id || activeProfileId)) || profiles[0];
  };

  const selectedItems =
    selectedIds.size > 0 ? filteredCandidates.filter((c) => selectedIds.has(itemKey(c))) : filteredCandidates;
  const duplicateTargets = selectedItems.filter((c) => c.duplicate_output_exists && c.source_id);

  const handleTrashDuplicates = async () => {
    if (duplicateTargets.length === 0) return;
    setTrashingDups(true);
    setDupMsg('');
    try {
      const res = await api.trashExternalDuplicates(
        duplicateTargets.map((d) => ({
          source_id: d.source_id || '',
          rel_path: d.original_path,
          duplicate_output_path: d.duplicate_output_path || '',
        }))
      );
      const errNote = res.errors?.length ? ` (${res.errors.length} errors)` : '';
      setDupMsg(`Moved ${res.moved_count} redundant original(s) to _ImmichSlim_Trash${errNote}`);
      onChangeSelectedIds(new Set());
    } catch (e: any) {
      setDupMsg(`Failed to move duplicates: ${e.message}`);
    } finally {
      setTrashingDups(false);
    }
  };

  const triggerRun = (runDry: boolean, stripLiveOnly: boolean) => {
    if (selectedItems.length === 0) return;
    const needsLiveConfirm = selectedItems.some((item) => {
      const prof = getItemProfile(item);
      return (stripLiveOnly || prof?.live_photo.policy === 'strip') && !prof?.live_photo.strip_confirmed;
    });
    const shouldTriggerScan =
      selectedSourceId === 'all'
        ? sources.some((s) => s.enabled && s.trigger_immich_scan)
        : Boolean(activeSource?.trigger_immich_scan);

    const launch = () =>
      onStartJob({
        items: selectedItems,
        profileId: effectiveProfileId,
        dryRun: runDry,
        stripLiveOnly,
        triggerExternalScan: shouldTriggerScan,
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
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          <select
            value={selectedSourceId}
            onChange={(e) => onSelectSourceId(e.target.value)}
            className="input-field w-auto py-1.5 text-xs"
          >
            <option value="all">All Enabled Sources ({sources.filter((s) => s.enabled).length})</option>
            {sources.map((s) => {
              const linked = instances.find((inst) => inst.id === s.immich_instance_id);
              return (
                <option key={s.id} value={s.id}>
                  {linked ? `[${linked.name}] ` : '[Standalone] '}
                  {s.name} ({s.source_type === 'smb' ? `SMB: ${s.smb_host}` : s.volume_path})
                </option>
              );
            })}
          </select>

          {loading && (
            <button onClick={onCancelScan} className="btn-secondary text-rose-300 border-rose-500/30">
              <XCircle className="w-3.5 h-3.5" /> Cancel Scan
            </button>
          )}

          <button onClick={onStartScan} disabled={loading} className="btn-primary">
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            {loading ? 'Scanning in Background...' : 'Scan External Source'}
          </button>
        </div>
      </div>

      {loading && (
        <div className="p-3.5 rounded-xl bg-cyan-500/10 border border-cyan-500/30 text-xs text-cyan-200 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <RefreshCw className="w-4 h-4 animate-spin text-cyan-400 shrink-0" />
            <span>
              {scanState.message || 'Scanning external sources in background...'} (continues even if you switch pages)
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
              <span className="font-mono text-[11px] text-cyan-300">
                {scanState.completed_targets}/{scanState.total_targets} sources · {candidates.length} found
              </span>
            )}
          </div>
        </div>
      )}

      {/* Media Type Filter */}
      <div className="glass-card p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-1 bg-slate-900/90 p-1 rounded-xl border border-slate-800">
            {[
              { id: 'all', label: 'All' },
              { id: 'photos', label: 'Photos' },
              { id: 'videos', label: 'Videos' },
              { id: 'live', label: 'Live Photos (Double-Verified .MOV)' },
              { id: 'duplicates', label: `Duplicate Pairs${(scanState.duplicate_count || 0) > 0 ? ` (${scanState.duplicate_count})` : ''}` },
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
          <div className="flex items-center gap-3 flex-wrap">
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
            <span className="text-[11px] text-slate-400">
              Profiles, Exclusions, Load Guard &amp; Post-Batch Scan are managed in Settings.
            </span>
          </div>
        </div>
      </div>

      {errors.length > 0 && (
        <div className="p-3 rounded-xl bg-rose-500/10 border border-rose-500/30 text-xs text-rose-300 space-y-1">
          {errors.map((e, i) => (
            <div key={i}>
              <strong>{e.source}:</strong> {e.error}
            </div>
          ))}
        </div>
      )}

      {/* Action Buttons & Search / Sort */}
      <div className="glass-card p-3.5 space-y-3">
        <LibraryControls
          search={searchQuery}
          onSearchChange={setSearchQuery}
          sortMode={sortMode}
          onSortChange={setSortMode}
          totalFiltered={filteredCandidates.length}
          selectedCount={selectedIds.size}
          onSelectTopN={(n) =>
            onChangeSelectedIds(new Set(filteredCandidates.slice(0, n).map(itemKey)))
          }
          allFilteredSelected={
            filteredCandidates.length > 0 && filteredCandidates.every((c) => selectedIds.has(itemKey(c)))
          }
          onToggleSelectAll={() =>
            onChangeSelectedIds(
              filteredCandidates.length > 0 && filteredCandidates.every((c) => selectedIds.has(itemKey(c)))
                ? new Set()
                : new Set(filteredCandidates.map(itemKey))
            )
          }
          onClearSelection={() => onChangeSelectedIds(new Set())}
        />

        <div className="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-slate-800/70">
          <div className="text-xs text-slate-400">
            Found <strong className="text-slate-200">{filteredCandidates.length}</strong>
            {filteredCandidates.length !== candidates.length ? ` of ${candidates.length}` : ''} items
            {(scanState.skipped_history_count || 0) > 0 && (
              <>
                {' '}
                (<strong>{scanState.skipped_history_count}</strong> previously done/skipped hidden)
              </>
            )}{' '}
            ·{' '}
            <strong className="text-emerald-400">
              {filteredCandidates.filter((c) => c.live_verified).length} Double-Verified Live .MOV
            </strong>{' '}
            ·{' '}
            <strong className="text-amber-400">
              {filteredCandidates.filter((c) => c.safety_warning).length} Safety Warnings
            </strong>
            {filteredCandidates.some((c) => c.duplicate_output_exists) && (
              <>
                {' '}
                ·{' '}
                <strong className="text-cyan-300">
                  {filteredCandidates.filter((c) => c.duplicate_output_exists).length} Duplicate Pairs
                </strong>
              </>
            )}
          </div>

          <div className="flex items-center gap-2 flex-wrap">
            {duplicateTargets.length > 0 && (
              <button
                onClick={handleTrashDuplicates}
                disabled={trashingDups}
                className="btn-secondary border-cyan-500/40 text-cyan-300 hover:bg-cyan-500/15"
              >
                <Trash2 className="w-3.5 h-3.5" />
                {trashingDups
                  ? 'Moving...'
                  : `Move ${duplicateTargets.length} Duplicate Original(s) to _ImmichSlim_Trash`}
              </button>
            )}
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

        {dupMsg && (
          <div className="text-xs text-cyan-200 bg-cyan-500/10 border border-cyan-500/30 rounded-lg px-3 py-2">
            {dupMsg}
          </div>
        )}
      </div>

      {/* Queue Table with Double-Safety Indicators */}
      <div className="glass-card overflow-x-auto">
        <table className="w-full text-xs text-left">
          <thead className="border-b border-slate-800 text-slate-400">
            <tr>
              <th className="p-3 w-8">
                <input
                  type="checkbox"
                  checked={
                    filteredCandidates.length > 0 &&
                    filteredCandidates.every((c) => selectedIds.has(itemKey(c)))
                  }
                  onChange={() =>
                    onChangeSelectedIds(
                      filteredCandidates.length > 0 &&
                        filteredCandidates.every((c) => selectedIds.has(itemKey(c)))
                        ? new Set()
                        : new Set(filteredCandidates.map(itemKey))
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
            {filteredCandidates.length === 0 ? (
              <tr>
                <td colSpan={6} className="p-10 text-center text-slate-500">
                  {candidates.length === 0
                    ? 'No scanned items yet. Configure a Mounted Volume or SMB share in Settings and click Scan.'
                    : 'No items match your search filter.'}
                </td>
              </tr>
            ) : (
              pagedCandidates.map((c) => {
                const key = itemKey(c);
                return (
                  <tr key={key} className="hover:bg-slate-800/40">
                    <td className="p-3">
                      <input
                        type="checkbox"
                        checked={selectedIds.has(key)}
                        onChange={() => {
                          onChangeSelectedIds((prev) => {
                            const next = new Set(prev);
                            if (next.has(key)) next.delete(key);
                            else next.add(key);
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
                      ) : c.duplicate_output_exists ? (
                        <span
                          title={`Target file already exists: ${c.duplicate_output_path || ''}`}
                          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-cyan-500/15 border border-cyan-500/30 text-cyan-300"
                        >
                          <CopyCheck className="w-3.5 h-3.5" />
                          Duplicate Exists: {c.duplicate_output_path?.split('/').pop()} (
                          {formatBytes(c.duplicate_output_size || 0)})
                        </span>
                      ) : c.previously_skipped ? (
                        <span
                          title={c.skip_reason || ''}
                          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-amber-500/15 border border-amber-500/30 text-amber-300"
                        >
                          Previously Skipped{c.skip_reason ? ` · ${c.skip_reason}` : ''}
                        </span>
                      ) : (
                        <span className="text-slate-500">—</span>
                      )}
                      {onVisualCompare && (
                        <button
                          onClick={() => onVisualCompare(c, effectiveProfileId)}
                          className="ml-2 text-[11px] text-indigo-300 hover:underline"
                        >
                          Visual Test
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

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
