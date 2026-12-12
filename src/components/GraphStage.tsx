import React, { useEffect, useRef } from 'react';
import { MultiDirectedGraph } from 'graphology';
import Sigma from 'sigma';
import type { Settings } from 'sigma/settings';
import type { NodeDisplayData, PartialButFor } from 'sigma/types';
import { ZoomIn, ZoomOut, Maximize2 } from 'lucide-react';
import type { FilterState, GraphEdgeRow, GraphNodeRow, ThemeMode } from '../types/graph';
import { getEdgeColor } from '../lib/format';

interface GraphStageProps {
  graph: MultiDirectedGraph;
  graphRevision: number;
  theme: ThemeMode;
  filters: FilterState;
  selectedNodeId: string | null;
  selectedEdgeId: string | null;
  focusNodeId: string | null;
  focusTrigger: number;
  onSelectNode: (nodeId: string | null) => void;
  onSelectEdge: (edgeId: string | null) => void;
}

export const GraphStage: React.FC<GraphStageProps> = ({
  graph,
  graphRevision,
  theme,
  filters,
  selectedNodeId,
  selectedEdgeId,
  focusNodeId,
  focusTrigger,
  onSelectNode,
  onSelectEdge,
}) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const sigmaRef = useRef<Sigma | null>(null);
  const hoverNodeRef = useRef<string | null>(null);
  const focusCacheRef = useRef<{ id: string | null; neighbors: Set<string> }>({
    id: null,
    neighbors: new Set(),
  });
  const prevGraphRevisionRef = useRef<number>(-1);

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
      zoomToSizeRatioFunction: (ratio: number) => ratio,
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

        const baseWidth = ((res.size as number) || 0.5) * 10;
        res.size = baseWidth;

        const focusId = selId || hoverNodeRef.current;
        if (selEdge && edge === selEdge) {
          res.size = Math.max(baseWidth * 1.8, 16);
          if (raw && raw.edge_type !== 'affiliation') {
            res.type = 'arrow';
          }
          return res;
        }
        if (focusId && focusCacheRef.current.id === focusId) {
          const src = raw ? raw.source_id : graph.source(edge);
          const tgt = raw ? raw.target_id : graph.target(edge);
          if (src === focusId || tgt === focusId) {
            res.size = Math.max(baseWidth * 1.4, 12);
            res.zIndex = 2;
            if (raw && raw.edge_type !== 'affiliation') {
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

    renderer.on('enterNode', ({ node }) => {
      const prevHover = hoverNodeRef.current;
      hoverNodeRef.current = node;
      el.style.cursor = 'pointer';
      const selId = stateRef.current.selectedNodeId;
      if (selId) {
        // Selected highlight is locked: only refresh the 1-2 hovered nodes
        const changed = prevHover && prevHover !== node ? [prevHover, node] : [node];
        renderer.refresh({ partialGraph: { nodes: changed }, skipIndexation: true });
      } else {
        syncFocusCache(node);
        renderer.refresh({ skipIndexation: true });
      }
    });
    renderer.on('leaveNode', () => {
      const prevHover = hoverNodeRef.current;
      hoverNodeRef.current = null;
      el.style.cursor = 'default';
      const selId = stateRef.current.selectedNodeId;
      if (selId) {
        if (prevHover) {
          renderer.refresh({ partialGraph: { nodes: [prevHover] }, skipIndexation: true });
        }
      } else {
        syncFocusCache(null);
        renderer.refresh({ skipIndexation: true });
      }
    });
    renderer.on('clickNode', ({ node }) => {
      onSelectEdge(null);
      onSelectNode(node);
    });
    renderer.on('clickStage', () => {
      onSelectNode(null);
      onSelectEdge(null);
    });

    return () => {
      renderer.kill();
      sigmaRef.current = null;
    };
  }, [graph]);

  // Update theme label color & refresh on any filter/data/selection update
  useEffect(() => {
    const renderer = sigmaRef.current;
    if (!renderer) return;
    const isGraphUpdated = prevGraphRevisionRef.current !== graphRevision;
    prevGraphRevisionRef.current = graphRevision;

    const focusId = selectedNodeId || hoverNodeRef.current;
    if (isGraphUpdated) {
      focusCacheRef.current = { id: null, neighbors: new Set() };
    }
    syncFocusCache(focusId);

    renderer.setSetting('labelColor', { color: theme === 'dark' ? '#f8fafc' : '#0f172a' });
    renderer.setSetting('zIndex', Boolean(selectedNodeId));
    renderer.refresh(isGraphUpdated ? undefined : { skipIndexation: true });
  }, [theme, filters, selectedNodeId, selectedEdgeId, graphRevision]);

  // Smooth camera focus when user selects a search hit or clicks "フォーカス"
  useEffect(() => {
    const renderer = sigmaRef.current;
    if (!renderer || !focusNodeId || !graph.hasNode(focusNodeId)) return;
    const pos = renderer.getNodeDisplayData(focusNodeId);
    if (pos) {
      renderer.getCamera().animate(
        { x: pos.x, y: pos.y, ratio: 0.08 },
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
