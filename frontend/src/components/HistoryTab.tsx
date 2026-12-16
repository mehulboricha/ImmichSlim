import React, { useState } from 'react';
import { Download, History, RefreshCw, RotateCcw, Search } from 'lucide-react';
import { api, formatBytes } from '../api/client';
import type { HistoryRecord, ImmichUserConfig } from '../types';

interface HistoryTabProps {
  history: HistoryRecord[];
  jobs: any[];
  users: ImmichUserConfig[];
  onRefresh: () => void;
  onRetryFailed: (failedRecords: HistoryRecord[]) => void;
}

export const HistoryTab: React.FC<HistoryTabProps> = ({
  history,
  jobs,
  users,
  onRefresh,
  onRetryFailed,
}) => {
  const [search, setSearch] = useState('');
  const [modeFilter, setModeFilter] = useState('all');
  const [actionFilter, setActionFilter] = useState('all');
  const [statusFilter, setStatusFilter] = useState('all');
  const [restoreMsg, setRestoreMsg] = useState('');

  const filtered = history.filter((h) => {
    if (modeFilter !== 'all' && h.mode !== modeFilter) return false;
    if (actionFilter !== 'all' && h.action_type !== actionFilter) return false;
    if (statusFilter !== 'all' && h.status !== statusFilter) return false;
    if (search) {
      const q = search.toLowerCase();
      return (
        h.original_path.toLowerCase().includes(q) ||
        h.user_or_share.toLowerCase().includes(q) ||
        h.error_log.toLowerCase().includes(q)
      );
    }
    return true;
  });

  const failedRows = filtered.filter((h) => h.status === 'failed');

  const handleRestoreInternalTrash = async (row: HistoryRecord) => {
    const user = users.find((u) => u.name === row.user_or_share) || users[0];
    if (!user || !row.original_id) return;
    try {
      await api.restoreFromTrash(user.id, [row.original_id]);
      setRestoreMsg(`Restored original asset ${row.original_path} from Immich Trash`);
    } catch (err: any) {
      setRestoreMsg(`Restore failed: ${err.message}`);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-white flex items-center gap-2">
            <History className="w-5 h-5 text-indigo-400" /> History &amp; Reports
          </h1>
          <p className="text-xs text-slate-400">
            Searchable SQLite audit log with resume tracking, failure retry, and Trash restore
          </p>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          <button
            onClick={() => onRetryFailed(failedRows)}
            disabled={failedRows.length === 0}
            className="btn-secondary text-amber-300"
          >
            <RotateCcw className="w-3.5 h-3.5" /> Retry Failed ({failedRows.length})
          </button>
          <a href="/api/history/export/csv" className="btn-secondary">
            <Download className="w-3.5 h-3.5" /> CSV
          </a>
          <a href="/api/history/export/json" className="btn-secondary">
            <Download className="w-3.5 h-3.5" /> JSON
          </a>
          <button onClick={onRefresh} className="btn-primary">
            <RefreshCw className="w-3.5 h-3.5" /> Refresh
          </button>
        </div>
      </div>

      {restoreMsg && (
        <div className="p-3 rounded-xl bg-emerald-500/10 border border-emerald-500/30 text-xs text-emerald-300">
          {restoreMsg}
        </div>
      )}

      {/* Recent Jobs with One-Click Batch Rollback ("Undo Job") */}
      {jobs.length > 0 && (
        <div className="glass-card p-4 space-y-2">
          <h3 className="text-xs font-semibold text-slate-300 uppercase tracking-wider">
            Recent Batches &amp; One-Click Rollback
          </h3>
          <div className="divide-y divide-slate-800/70 text-xs">
            {jobs.slice(0, 8).map((j) => (
              <div key={j.id} className="py-2 flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2.5">
                  <span className="font-mono text-indigo-300">{j.id}</span>
                  <span className="uppercase text-slate-400">{j.mode}</span>
                  <span className="text-slate-300">
                    {j.succeeded_items} ok · {j.skipped_items} skip · {j.failed_items} fail · saved{' '}
                    <strong className="text-emerald-400">{formatBytes(j.bytes_saved)}</strong>
                  </span>
                  {j.dry_run ? (
                    <span className="px-2 py-0.5 rounded-full bg-amber-500/15 text-amber-300 text-[10px]">
                      Dry-Run
                    </span>
                  ) : null}
                  {j.undone ? (
                    <span className="px-2 py-0.5 rounded-full bg-slate-700 text-slate-300 text-[10px]">
                      Undone
                    </span>
                  ) : null}
                </div>
                {!j.dry_run && !j.undone && j.succeeded_items > 0 && (
                  <button
                    onClick={async () => {
                      try {
                        const res = await api.undoJob(j.id);
                        setRestoreMsg(
                          `Undid job ${j.id}: restored ${res.restored_count} original assets${
                            res.errors.length ? ` (${res.errors.length} warnings)` : ''
                          }`
                        );
                        onRefresh();
                      } catch (err: any) {
                        setRestoreMsg(`Undo failed: ${err.message}`);
                      }
                    }}
                    className="btn-secondary py-1 px-2.5 text-[11px] text-amber-300"
                  >
                    <RotateCcw className="w-3 h-3" /> Undo Job
                  </button>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Filters */}
      <div className="glass-card p-3 flex flex-wrap items-center gap-3 text-xs">
        <div className="relative flex-1 min-w-[200px]">
          <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            type="text"
            placeholder="Search path, user/share, error..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="input-field pl-9"
          />
        </div>
        <select value={modeFilter} onChange={(e) => setModeFilter(e.target.value)} className="input-field w-auto">
          <option value="all">All Modes</option>
          <option value="internal">Internal</option>
          <option value="external">External</option>
        </select>
        <select value={actionFilter} onChange={(e) => setActionFilter(e.target.value)} className="input-field w-auto">
          <option value="all">All Actions</option>
          <option value="photo_convert">Photo Convert</option>
          <option value="video_convert">Video Convert</option>
          <option value="live_photo_strip">Live Photo Strip</option>
        </select>
        <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} className="input-field w-auto">
          <option value="all">All Statuses</option>
          <option value="success">Success</option>
          <option value="skipped">Skipped</option>
          <option value="failed">Failed</option>
        </select>
      </div>

      <div className="glass-card overflow-x-auto">
        <table className="w-full text-xs text-left">
          <thead className="border-b border-slate-800 text-slate-400">
            <tr>
              <th className="p-3">Time</th>
              <th className="p-3">Mode</th>
              <th className="p-3">Action</th>
              <th className="p-3">User / Share</th>
              <th className="p-3">Original</th>
              <th className="p-3">Saved</th>
              <th className="p-3">Status</th>
              <th className="p-3">Recovery</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/70">
            {filtered.length === 0 ? (
              <tr>
                <td colSpan={8} className="p-10 text-center text-slate-500">
                  No history records match your current filters.
                </td>
              </tr>
            ) : (
              filtered.map((r) => (
                <tr key={r.id} className="hover:bg-slate-800/30">
                  <td className="p-3 text-slate-400 whitespace-nowrap">
                    {r.created_at?.slice(0, 19).replace('T', ' ')}
                  </td>
                  <td className="p-3 uppercase text-slate-300">{r.mode}</td>
                  <td className="p-3 text-indigo-300">{r.action_type}</td>
                  <td className="p-3 text-slate-300">{r.user_or_share}</td>
                  <td className="p-3 font-mono text-[11px] text-slate-200 max-w-xs truncate" title={r.original_path}>
                    {r.original_path}
                  </td>
                  <td className="p-3 text-emerald-400 font-medium">{formatBytes(r.bytes_saved)}</td>
                  <td className="p-3">
                    <span
                      className={`px-2 py-0.5 rounded-full text-[10px] font-semibold ${
                        r.status === 'success'
                          ? 'bg-emerald-500/15 text-emerald-300'
                          : r.status === 'skipped'
                          ? 'bg-amber-500/15 text-amber-300'
                          : 'bg-rose-500/15 text-rose-300'
                      }`}
                    >
                      {r.status} {r.dry_run ? '(dry)' : ''}
                    </span>
                    {r.error_log && (
                      <p className="text-[10px] text-slate-400 max-w-xs truncate mt-0.5" title={r.error_log}>
                        {r.error_log}
                      </p>
                    )}
                  </td>
                  <td className="p-3">
                    {r.mode === 'internal' && r.status === 'success' && !r.dry_run && r.original_id ? (
                      <button
                        onClick={() => handleRestoreInternalTrash(r)}
                        className="text-[11px] text-cyan-300 hover:underline"
                      >
                        Restore Trash
                      </button>
                    ) : (
                      '—'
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
