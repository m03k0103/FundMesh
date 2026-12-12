import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { MultiDirectedGraph } from 'graphology';
import type { FilterState, GraphEdgeRow, GraphNodeRow, MetaYear, ThemeMode } from './types/graph';
import { fetchGraphChunk, fetchMeta, fetchNodeNeighbors, fetchStaticGraphTier, mergeNeighborEdges } from './lib/api';
import { getEdgeColor, getEdgeSize } from './lib/format';
import { HeaderBar } from './components/HeaderBar';
import { GraphStage } from './components/GraphStage';
import { DetailPopup } from './components/DetailPopup';

const INITIAL_FILTERS: FilterState = {
  fiscalYear: 'R7',
  party: 'all',
  minAmount: 0,
  showIndividuals: true,
  showAffiliations: true,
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
  const pendingEdgesRef = useRef<GraphEdgeRow[]>([]);
  const [graphRevision, setGraphRevision] = useState(0);
  const [loadedStats, setLoadedStats] = useState({ nodes: 0, edges: 0, stage: 'Tier 1', isLoading: true });
  const [loadError, setLoadError] = useState<string | null>(null);

  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [selectedEdgeId, setSelectedEdgeId] = useState<string | null>(null);
  const [focusNodeId, setFocusNodeId] = useState<string | null>(null);
  const [focusTrigger, setFocusTrigger] = useState(0);

  const [neighborEdges, setNeighborEdges] = useState<GraphEdgeRow[]>([]);
  const [neighborOtherAmounts, setNeighborOtherAmounts] = useState<{ income: number; expense: number }>({
    income: 0,
    expense: 0,
  });
  const [isLoadingNeighbors, setIsLoadingNeighbors] = useState(false);
  const [tier3Status, setTier3Status] = useState<'idle' | 'loading' | 'loaded'>('idle');
  const tier3ControllerRef = useRef<AbortController | null>(null);

  // Sync theme attribute on documentElement
  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    window.localStorage.setItem('fundmesh_theme', theme);
  }, [theme]);

  // Helper: merge nodes & edges into Graphology DirectedGraph safely
  const mergeIntoGraph = useCallback(
    (
      nodes: GraphNodeRow[],
      edges: GraphEdgeRow[],
      currentTheme: ThemeMode,
      updateExistingNodes = false
    ) => {
      const g = graphRef.current;
      let addedNodes = 0;
      for (const n of nodes) {
        if (n.node_type === 'other_income' || n.node_type === 'other_expense') continue;
        if (!g.hasNode(n.node_id)) {
          g.addNode(n.node_id, {
            label: n.label,
            x: n.x,
            y: n.y,
            size: n.size,
            color: n.color,
            raw: n,
          });
          addedNodes += 1;
        } else if (updateExistingNodes) {
          g.setNodeAttribute(n.node_id, 'label', n.label);
          g.setNodeAttribute(n.node_id, 'size', n.size);
          g.setNodeAttribute(n.node_id, 'color', n.color);
          g.setNodeAttribute(n.node_id, 'raw', n);
        }
      }

      const edgesToTry = addedNodes > 0 ? [...pendingEdgesRef.current, ...edges] : edges;
      const stillPending: GraphEdgeRow[] = addedNodes > 0 ? [] : pendingEdgesRef.current;
      for (const e of edgesToTry) {
        if (e.source_id.endsWith('#other_in') || e.target_id.endsWith('#other_out')) continue;
        if (g.hasEdge(e.edge_id)) continue;
        if (g.hasNode(e.source_id) && g.hasNode(e.target_id)) {
          g.addEdgeWithKey(e.edge_id, e.source_id, e.target_id, {
            size: getEdgeSize(e.amount, e.edge_type),
            color: getEdgeColor(e.edge_type, currentTheme),
            type: 'line',
            raw: e,
          });
        } else {
          stillPending.push(e);
        }
      }
      pendingEdgesRef.current = stillPending;
      setGraphRevision((r) => r + 1);
      setLoadedStats((prev) => ({
        ...prev,
        nodes: g.order,
        edges: g.size,
      }));
    },
    []
  );

  // Load /api/meta once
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

  // Progressive LOD loader: stop auto-load at Tier 1 -> Tier 2; Tier 3 loads on demand
  useEffect(() => {
    const controller = new AbortController();
    tier3ControllerRef.current?.abort();
    tier3ControllerRef.current = null;
    setTier3Status('idle');

    const g = graphRef.current;
    g.clear();
    pendingEdgesRef.current = [];
    setSelectedNodeId(null);
    setSelectedEdgeId(null);
    setGraphRevision((r) => r + 1);
    setLoadError(null);
    setLoadedStats({ nodes: 0, edges: 0, stage: '全体俯瞰 (Tier 1)', isLoading: true });

    const runProgressiveLoad = async () => {
      const tiers: Array<{ lod: 1 | 2; name: string }> = [
        { lod: 1, name: '全体俯瞰 (Tier 1)' },
        { lod: 2, name: '中詳細 (Tier 2)' },
      ];
      try {
        for (const t of tiers) {
          if (controller.signal.aborted) return;
          setLoadedStats((prev) => ({ ...prev, stage: t.name, isLoading: true }));

          const staticTier = await fetchStaticGraphTier(filters.fiscalYear, t.lod, controller.signal);
          if (controller.signal.aborted) return;
          if (staticTier) {
            mergeIntoGraph(staticTier.nodes, staticTier.edges, theme);
            await new Promise((r) => window.setTimeout(r, 30));
            continue;
          }

          let offset = 0;
          while (!controller.signal.aborted) {
            const chunk = await fetchGraphChunk(filters.fiscalYear, t.lod, offset, 3000, controller.signal);
            if (controller.signal.aborted) return;
            mergeIntoGraph(chunk.nodes, chunk.edges, theme);
            if (!chunk.has_more_nodes && !chunk.has_more_edges) break;
            offset = chunk.next_offset;
            // Yield a frame so UI stays 60fps responsive during progressive streaming
            await new Promise((r) => window.setTimeout(r, 30));
          }
        }
        if (!controller.signal.aborted) {
          setLoadedStats((prev) => ({ ...prev, isLoading: false, stage: 'Tier 1〜2' }));
        }
      } catch (err) {
        if (!controller.signal.aborted) {
          setLoadError(err instanceof Error ? err.message : 'グラフデータの読み込みに失敗しました');
          setLoadedStats((prev) => ({ ...prev, isLoading: false }));
        }
      }
    };

    runProgressiveLoad();
    return () => {
      controller.abort();
      tier3ControllerRef.current?.abort();
    };
  }, [filters.fiscalYear, mergeIntoGraph]);

  const handleLoadTier3 = useCallback(async () => {
    if (tier3Status !== 'idle') return;
    const controller = new AbortController();
    tier3ControllerRef.current = controller;
    setTier3Status('loading');
    setLoadedStats((prev) => ({ ...prev, stage: '全詳細 (Tier 3)', isLoading: true }));
    setLoadError(null);

    try {
      let offset = 0;
      while (!controller.signal.aborted) {
        const chunk = await fetchGraphChunk(filters.fiscalYear, 3, offset, 3000, controller.signal);
        if (controller.signal.aborted) return;
        mergeIntoGraph(chunk.nodes, chunk.edges, theme);
        if (!chunk.has_more_nodes && !chunk.has_more_edges) break;
        offset = chunk.next_offset;
        await new Promise((r) => window.setTimeout(r, 30));
      }
      if (!controller.signal.aborted) {
        setTier3Status('loaded');
        setLoadedStats((prev) => ({ ...prev, isLoading: false, stage: '全詳細 (Tier 1〜3)' }));
      }
    } catch (err) {
      if (!controller.signal.aborted) {
        setLoadError(err instanceof Error ? err.message : '全詳細データの読み込みに失敗しました');
        setTier3Status('idle');
        setLoadedStats((prev) => ({ ...prev, isLoading: false }));
      }
    }
  }, [filters.fiscalYear, mergeIntoGraph, tier3Status, theme]);

  const collectLoadedIncidentEdges = useCallback((nodeId: string): GraphEdgeRow[] => {
    const g = graphRef.current;
    if (!g.hasNode(nodeId)) return [];
    const result: GraphEdgeRow[] = [];
    for (const edgeKey of g.edges(nodeId)) {
      const raw = g.getEdgeAttribute(edgeKey, 'raw') as GraphEdgeRow | undefined;
      if (raw) result.push(raw);
    }
    return result;
  }, []);

  // Fetch 1-hop neighbors from D1 when a node is selected (merged with already-loaded graph edges)
  useEffect(() => {
    if (!selectedNodeId) {
      setNeighborEdges([]);
      setNeighborOtherAmounts({ income: 0, expense: 0 });
      return;
    }
    let cancelled = false;
    setIsLoadingNeighbors(true);
    setNeighborOtherAmounts({ income: 0, expense: 0 });
    setNeighborEdges(mergeNeighborEdges([], collectLoadedIncidentEdges(selectedNodeId)));
    fetchNodeNeighbors(filters.fiscalYear, selectedNodeId)
      .then((res) => {
        if (cancelled) return;
        const nodesToMerge = res.node ? [res.node, ...res.neighbors] : res.neighbors;
        mergeIntoGraph(nodesToMerge, res.edges, theme, true);
        setNeighborEdges(mergeNeighborEdges(res.edges, collectLoadedIncidentEdges(selectedNodeId)));
        setNeighborOtherAmounts({
          income: res.other_income_amount ?? 0,
          expense: res.other_expense_amount ?? 0,
        });
      })
      .catch(() => {
        if (!cancelled) {
          setNeighborEdges(mergeNeighborEdges([], collectLoadedIncidentEdges(selectedNodeId)));
        }
      })
      .finally(() => {
        if (!cancelled) setIsLoadingNeighbors(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedNodeId, filters.fiscalYear, mergeIntoGraph, collectLoadedIncidentEdges]);

  const handleSelectSearchResult = useCallback(
    (node: GraphNodeRow) => {
      mergeIntoGraph([node], [], theme);
      setSelectedEdgeId(null);
      setSelectedNodeId(node.node_id);
      setFocusNodeId(node.node_id);
      setFocusTrigger((t) => t + 1);
    },
    [mergeIntoGraph, theme]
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

  return (
    <div className="w-screen h-screen relative overflow-hidden">
      <HeaderBar
        years={years}
        parties={parties}
        filters={filters}
        theme={theme}
        loadedStats={loadedStats}
        tier3Status={tier3Status}
        onLoadTier3={handleLoadTier3}
        onChangeFilters={(patch) => {
          if (patch.fiscalYear && patch.fiscalYear !== filters.fiscalYear) {
            setSelectedNodeId(null);
            setSelectedEdgeId(null);
          }
          setFilters((f) => ({ ...f, ...patch }));
        }}
        onToggleTheme={() => setTheme((t) => (t === 'dark' ? 'light' : 'dark'))}
        onSelectSearchResult={handleSelectSearchResult}
      />

      {loadError && (
        <div className="fixed top-20 left-1/2 -translate-x-1/2 z-40 px-4 py-2 rounded-xl bg-rose-600 text-white text-xs shadow-lg">
          {loadError}
        </div>
      )}

      <GraphStage
        graph={graphRef.current}
        graphRevision={graphRevision}
        theme={theme}
        filters={filters}
        selectedNodeId={selectedNodeId}
        selectedEdgeId={selectedEdgeId}
        focusNodeId={focusNodeId}
        focusTrigger={focusTrigger}
        onSelectNode={setSelectedNodeId}
        onSelectEdge={setSelectedEdgeId}
      />

      <DetailPopup
        selectedNode={selectedNode}
        selectedEdge={selectedEdge}
        getNodeById={getNodeById}
        neighborEdges={neighborEdges}
        otherIncomeAmount={neighborOtherAmounts.income}
        otherExpenseAmount={neighborOtherAmounts.expense}
        isLoadingNeighbors={isLoadingNeighbors}
        onClose={() => {
          setSelectedNodeId(null);
          setSelectedEdgeId(null);
        }}
        onFocusNode={handleFocusNode}
      />

      {/* Bottom-left Legend & Policy Notice */}
      <div className="fixed bottom-5 left-5 z-20 glass-panel rounded-xl px-3.5 py-2.5 text-[11px] shadow-lg flex flex-col gap-1.5 max-w-[78vw]">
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
          <span className="opacity-70">※ 左列:資金提供 / 中央:政党・議員・政治団体 / 右列:支出先</span>
        </div>
        <div className="text-[10px] opacity-75 leading-relaxed border-t pt-1" style={{ borderColor: 'var(--border-color)' }}>
          ※ 現在データ調整中のため表示内容は正確ではありません ｜ 出典: 総務省・都道府県選管公表「政治資金収支報告書」OCR抽出データ ｜ 公開版では個人は「個人（都道府県・職業）」等として匿名化表示しています ｜ 自動抽出データのため一次情報は各出典PDFをご確認ください
        </div>
      </div>
    </div>
  );
};

export default App;
