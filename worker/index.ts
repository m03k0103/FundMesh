/// <reference types="@cloudflare/workers-types" />

export interface Env {
  DB: D1Database;
  ASSETS: Fetcher;
}

const STATIC_NODE_COLS = [
  'fiscal_year',
  'node_id',
  'node_type',
  'label',
  'party_name',
  'color',
  'x',
  'y',
  'size',
  'total_in',
  'total_out',
  'total_volume',
  'lod_tier',
  'org_category',
  'is_fund_management_org',
  'is_diet_member_related_org',
  'law_clause',
  'prefecture',
  'occupation',
  'diet_member_id',
  'house',
  'source_pdf_name',
  'source_pdf_url',
  'report_uid',
] as const;

const STATIC_EDGE_COLS = [
  'fiscal_year',
  'edge_id',
  'source_id',
  'target_id',
  'edge_type',
  'amount',
  'tx_count',
  'lod_tier',
  'category',
  'source_pdf_name',
  'source_pdf_url',
  'report_uid',
] as const;

const ORG_BREAKDOWN_COLS = [
  'dues_amount',
  'donation_individual',
  'donation_corp',
  'donation_political_org',
  'donation_anonymous',
  'business_income_total',
  'loan_income_total',
  'grant_income_total',
  'other_income_total',
  'ordinary_expense_total',
  'political_expense_total',
] as const;

const ALLOWED_ISSUE_TYPES = new Set(['amount_error', 'merge_error', 'category_error', 'other']);
const ALLOWED_FEEDBACK_STATUSES = new Set(['open', 'resolved']);

function jsonResponse(data: unknown, status = 200, cacheControl = 'public, max-age=60'): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      'content-type': 'application/json; charset=utf-8',
      'cache-control': cacheControl,
    },
  });
}

function parseIntParam(val: string | null, fallback: number, min = 0, max = 100000): number {
  if (!val) return fallback;
  const n = Number.parseInt(val, 10);
  if (!Number.isFinite(n)) return fallback;
  return Math.max(min, Math.min(max, n));
}

function isLocalhostHost(hostname: string): boolean {
  const h = hostname.trim().toLowerCase();
  return h === '127.0.0.1' || h === 'localhost' || h === '[::1]' || h === '::1';
}

function extractHostnameFromHeader(hostHeader: string | null): string {
  if (!hostHeader) return '';
  const trimmed = hostHeader.trim();
  if (trimmed.startsWith('[')) {
    const close = trimmed.indexOf(']');
    return close !== -1 ? trimmed.slice(0, close + 1) : trimmed;
  }
  return trimmed.split(':')[0] || '';
}

function isLocalhostRequest(request: Request, url: URL): boolean {
  // Cloudflare Workers 本番エッジ経由は常に拒否
  if (request.headers.has('cf-ray')) return false;
  if (!isLocalhostHost(url.hostname)) return false;
  const headerHost = extractHostnameFromHeader(request.headers.get('host'));
  if (headerHost && !isLocalhostHost(headerHost)) return false;
  const forwardedHost = extractHostnameFromHeader(request.headers.get('x-forwarded-host'));
  if (forwardedHost && !isLocalhostHost(forwardedHost)) return false;
  const origin = request.headers.get('origin');
  if (origin) {
    try {
      if (!isLocalhostHost(new URL(origin).hostname)) return false;
    } catch {
      return false;
    }
  }
  return true;
}

function mapTuple(cols: readonly string[], tuple: unknown[]): Record<string, unknown> {
  const obj: Record<string, unknown> = {};
  for (let i = 0; i < cols.length; i++) {
    obj[cols[i]] = tuple[i];
  }
  return obj;
}

