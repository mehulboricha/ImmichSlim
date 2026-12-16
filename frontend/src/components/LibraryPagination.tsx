import React from 'react';
import { ChevronLeft, ChevronRight, Search } from 'lucide-react';
import { SORT_OPTIONS, type SortMode } from '../utils/libraryView';

interface LibraryControlsProps {
  search: string;
  onSearchChange: (v: string) => void;
  sortMode: SortMode;
  onSortChange: (m: SortMode) => void;
  totalFiltered: number;
  selectedCount: number;
  onSelectTopN: (n: number) => void;
  onToggleSelectAll: () => void;
  onClearSelection: () => void;
  allFilteredSelected: boolean;
}

export const LibraryControls: React.FC<LibraryControlsProps> = ({
  search,
  onSearchChange,
  sortMode,
  onSortChange,
  totalFiltered,
  selectedCount,
  onSelectTopN,
  onToggleSelectAll,
  onClearSelection,
  allFilteredSelected,
}) => (
  <div className="flex flex-wrap items-center justify-between gap-2.5 text-xs">
    <div className="flex items-center gap-2 flex-wrap flex-1 min-w-[240px]">
      <div className="relative flex-1 max-w-xs min-w-[180px]">
        <Search className="w-3.5 h-3.5 text-slate-500 absolute left-2.5 top-2" />
        <input
          type="text"
          value={search}
          onChange={(e) => onSearchChange(e.target.value)}
          placeholder="Search filename, folder, or user..."
          className="input-field pl-8 py-1.5 text-xs"
        />
      </div>
      <select
        value={sortMode}
        onChange={(e) => onSortChange(e.target.value as SortMode)}
        className="input-field w-auto py-1.5 text-xs"
      >
        {SORT_OPTIONS.map((o) => (
          <option key={o.id} value={o.id}>
            {o.label}
          </option>
        ))}
      </select>
    </div>

    {totalFiltered > 0 && (
      <div className="flex items-center gap-1.5 flex-wrap">
        <button onClick={() => onSelectTopN(5)} className="btn-secondary py-1 px-2.5 text-xs">
          Top 5
        </button>
        {totalFiltered > 5 && (
          <button onClick={() => onSelectTopN(25)} className="btn-secondary py-1 px-2.5 text-xs">
            Top 25
          </button>
        )}
        {totalFiltered > 25 && (
          <button onClick={() => onSelectTopN(100)} className="btn-secondary py-1 px-2.5 text-xs">
            Top 100
          </button>
        )}
        <button onClick={onToggleSelectAll} className="btn-secondary py-1 px-2.5 text-xs">
          {allFilteredSelected ? 'Clear All' : `Select All (${totalFiltered})`}
        </button>
        {selectedCount > 0 && !allFilteredSelected && (
          <button onClick={onClearSelection} className="text-[11px] text-slate-400 hover:text-slate-200 px-1.5">
            Clear ({selectedCount})
          </button>
        )}
      </div>
    )}
  </div>
);

interface PaginationBarProps {
  page: number;
  pageSize: number;
  totalItems: number;
  onPageChange: (p: number) => void;
  onPageSizeChange: (s: number) => void;
}

export const PaginationBar: React.FC<PaginationBarProps> = ({
  page,
  pageSize,
  totalItems,
  onPageChange,
  onPageSizeChange,
}) => {
  if (totalItems === 0) return null;
  const totalPages = Math.max(1, Math.ceil(totalItems / pageSize));
  const start = (page - 1) * pageSize + 1;
  const end = Math.min(totalItems, page * pageSize);

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 pt-1 text-xs text-slate-400">
      <span>
        Showing <strong className="text-slate-200">{start}–{end}</strong> of{' '}
        <strong className="text-slate-200">{totalItems}</strong>
      </span>
      <div className="flex items-center gap-2">
        <select
          value={pageSize}
          onChange={(e) => onPageSizeChange(Number(e.target.value))}
          className="input-field w-auto py-1 text-xs"
        >
          {[25, 50, 100].map((sz) => (
            <option key={sz} value={sz}>
              {sz} / page
            </option>
          ))}
        </select>
        <button
          disabled={page <= 1}
          onClick={() => onPageChange(Math.max(1, page - 1))}
          className="btn-secondary py-1 px-2"
        >
          <ChevronLeft className="w-3.5 h-3.5" />
        </button>
        <span className="font-mono text-slate-300 px-1">
          {page} / {totalPages}
        </span>
        <button
          disabled={page >= totalPages}
          onClick={() => onPageChange(Math.min(totalPages, page + 1))}
          className="btn-secondary py-1 px-2"
        >
          <ChevronRight className="w-3.5 h-3.5" />
        </button>
      </div>
    </div>
  );
};
