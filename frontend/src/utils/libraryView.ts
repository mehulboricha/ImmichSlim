import type { CandidateItem } from '../types';

export type SortMode =
  | 'size_desc'
  | 'size_asc'
  | 'age_desc'
  | 'age_asc'
  | 'videos_first'
  | 'name_asc';

export const SORT_OPTIONS: { id: SortMode; label: string }[] = [
  { id: 'size_desc', label: 'Size: Largest First' },
  { id: 'videos_first', label: 'Videos First (Largest)' },
  { id: 'age_desc', label: 'Age: Oldest First' },
  { id: 'age_asc', label: 'Age: Newest First' },
  { id: 'size_asc', label: 'Size: Smallest First' },
  { id: 'name_asc', label: 'Name / Path (A–Z)' },
];

export function filterAndSortCandidates(
  candidates: CandidateItem[],
  query: string,
  sortMode: SortMode
): CandidateItem[] {
  const q = query.trim().toLowerCase();
  const filtered = q
    ? candidates.filter((c) => {
        const hay = `${c.filename || ''} ${c.original_path || ''} ${c.user_name || ''} ${c.source_name || ''}`.toLowerCase();
        return hay.includes(q);
      })
    : [...candidates];

  filtered.sort((a, b) => {
    switch (sortMode) {
      case 'size_desc':
        return (b.size_bytes || 0) - (a.size_bytes || 0);
      case 'size_asc':
        return (a.size_bytes || 0) - (b.size_bytes || 0);
      case 'age_desc':
        return (b.age_days || 0) - (a.age_days || 0);
      case 'age_asc':
        return (a.age_days || 0) - (b.age_days || 0);
      case 'videos_first': {
        const av = a.media_type === 'video' ? 1 : 0;
        const bv = b.media_type === 'video' ? 1 : 0;
        if (av !== bv) return bv - av;
        return (b.size_bytes || 0) - (a.size_bytes || 0);
      }
      case 'name_asc':
      default:
        return (a.original_path || a.filename || '').localeCompare(b.original_path || b.filename || '');
    }
  });
  return filtered;
}