function unpackBundleJson(rawJson: string) {
  const parsed = JSON.parse(rawJson) as [
    unknown[],
    unknown[][],
    unknown[][],
    number,
    number,
    unknown[]?,
  ];
  const node = Array.isArray(parsed[0]) ? mapTuple(STATIC_NODE_COLS, parsed[0]) : null;
  const neighbors = Array.isArray(parsed[1]) ? parsed[1].map((r) => mapTuple(STATIC_NODE_COLS, r)) : [];
  const edges = Array.isArray(parsed[2]) ? parsed[2].map((r) => mapTuple(STATIC_EDGE_COLS, r)) : [];
  const other_income_amount = Number(parsed[3]) || 0;
  const other_expense_amount = Number(parsed[4]) || 0;
  let breakdown: Record<string, number> | null = null;
  if (parsed.length >= 6 && Array.isArray(parsed[5])) {
    breakdown = {};
    for (let i = 0; i < ORG_BREAKDOWN_COLS.length; i++) {
      breakdown[ORG_BREAKDOWN_COLS[i]] = Number(parsed[5][i]) || 0;
    }
  }
  return { node, neighbors, edges, other_income_amount, other_expense_amount, breakdown };
}

function nullableText(v: unknown): string | null {
  if (typeof v !== 'string') return null;
  const trimmed = v.trim();
  return trimmed.length > 0 ? trimmed : null;
}

