import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  RefreshCw,
  RotateCcw,
  Search,
  Trash2,
} from 'lucide-react';
import { api, formatBytes } from '../api/client';
import type { ExternalSourceConfig, ImmichInstanceConfig } from '../types';

interface ExternalTrashItem {
  rel_path: string;
  name: string;
  size_bytes: number;
  age_days: number;
  mtime: number;
  source_id: string;
  source_name: string;
}

interface ExternalTrashTabProps {
  sources: ExternalSourceConfig[];
  instances: ImmichInstanceConfig[];
}

export const ExternalTrashTab: React.FC<ExternalTrashTabProps> = ({ sources, instances }) => {
  const [selectedSourceId, setSelectedSourceId] = useState(sources[0]?.id || 'all');
  const [search, setSearch] = useState('');
  const [loading, setLoading] = useState(false);
  const [acting, setActing] = useState(false);
  const [items, setItems] = useState<ExternalTrashItem[]>([]);
  const [totalBytes, setTotalBytes] = useState(0);
  const [selectedKeys, setSelectedKeys] = useState<Set<string>>(new Set());
  const [errors, setErrors] = useState<any[]>([]);
  const [statusMsg, setStatusMsg] = useState('');
  const [confirmAction, setConfirmAction] = useState<{
    kind: 'delete_selected' | 'purge_30' | 'empty';
    label: string;
  } | null>(null);

  const itemKey = (i: ExternalTrashItem) => `${i.source_id}::${i.rel_path}`;

  const loadTrash = useCallback(async () => {
    if (sources.length === 0) return;
    setLoading(true);
    setErrors([]);
    try {
      const res = await api.listExternalTrash(selectedSourceId || 'all');
      setItems(res.items || []);
      setTotalBytes(res.total_bytes || 0);
      setErrors(res.errors || []);
      setSelectedKeys(new Set());
    } catch (err: any) {
      setErrors([{ source: 'External Trash', error: err.message }]);
    } finally {
      setLoading(false);
    }
  }, [selectedSourceId, sources.length]);

  useEffect(() => {
    loadTrash();
  }, [loadTrash]);

  const filtered = items.filter((i) => {
    if (!search.trim()) return true;
    const q = search.toLowerCase();
    return i.rel_path.toLowerCase().includes(q) || i.source_name.toLowerCase().includes(q);
  });

  const selectedItems = filtered.filter((i) => selectedKeys.has(itemKey(i)));

  const groupBySource = (list: ExternalTrashItem[]) => {
    const map: Record<string, string[]> = {};
    for (const i of list) {
      map[i.source_id] = map[i.source_id] || [];
      map[i.source_id].push(i.rel_path);
    }
    return map;
  };

  const handleRestoreList = async (list: ExternalTrashItem[]) => {
    if (list.length === 0) return;
    setActing(true);
    setStatusMsg('');
    try {
      const grouped = groupBySource(list);
      for (const [sid, relPaths] of Object.entries(grouped)) {
        await api.restoreExternalTrash(sid, relPaths);
      }
      setStatusMsg(`Restored ${list.length} file(s) from _ImmichSlim_Trash back to original folders`);
      await loadTrash();
    } catch (err: any) {
      setErrors([{ source: 'Restore', error: err.message }]);
    } finally {
      setActing(false);
    }
  };

  const handleConfirmPermanent = async () => {
    if (!confirmAction) return;
    const action = confirmAction;
    setConfirmAction(null);
    setActing(true);
    setStatusMsg('');
    try {
      if (action.kind === 'delete_selected') {
        const grouped = groupBySource(selectedItems);
        for (const [sid, relPaths] of Object.entries(grouped)) {
          await api.deleteExternalTrash(sid, relPaths);
        }
        setStatusMsg(`Permanently deleted ${selectedItems.length} file(s) from _ImmichSlim_Trash`);
      } else if (action.kind === 'purge_30') {
        const res = await api.purgeExternalTrash(selectedSourceId || 'all', 30);
        setStatusMsg(`Purged ${res.deleted_files} files older than 30 days (${formatBytes(res.freed_bytes)} freed)`);
      } else {
        const res = await api.purgeExternalTrash(selectedSourceId || 'all', null);
        setStatusMsg(`Emptied _ImmichSlim_Trash (${res.deleted_files} files, ${formatBytes(res.freed_bytes)} freed)`);
      }
      await loadTrash();
    } catch (err: any) {
      setErrors([{ source: 'Trash Action', error: err.message }]);
    } finally {
      setActing(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="min-w-[240px]">
          <h1 className="text-xl font-bold text-white flex items-center gap-2">
            <Trash2 className="w-5 h-5 text-amber-400" /> External Library Trash (_ImmichSlim_Trash)
          </h1>
          <p className="text-xs text-slate-400">
            Review, restore, or purge originals and stripped Live .MOV companions stored safely in mirror trash
          </p>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          <select
            value={selectedSourceId}
            onChange={(e) => setSelectedSourceId(e.target.value)}
            className="input-field w-auto max-w-[260px] py-2 text-xs"
          >
            <option value="all">All Enabled Sources ({sources.filter((s) => s.enabled).length})</option>
            {sources.map((s) => {
              const linked = instances.find((inst) => inst.id === s.immich_instance_id);
              return (
                <option key={s.id} value={s.id}>
                  {linked ? `[${linked.name}] ` : '[Standalone] '}
                  {s.name}
                </option>
              );
            })}
          </select>

          <button onClick={loadTrash} disabled={loading || sources.length === 0} className="btn-primary text-xs">
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            {loading ? 'Refreshing...' : 'Refresh Trash'}
          </button>
        </div>
      </div>

      {/* Filter & Actions */}
      <div className="glass-card p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="relative w-full sm:w-72">
          <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            type="text"
            placeholder="Filter by file path or source..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="input-field pl-9 text-xs"
          />
        </div>

        <div className="flex items-center gap-2 flex-wrap text-xs">
          <span className="text-slate-300 mr-2">
            <strong>{filtered.length}</strong> files ·{' '}
            <strong className="text-amber-300">{formatBytes(totalBytes)}</strong>
          </span>

          <button
            onClick={() => handleRestoreList(selectedItems)}
            disabled={acting || selectedItems.length === 0}
            className="btn-secondary text-cyan-300 border-cyan-500/30 disabled:opacity-40"
          >
            <RotateCcw className="w-3.5 h-3.5" /> Restore Selected ({selectedItems.length})
          </button>

          <button
            onClick={() =>
              setConfirmAction({
                kind: 'delete_selected',
                label: `Permanently delete ${selectedItems.length} selected file(s) from _ImmichSlim_Trash?`,
              })
            }
            disabled={acting || selectedItems.length === 0}
            className="btn-secondary text-rose-300 border-rose-500/30 disabled:opacity-40"
          >
            <Trash2 className="w-3.5 h-3.5" /> Delete Selected ({selectedItems.length})
          </button>

          <button
            onClick={() =>
              setConfirmAction({
                kind: 'purge_30',
                label: 'Permanently delete all files older than 30 days in _ImmichSlim_Trash?',
              })
            }
            disabled={acting || items.length === 0}
            className="btn-secondary text-amber-300 border-amber-500/30 disabled:opacity-40"
          >
            Purge &gt; 30 Days
          </button>

          <button
            onClick={() =>
              setConfirmAction({
                kind: 'empty',
                label: 'Empty the entire _ImmichSlim_Trash folder for the selected source(s)? This cannot be undone.',
              })
            }
            disabled={acting || items.length === 0}
            className="btn-secondary text-rose-300 border-rose-500/40 bg-rose-500/10 disabled:opacity-40"
          >
            <AlertTriangle className="w-3.5 h-3.5" /> Empty Trash
          </button>
        </div>
      </div>

      {statusMsg && (
        <div className="p-3 rounded-xl bg-emerald-500/10 border border-emerald-500/30 text-xs text-emerald-300">
          {statusMsg}
        </div>
      )}

      {errors.length > 0 && (
        <div className="p-3 rounded-xl bg-rose-500/10 border border-rose-500/30 text-xs text-rose-300 space-y-1">
          {errors.map((e, i) => (
            <div key={i}>
              <strong>{e.source}:</strong> {e.error}
            </div>
          ))}
        </div>
      )}

      {confirmAction && (
        <div className="p-4 rounded-xl bg-rose-500/15 border border-rose-500/40 flex flex-wrap items-center justify-between gap-3 text-xs">
          <div className="flex items-center gap-2 text-rose-200">
            <AlertTriangle className="w-4 h-4 text-rose-400 shrink-0" />
            <span>{confirmAction.label}</span>
          </div>
          <div className="flex items-center gap-2">
            <button onClick={() => setConfirmAction(null)} className="btn-secondary py-1 px-3">
              Cancel
            </button>
            <button
              onClick={handleConfirmPermanent}
              className="px-3 py-1.5 rounded-xl bg-rose-600 hover:bg-rose-500 text-white font-semibold"
            >
              Confirm Permanent Delete
            </button>
          </div>
        </div>
      )}

      <div className="glass-card overflow-x-auto">
        <table className="w-full text-xs text-left">
          <thead className="border-b border-slate-800 text-slate-400">
            <tr>
              <th className="p-3 w-8">
                <input
                  type="checkbox"
                  checked={filtered.length > 0 && selectedKeys.size === filtered.length}
                  onChange={() =>
                    setSelectedKeys(
                      selectedKeys.size === filtered.length
                        ? new Set()
                        : new Set(filtered.map(itemKey))
                    )
                  }
                />
              </th>
              <th className="p-3">Source</th>
              <th className="p-3">Path in _ImmichSlim_Trash</th>
              <th className="p-3">Age</th>
              <th className="p-3">Size</th>
              <th className="p-3 text-right">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/70">
            {filtered.length === 0 ? (
              <tr>
                <td colSpan={6} className="p-10 text-center text-slate-500">
                  {loading
                    ? 'Loading _ImmichSlim_Trash...'
                    : sources.length === 0
                    ? 'Configure an External Source in Settings first.'
                    : '_ImmichSlim_Trash is empty.'}
                </td>
              </tr>
            ) : (
              filtered.map((item) => {
                const key = itemKey(item);
                return (
                  <tr key={key} className="hover:bg-slate-800/40">
                    <td className="p-3">
                      <input
                        type="checkbox"
                        checked={selectedKeys.has(key)}
                        onChange={() =>
                          setSelectedKeys((prev) => {
                            const next = new Set(prev);
                            if (next.has(key)) next.delete(key);
                            else next.add(key);
                            return next;
                          })
                        }
                      />
                    </td>
                    <td className="p-3 text-slate-300 font-medium">{item.source_name}</td>
                    <td className="p-3 font-mono text-[11px] text-slate-200">{item.rel_path}</td>
                    <td className="p-3 text-slate-400">{item.age_days}d</td>
                    <td className="p-3 text-slate-300">{formatBytes(item.size_bytes)}</td>
                    <td className="p-3 text-right space-x-3">
                      <button
                        onClick={() => handleRestoreList([item])}
                        disabled={acting}
                        className="text-cyan-300 hover:underline disabled:opacity-40"
                      >
                        Restore
                      </button>
                      <button
                        onClick={async () => {
                          setActing(true);
                          try {
                            await api.deleteExternalTrash(item.source_id, [item.rel_path]);
                            setStatusMsg(`Deleted ${item.rel_path}`);
                            await loadTrash();
                          } catch (err: any) {
                            setErrors([{ source: item.source_name, error: err.message }]);
                          } finally {
                            setActing(false);
                          }
                        }}
                        disabled={acting}
                        className="text-rose-300 hover:underline disabled:opacity-40"
                      >
                        Delete
                      </button>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};
