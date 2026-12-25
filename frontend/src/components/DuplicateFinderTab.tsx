import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Cloud,
  Copy,
  Film,
  FolderOpen,
  Heart,
  Image as ImageIcon,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
  XCircle,
} from 'lucide-react';
import { api, formatBytes } from '../api/client';
import { PaginationBar } from './LibraryPagination';
import type {
  DuplicateGroup,
  DuplicateItem,
  ExternalSourceConfig,
  ImmichInstanceConfig,
  ScanState,
} from '../types';

interface DuplicateFinderTabProps {
  instances: ImmichInstanceConfig[];
  externalSources: ExternalSourceConfig[];
  scanState: ScanState;
  onStartScan: (opts: {
    source_keys: string[];
    match_mode: 'metadata' | 'exact' | 'smart' | 'immich_ml';
    match_same_name_size: boolean;
    match_optimized_suffix: boolean;
    match_diff_extension: boolean;
    scope: 'all' | 'same_source' | 'cross_source';
    include_immich_external: boolean;
  }) => void;
  onCancelScan: () => void;
  onTrashComplete?: () => void;
}

type DupScope = 'all' | 'same_source' | 'cross_source';
type DupSort = 'reclaim_desc' | 'copies_desc' | 'size_desc' | 'name_asc';

export const DuplicateFinderTab: React.FC<DuplicateFinderTabProps> = ({
  instances,
  externalSources,
  scanState,
  onStartScan,
  onCancelScan,
  onTrashComplete,
}) => {
  const availableSources = useMemo(() => {
    const out: {
      key: string;
      label: string;
      sub: string;
      kind: 'internal' | 'external';
      instanceId?: string;
    }[] = [];
    for (const inst of instances) {
      if (!inst.enabled) continue;
      for (const u of inst.users || []) {
        if (!u.enabled) continue;
        out.push({
          key: `user:${u.id}`,
          label: `${inst.name} · ${u.name}`,
          sub: inst.server_url,
          kind: 'internal',
          instanceId: inst.id,
        });
      }
    }
    for (const ext of externalSources) {
      if (!ext.enabled) continue;
      out.push({
        key: `ext:${ext.id}`,
        label: `External · ${ext.name}`,
        sub: ext.source_type === 'smb' ? `SMB ${ext.smb_host}/${ext.smb_share}` : ext.volume_path,
        kind: 'external',
      });
    }
    return out;
  }, [instances, externalSources]);

  const [selectedSourceKeys, setSelectedSourceKeys] = useState<string[]>([]);
  const [matchMode, setMatchMode] = useState<'metadata' | 'exact' | 'smart' | 'immich_ml'>('metadata');
  const [matchSameNameSize, setMatchSameNameSize] = useState(true);
  const [matchOptimizedSuffix, setMatchOptimizedSuffix] = useState(true);
  const [matchDiffExtension, setMatchDiffExtension] = useState(false);
  const [groupVerify, setGroupVerify] = useState<Record<string, { loading: boolean; allMatch?: boolean; text: string }>>({});
  const [scope, setScope] = useState<DupScope>('all');
  const [includeImmichExternal, setIncludeImmichExternal] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [sortMode, setSortMode] = useState<DupSort>('reclaim_desc');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [preferSourceKey, setPreferSourceKey] = useState<string>('');
  const [markedUids, setMarkedUids] = useState<Set<string>>(new Set());
  const [rescueMetadata, setRescueMetadata] = useState(true);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [allowDeleteAll, setAllowDeleteAll] = useState(false);
  const [trashing, setTrashing] = useState(false);
  const [actionMsg, setActionMsg] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => {
    if (selectedSourceKeys.length === 0 && availableSources.length > 0) {
      setSelectedSourceKeys(availableSources.map((s) => s.key));
    }
  }, [availableSources]);

  useEffect(() => {
    if (!preferSourceKey && availableSources.length > 0) {
      setPreferSourceKey(availableSources[0].key);
    }
  }, [availableSources, preferSourceKey]);

  const groups: DuplicateGroup[] = (scanState.candidates || []) as DuplicateGroup[];
  const extra = scanState.extra || {};
  const loading = scanState.running;

  // Prune any marked UIDs that no longer exist after scan refresh or trashing
  useEffect(() => {
    const valid = new Set<string>();
    for (const g of groups) {
      for (const it of g.items || []) valid.add(it.uid);
    }
    setMarkedUids((prev) => {
      let changed = false;
      const next = new Set<string>();
      for (const u of prev) {
        if (valid.has(u)) next.add(u);
        else changed = true;
      }
      return changed ? next : prev;
    });
  }, [groups]);

  const filteredGroups = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const list = groups.filter((g) => {
      if (scope === 'same_source' && !g.has_same_source_dup) return false;
      if (scope === 'cross_source' && !g.has_cross_source_dup) return false;
      if (q) {
        const hit = (g.items || []).some((it) =>
          `${it.filename} ${it.path} ${it.source_label}`.toLowerCase().includes(q)
        );
        if (!hit) return false;
      }
      return true;
    });

    list.sort((a, b) => {
      switch (sortMode) {
        case 'copies_desc':
          return b.copy_count - a.copy_count || b.reclaimable_bytes - a.reclaimable_bytes;
        case 'size_desc': {
          const sa = Math.max(0, ...(a.items || []).map((i) => i.size_bytes || 0));
          const sb = Math.max(0, ...(b.items || []).map((i) => i.size_bytes || 0));
          return sb - sa;
        }
        case 'name_asc':
          return (a.items?.[0]?.filename || '').localeCompare(b.items?.[0]?.filename || '');
        case 'reclaim_desc':
        default:
          return b.reclaimable_bytes - a.reclaimable_bytes || b.copy_count - a.copy_count;
      }
    });
    return list;
  }, [groups, scope, searchQuery, sortMode]);

  useEffect(() => {
    setPage(1);
  }, [scope, searchQuery, sortMode, groups.length]);

  const totalPages = Math.max(1, Math.ceil(filteredGroups.length / pageSize));
  const safePage = Math.min(page, totalPages);
  const pagedGroups = useMemo(
    () => filteredGroups.slice((safePage - 1) * pageSize, safePage * pageSize),
    [filteredGroups, safePage, pageSize]
  );

  const toggleSourceKey = (key: string) => {
    setSelectedSourceKeys((prev) =>
      prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key]
    );
  };

  const toggleMark = (uid: string) => {
    setMarkedUids((prev) => {
      const next = new Set(prev);
      if (next.has(uid)) next.delete(uid);
      else next.add(uid);
      return next;
    });
  };

  const applyKeepQualityPreset = (preset: 'best_quality' | 'smallest' | 'same_source_only' | 'prefer_source') => {
    const next = new Set<string>();
    for (const g of filteredGroups) {
      const items = g.items || [];
      if (items.length < 2) continue;

      if (preset === 'best_quality') {
        const keepUid = g.recommended_keep_uid || items[0].uid;
        for (const it of items) {
          if (it.uid !== keepUid) next.add(it.uid);
        }
      } else if (preset === 'smallest') {
        const sorted = [...items].sort((a, b) => (a.size_bytes || 0) - (b.size_bytes || 0));
        const keepUid = sorted[0].uid;
        for (const it of items) {
          if (it.uid !== keepUid) next.add(it.uid);
        }
      } else if (preset === 'prefer_source') {
        const preferred = items.filter((it) => it.source_key === preferSourceKey);
        const keepUid = preferred.length > 0 ? preferred[0].uid : items[0].uid;
        for (const it of items) {
          if (it.uid !== keepUid) next.add(it.uid);
        }
      } else if (preset === 'same_source_only') {
        // Inside each source_key in this group, keep the 1st (highest quality) copy and mark only extra copies
        const seenPerSource = new Set<string>();
        for (const it of items) {
          if (seenPerSource.has(it.source_key)) next.add(it.uid);
          else seenPerSource.add(it.source_key);
        }
      }
    }
    setMarkedUids(next);
  };

  const markedItems: DuplicateItem[] = useMemo(() => {
    const out: DuplicateItem[] = [];
    for (const g of groups) {
      for (const it of g.items || []) {
        if (markedUids.has(it.uid)) out.push(it);
      }
    }
    return out;
  }, [groups, markedUids]);

  const markedInternalCount = markedItems.filter((i) => i.source_kind === 'internal').length;
  const markedExternalCount = markedItems.filter((i) => i.source_kind === 'external').length;
  const markedBytes = markedItems.reduce((acc, i) => acc + (i.size_bytes || 0), 0);

  const zeroSurvivorGroups = useMemo(
    () =>
      groups.filter((g) => {
        const items = g.items || [];
        return items.length > 0 && items.every((it) => markedUids.has(it.uid));
      }),
    [groups, markedUids]
  );

  const handleConfirmTrash = async () => {
    if (markedItems.length === 0) return;
    if (zeroSurvivorGroups.length > 0 && !allowDeleteAll) return;
    setTrashing(true);
    setActionMsg(null);
    try {
      const res = await api.trashDuplicates({
        selections: markedItems,
        groups,
        rescue_metadata: rescueMetadata,
        allow_delete_all: allowDeleteAll,
      });
      const rescuedNote = res.rescued_count > 0 ? ` · rescued ${res.rescued_count} album/favorite link(s)` : '';
      const errNote = res.errors?.length ? ` (${res.errors.length} errors)` : '';
      setActionMsg({
        ok: res.ok,
        text: `Moved ${res.trashed_count} duplicate(s) to Trash (${formatBytes(res.freed_bytes)} reclaimed${rescuedNote})${errNote}`,
      });
      setConfirmOpen(false);
      setAllowDeleteAll(false);
      onTrashComplete?.();
    } catch (e: any) {
      setActionMsg({ ok: false, text: e.message || 'Failed to move duplicates to Trash' });
    } finally {
      setTrashing(false);
    }
  };

  return (
    <div className="space-y-5">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-white flex items-center gap-2">
            <Copy className="w-5 h-5 text-indigo-400" /> Duplicate Finder
          </h1>
          <p className="text-xs text-slate-400">
            Find identical or re-encoded duplicate copies across multiple Immich users, instances, and Samba / Mounted libraries
          </p>
        </div>

        <div className="flex items-center gap-2">
          {loading && (
            <button onClick={onCancelScan} className="btn-secondary text-rose-300 border-rose-500/30">
              <XCircle className="w-3.5 h-3.5" /> Cancel Scan
            </button>
          )}
          <button
            disabled={
              loading ||
              selectedSourceKeys.length === 0 ||
              (matchMode === 'metadata' && !matchSameNameSize && !matchOptimizedSuffix && !matchDiffExtension)
            }
            onClick={() => {
              setActionMsg(null);
              setGroupVerify({});
              onStartScan({
                source_keys: selectedSourceKeys,
                match_mode: matchMode,
                match_same_name_size: matchSameNameSize,
                match_optimized_suffix: matchOptimizedSuffix,
                match_diff_extension: matchDiffExtension,
                scope: 'all',
                include_immich_external: includeImmichExternal,
              });
            }}
            className="btn-primary"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            {loading ? 'Scanning Duplicates...' : 'Scan Selected Sources'}
          </button>
        </div>
      </div>

      {/* Source & Match Mode Picker */}
      <div className="glass-card p-4 space-y-3 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="font-semibold text-slate-200">
            1. Select Sources to Compare ({selectedSourceKeys.length}/{availableSources.length} selected)
          </span>
          <div className="flex items-center gap-2">
            <button
              onClick={() => setSelectedSourceKeys(availableSources.map((s) => s.key))}
              className="text-[11px] text-indigo-300 hover:underline"
            >
              Select All
            </button>
            <button
              onClick={() => setSelectedSourceKeys([])}
              className="text-[11px] text-slate-400 hover:underline"
            >
              Clear
            </button>
          </div>
        </div>

        {availableSources.length === 0 ? (
          <p className="text-amber-300">
            No enabled Immich Users or External Sources configured in Settings yet.
          </p>
        ) : (
          <div className="flex flex-wrap gap-2">
            {availableSources.map((src) => {
              const checked = selectedSourceKeys.includes(src.key);
              return (
                <button
                  key={src.key}
                  onClick={() => toggleSourceKey(src.key)}
                  className={`flex items-center gap-2 px-3 py-2 rounded-xl border text-left transition ${
                    checked
                      ? src.kind === 'internal'
                        ? 'bg-indigo-600/20 border-indigo-500/50 text-white'
                        : 'bg-cyan-600/20 border-cyan-500/50 text-white'
                      : 'bg-slate-900/70 border-slate-800 text-slate-400 hover:border-slate-700'
                  }`}
                >
                  <input type="checkbox" checked={checked} readOnly />
                  {src.kind === 'internal' ? (
                    <Cloud className="w-3.5 h-3.5 text-indigo-400 shrink-0" />
                  ) : (
                    <FolderOpen className="w-3.5 h-3.5 text-cyan-400 shrink-0" />
                  )}
                  <div>
                    <div className="font-medium leading-tight">{src.label}</div>
                    <div className="text-[10px] text-slate-400 truncate max-w-[200px]">{src.sub}</div>
                  </div>
                </button>
              );
            })}
          </div>
        )}

        <div className="space-y-2.5 pt-2 border-t border-slate-800/70">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="text-slate-400 font-medium">Match Mode:</span>
              <div className="flex items-center gap-1 bg-slate-900/90 p-1 rounded-xl border border-slate-800 flex-wrap">
                <button
                  onClick={() => setMatchMode('metadata')}
                  className={`px-3 py-1 rounded-lg font-medium transition ${
                    matchMode === 'metadata' ? 'bg-emerald-600 text-white' : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  Fast Metadata Match (Zero Downloads)
                </button>
                <button
                  onClick={() => setMatchMode('exact')}
                  className={`px-3 py-1 rounded-lg font-medium transition ${
                    matchMode === 'exact' ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  Exact SHA-1 Hash (Slow)
                </button>
                <button
                  onClick={() => setMatchMode('smart')}
                  className={`px-3 py-1 rounded-lg font-medium transition flex items-center gap-1 ${
                    matchMode === 'smart' ? 'bg-amber-600 text-white' : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  <Sparkles className="w-3 h-3" /> Smart Visual / Re-encode (Slower)
                </button>
                <button
                  onClick={() => setMatchMode('immich_ml')}
                  className={`px-3 py-1 rounded-lg font-medium transition ${
                    matchMode === 'immich_ml' ? 'bg-purple-600 text-white' : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  Immich Native ML (Server-Side)
                </button>
              </div>
            </div>

            <label
              className="flex items-center gap-1.5 text-[11px] text-slate-400 cursor-pointer select-none"
              title="Unchecked by default so read-only Immich External Library files (e.g., mapped from your Samba share) are excluded."
            >
              <input
                type="checkbox"
                checked={includeImmichExternal}
                onChange={(e) => setIncludeImmichExternal(e.target.checked)}
              />
              Include Immich External Library
            </label>
          </div>

          {matchMode === 'metadata' && (
            <div className="flex flex-wrap items-center gap-4 pl-1 text-[11px] text-slate-300">
              <span className="text-slate-400 font-medium">Fast Rules:</span>
              <label className="flex items-center gap-1.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={matchSameNameSize}
                  onChange={(e) => setMatchSameNameSize(e.target.checked)}
                />
                Same Filename + Same Size
              </label>
              <label className="flex items-center gap-1.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={matchOptimizedSuffix}
                  onChange={(e) => setMatchOptimizedSuffix(e.target.checked)}
                />
                Same Name + <code className="text-indigo-300">_h265 / _av1 / _h264</code> Suffix
              </label>
              <label
                className="flex items-center gap-1.5 cursor-pointer"
                title="Matches e.g. IMG_1234.JPG with IMG_1234.HEIC (ignores iOS Live Photo .HEIC + .MOV pairs)."
              >
                <input
                  type="checkbox"
                  checked={matchDiffExtension}
                  onChange={(e) => setMatchDiffExtension(e.target.checked)}
                />
                Same Name + Different Extension (ignores Live Photo .MOV)
              </label>
            </div>
          )}
        </div>
      </div>

      {/* Live Background Scan Progress */}
      {loading && (
        <div className="p-3.5 rounded-xl bg-indigo-500/10 border border-indigo-500/30 text-xs text-indigo-200 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <RefreshCw className="w-4 h-4 animate-spin text-indigo-400 shrink-0" />
            <span>{scanState.message || 'Scanning sources for duplicates...'}</span>
          </div>
          {scanState.total_targets > 0 && (
            <span className="font-mono text-[11px] text-indigo-300">
              {scanState.completed_targets}/{scanState.total_targets} sources
            </span>
          )}
        </div>
      )}

      {(scanState.errors || []).length > 0 && (
        <div className="p-3 rounded-xl bg-rose-500/10 border border-rose-500/30 text-xs text-rose-300 space-y-1">
          {scanState.errors.map((e: any, i: number) => (
            <div key={i}>
              <strong>{e.source}:</strong> {e.error}
            </div>
          ))}
        </div>
      )}

      {actionMsg && (
        <div
          className={`p-3 rounded-xl border text-xs flex items-center gap-2 ${
            actionMsg.ok
              ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-200'
              : 'bg-rose-500/10 border-rose-500/30 text-rose-200'
          }`}
        >
          {actionMsg.ok ? <CheckCircle2 className="w-4 h-4 shrink-0" /> : <AlertTriangle className="w-4 h-4 shrink-0" />}
          <span>{actionMsg.text}</span>
        </div>
      )}

      {/* Results Toolbar, KPIs & Smart Auto-Select */}
      {groups.length > 0 && (
        <div className="glass-card p-4 space-y-3 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-4">
              <div>
                <span className="text-slate-400">Groups: </span>
                <strong className="text-white">{filteredGroups.length}</strong>
                {filteredGroups.length !== groups.length && (
                  <span className="text-slate-500"> / {groups.length}</span>
                )}
              </div>
              <div>
                <span className="text-slate-400">Duplicate Copies: </span>
                <strong className="text-white">
                  {extra.total_duplicate_files || groups.reduce((s, g) => s + g.copy_count, 0)}
                </strong>
              </div>
              <div>
                <span className="text-slate-400">Max Reclaimable: </span>
                <strong className="text-emerald-400">
                  {formatBytes(groups.reduce((s, g) => s + (g.reclaimable_bytes || 0), 0))}
                </strong>
              </div>
              <div>
                <span className="text-slate-400">Scanned: </span>
                <strong className="text-slate-200">{extra.scanned_items || 0} items</strong>
              </div>
            </div>

            {/* Scope Filter */}
            <div className="flex items-center gap-1 bg-slate-900/90 p-1 rounded-xl border border-slate-800">
              {[
                { id: 'all', label: `All (${groups.length})` },
                {
                  id: 'same_source',
                  label: `Same-Source (${extra.same_source_groups ?? groups.filter((g) => g.has_same_source_dup).length})`,
                },
                {
                  id: 'cross_source',
                  label: `Cross-Source (${extra.cross_source_groups ?? groups.filter((g) => g.has_cross_source_dup).length})`,
                },
              ].map((tab) => (
                <button
                  key={tab.id}
                  onClick={() => setScope(tab.id as DupScope)}
                  className={`px-2.5 py-1 rounded-lg font-medium transition ${
                    scope === tab.id ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>
          </div>

          {/* Search + Sort + Smart Select */}
          <div className="flex flex-wrap items-center justify-between gap-2.5 pt-2 border-t border-slate-800/70">
            <div className="flex items-center gap-2 flex-wrap flex-1 min-w-[240px]">
              <div className="relative flex-1 max-w-xs min-w-[180px]">
                <Search className="w-3.5 h-3.5 text-slate-500 absolute left-2.5 top-2" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search filename, path, or user..."
                  className="input-field pl-8 py-1.5 text-xs"
                />
              </div>
              <select
                value={sortMode}
                onChange={(e) => setSortMode(e.target.value as DupSort)}
                className="input-field w-auto py-1.5 text-xs"
              >
                <option value="reclaim_desc">Sort: Most Space Reclaimable</option>
                <option value="copies_desc">Sort: Most Copies (4x, 3x, 2x)</option>
                <option value="size_desc">Sort: Largest File First</option>
                <option value="name_asc">Sort: Filename (A–Z)</option>
              </select>
            </div>

            <div className="flex items-center gap-1.5 flex-wrap">
              <span className="text-slate-400 mr-1">Auto-Mark Extras:</span>
              <button
                onClick={() => applyKeepQualityPreset('best_quality')}
                className="btn-secondary py-1 px-2.5 text-xs"
              >
                Keep Highest Quality
              </button>
              <button
                onClick={() => applyKeepQualityPreset('smallest')}
                className="btn-secondary py-1 px-2.5 text-xs"
              >
                Keep Smallest
              </button>
              <button
                onClick={() => applyKeepQualityPreset('same_source_only')}
                className="btn-secondary py-1 px-2.5 text-xs"
              >
                Same-Source Extras Only
              </button>
              {availableSources.length > 0 && (
                <div className="flex items-center gap-1">
                  <select
                    value={preferSourceKey}
                    onChange={(e) => setPreferSourceKey(e.target.value)}
                    className="input-field w-auto py-1 text-xs"
                  >
                    {availableSources.map((s) => (
                      <option key={s.key} value={s.key}>
                        Keep in: {s.label}
                      </option>
                    ))}
                  </select>
                  <button
                    onClick={() => applyKeepQualityPreset('prefer_source')}
                    className="btn-secondary py-1 px-2 text-xs"
                  >
                    Apply
                  </button>
                </div>
              )}
              {markedUids.size > 0 && (
                <button
                  onClick={() => setMarkedUids(new Set())}
                  className="text-slate-400 hover:text-slate-200 px-2"
                >
                  Clear ({markedUids.size})
                </button>
              )}
            </div>
          </div>

          {/* Delete / Trash Bar */}
          <div className="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-slate-800/70">
            <label className="flex items-center gap-1.5 text-[11px] text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={rescueMetadata}
                onChange={(e) => setRescueMetadata(e.target.checked)}
              />
              Rescue Favorites &amp; Albums from trashed copies onto same-user surviving copy
            </label>

            <div className="flex items-center gap-2">
              {zeroSurvivorGroups.length > 0 && (
                <span className="text-[11px] text-rose-300 flex items-center gap-1">
                  <AlertTriangle className="w-3.5 h-3.5" />
                  {zeroSurvivorGroups.length} group(s) have all copies marked!
                </span>
              )}
              <button
                disabled={markedItems.length === 0 || trashing}
                onClick={() => setConfirmOpen(true)}
                className="btn-primary bg-rose-600 hover:bg-rose-500 border-rose-500"
              >
                <Trash2 className="w-3.5 h-3.5" />
                Move {markedItems.length} Marked to Trash ({formatBytes(markedBytes)})
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Confirmation Dialog */}
      {confirmOpen && (
        <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="glass-card max-w-lg w-full p-6 space-y-4 border border-slate-700">
            <h3 className="text-base font-bold text-white flex items-center gap-2">
              <Trash2 className="w-5 h-5 text-rose-400" /> Move {markedItems.length} Duplicate(s) to Trash?
            </h3>
            <p className="text-xs text-slate-300 leading-relaxed">
              Nothing is permanently deleted immediately — files can be restored anytime from Trash:
            </p>
            <ul className="text-xs text-slate-300 space-y-1 bg-slate-900/80 rounded-xl p-3 border border-slate-800">
              {markedInternalCount > 0 && (
                <li>
                  • <strong>{markedInternalCount}</strong> Immich asset(s) → <strong>Internal Trash</strong>
                </li>
              )}
              {markedExternalCount > 0 && (
                <li>
                  • <strong>{markedExternalCount}</strong> External/SMB file(s) → <strong>_ImmichSlim_Trash</strong>
                </li>
              )}
              <li>
                • Total space moved to Trash: <strong className="text-emerald-400">{formatBytes(markedBytes)}</strong>
              </li>
            </ul>

            {zeroSurvivorGroups.length > 0 && (
              <div className="p-3 rounded-xl bg-rose-500/15 border border-rose-500/40 text-xs text-rose-200 space-y-2">
                <div className="font-semibold flex items-center gap-1.5">
                  <AlertTriangle className="w-4 h-4 shrink-0" />
                  Warning: {zeroSurvivorGroups.length} group(s) have ALL copies marked (0 copies left)!
                </div>
                <label className="flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={allowDeleteAll}
                    onChange={(e) => setAllowDeleteAll(e.target.checked)}
                  />
                  Yes, I intentionally want to trash every copy in those group(s)
                </label>
              </div>
            )}

            <div className="flex justify-end gap-2 pt-2">
              <button
                onClick={() => {
                  setConfirmOpen(false);
                  setAllowDeleteAll(false);
                }}
                disabled={trashing}
                className="btn-secondary"
              >
                Cancel
              </button>
              <button
                onClick={handleConfirmTrash}
                disabled={trashing || (zeroSurvivorGroups.length > 0 && !allowDeleteAll)}
                className="btn-primary bg-rose-600 hover:bg-rose-500"
              >
                {trashing ? 'Moving to Trash...' : `Confirm Trash (${markedItems.length})`}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Group Cards */}
      {groups.length === 0 ? (
        <div className="glass-card p-12 text-center text-sm text-slate-500">
          {scanState.status === 'completed'
            ? 'No duplicates found across the selected sources.'
            : 'Select two or more sources (or even a single user/share to find internal copies) and click Scan Selected Sources.'}
        </div>
      ) : filteredGroups.length === 0 ? (
        <div className="glass-card p-10 text-center text-sm text-slate-500">
          No duplicate groups match your current scope or search filter.
        </div>
      ) : (
        <div className="space-y-4">
          {pagedGroups.map((group) => {
            const items = group.items || [];
            const groupMarked = items.filter((it) => markedUids.has(it.uid)).length;
            const allMarked = groupMarked === items.length && items.length > 0;

            return (
              <div
                key={group.group_id}
                className={`glass-card p-4 space-y-3 border ${
                  allMarked ? 'border-rose-500/60' : 'border-slate-800'
                }`}
              >
                {/* Group Header */}
                <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-slate-800/70">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="px-2 py-0.5 rounded-full bg-indigo-500/20 border border-indigo-500/40 text-indigo-200 text-[11px] font-bold">
                      {group.copy_count} COPIES
                    </span>
                    <span
                      title={group.match_reason}
                      className={`px-2 py-0.5 rounded-full text-[11px] font-medium border ${
                        group.match_type === 'exact'
                          ? 'bg-emerald-500/15 border-emerald-500/30 text-emerald-300'
                          : group.match_type === 'metadata'
                          ? 'bg-cyan-500/15 border-cyan-500/30 text-cyan-300'
                          : 'bg-amber-500/15 border-amber-500/30 text-amber-300'
                      }`}
                    >
                      {group.match_type === 'exact'
                        ? 'Exact 100% SHA-1'
                        : group.match_type === 'metadata'
                        ? group.match_reason
                        : `Smart ${group.similarity}% Match`}
                    </span>
                    {group.date_mismatch_warning && (
                      <span className="px-2 py-0.5 rounded-full bg-amber-500/15 border border-amber-500/30 text-amber-300 text-[11px] flex items-center gap-1">
                        <AlertTriangle className="w-3 h-3" />
                        {group.date_mismatch_warning}
                      </span>
                    )}
                    {groupVerify[group.group_id]?.text && (
                      <span
                        className={`px-2 py-0.5 rounded-full text-[11px] border ${
                          groupVerify[group.group_id].allMatch
                            ? 'bg-emerald-500/15 border-emerald-500/30 text-emerald-300'
                            : 'bg-slate-800 border-slate-700 text-slate-300'
                        }`}
                      >
                        {groupVerify[group.group_id].text}
                      </span>
                    )}
                    {group.source_summary?.map((ss) => (
                      <span
                        key={ss.source_key}
                        className="px-2 py-0.5 rounded-full bg-slate-800 text-slate-300 text-[11px]"
                      >
                        {ss.source_label}: <strong>{ss.count}×</strong>
                      </span>
                    ))}
                    <span className="text-xs text-slate-400">
                      Reclaimable: <strong className="text-emerald-400">{formatBytes(group.reclaimable_bytes)}</strong>
                    </span>
                    {allMarked && (
                      <span className="text-[11px] text-rose-300 font-semibold">
                        ALL COPIES MARKED — KEEP AT LEAST ONE!
                      </span>
                    )}
                  </div>

                  <div className="flex items-center gap-2.5 text-[11px]">
                    {group.match_type !== 'exact' && (
                      <button
                        disabled={groupVerify[group.group_id]?.loading}
                        onClick={async () => {
                          setGroupVerify((prev) => ({
                            ...prev,
                            [group.group_id]: { loading: true, text: 'Hashing...' },
                          }));
                          try {
                            const res = await api.verifyDuplicateGroup(group);
                            setGroupVerify((prev) => ({
                              ...prev,
                              [group.group_id]: {
                                loading: false,
                                allMatch: res.all_match,
                                text: res.detail,
                              },
                            }));
                          } catch (e: any) {
                            setGroupVerify((prev) => ({
                              ...prev,
                              [group.group_id]: {
                                loading: false,
                                allMatch: false,
                                text: e.message || 'Verify failed',
                              },
                            }));
                          }
                        }}
                        className="text-cyan-300 hover:underline"
                      >
                        {groupVerify[group.group_id]?.loading ? 'Verifying...' : 'Verify SHA-1'}
                      </button>
                    )}
                    <button
                      onClick={() => {
                        setMarkedUids((prev) => {
                          const next = new Set(prev);
                          const keepUid = group.recommended_keep_uid || items[0]?.uid;
                          for (const it of items) {
                            if (it.uid === keepUid) next.delete(it.uid);
                            else next.add(it.uid);
                          }
                          return next;
                        });
                      }}
                      className="text-indigo-300 hover:underline"
                    >
                      Keep Best &amp; Mark {items.length - 1} Extra(s)
                    </button>
                    {groupMarked > 0 && (
                      <button
                        onClick={() => {
                          setMarkedUids((prev) => {
                            const next = new Set(prev);
                            for (const it of items) next.delete(it.uid);
                            return next;
                          });
                        }}
                        className="text-slate-400 hover:underline"
                      >
                        Unmark Group
                      </button>
                    )}
                  </div>
                </div>

                {/* Copies Grid (handles 2, 3, 4, ..., N copies side-by-side cleanly) */}
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-3">
                  {items.map((item) => {
                    const marked = markedUids.has(item.uid);
                    const isRecKeep = item.uid === group.recommended_keep_uid;
                    return (
                      <div
                        key={item.uid}
                        onClick={() => toggleMark(item.uid)}
                        className={`rounded-xl border overflow-hidden cursor-pointer transition flex flex-col ${
                          marked
                            ? 'bg-rose-500/10 border-rose-500/50 ring-1 ring-rose-500/30'
                            : isRecKeep
                            ? 'bg-emerald-500/5 border-emerald-500/30 hover:border-emerald-400/60'
                            : 'bg-slate-900/60 border-slate-800 hover:border-slate-700'
                        }`}
                      >
                        <div className="aspect-video bg-slate-950 relative overflow-hidden flex items-center justify-center">
                          <img
                            src={item.thumbnail_url}
                            alt={item.filename}
                            loading="lazy"
                            onError={(e) => {
                              (e.currentTarget as HTMLImageElement).style.display = 'none';
                            }}
                            className="w-full h-full object-cover"
                          />
                          {item.media_type === 'video' ? (
                            <Film className="w-8 h-8 text-slate-700 -z-0 absolute" />
                          ) : (
                            <ImageIcon className="w-8 h-8 text-slate-700 -z-0 absolute" />
                          )}

                          <div className="absolute top-2 left-2 flex items-center gap-1.5">
                            <span
                              className={`px-2 py-0.5 rounded-full text-[10px] font-bold flex items-center gap-1 shadow ${
                                marked
                                  ? 'bg-rose-600 text-white'
                                  : isRecKeep
                                  ? 'bg-emerald-600 text-white'
                                  : 'bg-slate-900/90 text-slate-200 border border-slate-700'
                              }`}
                            >
                              <input
                                type="checkbox"
                                checked={marked}
                                onChange={() => {}}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  toggleMark(item.uid);
                                }}
                              />
                              {marked ? 'TRASH' : isRecKeep ? 'BEST KEEP' : 'KEEP'}
                            </span>
                          </div>

                          <div className="absolute top-2 right-2 flex items-center gap-1">
                            {item.is_favorite && (
                              <span
                                title="Favorite in Immich"
                                className="p-1 rounded-full bg-rose-500/90 text-white"
                              >
                                <Heart className="w-3 h-3 fill-current" />
                              </span>
                            )}
                            {item.is_hdr && (
                              <span className="px-1.5 py-0.5 rounded bg-cyan-500/90 text-slate-950 text-[10px] font-bold">
                                HDR
                              </span>
                            )}
                            {item.is_optimized && (
                              <span className="px-1.5 py-0.5 rounded bg-indigo-500/90 text-white text-[10px] font-bold">
                                OPT
                              </span>
                            )}
                            {item.is_external_indexed && (
                              <span
                                title="Immich External Library asset (read-only if mounted without write access)"
                                className="px-1.5 py-0.5 rounded bg-amber-500/90 text-slate-950 text-[10px] font-bold"
                              >
                                EXT LIB
                              </span>
                            )}
                          </div>
                        </div>

                        <div className="p-2.5 space-y-1 text-[11px] flex-1 flex flex-col justify-between">
                          <div className="space-y-1">
                            <div className="flex items-center justify-between gap-2">
                              <span
                                className={`px-1.5 py-0.5 rounded text-[10px] font-medium truncate ${
                                  item.source_kind === 'internal'
                                    ? 'bg-indigo-500/15 text-indigo-300'
                                    : 'bg-cyan-500/15 text-cyan-300'
                                }`}
                              >
                                {item.source_label}
                              </span>
                              <strong className="text-slate-200 shrink-0">
                                {formatBytes(item.size_bytes)}
                              </strong>
                            </div>
                            <p className="font-medium text-slate-200 truncate" title={item.path}>
                              {item.filename}
                            </p>
                            <p className="text-[10px] font-mono text-slate-400 truncate" title={item.path}>
                              {item.path}
                            </p>
                          </div>

                          <div className="flex items-center justify-between text-[10px] text-slate-500 pt-1 border-t border-slate-800/60">
                            <span>
                              {item.width > 0 ? `${item.width}×${item.height}` : item.ext.toUpperCase()}
                              {item.duration_sec ? ` · ${item.duration_sec.toFixed(1)}s` : ''}
                            </span>
                            <span>{item.created_at ? item.created_at.slice(0, 10) : '—'}</span>
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </div>
      )}

      <PaginationBar
        page={safePage}
        pageSize={pageSize}
        totalItems={filteredGroups.length}
        onPageChange={setPage}
        onPageSizeChange={(s) => {
          setPageSize(s);
          setPage(1);
        }}
      />
    </div>
  );
};
