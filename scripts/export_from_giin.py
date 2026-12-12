#!/usr/bin/env python3
"""
Giin 公開用 SQLite DB (data/political_funds_public.db) から
FundMesh (Cloudflare D1) 用のグラフノード・エッジ SQL バッチを生成する。

- 個人情報保護: 個人の詳細住所はソースDB自体に存在せず、都道府県・職業カテゴリのみ出力。
- 0円団体除外: 対象年度で収入・支出ともに0円の政治団体は完全に除外。
- 事前レイアウト: 政党セクター別の螺旋クラスタ配置 (x, y) と LOD 階層 (1/2/3) を算出。
"""

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
from collections import defaultdict
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT_DIR = os.path.join(BASE_DIR, 'migrations', 'seed_batches')

# 4-band layout X ranges (left bands + center + unified right band ordered by income & edge count)
BAND_LEFT_SINGLE = (-5400.0, -3360.0)
BAND_LEFT_MULTI = (-3240.0, -2520.0)
BAND_CENTER = (-2400.0, 2400.0)
BAND_RIGHT = (2520.0, 9600.0)


def resolve_giin_dir(giin_dir: Optional[str] = None) -> str:
    """Giin（または将来の独立データ基盤）参照元ディレクトリを解決する。

    優先順: 引数 giin_dir -> 環境変数 GIIN_DIR -> 兄弟フォルダ ../Giin
    """
    if giin_dir and str(giin_dir).strip():
        return os.path.abspath(os.path.expanduser(str(giin_dir).strip()))
    env_dir = os.environ.get('GIIN_DIR', '').strip()
    if env_dir:
        return os.path.abspath(os.path.expanduser(env_dir))
    return os.path.abspath(os.path.join(os.path.dirname(BASE_DIR), 'Giin'))


def resolve_giin_paths(
    giin_dir: Optional[str] = None,
    db_path: Optional[str] = None,
    palette_path: Optional[str] = None,
) -> Tuple[str, str]:
    """公開用 SQLite DB と party_colors.js のパスを解決する。"""
    base = resolve_giin_dir(giin_dir)
    resolved_db = (
        os.path.abspath(os.path.expanduser(str(db_path).strip()))
        if db_path and str(db_path).strip()
        else os.path.join(base, 'data', 'political_funds_public.db')
    )
    resolved_palette = (
        os.path.abspath(os.path.expanduser(str(palette_path).strip()))
        if palette_path and str(palette_path).strip()
        else os.path.join(base, 'party_colors.js')
    )
    return resolved_db, resolved_palette


DEFAULT_GIIN_DIR = resolve_giin_dir()
DEFAULT_GIIN_PUBLIC_DB, DEFAULT_GIIN_PALETTE_JS = resolve_giin_paths()


def load_giin_party_colors(palette_path: Optional[str] = None) -> Dict[str, str]:
    """Giin の party_colors.js（唯一のカラーパレット定義）から政党色を引き継ぐ（不在・解析失敗時は即停止）。"""
    if palette_path is None:
        _, palette_path = resolve_giin_paths()
    if not palette_path or not os.path.exists(palette_path):
        raise FileNotFoundError(
            f"[FAIL-FAST] Required party_colors.js not found: {palette_path}"
        )
    with open(palette_path, 'r', encoding='utf-8') as f:
        raw = f.read()
    m = re.search(r'window\.PARTY_COLOR_MAP\s*=\s*(\{.*?\})\s*;', raw, re.DOTALL)
    if not m:
        raise RuntimeError(
            f"[FAIL-FAST] window.PARTY_COLOR_MAP not found in: {palette_path}"
        )
    data = json.loads(m.group(1))
    if not isinstance(data, dict) or not data:
        raise RuntimeError(
            f"[FAIL-FAST] window.PARTY_COLOR_MAP is empty or invalid in: {palette_path}"
        )
    return {str(k): str(v) for k, v in data.items()}


PARTY_COLORS: Dict[str, str] = load_giin_party_colors()


REQUIRED_GIIN_TABLES: Tuple[str, ...] = (
    'prefectures',
    'parties',
    'organizations',
    'politicians',
    'organization_politician_links',
    'organization_party_links',
    'reports',
    'donors',
    'income_details',
    'expense_details',
    'entities',
    'entity_id_aliases',
)


