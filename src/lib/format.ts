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

export function getNodeTypeLabel(type: NodeType, orgCategory?: string): string {
  switch (type) {
    case 'party':
      return '政党';
    case 'politician':
      return '国会議員';
    case 'organization':
      return '政治団体';
    case 'corp':
      return orgCategory === '政治団体' ? '政治団体' : '法人・団体';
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
  if (type === 'affiliation') return 0.5;
  if (amount <= 0) return 0.3;
  return Math.max(0.3, Math.min(1.2, 0.3 + (Math.log10(Math.max(1000, amount)) - 3) * 0.15));
}

const PARTY_FORMAL_NAMES: Record<string, string> = {
  自民: '自由民主党',
  立憲: '立憲民主党',
  維新: '日本維新の会',
  国民: '国民民主党',
  公明: '公明党',
  参政: '参政党',
  みらい: 'チームみらい',
  共産: '日本共産党',
  いのち: 'いのちの党（旧・れいわ新選組）',
  社民: '社会民主党',
  保守: '日本保守党',
  中道: '中道改革連合',
  民主改革の会: '民主改革の会',
  沖縄: '沖縄の風',
  無所属: '無所属',
};

export function getPartyFormalName(partyName: string): string {
  const key = (partyName || '').trim();
  return PARTY_FORMAL_NAMES[key] ?? key;
}

export function formatPrefectureDisplay(prefecture: string | null | undefined): string {
  const trimmed = (prefecture || '').trim();
  return trimmed === '総務省' ? '全国' : trimmed;
}

/** 国税庁 13 桁法人番号（先頭チェックディジット含む）の妥当性を検証する。 */
export function isValidCorporateNumber(value: string | null | undefined): boolean {
  const s = (value || '').trim();
  if (!/^[1-9]\d{12}$/.test(s)) return false;
  let total = 0;
  for (let i = 0; i < 12; i++) {
    const ch = Number(s[12 - i]);
    const weight = i % 2 === 0 ? 1 : 2;
    total += ch * weight;
  }
  const expectedCheckDigit = 9 - (total % 9);
  return Number(s[0]) === expectedCheckDigit;
}

/** 法人番号が特定されている法人ノード向けの国税庁法人番号公表サイト URL を返す。 */
export function getNtaCorporateUrl(
  nodeId: string | null | undefined,
  nodeType?: string | null
): string | null {
  if (nodeType && nodeType !== 'corp') return null;
  const s = (nodeId || '').trim();
  if (!isValidCorporateNumber(s)) return null;
  return `https://www.houjin-bangou.nta.go.jp/henkorireki-johoto.html?selHouzinNo=${s}`;
}
