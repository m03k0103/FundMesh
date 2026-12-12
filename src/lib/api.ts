import type {
  GraphChunkResponse,
  GraphEdgeRow,
  GraphNodeRow,
  MetaYear,
  NodeNeighborsResponse,
} from '../types/graph';
import { formatPrefectureDisplay } from './format';

export interface MetaResponse {
  years: MetaYear[];
  parties: Array<{ party_name: string; color: string; node_count: number; volume: number }>;
}

export interface CompactGraphPayload {
  fiscal_year: string;
  lod: number;
  node_cols: string[];
  nodes: unknown[][];
  edge_cols: string[];
  edges: unknown[][];
}

export interface ChunkedGraphManifest {
  fiscal_year: string;
  lod: number;
  chunks: string[];
}

export interface CompactSearchPayload {
  fiscal_year: string;
  cols: string[];
  rows: unknown[][];
}

export interface ChunkedSearchManifest {
  fiscal_year: string;
  chunks: string[];
}

function mapCompactRows<T>(
  cols: string[],
  rows: unknown[][],
  defaults?: Partial<T>
): T[] {
  const result: T[] = new Array(rows.length);
  const colLen = cols.length;
  for (let i = 0; i < rows.length; i++) {
    const row = rows[i];
    const obj: Record<string, unknown> = defaults ? { ...defaults } : {};
    for (let c = 0; c < colLen; c++) {
      obj[cols[c]] = row[c];
    }
    result[i] = obj as T;
  }
  return result;
}

export function unpackCompactGraph(payload: CompactGraphPayload): {
  fiscal_year: string;
  lod: number;
  nodes: GraphNodeRow[];
  edges: GraphEdgeRow[];
} {
  return {
    fiscal_year: payload.fiscal_year,
    lod: payload.lod,
    nodes: mapCompactRows<GraphNodeRow>(payload.node_cols, payload.nodes),
    edges: mapCompactRows<GraphEdgeRow>(payload.edge_cols, payload.edges),
  };
}

export function unpackSearchIndex(payload: CompactSearchPayload): GraphNodeRow[] {
  return mapCompactRows<GraphNodeRow>(payload.cols, payload.rows, {
    fiscal_year: payload.fiscal_year,
    total_in: 0,
    total_out: 0,
    org_category: '',
    occupation: '',
    diet_member_id: '',
    house: '',
    source_pdf_name: '',
    source_pdf_url: '',
  });
}

export function filterSearchRows(
  rows: GraphNodeRow[],
  q: string,
  limit = 20
): GraphNodeRow[] {
  const trimmed = q.trim();
  if (!trimmed || limit <= 0) return [];
  const needle = trimmed.toLowerCase();
  const hits: GraphNodeRow[] = [];
  for (let i = 0; i < rows.length; i++) {
    const r = rows[i];
    if (
      (r.label && r.label.toLowerCase().includes(needle)) ||
      (r.party_name && r.party_name.toLowerCase().includes(needle)) ||
      (r.prefecture && r.prefecture.toLowerCase().includes(needle)) ||
      formatPrefectureDisplay(r.prefecture).toLowerCase().includes(needle)
    ) {
      hits.push(r);
      if (hits.length >= limit) break;
    }
  }
  return hits;
}

async function fetchStaticJson<T>(url: string, signal?: AbortSignal): Promise<T | null> {
  try {
    const res = await fetch(url, { signal });
    if (!res.ok) return null;
    // Guard against Wrangler SPA fallback returning 200 text/html for missing static assets
    const contentType = (res.headers.get('content-type') || '').toLowerCase();
    if (!contentType.includes('application/json')) return null;
    return (await res.json()) as T;
  } catch (err) {
    if (signal?.aborted) throw err;
    return null;
  }
}

export async function fetchMeta(): Promise<MetaResponse> {
  const staticMeta = await fetchStaticJson<MetaResponse>('/data/meta.json');
  if (staticMeta) return staticMeta;

  const res = await fetch('/api/meta');
  if (!res.ok) throw new Error(`Failed to fetch /api/meta: ${res.status}`);
  return res.json();
}

export function appendAll<T>(target: T[], items: readonly T[]): void {
  for (let i = 0; i < items.length; i++) {
    target.push(items[i]);
  }
}

export async function fetchStaticGraphTier(
  year: string,
  lod: 1 | 2,
  signal?: AbortSignal
): Promise<{ fiscal_year: string; lod: number; nodes: GraphNodeRow[]; edges: GraphEdgeRow[] } | null> {
  const url = `/data/graph_${encodeURIComponent(year)}_t${lod}.json`;
  const payload = await fetchStaticJson<CompactGraphPayload | ChunkedGraphManifest>(url, signal);
  if (!payload) return null;

  if ('chunks' in payload && Array.isArray(payload.chunks)) {
    if (payload.chunks.length === 0) {
      return { fiscal_year: payload.fiscal_year || year, lod: payload.lod ?? lod, nodes: [], edges: [] };
    }
    const chunkPayloads = await Promise.all(
      payload.chunks.map((fn) => fetchStaticJson<CompactGraphPayload>(`/data/${encodeURIComponent(fn)}`, signal))
    );
    const nodes: GraphNodeRow[] = [];
    const edges: GraphEdgeRow[] = [];
    for (const chunk of chunkPayloads) {
      if (!chunk || !Array.isArray(chunk.node_cols) || !Array.isArray(chunk.edge_cols)) {
        return null;
      }
      const unpacked = unpackCompactGraph(chunk);
      appendAll(nodes, unpacked.nodes);
      appendAll(edges, unpacked.edges);
    }
    return { fiscal_year: payload.fiscal_year || year, lod: payload.lod ?? lod, nodes, edges };
  }

  if (!('node_cols' in payload) || !Array.isArray(payload.node_cols) || !Array.isArray(payload.edge_cols)) {
    return null;
  }
  return unpackCompactGraph(payload);
}

