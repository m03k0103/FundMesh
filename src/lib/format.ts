import type { EdgeType, NodeType } from '../types/graph';

export function formatYen(amount: number | null | undefined): string {
  const n = Number(amount) || 0;
  if (n === 0) return '0円';
  return `${Math.round(n).toLocaleString('ja-JP')}円`;
}

export function formatYenCompact(amount: number | null | undefined): string {
  const n = Number(amount) || 0;
  if (n >= 100_000_000) {
    return `${(n / 100_000_000).toFixed(2)}億円`;
  }
  if (n >= 10_000) {
    return `${Math.round(n / 10_000).toLocaleString('ja-JP')}万円`;
  }
  return `${Math.round(n).toLocaleString('ja-JP')}円`;
}

export function getNodeTypeLabel(type: NodeType): string {
  switch (type) {
    case 'party':
      return '政党';
    case 'politician':
      return '国会議員';
    case 'organization':
      return '政治団体';
    case 'corp':
      return '法人・団体';
    case 'individual':
      return '個人';
    case 'other_income':
      return 'その他の収入';
    case 'other_expense':
      return 'その他の支出';
    default:
      return type;
  }
}

export function getEdgeTypeLabel(type: EdgeType): string {
  switch (type) {
    case 'income':
      return '収入（寄附等）';
    case 'expense':
      return '支出（交付金・支出）';
    case 'affiliation':
      return '所属・関係紐づけ';
    default:
      return type;
  }
}

export function getEdgeColor(type: EdgeType, theme: 'dark' | 'light'): string {
  if (type === 'income') {
    return theme === 'dark' ? '#38bdf8' : '#0284c7';
  }
  if (type === 'expense') {
    return theme === 'dark' ? '#fb7185' : '#e11d48';
  }
  return theme === 'dark' ? 'rgba(148, 163, 184, 0.35)' : 'rgba(100, 116, 139, 0.35)';
}

export function getEdgeSize(amount: number, type: EdgeType): number {
  if (type === 'affiliation') return 0.9;
  if (amount <= 0) return 0.8;
  return Math.max(0.8, Math.min(5.0, Math.log10(Math.max(1000, amount)) - 2.4));
}
