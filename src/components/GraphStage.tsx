import React, { useEffect, useRef } from 'react';
import { MultiDirectedGraph } from 'graphology';
import Sigma from 'sigma';
import type { Settings } from 'sigma/settings';
import type { NodeDisplayData, PartialButFor } from 'sigma/types';
import { ZoomIn, ZoomOut, Maximize2 } from 'lucide-react';
import type { FilterState, GraphEdgeRow, GraphNodeRow, ThemeMode, ViewportState, WorldBounds } from '../types/graph';
import { getEdgeColor } from '../lib/format';

interface GraphStageProps {
  graph: MultiDirectedGraph;
  graphRevision: number;
  theme: ThemeMode;
  filters: FilterState;
  worldBounds?: WorldBounds | null;
  selectedNodeId: string | null;
  selectedEdgeId: string | null;
  focusNodeId: string | null;
  focusTrigger: number;
  onSelectNode: (nodeId: string | null) => void;
  onSelectEdge: (edgeId: string | null) => void;
  onViewportChange?: (vp: ViewportState) => void;
}

export const GraphStage: React.FC<GraphStageProps> = ({
  graph,
  graphRevision,
  theme,
  filters,
  worldBounds,
  selectedNodeId,
  selectedEdgeId,
  focusNodeId,
  focusTrigger,
  onSelectNode,
  onSelectEdge,
  onViewportChange,
}) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const sigmaRef = useRef<Sigma | null>(null);
  const hoverNodeRef = useRef<string | null>(null);
  const focusCacheRef = useRef<{ id: string | null; neighbors: Set<string> }>({
    id: null,
    neighbors: new Set(),
  });
  const prevGraphRevisionRef = useRef<number>(-1);
  const fullRefreshRafRef = useRef<number | null>(null);
  const onViewportRef = useRef(onViewportChange);
  onViewportRef.current = onViewportChange;

  const scheduleAtomicFullRefresh = () => {
    if (fullRefreshRafRef.current !== null) return;
    fullRefreshRafRef.current = window.requestAnimationFrame(() => {
      fullRefreshRafRef.current = null;
      if (sigmaRef.current) {
        sigmaRef.current.refresh();
      }
    });
  };

  const stateRef = useRef({
    theme,
    filters,
    selectedNodeId,
    selectedEdgeId,
  });
  stateRef.current = { theme, filters, selectedNodeId, selectedEdgeId };

  const syncFocusCache = (focusId: string | null) => {
    if (focusCacheRef.current.id === focusId) return;
    if (focusId && graph.hasNode(focusId)) {
      focusCacheRef.current = {
        id: focusId,
        neighbors: new Set(graph.neighbors(focusId)),
      };
    } else {
      focusCacheRef.current = { id: null, neighbors: new Set() };
    }
  };

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const renderer = new Sigma(graph, el, {
      renderEdgeLabels: false,
      enableEdgeEvents: false,
      defaultEdgeType: 'line',
      hideEdgesOnMove: true,
      hideLabelsOnMove: true,
      zIndex: false,
      itemSizesReference: 'positions',
      zoomToSizeRatioFunction: (ratio: number) => Math.max(ratio, 0.04),
      labelRenderedSizeThreshold: 4,
      labelDensity: 0.14,
      labelGridCellSize: 90,
      labelFont: 'Inter, Noto Sans JP, sans-serif',
      labelSize: 12,
      labelColor: { color: theme === 'dark' ? '#f8fafc' : '#0f172a' },
      defaultDrawNodeHover: (
        context: CanvasRenderingContext2D,
        data: PartialButFor<NodeDisplayData, 'x' | 'y' | 'size' | 'label' | 'color'>,
        settings: Settings
      ) => {
        const isDark = stateRef.current.theme === 'dark';
        const size = settings.labelSize;
        const font = settings.labelFont;
        const weight = settings.labelWeight;

        context.save();
        // Crisp highlight ring around the active node
        context.beginPath();
        context.arc(data.x, data.y, data.size + 3, 0, Math.PI * 2);
        context.strokeStyle = isDark ? 'rgba(248, 250, 252, 0.9)' : 'rgba(15, 23, 42, 0.85)';
        context.lineWidth = 2.5;
        context.stroke();

        // Theme-aware rounded pill for the node label (avoids Sigma's hardcoded #FFF bar)
        if (data.label) {
          context.font = `${weight} ${size}px ${font}`;
          const textWidth = context.measureText(data.label).width;
          const padX = 8;
          const boxHeight = size + 10;
          const boxWidth = textWidth + padX * 2;
          const boxX = data.x + data.size + 6;
          const boxY = data.y - boxHeight / 2;
          const radius = 6;

          context.beginPath();
          context.roundRect(boxX, boxY, boxWidth, boxHeight, radius);
          context.fillStyle = isDark ? 'rgba(15, 23, 42, 0.92)' : 'rgba(255, 255, 255, 0.96)';
          context.fill();
          context.strokeStyle = isDark ? 'rgba(148, 163, 184, 0.35)' : 'rgba(15, 23, 42, 0.16)';
          context.lineWidth = 1;
          context.stroke();

          context.fillStyle = isDark ? '#f8fafc' : '#0f172a';
          context.textBaseline = 'middle';
          context.fillText(data.label, boxX + padX, data.y);
        }
        context.restore();
      },
      minCameraRatio: 0.002,
      maxCameraRatio: 6,
      nodeReducer: (node, data) => {
        const { filters: f, selectedNodeId: selId, theme: t } = stateRef.current;
        const raw = data.raw as GraphNodeRow | undefined;
        const res = { ...data };

        if (raw) {
          if (!f.showIndividuals && raw.node_type === 'individual') {
            res.hidden = true;
            return res;
          }
          if (f.party !== 'all' && raw.party_name && raw.party_name !== f.party && raw.node_type !== 'corp' && raw.node_type !== 'individual') {
            res.hidden = true;
            return res;
          }
          if (f.minAmount > 0 && raw.node_type !== 'party' && raw.total_volume < f.minAmount) {
            res.hidden = true;
            return res;
          }
        }

        const focusId = selId || hoverNodeRef.current;
        const isHovered = node === hoverNodeRef.current;
        if (focusId && focusCacheRef.current.id === focusId) {
          if (node === focusId) {
            res.highlighted = true;
            res.forceLabel = true;
            res.zIndex = 3;
          } else {
            if (focusCacheRef.current.neighbors.has(node)) {
              res.zIndex = 2;
            } else {
              res.color = t === 'dark' ? 'rgba(51, 65, 85, 0.22)' : 'rgba(203, 213, 225, 0.32)';
              res.label = '';
              res.zIndex = 0;
            }
            if (isHovered) {
              // Keep post-click display intact; only show the hovered node's name
              res.label = data.label;
              res.forceLabel = true;
            }
          }
        }
        return res;
      },
      edgeReducer: (edge, data) => {
        const { filters: f, selectedNodeId: selId, selectedEdgeId: selEdge, theme: t } = stateRef.current;
        const raw = data.raw as GraphEdgeRow | undefined;
        const res = { ...data };

        if (!f.showEdges) {
          res.hidden = true;
          return res;
        }

        if (raw) {
          if (!f.showAffiliations && raw.edge_type === 'affiliation') {
            res.hidden = true;
            return res;
          }
          if (f.flowFilter === 'income' && raw.edge_type === 'expense') {
            res.hidden = true;
            return res;
          }
          if (f.flowFilter === 'expense' && raw.edge_type === 'income') {
            res.hidden = true;
            return res;
          }
          if (raw.edge_type === 'expense' && f.expenseCategoryFilter !== 'all') {
            const cat = raw.category || '';
            const match =
              (f.expenseCategoryFilter === 'donation' && cat.includes('寄附')) ||
              (f.expenseCategoryFilter === 'political' && cat.startsWith('政治活動費')) ||
              (f.expenseCategoryFilter === 'operating' && cat.startsWith('経常経費'));
            if (!match) {
              res.hidden = true;
              return res;
            }
          }
          if (f.minAmount > 0 && raw.edge_type !== 'affiliation' && raw.amount < f.minAmount) {
            res.hidden = true;
            return res;
          }
          res.color = getEdgeColor(raw.edge_type, t);
        }

        const baseWidth = Math.min(((res.size as number) || 0.5) * 10, 12);
        res.size = baseWidth;

        const focusId = selId || hoverNodeRef.current;
        if (selEdge && edge === selEdge) {
          res.size = Math.min(Math.max(baseWidth * 1.8, 12), 20);
          if (raw && raw.edge_type !== 'affiliation') {
            res.type = 'arrow';
          }
          return res;
        }
        if (focusId && focusCacheRef.current.id === focusId) {
          const src = raw ? raw.source_id : graph.source(edge);
          const tgt = raw ? raw.target_id : graph.target(edge);
          if (src === focusId || tgt === focusId) {
            res.size = Math.min(Math.max(baseWidth * 1.4, 8), 18);
            res.zIndex = 2;
            if (selId && raw && raw.edge_type !== 'affiliation') {
              res.type = 'arrow';
            }
          } else {
            res.hidden = true;
          }
        }
        return res;
      },
    });

    sigmaRef.current = renderer;

    let hoverTimer: number | undefined;
    const applyHoverRefresh = (targetHover: string | null) => {
      const validHover = targetHover && graph.hasNode(targetHover) ? targetHover : null;
      if (hoverNodeRef.current && !graph.hasNode(hoverNodeRef.current)) {
        hoverNodeRef.current = null;
      }
      syncFocusCache(validHover);
      if (fullRefreshRafRef.current !== null) {
        scheduleAtomicFullRefresh();
        return;
      }
      try {
        renderer.refresh({
          partialGraph: { nodes: graph.nodes(), edges: graph.edges() },
          skipIndexation: true,
          schedule: true,
        });
      } catch {
        scheduleAtomicFullRefresh();
      }
    };

    renderer.on('enterNode', ({ node }) => {
      const prevHover = hoverNodeRef.current;
      hoverNodeRef.current = node;
      el.style.cursor = 'pointer';
      const selId = stateRef.current.selectedNodeId;
      if (selId) {
        // Selected highlight is locked: only refresh the 1-2 hovered nodes
        const changed = prevHover && prevHover !== node ? [prevHover, node] : [node];
        renderer.refresh({ partialGraph: { nodes: changed }, skipIndexation: true, schedule: true });
      } else {
        if (hoverTimer !== undefined) window.clearTimeout(hoverTimer);
        hoverTimer = window.setTimeout(() => {
          hoverTimer = undefined;
          applyHoverRefresh(hoverNodeRef.current);
        }, 45);
      }
    });
    renderer.on('leaveNode', () => {
      const prevHover = hoverNodeRef.current;
      hoverNodeRef.current = null;
      el.style.cursor = 'default';
      const selId = stateRef.current.selectedNodeId;
      if (selId) {
        if (prevHover) {
          renderer.refresh({ partialGraph: { nodes: [prevHover] }, skipIndexation: true, schedule: true });
        }
      } else {
        if (hoverTimer !== undefined) window.clearTimeout(hoverTimer);
        hoverTimer = window.setTimeout(() => {
          hoverTimer = undefined;
          applyHoverRefresh(hoverNodeRef.current);
        }, 45);
      }
    });
    renderer.on('clickNode', ({ node }) => {
      if (hoverTimer !== undefined) {
        window.clearTimeout(hoverTimer);
        hoverTimer = undefined;
      }
      onSelectEdge(null);
      onSelectNode(node);
    });
    renderer.on('clickStage', () => {
      if (hoverTimer !== undefined) {
        window.clearTimeout(hoverTimer);
        hoverTimer = undefined;
      }
      onSelectNode(null);
      onSelectEdge(null);
    });

    const emitViewport = () => {
      const cb = onViewportRef.current;
      if (!cb) return;
      const w = Math.max(1, el.clientWidth);
      const h = Math.max(1, el.clientHeight);
      const p1 = renderer.viewportToGraph({ x: 0, y: 0 });
      const p2 = renderer.viewportToGraph({ x: w, y: h });
      const ratio = renderer.getCamera().getState().ratio;
      cb({
        minX: Math.min(p1.x, p2.x),
        maxX: Math.max(p1.x, p2.x),
        minY: Math.min(p1.y, p2.y),
        maxY: Math.max(p1.y, p2.y),
        ratio,
      });
    };

    let vpTimer: number | undefined;
    const onCamUpdated = () => {
      if (vpTimer !== undefined) window.clearTimeout(vpTimer);
      vpTimer = window.setTimeout(emitViewport, 120);
    };
    const camera = renderer.getCamera();
    camera.on('updated', onCamUpdated);
    window.setTimeout(emitViewport, 60);

    return () => {
      if (hoverTimer !== undefined) window.clearTimeout(hoverTimer);
      if (vpTimer !== undefined) window.clearTimeout(vpTimer);
      if (fullRefreshRafRef.current !== null) {
        window.cancelAnimationFrame(fullRefreshRafRef.current);
        fullRefreshRafRef.current = null;
      }
      camera.off('updated', onCamUpdated);
      renderer.kill();
      sigmaRef.current = null;
    };
  }, [graph]);

  // Fix Sigma bounding box to full-year world bounds so tile loading/eviction never shifts camera coordinates
  useEffect(() => {
    const renderer = sigmaRef.current;
    if (!renderer) return;
    if (worldBounds) {
      renderer.setCustomBBox({
        x: [worldBounds.min_x, worldBounds.max_x],
        y: [worldBounds.min_y, worldBounds.max_y],
      });
    } else {
      renderer.setCustomBBox(null);
    }
    if (graph.order > 0) {
      scheduleAtomicFullRefresh();
    }
    const el = containerRef.current;
    const cb = onViewportRef.current;
    if (el && cb) {
      const p1 = renderer.viewportToGraph({ x: 0, y: 0 });
      const p2 = renderer.viewportToGraph({ x: Math.max(1, el.clientWidth), y: Math.max(1, el.clientHeight) });
      cb({
        minX: Math.min(p1.x, p2.x),
        maxX: Math.max(p1.x, p2.x),
        minY: Math.min(p1.y, p2.y),
        maxY: Math.max(p1.y, p2.y),
        ratio: renderer.getCamera().getState().ratio,
      });
    }
  }, [worldBounds]);

  // Update theme label color & refresh on any filter/data/selection update
  useEffect(() => {
    const renderer = sigmaRef.current;
    if (!renderer) return;
    const isGraphUpdated = prevGraphRevisionRef.current !== graphRevision;
    prevGraphRevisionRef.current = graphRevision;

    if (isGraphUpdated) {
      focusCacheRef.current = { id: null, neighbors: new Set() };
      if (hoverNodeRef.current && !graph.hasNode(hoverNodeRef.current)) {
        hoverNodeRef.current = null;
      }
    }
    const focusId = selectedNodeId || hoverNodeRef.current;
    syncFocusCache(focusId);

    renderer.setSetting('labelColor', { color: theme === 'dark' ? '#f8fafc' : '#0f172a' });
    renderer.setSetting('zIndex', Boolean(selectedNodeId));
    if (isGraphUpdated) {
      scheduleAtomicFullRefresh();
    } else if (fullRefreshRafRef.current === null) {
      try {
        renderer.refresh({
          partialGraph: { nodes: graph.nodes(), edges: graph.edges() },
          skipIndexation: true,
          schedule: true,
        });
      } catch {
        scheduleAtomicFullRefresh();
      }
    }
  }, [theme, filters, selectedNodeId, selectedEdgeId, graphRevision]);

  // Smooth camera focus when user selects a search hit or clicks "フォーカス"
  useEffect(() => {
    const renderer = sigmaRef.current;
    if (!renderer || !focusNodeId || !graph.hasNode(focusNodeId)) return;
    const pos = renderer.getNodeDisplayData(focusNodeId);
    if (pos) {
      renderer.getCamera().animate(
        { x: pos.x, y: pos.y, ratio: 0.12 },
        { duration: 500 }
      );
    }
  }, [focusNodeId, focusTrigger, graph]);

  const handleZoomIn = () => sigmaRef.current?.getCamera().animatedZoom({ duration: 220 });
  const handleZoomOut = () => sigmaRef.current?.getCamera().animatedUnzoom({ duration: 220 });
  const handleReset = () => sigmaRef.current?.getCamera().animatedReset({ duration: 350 });

  return (
    <div className="relative w-full h-full">
      <div ref={containerRef} className="w-full h-full" />

      {/* Bottom-right PodGraph-style Zoom Controls */}
      <div className="fixed bottom-5 right-5 z-20 flex flex-col gap-1.5 glass-panel rounded-xl p-1.5 shadow-lg">
        <button
          type="button"
          onClick={handleZoomIn}
          title="拡大"
          aria-label="拡大"
          className="p-2 rounded-lg hover:bg-slate-500/20 transition-colors cursor-pointer"
        >
          <ZoomIn className="w-4 h-4" />
        </button>
        <button
          type="button"
          onClick={handleZoomOut}
          title="縮小"
          aria-label="縮小"
          className="p-2 rounded-lg hover:bg-slate-500/20 transition-colors cursor-pointer"
        >
          <ZoomOut className="w-4 h-4" />
        </button>
        <button
          type="button"
          onClick={handleReset}
          title="全体表示にリセット"
          aria-label="全体表示にリセット"
          className="p-2 rounded-lg hover:bg-slate-500/20 transition-colors cursor-pointer"
        >
          <Maximize2 className="w-4 h-4" />
        </button>
      </div>
    </div>
  );
};
