/// <reference types="@cloudflare/workers-types" />

export interface Env {
  DB: D1Database;
  ASSETS: Fetcher;
}

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      'content-type': 'application/json; charset=utf-8',
      'cache-control': 'public, max-age=60',
    },
  });
}

function parseIntParam(val: string | null, fallback: number, min = 0, max = 100000): number {
  if (!val) return fallback;
  const n = Number.parseInt(val, 10);
  if (!Number.isFinite(n)) return fallback;
  return Math.max(min, Math.min(max, n));
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    const { pathname, searchParams } = url;

    if (!pathname.startsWith('/api/')) {
      return env.ASSETS.fetch(request);
    }

    try {
      // 1. GET /api/meta
      if (pathname === '/api/meta') {
        const yearsRes = await env.DB.prepare(
          'SELECT fiscal_year, label, org_count, node_count, edge_count, total_income, total_expense FROM meta_years ORDER BY fiscal_year DESC'
        ).all();

        const partiesRes = await env.DB.prepare(
          `SELECT party_name, color, COUNT(*) AS node_count, SUM(total_volume) AS volume
           FROM graph_nodes
           WHERE node_type = 'organization' AND party_name != ''
           GROUP BY party_name, color
           ORDER BY volume DESC`
        ).all();

        return jsonResponse({
          years: yearsRes.results || [],
          parties: partiesRes.results || [],
        });
      }

      // 2. GET /api/graph?year=R7&lod=1&offset=0&limit=3000&party=all
      if (pathname === '/api/graph') {
        const fy = searchParams.get('year') || 'R7';
        const lod = parseIntParam(searchParams.get('lod'), 1, 1, 3);
        const offset = parseIntParam(searchParams.get('offset'), 0, 0, 500000);
        const limit = parseIntParam(searchParams.get('limit'), 3000, 100, 6000);
        const party = searchParams.get('party') || 'all';

        let nodeSql =
          'SELECT fiscal_year, node_id, node_type, label, party_name, color, x, y, size, ' +
          'total_in, total_out, total_volume, lod_tier, org_category, prefecture, occupation, ' +
          'diet_member_id, house, source_pdf_name, source_pdf_url, report_uid ' +
          "FROM graph_nodes WHERE fiscal_year = ? AND lod_tier = ? AND node_type NOT IN ('other_income', 'other_expense')";
        const nodeArgs: unknown[] = [fy, lod];
        if (party && party !== 'all') {
          nodeSql += " AND (party_name = ? OR node_type IN ('corp', 'individual'))";
          nodeArgs.push(party);
        }
        nodeSql += ' ORDER BY total_volume DESC LIMIT ? OFFSET ?';
        nodeArgs.push(limit + 1, offset);

        const nodesRes = await env.DB.prepare(nodeSql).bind(...nodeArgs).all();
        const rawNodes = nodesRes.results || [];
        const hasMoreNodes = rawNodes.length > limit;
        const nodes = hasMoreNodes ? rawNodes.slice(0, limit) : rawNodes;

        const edgesRes = await env.DB.prepare(
          'SELECT fiscal_year, edge_id, source_id, target_id, edge_type, amount, tx_count, lod_tier, category, source_pdf_name, source_pdf_url, report_uid ' +
            "FROM graph_edges WHERE fiscal_year = ? AND lod_tier = ? AND source_id NOT LIKE '%#other_in' AND target_id NOT LIKE '%#other_out' " +
            'ORDER BY amount DESC LIMIT ? OFFSET ?'
        )
          .bind(fy, lod, limit + 1, offset)
          .all();
        const rawEdges = edgesRes.results || [];
        const hasMoreEdges = rawEdges.length > limit;
        const edges = hasMoreEdges ? rawEdges.slice(0, limit) : rawEdges;

        return jsonResponse({
          fiscal_year: fy,
          lod,
          nodes,
          edges,
          has_more_nodes: hasMoreNodes,
          has_more_edges: hasMoreEdges,
          next_offset: offset + limit,
        });
      }

      // 3. GET /api/search?year=R7&q=...&limit=20
      if (pathname === '/api/search') {
        const fy = searchParams.get('year') || 'R7';
        const q = (searchParams.get('q') || '').trim();
        const limit = parseIntParam(searchParams.get('limit'), 20, 1, 50);
        if (!q) {
          return jsonResponse({ results: [] });
        }
        const pattern = `%${q}%`;
        const res = await env.DB.prepare(
          'SELECT fiscal_year, node_id, node_type, label, party_name, color, x, y, size, ' +
            'total_in, total_out, total_volume, lod_tier, org_category, prefecture, occupation, ' +
            'diet_member_id, house, source_pdf_name, source_pdf_url, report_uid ' +
            "FROM graph_nodes WHERE fiscal_year = ? AND node_type NOT IN ('other_income', 'other_expense') " +
            'AND (label LIKE ? OR party_name LIKE ? OR prefecture LIKE ?) ' +
            'ORDER BY total_volume DESC LIMIT ?'
        )
          .bind(fy, pattern, pattern, pattern, limit)
          .all();
        return jsonResponse({ results: res.results || [] });
      }

      // 4. GET /api/node/:id/neighbors?year=R7
      const nodeMatch = pathname.match(/^\/api\/node\/(.+)\/neighbors$/);
      if (nodeMatch) {
        const fy = searchParams.get('year') || 'R7';
        const nodeId = decodeURIComponent(nodeMatch[1]);

        const nodeRow = await env.DB.prepare(
          'SELECT fiscal_year, node_id, node_type, label, party_name, color, x, y, size, ' +
            'total_in, total_out, total_volume, lod_tier, org_category, prefecture, occupation, ' +
            'diet_member_id, house, source_pdf_name, source_pdf_url, report_uid ' +
            'FROM graph_nodes WHERE fiscal_year = ? AND node_id = ?'
        )
          .bind(fy, nodeId)
          .first();

        if (!nodeRow) {
          return jsonResponse({ node: null, neighbors: [], edges: [], other_income_amount: 0, other_expense_amount: 0 }, 404);
        }

        const [edgesRes, otherRes] = await Promise.all([
          env.DB.prepare(
            `SELECT * FROM (
               SELECT fiscal_year, edge_id, source_id, target_id, edge_type, amount, tx_count, lod_tier, category, source_pdf_name, source_pdf_url, report_uid
               FROM graph_edges
               WHERE fiscal_year = ? AND source_id = ? AND target_id NOT LIKE '%#other_out'
               UNION ALL
               SELECT fiscal_year, edge_id, source_id, target_id, edge_type, amount, tx_count, lod_tier, category, source_pdf_name, source_pdf_url, report_uid
               FROM graph_edges
               WHERE fiscal_year = ? AND target_id = ? AND source_id NOT LIKE '%#other_in'
             ) ORDER BY amount DESC LIMIT 400`
          )
            .bind(fy, nodeId, fy, nodeId)
            .all(),
          env.DB.prepare(
            `SELECT source_id, target_id, amount
             FROM graph_edges
             WHERE fiscal_year = ? AND target_id = ? AND source_id LIKE '%#other_in'
             UNION ALL
             SELECT source_id, target_id, amount
             FROM graph_edges
             WHERE fiscal_year = ? AND source_id = ? AND target_id LIKE '%#other_out'`
          )
            .bind(fy, nodeId, fy, nodeId)
            .all(),
        ]);
        const edges = (edgesRes.results || []) as Array<{ source_id: string; target_id: string }>;

        let otherIncomeAmount = 0;
        let otherExpenseAmount = 0;
        for (const row of (otherRes.results || []) as Array<{ source_id: string; target_id: string; amount: number }>) {
          if (row.source_id.endsWith('#other_in')) {
            otherIncomeAmount += Number(row.amount) || 0;
          } else if (row.target_id.endsWith('#other_out')) {
            otherExpenseAmount += Number(row.amount) || 0;
          }
        }

        const neighborIds = Array.from(
          new Set(
            edges
              .flatMap((e) => [e.source_id, e.target_id])
              .filter((id) => id && id !== nodeId)
          )
        );

        // D1 parameter limit safety: query chunks of 80 in parallel
        const chunkPromises = [];
        for (let i = 0; i < neighborIds.length; i += 80) {
          const chunk = neighborIds.slice(i, i + 80);
          const placeholders = chunk.map(() => '?').join(',');
          chunkPromises.push(
            env.DB.prepare(
              `SELECT fiscal_year, node_id, node_type, label, party_name, color, x, y, size,
                      total_in, total_out, total_volume, lod_tier, org_category, prefecture, occupation,
                      diet_member_id, house, source_pdf_name, source_pdf_url, report_uid
               FROM graph_nodes WHERE fiscal_year = ? AND node_id IN (${placeholders})`
            )
              .bind(fy, ...chunk)
              .all()
          );
        }
        const chunkResults = await Promise.all(chunkPromises);
        const neighbors: unknown[] = chunkResults.flatMap((r) => r.results || []);

        return jsonResponse({
          node: nodeRow,
          neighbors,
          edges,
          other_income_amount: otherIncomeAmount,
          other_expense_amount: otherExpenseAmount,
        });
      }

      return jsonResponse({ error: 'Not Found' }, 404);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Internal Error';
      return jsonResponse({ error: msg }, 500);
    }
  },
};
