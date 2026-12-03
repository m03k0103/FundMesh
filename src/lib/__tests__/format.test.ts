import { describe, expect, it } from 'vitest';
import { formatYen, formatYenCompact, getEdgeColor, getEdgeSize, getNodeTypeLabel } from '../format';

describe('FundMesh formatting helpers', () => {
  it('formats yen and compact yen cleanly', () => {
    expect(formatYen(1458640907)).toBe('1,458,640,907円');
    expect(formatYen(0)).toBe('0円');
    expect(formatYenCompact(1458640907)).toBe('14.59億円');
    expect(formatYenCompact(500000)).toBe('50万円');
    expect(formatYenCompact(5000)).toBe('5,000円');
  });

  it('returns distinct labels and edge colors for income and expense', () => {
    expect(getNodeTypeLabel('party')).toBe('政党');
    expect(getNodeTypeLabel('organization')).toBe('政治団体');
    expect(getEdgeColor('income', 'dark')).not.toBe(getEdgeColor('expense', 'dark'));
    expect(getEdgeSize(100_000_000, 'income')).toBeGreaterThan(getEdgeSize(10_000, 'income'));
  });
});