function nullablePositiveInt(v: unknown): number | null {
  if (v === null || v === undefined || v === '') return null;
  const n = Number(v);
  return Number.isInteger(n) && n > 0 ? n : null;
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
        const [yearsRes, partiesRes] = await Promise.all([
          env.DB.prepare(
            'SELECT fiscal_year, label, org_count, node_count, edge_count, total_income, total_expense FROM meta_years ORDER BY fiscal_year DESC'
          ).all(),
          env.DB.prepare(
            `SELECT party_name, color, COUNT(*) AS node_count, SUM(total_volume) AS volume
             FROM entity_search
             WHERE node_type = 'organization' AND party_name NOT IN ('', '無所属', 'その他')
             GROUP BY party_name, color
             ORDER BY volume DESC`
          ).all(),
        ]);

        return jsonResponse({
          years: yearsRes.results || [],
          parties: partiesRes.results || [],
        });
      }

      // 2. GET /api/search?year=R7&q=...&party=...&pref=...&type=...&limit=20
      if (pathname === '/api/search') {
        const fy = searchParams.get('year') || 'R7';
        const q = (searchParams.get('q') || '').trim();
        const party = (searchParams.get('party') || '').trim();
        const pref = (searchParams.get('pref') || '').trim();
        const nodeType = (searchParams.get('type') || '').trim();
        const limit = parseIntParam(searchParams.get('limit'), 20, 1, 50);

        if (!q && (!party || party === 'all') && !pref && !nodeType) {
          return jsonResponse({ results: [] });
        }

        const clauses: string[] = ['fiscal_year = ?'];
        const args: unknown[] = [fy];

        if (q) {
          const pattern = `%${q}%`;
          if (q.includes('全国')) {
            clauses.push("(label LIKE ? OR party_name LIKE ? OR prefecture LIKE ? OR prefecture = '総務省')");
            args.push(pattern, pattern, pattern);
          } else {
            clauses.push('(label LIKE ? OR party_name LIKE ? OR prefecture LIKE ?)');
            args.push(pattern, pattern, pattern);
          }
        }
        if (party && party !== 'all') {
          clauses.push('party_name = ?');
          args.push(party);
        }
        if (pref) {
          clauses.push('prefecture = ?');
          args.push(pref === '全国' ? '総務省' : pref);
        }
        if (nodeType && nodeType !== 'all') {
          clauses.push('node_type = ?');
          args.push(nodeType);
        }

        args.push(limit);
        const sql =
          'SELECT fiscal_year, node_id, node_type, label, party_name, color, x, y, size, ' +
          'total_in, total_out, total_volume, lod_tier, org_category, is_fund_management_org, is_diet_member_related_org, law_clause, prefecture, occupation, ' +
          'diet_member_id, house, source_pdf_name, source_pdf_url, report_uid ' +
          `FROM entity_search WHERE ${clauses.join(' AND ')} ` +
          'ORDER BY neg_volume ASC, node_id ASC LIMIT ?';

        const res = await env.DB.prepare(sql).bind(...args).all();
        return jsonResponse({ results: res.results || [] });
      }

      // 3. GET /api/node/:id/neighbors?year=R7&vol=...
      const match = pathname.match(/^\/api\/node\/([^/]+)\/neighbors$/);
      if (match) {
        const nodeId = decodeURIComponent(match[1]);
        const fy = searchParams.get('year') || 'R7';
        const volRaw = searchParams.get('vol');

        const bundleRow = await env.DB.prepare(
          'SELECT bundle_json FROM node_bundles WHERE fiscal_year = ? AND node_id = ?'
        )
          .bind(fy, nodeId)
          .first<{ bundle_json?: string }>();

        if (bundleRow && bundleRow.bundle_json) {
          return jsonResponse(unpackBundleJson(bundleRow.bundle_json));
        }

        let leafRow: { leaf_bundle_json?: string } | null = null;
        if (volRaw !== null && volRaw !== '') {
          const vol = Number(volRaw);
          if (Number.isFinite(vol)) {
            const negVol = -Math.round(vol);
            leafRow = await env.DB.prepare(
              'SELECT leaf_bundle_json FROM entity_search WHERE fiscal_year = ? AND neg_volume = ? AND node_id = ?'
            )
              .bind(fy, negVol, nodeId)
              .first<{ leaf_bundle_json?: string }>();
          }
        }
        if (!leafRow) {
          leafRow = await env.DB.prepare(
            'SELECT leaf_bundle_json FROM entity_search WHERE fiscal_year = ? AND node_id = ? LIMIT 1'
          )
            .bind(fy, nodeId)
            .first<{ leaf_bundle_json?: string }>();
        }

        if (leafRow && leafRow.leaf_bundle_json) {
          return jsonResponse(unpackBundleJson(leafRow.leaf_bundle_json));
        }

        return jsonResponse({
          node: null,
          neighbors: [],
          edges: [],
          other_income_amount: 0,
          other_expense_amount: 0,
          breakdown: null,
        });
      }

      // 4. Localhost-only visual review feedback API (/api/feedback)
      if (pathname === '/api/feedback') {
        if (!isLocalhostRequest(request, url)) {
          return jsonResponse(
            { error: 'Forbidden: feedback API is restricted to localhost' },
            403,
            'no-store'
          );
        }

        if (request.method === 'GET') {
          const fy = searchParams.get('year') || 'R7';
          const nodeId = (searchParams.get('node_id') || '').trim();
          const reportUidParam = nullablePositiveInt(searchParams.get('report_uid'));
          const limit = parseIntParam(searchParams.get('limit'), 50, 1, 200);

          let listRes;
          if (nodeId && reportUidParam !== null) {
            listRes = await env.DB.prepare(
              'SELECT feedback_id, fiscal_year, report_uid, node_id, label, node_type, issue_type, note, source_pdf_name, source_pdf_url, status, created_at, updated_at ' +
                'FROM ocr_feedback WHERE fiscal_year = ? AND (node_id = ? OR report_uid = ?) ORDER BY feedback_id DESC LIMIT ?'
            )
              .bind(fy, nodeId, reportUidParam, limit)
              .all();
          } else if (nodeId) {
            listRes = await env.DB.prepare(
              'SELECT feedback_id, fiscal_year, report_uid, node_id, label, node_type, issue_type, note, source_pdf_name, source_pdf_url, status, created_at, updated_at ' +
                'FROM ocr_feedback WHERE fiscal_year = ? AND node_id = ? ORDER BY feedback_id DESC LIMIT ?'
            )
              .bind(fy, nodeId, limit)
              .all();
          } else {
            listRes = await env.DB.prepare(
              'SELECT feedback_id, fiscal_year, report_uid, node_id, label, node_type, issue_type, note, source_pdf_name, source_pdf_url, status, created_at, updated_at ' +
                'FROM ocr_feedback WHERE fiscal_year = ? ORDER BY feedback_id DESC LIMIT ?'
            )
              .bind(fy, limit)
              .all();
          }
          const cntRow = await env.DB.prepare(
            "SELECT COUNT(*) AS cnt FROM ocr_feedback WHERE status = 'open'"
          ).first<{ cnt?: number }>();

          return jsonResponse(
            { items: listRes.results || [], total_open: Number(cntRow?.cnt ?? 0) },
            200,
            'no-store'
          );
        }

        if (request.method === 'POST') {
          const body = (await request.json()) as Record<string, unknown>;
          const fy = typeof body.fiscal_year === 'string' && body.fiscal_year.trim() ? body.fiscal_year.trim() : 'R7';
          const nodeId = typeof body.node_id === 'string' ? body.node_id.trim() : '';
          if (!nodeId) {
            return jsonResponse({ error: 'node_id is required' }, 400, 'no-store');
          }
          const issueType = typeof body.issue_type === 'string' && ALLOWED_ISSUE_TYPES.has(body.issue_type)
            ? body.issue_type
            : 'other';
          const label = typeof body.label === 'string' ? body.label.trim() : '';
          const nodeType = typeof body.node_type === 'string' ? body.node_type.trim() : '';
          const reportUid = nullablePositiveInt(body.report_uid);
          const note = nullableText(body.note);
          const srcPdfName = nullableText(body.source_pdf_name);
          const srcPdfUrl = nullableText(body.source_pdf_url);

          const ins = await env.DB.prepare(
            'INSERT INTO ocr_feedback (fiscal_year, report_uid, node_id, label, node_type, issue_type, note, source_pdf_name, source_pdf_url) ' +
              'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING feedback_id, fiscal_year, report_uid, node_id, label, node_type, issue_type, note, source_pdf_name, source_pdf_url, status, created_at, updated_at'
          )
            .bind(fy, reportUid, nodeId, label, nodeType, issueType, note, srcPdfName, srcPdfUrl)
            .first();

          return jsonResponse({ item: ins }, 201, 'no-store');
        }

        if (request.method === 'PATCH') {
          const body = (await request.json()) as Record<string, unknown>;
          const feedbackId = nullablePositiveInt(body.feedback_id);
          const status = typeof body.status === 'string' ? body.status.trim() : '';
          if (!feedbackId || !ALLOWED_FEEDBACK_STATUSES.has(status)) {
            return jsonResponse({ error: 'Valid feedback_id and status (open|resolved) are required' }, 400, 'no-store');
          }
          const upd = await env.DB.prepare(
            "UPDATE ocr_feedback SET status = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE feedback_id = ? " +
              'RETURNING feedback_id, fiscal_year, report_uid, node_id, label, node_type, issue_type, note, source_pdf_name, source_pdf_url, status, created_at, updated_at'
          )
            .bind(status, feedbackId)
            .first();
          if (!upd) {
            return jsonResponse({ error: 'Not Found' }, 404, 'no-store');
          }
          return jsonResponse({ item: upd }, 200, 'no-store');
        }

        if (request.method === 'DELETE') {
          const feedbackId = nullablePositiveInt(searchParams.get('id'));
          if (!feedbackId) {
            return jsonResponse({ error: 'Valid id query parameter is required' }, 400, 'no-store');
          }
          await env.DB.prepare('DELETE FROM ocr_feedback WHERE feedback_id = ?').bind(feedbackId).run();
          return jsonResponse({ deleted: feedbackId }, 200, 'no-store');
        }

        return jsonResponse({ error: 'Method Not Allowed' }, 405, 'no-store');
      }

      return jsonResponse({ error: 'Not Found' }, 404);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Internal Error';
      return jsonResponse({ error: msg }, 500, 'no-store');
    }
  },
};
