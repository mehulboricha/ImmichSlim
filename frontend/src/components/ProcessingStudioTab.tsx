import React, { useEffect, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Pause,
  Play,
  SkipForward,
  Square,
} from 'lucide-react';
import { api, formatBytes } from '../api/client';
import type { BatchOutcomeItem, PipelineState } from '../types';

interface ProcessingStudioTabProps {
  pipeline: PipelineState;
  logs: { ts: string; level: string; message: string }[];
  loadSamples: { timestamp: string; load_1m: number; paused: number }[];
  loadThreshold: number;
}

export const ProcessingStudioTab: React.FC<ProcessingStudioTabProps> = ({
  pipeline,
  logs,
  loadSamples,
  loadThreshold,
}) => {
  const [logsExpanded, setLogsExpanded] = useState(false);
  const [interruptedJobs, setInterruptedJobs] = useState<any[]>([]);
  const [resumingId, setResumingId] = useState('');

  useEffect(() => {
    if (pipeline.running) {
      setInterruptedJobs([]);
      return;
    }
    api.getInterruptedJobs().then(setInterruptedJobs).catch(() => {});
  }, [pipeline.running]);

  const handleResumeJob = async (jobId: string) => {
    setResumingId(jobId);
    try {
      await api.resumeInterruptedJob(jobId);
      setInterruptedJobs((prev) => prev.filter((j) => j.id !== jobId));
    } catch (err: any) {
      alert(err?.message || 'Failed to resume interrupted job');
    } finally {
      setResumingId('');
    }
  };
  const [outcomeFilter, setOutcomeFilter] = useState<'all' | 'success' | 'skipped' | 'failed'>('all');

  const pctTotal =
    pipeline.total > 0 ? Math.min(100, Math.round((pipeline.processed / pipeline.total) * 100)) : 0;

  // Show load only for instances actively being processed right now
  const activeWorkers = pipeline.workers.filter((w) => w.status !== 'done' && w.instance_id);
  const poolWorkers = activeWorkers.length > 0 ? activeWorkers : pipeline.workers.filter((w) => w.instance_id);
  const activeInstIds = Array.from(new Set(poolWorkers.map((w) => w.instance_id!)));
  const activeInstanceLoads = (pipeline.instance_loads || []).filter(
    (l) => l.enabled && activeInstIds.includes(l.instance_id)
  );

  // Use live outcomes during batch, or persisted report.items after completion
  const outcomes: BatchOutcomeItem[] =
    (pipeline.outcomes && pipeline.outcomes.length > 0
      ? pipeline.outcomes
      : (pipeline.report?.items as BatchOutcomeItem[]) || []);

  const successCount = outcomes.filter((o) => o.status === 'success').length;
  const skippedCount = outcomes.filter((o) => o.status === 'skipped').length;
  const failedCount = outcomes.filter((o) => o.status === 'failed').length;
  const filteredOutcomes = outcomes.filter(
    (o) => outcomeFilter === 'all' || o.status === outcomeFilter
  );

  // Build SVG sparkline points for server load
  const maxY = Math.max(loadThreshold + 2, ...loadSamples.map((s) => s.load_1m || 0), 10);
  const sparkPoints = loadSamples
    .map((s, idx) => {
      const x = loadSamples.length > 1 ? (idx / (loadSamples.length - 1)) * 400 : 0;
      const y = 80 - Math.min(76, (s.load_1m / maxY) * 76);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(' ');
  const threshY = 80 - Math.min(76, (loadThreshold / maxY) * 76);

  const batchStatusLabel = pipeline.paused_by_load
    ? 'Paused — Waiting for Server Load'
    : pipeline.paused_by_user
    ? 'Paused by User'
    : pipeline.running
    ? 'Running'
    : pipeline.total > 0 && pipeline.processed >= pipeline.total
    ? 'Completed'
    : 'Idle';

  return (
    <div className="space-y-5">
      {/* Page Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-white flex items-center gap-2">
            <Activity className="w-5 h-5 text-indigo-400" /> Processing Studio
          </h1>
          <p className="text-xs text-slate-400">
            Live progress, per-file conversion outcomes, and server load protection
          </p>
        </div>

        <div className="flex items-center gap-2">
          {pipeline.paused_by_user ? (
            <button onClick={() => api.resumeJob()} disabled={!pipeline.running} className="btn-primary">
              <Play className="w-3.5 h-3.5" /> Resume
            </button>
          ) : (
            <button onClick={() => api.pauseJob()} disabled={!pipeline.running} className="btn-secondary">
              <Pause className="w-3.5 h-3.5" /> Pause
            </button>
          )}
          <button
            onClick={() => api.stopJob()}
            disabled={!pipeline.running}
            className="px-3.5 py-2 rounded-xl bg-rose-600/80 hover:bg-rose-500 text-white text-sm font-medium inline-flex items-center gap-1.5 disabled:opacity-40"
          >
            <Square className="w-3.5 h-3.5" /> Stop
          </button>
        </div>
      </div>

      {!pipeline.running && interruptedJobs.length > 0 && (
        <div className="glass-card p-4 border-amber-500/35 bg-amber-500/5 flex flex-wrap items-center justify-between gap-3">
          <div className="text-xs text-amber-200">
            <span className="font-semibold">Interrupted Batch Detected:</span>{' '}
            {interruptedJobs[0].source_name} ({interruptedJobs[0].processed_items}/{interruptedJobs[0].total_items} processed)
          </div>
          <button
            onClick={() => handleResumeJob(interruptedJobs[0].id)}
            disabled={resumingId === interruptedJobs[0].id}
            className="btn-primary text-xs py-1.5 px-3"
          >
            {resumingId === interruptedJobs[0].id ? 'Resuming...' : 'Resume Interrupted Batch'}
          </button>
        </div>
      )}

      {/* Overall Batch Progress Card */}
      <div className="glass-card p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3 text-xs">
          <div className="flex flex-wrap items-center gap-2.5">
            <span
              className={`px-2.5 py-1 rounded-full font-semibold ${
                pipeline.paused_by_load
                  ? 'bg-rose-500/20 text-rose-300 border border-rose-500/40 animate-pulse'
                  : pipeline.paused_by_user
                  ? 'bg-amber-500/20 text-amber-300 border border-amber-500/40'
                  : pipeline.running
                  ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/40'
                  : batchStatusLabel === 'Completed'
                  ? 'bg-indigo-500/20 text-indigo-200 border border-indigo-500/40'
                  : 'bg-slate-800 text-slate-400'
              }`}
            >
              {batchStatusLabel}
            </span>
            {pipeline.job_id && (
              <span className="text-slate-300">
                Job: <strong className="font-mono text-slate-200">{pipeline.job_id}</strong> · Mode:{' '}
                <strong className="capitalize">{pipeline.mode || '—'}</strong>
                {pipeline.dry_run ? (
                  <span className="ml-2 px-2 py-0.5 rounded bg-amber-500/15 text-amber-300 text-[10px]">
                    Dry-Run
                  </span>
                ) : null}
              </span>
            )}
            {pipeline.running &&
              activeInstanceLoads.map((il) => (
                <span
                  key={il.instance_id}
                  className={`px-2.5 py-1 rounded-lg border text-[11px] font-medium ${
                    il.reading.status === 'red' || il.reading.paused
                      ? 'bg-rose-500/15 border-rose-500/40 text-rose-200'
                      : il.reading.status === 'amber'
                      ? 'bg-amber-500/15 border-amber-500/40 text-amber-200'
                      : 'bg-emerald-500/15 border-emerald-500/40 text-emerald-200'
                  }`}
                >
                  {il.instance_name} Load:{' '}
                  <strong>{il.reading.load_1m !== null ? il.reading.load_1m.toFixed(2) : '—'}</strong> /{' '}
                  {il.threshold.toFixed(1)}
                </span>
              ))}
          </div>
          <div className="text-slate-300 flex flex-wrap items-center gap-3">
            <span>
              <strong>{pipeline.processed}</strong> / {pipeline.total} ({pctTotal}%)
            </span>
            <span className="text-emerald-400 font-medium">Converted: {pipeline.succeeded}</span>
            <span className="text-amber-400 font-medium">Skipped: {pipeline.skipped}</span>
            <span className="text-rose-400 font-medium">Failed: {pipeline.failed}</span>
            <span className="text-cyan-400 font-semibold">
              {pipeline.dry_run ? 'Est. Savings' : 'Saved'}: {formatBytes(pipeline.bytes_saved)}
            </span>
          </div>
        </div>
        <div className="h-2.5 rounded-full bg-slate-800 overflow-hidden">
          <div
            className="h-full rounded-full bg-gradient-to-r from-indigo-500 via-violet-500 to-cyan-400 transition-all duration-300"
            style={{ width: `${pctTotal}%` }}
          />
        </div>
      </div>

      {/* Category Summary & Server Load Sparkline */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <div className="lg:col-span-2 glass-card p-5 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-white">
              {pipeline.workers.length > 0 ? 'Worker Status' : 'Parallel Workers'}
            </h3>
            {!pipeline.running && pipeline.report && pipeline.report.job_id && (
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs text-emerald-300 font-semibold">
                  {pipeline.report.dry_run
                    ? `Est. Reclaim: ${formatBytes(pipeline.report.estimated_saved_bytes || 0)} · Est. Runtime: ~${
                        pipeline.report.estimated_runtime_minutes ?? 0
                      } min`
                    : `Space Saved: ${formatBytes(pipeline.report.estimated_saved_bytes || pipeline.bytes_saved || 0)}`}
                </span>
                {(pipeline.report.safe_iphone_cutoffs || []).map((c: any) => (
                  <span
                    key={c.user}
                    className="px-2 py-0.5 rounded-full bg-indigo-500/15 border border-indigo-500/30 text-[11px] text-indigo-200"
                    title="Stripped Live Photos do not require phone deletion."
                  >
                    Safe to free on iPhone ({c.user}): &lt;= {c.cutoff_date}
                  </span>
                ))}
              </div>
            )}
          </div>

          {pipeline.workers.length === 0 ? (
            <p className="text-xs text-slate-500 py-8 text-center">
              No active workers. Select files in Internal Library or External Library to start a batch.
            </p>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {pipeline.workers.map((w) => {
                const isSuccess = w.outcome === 'success';
                const isSkipped = w.outcome === 'skipped';
                const isFailed = w.outcome === 'failed';
                const barColor = isFailed
                  ? 'bg-rose-500'
                  : isSkipped
                  ? 'bg-amber-500'
                  : isSuccess
                  ? 'bg-emerald-500'
                  : 'bg-indigo-500';
                const badgeCls = isFailed
                  ? 'bg-rose-500/20 text-rose-300 border border-rose-500/30'
                  : isSkipped
                  ? 'bg-amber-500/20 text-amber-300 border border-amber-500/30'
                  : isSuccess
                  ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/30'
                  : 'bg-slate-800 text-slate-300';

                return (
                  <div key={w.worker_id} className="p-3.5 rounded-xl bg-slate-900/80 border border-slate-800 space-y-2">
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <span className="font-semibold text-indigo-300 truncate">
                        {w.worker_id}
                        {w.instance_name ? ` · ${w.instance_name}` : ''}
                      </span>
                      <span className={`px-2 py-0.5 rounded text-[10px] font-medium shrink-0 ${badgeCls}`}>
                        {w.stage}
                      </span>
                    </div>
                    <p className="text-xs text-slate-200 truncate" title={w.asset_name}>
                      {w.asset_name}
                    </p>
                    <div className="h-1.5 rounded-full bg-slate-800 overflow-hidden">
                      <div
                        className={`h-full transition-all duration-200 ${barColor}`}
                        style={{ width: `${w.progress_pct}%` }}
                      />
                    </div>
                    <div className="flex justify-between items-center gap-2 text-[11px] text-slate-400">
                      <span>{w.progress_pct.toFixed(0)}%</span>
                      <span className="truncate text-right" title={w.reason || w.media_type}>
                        {w.reason
                          ? w.reason
                          : w.fps > 0
                          ? `${w.fps.toFixed(1)} fps`
                          : w.media_type}
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {/* Server Load Sparkline */}
        <div className="glass-card p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-white">Server Load History</h3>
            <span className="text-[11px] text-rose-300">Pause Limit: {loadThreshold.toFixed(1)}</span>
          </div>
          <div className="bg-slate-950/70 rounded-xl border border-slate-800 p-3">
            <svg viewBox="0 0 400 84" className="w-full h-24 overflow-visible">
              <line
                x1="0"
                y1={threshY}
                x2="400"
                y2={threshY}
                stroke="#f43f5e"
                strokeDasharray="4 4"
                strokeWidth="1"
              />
              {sparkPoints && (
                <polyline
                  fill="none"
                  stroke="#6366f1"
                  strokeWidth="2"
                  strokeLinejoin="round"
                  points={sparkPoints}
                />
              )}
            </svg>
            <div className="flex justify-between text-[10px] text-slate-500 mt-1">
              <span>{loadSamples.length} samples</span>
              <span>
                Latest: {loadSamples.length > 0 ? loadSamples[loadSamples.length - 1].load_1m.toFixed(2) : '—'}
              </span>
            </div>
          </div>
        </div>
      </div>

      {/* Clear File-by-File Outcomes (Converted / Skipped + Why / Failed) */}
      {outcomes.length > 0 && (
        <div className="glass-card p-5 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 className="text-sm font-semibold text-white">File Outcomes</h3>
              <p className="text-[11px] text-slate-400">
                Exact per-file status and reason why each item was converted, skipped, or failed
              </p>
            </div>
            <div className="flex items-center gap-1 bg-slate-900/90 p-1 rounded-xl border border-slate-800 text-xs">
              {[
                { id: 'all', label: `All (${outcomes.length})` },
                { id: 'success', label: `Converted (${successCount})` },
                { id: 'skipped', label: `Skipped (${skippedCount})` },
                { id: 'failed', label: `Failed (${failedCount})` },
              ].map((tab) => (
                <button
                  key={tab.id}
                  onClick={() => setOutcomeFilter(tab.id as any)}
                  className={`px-2.5 py-1 rounded-lg font-medium transition ${
                    outcomeFilter === tab.id
                      ? 'bg-indigo-600 text-white'
                      : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>
          </div>

          <div className="divide-y divide-slate-800/70 max-h-80 overflow-y-auto text-xs">
            {filteredOutcomes.length === 0 ? (
              <p className="py-6 text-center text-slate-500">No items in this category.</p>
            ) : (
              filteredOutcomes.map((o, idx) => (
                <div
                  key={`${o.original_path}-${idx}`}
                  className="py-2.5 flex flex-wrap items-center justify-between gap-3"
                >
                  <div className="flex items-center gap-2.5 min-w-0 flex-1">
                    {o.status === 'success' ? (
                      <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
                    ) : o.status === 'skipped' ? (
                      <SkipForward className="w-4 h-4 text-amber-400 shrink-0" />
                    ) : (
                      <AlertTriangle className="w-4 h-4 text-rose-400 shrink-0" />
                    )}
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5 flex-wrap font-mono text-[11px] text-slate-200">
                        <span className="truncate max-w-xs">{o.filename || o.original_path}</span>
                        {o.status === 'success' && o.new_path && o.new_path !== o.original_path && (
                          <>
                            <ArrowRight className="w-3 h-3 text-slate-500 shrink-0" />
                            <span className="text-emerald-300 truncate max-w-xs">
                              {o.new_path.split('/').pop()}
                            </span>
                          </>
                        )}
                      </div>
                      <div className="text-[11px] text-slate-400">
                        {o.user_or_share ? `${o.user_or_share} · ` : ''}
                        {o.original_size > 0 ? formatBytes(o.original_size) : ''}
                        {o.status === 'success' && o.new_size > 0 ? ` → ${formatBytes(o.new_size)}` : ''}
                      </div>
                    </div>
                  </div>

                  <div className="flex items-center gap-2 shrink-0">
                    {o.status === 'success' ? (
                      <span className="px-2.5 py-1 rounded-lg bg-emerald-500/15 border border-emerald-500/30 text-emerald-300 font-medium">
                        Saved {formatBytes(o.bytes_saved)}
                      </span>
                    ) : o.status === 'skipped' ? (
                      <span className="px-2.5 py-1 rounded-lg bg-amber-500/15 border border-amber-500/30 text-amber-200 max-w-md truncate" title={o.reason}>
                        {o.reason || 'Skipped'}
                      </span>
                    ) : (
                      <span className="px-2.5 py-1 rounded-lg bg-rose-500/15 border border-rose-500/30 text-rose-200 max-w-md truncate" title={o.reason}>
                        {o.reason || 'Failed'}
                      </span>
                    )}
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      )}

      {/* Collapsible Live Event Logs */}
      <div className="glass-card overflow-hidden">
        <button
          onClick={() => setLogsExpanded(!logsExpanded)}
          className="w-full px-5 py-3 flex items-center justify-between text-xs font-semibold text-slate-300 hover:bg-slate-800/40"
        >
          <span>Live Pipeline Logs ({logs.length})</span>
          {logsExpanded ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
        </button>
        {logsExpanded && (
          <div className="p-4 pt-0 max-h-60 overflow-y-auto font-mono text-[11px] space-y-1 bg-slate-950/60 border-t border-slate-800/80">
            {logs.length === 0 ? (
              <p className="text-slate-500 py-4 text-center">No logs yet.</p>
            ) : (
              logs.slice(-150).map((l, i) => (
                <div
                  key={i}
                  className={
                    l.level === 'error'
                      ? 'text-rose-300'
                      : l.level === 'warn'
                      ? 'text-amber-300'
                      : 'text-slate-300'
                  }
                >
                  <span className="text-slate-500 mr-2">{l.ts.slice(11, 19)}</span>
                  {l.message}
                </div>
              ))
            )}
          </div>
        )}
      </div>
    </div>
  );
};
