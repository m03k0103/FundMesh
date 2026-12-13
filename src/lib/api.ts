import type {
  FeedbackIssueType,
  FeedbackStatus,
  GraphEdgeRow,
  GraphNodeRow,
  MetaYear,
  NodeNeighborsResponse,
  OcrFeedbackItem,
  SpatialTileSpec,
  TileIndexManifest,
} from '../types/graph';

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

function mapCompactRows<T>(cols: string[], rows: unknown[][], defaults?: Partial<T>): T[] {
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

export function appendAll<T>(target: T[], items: readonly T[]): void {
  for (let i = 0; i < items.length; i++) {
    target.push(items[i]);
  }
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

async function fetchStaticJson<T>(url: string, signal?: AbortSignal): Promise<T | null> {
  const res = await fetch(url, { signal });
  if (!res.ok) return null;
  const contentType = (res.headers.get('content-type') || '').toLowerCase();
  if (!contentType.includes('application/json')) return null;
  return (await res.json()) as T;
}

export async function fetchMeta(): Promise<MetaResponse> {
  const staticMeta = await fetchStaticJson<MetaResponse>('/data/meta.json');
  if (staticMeta) return staticMeta;

  const res = await fetch('/api/meta');
  if (!res.ok) throw new Error(`メタデータ取得に失敗しました (${res.status})`);
  return res.json();
}

export async function fetchOverviewGraph(
  year: string,
  signal?: AbortSignal
): Promise<{ fiscal_year: string; lod: number; nodes: GraphNodeRow[]; edges: GraphEdgeRow[] }> {
  const url = `/data/overview_${encodeURIComponent(year)}.json`;
  const payload = await fetchStaticJson<CompactGraphPayload | ChunkedGraphManifest>(url, signal);
  if (!payload) {
    throw new Error(`全体俯瞰データ (${url}) の取得に失敗しました`);
  }

  if ('chunks' in payload && Array.isArray(payload.chunks)) {
    const chunkPayloads = await Promise.all(
      payload.chunks.map((fn) => fetchStaticJson<CompactGraphPayload>(`/data/${fn}`, signal))
    );
    const nodes: GraphNodeRow[] = [];
    const edges: GraphEdgeRow[] = [];
    for (const chunk of chunkPayloads) {
      if (!chunk || !Array.isArray(chunk.node_cols) || !Array.isArray(chunk.edge_cols)) {
        throw new Error(`全体俯瞰チャンク (${year}) の形式が不正です`);
      }
      const unpacked = unpackCompactGraph(chunk);
      appendAll(nodes, unpacked.nodes);
      appendAll(edges, unpacked.edges);
    }
    return { fiscal_year: payload.fiscal_year || year, lod: payload.lod ?? 1, nodes, edges };
  }

  if (!('node_cols' in payload) || !Array.isArray(payload.node_cols) || !Array.isArray(payload.edge_cols)) {
    throw new Error(`全体俯瞰データ (${url}) の形式が不正です`);
  }
  return unpackCompactGraph(payload);
}

export async function fetchTileIndex(year: string, signal?: AbortSignal): Promise<TileIndexManifest> {
  const url = `/data/tiles_${encodeURIComponent(year)}_index.json`;
  const payload = await fetchStaticJson<TileIndexManifest>(url, signal);
  if (!payload || !payload.bounds || !Array.isArray(payload.levels)) {
    throw new Error(`空間タイルインデックス (${url}) の取得に失敗しました`);
  }
  return payload;
}

const MAX_TILE_CACHE = 48;
const tileMemoryCache = new Map<string, { nodes: GraphNodeRow[]; edges: GraphEdgeRow[] }>();

export async function fetchSpatialTile(
  year: string,
  tile: SpatialTileSpec,
  signal?: AbortSignal
): Promise<{ nodes: GraphNodeRow[]; edges: GraphEdgeRow[] }> {
  const cacheKey = `${year}:${tile.key}`;
  const cached = tileMemoryCache.get(cacheKey);
  if (cached) {
    tileMemoryCache.delete(cacheKey);
    tileMemoryCache.set(cacheKey, cached);
    return cached;
  }

  const payloads = await Promise.all(
    tile.files.map((relPath) => fetchStaticJson<CompactGraphPayload>(`/data/${relPath}`, signal))
  );
  const nodes: GraphNodeRow[] = [];
  const edges: GraphEdgeRow[] = [];
  for (const chunk of payloads) {
    if (!chunk || !Array.isArray(chunk.node_cols) || !Array.isArray(chunk.edge_cols)) {
      throw new Error(`空間タイル (${tile.key}) の形式が不正です`);
    }
    const unpacked = unpackCompactGraph(chunk);
    appendAll(nodes, unpacked.nodes);
    appendAll(edges, unpacked.edges);
  }

  const result = { nodes, edges };
  tileMemoryCache.set(cacheKey, result);
  if (tileMemoryCache.size > MAX_TILE_CACHE) {
    const oldest = tileMemoryCache.keys().next().value;
    if (oldest) tileMemoryCache.delete(oldest);
  }
  return result;
}

export function clearTileCache(): void {
  tileMemoryCache.clear();
}

const MAX_NEIGHBOR_CACHE = 200;
const neighborMemoryCache = new Map<string, NodeNeighborsResponse>();

function neighborCacheKey(year: string, nodeId: string): string {
  return `${year}::${nodeId}`;
}

export function getCachedNodeNeighbors(year: string, nodeId: string): NodeNeighborsResponse | null {
  const key = neighborCacheKey(year, nodeId);
  const cached = neighborMemoryCache.get(key);
  if (!cached) return null;
  neighborMemoryCache.delete(key);
  neighborMemoryCache.set(key, cached);
  return cached;
}

export function clearNeighborCache(): void {
  neighborMemoryCache.clear();
}

export async function searchNodes(
  year: string,
  q: string,
  limit = 20,
  signal?: AbortSignal
): Promise<GraphNodeRow[]> {
  if (!q.trim()) return [];
  const params = new URLSearchParams({ year, q: q.trim(), limit: String(limit) });
  const res = await fetch(`/api/search?${params.toString()}`, signal ? { signal } : undefined);
  if (!res.ok) return [];
  const data = (await res.json()) as { results?: GraphNodeRow[] };
  return data.results || [];
}

export async function fetchNodeNeighbors(
  year: string,
  nodeId: string,
  totalVolume?: number,
  signal?: AbortSignal
): Promise<NodeNeighborsResponse> {
  const cached = getCachedNodeNeighbors(year, nodeId);
  if (cached) return cached;

  const params = new URLSearchParams({ year });
  if (typeof totalVolume === 'number' && Number.isFinite(totalVolume)) {
    params.set('vol', String(Math.round(totalVolume)));
  }
  const res = await fetch(
    `/api/node/${encodeURIComponent(nodeId)}/neighbors?${params.toString()}`,
    signal ? { signal } : undefined
  );
  if (!res.ok) {
    return { node: null, neighbors: [], edges: [] };
  }
  const payload = (await res.json()) as NodeNeighborsResponse;
  const key = neighborCacheKey(year, nodeId);
  neighborMemoryCache.set(key, payload);
  if (neighborMemoryCache.size > MAX_NEIGHBOR_CACHE) {
    const oldest = neighborMemoryCache.keys().next().value;
    if (oldest) neighborMemoryCache.delete(oldest);
  }
  return payload;
}

export function isLocalhostClient(): boolean {
  if (typeof window === 'undefined') return false;
  const h = window.location.hostname.toLowerCase();
  return h === '127.0.0.1' || h === 'localhost' || h === '[::1]';
}

export async function fetchNodeFeedback(
  year: string,
  nodeId: string,
  reportUid?: number
): Promise<OcrFeedbackItem[]> {
  if (!isLocalhostClient()) return [];
  const params = new URLSearchParams({ year, node_id: nodeId });
  if (reportUid && reportUid > 0) params.set('report_uid', String(reportUid));
  const res = await fetch(`/api/feedback?${params.toString()}`);
  if (!res.ok) return [];
  const data = (await res.json()) as { items?: OcrFeedbackItem[] };
  return data.items || [];
}

export async function createOcrFeedback(input: {
  fiscal_year: string;
  report_uid?: number | null;
  node_id: string;
  label: string;
  node_type: string;
  issue_type: FeedbackIssueType;
  note?: string;
  source_pdf_name?: string;
  source_pdf_url?: string;
}): Promise<OcrFeedbackItem | null> {
  if (!isLocalhostClient()) return null;
  const res = await fetch('/api/feedback', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(input),
  });
  if (!res.ok) throw new Error(`レビュー記録の保存に失敗しました (${res.status})`);
  const data = (await res.json()) as { item?: OcrFeedbackItem };
  return data.item || null;
}

export async function updateOcrFeedbackStatus(
  feedbackId: number,
  status: FeedbackStatus
): Promise<OcrFeedbackItem | null> {
  if (!isLocalhostClient()) return null;
  const res = await fetch('/api/feedback', {
    method: 'PATCH',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ feedback_id: feedbackId, status }),
  });
  if (!res.ok) throw new Error(`ステータス更新に失敗しました (${res.status})`);
  const data = (await res.json()) as { item?: OcrFeedbackItem };
  return data.item || null;
}

