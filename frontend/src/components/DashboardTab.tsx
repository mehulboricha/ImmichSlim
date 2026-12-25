import React, { useState } from 'react';
import {
  CheckCircle2,
  Cpu,
  Film,
  HardDrive,
  Image,
  RefreshCw,
  Sparkles,
  TrendingDown,
  XCircle,
} from 'lucide-react';
import { formatBytes } from '../api/client';

interface DashboardTabProps {
  stats: any;
  preflight: any;
  onRefresh: () => void;
}

const BarBreakdown: React.FC<{ title: string; rows: { label: string; count: number; bytes_saved: number }[] }> = ({
  title,
  rows,
}) => {
  const maxBytes = Math.max(1, ...rows.map((r) => r.bytes_saved || 0));
  return (
    <div className="glass-card p-5 space-y-4">
      <h3 className="text-sm font-semibold text-slate-200">{title}</h3>
      {rows.length === 0 ? (
        <p className="text-xs text-slate-500 py-6 text-center">No completed optimizations recorded yet.</p>
      ) : (
        <div className="space-y-3">
          {rows.map((r) => {
            const pct = Math.max(4, Math.round(((r.bytes_saved || 0) / maxBytes) * 100));
            return (
              <div key={r.label} className="space-y-1">
                <div className="flex justify-between text-xs">
                  <span className="text-slate-300 font-medium truncate">{r.label || 'Unknown'}</span>
                  <span className="text-slate-400">
                    {r.count} items · <strong className="text-emerald-400">{formatBytes(r.bytes_saved)}</strong>
                  </span>
                </div>
                <div className="h-2 rounded-full bg-slate-800 overflow-hidden">
                  <div
                    className="h-full rounded-full bg-gradient-to-r from-indigo-500 to-cyan-400 transition-all duration-500"
                    style={{ width: `${pct}%` }}
                  />
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};

export const DashboardTab: React.FC<DashboardTabProps> = ({ stats, preflight, onRefresh }) => {
  // Interactive Smart Storage-Savings Estimator state
  const [estVideosGb, setEstVideosGb] = useState(250);
  const [estPhotosGb, setEstPhotosGb] = useState(120);
  const [estLiveCount, setEstLiveCount] = useState(4000);
  const estSavedGb = estVideosGb * 0.52 + estPhotosGb * 0.38 + (estLiveCount * 3.2) / 1024;

  const kpis = [
    {
      label: 'Cumulative Space Saved',
      value: formatBytes(stats?.total_bytes_saved || 0),
      sub: `${stats?.saved_percent || 0}% avg reduction across ${stats?.total_succeeded || 0} files`,
      icon: TrendingDown,
      accent: 'text-emerald-400',
    },
    {
      label: 'Live Photos Stripped',
      value: String(stats?.live_photos_stripped || 0),
      sub: `${formatBytes(stats?.live_photo_bytes_saved || 0)} .MOV reclaimed`,
      icon: Sparkles,
      accent: 'text-amber-400',
    },
    {
      label: 'Avg Encoding Speed',
      value: `${stats?.avg_encoding_fps || 0} fps`,
      sub: preflight?.default_video_encoder || 'Hardware / Software',
      icon: Cpu,
      accent: 'text-indigo-400',
    },
    {
      label: 'Total Processed / Failed',
      value: `${stats?.total_records || 0} / ${stats?.total_failed || 0}`,
      sub: `.temp usage: ${stats?.temp?.human_size || '0 B'}`,
      icon: HardDrive,
      accent: 'text-cyan-400',
    },
  ];

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-bold text-white">Unified Overview</h1>
          <p className="text-xs text-slate-400">
            Cumulative media savings, hardware encoder health, and smart storage projections
          </p>
        </div>
        <button onClick={onRefresh} className="btn-secondary">
          <RefreshCw className="w-3.5 h-3.5" /> Refresh
        </button>
      </div>

      {/* KPI Grid */}
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
        {kpis.map((k) => {
          const Icon = k.icon;
          return (
            <div key={k.label} className="glass-card p-5 flex items-start justify-between">
              <div className="space-y-1">
                <p className="text-xs text-slate-400 font-medium">{k.label}</p>
                <p className="text-2xl font-bold text-white tracking-tight">{k.value}</p>
                <p className="text-[11px] text-slate-400">{k.sub}</p>
              </div>
              <div className="p-2.5 rounded-xl bg-slate-800/80 border border-slate-700/70">
                <Icon className={`w-5 h-5 ${k.accent}`} />
              </div>
            </div>
          );
        })}
      </div>

      {/* Breakdown Charts */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <BarBreakdown title="Savings by User / Share" rows={stats?.by_user || []} />
        <BarBreakdown title="Savings by Mode (Internal vs External)" rows={stats?.by_mode || []} />
        <BarBreakdown title="Savings by Action Type" rows={stats?.by_action || []} />
      </div>

      {/* Bottom Row: Smart Savings Estimator + System Pre-Flight Checker */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="glass-card p-5 space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-white flex items-center gap-2">
              <Film className="w-4 h-4 text-indigo-400" />
              Smart Storage-Savings Estimator
            </h3>
            <span className="text-xs font-semibold text-emerald-400 bg-emerald-500/10 border border-emerald-500/30 px-2.5 py-1 rounded-full">
              Est. Reclaim: ~{estSavedGb.toFixed(1)} GB
            </span>
          </div>
          <div className="space-y-3 text-xs">
            <div>
              <div className="flex justify-between text-slate-300 mb-1">
                <span>Raw Videos (4K/1080p)</span>
                <strong>{estVideosGb} GB</strong>
              </div>
              <input
                type="range"
                min={0}
                max={2000}
                step={10}
                value={estVideosGb}
                onChange={(e) => setEstVideosGb(Number(e.target.value))}
                className="w-full accent-indigo-500"
              />
            </div>
            <div>
              <div className="flex justify-between text-slate-300 mb-1">
                <span>Uncompressed / JPEG Photos</span>
                <strong>{estPhotosGb} GB</strong>
              </div>
              <input
                type="range"
                min={0}
                max={1000}
                step={10}
                value={estPhotosGb}
                onChange={(e) => setEstPhotosGb(Number(e.target.value))}
                className="w-full accent-indigo-500"
              />
            </div>
            <div>
              <div className="flex justify-between text-slate-300 mb-1">
                <span className="flex items-center gap-1">
                  <Image className="w-3.5 h-3.5 text-amber-400" /> iOS Live Photos (~3.2 MB .MOV each)
                </span>
                <strong>{estLiveCount.toLocaleString()}</strong>
              </div>
              <input
                type="range"
                min={0}
                max={25000}
                step={250}
                value={estLiveCount}
                onChange={(e) => setEstLiveCount(Number(e.target.value))}
                className="w-full accent-amber-500"
              />
            </div>
          </div>
        </div>

        {/* System Health & Dependency Pre-Flight Checker */}
        <div className="glass-card p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-white">System Pre-Flight Health</h3>
            <span className="text-[11px] text-slate-400">
              {preflight?.os} · {preflight?.arch} · {preflight?.temp_free_gb ?? '—'} GB free
            </span>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
            {(preflight?.checks || []).map((c: any) => (
              <div
                key={c.name}
                title={c.detail}
                className={`px-2.5 py-2 rounded-xl border text-xs flex items-center gap-2 ${
                  c.warning
                    ? 'bg-amber-500/10 border-amber-500/30 text-amber-300'
                    : c.ok
                    ? 'bg-emerald-500/10 border-emerald-500/25 text-emerald-300'
                    : c.required
                    ? 'bg-rose-500/10 border-rose-500/30 text-rose-300'
                    : 'bg-slate-800/60 border-slate-700/70 text-slate-400'
                }`}
              >
                {c.ok && !c.warning ? (
                  <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
                ) : (
                  <XCircle className="w-3.5 h-3.5 shrink-0" />
                )}
                <span className="truncate font-medium">
                  {c.name}
                  {c.warning ? ` (${c.detail})` : ''}
                </span>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
};
