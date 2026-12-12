import { describe, expect, it, vi } from 'vitest';
import {
  appendAll,
  fetchStaticGraphTier,
  filterSearchRows,
  preloadSearchIndex,
  unpackCompactGraph,
  unpackSearchIndex,
  type CompactGraphPayload,
  type CompactSearchPayload,
} from '../api';

describe('staticSnapshot helpers', () => {
  it('unpacks compact graph node and edge tuples into typed row objects', () => {
    const payload: CompactGraphPayload = {
      fiscal_year: 'R7',
      lod: 1,
      node_cols: [
        'fiscal_year',
        'node_id',
        'node_type',
        'label',
        'party_name',
        'color',
        'x',
        'y',
        'size',
        'total_in',
        'total_out',
        'total_volume',
        'lod_tier',
        'org_category',
        'prefecture',
        'occupation',
        'diet_member_id',
        'house',
        'source_pdf_name',
        'source_pdf_url',
      ],
      nodes: [
        [
          'R7',
          'org:1',
          'organization',
          '自由民主党本部',
          '自民',
          '#1E40AF',
          10.5,
          -20.25,
          12.0,
          1000,
          500,
          1500,
          1,
          '政党',
          '東京都',
          '',
          '',
          '',
          '001.pdf',
          'https://example.com/001.pdf',
        ],
      ],
      edge_cols: [
        'fiscal_year',
        'edge_id',
        'source_id',
        'target_id',
        'edge_type',
        'amount',
        'tx_count',
        'lod_tier',
        'category',
        'source_pdf_name',
        'source_pdf_url',
      ],
      edges: [
        [
          'R7',
          'e:1',
          'corp:1',
          'org:1',
          'income',
          1000,
          1,
          1,
          '法人寄附',
          '001.pdf',
          'https://example.com/001.pdf',
        ],
      ],
    };

    const result = unpackCompactGraph(payload);
    expect(result.fiscal_year).toBe('R7');
    expect(result.lod).toBe(1);
    expect(result.nodes).toHaveLength(1);
    expect(result.nodes[0].node_id).toBe('org:1');
    expect(result.nodes[0].x).toBe(10.5);
    expect(result.nodes[0].source_pdf_url).toBe('https://example.com/001.pdf');
    expect(result.edges).toHaveLength(1);
    expect(result.edges[0].edge_id).toBe('e:1');
    expect(result.edges[0].amount).toBe(1000);
  });

  it('unpacks search index and filters 1-2 char Japanese queries preserving volume order and limit', () => {
    const payload: CompactSearchPayload = {
      fiscal_year: 'R7',
      cols: [
        'node_id',
        'node_type',
        'label',
        'party_name',
        'color',
        'x',
        'y',
        'size',
        'total_volume',
        'lod_tier',
        'prefecture',
      ],
      rows: [
        ['pol:1', 'politician', '岸田 文雄', '自民', '#1E40AF', 1, 2, 10, 500_000_000, 1, '広島県'],
        ['org:2', 'organization', '自由民主党東京都支部', '自民', '#1E40AF', 3, 4, 9, 300_000_000, 1, '東京都'],
        ['corp:3', 'corp', '東京印刷株式会社', '', '#F59E0B', 5, 6, 4, 200_000, 3, '東京都'],
        ['indiv:4', 'individual', '個人（東京都・会社員）', '', '#94A3B8', 7, 8, 3, 50_000, 3, '東京都'],
      ],
    };

    const unpacked = unpackSearchIndex(payload);
    expect(unpacked[0].fiscal_year).toBe('R7');
    expect(unpacked[0].source_pdf_url).toBe('');
    expect(unpacked[0].total_in).toBe(0);

    // 2-char kanji query on label
    expect(filterSearchRows(unpacked, '岸田', 15).map((r) => r.node_id)).toEqual(['pol:1']);

    // 2-char kanji query matching party_name across multiple rows
    expect(filterSearchRows(unpacked, '自民', 15).map((r) => r.node_id)).toEqual(['pol:1', 'org:2']);

    // Prefecture match including Tier 3 nodes, respecting limit truncation
    expect(filterSearchRows(unpacked, '東京', 2).map((r) => r.node_id)).toEqual(['org:2', 'corp:3']);

    // Empty / whitespace query
    expect(filterSearchRows(unpacked, '   ', 15)).toEqual([]);
  });

  it('fetches and merges multi-chunk graph and search manifests seamlessly', async () => {
    const mockRoutes: Record<string, unknown> = {
      '/data/graph_R9_t2.json': {
        fiscal_year: 'R9',
        lod: 2,
        chunks: ['graph_R9_t2_p1.json', 'graph_R9_t2_p2.json'],
      },
      '/data/graph_R9_t2_p1.json': {
        fiscal_year: 'R9',
        lod: 2,
        node_cols: ['fiscal_year', 'node_id', 'node_type', 'label', 'party_name', 'color', 'x', 'y', 'size', 'total_in', 'total_out', 'total_volume', 'lod_tier', 'org_category', 'prefecture', 'occupation', 'diet_member_id', 'house', 'source_pdf_name', 'source_pdf_url'],
        nodes: [['R9', 'org:1', 'organization', '甲団体', '自民', '#1E40AF', 1, 2, 8, 100, 50, 150, 2, '政党', '東京都', '', '', '', 'a.pdf', '']],
        edge_cols: ['fiscal_year', 'edge_id', 'source_id', 'target_id', 'edge_type', 'amount', 'tx_count', 'lod_tier', 'category', 'source_pdf_name', 'source_pdf_url'],
        edges: [],
      },
      '/data/graph_R9_t2_p2.json': {
        fiscal_year: 'R9',
        lod: 2,
        node_cols: ['fiscal_year', 'node_id', 'node_type', 'label', 'party_name', 'color', 'x', 'y', 'size', 'total_in', 'total_out', 'total_volume', 'lod_tier', 'org_category', 'prefecture', 'occupation', 'diet_member_id', 'house', 'source_pdf_name', 'source_pdf_url'],
        nodes: [['R9', 'corp:2', 'corp', '乙株式会社', '', '#F59E0B', 3, 4, 5, 0, 100, 100, 2, '', '東京都', '', '', '', 'a.pdf', '']],
        edge_cols: ['fiscal_year', 'edge_id', 'source_id', 'target_id', 'edge_type', 'amount', 'tx_count', 'lod_tier', 'category', 'source_pdf_name', 'source_pdf_url'],
        edges: [['R9', 'e:1', 'corp:2', 'org:1', 'income', 100, 1, 2, '法人寄附', 'a.pdf', '']],
      },
      '/data/search_R9_all.json': {
        fiscal_year: 'R9',
        chunks: ['search_R9_all_p1.json', 'search_R9_all_p2.json'],
      },
      '/data/search_R9_all_p1.json': {
        fiscal_year: 'R9',
        cols: ['node_id', 'node_type', 'label', 'party_name', 'color', 'x', 'y', 'size', 'total_volume', 'lod_tier', 'prefecture'],
        rows: [['org:1', 'organization', '甲団体', '自民', '#1E40AF', 1, 2, 8, 150, 2, '東京都']],
      },
      '/data/search_R9_all_p2.json': {
        fiscal_year: 'R9',
        cols: ['node_id', 'node_type', 'label', 'party_name', 'color', 'x', 'y', 'size', 'total_volume', 'lod_tier', 'prefecture'],
        rows: [['corp:2', 'corp', '乙株式会社', '', '#F59E0B', 3, 4, 5, 100, 2, '東京都']],
      },
    };

    const fetchSpy = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const body = mockRoutes[url];
      if (!body) {
        return new Response('Not Found', { status: 404 });
      }
      return new Response(JSON.stringify(body), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      });
    });
    vi.stubGlobal('fetch', fetchSpy);
    try {
      const tier2 = await fetchStaticGraphTier('R9', 2);
      expect(tier2).not.toBeNull();
      expect(tier2!.nodes.map((n) => n.node_id)).toEqual(['org:1', 'corp:2']);
      expect(tier2!.edges.map((e) => e.edge_id)).toEqual(['e:1']);

      const searchRows = await preloadSearchIndex('R9');
      expect(searchRows).not.toBeNull();
      expect(searchRows!.map((r) => r.node_id)).toEqual(['org:1', 'corp:2']);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('appends 200,000+ items via appendAll without throwing RangeError', () => {
    const target: number[] = [];
    const batch = Array.from({ length: 200_000 }, (_, i) => i);
    appendAll(target, batch);
    expect(target).toHaveLength(200_000);
    expect(target[0]).toBe(0);
    expect(target[199_999]).toBe(199_999);
  });
});
