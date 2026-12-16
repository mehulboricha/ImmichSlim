import React, { useEffect, useState } from 'react';
import { ArrowUp, Check, Folder, FolderOpen, HardDrive, RefreshCw, Server, X } from 'lucide-react';
import { api } from '../api/client';
import type { ExternalSourceConfig } from '../types';

interface FolderPickerModalProps {
  open: boolean;
  source: ExternalSourceConfig;
  onClose: () => void;
  onSelectVolume: (path: string) => void;
  onSelectSmb: (share: string, relPath: string) => void;
}

export const FolderPickerModal: React.FC<FolderPickerModalProps> = ({
  open,
  source,
  onClose,
  onSelectVolume,
  onSelectSmb,
}) => {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [kind, setKind] = useState<'shares' | 'folders'>('folders');
  const [entries, setEntries] = useState<{ name: string; rel_path?: string; path?: string; remark?: string }[]>([]);
  const [volumes, setVolumes] = useState<string[]>([]);
  const [curVolumePath, setCurVolumePath] = useState(source.volume_path || '');
  const [parentPath, setParentPath] = useState('');
  const [curShare, setCurShare] = useState(source.smb_share || '');
  const [curRelPath, setCurRelPath] = useState(source.smb_base_path || '');
  const [manualShare, setManualShare] = useState('');

  const loadVolume = async (path: string) => {
    setLoading(true);
    setError('');
    try {
      const res = await api.browseExternalLocation({
        source_type: 'volume',
        source_id: source.id,
        volume_path: path,
      });
      setKind('folders');
      setCurVolumePath(res.path || path);
      setParentPath(res.parent || '');
      setVolumes(res.volumes || []);
      setEntries(res.entries || []);
    } catch (e: any) {
      setError(e.message || 'Failed to browse directory');
    } finally {
      setLoading(false);
    }
  };

  const loadSmb = async (share: string, relPath: string) => {
    setLoading(true);
    setError('');
    setKind(share ? 'folders' : 'shares');
    try {
      const res = await api.browseExternalLocation({
        source_type: 'smb',
        source_id: source.id,
        smb_host: source.smb_host,
        smb_port: source.smb_port || 445,
        smb_username: source.smb_username,
        smb_password: source.smb_password,
        smb_share: share,
        rel_path: relPath,
      });
      setKind(res.kind || (share ? 'folders' : 'shares'));
      setCurShare(res.share ?? share);
      setCurRelPath(res.rel_path ?? relPath);
      setEntries(res.entries || []);
    } catch (e: any) {
      setEntries([]);
      setCurShare(share);
      setError(e.message || 'Failed to browse SMB host');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!open) return;
    if (source.source_type === 'smb') {
      loadSmb(source.smb_share || '', source.smb_base_path || '');
    } else {
      loadVolume(source.volume_path || '');
    }
  }, [open, source.id, source.source_type]);

  if (!open) return null;

  const cleanHost = (source.smb_host || '').trim().replace(/^(smb|cifs):\/\//i, '').replace(/^[/\\]+|[/\\]+$/g, '');
  const smbBreadcrumbs = curRelPath ? curRelPath.replace(/\\/g, '/').split('/').filter(Boolean) : [];

  return (
    <div className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="glass-card w-full max-w-2xl border border-indigo-500/40 overflow-hidden shadow-2xl">
        {/* Header */}
        <div className="px-5 py-3.5 border-b border-slate-800 flex items-center justify-between">
          <div className="flex items-center gap-2 text-sm font-semibold text-white">
            {source.source_type === 'smb' ? (
              <Server className="w-4 h-4 text-cyan-400" />
            ) : (
              <HardDrive className="w-4 h-4 text-indigo-400" />
            )}
            <span>
              {source.source_type === 'smb'
                ? `Browse SMB Location — ${cleanHost || 'No Host'}`
                : 'Select Mounted Volume / Folder'}
            </span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Navigation / Quick Chips */}
        <div className="p-4 space-y-3 text-xs">
          {source.source_type === 'volume' ? (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 flex-wrap">
                  <button
                    type="button"
                    disabled={!parentPath || loading}
                    onClick={() => loadVolume(parentPath)}
                    className="btn-secondary py-1 px-2.5 text-xs disabled:opacity-40"
                  >
                    <ArrowUp className="w-3.5 h-3.5" /> Up
                  </button>
                  <button
                    type="button"
                    onClick={() => loadVolume('/Volumes')}
                    className="btn-secondary py-1 px-2.5 text-xs"
                  >
                    /Volumes
                  </button>
                  {volumes.map((v) => (
                    <button
                      key={v}
                      type="button"
                      onClick={() => loadVolume(v)}
                      className={`px-2.5 py-1 rounded-lg border text-[11px] transition ${
                        curVolumePath === v || curVolumePath.startsWith(`${v}/`)
                          ? 'bg-indigo-500/20 border-indigo-500/40 text-indigo-200'
                          : 'bg-slate-900 border-slate-700 text-slate-300 hover:border-slate-500'
                      }`}
                    >
                      {v.split('/').pop()}
                    </button>
                  ))}
                </div>
                <button
                  type="button"
                  onClick={async () => {
                    try {
                      const res = await api.pickMacosFolder();
                      if (res.ok && res.path) {
                        onSelectVolume(res.path);
                        onClose();
                      }
                    } catch (e: any) {
                      setError(e.message || 'Finder picker failed');
                    }
                  }}
                  className="btn-secondary py-1 px-2.5 text-xs text-indigo-300 border-indigo-500/30"
                >
                  <FolderOpen className="w-3.5 h-3.5" /> Choose in macOS Finder
                </button>
              </div>
              <div className="px-3 py-1.5 rounded-lg bg-slate-950/70 border border-slate-800 font-mono text-[11px] text-slate-200 truncate">
                {curVolumePath || '/Volumes'}
              </div>
            </div>
          ) : (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => loadSmb('', '')}
                  className={`px-2.5 py-1 rounded-lg border text-[11px] transition ${
                    !curShare
                      ? 'bg-cyan-500/20 border-cyan-500/40 text-cyan-200'
                      : 'bg-slate-900 border-slate-700 text-slate-300 hover:border-slate-500'
                  }`}
                >
                  Shares ({cleanHost})
                </button>
                {curShare && (
                  <>
                    <span className="text-slate-600">/</span>
                    <button
                      type="button"
                      onClick={() => loadSmb(curShare, '')}
                      className={`px-2.5 py-1 rounded-lg border text-[11px] transition ${
                        !curRelPath
                          ? 'bg-cyan-500/20 border-cyan-500/40 text-cyan-200'
                          : 'bg-slate-900 border-slate-700 text-slate-300 hover:border-slate-500'
                      }`}
                    >
                      {curShare}
                    </button>
                  </>
                )}
                {smbBreadcrumbs.map((seg, i) => {
                  const targetRel = smbBreadcrumbs.slice(0, i + 1).join('/');
                  return (
                    <React.Fragment key={targetRel}>
                      <span className="text-slate-600">/</span>
                      <button
                        type="button"
                        onClick={() => loadSmb(curShare, targetRel)}
                        className={`px-2.5 py-1 rounded-lg border text-[11px] transition ${
                          i === smbBreadcrumbs.length - 1
                            ? 'bg-cyan-500/20 border-cyan-500/40 text-cyan-200'
                            : 'bg-slate-900 border-slate-700 text-slate-300 hover:border-slate-500'
                        }`}
                      >
                        {seg}
                      </button>
                    </React.Fragment>
                  );
                })}
                {curShare && (
                  <button
                    type="button"
                    onClick={() => {
                      if (!curRelPath) loadSmb('', '');
                      else {
                        const up = smbBreadcrumbs.slice(0, -1).join('/');
                        loadSmb(curShare, up);
                      }
                    }}
                    className="ml-auto btn-secondary py-1 px-2.5 text-xs"
                  >
                    <ArrowUp className="w-3.5 h-3.5" /> Up
                  </button>
                )}
              </div>

              {kind === 'shares' && (
                <div className="flex items-center gap-2">
                  <input
                    type="text"
                    placeholder="Or type SMB share name manually if server hides share list..."
                    value={manualShare}
                    onChange={(e) => setManualShare(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && manualShare.trim() && !loading) {
                        e.preventDefault();
                        loadSmb(manualShare.trim(), '');
                      }
                    }}
                    className="input-field text-xs"
                  />
                  <button
                    type="button"
                    disabled={!manualShare.trim() || loading}
                    onClick={() => loadSmb(manualShare.trim(), '')}
                    className="btn-secondary shrink-0"
                  >
                    Open Share
                  </button>
                </div>
              )}
            </div>
          )}

          {error && (
            <div className="p-2.5 rounded-xl bg-rose-500/15 border border-rose-500/30 text-rose-200 text-xs">
              {error}
            </div>
          )}

          {/* Directory / Share List */}
          <div className="rounded-xl bg-slate-950/70 border border-slate-800 max-h-72 overflow-y-auto divide-y divide-slate-800/70">
            {loading ? (
              <div className="p-8 text-center text-slate-400 flex items-center justify-center gap-2">
                <RefreshCw className="w-4 h-4 animate-spin" /> Loading...
              </div>
            ) : entries.length === 0 ? (
              <div className="p-8 text-center text-slate-500">
                {kind === 'shares'
                  ? 'No visible shares returned. Enter the Share Name manually above.'
                  : 'No subfolders inside this directory (you can still select this folder below).'}
              </div>
            ) : (
              entries.map((entry) => (
                <button
                  key={entry.path || entry.rel_path || entry.name}
                  type="button"
                  onClick={() => {
                    if (source.source_type === 'volume') {
                      if (entry.path) loadVolume(entry.path);
                    } else if (kind === 'shares') {
                      loadSmb(entry.name, '');
                    } else {
                      loadSmb(curShare, entry.rel_path || entry.name);
                    }
                  }}
                  className="w-full px-3.5 py-2.5 flex items-center justify-between gap-2 hover:bg-slate-800/60 text-left transition"
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    {kind === 'shares' ? (
                      <HardDrive className="w-4 h-4 text-cyan-400 shrink-0" />
                    ) : (
                      <Folder className="w-4 h-4 text-amber-400 shrink-0" />
                    )}
                    <span className="text-slate-200 font-medium truncate">{entry.name}</span>
                    {entry.remark && (
                      <span className="text-[11px] text-slate-500 truncate">({entry.remark})</span>
                    )}
                  </div>
                  <span className="text-[11px] text-slate-500 shrink-0">Open →</span>
                </button>
              ))
            )}
          </div>
        </div>

        {/* Footer */}
        <div className="px-5 py-3 border-t border-slate-800 flex flex-wrap items-center justify-between gap-3 text-xs">
          <div className="text-slate-400 truncate max-w-md font-mono text-[11px]">
            {source.source_type === 'smb'
              ? curShare
                ? `\\\\${cleanHost}\\${curShare}${curRelPath ? `\\${curRelPath.replace(/\//g, '\\')}` : ''}`
                : 'Select a share first'
              : curVolumePath || '/Volumes'}
          </div>
          <div className="flex items-center gap-2">
            <button type="button" onClick={onClose} className="btn-secondary">
              Cancel
            </button>
            <button
              type="button"
              disabled={source.source_type === 'smb' ? !curShare : !curVolumePath}
              onClick={() => {
                if (source.source_type === 'smb') {
                  onSelectSmb(curShare, curRelPath);
                } else {
                  onSelectVolume(curVolumePath);
                }
                onClose();
              }}
              className="btn-primary disabled:opacity-40"
            >
              <Check className="w-3.5 h-3.5" /> Use This Location
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
