import { describe, expect, it, vi } from 'vitest';
import {
  aggregateCounterpartyFlows,
  appendAll,
  checkOrganizationBalance,
  clearNeighborCache,
  clearTileCache,
  fetchNodeNeighbors,
  fetchOverviewGraph,
  fetchSpatialTile,
  fetchTileIndex,
  getCachedNodeNeighbors,
  isSearchIndexReady,
  mergeNeighborEdges,
  partitionDetailEdges,
  preloadSearchIndex,
  resetSearchClientState,
  searchNodes,
  unpackCompactGraph,
  type CompactGraphPayload,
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

  it('fetches chunked overview graph, spatial tile index, and tiles with LRU caching', async () => {
    const edgeId = `R9:${UID_CORP2}>${UID_ORG1}:income:1234abcd`;
    const mockRoutes: Record<string, unknown> = {
      '/data/overview_R9.json': {
        fiscal_year: 'R9',
        lod: 1,
        chunks: ['overview_R9_p1.json', 'overview_R9_p2.json'],
      },
      '/data/overview_R9_p1.json': {
        fiscal_year: 'R9',
        lod: 1,
        node_cols: ['fiscal_year', 'node_id', 'node_type', 'label', 'party_name', 'color', 'x', 'y', 'size', 'total_in', 'total_out', 'total_volume', 'lod_tier', 'org_category', 'prefecture', 'occupation', 'diet_member_id', 'house', 'source_pdf_name', 'source_pdf_url', 'report_uid'],
        nodes: [['R9', UID_ORG1, 'organization', '甲団体', '自民', '#1E40AF', 1, 2, 8, 100, 50, 150, 1, '政党', '東京都', '', '', '', 'a.pdf', '', 9001]],
        edge_cols: ['fiscal_year', 'edge_id', 'source_id', 'target_id', 'edge_type', 'amount', 'tx_count', 'lod_tier', 'category', 'source_pdf_name', 'source_pdf_url', 'report_uid'],
        edges: [],
      },
      '/data/overview_R9_p2.json': {
        fiscal_year: 'R9',
        lod: 1,
        node_cols: ['fiscal_year', 'node_id', 'node_type', 'label', 'party_name', 'color', 'x', 'y', 'size', 'total_in', 'total_out', 'total_volume', 'lod_tier', 'org_category', 'prefecture', 'occupation', 'diet_member_id', 'house', 'source_pdf_name', 'source_pdf_url', 'report_uid'],
        nodes: [['R9', UID_CORP2, 'corp', '乙株式会社', '', '#F59E0B', 3, 4, 5, 0, 100, 100, 1, '', '東京都', '', '', '', 'a.pdf', '', 0]],
        edge_cols: ['fiscal_year', 'edge_id', 'source_id', 'target_id', 'edge_type', 'amount', 'tx_count', 'lod_tier', 'category', 'source_pdf_name', 'source_pdf_url', 'report_uid'],
        edges: [['R9', edgeId, UID_CORP2, UID_ORG1, 'income', 100, 1, 1, '法人寄附', 'a.pdf', '', 9001]],
      },
      '/data/tiles_R9_index.json': {
        fiscal_year: 'R9',
        bounds: { min_x: -100, max_x: 100, min_y: -100, max_y: 100 },
        levels: [
          {
            z: 1,
            lod: 2,
            cols: 4,
            rows: 4,
            max_ratio: 0.55,
            tiles: [
              {
                key: '1:0_0',
                tx: 0,
                ty: 0,
                min_x: -100,
                max_x: -50,
                min_y: -100,
                max_y: -50,
                files: ['tiles/R9/1/0_0.json'],
                node_count: 1,
                edge_count: 0,
              },
            ],
          },
        ],
      },
      '/data/tiles/R9/1/0_0.json': {
        fiscal_year: 'R9',
        lod: 2,
        node_cols: ['fiscal_year', 'node_id', 'node_type', 'label', 'party_name', 'color', 'x', 'y', 'size', 'total_in', 'total_out', 'total_volume', 'lod_tier', 'org_category', 'prefecture', 'occupation', 'diet_member_id', 'house', 'source_pdf_name', 'source_pdf_url', 'report_uid'],
        nodes: [['R9', UID_INDIV4, 'individual', '個人（東京都・会社員）', '', '#94A3B8', -75, -75, 4, 0, 50, 50, 2, '', '東京都', '', '', '', 'a.pdf', '', 0]],
        edge_cols: ['fiscal_year', 'edge_id', 'source_id', 'target_id', 'edge_type', 'amount', 'tx_count', 'lod_tier', 'category', 'source_pdf_name', 'source_pdf_url', 'report_uid'],
        edges: [],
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
    clearTileCache();
    try {
      const overview = await fetchOverviewGraph('R9');
      expect(overview.nodes.map((n) => n.node_id)).toEqual([UID_ORG1, UID_CORP2]);
      expect(overview.edges.map((e) => e.edge_id)).toEqual([edgeId]);

      const idx = await fetchTileIndex('R9');
      expect(idx.levels[0].tiles).toHaveLength(1);

      const tileSpec = idx.levels[0].tiles[0];
      const t1 = await fetchSpatialTile('R9', tileSpec);
      expect(t1.nodes.map((n) => n.node_id)).toEqual([UID_INDIV4]);
      const callsBeforeCache = fetchSpy.mock.calls.length;
      const t1Cached = await fetchSpatialTile('R9', tileSpec);
      expect(t1Cached.nodes).toHaveLength(1);
      expect(fetchSpy.mock.calls.length).toBe(callsBeforeCache);
    } finally {
      clearTileCache();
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

  it('checkOrganizationBalance detects exact match vs income/expense mismatch against Form 2 totals', () => {
    const mkOrg = (total_in: number, total_out: number) => ({
      fiscal_year: 'R7',
      node_id: UID_ORG1,
      node_type: 'organization' as const,
      label: '甲団体',
      party_name: '自民',
      color: '#D32F2F',
      x: 0,
      y: 0,
      size: 10,
      total_in,
      total_out,
      total_volume: total_in + total_out,
      lod_tier: 1,
      org_category: '資金管理団体',
      prefecture: '東京都',
      occupation: '',
      diet_member_id: '',
      house: '',
      source_pdf_name: '',
      source_pdf_url: '',
    });
    const inEdge = {
      fiscal_year: 'R7',
      edge_id: 'e_in',
      source_id: UID_CORP1,
      target_id: UID_ORG1,
      edge_type: 'income' as const,
      amount: 100_000,
      tx_count: 1,
      lod_tier: 1,
      category: '寄附',
      source_pdf_name: '',
      source_pdf_url: '',
      report_uid: 100,
    };
    const outEdge = {
      fiscal_year: 'R7',
      edge_id: 'e_out',
      source_id: UID_ORG1,
      target_id: UID_CORP2,
      edge_type: 'expense' as const,
      amount: 200_000,
      tx_count: 1,
      lod_tier: 1,
      category: '組織活動費',
      source_pdf_name: '',
      source_pdf_url: '',
      report_uid: 100,
    };

    const ok = checkOrganizationBalance(mkOrg(150_000, 260_000), [inEdge], [outEdge], 50_000, 60_000);
    expect(ok).toEqual({
      incomeSum: 150_000,
      expenseSum: 260_000,
      incomeMatches: true,
      expenseMatches: true,
      isConsistent: true,
    });

    const incMismatch = checkOrganizationBalance(mkOrg(80_000, 260_000), [inEdge], [outEdge], 0, 60_000);
    expect(incMismatch.incomeMatches).toBe(false);
    expect(incMismatch.expenseMatches).toBe(true);
    expect(incMismatch.isConsistent).toBe(false);

    const expMismatch = checkOrganizationBalance(mkOrg(150_000, 0), [inEdge], [outEdge], 50_000, 0);
    expect(expMismatch.incomeMatches).toBe(true);
    expect(expMismatch.expenseMatches).toBe(false);
    expect(expMismatch.isConsistent).toBe(false);
  });

  it('caches fetchNodeNeighbors per year+nodeId and rejects pre-aborted searchNodes', async () => {
    clearNeighborCache();
    resetSearchClientState();
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/node/')) {
        return new Response(
          JSON.stringify({
            node: null,
            neighbors: [],
            edges: [],
            other_income_amount: 123,
            other_expense_amount: 456,
          }),
          { status: 200, headers: { 'content-type': 'application/json' } }
        );
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal('fetch', fetchMock);

    try {
      const first = await fetchNodeNeighbors('R7', UID_ORG1, 1000);
      const second = await fetchNodeNeighbors('R7', UID_ORG1, 1000);
      expect(first.other_income_amount).toBe(123);
      expect(second.other_expense_amount).toBe(456);
      expect(getCachedNodeNeighbors('R7', UID_ORG1)?.other_income_amount).toBe(123);
      expect(fetchMock).toHaveBeenCalledTimes(1);

      clearNeighborCache();
      expect(getCachedNodeNeighbors('R7', UID_ORG1)).toBeNull();
      await fetchNodeNeighbors('R7', UID_ORG1, 1000);
      expect(fetchMock).toHaveBeenCalledTimes(2);

      const ctrl = new AbortController();
      ctrl.abort();
      await expect(searchNodes('R7', '自民', 10, ctrl.signal)).rejects.toMatchObject({ name: 'AbortError' });
      expect(fetchMock).toHaveBeenCalledTimes(2);
    } finally {
      clearNeighborCache();
      resetSearchClientState();
      vi.unstubAllGlobals();
    }
  });

  it('searches chunked static search_index_R7 without calling /api/search and supports 全国/総務省 & limit', async () => {
    resetSearchClientState();
    const searchCols = [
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
    ];
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === '/data/search_index_R7.json') {
        return new Response(
          JSON.stringify({ fiscal_year: 'R7', chunks: ['search_index_R7_p1.json', 'search_index_R7_p2.json'] }),
          { status: 200, headers: { 'content-type': 'application/json' } }
        );
      }
      if (url === '/data/search_index_R7_p1.json') {
        return new Response(
          JSON.stringify({
            fiscal_year: 'R7',
            node_cols: searchCols,
            nodes: [
              [UID_ORG1, 'organization', '自由民主党本部', '自民', '#1E40AF', 1, 2, 10, 500, 300, 800, 1, '政党', '総務省'],
              [UID_ORG2, 'organization', '自由民主党埼玉県支部', '自民', '#1E40AF', 2, 3, 8, 200, 100, 300, 1, '政党の支部', '埼玉県'],
            ],
          }),
          { status: 200, headers: { 'content-type': 'application/json' } }
        );
      }
      if (url === '/data/search_index_R7_p2.json') {
        return new Response(
          JSON.stringify({
            fiscal_year: 'R7',
            node_cols: searchCols,
            nodes: [
              [UID_CORP1, 'corp', '自由株式会社', '', '#F59E0B', 4, 5, 5, 0, 100, 100, 2, '', '東京都'],
            ],
          }),
          { status: 200, headers: { 'content-type': 'application/json' } }
        );
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    try {
      expect(isSearchIndexReady('R7')).toBe(false);
      const ok = await preloadSearchIndex('R7');
      expect(ok).toBe(true);
      expect(isSearchIndexReady('R7')).toBe(true);

      const hitsAll = await searchNodes('R7', '自由', 10);
      expect(hitsAll.map((h) => h.node_id)).toEqual([UID_ORG1, UID_ORG2, UID_CORP1]);

      const hitsLimited = await searchNodes('R7', '自由', 2);
      expect(hitsLimited).toHaveLength(2);

      const hitsZenkoku = await searchNodes('R7', '全国', 10);
      expect(hitsZenkoku.map((h) => h.node_id)).toEqual([UID_ORG1]);

      // Cached result + static index: only the 3 static index fetches ran, zero /api/search calls
      expect(fetchMock).toHaveBeenCalledTimes(3);
    } finally {
      resetSearchClientState();
      vi.unstubAllGlobals();
    }
  });

  it('falls back to single-flight coalesced /api/search when static search_index is 404', async () => {
    resetSearchClientState();
    let resolveFirst!: (res: Response) => void;
    let apiSearchCalls = 0;
    const calledUrls: string[] = [];

    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      calledUrls.push(url);
      if (url === '/data/search_index_R7.json') {
        return Promise.resolve(new Response(null, { status: 404 }));
      }
      apiSearchCalls += 1;
      if (apiSearchCalls === 1) {
        return new Promise<Response>((resolve) => {
          resolveFirst = resolve;
        });
      }
      return Promise.resolve(
        new Response(
          JSON.stringify({
            results: [
              {
                fiscal_year: 'R7',
                node_id: UID_ORG2,
                node_type: 'organization',
                label: '最終クエリ団体',
                party_name: '',
                color: '#64748B',
                x: 0,
                y: 0,
                size: 5,
                total_in: 100,
                total_out: 0,
                total_volume: 100,
                lod_tier: 1,
                org_category: 'その他の政治団体',
                prefecture: '東京都',
                occupation: '',
                diet_member_id: '',
                house: '',
                source_pdf_name: '',
                source_pdf_url: '',
              },
            ],
          }),
          { status: 200, headers: { 'content-type': 'application/json' } }
        )
      );
    });
    vi.stubGlobal('fetch', fetchMock);

    try {
      const p1 = searchNodes('R7', '自', 10);
      // Wait for preloadSearchIndex 404 to finish and first /api/search to become in-flight
      await vi.waitFor(() => expect(apiSearchCalls).toBe(1));

      const p2 = searchNodes('R7', '自民', 10);
      const p3 = searchNodes('R7', '最終', 10);

      // Still only 1 /api/search in flight; p2 must be rejected as superseded
      expect(apiSearchCalls).toBe(1);
      await expect(p2).rejects.toMatchObject({ name: 'AbortError' });

      resolveFirst(new Response(JSON.stringify({ results: [] }), { status: 200, headers: { 'content-type': 'application/json' } }));
      expect(await p1).toEqual([]);
      const r3 = await p3;
      expect(r3.map((n) => n.node_id)).toEqual([UID_ORG2]);
      expect(apiSearchCalls).toBe(2);
      expect(calledUrls.some((u) => decodeURIComponent(u).includes('q=自民'))).toBe(false);
    } finally {
      resetSearchClientState();
      vi.unstubAllGlobals();
    }
  });

  it('aggregateCounterpartyFlows merges income and expense edges per counterparty with purpose labels', () => {
    const mkEdge = (
      edge_id: string,
      source_id: string,
      target_id: string,
      edge_type: 'income' | 'expense',
      amount: number,
      tx_count: number,
      category: string
    ) => ({
      fiscal_year: 'R7',
      edge_id,
      source_id,
      target_id,
      edge_type,
      amount,
      tx_count,
      lod_tier: 1,
      category,
      source_pdf_name: '',
      source_pdf_url: '',
      report_uid: 586,
    });

    const incMerged = aggregateCounterpartyFlows(
      [
        mkEdge('e1', UID_CORP1, UID_ORG1, 'income', 1_000_000, 1, '法人その他の団体'),
        mkEdge('e2', UID_CORP1, UID_ORG1, 'income', 500_000, 2, '政治資金パーティー対価'),
        mkEdge('e3', UID_ORG2, UID_ORG1, 'income', 2_000_000, 3, '交付金'),
      ],
      'incoming'
    );
    expect(incMerged.map((e) => [e.source_id, e.amount, e.tx_count, e.category])).toEqual([
      [UID_ORG2, 2_000_000, 3, '交付金'],
      [UID_CORP1, 1_500_000, 3, '寄附・政治資金パーティー対価'],
    ]);

    const expMerged = aggregateCounterpartyFlows(
      [
        mkEdge('ex1', UID_ORG1, UID_CORP2, 'expense', 150_000, 12, '経常経費/光熱水費（電気料金(事務所・1月分) ほか11件）'),
        mkEdge('ex2', UID_ORG1, UID_CORP2, 'expense', 30_000, 1, '経常経費/事務所費（口座振替手数料）'),
        mkEdge('ex3', UID_ORG1, UID_CORP3, 'expense', 400_000, 1, '政治活動費/組織活動費（会場借上料）'),
      ],
      'outgoing'
    );
    expect(expMerged.map((e) => [e.target_id, e.amount, e.tx_count, e.category])).toEqual([
      [UID_CORP3, 400_000, 1, '政治活動費/組織活動費（会場借上料）'],
      [UID_CORP2, 180_000, 13, '経常経費/光熱水費（電気料金(事務所・1月分) ほか12件）'],
    ]);
  });

  it('checkOrganizationBalance verifies breakdown totals against total_in and total_out', () => {
    const orgNode = {
      fiscal_year: 'R7',
      node_id: UID_ORG1,
      node_type: 'organization' as const,
      label: '自由民主党兵庫県第三選挙区支部',
      party_name: '自民',
      color: '#3CA324',
      x: 0,
      y: 0,
      size: 6,
      total_in: 84_983_338,
      total_out: 52_046_371,
      total_volume: 137_029_709,
      lod_tier: 1,
      org_category: '政党の支部',
      prefecture: '兵庫県',
      occupation: '',
      diet_member_id: '',
      house: '',
      source_pdf_name: '',
      source_pdf_url: '',
      report_uid: 586,
    };
    const exactBd = {
      dues_amount: 896_400,
      donation_individual: 0,
      donation_corp: 10_774_000,
      donation_political_org: 0,
      donation_anonymous: 0,
      business_income_total: 58_068_010,
      loan_income_total: 0,
      grant_income_total: 14_899_007,
      other_income_total: 345_921,
      ordinary_expense_total: 26_198_332,
      political_expense_total: 25_848_039,
    };
    const okRes = checkOrganizationBalance(orgNode, [], [], 0, 0, exactBd);
    expect(okRes.incomeSum).toBe(84_983_338);
    expect(okRes.expenseSum).toBe(52_046_371);
    expect(okRes.isConsistent).toBe(true);

    const badRes = checkOrganizationBalance(orgNode, [], [], 0, 0, {
      ...exactBd,
      ordinary_expense_total: 17_093_676,
    });
    expect(badRes.incomeMatches).toBe(true);
    expect(badRes.expenseMatches).toBe(false);
    expect(badRes.isConsistent).toBe(false);
  });
});
