import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { MultiDirectedGraph } from 'graphology';
import type {
  FilterState,
  GraphEdgeRow,
  GraphNodeRow,
  MetaYear,
  OrgCategoryBreakdown,
  ThemeMode,
  TileIndexManifest,
  ViewportState,
  WorldBounds,
} from './types/graph';
import {
  clearNeighborCache,
  clearTileCache,
  fetchMeta,
  fetchNodeNeighbors,
  fetchOverviewGraph,
  fetchSpatialTile,
  fetchTileIndex,
  getCachedNodeNeighbors,
  mergeNeighborEdges,
} from './lib/api';
import { GraphSourceManager, selectIntersectingTiles } from './lib/tileManager';
import { HeaderBar } from './components/HeaderBar';
import { GraphStage } from './components/GraphStage';
import { DetailPopup } from './components/DetailPopup';

const INITIAL_FILTERS: FilterState = {
  fiscalYear: 'R7',
  party: 'all',
  minAmount: 0,
  showIndividuals: true,
  showEdges: true,
  flowFilter: 'all',
  expenseCategoryFilter: 'all',
};

export const App: React.FC = () => {
  const [theme, setTheme] = useState<ThemeMode>(() => {
    if (typeof window !== 'undefined') {
      const saved = window.localStorage.getItem('fundmesh_theme');
      if (saved === 'light' || saved === 'dark') return saved;
    }
    return 'dark';
  });

  const [years, setYears] = useState<MetaYear[]>([]);
  const [parties, setParties] = useState<Array<{ party_name: string; color: string; node_count: number }>>([]);
  const [filters, setFilters] = useState<FilterState>(INITIAL_FILTERS);

  const graphRef = useRef<MultiDirectedGraph>(new MultiDirectedGraph());
  const sourceManagerRef = useRef<GraphSourceManager>(new GraphSourceManager(graphRef.current));
  const tileIndexRef = useRef<TileIndexManifest | null>(null);
  const inflightTilesRef = useRef<Set<string>>(new Set());

  const [worldBounds, setWorldBounds] = useState<WorldBounds | null>(null);
  const [viewport, setViewport] = useState<ViewportState | null>(null);
  const [graphRevision, setGraphRevision] = useState(0);
  const [loadedStats, setLoadedStats] = useState({ nodes: 0, edges: 0, stage: '全体俯瞰 (Tier 1)', isLoading: true });
  const [loadError, setLoadError] = useState<string | null>(null);

  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [selectedEdgeId, setSelectedEdgeId] = useState<string | null>(null);
  const [focusNodeId, setFocusNodeId] = useState<string | null>(null);
  const [focusTrigger, setFocusTrigger] = useState(0);
  const [headerBottom, setHeaderBottom] = useState(124);
  const [legendOpen, setLegendOpen] = useState(true);

  const [neighborEdges, setNeighborEdges] = useState<GraphEdgeRow[]>([]);
  const [neighborOtherAmounts, setNeighborOtherAmounts] = useState<{ income: number; expense: number }>({
    income: 0,
    expense: 0,
  });
  const [neighborBreakdown, setNeighborBreakdown] = useState<OrgCategoryBreakdown | null>(null);
  const [isLoadingNeighbors, setIsLoadingNeighbors] = useState(false);

  const syncStats = useCallback((stageOverride?: string, isLoadingFlag?: boolean) => {
    const g = graphRef.current;
    setGraphRevision((r) => r + 1);
    setLoadedStats((prev) => ({
      nodes: g.order,
      edges: g.size,
      stage: stageOverride ?? prev.stage,
      isLoading: isLoadingFlag ?? prev.isLoading,
    }));
  }, []);

  // Sync theme attribute on documentElement
  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    window.localStorage.setItem('fundmesh_theme', theme);
  }, [theme]);

  // Load /data/meta.json (or /api/meta) once
  useEffect(() => {
    fetchMeta()
      .then((meta) => {
        setYears(meta.years);
        setParties(meta.parties);
        if (meta.years.length > 0 && !meta.years.some((y) => y.fiscal_year === filters.fiscalYear)) {
          setFilters((f) => ({ ...f, fiscalYear: meta.years[0].fiscal_year }));
        }
      })
      .catch((err) => {
        setLoadError(err instanceof Error ? err.message : 'メタデータ取得に失敗しました');
      });
  }, []);

  // Load initial Tier 1 overview + spatial tile index on fiscalYear change
  useEffect(() => {
    const controller = new AbortController();
    const mgr = sourceManagerRef.current;
    mgr.clear();
    tileIndexRef.current = null;
    inflightTilesRef.current.clear();
    clearTileCache();
    clearNeighborCache();
    setWorldBounds(null);
    setSelectedNodeId(null);
    setSelectedEdgeId(null);
    setLoadError(null);
    setGraphRevision((r) => r + 1);
    setLoadedStats({ nodes: 0, edges: 0, stage: '全体俯瞰 (Tier 1)', isLoading: true });

    Promise.all([
      fetchOverviewGraph(filters.fiscalYear, controller.signal),
      fetchTileIndex(filters.fiscalYear, controller.signal),
    ])
      .then(([overview, tileIndex]) => {
        if (controller.signal.aborted) return;
        tileIndexRef.current = tileIndex;
        mgr.mountSource('overview', overview.nodes, overview.edges, theme);
        setWorldBounds(tileIndex.bounds);
        syncStats('全体俯瞰 (Tier 1)', false);
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setLoadError(err instanceof Error ? err.message : 'グラフデータの読み込みに失敗しました');
          setLoadedStats((prev) => ({ ...prev, isLoading: false }));
        }
      });

    return () => {
      controller.abort();
    };
  }, [filters.fiscalYear, syncStats]);

  // Dynamic viewport-driven spatial tile load & eviction
  useEffect(() => {
    const index = tileIndexRef.current;
    if (!index || !viewport) return;

    const controller = new AbortController();
    const mgr = sourceManagerRef.current;
    const wanted = selectIntersectingTiles(index, viewport);
    const wantedKeys = new Set(wanted.map((t) => `tile:${t.key}`));

    let changed = false;
    for (const activeKey of mgr.getActiveTileKeys()) {
      if (!wantedKeys.has(activeKey)) {
        if (mgr.unmountSource(activeKey)) changed = true;
      }
    }

    const toFetch = wanted.filter(
      (t) => !mgr.hasSource(`tile:${t.key}`) && !inflightTilesRef.current.has(`tile:${t.key}`)
    );

    const hasZ2 = wanted.some((t) => t.key.startsWith('2:'));
    const hasZ1 = wanted.some((t) => t.key.startsWith('1:'));
    const tileTotal = wantedKeys.size;
    const nextStage = hasZ2
      ? `詳細タイル (${tileTotal}枚)`
      : hasZ1
        ? `中詳細タイル (${tileTotal}枚)`
        : '全体俯瞰 (Tier 1)';

    if (changed || toFetch.length === 0) {
      syncStats(nextStage, false);
    }

    if (toFetch.length > 0) {
      for (const t of toFetch) inflightTilesRef.current.add(`tile:${t.key}`);
      const CONCURRENCY = 3;
      let cursor = 0;
      let hadError = false;
      const fetched: Array<{
        sKey: string;
        nodes: Awaited<ReturnType<typeof fetchSpatialTile>>['nodes'];
        edges: Awaited<ReturnType<typeof fetchSpatialTile>>['edges'];
      }> = [];
      const worker = async () => {
        while (cursor < toFetch.length) {
          const tile = toFetch[cursor++];
          if (!tile || controller.signal.aborted) break;
          const sKey = `tile:${tile.key}`;
          try {
            const data = await fetchSpatialTile(filters.fiscalYear, tile, controller.signal);
            if (controller.signal.aborted) return;
            fetched.push({ sKey, nodes: data.nodes, edges: data.edges });
          } catch (err) {
            if (!controller.signal.aborted) {
              hadError = true;
              setLoadError(err instanceof Error ? err.message : `タイル読込に失敗しました (${tile.key})`);
            }
          } finally {
            inflightTilesRef.current.delete(sKey);
          }
        }
      };
      Promise.all(
        Array.from({ length: Math.min(CONCURRENCY, toFetch.length) }, () => worker())
      ).then(() => {
        if (controller.signal.aborted) return;
        for (const item of fetched) {
          mgr.mountSource(item.sKey, item.nodes, item.edges, theme);
        }
        if (!hadError && fetched.length > 0) {
          setLoadError(null);
        }
        const activeNow = mgr.getActiveTileKeys();
        const z2Now = activeNow.some((k) => k.startsWith('tile:2:'));
        const z1Now = activeNow.some((k) => k.startsWith('tile:1:'));
        const finalStage = z2Now
          ? `詳細タイル (${activeNow.length}枚)`
          : z1Now
            ? `中詳細タイル (${activeNow.length}枚)`
            : '全体俯瞰 (Tier 1)';
        syncStats(finalStage, false);
      });
    }

    return () => {
      controller.abort();
    };
  }, [viewport, filters.fiscalYear, theme, syncStats]);

  // Fetch 1-hop neighbors from Compact D1 when a node is selected (merge with already-loaded tile edges)
  useEffect(() => {
    const mgr = sourceManagerRef.current;
    if (!selectedNodeId) {
      if (mgr.unmountSource('selected')) {
        syncStats();
      }
      setNeighborEdges([]);
      setNeighborOtherAmounts({ income: 0, expense: 0 });
      setNeighborBreakdown(null);
      return;
    }

    const g = graphRef.current;
    const loadedIncident: GraphEdgeRow[] = [];
    if (g.hasNode(selectedNodeId)) {
      g.forEachEdge(selectedNodeId, (_edge, attr) => {
        if (attr?.raw) loadedIncident.push(attr.raw as GraphEdgeRow);
      });
    }
    const existingRaw = g.hasNode(selectedNodeId)
      ? (g.getNodeAttribute(selectedNodeId, 'raw') as GraphNodeRow | undefined)
      : undefined;

    const cached = getCachedNodeNeighbors(filters.fiscalYear, selectedNodeId);
    if (cached) {
      mgr.unmountSource('selected');
      const nodesToMerge = cached.node ? [cached.node, ...cached.neighbors] : cached.neighbors;
      mgr.mountSource('selected', nodesToMerge, cached.edges, theme, true);
      setNeighborEdges(mergeNeighborEdges(cached.edges, loadedIncident));
      setNeighborOtherAmounts({
        income: cached.other_income_amount ?? 0,
        expense: cached.other_expense_amount ?? 0,
      });
      setNeighborBreakdown(cached.breakdown ?? null);
      setIsLoadingNeighbors(false);
      syncStats();
      return;
    }

    const controller = new AbortController();
    setIsLoadingNeighbors(true);
    setNeighborOtherAmounts({ income: 0, expense: 0 });
    setNeighborBreakdown(null);
    setNeighborEdges(loadedIncident.length > 0 ? mergeNeighborEdges([], loadedIncident) : []);

    fetchNodeNeighbors(filters.fiscalYear, selectedNodeId, existingRaw?.total_volume, controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return;
        mgr.unmountSource('selected');
        const nodesToMerge = res.node ? [res.node, ...res.neighbors] : res.neighbors;
        mgr.mountSource('selected', nodesToMerge, res.edges, theme, true);
        setNeighborEdges(mergeNeighborEdges(res.edges, loadedIncident));
        setNeighborOtherAmounts({
          income: res.other_income_amount ?? 0,
          expense: res.other_expense_amount ?? 0,
        });
        setNeighborBreakdown(res.breakdown ?? null);
        syncStats();
      })
      .catch(() => {
        if (!controller.signal.aborted && loadedIncident.length > 0) {
          setNeighborEdges(mergeNeighborEdges([], loadedIncident));
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setIsLoadingNeighbors(false);
      });

    return () => {
      controller.abort();
    };
  }, [selectedNodeId, filters.fiscalYear, theme, syncStats]);

  const handleSelectSearchResult = useCallback(
    (node: GraphNodeRow) => {
      sourceManagerRef.current.mountSource('selected', [node], [], theme, true);
      syncStats();
      setSelectedEdgeId(null);
      setSelectedNodeId(node.node_id);
      setFocusNodeId(node.node_id);
      setFocusTrigger((t) => t + 1);
    },
    [theme, syncStats]
  );

  const handleFocusNode = useCallback((nodeId: string) => {
    setSelectedEdgeId(null);
    setSelectedNodeId(nodeId);
    setFocusNodeId(nodeId);
    setFocusTrigger((t) => t + 1);
  }, []);

  const selectedNode: GraphNodeRow | null = useMemo(() => {
    if (!selectedNodeId || !graphRef.current.hasNode(selectedNodeId)) return null;
    return (graphRef.current.getNodeAttribute(selectedNodeId, 'raw') as GraphNodeRow) || null;
  }, [selectedNodeId, graphRevision]);

  const selectedEdge: GraphEdgeRow | null = useMemo(() => {
    if (!selectedEdgeId || !graphRef.current.hasEdge(selectedEdgeId)) return null;
    return (graphRef.current.getEdgeAttribute(selectedEdgeId, 'raw') as GraphEdgeRow) || null;
  }, [selectedEdgeId, graphRevision]);

  const getNodeById = useCallback((nodeId: string): GraphNodeRow | undefined => {
    const g = graphRef.current;
    if (!g.hasNode(nodeId)) return undefined;
    return g.getNodeAttribute(nodeId, 'raw') as GraphNodeRow | undefined;
  }, []);

  const isDetailOpen = Boolean(selectedNode || selectedEdge);

  return (
    <div className="w-screen h-screen relative overflow-hidden">
      <HeaderBar
        years={years}
        parties={parties}
        filters={filters}
        theme={theme}
        loadedStats={loadedStats}
        onChangeFilters={(patch) => {
          if (patch.fiscalYear && patch.fiscalYear !== filters.fiscalYear) {
            setSelectedNodeId(null);
            setSelectedEdgeId(null);
          }
          setFilters((f) => ({ ...f, ...patch }));
        }}
        onToggleTheme={() => setTheme((t) => (t === 'dark' ? 'light' : 'dark'))}
        onSelectSearchResult={handleSelectSearchResult}
        onHeightChange={setHeaderBottom}
      />

      {loadError && (
        <div
          className="fixed left-1/2 -translate-x-1/2 z-40 px-4 py-2 rounded-xl bg-rose-600 text-white text-xs shadow-lg"
          style={{ top: `${headerBottom + 10}px` }}
        >
          {loadError}
        </div>
      )}

      <GraphStage
        graph={graphRef.current}
        graphRevision={graphRevision}
        theme={theme}
        filters={filters}
        worldBounds={worldBounds}
        selectedNodeId={selectedNodeId}
        selectedEdgeId={selectedEdgeId}
        focusNodeId={focusNodeId}
        focusTrigger={focusTrigger}
        onSelectNode={setSelectedNodeId}
        onSelectEdge={setSelectedEdgeId}
        onViewportChange={setViewport}
        isDetailOpen={isDetailOpen}
      />

      <DetailPopup
        selectedNode={selectedNode}
        selectedEdge={selectedEdge}
        getNodeById={getNodeById}
        neighborEdges={neighborEdges}
        otherIncomeAmount={neighborOtherAmounts.income}
        otherExpenseAmount={neighborOtherAmounts.expense}
        breakdown={neighborBreakdown}
        isLoadingNeighbors={isLoadingNeighbors}
        topOffset={headerBottom + 10}
        onClose={() => {
          setSelectedNodeId(null);
          setSelectedEdgeId(null);
        }}
        onFocusNode={handleFocusNode}
      />

      {/* Bottom-left Collapsible Legend & Policy Notice */}
      <div
        className={`fixed bottom-5 left-5 z-20 glass-panel rounded-xl text-[11px] shadow-lg pointer-events-auto select-none transition-[max-width] duration-200 ${
          isDetailOpen ? 'max-w-[calc(100vw-110px)] sm:max-w-[calc(100vw-496px)]' : 'max-w-[calc(100vw-96px)]'
        }`}
      >
        {legendOpen ? (
          <div className="px-3.5 py-2.5 flex flex-col gap-1.5">
            <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1.5">
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5">
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-3 h-0.5 inline-block" style={{ backgroundColor: 'var(--income-color)' }} />
                  <span>収入（IN →）</span>
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-3 h-0.5 inline-block" style={{ backgroundColor: 'var(--expense-color)' }} />
                  <span>支出（OUT →）</span>
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-2.5 h-2.5 rounded-full inline-block bg-amber-500" />
                  <span>法人</span>
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-2.5 h-2.5 rounded-full inline-block bg-slate-400" />
                  <span>個人</span>
                </span>
                <span className="opacity-70">※ 左側:資金提供 / 中央:政党・議員・政治団体 / 右側:支出先</span>
              </div>
              <button
                id="toggle-legend"
                type="button"
                onClick={() => setLegendOpen(false)}
                aria-expanded={true}
                className="text-[10px] px-1.5 py-0.5 rounded border hover:bg-slate-500/15 cursor-pointer shrink-0 opacity-80 hover:opacity-100"
                style={{ borderColor: 'var(--border-color)' }}
              >
                隠す
              </button>
            </div>
            <div className="text-[10px] opacity-75 leading-relaxed border-t pt-1" style={{ borderColor: 'var(--border-color)' }}>
              出典: 総務省・都道府県選管公表「政治資金収支報告書」OCR抽出データ ｜ 公開版では個人は「個人（都道府県・職業）」等として匿名化表示しています ｜ 自動抽出データのため一次情報は各出典PDFをご確認ください
            </div>
          </div>
        ) : (
          <button
            id="toggle-legend"
            type="button"
            onClick={() => setLegendOpen(true)}
            aria-expanded={false}
            className="px-3 py-1.5 text-[11px] font-medium hover:bg-slate-500/15 rounded-xl cursor-pointer"
          >
            凡例を表示
          </button>
        )}
      </div>
    </div>
  );
};

export default App;