def validate_giin_public_db_schema(conn: sqlite3.Connection) -> None:
    """Verify all required tables exist in Giin public SQLite DB (Fail-Fast)."""
    existing = {
        str(r[0])
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    missing = [t for t in REQUIRED_GIIN_TABLES if t not in existing]
    if missing:
        raise RuntimeError(
            f"[FAIL-FAST] Giin public DB is missing required table(s): {', '.join(missing)}"
        )

FY_LABELS = {'R7': '令和7年', 'R6': '令和6年'}

PARTY_FORMAL_NAMES: Dict[str, str] = {
    '自民': '自由民主党',
    '立憲': '立憲民主党',
    '維新': '日本維新の会',
    '国民': '国民民主党',
    '公明': '公明党',
    '参政': '参政党',
    'みらい': 'チームみらい',
    '共産': '日本共産党',
    'いのち': 'いのちの党（旧・れいわ新選組）',
    '社民': '社会民主党',
    '保守': '日本保守党',
    '中道': '中道改革連合',
    '民主改革の会': '民主改革の会',
    '沖縄': '沖縄の風',
    '無所属': '無所属',
}

SPLIT_PDF_RE = re.compile(r'(?:[（(]\s*[0-9０-９]+\s*[／/]\s*[0-9０-９]+\s*[）)]|〔[^〕]*〕)')


def normalize_org_name(name: str) -> str:
    """分割PDFサフィックス（例: '（１０／１１）〔支出(6)〕'）を除去して団体名を正規化する。"""
    cleaned = SPLIT_PDF_RE.sub('', name or '')
    return re.sub(r'\s+', ' ', cleaned).strip()


def party_color(party: str) -> str:
    return PARTY_COLORS.get((party or '').strip(), '#64748B')


def _stable_angle(key: str) -> float:
    h = int(hashlib.sha256(key.encode('utf-8')).hexdigest()[:8], 16)
    return (h % 36000) / 36000.0 * 2.0 * math.pi


def _log_size(volume: int, lo: float, hi: float, scale: float = 1e9) -> float:
    if volume <= 0:
        return lo
    ratio = min(1.0, math.log10(max(1, volume)) / math.log10(scale))
    return round(lo + (hi - lo) * max(0.0, ratio), 2)


_SAFE_HTTP_URL_RE = re.compile(r'^https?://', re.IGNORECASE)


def _safe_http_url(val: Any) -> str:
    s = str(val or '').strip()
    return s if (s and _SAFE_HTTP_URL_RE.match(s)) else ''


def _sql_str(val: Any) -> str:
    if val is None:
        return "''"
    s = str(val).replace("'", "''")
    return f"'{s}'"


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    try:
        return {str(r[1]) for r in conn.execute(f'PRAGMA table_info({table_name})').fetchall()}
    except sqlite3.OperationalError:
        return set()


def _load_entity_resolution_maps(
    conn: sqlite3.Connection,
) -> Tuple[Dict[str, str], Dict[str, Dict[str, str]]]:
    """Load alias promotion links and metadata from entities / entity_id_aliases if present."""
    alias_map: Dict[str, str] = {}
    entity_meta: Dict[str, Dict[str, str]] = {}

    alias_cols = _table_columns(conn, 'entity_id_aliases')
    if {'old_entity_id', 'new_entity_id'}.issubset(alias_cols):
        for r in conn.execute('SELECT old_entity_id, new_entity_id FROM entity_id_aliases').fetchall():
            old_id = (r['old_entity_id'] or '').strip()
            new_id = (r['new_entity_id'] or '').strip()
            if old_id and new_id and old_id != new_id:
                alias_map[old_id] = new_id

    ent_cols = _table_columns(conn, 'entities')
    if {'entity_id', 'entity_type', 'canonical_name'}.issubset(ent_cols):
        has_pref = 'prefecture' in ent_cols
        has_occ = 'occupation' in ent_cols
        has_merged = 'merged_into_id' in ent_cols
        sel = [
            'entity_id',
            'entity_type',
            'canonical_name',
            'prefecture' if has_pref else "'' AS prefecture",
            'occupation' if has_occ else "'' AS occupation",
            'merged_into_id' if has_merged else "'' AS merged_into_id",
        ]
        for r in conn.execute(f'SELECT {", ".join(sel)} FROM entities').fetchall():
            eid = (r['entity_id'] or '').strip()
            if not eid:
                continue
            merged_into = (r['merged_into_id'] or '').strip()
            if merged_into and merged_into != eid:
                alias_map.setdefault(eid, merged_into)
            entity_meta[eid] = {
                'entity_type': (r['entity_type'] or '').strip(),
                'canonical_name': (r['canonical_name'] or '').strip(),
                'prefecture': (r['prefecture'] or '').strip(),
                'occupation': (r['occupation'] or '').strip(),
            }

    return alias_map, entity_meta


def _resolve_eid(raw_eid: Optional[str], alias_map: Dict[str, str]) -> str:
    cur = (raw_eid or '').strip()
    if not cur:
        return ''
    seen = {cur}
    for _ in range(16):
        nxt = alias_map.get(cur)
        if not nxt or nxt in seen:
            break
        seen.add(nxt)
        cur = nxt
    return cur


def _classify_counterparty(
    kind_hint: str,
    eid: str,
    emeta: Dict[str, str],
) -> str:
    """Return canonical counterparty bucket: 'individual' | 'political_org' | 'corp'."""
    etype = emeta.get('entity_type', '')
    if kind_hint == '個人' or (eid and (eid.startswith(('P', 'M')) or etype in ('individual', 'politician'))):
        return 'individual'
    if kind_hint == '政治団体' or (eid and (eid.startswith('D') or etype == 'political_org')):
        return 'political_org'
    return 'corp'


def apply_five_band_layout(
    nodes: Dict[str, Dict[str, Any]],
    edges: Dict[str, Dict[str, Any]],
    org_pol_map: Dict[int, List[Dict[str, Any]]],
) -> None:
    """5層X帯域・政党縦レーン配置と空間ハッシュ螺旋パッキングでノード座標とサイズを確定する。"""
    PARTY_LANE_ORDER = ['自民', '維新', '国民', '立憲', '公明', '参政', '共産', 'いのち', '保守', '社民', 'みらい']
    party_nodes = [n for n in nodes.values() if n['node_type'] == 'party']

    def _party_sort_key(n: Dict[str, Any]) -> Tuple[int, int, int]:
        pname = n['party_name'] or '無所属'
        if pname in PARTY_LANE_ORDER:
            return (0, PARTY_LANE_ORDER.index(pname), -n['total_volume'])
        if pname in ('無所属', 'その他', ''):
            return (2, 0, -n['total_volume'])
        return (1, 0, -n['total_volume'])

    party_nodes.sort(key=_party_sort_key)

    pols_by_party: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for n in nodes.values():
        if n['node_type'] == 'politician':
            pols_by_party[n['party_name'] or '無所属'].append(n)

    org_nodes = [n for n in nodes.values() if n['node_type'] == 'organization']
    orgs_by_party_count: Dict[str, int] = defaultdict(int)
    for on in org_nodes:
        orgs_by_party_count[on['party_name'] or '無所属'] += 1

    lane_gap = 90.0
    lane_heights: List[float] = []
    for pn in party_nodes:
        pname = pn['party_name'] or '無所属'
        cnt = len(pols_by_party.get(pname, [])) + orgs_by_party_count.get(pname, 0)
        lane_heights.append(max(180.0, math.sqrt(cnt + 1) * 92.0))

    total_h = sum(lane_heights) + lane_gap * max(0, len(party_nodes) - 1)
    cur_top = total_h / 2.0
    party_lanes: Dict[str, Tuple[float, float, float]] = {}  # party_name -> (center_y, y_min, y_max)
    for pn, lh in zip(party_nodes, lane_heights):
        y_max = cur_top
        y_min = cur_top - lh
        cy = (y_max + y_min) / 2.0
        cur_top = y_min - lane_gap
        pn['x'] = 0.0
        pn['y'] = round(cy, 2)
        pn['size'] = _log_size(pn['total_volume'], 14.0, 26.0, 3e9)
        party_lanes[pn['party_name'] or '無所属'] = (cy, y_min, y_max)

    # Place politicians within their party's vertical lane (Center column)
    for pname, plist in pols_by_party.items():
        plist.sort(key=lambda n: -n['total_volume'])
        cy, y_min, y_max = party_lanes.get(pname, (0.0, -90.0, 90.0))
        half_h = max(40.0, (y_max - y_min) * 0.44)
        for idx, pn in enumerate(plist):
            ang = idx * 2.399963229728653  # golden angle
            frac = math.sqrt((idx + 1) / max(1, len(plist)))
            pn['x'] = round(max(-1440.0, min(1440.0, math.cos(ang) * 1350.0 * frac)), 2)
            pn['y'] = round(max(y_min + 12.0, min(y_max - 12.0, cy + math.sin(ang) * half_h * frac)), 2)
            pn['size'] = _log_size(pn['total_volume'], 6.5, 13.5, 5e8)

    # Place organizations within their linked politician/party lane (Center column)
    orgs_by_anchor: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for on in org_nodes:
        try:
            oid = int(str(on['node_id']).split(':', 1)[1])
        except (IndexError, ValueError):
            oid = None
        pols = org_pol_map.get(oid, []) if oid is not None else []
        anchor_id = f'pol:{pols[0]["politician_id"]}' if pols else f'party:{on["party_name"]}'
        orgs_by_anchor[anchor_id].append(on)
    for anchor_id, olist in orgs_by_anchor.items():
        ax = nodes[anchor_id]['x'] if anchor_id in nodes else 0.0
        ay = nodes[anchor_id]['y'] if anchor_id in nodes else 0.0
        olist.sort(key=lambda n: -n['total_volume'])
        for idx, on in enumerate(olist):
            pname = on['party_name'] or '無所属'
            _, y_min, y_max = party_lanes.get(pname, (ay, ay - 90.0, ay + 90.0))
            r = 42.0 + 24.0 * math.sqrt(idx + 1)
            ang = _stable_angle(on['node_id']) + idx * 2.399963229728653
            on['x'] = round(max(-2040.0, min(2040.0, ax + math.cos(ang) * r * 3.0)), 2)
            on['y'] = round(max(y_min + 10.0, min(y_max - 10.0, ay + math.sin(ang) * min(r, (y_max - y_min) * 0.46))), 2)
            on['size'] = _log_size(on['total_volume'], 5.0, 16.0, 5e8)

    # Place donors (Left), dual-role (Center), and recipients (Right) at amount-weighted centroid Y
    neighbor_orgs: Dict[str, List[Tuple[float, float, int]]] = defaultdict(list)
    income_edge_count: Dict[str, int] = defaultdict(int)
    expense_edge_count: Dict[str, int] = defaultdict(int)
    for e in edges.values():
        if e['edge_type'] == 'income':
            income_edge_count[e['source_id']] += 1
            if e['target_id'].startswith('org:') and e['target_id'] in nodes:
                tgt = nodes[e['target_id']]
                neighbor_orgs[e['source_id']].append((tgt['x'], tgt['y'], e['amount']))
        elif e['edge_type'] == 'expense':
            expense_edge_count[e['target_id']] += 1
            if e['source_id'].startswith('org:') and e['source_id'] in nodes:
                src = nodes[e['source_id']]
                neighbor_orgs[e['target_id']].append((src['x'], src['y'], e['amount']))

    left_single_nodes: List[Dict[str, Any]] = []
    left_multi_nodes: List[Dict[str, Any]] = []
    center_nodes: List[Dict[str, Any]] = [
        n for n in nodes.values() if n['node_type'] in ('party', 'politician', 'organization')
    ]
    right_nodes: List[Dict[str, Any]] = []

    for nid, n in nodes.items():
        if n['node_type'] in ('party', 'politician', 'organization'):
            continue
        anchors = neighbor_orgs.get(nid, [])
        if anchors:
            w_tot = sum(max(1, a[2]) for a in anchors)
            cy = sum(a[1] * max(1, a[2]) for a in anchors) / w_tot
        else:
            cy = 0.0

        ang = _stable_angle(nid)
        jitter_x = math.cos(ang) * 225.0
        jitter_y = math.sin(ang) * 45.0
        vol_ratio = min(1.0, math.log10(max(10_000, n['total_volume'])) / 9.0)  # 0..1

        if n['node_type'] == 'other_income':
            n['size'] = _log_size(n['total_volume'], 2.8, 7.0, 3e8)
            n['x'] = round(-2760.0 + math.cos(ang) * 90.0, 2)
            n['y'] = round(cy + math.sin(ang) * 18.0, 2)
            left_multi_nodes.append(n)
        elif n['node_type'] == 'other_expense':
            n['size'] = _log_size(n['total_volume'], 2.8, 7.0, 3e8)
            n['x'] = round(2760.0 + math.cos(ang) * 90.0, 2)
            n['y'] = round(cy + math.sin(ang) * 18.0, 2)
            right_nodes.append(n)
        else:
            if n['node_type'] == 'corp':
                n['size'] = _log_size(n['total_volume'], 3.2, 9.5, 2e8)
            else:
                n['size'] = _log_size(n['total_volume'], 2.0, 5.5, 1e7)

            is_political_org = (n.get('org_category') or '') == '政治団体'
            is_pure_funder = (not is_political_org) and n['total_out'] > 0 and n['total_in'] == 0
            is_pure_recipient = (not is_political_org) and n['total_in'] > 0 and n['total_out'] == 0
            if is_pure_funder:
                if income_edge_count.get(nid, 0) == 1:
                    base_x = -5160.0 + vol_ratio * 1560.0
                    n['x'] = round(max(-5280.0, min(-3480.0, base_x + jitter_x)), 2)
                    n['y'] = round(cy + jitter_y, 2)
                    left_single_nodes.append(n)
                else:
                    base_x = -3120.0 + vol_ratio * 480.0
                    n['x'] = round(max(-3180.0, min(-2580.0, base_x + jitter_x * 0.45)), 2)
                    n['y'] = round(cy + jitter_y, 2)
                    left_multi_nodes.append(n)
            elif is_pure_recipient:
                # New Layer 4 (BAND_RIGHT): higher income further left; ties broken by higher edge count further left
                inc_log = math.log10(max(1_000, int(n['total_in'])))
                inc_ratio = (min(9.0, max(3.0, inc_log)) - 3.0) / 6.0
                deg = max(1, expense_edge_count.get(nid, 1))
                deg_ratio = min(1.0, math.log10(deg) / 2.0)
                base_x = 9420.0 - inc_ratio * 6200.0 - deg_ratio * 620.0
                n['x'] = round(max(2580.0, min(9520.0, base_x + math.cos(ang) * 20.0)), 2)
                n['y'] = round(cy + jitter_y, 2)
                right_nodes.append(n)
            else:
                # Political orgs (even single-sided) and dual-role nodes stay in Center column
                side = -1.0 if n['total_out'] >= n['total_in'] else 1.0
                base_cx = 1770.0 if is_political_org else 2040.0
                n['x'] = round(side * (base_cx + abs(math.cos(ang)) * 255.0), 2)
                n['y'] = round(cy + jitter_y * 0.6, 2)
                center_nodes.append(n)

    def _pack_non_overlapping(
        col_nodes: List[Dict[str, Any]],
        min_x: float,
        max_x: float,
        y_bounds_fn: Optional[Callable[[Dict[str, Any]], Optional[Tuple[float, float]]]] = None,
    ) -> None:
        """Tier1-2は空間ハッシュ非重なり配置(34x34セル・O(1))、Tier3は軽量セル密度分散(16回探索・O(1))で高速配置する。"""
        if not col_nodes:
            return
        cell_size = 34.0  # >= max non-party min_d (16 + 16 + 1.5 = 33.5) so 3x3 check is exact
        pad = 1.5
        t3_cell = 16.0
        floor = math.floor
        cos = math.cos
        sin = math.sin
        sqrt = math.sqrt
        golden = 2.399963229728653

        t12_nodes = [nd for nd in col_nodes if int(nd.get('lod_tier') or 3) in (1, 2)]
        t3_nodes = [nd for nd in col_nodes if int(nd.get('lod_tier') or 3) not in (1, 2)]
        t12_nodes.sort(
            key=lambda nd: (
                -int(nd.get('total_volume') or 0),
                -(income_edge_count.get(nd['node_id'], 0) + expense_edge_count.get(nd['node_id'], 0)),
                str(nd['node_id']),
            )
        )
        t3_nodes.sort(
            key=lambda nd: (
                -int(nd.get('total_volume') or 0),
                -(income_edge_count.get(nd['node_id'], 0) + expense_edge_count.get(nd['node_id'], 0)),
                str(nd['node_id']),
            )
        )

        grid: Dict[Tuple[int, int], List[Tuple[float, float, float]]] = defaultdict(list)
        large_nodes: List[Tuple[float, float, float]] = []  # r > 16 (party hubs only)
        t3_cell_count: Dict[Tuple[int, int], int] = defaultdict(int)

        # Pass 1: Strict non-overlapping packing for Tier 1-2 nodes
        for nd in t12_nodes:
            r = max(2.0, float(nd['size']))
            if nd['node_type'] == 'party':
                cx = max(min_x + r, min(max_x - r, float(nd['x'])))
                cy = float(nd['y'])
                large_nodes.append((cx, cy, r))
                t3_cell_count[(int(floor(cx / t3_cell)), int(floor(cy / t3_cell)))] += 2
                nd['x'] = round(cx, 2)
                nd['y'] = round(cy, 2)
                continue

            x_lo = min_x + r
            x_hi = max_x - r
            if x_lo > x_hi:
                x_lo = x_hi = 0.5 * (min_x + max_x)

            yb = y_bounds_fn(nd) if y_bounds_fn else None
            y_lo = yb[0] + r if yb else None
            y_hi = yb[1] - r if yb else None
            if y_lo is not None and y_hi is not None and y_lo > y_hi:
                mid_y = 0.5 * (yb[0] + yb[1])
                y_lo = y_hi = mid_y

            x0 = max(x_lo, min(x_hi, float(nd['x'])))
            y0 = float(nd['y'])
            if y_lo is not None and y_hi is not None:
                y0 = max(y_lo, min(y_hi, y0))

            step = max(r * 1.8, 12.0)
            max_probes = 1400
            strict_y_limit = 350

            best_x, best_y = x0, y0
            best_ov = 10 ** 9
            base_ang = _stable_angle(nd['node_id'])

            for k in range(max_probes + 1):
                if k == 0:
                    cx, cy = x0, y0
                else:
                    rad = step * sqrt(k) if k <= 500 else step * sqrt(500) + (k - 500) * 1.8
                    ang = base_ang + k * golden
                    cx = max(x_lo, min(x_hi, x0 + cos(ang) * rad))
                    cy = y0 + sin(ang) * rad
                    if y_lo is not None and y_hi is not None:
                        if k <= strict_y_limit:
                            cy = max(y_lo, min(y_hi, cy))
                        else:
                            slack = min(80.0, (k - strict_y_limit) * 0.15)
                            cy = max(y_lo - slack, min(y_hi + slack, cy))

                ov = 0
                for px, py, pr in large_nodes:
                    dx = cx - px
                    dy = cy - py
                    min_d = r + pr + pad
                    if dx * dx + dy * dy < min_d * min_d:
                        ov += 1
                        if ov >= best_ov:
                            break

                if ov < best_ov:
                    gx = int(floor(cx / cell_size))
                    gy = int(floor(cy / cell_size))
                    for dgx in (-1, 0, 1):
                        for dgy in (-1, 0, 1):
                            bucket = grid.get((gx + dgx, gy + dgy))
                            if not bucket:
                                continue
                            for px, py, pr in bucket:
                                dx = cx - px
                                dy = cy - py
                                min_d = r + pr + pad
                                if dx * dx + dy * dy < min_d * min_d:
                                    ov += 1
                                    if ov >= best_ov:
                                        break
                            if ov >= best_ov:
                                break
                        if ov >= best_ov:
                            break

                if ov < best_ov:
                    best_ov = ov
                    best_x, best_y = cx, cy
                    if ov == 0:
                        break

            if r > 16.0:
                large_nodes.append((best_x, best_y, r))
            else:
                grid[(int(floor(best_x / cell_size)), int(floor(best_y / cell_size)))].append((best_x, best_y, r))
            t3_cell_count[(int(floor(best_x / t3_cell)), int(floor(best_y / t3_cell)))] += 2
            nd['x'] = round(best_x, 2)
            nd['y'] = round(best_y, 2)

        # Pass 2: Fast O(1) cell-density spreading for Tier 3 nodes (does not displace Tier 1-2)
        for nd in t3_nodes:
            r = max(2.0, float(nd['size']))
            x_lo = min_x + r
            x_hi = max_x - r
            if x_lo > x_hi:
                x_lo = x_hi = 0.5 * (min_x + max_x)

            yb = y_bounds_fn(nd) if y_bounds_fn else None
            y_lo = yb[0] + r if yb else None
            y_hi = yb[1] - r if yb else None
            if y_lo is not None and y_hi is not None and y_lo > y_hi:
                mid_y = 0.5 * (yb[0] + yb[1])
                y_lo = y_hi = mid_y

            x0 = max(x_lo, min(x_hi, float(nd['x'])))
            y0 = float(nd['y'])
            if y_lo is not None and y_hi is not None:
                y0 = max(y_lo, min(y_hi, y0))

            best_x, best_y = x0, y0
            best_cnt = 10 ** 9
            base_ang = _stable_angle(nd['node_id'])

            for k in range(17):
                if k == 0:
                    cx, cy = x0, y0
                else:
                    rad = 18.0 * sqrt(k)
                    ang = base_ang + k * golden
                    cx = max(x_lo, min(x_hi, x0 + cos(ang) * rad))
                    cy = y0 + sin(ang) * rad
                    if y_lo is not None and y_hi is not None:
                        cy = max(y_lo, min(y_hi, cy))
                cnt = t3_cell_count.get((int(floor(cx / t3_cell)), int(floor(cy / t3_cell))), 0)
                if cnt < best_cnt:
                    best_cnt = cnt
                    best_x, best_y = cx, cy
                    if cnt == 0:
                        break

            t3_cell_count[(int(floor(best_x / t3_cell)), int(floor(best_y / t3_cell)))] += 1
            nd['x'] = round(best_x, 2)
            nd['y'] = round(best_y, 2)

    def _center_y_bounds(nd: Dict[str, Any]) -> Optional[Tuple[float, float]]:
        if nd['node_type'] in ('party', 'politician', 'organization'):
            pname = nd['party_name'] or '無所属'
            lane = party_lanes.get(pname)
            if lane:
                return (lane[1] + 6.0, lane[2] - 6.0)
        return None

    _pack_non_overlapping(left_single_nodes, BAND_LEFT_SINGLE[0], BAND_LEFT_SINGLE[1])
    _pack_non_overlapping(left_multi_nodes, BAND_LEFT_MULTI[0], BAND_LEFT_MULTI[1])
    _pack_non_overlapping(center_nodes, BAND_CENTER[0], BAND_CENTER[1], y_bounds_fn=_center_y_bounds)
    _pack_non_overlapping(right_nodes, BAND_RIGHT[0], BAND_RIGHT[1])


def build_graph_for_year(
    conn: sqlite3.Connection,
    fy: str,
    anonymize_individuals: bool = True,
    palette_colors: Optional[Dict[str, str]] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, Any]]]:
    conn.row_factory = sqlite3.Row
    validate_giin_public_db_schema(conn)

    # Load formal party names and colors from parties table (SSoT party_colors.js merged with parties.color_hex)
    formal_party_map = dict(PARTY_FORMAL_NAMES)
    party_color_map = dict(palette_colors if palette_colors is not None else PARTY_COLORS)
    if not party_color_map:
        raise RuntimeError("[FAIL-FAST] Empty party_color_map in build_graph_for_year().")
    cols = {r[1] for r in conn.execute('PRAGMA table_info(parties)').fetchall()}
    has_color = 'color_hex' in cols
    full_col = 'official_name' if 'official_name' in cols else ('party_full_name' if 'party_full_name' in cols else None)
    select_fields = ['party_name']
    if full_col:
        select_fields.append(f'{full_col} AS party_full_name')
    if has_color:
        select_fields.append('color_hex')
    select_cols = ', '.join(select_fields)
    for pr in conn.execute(f'SELECT {select_cols} FROM parties').fetchall():
        short = (pr['party_name'] or '').strip()
        full = (pr['party_full_name'] or '').strip() if full_col else ''
        if short and full:
            formal_party_map[short] = full
        if has_color:
            c_hex = (pr['color_hex'] or '').strip()
            if short and c_hex:
                party_color_map[short] = c_hex
                if full:
                    party_color_map[full] = c_hex

    def get_party_formal(short_name: str) -> str:
        s = (short_name or '').strip()
        return formal_party_map.get(s, s or '無所属')

    def get_party_color(short_name: str) -> str:
        return party_color_map.get((short_name or '').strip(), '#64748B')

    # Build canonical_org_id map to merge split-PDF organizations (e.g. '自由民主党本部（１／１１）...')
    split_groups: Dict[Tuple[str, str], List[int]] = defaultdict(list)
    for orow in conn.execute(
        '''SELECT o.org_id, o.org_name, COALESCE(pf.pref_name, '') AS pref_name
           FROM organizations o
           LEFT JOIN prefectures pf ON pf.pref_code = o.pref_code'''
    ).fetchall():
        raw_name = orow['org_name'] or ''
        if SPLIT_PDF_RE.search(raw_name):
            norm = normalize_org_name(raw_name)
            if norm:
                split_groups[(norm, orow['pref_name'] or '')].append(int(orow['org_id']))

    canonical_org_id: Dict[int, int] = {}
    for _key, oids in split_groups.items():
        canon = min(oids)
        for oid_val in oids:
            canonical_org_id[oid_val] = canon

    def canon_oid(raw_oid: int) -> int:
        return canonical_org_id.get(raw_oid, raw_oid)

    org_cols = _table_columns(conn, 'organizations')
    donor_cols = _table_columns(conn, 'donors')
    inc_cols = _table_columns(conn, 'income_details')
    exp_cols = _table_columns(conn, 'expense_details')
    alias_map, entity_meta = _load_entity_resolution_maps(conn)

    # 1. Reports & orgs for this fiscal year
    org_eid_sel = "COALESCE(o.entity_id, '') AS org_entity_id" if 'entity_id' in org_cols else "'' AS org_entity_id"
    reports = conn.execute(
        f'''SELECT r.report_id, r.org_id, r.fiscal_year,
                  COALESCE(r.income_current_year, 0) AS inc_curr,
                  COALESCE(r.total_expense, 0) AS exp_tot,
                  COALESCE(NULLIF(r.org_source_pdf_name, ''), NULLIF(o.org_source_pdf_name, ''), r.source_pdf_name, o.source_pdf_name, '') AS src_pdf,
                  COALESCE(r.pdf_url, '') AS src_pdf_url,
                  o.org_name, COALESCE(o.org_category, '') AS org_category,
                  {org_eid_sel},
                  COALESCE(pf.pref_name, '') AS pref_name
           FROM reports r
           JOIN organizations o ON o.org_id = r.org_id
           LEFT JOIN prefectures pf ON pf.pref_code = o.pref_code
           WHERE r.fiscal_year = ?''',
        (fy,),
    ).fetchall()

    # Sum itemized income & expense per org_id
    inc_eid_parts = []
    if 'donor_entity_id' in inc_cols:
        inc_eid_parts.append("NULLIF(i.donor_entity_id, '')")
    if 'entity_id' in donor_cols:
        inc_eid_parts.append("NULLIF(d.entity_id, '')")
    inc_eid_expr = f"COALESCE({', '.join(inc_eid_parts)}, '')" if inc_eid_parts else "''"
    inc_rows = conn.execute(
        f'''SELECT r.org_id, i.donor_id, i.donor_type, i.payer_name,
                  COALESCE(d.donor_key, '') AS donor_key,
                  {inc_eid_expr} AS raw_entity_id,
                  COALESCE(NULLIF(i.payer_prefecture, ''), '不明') AS pref,
                  COALESCE(NULLIF(i.occupation_category, ''), 'その他・不明') AS occ,
                  COALESCE(NULLIF(d.occupation_raw, ''), NULLIF(i.payer_occupation, ''), NULLIF(i.occupation_category, ''), '職業未記載') AS occ_raw,
                  COALESCE(NULLIF(i.org_source_pdf_name, ''), NULLIF(r.org_source_pdf_name, ''), i.source_pdf_name, r.source_pdf_name, '') AS src_pdf,
                  COALESCE(r.pdf_url, '') AS src_pdf_url,
                  SUM(i.amount) AS amt, COUNT(*) AS cnt
           FROM income_details i
           JOIN reports r ON r.report_id = i.report_id
           LEFT JOIN donors d ON d.donor_id = i.donor_id
           WHERE r.fiscal_year = ? AND i.amount > 0
           GROUP BY r.org_id, COALESCE(NULLIF({inc_eid_expr}, ''), NULLIF(d.donor_key, ''), i.payer_name), i.donor_type''',
        (fy,),
    ).fetchall()

    exp_eid_expr = "COALESCE(NULLIF(e.payee_entity_id, ''), '')" if 'payee_entity_id' in exp_cols else "''"
    exp_rows = conn.execute(
        f'''SELECT r.org_id, e.recipient_type, e.recipient_org_id, e.payee_name,
                  {exp_eid_expr} AS raw_entity_id,
                  COALESCE(NULLIF(e.payee_prefecture, ''), '不明') AS pref,
                  COALESCE(NULLIF(e.expense_group, ''), '') AS exp_group,
                  COALESCE(NULLIF(e.category, ''), '') AS cat,
                  e.is_other_aggregate,
                  COALESCE(NULLIF(e.org_source_pdf_name, ''), NULLIF(r.org_source_pdf_name, ''), e.source_pdf_name, r.source_pdf_name, '') AS src_pdf,
                  COALESCE(r.pdf_url, '') AS src_pdf_url,
                  SUM(e.amount) AS amt, COUNT(*) AS cnt
           FROM expense_details e
           JOIN reports r ON r.report_id = e.report_id
           WHERE r.fiscal_year = ? AND e.amount > 0
           GROUP BY r.org_id, e.recipient_type, COALESCE(e.recipient_org_id, -1), {exp_eid_expr}, e.payee_name, e.is_other_aggregate, COALESCE(NULLIF(e.expense_group, ''), ''), COALESCE(NULLIF(e.category, ''), '')''',
        (fy,),
    ).fetchall()

    inc_by_org: Dict[int, List[sqlite3.Row]] = defaultdict(list)
    inc_sum_by_org: Dict[int, int] = defaultdict(int)
    for r in inc_rows:
        oid = canon_oid(int(r['org_id']))
        inc_by_org[oid].append(r)
        inc_sum_by_org[oid] += int(r['amt'])

    exp_by_org: Dict[int, List[sqlite3.Row]] = defaultdict(list)
    exp_sum_by_org: Dict[int, int] = defaultdict(int)
    for r in exp_rows:
        oid = canon_oid(int(r['org_id']))
        exp_by_org[oid].append(r)
        exp_sum_by_org[oid] += int(r['amt'])

    # Aggregate report totals per canonical org_id (merging split-PDF reports)
    org_meta: Dict[int, Dict[str, Any]] = {}
    for r in reports:
        oid = canon_oid(int(r['org_id']))
        clean_name = normalize_org_name(r['org_name']) or r['org_name']
        cat = r['org_category'] or ''
        if oid not in org_meta:
            org_meta[oid] = {
                'org_id': oid,
                'org_name': clean_name,
                'org_category': cat,
                'pref_name': r['pref_name'],
                'raw_org_eid': (r['org_entity_id'] or '').strip(),
                'inc_curr': 0,
                'exp_tot': 0,
                'src_pdf': r['src_pdf'],
                'src_pdf_url': r['src_pdf_url'],
            }
        elif org_meta[oid]['org_category'] in ('', 'その他の政治団体') and cat and cat != 'その他の政治団体':
            org_meta[oid]['org_category'] = cat
        if not org_meta[oid]['raw_org_eid'] and r['org_entity_id']:
            org_meta[oid]['raw_org_eid'] = (r['org_entity_id'] or '').strip()
        org_meta[oid]['inc_curr'] += int(r['inc_curr'])
        org_meta[oid]['exp_tot'] += int(r['exp_tot'])
        if not org_meta[oid]['src_pdf'] and r['src_pdf']:
            org_meta[oid]['src_pdf'] = r['src_pdf']
        if not org_meta[oid]['src_pdf_url'] and r['src_pdf_url']:
            org_meta[oid]['src_pdf_url'] = r['src_pdf_url']

    # Filter out organizations where BOTH income AND expense are 0
    active_orgs: Dict[int, Dict[str, Any]] = {}
    for oid, om in org_meta.items():
        eff_inc = max(om['inc_curr'], inc_sum_by_org.get(oid, 0))
        eff_exp = max(om['exp_tot'], exp_sum_by_org.get(oid, 0))
        if eff_inc <= 0 and eff_exp <= 0:
            continue
        om['eff_inc'] = eff_inc
        om['eff_exp'] = eff_exp
        om['volume'] = eff_inc + eff_exp
        om['entity_id'] = _resolve_eid(om.get('raw_org_eid'), alias_map)
        active_orgs[oid] = om

    active_org_by_eid: Dict[str, int] = {}
    for oid in sorted(active_orgs.keys(), key=lambda x: -active_orgs[x]['volume']):
        eid_val = active_orgs[oid]['entity_id']
        if eid_val and eid_val not in active_org_by_eid:
            active_org_by_eid[eid_val] = oid

    # Load org -> party and org -> politician links
    org_party_map: Dict[int, List[str]] = defaultdict(list)
    for r in conn.execute(
        '''SELECT opl.org_id, pt.party_name
           FROM organization_party_links opl
           JOIN parties pt ON pt.party_id = opl.party_id'''
    ).fetchall():
        oid = canon_oid(int(r['org_id']))
        if oid in active_orgs and r['party_name'] not in org_party_map[oid]:
            org_party_map[oid].append(r['party_name'])

    org_pol_map: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    org_pol_seen: Dict[int, set[int]] = defaultdict(set)
    pol_info: Dict[int, Dict[str, Any]] = {}
    for r in conn.execute(
        '''SELECT opol.org_id, p.politician_id, p.diet_member_id, p.name, p.house, p.party,
                  COALESCE(pf.pref_name, '') AS pref_name
           FROM organization_politician_links opol
           JOIN politicians p ON p.politician_id = opol.politician_id
           LEFT JOIN prefectures pf ON pf.pref_code = p.pref_code
           GROUP BY opol.org_id, p.politician_id'''
    ).fetchall():
        oid = canon_oid(int(r['org_id']))
        if oid not in active_orgs:
            continue
        pid = int(r['politician_id'])
        if pid in org_pol_seen[oid]:
            continue
        org_pol_seen[oid].add(pid)
        p_obj = {
            'politician_id': pid,
            'diet_member_id': r['diet_member_id'] or '',
            'name': r['name'],
            'house': r['house'] or '',
            'party': r['party'] or '無所属',
            'pref_name': r['pref_name'] or '',
        }
        pol_info[pid] = p_obj
        org_pol_map[oid].append(p_obj)
        if p_obj['party'] and p_obj['party'] not in org_party_map[oid]:
            org_party_map[oid].append(p_obj['party'])

    nodes: Dict[str, Dict[str, Any]] = {}
    edges: Dict[str, Dict[str, Any]] = {}

    def ensure_node(nid: str, **kwargs):
        if nid not in nodes:
            nodes[nid] = {
                'fiscal_year': fy,
                'node_id': nid,
                'node_type': kwargs.get('node_type', 'organization'),
                'label': kwargs.get('label', nid),
                'party_name': kwargs.get('party_name', ''),
                'color': kwargs.get('color', '#64748B'),
                'x': 0.0,
                'y': 0.0,
                'size': 4.0,
                'total_in': 0,
                'total_out': 0,
                'total_volume': 0,
                'lod_tier': kwargs.get('lod_tier', 3),
                'org_category': kwargs.get('org_category', ''),
                'prefecture': kwargs.get('prefecture', ''),
                'occupation': kwargs.get('occupation', ''),
                'diet_member_id': kwargs.get('diet_member_id', ''),
                'house': kwargs.get('house', ''),
                'source_pdf_name': kwargs.get('source_pdf_name', ''),
                'source_pdf_url': _safe_http_url(kwargs.get('source_pdf_url', '')),
            }
        else:
            n = nodes[nid]
            n['lod_tier'] = min(n['lod_tier'], kwargs.get('lod_tier', 3))
            if not n['source_pdf_url']:
                safe_url = _safe_http_url(kwargs.get('source_pdf_url', ''))
                if safe_url:
                    n['source_pdf_url'] = safe_url
            if not n['party_name'] and kwargs.get('party_name'):
                n['party_name'] = kwargs['party_name']
            in_pref = kwargs.get('prefecture') or ''
            if (not n['prefecture'] or n['prefecture'] == '不明') and in_pref and in_pref != '不明':
                n['prefecture'] = in_pref
            in_occ = kwargs.get('occupation') or ''
            if n['occupation'] in ('', 'その他・不明', '職業未記載') and in_occ not in ('', 'その他・不明', '職業未記載'):
                n['occupation'] = in_occ
            in_label = kwargs.get('label') or ''
            if (
                anonymize_individuals
                and n['node_type'] == 'individual'
                and n['label'].startswith('個人（')
                and '・' not in n['label']
                and in_label.startswith('個人（')
                and '・' in in_label
            ):
                n['label'] = in_label

    def add_edge(src: str, tgt: str, etype: str, amount: int, tx_count: int, lod_tier: int, category: str = '', src_pdf: str = '', src_pdf_url: str = ''):
        if src == tgt:
            return
        eid = f'{etype}:{category}:{src}->{tgt}' if (etype == 'expense' and category) else f'{etype}:{src}->{tgt}'
        if eid in edges:
            edges[eid]['amount'] += amount
            edges[eid]['tx_count'] += tx_count
            edges[eid]['lod_tier'] = min(edges[eid]['lod_tier'], lod_tier)
        else:
            edges[eid] = {
                'fiscal_year': fy,
                'edge_id': eid,
                'source_id': src,
                'target_id': tgt,
                'edge_type': etype,
                'amount': amount,
                'tx_count': tx_count,
                'lod_tier': lod_tier,
                'category': category,
                'source_pdf_name': src_pdf,
                'source_pdf_url': _safe_http_url(src_pdf_url),
            }

    # Rank active orgs by volume to assign lod_tier=1 to top 120 or >= 5M yen or having expense details
    sorted_oids = sorted(active_orgs.keys(), key=lambda oid: -active_orgs[oid]['volume'])
    top_tier1_orgs = set(sorted_oids[:120])

    party_vol: Dict[str, int] = defaultdict(int)
    pol_vol: Dict[int, Tuple[int, int]] = defaultdict(lambda: (0, 0))

    # 2. Add party, politician, and organization nodes + affiliation edges
    for oid, om in active_orgs.items():
        parties = org_party_map.get(oid, [])
        primary_party = parties[0] if parties else '無所属'
        org_nid = f'org:{oid}'
        org_lod = 1 if (oid in top_tier1_orgs or om['volume'] >= 5_000_000 or oid in exp_by_org) else 2
        ensure_node(
            org_nid,
            node_type='organization',
            label=om['org_name'],
            party_name=primary_party,
            color=get_party_color(primary_party),
            lod_tier=org_lod,
            org_category=om['org_category'],
            prefecture=om['pref_name'],
            source_pdf_name=om['src_pdf'],
            source_pdf_url=om['src_pdf_url'],
        )
        nodes[org_nid]['total_in'] = om['eff_inc']
        nodes[org_nid]['total_out'] = om['eff_exp']
        nodes[org_nid]['total_volume'] = om['volume']

        party_vol[primary_party] += om['volume']
        p_nid = f'party:{primary_party}'
        ensure_node(
            p_nid,
            node_type='party',
            label=get_party_formal(primary_party),
            party_name=primary_party,
            color=get_party_color(primary_party),
            lod_tier=1,
        )

        pols = org_pol_map.get(oid, [])
        if pols:
            for pol in pols:
                pid = pol['politician_id']
                pol_nid = f'pol:{pid}'
                pol_party = pol['party'] or primary_party
                ensure_node(
                    pol_nid,
                    node_type='politician',
                    label=pol['name'],
                    party_name=pol_party,
                    color=get_party_color(pol_party),
                    lod_tier=1 if org_lod == 1 else 2,
                    prefecture=pol['pref_name'],
                    diet_member_id=pol['diet_member_id'],
                    house=pol['house'],
                )
                prev_in, prev_out = pol_vol[pid]
                pol_vol[pid] = (prev_in + om['eff_inc'], prev_out + om['eff_exp'])
                # Party -> Politician affiliation
                pol_p_nid = f'party:{pol_party}'
                ensure_node(
                    pol_p_nid,
                    node_type='party',
                    label=get_party_formal(pol_party),
                    party_name=pol_party,
                    color=get_party_color(pol_party),
                    lod_tier=1,
                )
                add_edge(pol_p_nid, pol_nid, 'affiliation', 0, 1, 1 if org_lod == 1 else 2, '所属政党')
                add_edge(pol_nid, org_nid, 'affiliation', om['volume'], 1, org_lod, '関係政治団体', om['src_pdf'])
        else:
            add_edge(p_nid, org_nid, 'affiliation', om['volume'], 1, org_lod, '政党紐づけ', om['src_pdf'])

    # Update party & politician aggregated volumes
    for pname, vol in party_vol.items():
        pnid = f'party:{pname}'
        if pnid in nodes:
            nodes[pnid]['total_volume'] = vol
    for pid, (pin, pout) in pol_vol.items():
        pol_nid = f'pol:{pid}'
        if pol_nid in nodes:
            nodes[pol_nid]['total_in'] = pin
            nodes[pol_nid]['total_out'] = pout
            nodes[pol_nid]['total_volume'] = pin + pout

    # 3. Add income edges (donor -> org) & other_income aggregate
    for oid, om in active_orgs.items():
        org_nid = f'org:{oid}'
        primary_party = nodes[org_nid]['party_name']
        itemized_inc = 0
        for ir in inc_by_org.get(oid, []):
            amt = int(ir['amt'])
            cnt = int(ir['cnt'])
            itemized_inc += amt
            dtype = ir['donor_type'] or '個人'
            dname = (ir['payer_name'] or '不明').strip()
            dkey = ir['donor_key'] or hashlib.sha256(f'{dtype}|{dname}'.encode('utf-8')).hexdigest()[:16]
            pref = (ir['pref'] or '不明').strip() or '不明'
            occ_raw = (ir['occ_raw'] or '職業未記載').strip() or '職業未記載'
            eid = _resolve_eid(ir['raw_entity_id'], alias_map)
            target_org_oid = active_org_by_eid.get(eid) if eid else None

            if target_org_oid is not None:
                dnid = f'org:{target_org_oid}'
                elod = 1 if amt >= 1_000_000 else 2
                add_edge(dnid, org_nid, 'income', amt, cnt, elod, dtype, ir['src_pdf'], ir['src_pdf_url'])
                continue

            emeta = entity_meta.get(eid, {}) if eid else {}
            bucket = _classify_counterparty(dtype, eid, emeta)
            eff_pref = pref if pref != '不明' else (emeta.get('prefecture') or '不明')
            if bucket == 'individual':
                dnid = f'indiv:{eid or dkey}'
                ntype = 'individual'
                dcolor = '#94A3B8'
                elod = 2 if amt >= 500_000 else 3
                eff_occ = occ_raw if occ_raw != '職業未記載' else (emeta.get('occupation') or '職業未記載')
                display_label = f'個人（{eff_pref}・{eff_occ}）' if anonymize_individuals else (emeta.get('canonical_name') or dname)
                node_cat = '個人'
                node_occ = eff_occ
            elif bucket == 'political_org':
                dnid = f'extorg:{eid or dkey}'
                ntype = 'corp'
                dcolor = '#8B5CF6'
                elod = 1 if amt >= 1_000_000 else (2 if amt >= 100_000 else 3)
                display_label = emeta.get('canonical_name') or dname
                node_cat = '政治団体'
                node_occ = ir['occ']
            else:
                dnid = f'corp:{eid or dkey}'
                ntype = 'corp'
                dcolor = '#F59E0B'
                elod = 1 if amt >= 1_000_000 else (2 if amt >= 100_000 else 3)
                display_label = emeta.get('canonical_name') or dname
                node_cat = dtype
                node_occ = ir['occ']

            ensure_node(
                dnid,
                node_type=ntype,
                label=display_label,
                party_name='',
                color=dcolor,
                lod_tier=elod,
                org_category=node_cat,
                prefecture=eff_pref,
                occupation=node_occ,
                source_pdf_name=ir['src_pdf'],
                source_pdf_url=ir['src_pdf_url'],
            )
            nodes[dnid]['total_out'] += amt
            nodes[dnid]['total_volume'] += amt
            add_edge(dnid, org_nid, 'income', amt, cnt, elod, dtype, ir['src_pdf'], ir['src_pdf_url'])

        rem_inc = max(0, om['eff_inc'] - itemized_inc)
        if rem_inc > 0:
            oin_nid = f'other_inc:{oid}'
            ensure_node(
                oin_nid,
                node_type='other_income',
                label=f'その他の収入 ({om["org_name"][:12]})',
                party_name=primary_party,
                color='#38BDF8',
                lod_tier=2,
                org_category='その他収入（総括表差額）',
                prefecture=om['pref_name'],
                source_pdf_name=om['src_pdf'],
                source_pdf_url=om['src_pdf_url'],
            )
            nodes[oin_nid]['total_out'] = rem_inc
            nodes[oin_nid]['total_volume'] = rem_inc
            add_edge(oin_nid, org_nid, 'income', rem_inc, 1, 2, 'その他の収入', om['src_pdf'], om['src_pdf_url'])

        # 4. Add expense edges (org -> recipient) & other_expense aggregate
        itemized_exp = 0
        for er in exp_by_org.get(oid, []):
            if er['is_other_aggregate']:
                continue  # Folded into other_expense below
            amt = int(er['amt'])
            cnt = int(er['cnt'])
            itemized_exp += amt
            rtype = er['recipient_type'] or '不明'
            rname = (er['payee_name'] or '不明').strip()
            rec_oid_raw = er['recipient_org_id']
            rec_oid = canon_oid(int(rec_oid_raw)) if rec_oid_raw is not None else None
            eid = _resolve_eid(er['raw_entity_id'], alias_map)
            if (rec_oid is None or rec_oid not in active_orgs) and eid and eid in active_org_by_eid:
                rec_oid = active_org_by_eid[eid]

            if rec_oid is not None and rec_oid in active_orgs:
                rnid = f'org:{rec_oid}'
                elod = 1 if amt >= 1_000_000 else 2
            else:
                emeta = entity_meta.get(eid, {}) if eid else {}
                bucket = _classify_counterparty(rtype, eid, emeta)
                rkey = hashlib.sha256(f'{rtype}|{rname}|{er["pref"]}'.encode('utf-8')).hexdigest()[:16]
                rpref_raw = (er['pref'] or '不明').strip() or '不明'
                rpref = rpref_raw if rpref_raw != '不明' else (emeta.get('prefecture') or '不明')
                if bucket == 'individual':
                    rnid = f'indiv:{eid}' if eid else f'indiv_exp:{rkey}'
                    ntype = 'individual'
                    rcolor = '#94A3B8'
                    elod = 2 if amt >= 500_000 else 3
                    ent_occ = (emeta.get('occupation') or '').strip()
                    if anonymize_individuals:
                        exp_label = f'個人（{rpref}・{ent_occ}）' if ent_occ else f'個人（{rpref}）'
                    else:
                        exp_label = emeta.get('canonical_name') or rname
                    node_cat = '個人'
                    node_occ = ent_occ
                elif bucket == 'political_org':
                    rnid = f'extorg:{eid}' if eid else f'corp_exp:{rkey}'
                    ntype = 'corp'
                    rcolor = '#8B5CF6'
                    elod = 1 if amt >= 1_000_000 else (2 if amt >= 100_000 else 3)
                    exp_label = emeta.get('canonical_name') or rname
                    node_cat = '政治団体'
                    node_occ = ''
                else:
                    rnid = f'corp:{eid}' if eid else f'corp_exp:{rkey}'
                    ntype = 'corp'
                    rcolor = '#F59E0B'
                    elod = 1 if amt >= 1_000_000 else (2 if amt >= 100_000 else 3)
                    exp_label = emeta.get('canonical_name') or rname
                    node_cat = rtype
                    node_occ = ''
                ensure_node(
                    rnid,
                    node_type=ntype,
                    label=exp_label,
                    party_name='',
                    color=rcolor,
                    lod_tier=elod,
                    org_category=node_cat,
                    prefecture=rpref,
                    occupation=node_occ,
                    source_pdf_name=er['src_pdf'],
                    source_pdf_url=er['src_pdf_url'],
                )
                nodes[rnid]['total_in'] += amt
                nodes[rnid]['total_volume'] += amt

            exp_group = (er['exp_group'] or '').strip()
            exp_cat = (er['cat'] or '').strip()
            if exp_group and exp_cat and exp_group not in exp_cat:
                edge_cat = f'{exp_group}/{exp_cat}'
            else:
                edge_cat = exp_cat or exp_group or '支出'
            add_edge(org_nid, rnid, 'expense', amt, cnt, elod, edge_cat, er['src_pdf'], er['src_pdf_url'])

        rem_exp = max(0, om['eff_exp'] - itemized_exp)
        if rem_exp > 0:
            oex_nid = f'other_exp:{oid}'
            ensure_node(
                oex_nid,
                node_type='other_expense',
                label=f'その他の支出 ({om["org_name"][:12]})',
                party_name=primary_party,
                color='#FB7185',
                lod_tier=2,
                org_category='その他支出（総括表差額）',
                prefecture=om['pref_name'],
                source_pdf_name=om['src_pdf'],
                source_pdf_url=om['src_pdf_url'],
            )
            nodes[oex_nid]['total_in'] = rem_exp
            nodes[oex_nid]['total_volume'] = rem_exp
            add_edge(org_nid, oex_nid, 'expense', rem_exp, 1, 2, 'その他の支出', om['src_pdf'], om['src_pdf_url'])

    # 5. Precompute 5-band + vertical party lane coordinates & pack Tier 1-2 without 4+ pileups
    apply_five_band_layout(nodes, edges, org_pol_map)

    meta = {
        'fiscal_year': fy,
        'label': FY_LABELS.get(fy, fy),
        'org_count': len(active_orgs),
        'node_count': len(nodes),
        'edge_count': len(edges),
        'total_income': sum(om['eff_inc'] for om in active_orgs.values()),
        'total_expense': sum(om['eff_exp'] for om in active_orgs.values()),
    }
    return meta, list(nodes.values()), list(edges.values())


