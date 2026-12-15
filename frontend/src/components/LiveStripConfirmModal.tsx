import React from 'react';
import { AlertTriangle, X } from 'lucide-react';

interface LiveStripConfirmModalProps {
  open: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}

export const LiveStripConfirmModal: React.FC<LiveStripConfirmModalProps> = ({
  open,
  onCancel,
  onConfirm,
}) => {
  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
      <div className="glass-card max-w-lg w-full p-6 space-y-4 border-amber-500/40">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-amber-500/15 border border-amber-500/30 flex items-center justify-center">
              <AlertTriangle className="w-5 h-5 text-amber-400" />
            </div>
            <div>
              <h3 className="text-base font-semibold text-white">Enable Live Photo -&gt; Still Photo Stripping?</h3>
              <p className="text-xs text-slate-400">Safety confirmation required before modifying Live Photos</p>
            </div>
          </div>
          <button onClick={onCancel} className="text-slate-400 hover:text-white">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="text-sm text-slate-300 space-y-2 leading-relaxed">
          <p>
            Converting iOS Live Photos to still photos will remove the companion <code className="text-amber-300">.MOV</code>{' '}
            video clip while preserving your original still photo (<code className="text-indigo-300">.HEIC/.JPG</code>), albums, and metadata:
          </p>
          <ul className="list-disc pl-5 space-y-1 text-xs text-slate-400">
            <li>
              <strong className="text-slate-200">Internal Library:</strong> Unlinks <code className="text-slate-200">livePhotoVideoId</code> via the Immich REST API and moves the companion <code className="text-slate-200">.mov</code> to the Immich Trash.
            </li>
            <li>
              <strong className="text-slate-200">External Library:</strong> Requires BOTH exact same-folder still-image pairing AND <code className="text-slate-200">ffprobe</code> duration &lt;= your configured limit before moving the <code className="text-slate-200">.mov</code> to <code className="text-slate-200">_ImmichSlim_Trash</code>.
            </li>
          </ul>
        </div>

        <div className="flex items-center justify-end gap-2 pt-2">
          <button onClick={onCancel} className="btn-secondary">
            Cancel (Keep Live Photos)
          </button>
          <button
            onClick={onConfirm}
            className="px-4 py-2 rounded-xl bg-amber-600 hover:bg-amber-500 text-white font-medium text-sm transition"
          >
            Confirm &amp; Enable Live Strip
          </button>
        </div>
      </div>
    </div>
  );
};
