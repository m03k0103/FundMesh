import { MultiDirectedGraph } from 'graphology';
import type {
  GraphEdgeRow,
  GraphNodeRow,
  SpatialTileSpec,
  ThemeMode,
  TileIndexManifest,
  ViewportState,
} from '../types/graph';
import { getEdgeColor, getEdgeSize } from './format';

export const DEFAULT_MAX_ACTIVE_TILE_NODES = 35_000;

export function selectIntersectingTiles(
  index: TileIndexManifest,
  vp: ViewportState,
  marginRatio = 0.05,
  maxActiveTileNodes = DEFAULT_MAX_ACTIVE_TILE_NODES
): SpatialTileSpec[] {
  const spanX = Math.max(1, vp.maxX - vp.minX);
  const spanY = Math.max(1, vp.maxY - vp.minY);
  const padX = Math.max(20, spanX * marginRatio);
  const padY = Math.max(20, spanY * marginRatio);
  const vx0 = vp.minX - padX;
  const vx1 = vp.maxX + padX;
  const vy0 = vp.minY - padY;
  const vy1 = vp.maxY + padY;
  const cx = (vp.minX + vp.maxX) * 0.5;
  const cy = (vp.minY + vp.maxY) * 0.5;

  const selected: SpatialTileSpec[] = [];
  let accumulatedNodes = 0;
  for (const level of index.levels) {
    if (vp.ratio > level.max_ratio) continue;
    const candidates: Array<{ tile: SpatialTileSpec; distSq: number }> = [];
    for (const tile of level.tiles) {
      if (tile.max_x < vx0 || tile.min_x > vx1 || tile.max_y < vy0 || tile.min_y > vy1) {
        continue;
      }
      const tcx = (tile.min_x + tile.max_x) * 0.5;
      const tcy = (tile.min_y + tile.max_y) * 0.5;
      const dx = tcx - cx;
      const dy = tcy - cy;
      candidates.push({ tile, distSq: dx * dx + dy * dy });
    }
    candidates.sort((a, b) => a.distSq - b.distSq || a.tile.key.localeCompare(b.tile.key));
    for (const { tile } of candidates) {
      const tileNodes = Math.max(0, Number(tile.node_count || 0));
      if (selected.length > 0 && accumulatedNodes + tileNodes > maxActiveTileNodes) {
        continue;
      }
      selected.push(tile);
      accumulatedNodes += tileNodes;
    }
  }
  return selected;
}

/**
 * Graphology 上のノード・エッジをソース単位（overview / tile:* / selected:*）の
 * 参照カウントで管理し、画面外タイル破棄時の誤削除を防止する。
 */
export class GraphSourceManager {
  readonly graph: MultiDirectedGraph;
  private nodeRefs = new Map<string, Set<string>>();
  private edgeRefs = new Map<string, Set<string>>();
  private sourceNodes = new Map<string, Set<string>>();
  private sourceEdges = new Map<string, Set<string>>();
  private mountedSources = new Set<string>();

  constructor(graph: MultiDirectedGraph) {
    this.graph = graph;
  }

  hasSource(sourceKey: string): boolean {
    return this.mountedSources.has(sourceKey);
  }

  getActiveTileKeys(): string[] {
    const keys: string[] = [];
    for (const k of this.mountedSources) {
      if (k.startsWith('tile:')) keys.push(k);
    }
    return keys;
  }

  private runSilenced<T>(fn: () => T): T {
    const g = this.graph as unknown as { emit: (...args: unknown[]) => boolean };
    const origEmit = g.emit;
    g.emit = () => false;
    try {
      return fn();
    } finally {
      g.emit = origEmit;
    }
  }

