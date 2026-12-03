import React, { useEffect, useRef } from 'react';
import { DirectedGraph } from 'graphology';
import Sigma from 'sigma';
import type { Settings } from 'sigma/settings';
import type { NodeDisplayData, PartialButFor } from 'sigma/types';
import { ZoomIn, ZoomOut, Maximize2 } from 'lucide-react';
import type { FilterState, GraphEdgeRow, GraphNodeRow, ThemeMode } from '../types/graph';
import { getEdgeColor, getEdgeSize } from '../lib/format';

interface GraphStageProps {
  graph: DirectedGraph;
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

  const stateRef = useRef({
    theme,
    filters,
    selectedNodeId,
    selectedEdgeId,
  });
  stateRef.current = { theme, filters, selectedNodeId, selectedEdgeId };

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const renderer = new Sigma(graph, el, {
      renderEdgeLabels: false,
      enableEdgeEvents: true,
      defaultEdgeType: 'arrow',
      labelRenderedSizeThreshold: 6,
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
      zIndex: true,
      minCameraRatio: 0.04,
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
          if (!f.showOthers && (raw.node_type === 'other_income' || raw.node_type === 'other_expense')) {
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
        if (focusId && graph.hasNode(focusId)) {
          if (node === focusId) {
            res.highlighted = true;
            res.forceLabel = true;
            res.zIndex = 10;
          } else if (isHovered) {
            // Keep selected highlight intact while showing label pill on hovered node
            res.highlighted = true;
            res.forceLabel = true;
            res.zIndex = 12;
          } else if (graph.areNeighbors(focusId, node)) {
            res.zIndex = 5;
          } else {
            res.color = t === 'dark' ? 'rgba(51, 65, 85, 0.22)' : 'rgba(203, 213, 225, 0.32)';
            res.label = '';
            res.zIndex = 0;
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
          if (f.minAmount > 0 && raw.edge_type !== 'affiliation' && raw.amount < f.minAmount) {
            res.hidden = true;
            return res;
          }
          res.color = getEdgeColor(raw.edge_type, t);
          res.size = getEdgeSize(raw.amount, raw.edge_type);
        }

        const focusId = selId || hoverNodeRef.current;
        if (selEdge && edge === selEdge) {
          res.size = Math.max((res.size as number) || 2, 3.8);
          res.zIndex = 10;
          return res;
        }
        if (focusId && graph.hasNode(focusId)) {
          const [src, tgt] = graph.extremities(edge);
          if (src === focusId || tgt === focusId) {
            res.zIndex = 8;
            res.size = Math.max((res.size as number) || 1.5, 2.2);
          } else {
            res.hidden = true;
          }
        }
        return res;
      },
    });

    sigmaRef.current = renderer;

    renderer.on('enterNode', ({ node }) => {
      hoverNodeRef.current = node;
      el.style.cursor = 'pointer';
      renderer.refresh();
    });
    renderer.on('leaveNode', () => {
      hoverNodeRef.current = null;
      el.style.cursor = 'default';
      renderer.refresh();
    });
    renderer.on('clickNode', ({ node }) => {
      onSelectEdge(null);
      onSelectNode(node);
    });
    renderer.on('clickEdge', ({ edge }) => {
      onSelectNode(null);
      onSelectEdge(edge);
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
    renderer.setSetting('labelColor', { color: theme === 'dark' ? '#f8fafc' : '#0f172a' });
    renderer.refresh();
  }, [theme, filters, selectedNodeId, selectedEdgeId, graphRevision]);

  // Smooth camera focus when user selects a search hit or clicks "フォーカス"
  useEffect(() => {
    const renderer = sigmaRef.current;
    if (!renderer || !focusNodeId || !graph.hasNode(focusNodeId)) return;
    const pos = renderer.getNodeDisplayData(focusNodeId);
    if (pos) {
      renderer.getCamera().animate(
        { x: pos.x, y: pos.y, ratio: 0.22 },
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
