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

function readInitialUrlState(): { filters: FilterState; initialNodeId: string | null } {
  if (typeof window === 'undefined') {
    return { filters: INITIAL_FILTERS, initialNodeId: null };
  }
  const params = new URLSearchParams(window.location.search);
  const year = (params.get('year') || '').trim();
  const party = (params.get('party') || '').trim();
  const flow = (params.get('flow') || '').trim();
  const minRaw = Number(params.get('min') || 0);
  const node = (params.get('node') || '').trim() || null;
  return {
    filters: {
      ...INITIAL_FILTERS,
      fiscalYear: year || INITIAL_FILTERS.fiscalYear,
      party: party || INITIAL_FILTERS.party,
      flowFilter: flow === 'income' || flow === 'expense' ? flow : 'all',
      minAmount: Number.isFinite(minRaw) && minRaw > 0 ? minRaw : 0,
    },
    initialNodeId: node,
  };
}

export const App: React.FC = () => {
  const initialUrlRef = useRef(readInitialUrlState());
  const pendingUrlNodeRef = useRef<string | null>(initialUrlRef.current.initialNodeId);

  const [theme, setTheme] = useState<ThemeMode>(() => {
    if (typeof window !== 'undefined') {
      const saved = window.localStorage.getItem('fundmesh_theme');
      if (saved === 'light' || saved === 'dark') return saved;
    }
    return 'dark';
  });

  const [years, setYears] = useState<MetaYear[]>([]);
  const [parties, setParties] = useState<Array<{ party_name: string; color: string; node_count: number }>>([]);
  const [filters, setFilters] = useState<FilterState>(() => initialUrlRef.current.filters);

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
  const [highlightedPeerId, setHighlightedPeerId] = useState<string | null>(null);
  const [focusNodeId, setFocusNodeId] = useState<string | null>(null);
  const [focusTrigger, setFocusTrigger] = useState(0);
  const [jumpTarget, setJumpTarget] = useState<{ nodeId: string; ratio: number; trigger: number } | null>(null);
  const [navHistory, setNavHistory] = useState<string[]>([]);
  const [navIndex, setNavIndex] = useState(-1);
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

  // Clear peer hover highlight when selection changes
  useEffect(() => {
    setHighlightedPeerId(null);
  }, [selectedNodeId]);

  // Sync URL query parameters (year, party, flow, min, node) without cluttering history
  useEffect(() => {
    if (typeof window === 'undefined') return;
    if (pendingUrlNodeRef.current) return;
    const params = new URLSearchParams();
    if (filters.fiscalYear && filters.fiscalYear !== INITIAL_FILTERS.fiscalYear) {
      params.set('year', filters.fiscalYear);
    }
    if (filters.party && filters.party !== 'all') {
      params.set('party', filters.party);
    }
    if (filters.flowFilter && filters.flowFilter !== 'all') {
      params.set('flow', filters.flowFilter);
    }
    if (filters.minAmount > 0) {
      params.set('min', String(filters.minAmount));
    }
    if (selectedNodeId) {
      params.set('node', selectedNodeId);
    }
    const qs = params.toString();
    const nextUrl = `${window.location.pathname}${qs ? `?${qs}` : ''}${window.location.hash}`;
    const currentUrl = `${window.location.pathname}${window.location.search}${window.location.hash}`;
    if (nextUrl !== currentUrl) {
      window.history.replaceState(null, '', nextUrl);
    }
  }, [filters.fiscalYear, filters.party, filters.flowFilter, filters.minAmount, selectedNodeId]);

  // Global keyboard shortcuts: '/' or Ctrl/Cmd+K -> focus search, Esc -> close DetailPopup
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName?.toLowerCase() || '';
      const isEditable = tag === 'input' || tag === 'textarea' || tag === 'select' || Boolean(target?.isContentEditable);

      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        const searchEl = document.getElementById('fundmesh-search') as HTMLInputElement | null;
        searchEl?.focus();
        searchEl?.select();
        return;
      }
      if (e.key === '/' && !isEditable && !e.ctrlKey && !e.metaKey && !e.altKey) {
        e.preventDefault();
        const searchEl = document.getElementById('fundmesh-search') as HTMLInputElement | null;
        searchEl?.focus();
        return;
      }
      if (e.key === 'Escape' && !isEditable) {
        setSelectedNodeId(null);
        setSelectedEdgeId(null);
        setHighlightedPeerId(null);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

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
        if (pendingUrlNodeRef.current) {
          const urlNode = pendingUrlNodeRef.current;
          pendingUrlNodeRef.current = null;
          setSelectedEdgeId(null);
          setSelectedNodeId(urlNode);
          setNavHistory([urlNode]);
          setNavIndex(0);
          setFocusNodeId(urlNode);
          setFocusTrigger((t) => t + 1);
        }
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
        if (focusNodeId === selectedNodeId && !existingRaw) {
          setFocusTrigger((t) => t + 1);
        }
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

  const selectNodeWithHistory = useCallback((nodeId: string | null, opts?: { focus?: boolean }) => {
    setSelectedEdgeId(null);
    setSelectedNodeId(nodeId);
    if (!nodeId) return;
    setNavHistory((prev) => {
      if (navIndex >= 0 && prev[navIndex] === nodeId) return prev;
      const next = [...prev.slice(0, navIndex + 1), nodeId];
      const trimmed = next.length > 50 ? next.slice(next.length - 50) : next;
      setNavIndex(trimmed.length - 1);
      return trimmed;
    });
    if (opts?.focus) {
      setFocusNodeId(nodeId);
      setFocusTrigger((t) => t + 1);
    }
  }, [navIndex]);

  const handleNavBack = useCallback(() => {
    if (navIndex <= 0) return;
    const nextIdx = navIndex - 1;
    const targetId = navHistory[nextIdx];
    if (!targetId) return;
    setNavIndex(nextIdx);
    setSelectedEdgeId(null);
    setSelectedNodeId(targetId);
    setFocusNodeId(targetId);
    setFocusTrigger((t) => t + 1);
  }, [navHistory, navIndex]);

  const handleNavForward = useCallback(() => {
    if (navIndex < 0 || navIndex >= navHistory.length - 1) return;
    const nextIdx = navIndex + 1;
    const targetId = navHistory[nextIdx];
    if (!targetId) return;
    setNavIndex(nextIdx);
    setSelectedEdgeId(null);
    setSelectedNodeId(targetId);
    setFocusNodeId(targetId);
    setFocusTrigger((t) => t + 1);
  }, [navHistory, navIndex]);

  const handleSelectSearchResult = useCallback(
    (node: GraphNodeRow) => {
      sourceManagerRef.current.mountSource('selected', [node], [], theme, true);
      syncStats();
      selectNodeWithHistory(node.node_id, { focus: true });
    },
    [theme, syncStats, selectNodeWithHistory]
  );

  const handleFocusNode = useCallback(
    (nodeId: string) => {
      selectNodeWithHistory(nodeId, { focus: true });
    },
    [selectNodeWithHistory]
  );

  const handleResetFilters = useCallback(() => {
    setFilters((f) => ({ ...INITIAL_FILTERS, fiscalYear: f.fiscalYear }));
  }, []);

  const partyHubs = useMemo(() => {
    const hubs: Array<{ nodeId: string; partyName: string; color: string; y: number }> = [];
    const g = graphRef.current;
    g.forEachNode((nid, attr) => {
      const raw = attr?.raw as GraphNodeRow | undefined;
      if (raw && raw.node_type === 'party' && raw.party_name) {
        hubs.push({
          nodeId: nid,
          partyName: raw.party_name,
          color: raw.color || '#64748B',
          y: Number(raw.y || 0),
        });
      }
    });
    hubs.sort((a, b) => b.y - a.y);
    return hubs;
  }, [graphRevision]);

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
            setNavHistory([]);
            setNavIndex(-1);
          }
          setFilters((f) => ({ ...f, ...patch }));
        }}
        onResetFilters={handleResetFilters}
        onToggleTheme={() => setTheme((t) => (t === 'dark' ? 'light' : 'dark'))}
        onSelectSearchResult={handleSelectSearchResult}
        onHeightChange={setHeaderBottom}
      />

      {partyHubs.length > 0 && (
        <nav
          id="party-jump-rail"
          aria-label="政党クイックジャンプ"
          className="fixed left-3 z-20 hidden sm:flex flex-col gap-1 glass-panel rounded-xl p-1.5 shadow-lg overflow-y-auto"
          style={{
            top: `${headerBottom + 10}px`,
            maxHeight: `calc(100vh - ${headerBottom + 200}px)`,
          }}
        >
          {partyHubs.map((h) => (
            <button
              key={h.nodeId}
              type="button"
              onClick={() =>
                setJumpTarget((prev) => ({
                  nodeId: h.nodeId,
                  ratio: 0.24,
                  trigger: (prev?.trigger ?? 0) + 1,
                }))
              }
              title={`${h.partyName} 付近へ移動`}
              className="flex items-center gap-1.5 px-2 py-1 rounded-lg text-[11px] font-medium hover:bg-slate-500/20 cursor-pointer whitespace-nowrap"
            >
              <span className="w-2.5 h-2.5 rounded-full shrink-0" style={{ backgroundColor: h.color }} />
              <span>{h.partyName}</span>
            </button>
          ))}
        </nav>
      )}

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
        highlightedPeerId={highlightedPeerId}
        focusNodeId={focusNodeId}
        focusTrigger={focusTrigger}
        jumpTarget={jumpTarget}
        onSelectNode={(nid) => selectNodeWithHistory(nid)}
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
        canGoBack={navIndex > 0}
        canGoForward={navIndex >= 0 && navIndex < navHistory.length - 1}
        onGoBack={handleNavBack}
        onGoForward={handleNavForward}
        onHoverPeer={setHighlightedPeerId}
        onClose={() => {
          setSelectedNodeId(null);
          setSelectedEdgeId(null);
          setHighlightedPeerId(null);
        }}
        onFocusNode={handleFocusNode}
      />

      {/* Bottom-left Collapsible Legend & Policy Notice */}
      <div
        className={`fixed bottom-5 left-5 z-20 glass-panel rounded-xl text-[11px] shadow-lg pointer-events-auto select-none transition-[max-width] duration-200 ${
          isDetailOpen
            ? 'hidden sm:block sm:max-w-[calc(100vw-496px)]'
            : 'max-w-[calc(100vw-96px)]'
        }`}
      >
        {legendOpen ? (
          <div className="px-3.5 py-2.5 flex flex-col gap-1.5">
            <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1.5">
              <div className="flex flex-wrap items-center gap-x-3.5 gap-y-1.5">
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-3 h-0.5 inline-block" style={{ backgroundColor: 'var(--income-color)' }} />
                  <span>収入（IN →）</span>
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-3 h-0.5 inline-block" style={{ backgroundColor: 'var(--expense-color)' }} />
                  <span>支出（OUT →）</span>
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-3 h-3 rounded-full inline-block bg-rose-500 ring-1 ring-white/40" />
                  <span>政党（各党色・大円）</span>
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-2.5 h-2.5 rounded-full inline-block bg-sky-500" />
                  <span>議員・政党系団体（各党色）</span>
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-2.5 h-2.5 rounded-full inline-block" style={{ backgroundColor: '#64748B' }} />
                  <span>その他の政治団体</span>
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
