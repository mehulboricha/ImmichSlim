import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  CheckSquare,
  RefreshCw,
  RotateCcw,
  Search,
  Square,
  Trash2,
} from 'lucide-react';
import { api, formatBytes } from '../api/client';
import type { ImmichInstanceConfig } from '../types';

interface InternalTrashItem {
  id: string;
  user_id: string;
  user_name: string;
  instance_id: string;
  instance_name: string;
  filename: string;
  original_path: string;
  media_type: 'photo' | 'video';
  size_bytes: number;
  trashed_at: string;
  file_created_at: string;
  is_live_photo: boolean;
  is_favorite: boolean;
}

interface InternalTrashTabProps {
  instances: ImmichInstanceConfig[];
}

export const InternalTrashTab: React.FC<InternalTrashTabProps> = ({ instances }) => {
  const [selectedInstance, setSelectedInstance] = useState('all');
  const [selectedUser, setSelectedUser] = useState('all');
  const [search, setSearch] = useState('');
  const [loading, setLoading] = useState(false);
  const [acting, setActing] = useState(false);
  const [items, setItems] = useState<InternalTrashItem[]>([]);
  const [totalBytes, setTotalBytes] = useState(0);
  const [selectedKeys, setSelectedKeys] = useState<Set<string>>(new Set());
  const [errors, setErrors] = useState<any[]>([]);
  const [statusMsg, setStatusMsg] = useState('');
  const [confirmAction, setConfirmAction] = useState<{
    kind: 'delete' | 'empty';
    label: string;
  } | null>(null);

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

  const itemKey = (i: InternalTrashItem) => `${i.user_id}::${i.id}`;

  const loadTrash = useCallback(async () => {
    setLoading(true);
    setErrors([]);
    try {
      const res = await api.listInternalTrash(selectedInstance, selectedUser);
      setItems(res.items || []);
      setTotalBytes(res.total_bytes || 0);
      setErrors(res.errors || []);
      setSelectedKeys(new Set());
    } catch (err: any) {
      setErrors([{ user: 'Internal Trash', error: err.message }]);
    } finally {
      setLoading(false);
    }
  }, [selectedInstance, selectedUser]);

  useEffect(() => {
    if (instances.length > 0) {
      loadTrash();
    }
  }, [loadTrash, instances.length]);

  const filtered = items.filter((i) => {
    if (!search.trim()) return true;
    const q = search.toLowerCase();
    return (
      i.filename.toLowerCase().includes(q) ||
      i.user_name.toLowerCase().includes(q) ||
      i.instance_name.toLowerCase().includes(q)
    );
  });

  const selectedItems = filtered.filter((i) => selectedKeys.has(itemKey(i)));

  const groupByUser = (list: InternalTrashItem[]) => {
    const map: Record<string, string[]> = {};
    for (const item of list) {
      map[item.user_id] = map[item.user_id] || [];
      map[item.user_id].push(item.id);
    }
    return map;
  };

  const handleRestore = async () => {
    if (selectedItems.length === 0) return;
    setActing(true);
    setStatusMsg('');
    try {
      const grouped = groupByUser(selectedItems);
      for (const [uid, ids] of Object.entries(grouped)) {
        await api.restoreFromTrash(uid, ids);
      }
      setStatusMsg(`Restored ${selectedItems.length} item(s) back to Immich Library`);
      await loadTrash();
    } catch (err: any) {
      setErrors([{ user: 'Restore', error: err.message }]);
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
      if (action.kind === 'delete') {
        const grouped = groupByUser(selectedItems);
        for (const [uid, ids] of Object.entries(grouped)) {
          await api.deleteInternalTrash(uid, ids);
        }
        setStatusMsg(`Permanently deleted ${selectedItems.length} item(s) from Immich Trash`);
      } else {
        const res = await api.emptyInternalTrash(selectedInstance, selectedUser);
        if (res.errors?.length) setErrors(res.errors);
        setStatusMsg(`Emptied Immich Trash for ${res.emptied_users?.length || 0} user(s)`);
      }
      await loadTrash();
    } catch (err: any) {
      setErrors([{ user: 'Trash Action', error: err.message }]);
    } finally {
      setActing(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-white flex items-center gap-2">
            <Trash2 className="w-5 h-5 text-amber-400" /> Internal Library Trash (Immich)
          </h1>
          <p className="text-xs text-slate-400">
            Review, restore, or permanently purge originals moved to Immich Trash after verified optimization
          </p>
        </div>

        <button onClick={loadTrash} disabled={loading} className="btn-primary">
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          {loading ? 'Refreshing...' : 'Refresh Trash'}
        </button>
      </div>

      {/* Filters */}
      <div className="glass-card p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="space-y-2 flex-1 min-w-[260px]">
            <div className="flex items-center gap-1.5 flex-wrap">
              <span className="text-xs text-slate-400 font-medium mr-1">Instance:</span>
              <button
                onClick={() => {
                  setSelectedInstance('all');
                  setSelectedUser('all');
                }}
                className={`px-3 py-1 rounded-full text-xs font-medium transition ${
                  selectedInstance === 'all'
                    ? 'bg-cyan-600 text-white'
                    : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
                }`}
              >
                All Instances
              </button>
              {instances.map((inst) => (
                <button
                  key={inst.id}
                  onClick={() => {
                    setSelectedInstance(inst.id);
                    setSelectedUser('all');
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
            </div>

            <div className="flex items-center gap-1.5 flex-wrap pt-2 border-t border-slate-800/70">
              <span className="text-xs text-slate-400 font-medium mr-1">User:</span>
              <button
                onClick={() => setSelectedUser('all')}
                className={`px-3 py-1 rounded-full text-xs font-medium transition ${
                  selectedUser === 'all'
                    ? 'bg-indigo-600 text-white'
                    : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
                }`}
              >
                All Users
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
          </div>

          <div className="relative w-full sm:w-64">
            <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              type="text"
              placeholder="Filter trashed files..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="input-field pl-9 text-xs"
            />
          </div>
        </div>
      </div>

      {statusMsg && (
        <div className="p-3 rounded-xl bg-emerald-500/10 border border-emerald-500/30 text-xs text-emerald-300">
          {statusMsg}
        </div>
      )}

      {errors.length > 0 && (
        <div className="p-3 rounded-xl bg-rose-500/10 border border-rose-500/30 text-xs text-rose-300 space-y-1">
          {errors.map((e, idx) => (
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
            <strong>{filtered.length}</strong> in Immich Trash ·{' '}
            <strong className="text-amber-300">{formatBytes(totalBytes)}</strong>
          </span>
          {filtered.length > 0 && (
            <button
              onClick={() =>
                setSelectedKeys(
                  selectedKeys.size === filtered.length
                    ? new Set()
                    : new Set(filtered.map(itemKey))
                )
              }
              className="btn-secondary py-1 px-2.5 text-xs"
            >
              {selectedKeys.size === filtered.length ? 'Clear All' : 'Select All'}
            </button>
          )}
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          <button
            onClick={handleRestore}
            disabled={acting || selectedItems.length === 0}
            className="btn-secondary text-cyan-300 border-cyan-500/30 disabled:opacity-40"
          >
            <RotateCcw className="w-3.5 h-3.5" /> Restore Selected ({selectedItems.length})
          </button>
          <button
            onClick={() =>
              setConfirmAction({
                kind: 'delete',
                label: `Permanently delete ${selectedItems.length} selected asset(s) from Immich? This cannot be undone.`,
              })
            }
            disabled={acting || selectedItems.length === 0}
            className="btn-secondary text-rose-300 border-rose-500/30 disabled:opacity-40"
          >
            <Trash2 className="w-3.5 h-3.5" /> Delete Permanently ({selectedItems.length})
          </button>
          <button
            onClick={() =>
              setConfirmAction({
                kind: 'empty',
                label: 'Empty the entire Immich Trash for all selected user(s)? This permanently removes all trashed assets.',
              })
            }
            disabled={acting || items.length === 0}
            className="btn-secondary text-rose-300 border-rose-500/40 bg-rose-500/10 disabled:opacity-40"
          >
            <AlertTriangle className="w-3.5 h-3.5" /> Empty Immich Trash
          </button>
        </div>
      </div>

      {/* Confirmation Banner */}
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

      {/* Grid */}
      {filtered.length === 0 ? (
        <div className="glass-card p-12 text-center text-sm text-slate-500">
          {loading ? 'Loading Immich Trash...' : 'Immich Trash is empty for the selected instance/user.'}
        </div>
      ) : (
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 xl:grid-cols-5 gap-3">
          {filtered.map((item) => {
            const key = itemKey(item);
            const checked = selectedKeys.has(key);
            return (
              <div
                key={key}
                onClick={() =>
                  setSelectedKeys((prev) => {
                    const next = new Set(prev);
                    if (next.has(key)) next.delete(key);
                    else next.add(key);
                    return next;
                  })
                }
                className={`glass-card overflow-hidden cursor-pointer transition border ${
                  checked ? 'border-amber-400 ring-2 ring-amber-400/25' : 'border-slate-800 hover:border-slate-700'
                }`}
              >
                <div className="aspect-square bg-slate-900 relative overflow-hidden">
                  <img
                    src={`/api/internal/thumbnail/${item.user_id}/${item.id}`}
                    alt={item.filename}
                    loading="lazy"
                    className="w-full h-full object-cover opacity-85"
                  />
                  <div className="absolute top-2 left-2">
                    {checked ? (
                      <CheckSquare className="w-5 h-5 text-amber-400 bg-slate-950/80 rounded" />
                    ) : (
                      <Square className="w-5 h-5 text-slate-300 bg-slate-950/60 rounded" />
                    )}
                  </div>
                  <span className="absolute top-2 right-2 px-1.5 py-0.5 rounded bg-slate-950/80 text-slate-300 text-[10px] uppercase">
                    {item.media_type}
                  </span>
                </div>
                <div className="p-2.5 space-y-1">
                  <p className="text-xs font-medium text-slate-200 truncate">{item.filename}</p>
                  <div className="flex justify-between items-center text-[11px] text-slate-400">
                    <span className="truncate">
                      {instances.length > 1 ? `${item.instance_name} · ` : ''}
                      {item.user_name}
                    </span>
                    <span className="shrink-0">{formatBytes(item.size_bytes)}</span>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