  mountSource(
    sourceKey: string,
    nodes: readonly GraphNodeRow[],
    edges: readonly GraphEdgeRow[],
    theme: ThemeMode,
    updateExistingNodes = false
  ): boolean {
    return this.runSilenced(() => {
      let changed = false;
      let sNodes = this.sourceNodes.get(sourceKey);
      if (!sNodes) {
        sNodes = new Set<string>();
        this.sourceNodes.set(sourceKey, sNodes);
      }
      let sEdges = this.sourceEdges.get(sourceKey);
      if (!sEdges) {
        sEdges = new Set<string>();
        this.sourceEdges.set(sourceKey, sEdges);
      }

      for (let i = 0; i < nodes.length; i++) {
        const n = nodes[i];
        if (!n || n.node_type === 'other_income' || n.node_type === 'other_expense') continue;
        if (!sNodes.has(n.node_id)) {
          sNodes.add(n.node_id);
          let refs = this.nodeRefs.get(n.node_id);
          if (!refs) {
            refs = new Set<string>();
            this.nodeRefs.set(n.node_id, refs);
          }
          refs.add(sourceKey);
        }

        if (!this.graph.hasNode(n.node_id)) {
          this.graph.addNode(n.node_id, {
            label: n.label,
            x: n.x,
            y: n.y,
            size: n.size,
            color: n.color,
            raw: n,
          });
          changed = true;
        } else if (updateExistingNodes) {
          this.graph.setNodeAttribute(n.node_id, 'label', n.label);
          this.graph.setNodeAttribute(n.node_id, 'size', n.size);
          this.graph.setNodeAttribute(n.node_id, 'color', n.color);
          this.graph.setNodeAttribute(n.node_id, 'raw', n);
          changed = true;
        }
      }

      for (let i = 0; i < edges.length; i++) {
        const e = edges[i];
        if (!e || !e.edge_id) continue;
        if (e.edge_type === 'affiliation') continue;
        if (e.source_id.endsWith('#other_in') || e.target_id.endsWith('#other_out')) continue;
        if (!this.graph.hasNode(e.source_id) || !this.graph.hasNode(e.target_id)) continue;

        if (!sEdges.has(e.edge_id)) {
          sEdges.add(e.edge_id);
          let refs = this.edgeRefs.get(e.edge_id);
          if (!refs) {
            refs = new Set<string>();
            this.edgeRefs.set(e.edge_id, refs);
          }
          refs.add(sourceKey);
        }

        if (!this.graph.hasEdge(e.edge_id)) {
          this.graph.addEdgeWithKey(e.edge_id, e.source_id, e.target_id, {
            size: getEdgeSize(e.amount, e.edge_type),
            color: getEdgeColor(e.edge_type, theme),
            type: 'line',
            raw: e,
          });
          changed = true;
        }
      }

      this.mountedSources.add(sourceKey);
      return changed;
    });
  }

  unmountSource(sourceKey: string): boolean {
    if (!this.mountedSources.has(sourceKey)) return false;
    return this.runSilenced(() => {
      this.mountedSources.delete(sourceKey);
      let changed = false;

      const sEdges = this.sourceEdges.get(sourceKey);
      if (sEdges) {
        for (const eid of sEdges) {
          const refs = this.edgeRefs.get(eid);
          if (refs) {
            refs.delete(sourceKey);
            if (refs.size === 0) {
              this.edgeRefs.delete(eid);
              if (this.graph.hasEdge(eid)) {
                this.graph.dropEdge(eid);
                changed = true;
              }
            }
          }
        }
        this.sourceEdges.delete(sourceKey);
      }

      const sNodes = this.sourceNodes.get(sourceKey);
      if (sNodes) {
        for (const nid of sNodes) {
          const refs = this.nodeRefs.get(nid);
          if (refs) {
            refs.delete(sourceKey);
            if (refs.size === 0) {
              this.nodeRefs.delete(nid);
              if (this.graph.hasNode(nid)) {
                this.graph.dropNode(nid);
                changed = true;
              }
            }
          }
        }
        this.sourceNodes.delete(sourceKey);
      }

      return changed;
    });
  }

  clear(): void {
    this.runSilenced(() => {
      this.graph.clear();
      this.nodeRefs.clear();
      this.edgeRefs.clear();
      this.sourceNodes.clear();
      this.sourceEdges.clear();
      this.mountedSources.clear();
    });
  }
}
