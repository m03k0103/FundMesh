import type { GraphChunkResponse, GraphNodeRow, MetaYear, NodeNeighborsResponse } from '../types/graph';

export interface MetaResponse {
  years: MetaYear[];
  parties: Array<{ party_name: string; color: string; node_count: number; volume: number }>;
}

export async function fetchMeta(): Promise<MetaResponse> {
  const res = await fetch('/api/meta');
  if (!res.ok) throw new Error(`Failed to fetch /api/meta: ${res.status}`);
  return res.json();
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

export async function searchNodes(year: string, q: string, limit = 20): Promise<GraphNodeRow[]> {
  if (!q.trim()) return [];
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
