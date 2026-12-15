import React, { useState } from 'react';
import { ArrowRight, CheckCircle2, FileSearch } from 'lucide-react';
import { formatBytes } from '../api/client';
import type { HistoryRecord } from '../types';

interface MetadataInspectorTabProps {
  history: HistoryRecord[];
}

export const MetadataInspectorTab: React.FC<MetadataInspectorTabProps> = ({ history }) => {
  const succeeded = history.filter((h) => h.status === 'success');
  const [selectedId, setSelectedId] = useState<number>(succeeded[0]?.id || 0);
  const record = succeeded.find((h) => h.id === selectedId) || succeeded[0];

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
            <FileSearch className="w-5 h-5 text-indigo-400" /> Metadata Diff Inspector
          </h1>
          <p className="text-xs text-slate-400">
            Side-by-side verification of size savings, HDR 10-bit preservation, QuickTime timezone offsets, GPS, and Live Photo pairing
          </p>
        </div>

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

      {!record ? (
        <div className="glass-card p-12 text-center text-sm text-slate-500">
          Run a conversion or Live Photo strip batch to inspect side-by-side metadata verification diffs here.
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
