import React from 'react';
import { Activity, Cpu, FolderKanban, LogOut, ShieldAlert, ShieldCheck, Sparkles, ToggleLeft, ToggleRight } from 'lucide-react';
import type { ConversionProfile, InstanceLoadReading, LoadReading, TempStats } from '../types';

interface TopBarProps {
  load: LoadReading;
  loadThreshold: number;
  loadGuardEnabled: boolean;
  instanceLoads?: InstanceLoadReading[];
  activeProfile: ConversionProfile;
  defaultEncoder: string;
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
  load,
  loadThreshold,
  loadGuardEnabled,
  instanceLoads,
  activeProfile,
  defaultEncoder,
  tempStats,
  dryRun,
  pausedByLoad,
  authEnabled,
  username,
  onToggleDryRun,
  onGoTempSettings,
  onLogout,
}) => {
  const activeInstLoads = (instanceLoads || []).filter((i) => i.enabled);
  const anyRed = activeInstLoads.some((i) => i.reading.status === 'red' || i.reading.paused);
  const anyAmber = activeInstLoads.some((i) => i.reading.status === 'amber');
  const loadVal = load.load_1m;
  const loadColor =
    !loadGuardEnabled || load.status === 'disabled'
      ? 'bg-slate-800/80 border-slate-700 text-slate-400'
      : load.status === 'red' || pausedByLoad || anyRed
      ? 'bg-rose-500/15 border-rose-500/50 text-rose-300'
      : load.status === 'amber' || anyAmber
      ? 'bg-amber-500/15 border-amber-500/50 text-amber-300'
      : load.status === 'green'
      ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300'
      : 'bg-slate-800/80 border-slate-700 text-slate-300';
  const loadTooltip =
    activeInstLoads.length > 1
      ? activeInstLoads
          .map(
            (i) =>
              `${i.instance_name}: 1m=${i.reading.load_1m ?? '—'} / ${i.threshold.toFixed(1)} (${i.reading.status})`
          )
          .join(' | ')
      : `1m: ${load.load_1m ?? '—'} | 5m: ${load.load_5m ?? '—'} | 15m: ${load.load_15m ?? '—'} | Threshold: ${loadThreshold.toFixed(2)}${
          load.error ? ` | Error: ${load.error}` : ''
        }`;

  const encoderLabel =
    activeProfile.video.encoder_engine === 'videotoolbox' && defaultEncoder.includes('videotoolbox')
      ? 'VideoToolbox HW'
      : activeProfile.video.target_codec === 'av1'
      ? 'SVT-AV1 SW'
      : activeProfile.video.encoder_engine === 'software'
      ? 'Software CPU'
      : defaultEncoder;

  return (
    <header className="h-16 border-b border-slate-800/80 bg-[#0d1320]/95 backdrop-blur-md px-5 flex items-center justify-between gap-4 sticky top-0 z-30">
      <div className="flex items-center gap-3">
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

      <div className="flex items-center gap-2.5 flex-wrap justify-end">
        {/* Live Server Load Gauge */}
        <div
          title={loadTooltip}
          className={`flex items-center gap-2 px-3 py-1.5 rounded-xl border text-xs font-medium ${loadColor}`}
        >
          <Activity className="w-3.5 h-3.5" />
          {!loadGuardEnabled ? (
            <span>Load Guard: Off</span>
          ) : (
            <>
              <span>
                Load: <strong>{loadVal !== null ? loadVal.toFixed(2) : '—'}</strong>
              </span>
              <span className="text-[10px] opacity-75">
                / {loadThreshold.toFixed(1)}
              </span>
              {(load.paused || pausedByLoad) && (
                <span className="ml-1 px-1.5 py-0.5 rounded bg-rose-500/30 text-rose-200 text-[10px] font-semibold animate-pulse">
                  Auto-Paused
                </span>
              )}
            </>
          )}
        </div>

        {/* Active Profile & Encoder Badge */}
        <div className="hidden md:flex items-center gap-2 px-3 py-1.5 rounded-xl bg-slate-800/80 border border-slate-700/80 text-xs text-slate-200">
          <Cpu className="w-3.5 h-3.5 text-indigo-400" />
          <span>{activeProfile.name}</span>
          <span className="text-slate-500">·</span>
          <span className="text-indigo-300 font-medium">{encoderLabel}</span>
        </div>

        {/* .temp/ Usage Pill */}
        <button
          onClick={onGoTempSettings}
          title={`Scratch path: ${tempStats.temp_dir} (${tempStats.file_count} files)`}
          className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-slate-800/80 hover:bg-slate-700/80 border border-slate-700/80 text-xs text-slate-300 transition"
        >
          <FolderKanban className="w-3.5 h-3.5 text-cyan-400" />
          <span>.temp:</span>
          <strong className="text-slate-100">{tempStats.human_size || '0 B'}</strong>
        </button>

        {/* Global Dry-Run Switch */}
        <button
          onClick={onToggleDryRun}
          className={`flex items-center gap-2 px-3 py-1.5 rounded-xl border text-xs font-semibold transition ${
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
            title={`Signed in as ${username} — Click to sign out`}
            className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl bg-slate-800/80 hover:bg-rose-500/15 hover:text-rose-300 border border-slate-700/80 text-xs text-slate-300 transition"
          >
            <LogOut className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">{username}</span>
          </button>
        )}
      </div>
    </header>
  );
};