def write_sql_batches(
    metas: List[Dict[str, Any]],
    all_nodes: List[Dict[str, Any]],
    all_edges: List[Dict[str, Any]],
    out_dir: str,
    batch_size: int = 500,
    mvp_write_budget: int = 88_000,
) -> List[str]:
    os.makedirs(out_dir, exist_ok=True)
    for fn in os.listdir(out_dir):
        if fn.endswith('.sql'):
            os.remove(os.path.join(out_dir, fn))

    files: List[str] = []
    idx = 0

    def emit(stmts: List[str]):
        nonlocal idx
        idx += 1
        path = os.path.join(out_dir, f'seed_{idx:05d}.sql')
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            f.write('\n'.join(stmts) + '\n')
        files.append(path)

    def _emit_nodes(rows: List[Dict[str, Any]]) -> None:
        ordered = sorted(
            rows,
            key=lambda n: (-int(n.get('total_volume') or 0), str(n['fiscal_year']), str(n['node_id'])),
        )
        for i in range(0, len(ordered), batch_size):
            chunk = ordered[i:i + batch_size]
            stmts = []
            for n in chunk:
                stmts.append(
                    "INSERT OR REPLACE INTO graph_nodes (fiscal_year, node_id, node_type, label, party_name, color, x, y, size, "
                    "total_in, total_out, total_volume, lod_tier, org_category, prefecture, occupation, diet_member_id, house, source_pdf_name, source_pdf_url) VALUES ("
                    f"{_sql_str(n['fiscal_year'])}, {_sql_str(n['node_id'])}, {_sql_str(n['node_type'])}, {_sql_str(n['label'])}, "
                    f"{_sql_str(n['party_name'])}, {_sql_str(n['color'])}, {n['x']}, {n['y']}, {n['size']}, "
                    f"{n['total_in']}, {n['total_out']}, {n['total_volume']}, {n['lod_tier']}, "
                    f"{_sql_str(n['org_category'])}, {_sql_str(n['prefecture'])}, {_sql_str(n['occupation'])}, "
                    f"{_sql_str(n['diet_member_id'])}, {_sql_str(n['house'])}, {_sql_str(n['source_pdf_name'])}, {_sql_str(n['source_pdf_url'])});"
                )
            emit(stmts)

    def _emit_edges(rows: List[Dict[str, Any]]) -> None:
        ordered = sorted(
            rows,
            key=lambda e: (-int(e.get('amount') or 0), str(e['fiscal_year']), str(e['edge_id'])),
        )
        for i in range(0, len(ordered), batch_size):
            chunk = ordered[i:i + batch_size]
            stmts = []
            for e in chunk:
                stmts.append(
                    "INSERT OR REPLACE INTO graph_edges (fiscal_year, edge_id, source_id, target_id, edge_type, amount, tx_count, lod_tier, category, source_pdf_name, source_pdf_url) VALUES ("
                    f"{_sql_str(e['fiscal_year'])}, {_sql_str(e['edge_id'])}, {_sql_str(e['source_id'])}, {_sql_str(e['target_id'])}, "
                    f"{_sql_str(e['edge_type'])}, {e['amount']}, {e['tx_count']}, {e['lod_tier']}, "
                    f"{_sql_str(e['category'])}, {_sql_str(e['source_pdf_name'])}, {_sql_str(e['source_pdf_url'])});"
                )
            emit(stmts)

    # Batch 1: idempotent meta_years upsert (tables are recreated by 0001_init.sql)
    init_stmts = []
    for m in metas:
        init_stmts.append(
            "INSERT OR REPLACE INTO meta_years (fiscal_year, label, org_count, node_count, edge_count, total_income, total_expense) VALUES ("
            f"{_sql_str(m['fiscal_year'])}, {_sql_str(m['label'])}, {m['org_count']}, {m['node_count']}, {m['edge_count']}, {m['total_income']}, {m['total_expense']});"
        )
    if init_stmts:
        emit(init_stmts)

    node_map: Dict[Tuple[str, str], Dict[str, Any]] = {
        (str(n['fiscal_year']), str(n['node_id'])): n for n in all_nodes
    }
    edge_map: Dict[Tuple[str, str], Dict[str, Any]] = {
        (str(e['fiscal_year']), str(e['edge_id'])): e for e in all_edges
    }

    emitted_nodes: set[Tuple[str, str]] = set()
    emitted_edges: set[Tuple[str, str]] = set()

    # Wave 0: Self-contained MVP Core (parties + politicians + diet-linked/party/top orgs + affiliations + top flows)
    budget = max(0, int(mvp_write_budget))
    w0_node_keys: set[Tuple[str, str]] = set()
    w0_edge_keys: set[Tuple[str, str]] = set()

    def _add_w0_node(nk: Tuple[str, str]) -> bool:
        if nk in w0_node_keys or nk not in node_map:
            return nk in w0_node_keys
        if 2 * (len(w0_node_keys) + 1) + 4 * len(w0_edge_keys) > budget:
            return False
        w0_node_keys.add(nk)
        return True

    def _try_add_edge_to_w0(e: Dict[str, Any]) -> bool:
        fy = str(e['fiscal_year'])
        ek = (fy, str(e['edge_id']))
        if ek in w0_edge_keys:
            return True
        sk = (fy, str(e['source_id']))
        tk = (fy, str(e['target_id']))
        new_n = 0
        if sk in node_map and sk not in w0_node_keys:
            new_n += 1
        if tk in node_map and tk not in w0_node_keys and tk != sk:
            new_n += 1
        if 2 * (len(w0_node_keys) + new_n) + 4 * (len(w0_edge_keys) + 1) > budget:
            return False
        if sk in node_map:
            w0_node_keys.add(sk)
        if tk in node_map:
            w0_node_keys.add(tk)
        w0_edge_keys.add(ek)
        return True

    # 0-A: parties & politicians (R7 then R6)
    base_hub_keys = sorted(
        (nk for nk, nd in node_map.items() if nd.get('node_type') in ('party', 'politician')),
        key=lambda nk: (0 if nk[0] == 'R7' else 1, -int(node_map[nk].get('total_volume') or 0), nk[1]),
    )
    for nk in base_hub_keys:
        _add_w0_node(nk)

    # Identify diet-linked organizations, party HQ/fund orgs, and top 400 R7 / top 100 R6 orgs
    diet_linked_orgs: set[Tuple[str, str]] = set()
    for e in all_edges:
        if e.get('edge_type') != 'affiliation':
            continue
        fy = str(e['fiscal_year'])
        src = str(e.get('source_id') or '')
        tgt = str(e.get('target_id') or '')
        if src.startswith('pol:') and tgt.startswith('org:'):
            diet_linked_orgs.add((fy, tgt))
        elif tgt.startswith('pol:') and src.startswith('org:'):
            diet_linked_orgs.add((fy, src))

    mvp_org_candidates: set[Tuple[str, str]] = set(diet_linked_orgs)
    for nk, nd in node_map.items():
        if nk[1].startswith('org:') and nd.get('org_category') in ('政党', '政治資金団体'):
            mvp_org_candidates.add(nk)
    r7_top_orgs = sorted(
        (nk for nk in node_map if nk[0] == 'R7' and nk[1].startswith('org:')),
        key=lambda nk: (-int(node_map[nk].get('total_volume') or 0), nk[1]),
    )[:400]
    r6_top_orgs = sorted(
        (nk for nk in node_map if nk[0] == 'R6' and nk[1].startswith('org:')),
        key=lambda nk: (-int(node_map[nk].get('total_volume') or 0), nk[1]),
    )[:100]
    mvp_org_candidates.update(r7_top_orgs)
    mvp_org_candidates.update(r6_top_orgs)

    ordered_mvp_orgs = sorted(
        (nk for nk in mvp_org_candidates if nk in node_map),
        key=lambda nk: (
            0 if nk[0] == 'R7' else 1,
            0 if node_map[nk].get('org_category') in ('政党', '政治資金団体') else 1,
            0 if nk in diet_linked_orgs else 1,
            -int(node_map[nk].get('total_volume') or 0),
            nk[1],
        ),
    )
    for nk in ordered_mvp_orgs:
        _add_w0_node(nk)

    # Add affiliation edges between Wave 0 nodes
    aff_edges = sorted(
        (
            e for e in all_edges
            if e.get('edge_type') == 'affiliation'
            and (str(e['fiscal_year']), str(e['source_id'])) in w0_node_keys
            and (str(e['fiscal_year']), str(e['target_id'])) in w0_node_keys
        ),
        key=lambda e: (0 if str(e['fiscal_year']) == 'R7' else 1, -int(e.get('amount') or 0), str(e['edge_id'])),
    )
    for e in aff_edges:
        _try_add_edge_to_w0(e)

    # 0-B: Incident fund-flow & other_inc/other_exp edges for MVP orgs
    incident_by_org: Dict[Tuple[str, str], List[Tuple[int, int, str, Dict[str, Any]]]] = defaultdict(list)
    for e in all_edges:
        if e.get('edge_type') == 'affiliation':
            continue
        fy = str(e['fiscal_year'])
        src = str(e.get('source_id') or '')
        tgt = str(e.get('target_id') or '')
        amt = int(e.get('amount') or 0)
        eid = str(e['edge_id'])
        if src.startswith('other_inc:'):
            ok = (fy, f"org:{src.split(':', 1)[1]}")
            if ok in w0_node_keys:
                incident_by_org[ok].append((0, -amt, eid, e))
        elif tgt.startswith('other_exp:'):
            ok = (fy, f"org:{tgt.split(':', 1)[1]}")
            if ok in w0_node_keys:
                incident_by_org[ok].append((0, -amt, eid, e))
        else:
            if (fy, src) in w0_node_keys:
                incident_by_org[(fy, src)].append((1, -amt, eid, e))
            if (fy, tgt) in w0_node_keys and tgt != src:
                incident_by_org[(fy, tgt)].append((1, -amt, eid, e))

    org_edge_queues: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    max_q_len = 0
    for ok in ordered_mvp_orgs:
        if ok not in w0_node_keys:
            continue
        items = incident_by_org.get(ok)
        if not items:
            continue
        items.sort(key=lambda tup: (tup[0], tup[1], tup[2]))
        org_edge_queues[ok] = [tup[3] for tup in items]
        if len(items) > max_q_len:
            max_q_len = len(items)

    # Give top 250 MVP orgs their first 15 flows/other_*, then round-robin to fill Wave 0 budget
    active_mvp_orgs = [ok for ok in ordered_mvp_orgs if ok in org_edge_queues]
    for ok in active_mvp_orgs[:250]:
        for e in org_edge_queues[ok][:15]:
            _try_add_edge_to_w0(e)

    if active_mvp_orgs and max_q_len > 0:
        for r_idx in range(max_q_len):
            added_any = False
            budget_full = False
            for ok in active_mvp_orgs:
                q = org_edge_queues[ok]
                if r_idx < len(q):
                    if _try_add_edge_to_w0(q[r_idx]):
                        added_any = True
                    elif 2 * len(w0_node_keys) + 4 * len(w0_edge_keys) + 4 > budget:
                        budget_full = True
                        break
            if budget_full or not added_any:
                break

    if w0_node_keys:
        _emit_nodes([node_map[nk] for nk in w0_node_keys])
        emitted_nodes.update(w0_node_keys)
    if w0_edge_keys:
        _emit_edges([edge_map[ek] for ek in w0_edge_keys])
        emitted_edges.update(w0_edge_keys)

    # Waves 1..3: Interleave remaining edges in 2,500-edge slices with their endpoint nodes
    def _rem_edge_priority(e: Dict[str, Any]) -> Tuple[int, int, str, str]:
        lod = int(e.get('lod_tier') or 3)
        fy = str(e['fiscal_year'])
        src = str(e.get('source_id') or '')
        tgt = str(e.get('target_id') or '')
        if lod == 1 or fy == 'R6' or src.startswith('other_inc:') or tgt.startswith('other_exp:'):
            wave = 0
        elif lod == 2:
            wave = 1
        else:
            wave = 2
        return (wave, -int(e.get('amount') or 0), fy, str(e['edge_id']))

    remaining_edges = sorted(
        (edge_map[ek] for ek in edge_map if ek not in emitted_edges),
        key=_rem_edge_priority,
    )
    edge_slice_size = 2500
    for i in range(0, len(remaining_edges), edge_slice_size):
        eslice = remaining_edges[i:i + edge_slice_size]
        needed_nodes: List[Dict[str, Any]] = []
        for e in eslice:
            fy = str(e['fiscal_year'])
            for nid_col in ('source_id', 'target_id'):
                nk = (fy, str(e[nid_col]))
                if nk in node_map and nk not in emitted_nodes:
                    emitted_nodes.add(nk)
                    needed_nodes.append(node_map[nk])
        if needed_nodes:
            _emit_nodes(needed_nodes)
        _emit_edges(eslice)
        for e in eslice:
            emitted_edges.add((str(e['fiscal_year']), str(e['edge_id'])))

    remaining_isolated = [node_map[nk] for nk in node_map if nk not in emitted_nodes]
    if remaining_isolated:
        _emit_nodes(remaining_isolated)
        emitted_nodes.update((str(n['fiscal_year']), str(n['node_id'])) for n in remaining_isolated)

    assert len(emitted_nodes) == len(all_nodes), f'Node mismatch: {len(emitted_nodes)} != {len(all_nodes)}'
    assert len(emitted_edges) == len(all_edges), f'Edge mismatch: {len(emitted_edges)} != {len(all_edges)}'

    return files


