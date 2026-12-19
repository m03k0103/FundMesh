import type {
  FeedbackIssueType,
  FeedbackStatus,
  GraphEdgeRow,
  GraphNodeRow,
  MetaYear,
  NodeNeighborsResponse,
  OcrFeedbackItem,
  OrgCategoryBreakdown,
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

export interface SearchIndexPayload {
  fiscal_year: string;
  node_cols: string[];
  nodes: unknown[][];
}

export interface ChunkedSearchManifest {
  fiscal_year: string;
  chunks: string[];
}

interface IndexedSearchEntry {
  row: GraphNodeRow;
  labelLower: string;
  partyLower: string;
  prefLower: string;
  prefecture: string;
}

const MAX_SEARCH_RESULT_CACHE = 200;
const searchIndexCache = new Map<string, IndexedSearchEntry[]>();
const searchIndexPromises = new Map<string, Promise<boolean>>();
const searchIndexUnavailable = new Set<string>();
const searchResultCache = new Map<string, GraphNodeRow[]>();

const SEARCH_NODE_DEFAULTS: Partial<GraphNodeRow> = {
  occupation: '',
  diet_member_id: '',
  house: '',
  source_pdf_name: '',
  source_pdf_url: '',
  report_uid: 0,
};

function createAbortError(): Error {
  const err = new Error('The operation was aborted.');
  err.name = 'AbortError';
  return err;
}

function setSearchResultCache(key: string, rows: GraphNodeRow[]): void {
  if (searchResultCache.has(key)) {
    searchResultCache.delete(key);
  }
  searchResultCache.set(key, rows);
  if (searchResultCache.size > MAX_SEARCH_RESULT_CACHE) {
    const oldest = searchResultCache.keys().next().value;
    if (oldest) searchResultCache.delete(oldest);
  }
}

export function isSearchIndexReady(year: string): boolean {
  return searchIndexCache.has(year);
}

export async function preloadSearchIndex(year: string): Promise<boolean> {
  if (!year) return false;
  if (searchIndexCache.has(year)) return true;
  if (searchIndexUnavailable.has(year)) return false;

  const existing = searchIndexPromises.get(year);
  if (existing) return existing;

  const task = (async () => {
    try {
      const url = `/data/search_index_${encodeURIComponent(year)}.json`;
      const payload = await fetchStaticJson<SearchIndexPayload | ChunkedSearchManifest>(url);
      if (!payload) {
        searchIndexUnavailable.add(year);
        return false;
      }

      const rawRows: GraphNodeRow[] = [];
      if ('chunks' in payload && Array.isArray(payload.chunks)) {
        const chunkPayloads = await Promise.all(
          payload.chunks.map((fn) => fetchStaticJson<SearchIndexPayload>(`/data/${fn}`))
        );
        for (const chunk of chunkPayloads) {
          if (!chunk || !Array.isArray(chunk.node_cols) || !Array.isArray(chunk.nodes)) {
            searchIndexUnavailable.add(year);
            return false;
          }
          appendAll(
            rawRows,
            mapCompactRows<GraphNodeRow>(chunk.node_cols, chunk.nodes, {
              ...SEARCH_NODE_DEFAULTS,
              fiscal_year: chunk.fiscal_year || year,
            })
          );
        }
      } else if ('node_cols' in payload && Array.isArray(payload.node_cols) && Array.isArray(payload.nodes)) {
        appendAll(
          rawRows,
          mapCompactRows<GraphNodeRow>(payload.node_cols, payload.nodes, {
            ...SEARCH_NODE_DEFAULTS,
            fiscal_year: payload.fiscal_year || year,
          })
        );
      } else {
        searchIndexUnavailable.add(year);
        return false;
      }

      const entries: IndexedSearchEntry[] = new Array(rawRows.length);
      for (let i = 0; i < rawRows.length; i++) {
        const r = rawRows[i];
        const pref = String(r.prefecture || '');
        entries[i] = {
          row: r,
          labelLower: String(r.label || '').toLowerCase(),
          partyLower: String(r.party_name || '').toLowerCase(),
          prefLower: pref.toLowerCase(),
          prefecture: pref,
        };
      }
      searchIndexCache.set(year, entries);
      return true;
    } catch {
      searchIndexUnavailable.add(year);
      return false;
    } finally {
      searchIndexPromises.delete(year);
    }
  })();

  searchIndexPromises.set(year, task);
  return task;
}

interface PendingFallbackSearch {
  year: string;
  trimmed: string;
  qLower: string;
  limit: number;
  signal?: AbortSignal;
  resolve: (rows: GraphNodeRow[]) => void;
  reject: (err: unknown) => void;
  cleanupAbort?: () => void;
}

let httpSearchInFlight = false;
let pendingFallbackSearch: PendingFallbackSearch | null = null;

async function drainFallbackSearchQueue(): Promise<void> {
  if (httpSearchInFlight) return;
  while (pendingFallbackSearch) {
    const req = pendingFallbackSearch;
    pendingFallbackSearch = null;
    if (req.cleanupAbort) req.cleanupAbort();

    if (req.signal?.aborted) {
      req.reject(createAbortError());
      continue;
    }

    const cacheKey = `${req.year}|${req.limit}|${req.qLower}`;
    const cached = searchResultCache.get(cacheKey);
    if (cached) {
      req.resolve(cached);
      continue;
    }

    httpSearchInFlight = true;
    try {
      const params = new URLSearchParams({
        year: req.year,
        q: req.trimmed,
        limit: String(req.limit),
      });
      const res = await fetch(`/api/search?${params.toString()}`);
      let rows: GraphNodeRow[] = [];
      if (res.ok) {
        const data = (await res.json()) as { results?: GraphNodeRow[] };
        rows = data.results || [];
        setSearchResultCache(cacheKey, rows);
      }
      if (req.signal?.aborted) {
        req.reject(createAbortError());
      } else {
        req.resolve(rows);
      }
    } catch (err) {
      req.reject(err);
    } finally {
      httpSearchInFlight = false;
    }
  }
}

function enqueueFallbackHttpSearch(
  year: string,
  trimmed: string,
  qLower: string,
  limit: number,
  signal?: AbortSignal
): Promise<GraphNodeRow[]> {
  if (signal?.aborted) {
    return Promise.reject(createAbortError());
  }

  return new Promise<GraphNodeRow[]>((resolve, reject) => {
    if (pendingFallbackSearch) {
      const superseded = pendingFallbackSearch;
      if (superseded.cleanupAbort) superseded.cleanupAbort();
      superseded.reject(createAbortError());
      pendingFallbackSearch = null;
    }

    const entry: PendingFallbackSearch = {
      year,
      trimmed,
      qLower,
      limit,
      signal,
      resolve,
      reject,
    };

    if (signal) {
      const onAbort = () => {
        if (pendingFallbackSearch === entry) {
          pendingFallbackSearch = null;
          if (entry.cleanupAbort) entry.cleanupAbort();
          reject(createAbortError());
        }
      };
      signal.addEventListener('abort', onAbort, { once: true });
      entry.cleanupAbort = () => signal.removeEventListener('abort', onAbort);
    }

    pendingFallbackSearch = entry;
    void drainFallbackSearchQueue();
  });
}

export function resetSearchClientState(): void {
  searchIndexCache.clear();
  searchIndexPromises.clear();
  searchIndexUnavailable.clear();
  searchResultCache.clear();
  if (pendingFallbackSearch) {
    if (pendingFallbackSearch.cleanupAbort) pendingFallbackSearch.cleanupAbort();
    pendingFallbackSearch = null;
  }
  httpSearchInFlight = false;
}

export async function searchNodes(
  year: string,
  q: string,
  limit = 20,
  signal?: AbortSignal
): Promise<GraphNodeRow[]> {
  const trimmed = q.trim();
  if (!trimmed) return [];
  if (signal?.aborted) throw createAbortError();

  const qLower = trimmed.toLowerCase();
  const cacheKey = `${year}|${limit}|${qLower}`;
  const cached = searchResultCache.get(cacheKey);
  if (cached) {
    searchResultCache.delete(cacheKey);
    searchResultCache.set(cacheKey, cached);
    return cached;
  }

  if (!searchIndexUnavailable.has(year)) {
    if (!searchIndexCache.has(year)) {
      await preloadSearchIndex(year);
      if (signal?.aborted) throw createAbortError();
    }
    const entries = searchIndexCache.get(year);
    if (entries) {
      const hits: GraphNodeRow[] = [];
      const hasZenkoku = trimmed.includes('全国');
      for (let i = 0; i < entries.length && hits.length < limit; i++) {
        const e = entries[i];
        if (
          e.labelLower.includes(qLower) ||
          e.partyLower.includes(qLower) ||
          e.prefLower.includes(qLower) ||
          (hasZenkoku && e.prefecture === '総務省')
        ) {
          hits.push(e.row);
        }
      }
      setSearchResultCache(cacheKey, hits);
      return hits;
    }
  }

  return enqueueFallbackHttpSearch(year, trimmed, qLower, limit, signal);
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

  if (selectedNode.node_type === 'organization' || selectedNode.node_type === 'party') {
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

function normalizeIncomingFlowLabel(rawCat: string): string {
  const t = (rawCat || '').trim();
  if (!t) return '';
  if (
    t === '個人' ||
    t === '法人その他の団体' ||
    t === '政治団体' ||
    t === '法人・団体' ||
    t === '企業・団体'
  ) {
    return '寄附';
  }
  return t;
}

function formatMergedOutgoingCategory(repCategory: string, totalTxCount: number): string {
  const stripped = (repCategory || '')
    .trim()
    .replace(/\s+ほか\d+件(?=）$)/, '')
    .replace(/\s+ほか\d+件$/, '');
  if (!stripped) return totalTxCount > 1 ? `ほか${totalTxCount - 1}件` : '';
  if (totalTxCount <= 1) return stripped;
  if (stripped.endsWith('）')) {
    return `${stripped.slice(0, -1)} ほか${totalTxCount - 1}件）`;
  }
  return `${stripped} ほか${totalTxCount - 1}件`;
}

export function aggregateCounterpartyFlows(
  edges: readonly GraphEdgeRow[],
  direction: 'incoming' | 'outgoing'
): GraphEdgeRow[] {
  const grouped = new Map<string, GraphEdgeRow[]>();
  for (let i = 0; i < edges.length; i++) {
    const e = edges[i];
    const key = direction === 'incoming' ? e.source_id : e.target_id;
    let bucket = grouped.get(key);
    if (!bucket) {
      bucket = [];
      grouped.set(key, bucket);
    }
    bucket.push(e);
  }

  const merged: GraphEdgeRow[] = [];
  for (const [, bucket] of grouped) {
    if (bucket.length === 1 && direction === 'outgoing') {
      merged.push(bucket[0]);
      continue;
    }
    const sorted = [...bucket].sort((a, b) => Number(b.amount || 0) - Number(a.amount || 0));
    const rep = sorted[0];
    let totalAmount = 0;
    let totalTxCount = 0;
    for (let i = 0; i < sorted.length; i++) {
      totalAmount += Number(sorted[i].amount || 0);
      totalTxCount += Math.max(1, Number(sorted[i].tx_count || 1));
    }

    let category = rep.category || '';
    if (direction === 'incoming') {
      const labels: string[] = [];
      const seen = new Set<string>();
      for (let i = 0; i < sorted.length; i++) {
        const lbl = normalizeIncomingFlowLabel(sorted[i].category || '');
        if (lbl && !seen.has(lbl)) {
          seen.add(lbl);
          labels.push(lbl);
        }
      }
      category = labels.join('・');
    } else {
      category = formatMergedOutgoingCategory(rep.category || '', totalTxCount);
    }

    merged.push({
      ...rep,
      amount: totalAmount,
      tx_count: totalTxCount,
      category,
    });
  }

  merged.sort((a, b) => {
    const diff = Number(b.amount || 0) - Number(a.amount || 0);
    if (diff !== 0) return diff;
    const ak = direction === 'incoming' ? a.source_id : a.target_id;
    const bk = direction === 'incoming' ? b.source_id : b.target_id;
    return ak.localeCompare(bk);
  });
  return merged;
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
  otherExpenseAmount = 0,
  breakdown?: OrgCategoryBreakdown | null
): OrgBalanceCheck {
  if (breakdown) {
    const incomeSum =
      Number(breakdown.dues_amount || 0) +
      Number(breakdown.donation_individual || 0) +
      Number(breakdown.donation_corp || 0) +
      Number(breakdown.donation_political_org || 0) +
      Number(breakdown.donation_anonymous || 0) +
      Number(breakdown.business_income_total || 0) +
      Number(breakdown.loan_income_total || 0) +
      Number(breakdown.grant_income_total || 0) +
      Number(breakdown.other_income_total || 0);
    const expenseSum =
      Number(breakdown.ordinary_expense_total || 0) + Number(breakdown.political_expense_total || 0);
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
