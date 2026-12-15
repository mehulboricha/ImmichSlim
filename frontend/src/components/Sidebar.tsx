import React from 'react';
import {
  Activity,
  Cloud,
  FileSearch,
  FolderOpen,
  History,
  LayoutDashboard,
  Settings,
} from 'lucide-react';
import type { TabId } from '../types';

interface SidebarProps {
  activeTab: TabId;
  onSelect: (tab: TabId) => void;
  pipelineRunning: boolean;
}

const NAV_ITEMS: { id: TabId; label: string; icon: React.FC<any>; shortcut: string }[] = [
  { id: 'dashboard', label: 'Dashboard', icon: LayoutDashboard, shortcut: '1' },
  { id: 'internal', label: 'Internal Library', icon: Cloud, shortcut: '2' },
  { id: 'external', label: 'External Library', icon: FolderOpen, shortcut: '3' },
  { id: 'studio', label: 'Processing Studio', icon: Activity, shortcut: '4' },
  { id: 'inspector', label: 'Metadata Inspector', icon: FileSearch, shortcut: '5' },
  { id: 'settings', label: 'Settings', icon: Settings, shortcut: '6' },
  { id: 'history', label: 'History & Reports', icon: History, shortcut: '7' },
];

export const Sidebar: React.FC<SidebarProps> = ({ activeTab, onSelect, pipelineRunning }) => {
  return (
    <aside className="w-60 shrink-0 border-r border-slate-800/80 bg-[#0b101b] p-3 flex flex-col justify-between hidden lg:flex">
      <nav className="space-y-1">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const active = activeTab === item.id;
          return (
            <button
              key={item.id}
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
                  <span className="w-2 h-2 rounded-full bg-emerald-400 animate-ping" />
                )}
                <kbd className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800/90 text-slate-500 border border-slate-700/70">
                  {item.shortcut}
                </kbd>
              </span>
            </button>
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