STATIC_NODE_COLS = [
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
    'prefecture',
    'occupation',
    'diet_member_id',
    'house',
    'source_pdf_name',
    'source_pdf_url',
]

STATIC_EDGE_COLS = [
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
]

STATIC_SEARCH_COLS = [
    'node_id',
    'node_type',
    'label',
    'party_name',
    'color',
    'x',
    'y',
    'size',
    'total_volume',
    'lod_tier',
    'prefecture',
]

DEFAULT_MAX_STATIC_CHUNK_BYTES = 20 * 1024 * 1024
CLOUDFLARE_MAX_ASSET_BYTES = 25 * 1024 * 1024


def _json_utf8_bytes(payload: Any) -> int:
    return len(json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))


def _split_rows_by_utf8_budget(rows: Sequence[Any], row_budget: int) -> List[List[Any]]:
    """シリアライズ後の UTF-8 バイト長が row_budget 以下になるよう配列チャンクへ分割する。"""
    if not rows:
        return []
    budget = max(1, int(row_budget))
    chunks: List[List[Any]] = []
    current: List[Any] = []
    current_bytes = 2  # '[]'
    for row in rows:
        item_bytes = _json_utf8_bytes(row)
        added = item_bytes + (1 if current else 0)
        if current and current_bytes + added > budget:
            chunks.append(current)
            current = [row]
            current_bytes = 2 + item_bytes
        else:
            current.append(row)
            current_bytes += added
    if current:
        chunks.append(current)
    return chunks


