import { describe, expect, it, vi } from 'vitest';
import {
  appendAll,
  fetchStaticGraphTier,
  filterSearchRows,
  mergeNeighborEdges,
  partitionDetailEdges,
  preloadSearchIndex,
  unpackCompactGraph,
  unpackSearchIndex,
  type CompactGraphPayload,
  type CompactSearchPayload,
} from '../api';

describe('staticSnapshot helpers', () => {
  const UID_ORG1 = 'D000000000001';
  const UID_ORG2 = 'D000000000002';
  const UID_POL1 = 'M000000000001';
  const UID_CORP1 = 'U000000000001';
  const UID_CORP2 = 'U000000000002';
  const UID_CORP3 = 'U000000000003';
  const UID_INDIV4 = 'P000000000004';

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
        'report_uid',
      ],
      nodes: [
        [
          'R7',
          UID_ORG1,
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
          9001,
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
        'report_uid',
      ],
      edges: [
        [
          'R7',
          `R7:${UID_CORP1}>${UID_ORG1}:income:1234abcd`,
          UID_CORP1,
          UID_ORG1,
          'income',
          1000,
          1,
          1,
          '法人寄附',
          '001.pdf',
          'https://example.com/001.pdf',
          9001,
        ],
      ],
    };

    const result = unpackCompactGraph(payload);
    expect(result.fiscal_year).toBe('R7');
    expect(result.lod).toBe(1);
    expect(result.nodes).toHaveLength(1);
    expect(result.nodes[0].node_id).toBe(UID_ORG1);
    expect(result.nodes[0].report_uid).toBe(9001);
    expect(result.nodes[0].x).toBe(10.5);
    expect(result.nodes[0].source_pdf_url).toBe('https://example.com/001.pdf');
    expect(result.edges).toHaveLength(1);
    expect(result.edges[0].edge_id).toBe(`R7:${UID_CORP1}>${UID_ORG1}:income:1234abcd`);
    expect(result.edges[0].amount).toBe(1000);
    expect(result.edges[0].report_uid).toBe(9001);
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
        [UID_POL1, 'politician', '岸田 文雄', '自民', '#1E40AF', 1, 2, 10, 500_000_000, 1, '広島県'],
        [UID_ORG2, 'organization', '自由民主党東京都支部', '自民', '#1E40AF', 3, 4, 9, 300_000_000, 1, '東京都'],
        [UID_CORP3, 'corp', '東京印刷株式会社', '', '#F59E0B', 5, 6, 4, 200_000, 3, '東京都'],
        [UID_INDIV4, 'individual', '個人（東京都・会社員）', '', '#94A3B8', 7, 8, 3, 50_000, 3, '東京都'],
      ],
    };

    const unpacked = unpackSearchIndex(payload);
    expect(unpacked[0].fiscal_year).toBe('R7');
    expect(unpacked[0].source_pdf_url).toBe('');
    expect(unpacked[0].total_in).toBe(0);

    // 2-char kanji query on label
    expect(filterSearchRows(unpacked, '岸田', 15).map((r) => r.node_id)).toEqual([UID_POL1]);

    // 2-char kanji query matching party_name across multiple rows
    expect(filterSearchRows(unpacked, '自民', 15).map((r) => r.node_id)).toEqual([UID_POL1, UID_ORG2]);

    // Prefecture match including Tier 3 nodes, respecting limit truncation
    expect(filterSearchRows(unpacked, '東京', 2).map((r) => r.node_id)).toEqual([UID_ORG2, UID_CORP3]);

    // Empty / whitespace query
    expect(filterSearchRows(unpacked, '   ', 15)).toEqual([]);
  });

  it('fetches and merges multi-chunk graph and search manifests seamlessly', async () => {
    const edgeId = `R9:${UID_CORP2}>${UID_ORG1}:income:1234abcd`;
    const mockRoutes: Record<string, unknown> = {
      '/data/graph_R9_t2.json': {
        fiscal_year: 'R9',
        lod: 2,
        chunks: ['graph_R9_t2_p1.json', 'graph_R9_t2_p2.json'],
      },
      '/data/graph_R9_t2_p1.json': {
        fiscal_year: 'R9',
        lod: 2,
        node_cols: ['fiscal_year', 'node_id', 'node_type', 'label', 'party_name', 'color', 'x', 'y', 'size', 'total_in', 'total_out', 'total_volume', 'lod_tier', 'org_category', 'prefecture', 'occupation', 'diet_member_id', 'house', 'source_pdf_name', 'source_pdf_url', 'report_uid'],
        nodes: [['R9', UID_ORG1, 'organization', '甲団体', '自民', '#1E40AF', 1, 2, 8, 100, 50, 150, 2, '政党', '東京都', '', '', '', 'a.pdf', '', 9001]],
        edge_cols: ['fiscal_year', 'edge_id', 'source_id', 'target_id', 'edge_type', 'amount', 'tx_count', 'lod_tier', 'category', 'source_pdf_name', 'source_pdf_url', 'report_uid'],
        edges: [],
      },
      '/data/graph_R9_t2_p2.json': {
        fiscal_year: 'R9',
        lod: 2,
        node_cols: ['fiscal_year', 'node_id', 'node_type', 'label', 'party_name', 'color', 'x', 'y', 'size', 'total_in', 'total_out', 'total_volume', 'lod_tier', 'org_category', 'prefecture', 'occupation', 'diet_member_id', 'house', 'source_pdf_name', 'source_pdf_url', 'report_uid'],
        nodes: [['R9', UID_CORP2, 'corp', '乙株式会社', '', '#F59E0B', 3, 4, 5, 0, 100, 100, 2, '', '東京都', '', '', '', 'a.pdf', '', 0]],
        edge_cols: ['fiscal_year', 'edge_id', 'source_id', 'target_id', 'edge_type', 'amount', 'tx_count', 'lod_tier', 'category', 'source_pdf_name', 'source_pdf_url', 'report_uid'],
        edges: [['R9', edgeId, UID_CORP2, UID_ORG1, 'income', 100, 1, 2, '法人寄附', 'a.pdf', '', 9001]],
      },
      '/data/search_R9_all.json': {
        fiscal_year: 'R9',
        chunks: ['search_R9_all_p1.json', 'search_R9_all_p2.json'],
      },
      '/data/search_R9_all_p1.json': {
        fiscal_year: 'R9',
        cols: ['node_id', 'node_type', 'label', 'party_name', 'color', 'x', 'y', 'size', 'total_volume', 'lod_tier', 'prefecture'],
        rows: [[UID_ORG1, 'organization', '甲団体', '自民', '#1E40AF', 1, 2, 8, 150, 2, '東京都']],
      },
      '/data/search_R9_all_p2.json': {
        fiscal_year: 'R9',
        cols: ['node_id', 'node_type', 'label', 'party_name', 'color', 'x', 'y', 'size', 'total_volume', 'lod_tier', 'prefecture'],
        rows: [[UID_CORP2, 'corp', '乙株式会社', '', '#F59E0B', 3, 4, 5, 100, 2, '東京都']],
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
      expect(tier2!.nodes.map((n) => n.node_id)).toEqual([UID_ORG1, UID_CORP2]);
      expect(tier2!.edges.map((e) => e.edge_id)).toEqual([edgeId]);

      const searchRows = await preloadSearchIndex('R9');
      expect(searchRows).not.toBeNull();
      expect(searchRows!.map((r) => r.node_id)).toEqual([UID_ORG1, UID_CORP2]);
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

  it('falls back to loaded graph edges when API edges are empty and deduplicates with API precedence', () => {
    const mkEdge = (
      edge_id: string,
      source_id: string,
      target_id: string,
      amount: number,
      edge_type: 'income' | 'expense' | 'affiliation' = 'income'
    ) => ({
      fiscal_year: 'R7',
      edge_id,
      source_id,
      target_id,
      edge_type,
      amount,
      tx_count: 1,
      lod_tier: 2,
      category: '',
      source_pdf_name: '',
      source_pdf_url: '',
      report_uid: 100,
    });

    const loaded = [
      mkEdge('e_shared', UID_CORP1, UID_ORG1, 500_000),
      mkEdge('e_loaded_only', UID_ORG1, UID_CORP2, 300_000, 'expense'),
      mkEdge('e_other_in', `${UID_ORG1}#other_in`, UID_ORG1, 999_000),
      mkEdge('e_other_out', UID_ORG1, `${UID_ORG1}#other_out`, 888_000, 'expense'),
    ];
    const apiUpdated = [
      mkEdge('e_shared', UID_CORP1, UID_ORG1, 750_000),
      mkEdge('e_api_only', UID_INDIV4, UID_ORG1, 120_000),
    ];

    // Fallback when D1 returns empty (e.g. 404 or partial remote seed)
    expect(mergeNeighborEdges([], loaded).map((e) => e.edge_id)).toEqual(['e_shared', 'e_loaded_only']);

    // Deduplicate preferring API edge while preserving loaded-only edges and excluding synthetic #other_*
    const merged = mergeNeighborEdges(apiUpdated, loaded);
    expect(merged.map((e) => e.edge_id)).toEqual(['e_shared', 'e_api_only', 'e_loaded_only']);
    expect(merged[0].amount).toBe(750_000);
  });

  it('deduplicates same-source income and counterparty expense on organization detail popups while keeping unilateral flows', () => {
    const mkNode = (node_id: string, node_type: 'organization' | 'corp') => ({
      fiscal_year: 'R7',
      node_id,
      node_type,
      label: node_id,
      party_name: node_type === 'organization' ? '自民' : '',
      color: '#D32F2F',
      x: 0,
      y: 0,
      size: 6,
      total_in: 100,
      total_out: 100,
      total_volume: 200,
      lod_tier: 1,
      org_category: node_type === 'organization' ? '資金管理団体' : '民間企業',
      prefecture: '東京都',
      occupation: '',
      diet_member_id: '',
      house: '',
      source_pdf_name: '',
      source_pdf_url: '',
    });
    const mkEdge = (
      edge_id: string,
      source_id: string,
      target_id: string,
      edge_type: 'income' | 'expense' | 'affiliation',
      amount: number
    ) => ({
      fiscal_year: 'R7',
      edge_id,
      source_id,
      target_id,
      edge_type,
      amount,
      tx_count: 1,
      lod_tier: 1,
      category: '',
      source_pdf_name: '',
      source_pdf_url: '',
      report_uid: 100,
    });

    const orgNode = mkNode(UID_ORG1, 'organization');
    const edges = [
      // Duplicate reported transfer from UID_ORG2 -> UID_ORG1 (receiver income + sender expense)
      mkEdge('e_inc_dup', UID_ORG2, UID_ORG1, 'income', 18_000_000),
      mkEdge('e_exp_dup', UID_ORG2, UID_ORG1, 'expense', 18_000_000),
      // Unilateral counterparty expense (receiver report lacked income edge) -> kept
      mkEdge('e_exp_unilateral', UID_CORP1, UID_ORG1, 'expense', 2_000_000),
      // Duplicate outgoing transfer UID_ORG1 -> UID_CORP2
      mkEdge('e_out_exp_dup', UID_ORG1, UID_CORP2, 'expense', 500_000),
      mkEdge('e_out_inc_dup', UID_ORG1, UID_CORP2, 'income', 500_000),
      // Unilateral counterparty income on outgoing -> kept
      mkEdge('e_out_inc_unilateral', UID_ORG1, UID_CORP3, 'income', 300_000),
      // Affiliation
      mkEdge('e_aff', UID_POL1, UID_ORG1, 'affiliation', 1_000_000),
    ];

    const part = partitionDetailEdges(orgNode, edges);
    expect(part.incoming.map((e) => e.edge_id)).toEqual(['e_inc_dup', 'e_exp_unilateral']);
    expect(part.outgoing.map((e) => e.edge_id)).toEqual(['e_out_exp_dup', 'e_out_inc_unilateral']);
    expect(part.affiliations.map((e) => e.edge_id)).toEqual(['e_aff']);

    // Non-organization node preserves all incoming edges without filtering
    const corpNode = mkNode(UID_CORP1, 'corp');
    const corpPart = partitionDetailEdges(corpNode, [
      mkEdge('e_c1', UID_ORG1, UID_CORP1, 'expense', 100_000),
      mkEdge('e_c2', UID_ORG1, UID_CORP1, 'income', 100_000),
    ]);
    expect(corpPart.incoming.map((e) => e.edge_id)).toEqual(['e_c1', 'e_c2']);
  });
});
