import React from 'react';
import { Activity, FolderKanban, LogOut, ShieldAlert, ShieldCheck, Sparkles, ToggleLeft, ToggleRight } from 'lucide-react';
import type { MacLoadReading, TempStats } from '../types';

interface TopBarProps {
  macLoad?: MacLoadReading;
  tempStats: TempStats;
  dryRun: boolean;
  pausedByLoad: boolean;
  authEnabled: boolean;
  username: string;
  onToggleDryRun: () => void;
  onGoTempSettings: () => void;
  onLogout: () => void;
}

export const TopBar: React.FC<TopBarProps> = ({
  macLoad,
  tempStats,
  dryRun,
  pausedByLoad,
  authEnabled,
  username,
  onToggleDryRun,
  onGoTempSettings,
  onLogout,
}) => {
  const macVal = macLoad?.load_1m ?? null;
  const macStatus = macLoad?.status || 'unknown';
  const macColor =
    macStatus === 'red'
      ? 'bg-rose-500/15 border-rose-500/50 text-rose-300'
      : macStatus === 'amber'
      ? 'bg-amber-500/15 border-amber-500/50 text-amber-300'
      : macStatus === 'green'
      ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300'
      : 'bg-slate-800/80 border-slate-700 text-slate-300';
  const macTooltip = macLoad
    ? `This ${macLoad.label === 'Mac Load' ? 'Mac (Encoding Host)' : 'Host'}: 1m=${macLoad.load_1m ?? '—'} | 5m=${macLoad.load_5m ?? '—'} | 15m=${macLoad.load_15m ?? '—'} · ${macLoad.cpu_count} CPU cores`
    : 'Local encoding host load average';

  return (
    <header className="min-h-16 py-2 border-b border-slate-800/80 bg-[#0d1320]/95 backdrop-blur-md px-5 flex flex-wrap items-center justify-between gap-3 sticky top-0 z-30">
      <div className="flex items-center gap-3 shrink-0">
        <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-indigo-500 to-violet-600 flex items-center justify-center shadow-lg shadow-indigo-500/20">
          <Sparkles className="w-5 h-5 text-white" />
        </div>
        <div>
          <div className="flex items-center gap-2">
            <span className="font-bold tracking-tight text-white text-base">ImmichSlim</span>
            <span className="text-[10px] font-semibold uppercase tracking-wider px-2 py-0.5 rounded-full bg-indigo-500/15 text-indigo-300 border border-indigo-500/30">
              v1.0
            </span>
          </div>
          <p className="text-[11px] text-slate-400">Multi-User Immich Media Optimizer &amp; Archiver</p>
        </div>
      </div>

      <div className="flex items-center gap-2 flex-wrap justify-end">
        {/* Local Mac Host Load */}
        {macVal !== null && (
          <div
            title={macTooltip}
            className={`flex items-center gap-1.5 px-3 py-1.5 rounded-xl border text-xs font-medium whitespace-nowrap ${macColor}`}
          >
            <Activity className="w-3.5 h-3.5 shrink-0" />
            <span>
              {macLoad?.label || 'Mac Load'}: <strong>{macVal.toFixed(2)}</strong>
            </span>
          </div>
        )}

        {pausedByLoad && (
          <div className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl border bg-rose-500/15 border-rose-500/40 text-rose-200 text-xs font-semibold animate-pulse whitespace-nowrap">
            Server Load Pause
          </div>
        )}

        {/* .temp/ Usage Pill */}
        <button
          onClick={onGoTempSettings}
          title={`Scratch path: ${tempStats.temp_dir} (${tempStats.file_count} files)`}
          className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-slate-800/80 hover:bg-slate-700/80 border border-slate-700/80 text-xs text-slate-300 transition whitespace-nowrap"
        >
          <FolderKanban className="w-3.5 h-3.5 text-cyan-400" />
          <span>.temp:</span>
          <strong className="text-slate-100">{tempStats.human_size || '0 B'}</strong>
        </button>

        {/* Global Dry-Run Switch */}
        <button
          onClick={onToggleDryRun}
          className={`flex items-center gap-2 px-3 py-1.5 rounded-xl border text-xs font-semibold transition whitespace-nowrap ${
            dryRun
              ? 'bg-amber-500/15 border-amber-500/40 text-amber-300 hover:bg-amber-500/20'
              : 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300 hover:bg-emerald-500/20'
          }`}
          title="Toggle global Dry-Run simulation mode"
        >
          {dryRun ? <ShieldCheck className="w-3.5 h-3.5" /> : <ShieldAlert className="w-3.5 h-3.5" />}
          <span>{dryRun ? 'Dry-Run ON' : 'Live Execution'}</span>
          {dryRun ? <ToggleRight className="w-4 h-4" /> : <ToggleLeft className="w-4 h-4" />}
        </button>

        {authEnabled && (
          <button
            onClick={onLogout}
            title={`Signed in as ${username} — Sign Out`}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-slate-800/80 hover:bg-rose-500/20 border border-slate-700/80 hover:border-rose-500/40 text-xs text-slate-300 hover:text-rose-200 transition whitespace-nowrap"
          >
            <LogOut className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">{username}</span>
          </button>
        )}
      </div>
    </header>
  );
};