def _atomic_write_json(path: str, payload: Any) -> int:
    """UTF-8 JSONを一時ファイル経由でアトミックに書き出し、ファイルサイズ(bytes)を返す。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = f'{path}.tmp'
    with open(tmp_path, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(payload, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp_path, path)
    return os.path.getsize(path)


def write_static_snapshots(
    metas: List[Dict[str, Any]],
    all_nodes: List[Dict[str, Any]],
    all_edges: List[Dict[str, Any]],
    static_dir: str,
    target: str,
    anonymize_individuals: bool,
    max_chunk_bytes: int = DEFAULT_MAX_STATIC_CHUNK_BYTES,
) -> List[str]:
    """Workers Static Assets 配信用のコンパクト JSON スナップショット群を出力する。"""
    os.makedirs(static_dir, exist_ok=True)
    for fn in os.listdir(static_dir):
        if fn.endswith('.json') or fn.endswith('.json.tmp'):
            os.remove(os.path.join(static_dir, fn))

    written_files: List[Dict[str, Any]] = []
    written_paths: List[str] = []

    def emit_json(filename: str, payload: Any) -> None:
        out_path = os.path.join(static_dir, filename)
        size_bytes = _atomic_write_json(out_path, payload)
        if size_bytes >= CLOUDFLARE_MAX_ASSET_BYTES:
            raise RuntimeError(
                f'[FAIL-FAST] Static asset {filename} is {size_bytes:,} bytes '
                f'(>= {CLOUDFLARE_MAX_ASSET_BYTES:,} bytes Cloudflare limit)'
            )
        written_files.append({'name': filename, 'bytes': size_bytes})
        written_paths.append(out_path)

    # 1. meta.json (GET /api/meta 互換)
    years_sorted = sorted(metas, key=lambda m: str(m['fiscal_year']), reverse=True)
    party_agg: Dict[Tuple[str, str], List[int]] = {}
    for n in all_nodes:
        if n.get('node_type') == 'organization' and n.get('party_name'):
            key = (str(n['party_name']), str(n.get('color', '#64748B')))
            bucket = party_agg.get(key)
            vol = int(n.get('total_volume') or 0)
            if bucket is None:
                party_agg[key] = [1, vol]
            else:
                bucket[0] += 1
                bucket[1] += vol

    parties_list = [
        {
            'party_name': pname,
            'color': color,
            'node_count': counts[0],
            'volume': counts[1],
        }
        for (pname, color), counts in sorted(
            party_agg.items(),
            key=lambda kv: (-kv[1][1], kv[0][0]),
        )
    ]
    emit_json('meta.json', {'years': years_sorted, 'parties': parties_list})

    # Group by fiscal_year, excluding other_income / other_expense (CR-FM-08)
    nodes_by_fy: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for n in all_nodes:
        if n.get('node_type') in ('other_income', 'other_expense'):
            continue
        nodes_by_fy[str(n['fiscal_year'])].append(n)

    edges_by_fy: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for e in all_edges:
        src = str(e.get('source_id') or '')
        tgt = str(e.get('target_id') or '')
        if src.startswith('other_inc:') or tgt.startswith('other_exp:'):
            continue
        edges_by_fy[str(e['fiscal_year'])].append(e)

    # 2. Per-year Tier 1 / Tier 2 graph snapshots + all-node search index
    for m in years_sorted:
        fy = str(m['fiscal_year'])
        fy_nodes = nodes_by_fy.get(fy, [])
        fy_edges = edges_by_fy.get(fy, [])

        for lod in (1, 2):
            tier_nodes = sorted(
                (n for n in fy_nodes if int(n.get('lod_tier') or 3) == lod),
                key=lambda n: (-int(n.get('total_volume') or 0), str(n['node_id'])),
            )
            tier_edges = sorted(
                (e for e in fy_edges if int(e.get('lod_tier') or 3) == lod),
                key=lambda e: (-int(e.get('amount') or 0), str(e['edge_id'])),
            )
            node_tuples = [[n[c] for c in STATIC_NODE_COLS] for n in tier_nodes]
            edge_tuples = [[e[c] for c in STATIC_EDGE_COLS] for e in tier_edges]
            full_graph = {
                'fiscal_year': fy,
                'lod': lod,
                'node_cols': STATIC_NODE_COLS,
                'nodes': node_tuples,
                'edge_cols': STATIC_EDGE_COLS,
                'edges': edge_tuples,
            }
            if _json_utf8_bytes(full_graph) <= max_chunk_bytes:
                emit_json(f'graph_{fy}_t{lod}.json', full_graph)
            else:
                graph_overhead = _json_utf8_bytes({
                    'fiscal_year': fy,
                    'lod': lod,
                    'node_cols': STATIC_NODE_COLS,
                    'nodes': [],
                    'edge_cols': STATIC_EDGE_COLS,
                    'edges': [],
                })
                row_budget = max(1, max_chunk_bytes - graph_overhead)
                node_chunks = _split_rows_by_utf8_budget(node_tuples, row_budget)
                edge_chunks = _split_rows_by_utf8_budget(edge_tuples, row_budget)
                part_specs: List[Tuple[List[Any], List[Any]]] = (
                    [(nc, []) for nc in node_chunks] + [([], ec) for ec in edge_chunks]
                )
                part_filenames: List[str] = []
                for idx, (pn, pe) in enumerate(part_specs, start=1):
                    p_name = f'graph_{fy}_t{lod}_p{idx}.json'
                    emit_json(
                        p_name,
                        {
                            'fiscal_year': fy,
                            'lod': lod,
                            'node_cols': STATIC_NODE_COLS,
                            'nodes': pn,
                            'edge_cols': STATIC_EDGE_COLS,
                            'edges': pe,
                        },
                    )
                    part_filenames.append(p_name)
                emit_json(
                    f'graph_{fy}_t{lod}.json',
                    {
                        'fiscal_year': fy,
                        'lod': lod,
                        'chunks': part_filenames,
                    },
                )

        all_sorted_nodes = sorted(
            fy_nodes,
            key=lambda n: (-int(n.get('total_volume') or 0), str(n['node_id'])),
        )
        search_tuples = [[n[c] for c in STATIC_SEARCH_COLS] for n in all_sorted_nodes]
        full_search = {
            'fiscal_year': fy,
            'cols': STATIC_SEARCH_COLS,
            'rows': search_tuples,
        }
        if _json_utf8_bytes(full_search) <= max_chunk_bytes:
            emit_json(f'search_{fy}_all.json', full_search)
        else:
            search_overhead = _json_utf8_bytes({
                'fiscal_year': fy,
                'cols': STATIC_SEARCH_COLS,
                'rows': [],
            })
            row_chunks = _split_rows_by_utf8_budget(search_tuples, max(1, max_chunk_bytes - search_overhead))
            part_filenames = []
            for idx, pr in enumerate(row_chunks, start=1):
                p_name = f'search_{fy}_all_p{idx}.json'
                emit_json(
                    p_name,
                    {
                        'fiscal_year': fy,
                        'cols': STATIC_SEARCH_COLS,
                        'rows': pr,
                    },
                )
                part_filenames.append(p_name)
            emit_json(
                f'search_{fy}_all.json',
                {
                    'fiscal_year': fy,
                    'chunks': part_filenames,
                },
            )

    # 3. manifest.json
    emit_json(
        'manifest.json',
        {
            'target': target,
            'anonymize_individuals': anonymize_individuals,
            'years': [str(m['fiscal_year']) for m in years_sorted],
            'files': written_files,
        },
    )
    return written_paths


def main():
    parser = argparse.ArgumentParser(description='Giin公開DBからFundMesh D1用SQLバッチ・静的スナップショットを生成')
    parser.add_argument(
        '--giin-dir',
        default=None,
        help='Giin（データ基盤）ディレクトリパス（未指定時は環境変数 GIIN_DIR または兄弟フォルダ ../Giin）',
    )
    parser.add_argument('--db', default=None, help='Giin公開SQLite DBパス（未指定時は <giin-dir>/data/political_funds_public.db）')
    parser.add_argument('--palette', default=None, help='party_colors.js パス（未指定時は <giin-dir>/party_colors.js）')
    parser.add_argument('--target', choices=['local', 'public'], default='public', help='出力ターゲット (local=実名, public=全個人匿名)')
    parser.add_argument('--out-dir', default=None, help='SQLバッチ出力先ディレクトリ')
    parser.add_argument('--static-dir', default=None, help='静的JSONスナップショット出力先ディレクトリ（未指定時は public/data）')
    parser.add_argument('--static-only', action='store_true', help='SQLバッチを生成せず静的JSONスナップショットのみ出力する')
    parser.add_argument('--years', default='R7,R6', help='対象年度カンマ区切り')
    args = parser.parse_args()

    db_path, palette_path = resolve_giin_paths(args.giin_dir, args.db, args.palette)
    if not os.path.exists(db_path):
        print(
            f'[エラー] 公開DBが見つかりません: {db_path}\n'
            '環境変数 GIIN_DIR、--giin-dir、または --db で正しいパスを指定してください。',
            file=sys.stderr,
        )
        sys.exit(1)

    palette_colors = load_giin_party_colors(palette_path)
    anonymize_individuals = args.target == 'public'
    out_dir = args.out_dir or os.path.join(BASE_DIR, 'migrations', f'seed_batches_{args.target}')
    static_dir = args.static_dir or os.path.join(BASE_DIR, 'public', 'data')

    conn = sqlite3.connect(db_path)
    metas, all_nodes, all_edges = [], [], []
    try:
        for fy in [y.strip() for y in args.years.split(',') if y.strip()]:
            meta, nodes, edges = build_graph_for_year(
                conn,
                fy,
                anonymize_individuals=anonymize_individuals,
                palette_colors=palette_colors,
            )
            metas.append(meta)
            all_nodes.extend(nodes)
            all_edges.extend(edges)
            print(f'[{fy}][{args.target}] orgs={meta["org_count"]}, nodes={meta["node_count"]}, edges={meta["edge_count"]}, inc={meta["total_income"]:,}, exp={meta["total_expense"]:,}')
    finally:
        conn.close()

    sql_count = 0
    if not args.static_only:
        files = write_sql_batches(metas, all_nodes, all_edges, out_dir)
        sql_count = len(files)
        manifest_path = os.path.join(out_dir, 'manifest.json')
        with open(manifest_path, 'w', encoding='utf-8') as f:
            json.dump(
                {
                    'target': args.target,
                    'anonymize_individuals': anonymize_individuals,
                    'years': [m['fiscal_year'] for m in metas],
                    'total_nodes': len(all_nodes),
                    'total_edges': len(all_edges),
                    'batch_count': sql_count,
                    'batch_size': 500,
                },
                f,
                ensure_ascii=False,
                indent=2,
            )

    static_files = write_static_snapshots(
        metas,
        all_nodes,
        all_edges,
        static_dir=static_dir,
        target=args.target,
        anonymize_individuals=anonymize_individuals,
    )
    total_static_bytes = sum(os.path.getsize(p) for p in static_files)

    summary_path = os.path.join(BASE_DIR, 'src', 'data', 'meta_summary.json')
    os.makedirs(os.path.dirname(summary_path), exist_ok=True)
    with open(summary_path, 'w', encoding='utf-8') as f:
        json.dump({'years': metas}, f, ensure_ascii=False, indent=2)
    print(
        f'[完了] target={args.target}, anonymize_individuals={anonymize_individuals}, '
        f'SQLバッチ={sql_count}ファイル ({out_dir}), '
        f'静的JSON={len(static_files)}ファイル / {total_static_bytes / 1024 / 1024:.2f} MB ({static_dir}), '
        f'total_nodes={len(all_nodes)}, total_edges={len(all_edges)}'
    )


if __name__ == '__main__':
    main()