export async function fetchGraphChunk(
  year: string,
  lod: number,
  offset = 0,
  limit = 3000,
  signal?: AbortSignal
): Promise<GraphChunkResponse> {
  const params = new URLSearchParams({
    year,
    lod: String(lod),
    offset: String(offset),
    limit: String(limit),
  });
  const res = await fetch(`/api/graph?${params.toString()}`, { signal });
  if (!res.ok) throw new Error(`Failed to fetch /api/graph: ${res.status}`);
  return res.json();
}

const searchIndexCache = new Map<string, GraphNodeRow[]>();
const searchIndexInflight = new Map<string, Promise<GraphNodeRow[] | null>>();

export async function preloadSearchIndex(year: string): Promise<GraphNodeRow[] | null> {
  const cached = searchIndexCache.get(year);
  if (cached) return cached;

  const inflight = searchIndexInflight.get(year);
  if (inflight) return inflight;

  const promise = (async () => {
    const url = `/data/search_${encodeURIComponent(year)}_all.json`;
    const payload = await fetchStaticJson<CompactSearchPayload | ChunkedSearchManifest>(url);
    if (!payload) return null;

    let rows: GraphNodeRow[];
    if ('chunks' in payload && Array.isArray(payload.chunks)) {
      const chunkPayloads = await Promise.all(
        payload.chunks.map((fn) => fetchStaticJson<CompactSearchPayload>(`/data/${encodeURIComponent(fn)}`))
      );
      rows = [];
      for (const chunk of chunkPayloads) {
        if (!chunk || !Array.isArray(chunk.cols) || !Array.isArray(chunk.rows)) {
          return null;
        }
        appendAll(rows, unpackSearchIndex(chunk));
      }
    } else {
      if (!('cols' in payload) || !Array.isArray(payload.cols) || !Array.isArray(payload.rows)) {
        return null;
      }
      rows = unpackSearchIndex(payload);
    }
    searchIndexCache.set(year, rows);
    return rows;
  })().finally(() => {
    searchIndexInflight.delete(year);
  });

  searchIndexInflight.set(year, promise);
  return promise;
}

export async function searchNodes(year: string, q: string, limit = 20): Promise<GraphNodeRow[]> {
  if (!q.trim()) return [];

  const staticRows = await preloadSearchIndex(year);
  if (staticRows) {
    return filterSearchRows(staticRows, q, limit);
  }

  const params = new URLSearchParams({ year, q: q.trim(), limit: String(limit) });
  const res = await fetch(`/api/search?${params.toString()}`);
  if (!res.ok) return [];
  const data = (await res.json()) as { results?: GraphNodeRow[] };
  return data.results || [];
}

export async function fetchNodeNeighbors(year: string, nodeId: string): Promise<NodeNeighborsResponse> {
  const res = await fetch(`/api/node/${encodeURIComponent(nodeId)}/neighbors?year=${encodeURIComponent(year)}`);
  if (!res.ok) {
    return { node: null, neighbors: [], edges: [] };
  }
  return res.json();
}

export function mergeNeighborEdges(
  apiEdges: readonly GraphEdgeRow[],
  loadedEdges: readonly GraphEdgeRow[]
): GraphEdgeRow[] {
  const byId = new Map<string, GraphEdgeRow>();
  const addEdge = (edge: GraphEdgeRow | undefined) => {
    if (!edge || !edge.edge_id) return;
    if (edge.source_id.endsWith('#other_in') || edge.target_id.endsWith('#other_out')) return;
    if (!byId.has(edge.edge_id)) {
      byId.set(edge.edge_id, edge);
    }
  };
  for (const edge of apiEdges) addEdge(edge);
  for (const edge of loadedEdges) addEdge(edge);
  return Array.from(byId.values());
}

export function partitionDetailEdges(
  selectedNode: GraphNodeRow,
  neighborEdges: readonly GraphEdgeRow[]
): {
  incoming: GraphEdgeRow[];
  outgoing: GraphEdgeRow[];
  affiliations: GraphEdgeRow[];
} {
  const affiliations: GraphEdgeRow[] = [];
  const rawIncoming: GraphEdgeRow[] = [];
  const rawOutgoing: GraphEdgeRow[] = [];

  for (const e of neighborEdges) {
    if (e.edge_type === 'affiliation') {
      affiliations.push(e);
      continue;
    }
    if (e.target_id === selectedNode.node_id) {
      rawIncoming.push(e);
    }
    if (e.source_id === selectedNode.node_id) {
      rawOutgoing.push(e);
    }
  }

  let incoming: GraphEdgeRow[];
  let outgoing: GraphEdgeRow[];

  if (selectedNode.node_type === 'organization') {
    const primaryIn = rawIncoming.filter((e) => e.edge_type === 'income');
    const coveredSources = new Set(primaryIn.map((e) => e.source_id));
    incoming = [
      ...primaryIn,
      ...rawIncoming.filter((e) => e.edge_type === 'expense' && !coveredSources.has(e.source_id)),
    ];

    const primaryOut = rawOutgoing.filter((e) => e.edge_type === 'expense');
    const coveredTargets = new Set(primaryOut.map((e) => e.target_id));
    outgoing = [
      ...primaryOut,
      ...rawOutgoing.filter((e) => e.edge_type === 'income' && !coveredTargets.has(e.target_id)),
    ];
  } else {
    incoming = rawIncoming;
    outgoing = rawOutgoing;
  }

  incoming.sort((a, b) => b.amount - a.amount);
  outgoing.sort((a, b) => b.amount - a.amount);

  return { incoming, outgoing, affiliations };
}
