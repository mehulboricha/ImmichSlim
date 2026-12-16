import React from 'react';
import {
  Activity,
  Cloud,
  Copy,
  FileSearch,
  FolderOpen,
  History,
  LayoutDashboard,
  Settings,
  Trash2,
} from 'lucide-react';
import type { TabId } from '../types';

interface SidebarProps {
  activeTab: TabId;
  onSelect: (tab: TabId) => void;
  pipelineRunning: boolean;
  internalScanRunning?: boolean;
  externalScanRunning?: boolean;
  duplicateScanRunning?: boolean;
}

interface NavChild {
  id: TabId;
  label: string;
}

interface NavItem {
  id: TabId;
  label: string;
  icon: React.FC<any>;
  children?: NavChild[];
}

const NAV_ITEMS: NavItem[] = [
  { id: 'dashboard', label: 'Dashboard', icon: LayoutDashboard },
  {
    id: 'internal',
    label: 'Internal Library',
    icon: Cloud,
    children: [{ id: 'internal_trash', label: 'Trash' }],
  },
  {
    id: 'external',
    label: 'External Library',
    icon: FolderOpen,
    children: [{ id: 'external_trash', label: 'Trash' }],
  },
  { id: 'duplicates', label: 'Duplicate Finder', icon: Copy },
  { id: 'studio', label: 'Processing Studio', icon: Activity },
  { id: 'inspector', label: 'Metadata Inspector', icon: FileSearch },
  { id: 'settings', label: 'Settings', icon: Settings },
  { id: 'history', label: 'History & Reports', icon: History },
];

export const Sidebar: React.FC<SidebarProps> = ({
  activeTab,
  onSelect,
  pipelineRunning,
  internalScanRunning = false,
  externalScanRunning = false,
  duplicateScanRunning = false,
}) => {
  return (
    <aside className="w-60 shrink-0 border-r border-slate-800/80 bg-[#0b101b] p-3 flex flex-col justify-between hidden lg:flex">
      <nav className="space-y-1">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const active = activeTab === item.id;
          const scanActive =
            (item.id === 'internal' && internalScanRunning) ||
            (item.id === 'external' && externalScanRunning) ||
            (item.id === 'duplicates' && duplicateScanRunning);

          return (
            <div key={item.id} className="space-y-1">
              <button
                onClick={() => onSelect(item.id)}
                className={`w-full flex items-center justify-between px-3 py-2.5 rounded-xl text-sm font-medium transition-all ${
                  active
                    ? 'bg-indigo-600/20 text-indigo-300 border border-indigo-500/30 shadow-sm'
                    : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/50 border border-transparent'
                }`}
              >
                <span className="flex items-center gap-2.5">
                  <Icon className={`w-4 h-4 ${active ? 'text-indigo-400' : 'text-slate-500'}`} />
                  <span>{item.label}</span>
                </span>
                <span className="flex items-center gap-1.5">
                  {item.id === 'studio' && pipelineRunning && (
                    <span className="w-2 h-2 rounded-full bg-emerald-400 animate-ping" title="Batch running" />
                  )}
                  {scanActive && (
                    <span className="w-2 h-2 rounded-full bg-cyan-400 animate-ping" title="Background scan running" />
                  )}
                </span>
              </button>

              {item.children && (
                <div className="pl-5 space-y-1">
                  {item.children.map((child) => {
                    const childActive = activeTab === child.id;
                    return (
                      <button
                        key={child.id}
                        onClick={() => onSelect(child.id)}
                        className={`w-full flex items-center gap-2 px-3 py-2 rounded-xl text-xs font-medium transition-all ${
                          childActive
                            ? 'bg-amber-500/15 text-amber-200 border border-amber-500/30'
                            : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/40 border border-transparent'
                        }`}
                      >
                        <Trash2
                          className={`w-3.5 h-3.5 ${
                            childActive ? 'text-amber-300' : 'text-slate-500'
                          }`}
                        />
                        <span>{child.label}</span>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          );
        })}
      </nav>

      <div className="p-3 rounded-xl bg-slate-900/70 border border-slate-800/80 text-[11px] text-slate-400 space-y-1">
        <div className="font-semibold text-slate-300">Safety Guardrails Active</div>
        <p>• Originals trashed, never purged</p>
        <p>• Internal vs External isolated</p>
        <p>• ./.temp auto-cleaned per asset</p>
      </div>
    </aside>
  );
};
