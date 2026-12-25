import React, { useEffect, useState } from 'react';
import { ArrowRight, CheckCircle2, Eye, FileSearch, Sparkles } from 'lucide-react';
import { api, formatBytes } from '../api/client';
import type { CandidateItem, HistoryRecord } from '../types';

interface MetadataInspectorTabProps {
  history: HistoryRecord[];
  visualTarget?: { item: CandidateItem; profileId: string } | null;
}

export const MetadataInspectorTab: React.FC<MetadataInspectorTabProps> = ({
  history,
  visualTarget,
}) => {
  const succeeded = history.filter((h) => h.status === 'success');
  const [selectedId, setSelectedId] = useState<number>(succeeded[0]?.id || 0);
  const record = succeeded.find((h) => h.id === selectedId) || succeeded[0];

  const [visLoading, setVisLoading] = useState(false);
  const [visError, setVisError] = useState('');
  const [visData, setVisData] = useState<any>(null);
  const [splitPct, setSplitPct] = useState(50);
  const [benchLoading, setBenchLoading] = useState(false);
  const [benchData, setBenchData] = useState<any>(null);

  const run10sBenchmark = () => {
    if (!visualTarget || visualTarget.item.media_type !== 'video') return;
    const { item } = visualTarget;
    setBenchLoading(true);
    setVisError('');
    api
      .runBenchmark({
        mode: item.mode,
        item_id: item.id,
        filename: item.filename,
        user_id: item.user_id || '',
        source_id: item.source_id || '',
        profile_ids: ['immichslim_default', '4k_archival'],
      })
      .then((res) => setBenchData(res))
      .catch((err) => setVisError(err.message))
      .finally(() => setBenchLoading(false));
  };

  useEffect(() => {
    if (!visualTarget) return;
    const { item, profileId } = visualTarget;
    setVisLoading(true);
    setVisError('');
    api
      .visualPreview({
        mode: item.mode,
        item_id: item.id,
        media_type: item.media_type,
        user_id: item.user_id || '',
        source_id: item.source_id || '',
        filename: item.filename,
        profile_id: profileId,
      })
      .then((res) => setVisData(res))
      .catch((err) => setVisError(err.message))
      .finally(() => setVisLoading(false));
  }, [visualTarget]);

  const orig = record?.original_meta || {};
  const conv = record?.new_meta || {};

  const rows = record
    ? [
        { label: 'File Size', a: formatBytes(record.original_size), b: formatBytes(record.new_size) },
        {
          label: 'Resolution',
          a: orig.width ? `${orig.width} × ${orig.height}` : '—',
          b: conv.width ? `${conv.width} × ${conv.height}` : '—',
        },
        { label: 'Codec', a: orig.codec || '—', b: conv.codec || record.codec || '—' },
        { label: 'Frame Rate', a: orig.fps ? `${orig.fps} fps` : '—', b: conv.fps ? `${conv.fps} fps` : '—' },
        {
          label: 'HDR / Color Space',
          a: `${orig.hdr_format || (record.hdr_flag ? record.hdr_format : 'SDR')} ${orig.color_primaries || ''}`.trim(),
          b: `${conv.hdr_format || record.hdr_format || 'SDR'} ${conv.color_primaries || ''}`.trim(),
        },
        {
          label: 'Creation Date + Timezone',
          a: orig.creation_date || '—',
          b: conv.creation_date || '—',
        },
        {
          label: 'GPS Coordinates',
          a: orig.gps_lat != null ? `${orig.gps_lat}, ${orig.gps_lon}` : 'None',
          b: conv.gps_lat != null ? `${conv.gps_lat}, ${conv.gps_lon}` : 'None',
        },
        { label: 'Camera / Model', a: orig.camera || '—', b: conv.camera || '—' },
      ]
    : [];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-white flex items-center gap-2">
            <FileSearch className="w-5 h-5 text-indigo-400" /> Metadata &amp; Visual Quality Inspector
          </h1>
          <p className="text-xs text-slate-400">
            Interactive Before/After split-slider + SSIM/PSNR quality verification and side-by-side metadata diff
          </p>
        </div>
        {visualTarget?.item.media_type === 'video' && (
          <button
            onClick={run10sBenchmark}
            disabled={benchLoading}
            className="btn-secondary text-xs py-1.5 px-3"
          >
            {benchLoading ? 'Benchmarking 10s clip...' : '10s Quick Profile Benchmark'}
          </button>
        )}

        {succeeded.length > 0 && (
          <select
            value={record?.id || ''}
            onChange={(e) => setSelectedId(Number(e.target.value))}
            className="input-field w-auto max-w-md text-xs"
          >
            {succeeded.slice(0, 100).map((h) => (
              <option key={h.id} value={h.id}>
                #{h.id} · {h.original_path} ({h.action_type})
              </option>
            ))}
          </select>
        )}
      </div>

      {/* 10s Quick Profile Benchmark Results */}
      {benchData?.results && (
        <div className="glass-card p-5 space-y-3 border-emerald-500/30">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-white">
              10s Quick Profile Benchmark — {benchData.filename} ({benchData.hdr_format})
            </h3>
            <span className="text-xs text-slate-400">
              Slice: {benchData.clip_start_sec}s – {(benchData.clip_start_sec + benchData.clip_duration_sec).toFixed(1)}s · Full Original: {formatBytes(benchData.original_size)}
            </span>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {benchData.results.map((r: any) => (
              <div key={r.profile_id} className="p-3.5 rounded-xl bg-slate-900/80 border border-slate-800 space-y-1.5 text-xs">
                <div className="flex items-center justify-between font-semibold text-white">
                  <span>{r.profile_name}</span>
                  <span className="text-emerald-400">-{r.projected_savings_pct}% projected</span>
                </div>
                <div className="text-slate-400">
                  Encoder: <span className="text-slate-200">{r.encoder}</span> · {r.encoding_fps} fps ({r.elapsed_sec}s)
                </div>
                <div className="text-slate-400">
                  Projected Size: <span className="text-slate-200">{formatBytes(r.projected_new_size)}</span> · SSIM:{' '}
                  <span className="text-indigo-300">{r.ssim ?? '—'}</span> · PSNR:{' '}
                  <span className="text-indigo-300">{r.psnr_db ?? '—'} dB</span>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Interactive Before / After Visual Quality Preview + SSIM/PSNR */}
      {(visLoading || visError || visData) && (
        <div className="glass-card p-5 space-y-4 border-indigo-500/30">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-white flex items-center gap-2">
              <Eye className="w-4 h-4 text-indigo-400" /> Visual Before / After Quality Preview
            </h3>
            {visData && (
              <div className="flex items-center gap-2 text-xs flex-wrap">
                <span className="px-2.5 py-1 rounded-full bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 font-semibold">
                  {formatBytes(visData.original_size)} -&gt; {formatBytes(visData.new_size)} ({visData.savings_pct}% saved)
                </span>
                {visData.ssim != null && (
                  <span className="px-2.5 py-1 rounded-full bg-indigo-500/15 text-indigo-300 border border-indigo-500/30">
                    SSIM: <strong>{visData.ssim}</strong>
                  </span>
                )}
                {visData.psnr_db != null && (
                  <span className="px-2.5 py-1 rounded-full bg-cyan-500/15 text-cyan-300 border border-cyan-500/30">
                    PSNR: <strong>{visData.psnr_db} dB</strong>
                  </span>
                )}
              </div>
            )}
          </div>

          {visLoading && (
            <div className="p-8 text-center text-xs text-slate-400">
              <Sparkles className="w-5 h-5 text-indigo-400 animate-spin mx-auto mb-2" />
              Converting sample in ./.temp and computing SSIM/PSNR metrics...
            </div>
          )}
          {visError && (
            <div className="p-3 rounded-xl bg-rose-500/10 border border-rose-500/30 text-xs text-rose-300">
              Visual preview failed: {visError}
            </div>
          )}
          {visData && visData.before_data_url && visData.after_data_url && (
            <div className="space-y-3">
              <div className="relative w-full max-w-3xl mx-auto aspect-video rounded-xl overflow-hidden bg-slate-950 border border-slate-800 select-none">
                <img
                  src={visData.after_data_url}
                  alt="Converted"
                  className="absolute inset-0 w-full h-full object-contain"
                />
                <div
                  className="absolute inset-0 overflow-hidden"
                  style={{ clipPath: `inset(0 ${100 - splitPct}% 0 0)` }}
                >
                  <img
                    src={visData.before_data_url}
                    alt="Original"
                    className="w-full h-full object-contain"
                  />
                </div>
                <div
                  className="absolute top-0 bottom-0 w-0.5 bg-indigo-400 shadow-lg"
                  style={{ left: `${splitPct}%` }}
                />
                <span className="absolute top-2 left-2 px-2 py-0.5 rounded bg-black/70 text-[10px] text-slate-200">
                  Original ({visData.original_filename})
                </span>
                <span className="absolute top-2 right-2 px-2 py-0.5 rounded bg-indigo-600/80 text-[10px] text-white">
                  Converted ({visData.converted_filename})
                </span>
              </div>
              <div className="max-w-3xl mx-auto flex items-center gap-3 text-xs text-slate-400">
                <span>Original</span>
                <input
                  type="range"
                  min={0}
                  max={100}
                  value={splitPct}
                  onChange={(e) => setSplitPct(Number(e.target.value))}
                  className="flex-1 accent-indigo-500"
                />
                <span>Converted</span>
              </div>
            </div>
          )}
        </div>
      )}

      {!record ? (
        <div className="glass-card p-12 text-center text-sm text-slate-500">
          Click <strong>Test / Visual Test</strong> on any asset in Internal or External Library, or run a batch to inspect metadata diffs here.
        </div>
      ) : (
        <div className="glass-card p-6 space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3 pb-4 border-b border-slate-800">
            <div className="flex items-center gap-2 text-sm">
              <span className="font-mono text-slate-300">{record.original_path}</span>
              <ArrowRight className="w-4 h-4 text-indigo-400" />
              <span className="font-mono text-emerald-300">{record.new_path}</span>
            </div>
            <div className="flex items-center gap-2 text-xs">
              <span className="px-2.5 py-1 rounded-full bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 font-semibold">
                Saved {formatBytes(record.bytes_saved)} (
                {record.original_size > 0
                  ? ((record.bytes_saved / record.original_size) * 100).toFixed(1)
                  : '0'}
                %)
              </span>
              {record.encoder && (
                <span className="px-2.5 py-1 rounded-full bg-indigo-500/15 text-indigo-300 border border-indigo-500/30">
                  {record.encoder}
                </span>
              )}
            </div>
          </div>

          {record.live_photo_paired_still && (
            <div className="p-3 rounded-xl bg-emerald-500/10 border border-emerald-500/30 text-xs text-emerald-300 flex items-center gap-2">
              <CheckCircle2 className="w-4 h-4 shrink-0" />
              <span>
                Live Photo Verification: Paired Still = <strong>{record.live_photo_paired_still}</strong>
                {record.live_photo_duration_sec != null && (
                  <> · Probed Duration = <strong>{record.live_photo_duration_sec}s</strong></>
                )}
              </span>
            </div>
          )}

          <div className="grid grid-cols-1 md:grid-cols-3 gap-2 text-xs">
            <div className="font-semibold text-slate-400 p-2">Property</div>
            <div className="font-semibold text-slate-300 p-2 bg-slate-900/60 rounded-lg">Original</div>
            <div className="font-semibold text-emerald-300 p-2 bg-emerald-500/5 rounded-lg">Converted / Verified</div>

            {rows.map((r) => (
              <React.Fragment key={r.label}>
                <div className="p-2.5 border-t border-slate-800/80 text-slate-400 font-medium">{r.label}</div>
                <div className="p-2.5 border-t border-slate-800/80 text-slate-200 font-mono">{r.a}</div>
                <div className="p-2.5 border-t border-slate-800/80 text-emerald-200 font-mono">{r.b}</div>
              </React.Fragment>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