export async function deleteOcrFeedback(feedbackId: number): Promise<void> {
  if (!isLocalhostClient()) return;
  const res = await fetch(`/api/feedback?id=${encodeURIComponent(String(feedbackId))}`, {
    method: 'DELETE',
  });
  if (!res.ok) throw new Error(`レビュー記録の削除に失敗しました (${res.status})`);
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

export interface OrgBalanceCheck {
  incomeSum: number;
  expenseSum: number;
  incomeMatches: boolean;
  expenseMatches: boolean;
  isConsistent: boolean;
}

export function checkOrganizationBalance(
  selectedNode: GraphNodeRow,
  incoming: readonly GraphEdgeRow[],
  outgoing: readonly GraphEdgeRow[],
  otherIncomeAmount = 0,
  otherExpenseAmount = 0
): OrgBalanceCheck {
  let incomingEdgeTotal = 0;
  for (let i = 0; i < incoming.length; i++) {
    incomingEdgeTotal += Number(incoming[i]?.amount || 0);
  }
  let outgoingEdgeTotal = 0;
  for (let i = 0; i < outgoing.length; i++) {
    outgoingEdgeTotal += Number(outgoing[i]?.amount || 0);
  }
  const incomeSum = incomingEdgeTotal + Number(otherIncomeAmount || 0);
  const expenseSum = outgoingEdgeTotal + Number(otherExpenseAmount || 0);
  const incomeMatches = Number(selectedNode.total_in || 0) === incomeSum;
  const expenseMatches = Number(selectedNode.total_out || 0) === expenseSum;
  return {
    incomeSum,
    expenseSum,
    incomeMatches,
    expenseMatches,
    isConsistent: incomeMatches && expenseMatches,
  };
}
