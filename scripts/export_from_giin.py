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
import shutil
import sqlite3
import stat
import sys
import time
from collections import defaultdict
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import keys as fm_keys
import d1_ledger

BASE_DIR = os.path.dirname(_SCRIPT_DIR)
DEFAULT_OUT_DIR = os.path.join(BASE_DIR, 'migrations', 'seed_batches')

# 4-band layout X ranges (left bands + center + unified right band ordered by income & edge count)
BAND_LEFT_SINGLE = (-11880.0, -7392.0)
BAND_LEFT_MULTI = (-7128.0, -5544.0)
BAND_CENTER = (-5280.0, 5280.0)
BAND_RIGHT = (5544.0, 21120.0)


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
    'org_politician_links',
    'org_party_links',
    'reports',
    'income_lines',
    'expense_lines',
    'entities',
    'unique_entity_redirects',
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
    """Load unique_entity_redirects and metadata from SSoT public DB entities."""
    redirect_map: Dict[str, str] = {}
    entity_meta: Dict[str, Dict[str, str]] = {}

    redir_cols = _table_columns(conn, 'unique_entity_redirects')
    if {'old_unique_entity_id', 'new_unique_entity_id'}.issubset(redir_cols):
        for r in conn.execute('SELECT old_unique_entity_id, new_unique_entity_id FROM unique_entity_redirects').fetchall():
            old_id = (r['old_unique_entity_id'] or '').strip()
            new_id = (r['new_unique_entity_id'] or '').strip()
            if old_id and new_id and old_id != new_id:
                redirect_map[old_id] = new_id

    ent_cols = _table_columns(conn, 'entities')
    if {'unique_entity_id', 'entity_type', 'canonical_name'}.issubset(ent_cols):
        has_pref = 'prefecture' in ent_cols
        has_occ = 'occupation' in ent_cols
        sel = [
            'unique_entity_id',
            'entity_type',
            'canonical_name',
            'prefecture' if has_pref else "'' AS prefecture",
            'occupation' if has_occ else "'' AS occupation",
        ]
        for r in conn.execute(f'SELECT {", ".join(sel)} FROM entities').fetchall():
            uid = (r['unique_entity_id'] or '').strip()
            if not uid:
                continue
            entity_meta[uid] = {
                'entity_type': (r['entity_type'] or '').strip(),
                'canonical_name': (r['canonical_name'] or '').strip(),
                'prefecture': (r['prefecture'] or '').strip(),
                'occupation': (r['occupation'] or '').strip(),
            }

    return redirect_map, entity_meta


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
    if kind_hint == '政治団体' or (eid and (eid.startswith('D') or etype in ('political_org', 'party'))):
        return 'political_org'
    return 'corp'


def apply_five_band_layout(
    nodes: Dict[str, Dict[str, Any]],
    edges: Dict[str, Dict[str, Any]],
    org_pol_map: Dict[str, List[Dict[str, Any]]],
    party_uid_by_name: Dict[str, str],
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
        pn['size'] = _log_size(pn['total_volume'], 30.8, 57.2, 3e9)
        party_lanes[pn['party_name'] or '無所属'] = (cy, y_min, y_max)

    # Place politicians within their party's vertical lane (Center column)
    for pname, plist in pols_by_party.items():
        plist.sort(key=lambda n: -n['total_volume'])
        cy, y_min, y_max = party_lanes.get(pname, (0.0, -90.0, 90.0))
        half_h = max(40.0, (y_max - y_min) * 0.44)
        for idx, pn in enumerate(plist):
            ang = idx * 2.399963229728653  # golden angle
            frac = math.sqrt((idx + 1) / max(1, len(plist)))
            pn['x'] = round(max(-3168.0, min(3168.0, math.cos(ang) * 2970.0 * frac)), 2)
            pn['y'] = round(max(y_min + 12.0, min(y_max - 12.0, cy + math.sin(ang) * half_h * frac)), 2)
            pn['size'] = _log_size(pn['total_volume'], 14.3, 29.7, 5e8)

    # Place organizations within their linked politician/party lane (Center column)
    orgs_by_anchor: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for on in org_nodes:
        pols = org_pol_map.get(on['node_id'], [])
        if pols:
            anchor_id = str(pols[0]['unique_entity_id'])
        else:
            pname = on['party_name'] or '無所属'
            anchor_id = party_uid_by_name.get(pname) or party_uid_by_name.get('無所属', '')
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
            on['x'] = round(max(-4488.0, min(4488.0, ax + math.cos(ang) * r * 6.6)), 2)
            on['y'] = round(max(y_min + 10.0, min(y_max - 10.0, ay + math.sin(ang) * min(r, (y_max - y_min) * 0.46))), 2)
            on['size'] = _log_size(on['total_volume'], 11.0, 35.2, 5e8)

    # Place donors (Left), dual-role (Center), and recipients (Right) at amount-weighted centroid Y
    neighbor_orgs: Dict[str, List[Tuple[float, float, int]]] = defaultdict(list)
    income_edge_count: Dict[str, int] = defaultdict(int)
    expense_edge_count: Dict[str, int] = defaultdict(int)
    for e in edges.values():
        if e['edge_type'] == 'income':
            income_edge_count[e['source_id']] += 1
            tgt = nodes.get(e['target_id'])
            if tgt is not None and tgt['node_type'] == 'organization':
                neighbor_orgs[e['source_id']].append((tgt['x'], tgt['y'], e['amount']))
        elif e['edge_type'] == 'expense':
            expense_edge_count[e['target_id']] += 1
            src = nodes.get(e['source_id'])
            if src is not None and src['node_type'] == 'organization':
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
        jitter_x = math.cos(ang) * 495.0
        jitter_y = math.sin(ang) * 45.0
        vol_ratio = min(1.0, math.log10(max(10_000, n['total_volume'])) / 9.0)  # 0..1

        if n['node_type'] == 'other_income':
            n['size'] = _log_size(n['total_volume'], 6.2, 15.4, 3e8)
            n['x'] = round(-6072.0 + math.cos(ang) * 198.0, 2)
            n['y'] = round(cy + math.sin(ang) * 18.0, 2)
            left_multi_nodes.append(n)
        elif n['node_type'] == 'other_expense':
            n['size'] = _log_size(n['total_volume'], 6.2, 15.4, 3e8)
            n['x'] = round(6072.0 + math.cos(ang) * 198.0, 2)
            n['y'] = round(cy + math.sin(ang) * 18.0, 2)
            right_nodes.append(n)
        else:
            if n['node_type'] == 'corp':
                n['size'] = _log_size(n['total_volume'], 7.0, 20.9, 2e8)
            else:
                n['size'] = _log_size(n['total_volume'], 4.4, 12.1, 1e7)

            is_political_org = (n.get('org_category') or '') == '政治団体'
            is_pure_funder = (not is_political_org) and n['total_out'] > 0 and n['total_in'] == 0
            is_pure_recipient = (not is_political_org) and n['total_in'] > 0 and n['total_out'] == 0
            if is_pure_funder:
                if income_edge_count.get(nid, 0) == 1:
                    base_x = -11352.0 + vol_ratio * 3432.0
                    n['x'] = round(max(-11616.0, min(-7656.0, base_x + jitter_x)), 2)
                    n['y'] = round(cy + jitter_y, 2)
                    left_single_nodes.append(n)
                else:
                    base_x = -6864.0 + vol_ratio * 1056.0
                    n['x'] = round(max(-6996.0, min(-5676.0, base_x + jitter_x * 0.45)), 2)
                    n['y'] = round(cy + jitter_y, 2)
                    left_multi_nodes.append(n)
            elif is_pure_recipient:
                # New Layer 4 (BAND_RIGHT): higher income further left; ties broken by higher edge count further left
                inc_log = math.log10(max(1_000, int(n['total_in'])))
                inc_ratio = (min(9.0, max(3.0, inc_log)) - 3.0) / 6.0
                deg = max(1, expense_edge_count.get(nid, 1))
                deg_ratio = min(1.0, math.log10(deg) / 2.0)
                base_x = 20724.0 - inc_ratio * 13640.0 - deg_ratio * 1364.0
                n['x'] = round(max(5676.0, min(20944.0, base_x + math.cos(ang) * 20.0)), 2)
                n['y'] = round(cy + jitter_y, 2)
                right_nodes.append(n)
            else:
                # Political orgs (even single-sided) and dual-role nodes stay in Center column
                side = -1.0 if n['total_out'] >= n['total_in'] else 1.0
                base_cx = 3894.0 if is_political_org else 4488.0
                n['x'] = round(side * (base_cx + abs(math.cos(ang)) * 561.0), 2)
                n['y'] = round(cy + jitter_y * 0.6, 2)
                center_nodes.append(n)

    def _pack_non_overlapping(
        col_nodes: List[Dict[str, Any]],
        min_x: float,
        max_x: float,
        y_bounds_fn: Optional[Callable[[Dict[str, Any]], Optional[Tuple[float, float]]]] = None,
    ) -> None:
        """Tier1-2は空間ハッシュ非重なり配置(76x76セル・O(1))、Tier3は軽量セル密度分散(16回探索・O(1))で高速配置する。"""
        if not col_nodes:
            return
        cell_size = 76.0  # >= max non-party min_d (36 + 36 + 3.5 = 75.5) so 3x3 check is exact
        pad = 3.5
        t3_cell = 36.0
        floor = math.floor
        cos = math.cos
        sin = math.sin
        sqrt = math.sqrt
        golden = 2.399963229728653

        t12_nodes = [nd for nd in col_nodes if int(nd.get('lod_tier') or 3) in (1, 2)]
        t3_nodes = [nd for nd in col_nodes if int(nd.get('lod_tier') or 3) not in (1, 2)]
        t12_nodes.sort(
            key=lambda nd: (
                0 if nd.get('node_type') == 'party' else 1,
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

            step = max(r * 1.8, 26.0)
            max_probes = 1400
            strict_y_limit = 350

            best_x, best_y = x0, y0
            best_ov = 10 ** 9
            base_ang = _stable_angle(nd['node_id'])

            for k in range(max_probes + 1):
                if k == 0:
                    cx, cy = x0, y0
                else:
                    rad = step * sqrt(k) if k <= 500 else step * sqrt(500) + (k - 500) * 4.0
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

            if r > 36.0:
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
                    rad = 40.0 * sqrt(k)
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

    # Load formal party names, colors, and dedicated party unique_entity_id from parties table
    formal_party_map = dict(PARTY_FORMAL_NAMES)
    party_color_map = dict(palette_colors if palette_colors is not None else PARTY_COLORS)
    if not party_color_map:
        raise RuntimeError("[FAIL-FAST] Empty party_color_map in build_graph_for_year().")
    cols = {r[1] for r in conn.execute('PRAGMA table_info(parties)').fetchall()}
    has_color = 'color_hex' in cols
    full_col = 'official_name' if 'official_name' in cols else ('party_full_name' if 'party_full_name' in cols else None)
    select_fields = ['unique_entity_id', 'party_name']
    if full_col:
        select_fields.append(f'{full_col} AS party_full_name')
    if has_color:
        select_fields.append('color_hex')
    select_cols = ', '.join(select_fields)

    redirect_map, entity_meta = _load_entity_resolution_maps(conn)
    party_uid_by_name: Dict[str, str] = {}
    for pr in conn.execute(f'SELECT {select_cols} FROM parties').fetchall():
        p_uid = _resolve_eid(pr['unique_entity_id'], redirect_map)
        short = (pr['party_name'] or '').strip()
        full = (pr['party_full_name'] or '').strip() if full_col else ''
        if short and p_uid:
            if not fm_keys.is_valid_entity_id(p_uid):
                raise ValueError(f"[FAIL-FAST] Invalid parties.unique_entity_id for {short!r}: {p_uid!r}")
            party_uid_by_name[short] = p_uid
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

    def get_party_uid(short_name: str) -> str:
        s = (short_name or '').strip() or '無所属'
        uid = party_uid_by_name.get(s) or party_uid_by_name.get('無所属')
        if not uid:
            raise ValueError(f"[FAIL-FAST] Party {s!r} not registered in parties table")
        return uid

    # 1. Reports & orgs for this fiscal year (keyed by org unique_entity_id)
    reports = conn.execute(
        '''SELECT r.report_uid, r.org_unique_entity_id, r.fiscal_year,
                  COALESCE(r.income_current_year, 0) AS inc_curr,
                  COALESCE(r.total_expense, 0) AS exp_tot,
                  COALESCE(NULLIF(r.org_source_pdf_name, ''), NULLIF(o.org_source_pdf_name, ''), r.source_pdf_name, o.source_pdf_name, '') AS src_pdf,
                  COALESCE(r.pdf_url, '') AS src_pdf_url,
                  o.org_name, COALESCE(o.org_category, '') AS org_category,
                  COALESCE(pf.pref_name, '') AS pref_name
           FROM reports r
           JOIN organizations o ON o.unique_entity_id = r.org_unique_entity_id
           LEFT JOIN prefectures pf ON pf.pref_code = o.pref_code
           WHERE r.fiscal_year = ?''',
        (fy,),
    ).fetchall()

    # Sum itemized income & expense per org unique_entity_id
    inc_rows = conn.execute(
        '''SELECT r.org_unique_entity_id, i.donor_unique_entity_id, i.donor_type, i.payer_name,
                  i.is_other_aggregate,
                  COALESCE(NULLIF(i.payer_prefecture, ''), '不明') AS pref,
                  COALESCE(NULLIF(i.occupation_category, ''), 'その他・不明') AS occ,
                  COALESCE(NULLIF(i.payer_occupation, ''), NULLIF(i.occupation_category, ''), '職業未記載') AS occ_raw,
                  COALESCE(NULLIF(i.org_source_pdf_name, ''), NULLIF(r.org_source_pdf_name, ''), i.source_pdf_name, r.source_pdf_name, '') AS src_pdf,
                  COALESCE(r.pdf_url, '') AS src_pdf_url,
                  SUM(i.amount) AS amt, COUNT(*) AS cnt, MAX(r.report_uid) AS report_uid
           FROM income_lines i
           JOIN reports r ON r.report_uid = i.report_uid
           WHERE r.fiscal_year = ? AND i.amount > 0
           GROUP BY r.org_unique_entity_id, i.donor_unique_entity_id, i.donor_type, i.is_other_aggregate''',
        (fy,),
    ).fetchall()

    exp_rows = conn.execute(
        '''SELECT r.org_unique_entity_id, e.recipient_type, e.recipient_org_unique_entity_id,
                  e.payee_unique_entity_id, e.payee_name, e.is_other_aggregate,
                  COALESCE(NULLIF(e.payee_prefecture, ''), '不明') AS pref,
                  COALESCE(NULLIF(e.expense_group, ''), '') AS exp_group,
                  COALESCE(NULLIF(e.category, ''), '') AS cat,
                  COALESCE(NULLIF(e.org_source_pdf_name, ''), NULLIF(r.org_source_pdf_name, ''), e.source_pdf_name, r.source_pdf_name, '') AS src_pdf,
                  COALESCE(r.pdf_url, '') AS src_pdf_url,
                  SUM(e.amount) AS amt, COUNT(*) AS cnt, MAX(r.report_uid) AS report_uid
           FROM expense_lines e
           JOIN reports r ON r.report_uid = e.report_uid
           WHERE r.fiscal_year = ? AND e.amount > 0
           GROUP BY r.org_unique_entity_id, e.recipient_type, e.recipient_org_unique_entity_id,
                    e.payee_unique_entity_id, e.is_other_aggregate,
                    COALESCE(NULLIF(e.expense_group, ''), ''), COALESCE(NULLIF(e.category, ''), '')''',
        (fy,),
    ).fetchall()

    inc_by_org: Dict[str, List[sqlite3.Row]] = defaultdict(list)
    inc_sum_by_org: Dict[str, int] = defaultdict(int)
    for r in inc_rows:
        org_uid = _resolve_eid(r['org_unique_entity_id'], redirect_map)
        inc_by_org[org_uid].append(r)
        if not int(r['is_other_aggregate'] or 0):
            inc_sum_by_org[org_uid] += int(r['amt'])

    exp_by_org: Dict[str, List[sqlite3.Row]] = defaultdict(list)
    exp_sum_by_org: Dict[str, int] = defaultdict(int)
    for r in exp_rows:
        org_uid = _resolve_eid(r['org_unique_entity_id'], redirect_map)
        exp_by_org[org_uid].append(r)
        if not int(r['is_other_aggregate'] or 0):
            exp_sum_by_org[org_uid] += int(r['amt'])

    # Aggregate report totals per org_unique_entity_id
    org_meta: Dict[str, Dict[str, Any]] = {}
    for r in reports:
        org_uid = _resolve_eid(r['org_unique_entity_id'], redirect_map)
        if not fm_keys.is_valid_entity_id(org_uid):
            raise ValueError(f"[FAIL-FAST] Invalid org_unique_entity_id in reports: {org_uid!r}")
        clean_name = normalize_org_name(r['org_name']) or r['org_name']
        cat = r['org_category'] or ''
        rep_uid = int(r['report_uid'])
        rep_vol = int(r['inc_curr']) + int(r['exp_tot'])
        if org_uid not in org_meta:
            org_meta[org_uid] = {
                'org_uid': org_uid,
                'report_uid': rep_uid,
                'best_rep_vol': rep_vol,
                'org_name': clean_name,
                'org_category': cat,
                'pref_name': r['pref_name'],
                'inc_curr': 0,
                'exp_tot': 0,
                'src_pdf': r['src_pdf'],
                'src_pdf_url': r['src_pdf_url'],
            }
        else:
            if rep_vol > org_meta[org_uid]['best_rep_vol']:
                org_meta[org_uid]['report_uid'] = rep_uid
                org_meta[org_uid]['best_rep_vol'] = rep_vol
            if org_meta[org_uid]['org_category'] in ('', 'その他の政治団体') and cat and cat != 'その他の政治団体':
                org_meta[org_uid]['org_category'] = cat
        org_meta[org_uid]['inc_curr'] += int(r['inc_curr'])
        org_meta[org_uid]['exp_tot'] += int(r['exp_tot'])
        if not org_meta[org_uid]['src_pdf'] and r['src_pdf']:
            org_meta[org_uid]['src_pdf'] = r['src_pdf']
        if not org_meta[org_uid]['src_pdf_url'] and r['src_pdf_url']:
            org_meta[org_uid]['src_pdf_url'] = r['src_pdf_url']

    # Filter out organizations where BOTH income AND expense are 0
    active_orgs: Dict[str, Dict[str, Any]] = {}
    for org_uid, om in org_meta.items():
        eff_inc = max(om['inc_curr'], inc_sum_by_org.get(org_uid, 0))
        eff_exp = max(om['exp_tot'], exp_sum_by_org.get(org_uid, 0))
        if eff_inc <= 0 and eff_exp <= 0:
            continue
        om['eff_inc'] = eff_inc
        om['eff_exp'] = eff_exp
        om['volume'] = eff_inc + eff_exp
        om['unique_entity_id'] = org_uid
        active_orgs[org_uid] = om

    # Load org -> party and org -> politician links
    org_party_map: Dict[str, List[str]] = defaultdict(list)
    for r in conn.execute(
        '''SELECT opl.org_unique_entity_id, pt.party_name
           FROM org_party_links opl
           JOIN parties pt ON pt.unique_entity_id = opl.party_unique_entity_id
           ORDER BY opl.is_headquarters DESC'''
    ).fetchall():
        org_uid = _resolve_eid(r['org_unique_entity_id'], redirect_map)
        if org_uid in active_orgs and r['party_name'] not in org_party_map[org_uid]:
            org_party_map[org_uid].append(r['party_name'])

    org_pol_map: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    org_pol_seen: Dict[str, set[str]] = defaultdict(set)
    pol_info: Dict[str, Dict[str, Any]] = {}
    for r in conn.execute(
        '''SELECT opol.org_unique_entity_id, p.unique_entity_id AS pol_uid, p.diet_member_id,
                  p.name, p.house, p.party, COALESCE(pf.pref_name, '') AS pref_name
           FROM org_politician_links opol
           JOIN politicians p ON p.unique_entity_id = opol.politician_unique_entity_id
           LEFT JOIN prefectures pf ON pf.pref_code = p.pref_code
           WHERE opol.fiscal_year = ?
           GROUP BY opol.org_unique_entity_id, p.unique_entity_id''',
        (fy,),
    ).fetchall():
        org_uid = _resolve_eid(r['org_unique_entity_id'], redirect_map)
        if org_uid not in active_orgs:
            continue
        pol_uid = _resolve_eid(r['pol_uid'], redirect_map)
        if not fm_keys.is_valid_entity_id(pol_uid):
            raise ValueError(f"[FAIL-FAST] Invalid politician unique_entity_id: {pol_uid!r}")
        if pol_uid in org_pol_seen[org_uid]:
            continue
        org_pol_seen[org_uid].add(pol_uid)
        p_obj = {
            'unique_entity_id': pol_uid,
            'diet_member_id': r['diet_member_id'] or '',
            'name': r['name'],
            'house': r['house'] or '',
            'party': r['party'] or '無所属',
            'pref_name': r['pref_name'] or '',
        }
        pol_info[pol_uid] = p_obj
        org_pol_map[org_uid].append(p_obj)
        if p_obj['party'] and p_obj['party'] not in org_party_map[org_uid]:
            org_party_map[org_uid].append(p_obj['party'])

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
                'report_uid': int(kwargs.get('report_uid', 0) or 0),
            }
        else:
            n = nodes[nid]
            n['lod_tier'] = min(n['lod_tier'], kwargs.get('lod_tier', 3))
            if not n['report_uid'] and kwargs.get('report_uid'):
                n['report_uid'] = int(kwargs['report_uid'])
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

    def add_edge(
        src: str,
        tgt: str,
        etype: str,
        amount: int,
        tx_count: int,
        lod_tier: int,
        category: str = '',
        src_pdf: str = '',
        src_pdf_url: str = '',
        report_uid: int = 0,
    ):
        if src == tgt:
            return
        eid = fm_keys.make_edge_id(fy, src, tgt, etype, category)
        if eid in edges:
            edges[eid]['amount'] += amount
            edges[eid]['tx_count'] += tx_count
            edges[eid]['lod_tier'] = min(edges[eid]['lod_tier'], lod_tier)
            if not edges[eid]['report_uid'] and report_uid:
                edges[eid]['report_uid'] = int(report_uid)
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
                'report_uid': int(report_uid or 0),
            }

    # Rank active orgs by volume to assign lod_tier=1 to top 120 or >= 5M yen or having expense details
    sorted_org_uids = sorted(active_orgs.keys(), key=lambda uid: -active_orgs[uid]['volume'])
    top_tier1_orgs = set(sorted_org_uids[:120])

    party_vol: Dict[str, int] = defaultdict(int)
    pol_vol: Dict[str, Tuple[int, int]] = defaultdict(lambda: (0, 0))

    # 2. Add party, politician, and organization nodes + affiliation edges
    for org_uid, om in active_orgs.items():
        parties = org_party_map.get(org_uid, [])
        primary_party = parties[0] if parties else '無所属'
        org_nid = fm_keys.make_node_id(org_uid)
        org_lod = 1 if (org_uid in top_tier1_orgs or om['volume'] >= 5_000_000 or org_uid in exp_by_org) else 2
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
            report_uid=om['report_uid'],
        )
        nodes[org_nid]['total_in'] = om['inc_curr']
        nodes[org_nid]['total_out'] = om['exp_tot']
        nodes[org_nid]['total_volume'] = om['volume']

        party_vol[primary_party] += om['volume']
        p_nid = fm_keys.make_node_id(get_party_uid(primary_party))
        ensure_node(
            p_nid,
            node_type='party',
            label=get_party_formal(primary_party),
            party_name=primary_party,
            color=get_party_color(primary_party),
            lod_tier=1,
        )

        pols = org_pol_map.get(org_uid, [])
        if pols:
            for pol in pols:
                pol_uid = pol['unique_entity_id']
                pol_nid = fm_keys.make_node_id(pol_uid)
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
                prev_in, prev_out = pol_vol[pol_uid]
                pol_vol[pol_uid] = (prev_in + om['eff_inc'], prev_out + om['eff_exp'])
                # Party -> Politician affiliation
                pol_p_nid = fm_keys.make_node_id(get_party_uid(pol_party))
                ensure_node(
                    pol_p_nid,
                    node_type='party',
                    label=get_party_formal(pol_party),
                    party_name=pol_party,
                    color=get_party_color(pol_party),
                    lod_tier=1,
                )
                add_edge(pol_p_nid, pol_nid, 'affiliation', 0, 1, 1 if org_lod == 1 else 2, '所属政党')
                add_edge(pol_nid, org_nid, 'affiliation', om['volume'], 1, org_lod, '関係政治団体', om['src_pdf'], '', om['report_uid'])
        else:
            add_edge(p_nid, org_nid, 'affiliation', om['volume'], 1, org_lod, '政党紐づけ', om['src_pdf'], '', om['report_uid'])

    # Update party & politician aggregated volumes
    for pname, vol in party_vol.items():
        pnid = fm_keys.make_node_id(get_party_uid(pname))
        if pnid in nodes:
            nodes[pnid]['total_volume'] = vol
    for pol_uid, (pin, pout) in pol_vol.items():
        pol_nid = fm_keys.make_node_id(pol_uid)
        if pol_nid in nodes:
            nodes[pol_nid]['total_in'] = pin
            nodes[pol_nid]['total_out'] = pout
            nodes[pol_nid]['total_volume'] = pin + pout

    # 3. Add income edges (donor -> org) & other_income synthetic aggregate
    for org_uid, om in active_orgs.items():
        org_nid = fm_keys.make_node_id(org_uid)
        primary_party = nodes[org_nid]['party_name']
        itemized_inc = 0
        for ir in inc_by_org.get(org_uid, []):
            if int(ir['is_other_aggregate'] or 0):
                continue  # Folded into {org_uid}#other_in below
            amt = int(ir['amt'])
            cnt = int(ir['cnt'])
            rep_uid = int(ir['report_uid'] or om['report_uid'])
            itemized_inc += amt
            dtype = ir['donor_type'] or '個人'
            dname = (ir['payer_name'] or '不明').strip()
            pref = (ir['pref'] or '不明').strip() or '不明'
            occ_raw = (ir['occ_raw'] or '職業未記載').strip() or '職業未記載'
            donor_uid = _resolve_eid(ir['donor_unique_entity_id'], redirect_map)
            dnid = fm_keys.make_node_id(donor_uid)

            if donor_uid in active_orgs:
                elod = 1 if amt >= 1_000_000 else 2
                add_edge(dnid, org_nid, 'income', amt, cnt, elod, dtype, ir['src_pdf'], ir['src_pdf_url'], rep_uid)
                continue

            emeta = entity_meta.get(donor_uid, {})
            bucket = _classify_counterparty(dtype, donor_uid, emeta)
            eff_pref = pref if pref != '不明' else (emeta.get('prefecture') or '不明')
            if bucket == 'individual':
                ntype = 'individual'
                dcolor = '#94A3B8'
                elod = 2 if amt >= 500_000 else 3
                eff_occ = occ_raw if occ_raw != '職業未記載' else (emeta.get('occupation') or '職業未記載')
                display_label = f'個人（{eff_pref}・{eff_occ}）' if anonymize_individuals else (emeta.get('canonical_name') or dname)
                node_cat = '個人'
                node_occ = eff_occ
            elif bucket == 'political_org':
                ntype = 'corp'
                dcolor = '#8B5CF6'
                elod = 1 if amt >= 1_000_000 else (2 if amt >= 100_000 else 3)
                display_label = emeta.get('canonical_name') or dname
                node_cat = '政治団体'
                node_occ = ir['occ']
            else:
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
            add_edge(dnid, org_nid, 'income', amt, cnt, elod, dtype, ir['src_pdf'], ir['src_pdf_url'], rep_uid)

        rem_inc = max(0, om['inc_curr'] - itemized_inc)
        if rem_inc > 0:
            oin_nid = fm_keys.make_node_id(org_uid, 'other_in')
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
                report_uid=om['report_uid'],
            )
            nodes[oin_nid]['total_out'] = rem_inc
            nodes[oin_nid]['total_volume'] = rem_inc
            add_edge(oin_nid, org_nid, 'income', rem_inc, 1, 2, 'その他の収入', om['src_pdf'], om['src_pdf_url'], om['report_uid'])

        # 4. Add expense edges (org -> recipient) & other_expense synthetic aggregate
        itemized_exp = 0
        for er in exp_by_org.get(org_uid, []):
            if int(er['is_other_aggregate'] or 0):
                continue  # Folded into {org_uid}#other_out below
            amt = int(er['amt'])
            cnt = int(er['cnt'])
            rep_uid = int(er['report_uid'] or om['report_uid'])
            itemized_exp += amt
            rtype = er['recipient_type'] or '不明'
            rname = (er['payee_name'] or '不明').strip()
            rec_org_uid = _resolve_eid(er['recipient_org_unique_entity_id'], redirect_map)
            payee_uid = _resolve_eid(er['payee_unique_entity_id'], redirect_map)
            if (not rec_org_uid or rec_org_uid not in active_orgs) and payee_uid and payee_uid in active_orgs:
                rec_org_uid = payee_uid

            if rec_org_uid and rec_org_uid in active_orgs:
                rnid = fm_keys.make_node_id(rec_org_uid)
                elod = 1 if amt >= 1_000_000 else 2
            else:
                target_uid = payee_uid or rec_org_uid
                rnid = fm_keys.make_node_id(target_uid)
                emeta = entity_meta.get(target_uid, {})
                bucket = _classify_counterparty(rtype, target_uid, emeta)
                rpref_raw = (er['pref'] or '不明').strip() or '不明'
                rpref = rpref_raw if rpref_raw != '不明' else (emeta.get('prefecture') or '不明')
                if bucket == 'individual':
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
                    ntype = 'corp'
                    rcolor = '#8B5CF6'
                    elod = 1 if amt >= 1_000_000 else (2 if amt >= 100_000 else 3)
                    exp_label = emeta.get('canonical_name') or rname
                    node_cat = '政治団体'
                    node_occ = ''
                else:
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
            add_edge(org_nid, rnid, 'expense', amt, cnt, elod, edge_cat, er['src_pdf'], er['src_pdf_url'], rep_uid)

        rem_exp = max(0, om['exp_tot'] - itemized_exp)
        if rem_exp > 0:
            oex_nid = fm_keys.make_node_id(org_uid, 'other_out')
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
                report_uid=om['report_uid'],
            )
            nodes[oex_nid]['total_in'] = rem_exp
            nodes[oex_nid]['total_volume'] = rem_exp
            add_edge(org_nid, oex_nid, 'expense', rem_exp, 1, 2, 'その他の支出', om['src_pdf'], om['src_pdf_url'], om['report_uid'])

    # 5. Precompute 5-band + vertical party lane coordinates & pack Tier 1-2 without 4+ pileups
    apply_five_band_layout(nodes, edges, org_pol_map, party_uid_by_name)

    meta = {
        'fiscal_year': fy,
        'label': fm_keys.fiscal_year_label(fy),
        'org_count': len(active_orgs),
        'node_count': len(nodes),
        'edge_count': len(edges),
        'total_income': sum(om['eff_inc'] for om in active_orgs.values()),
        'total_expense': sum(om['eff_exp'] for om in active_orgs.values()),
    }
    return meta, list(nodes.values()), list(edges.values())


def _remove_tree_safe(path: str) -> None:
    if not os.path.exists(path):
        return

    def _onexc(_func, p, _exc_info):
        try:
            os.chmod(p, stat.S_IWRITE)
            _func(p)
        except OSError:
            pass

    for attempt in range(5):
        try:
            if os.path.isdir(path):
                shutil.rmtree(path, onerror=_onexc)
            else:
                os.chmod(path, stat.S_IWRITE)
                os.remove(path)
            return
        except OSError:
            if attempt == 4:
                raise
            time.sleep(0.1 * (attempt + 1))


def _atomic_write_text(path: str, content: str) -> int:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp_path = f'{path}.tmp'
    with open(tmp_path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(content)
    for attempt in range(5):
        try:
            os.replace(tmp_path, path)
            return os.path.getsize(path)
        except OSError:
            if attempt == 4:
                raise
            time.sleep(0.1 * (attempt + 1))
    return os.path.getsize(path)


MAX_BUNDLE_EDGES = 150
MAX_BUNDLE_BYTES = 75_000
MAX_SQL_FILE_BYTES = 3_000_000
PUBLIC_CORP_SEARCH_MIN_VOLUME = 100_000


def build_compact_d1_records(
    all_nodes: List[Dict[str, Any]],
    all_edges: List[Dict[str, Any]],
    *,
    target: str = 'public',
    public_corp_min_volume: int = PUBLIC_CORP_SEARCH_MIN_VOLUME,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """1日書込予算内の Compact D1 用 (entity_search, node_bundles) レコードを構築する。"""
    vis_node_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for n in all_nodes:
        if n.get('node_type') in ('other_income', 'other_expense'):
            continue
        vis_node_map[(str(n['fiscal_year']), str(n['node_id']))] = n

    other_inc_by_org: Dict[Tuple[str, str], int] = defaultdict(int)
    other_exp_by_org: Dict[Tuple[str, str], int] = defaultdict(int)
    incident_edges: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)

    for e in all_edges:
        fy = str(e['fiscal_year'])
        src = str(e.get('source_id') or '')
        tgt = str(e.get('target_id') or '')
        amt = int(e.get('amount') or 0)
        if src.endswith('#other_in'):
            other_inc_by_org[(fy, tgt)] += amt
        elif tgt.endswith('#other_out'):
            other_exp_by_org[(fy, src)] += amt
        else:
            if (fy, src) in vis_node_map:
                incident_edges[(fy, src)].append(e)
            if (fy, tgt) in vis_node_map and tgt != src:
                incident_edges[(fy, tgt)].append(e)

    def _pack_bundle(fy: str, nid: str, max_edges: int = MAX_BUNDLE_EDGES) -> str:
        n = vis_node_map[(fy, nid)]
        node_tuple = [n[c] for c in STATIC_NODE_COLS]
        o_in = int(other_inc_by_org.get((fy, nid), 0))
        o_out = int(other_exp_by_org.get((fy, nid), 0))
        inc_list = sorted(
            incident_edges.get((fy, nid), []),
            key=lambda e: (-int(e.get('amount') or 0), str(e['edge_id'])),
        )
        top_edges = inc_list[:max_edges]

        def _serialize(sub: List[Dict[str, Any]]) -> str:
            peer_ids: List[str] = []
            seen_peers: set[str] = {nid}
            edge_tuples: List[List[Any]] = []
            for e in sub:
                edge_tuples.append([e[c] for c in STATIC_EDGE_COLS])
                s = str(e['source_id'])
                t = str(e['target_id'])
                for peer_id in (s, t):
                    if peer_id not in seen_peers and (fy, peer_id) in vis_node_map:
                        seen_peers.add(peer_id)
                        peer_ids.append(peer_id)
            peer_tuples = [[vis_node_map[(fy, pid)][c] for c in STATIC_NODE_COLS] for pid in peer_ids]
            return json.dumps([node_tuple, peer_tuples, edge_tuples, o_in, o_out], ensure_ascii=False, separators=(',', ':'))

        packed = _serialize(top_edges)
        while len(packed.encode('utf-8')) > MAX_BUNDLE_BYTES and len(top_edges) > 10:
            next_len = max(10, int(len(top_edges) * 0.75))
            if next_len >= len(top_edges):
                next_len = len(top_edges) - 1
            top_edges = top_edges[:next_len]
            packed = _serialize(top_edges)
        return packed

    bundle_rows: List[Dict[str, Any]] = []
    bundle_keys: set[Tuple[str, str]] = set()
    for nk, n in sorted(
        vis_node_map.items(),
        key=lambda kv: (-int(kv[1].get('total_volume') or 0), kv[0][0], kv[0][1]),
    ):
        fy, nid = nk
        ntype = str(n.get('node_type') or '')
        deg = len(incident_edges.get(nk, []))
        has_other = (nk in other_inc_by_org) or (nk in other_exp_by_org)
        if ntype in ('party', 'politician', 'organization') or deg >= 2 or has_other:
            bundle_keys.add(nk)
            bundle_rows.append({
                'fiscal_year': fy,
                'node_id': nid,
                'node_type': ntype,
                'total_volume': int(n.get('total_volume') or 0),
                'bundle_json': _pack_bundle(fy, nid, max_edges=MAX_BUNDLE_EDGES),
            })

    search_rows: List[Dict[str, Any]] = []
    for nk, n in sorted(
        vis_node_map.items(),
        key=lambda kv: (-int(kv[1].get('total_volume') or 0), kv[0][0], kv[0][1]),
    ):
        fy, nid = nk
        ntype = str(n.get('node_type') or '')
        vol = int(n.get('total_volume') or 0)
        deg = len(incident_edges.get(nk, []))
        if target == 'public':
            if ntype == 'individual':
                continue
            if ntype == 'corp' and deg < 2 and vol < public_corp_min_volume:
                continue

        leaf_json = '' if nk in bundle_keys else _pack_bundle(fy, nid, max_edges=5)
        search_rows.append({
            'fiscal_year': fy,
            'neg_volume': -vol,
            'node_id': nid,
            'node_type': ntype,
            'label': str(n.get('label') or ''),
            'party_name': str(n.get('party_name') or ''),
            'color': str(n.get('color') or '#64748B'),
            'x': float(n.get('x') or 0.0),
            'y': float(n.get('y') or 0.0),
            'size': float(n.get('size') or 4.0),
            'total_in': int(n.get('total_in') or 0),
            'total_out': int(n.get('total_out') or 0),
            'total_volume': vol,
            'lod_tier': int(n.get('lod_tier') or 3),
            'org_category': str(n.get('org_category') or ''),
            'prefecture': str(n.get('prefecture') or ''),
            'occupation': str(n.get('occupation') or ''),
            'diet_member_id': str(n.get('diet_member_id') or ''),
            'house': str(n.get('house') or ''),
            'source_pdf_name': str(n.get('source_pdf_name') or ''),
            'source_pdf_url': str(n.get('source_pdf_url') or ''),
            'report_uid': int(n.get('report_uid') or 0),
            'leaf_bundle_json': leaf_json,
        })

    return search_rows, bundle_rows


def _meta_upsert_sql(m: Dict[str, Any]) -> str:
    return (
        "INSERT OR REPLACE INTO meta_years (fiscal_year, label, org_count, node_count, edge_count, total_income, total_expense) VALUES ("
        f"{_sql_str(m['fiscal_year'])}, {_sql_str(m['label'])}, {m['org_count']}, {m['node_count']}, {m['edge_count']}, {m['total_income']}, {m['total_expense']});"
    )


def _bundle_upsert_sql(b: Dict[str, Any]) -> str:
    return (
        "INSERT OR REPLACE INTO node_bundles (fiscal_year, node_id, bundle_json) VALUES ("
        f"{_sql_str(b['fiscal_year'])}, {_sql_str(b['node_id'])}, {_sql_str(b['bundle_json'])});"
    )


def _search_upsert_sql(r: Dict[str, Any]) -> str:
    return (
        "INSERT OR REPLACE INTO entity_search (fiscal_year, neg_volume, node_id, node_type, label, party_name, color, x, y, size, "
        "total_in, total_out, total_volume, lod_tier, org_category, prefecture, occupation, diet_member_id, house, source_pdf_name, source_pdf_url, report_uid, leaf_bundle_json) VALUES ("
        f"{_sql_str(r['fiscal_year'])}, {int(r['neg_volume'])}, {_sql_str(r['node_id'])}, {_sql_str(r['node_type'])}, {_sql_str(r['label'])}, "
        f"{_sql_str(r['party_name'])}, {_sql_str(r['color'])}, {r['x']}, {r['y']}, {r['size']}, "
        f"{int(r['total_in'])}, {int(r['total_out'])}, {int(r['total_volume'])}, {int(r['lod_tier'])}, "
        f"{_sql_str(r['org_category'])}, {_sql_str(r['prefecture'])}, {_sql_str(r['occupation'])}, "
        f"{_sql_str(r['diet_member_id'])}, {_sql_str(r['house'])}, {_sql_str(r['source_pdf_name'])}, {_sql_str(r['source_pdf_url'])}, "
        f"{int(r.get('report_uid') or 0)}, {_sql_str(r.get('leaf_bundle_json') or '')});"
    )


def write_sql_batches(
    metas: List[Dict[str, Any]],
    search_rows: List[Dict[str, Any]],
    bundle_rows: List[Dict[str, Any]],
    out_dir: str,
    batch_size: int = 400,
    max_file_bytes: int = MAX_SQL_FILE_BYTES,
) -> List[str]:
    """Compact D1 (meta_years / node_bundles / entity_search) 用 SQL バッチファイルを生成する。"""
    os.makedirs(out_dir, exist_ok=True)
    for fn in os.listdir(out_dir):
        if fn.endswith('.sql') or fn == 'batch_deltas.json':
            os.remove(os.path.join(out_dir, fn))

    files: List[str] = []
    idx = 0

    def _emit_chunked(stmts: Sequence[str]) -> None:
        nonlocal idx
        cur: List[str] = []
        cur_bytes = 0
        for s in stmts:
            s_bytes = len(s.encode('utf-8')) + 1
            if cur and (len(cur) >= batch_size or cur_bytes + s_bytes > max_file_bytes):
                idx += 1
                path = os.path.join(out_dir, f'seed_{idx:05d}.sql')
                _atomic_write_text(path, '\n'.join(cur) + '\n')
                files.append(path)
                cur = [s]
                cur_bytes = s_bytes
            else:
                cur.append(s)
                cur_bytes += s_bytes
        if cur:
            idx += 1
            path = os.path.join(out_dir, f'seed_{idx:05d}.sql')
            _atomic_write_text(path, '\n'.join(cur) + '\n')
            files.append(path)

    if metas:
        _emit_chunked([_meta_upsert_sql(m) for m in sorted(metas, key=lambda x: str(x['fiscal_year']), reverse=True)])

    ordered_bundles = sorted(
        bundle_rows,
        key=lambda b: (
            0 if b.get('node_type') in ('party', 'politician', 'organization') else 1,
            -int(b.get('total_volume') or 0),
            str(b['fiscal_year']),
            str(b['node_id']),
        ),
    )
    if ordered_bundles:
        _emit_chunked([_bundle_upsert_sql(b) for b in ordered_bundles])

    ordered_search = sorted(
        search_rows,
        key=lambda r: (str(r['fiscal_year']), int(r['neg_volume']), str(r['node_id'])),
    )
    if ordered_search:
        _emit_chunked([_search_upsert_sql(r) for r in ordered_search])

    return files


def write_diff_sql_batches(
    diff_plan: Dict[str, Any],
    out_dir: str,
    batch_size: int = 400,
    max_file_bytes: int = MAX_SQL_FILE_BYTES,
) -> Tuple[List[str], Dict[str, Dict[str, Any]]]:
    """Compact D1 差分計画 (UPSERT/DELETE) から SQL バッチとバッチ別台帳デルタを出力する。"""
    os.makedirs(out_dir, exist_ok=True)
    for fn in os.listdir(out_dir):
        if fn.endswith('.sql') or fn == 'batch_deltas.json':
            os.remove(os.path.join(out_dir, fn))

    ordered_ops: List[Tuple[str, Dict[str, Any]]] = []

    for fy, nid in diff_plan.get('delete_bundle_keys', []):
        ordered_ops.append((
            f"DELETE FROM node_bundles WHERE fiscal_year = {_sql_str(fy)} AND node_id = {_sql_str(nid)};",
            {'delete_bundles': [fy, nid]},
        ))

    for fy, neg_vol, nid in diff_plan.get('delete_search_keys', []):
        ordered_ops.append((
            f"DELETE FROM entity_search WHERE fiscal_year = {_sql_str(fy)} AND neg_volume = {int(neg_vol)} AND node_id = {_sql_str(nid)};",
            {'delete_search': [fy, int(neg_vol), nid]},
        ))

    for b, h in diff_plan.get('upsert_bundles', []):
        ordered_ops.append((
            _bundle_upsert_sql(b),
            {'upsert_bundles': [str(b['fiscal_year']), str(b['node_id']), h]},
        ))

    for r, h in diff_plan.get('upsert_search', []):
        ordered_ops.append((
            _search_upsert_sql(r),
            {'upsert_search': [str(r['fiscal_year']), int(r['neg_volume']), str(r['node_id']), h]},
        ))

    for fy in diff_plan.get('delete_years', []):
        ordered_ops.append((
            f"DELETE FROM meta_years WHERE fiscal_year = {_sql_str(fy)};",
            {'delete_years': fy},
        ))

    for m, h in diff_plan.get('upsert_metas', []):
        ordered_ops.append((
            _meta_upsert_sql(m),
            {'upsert_metas': [str(m['fiscal_year']), h]},
        ))

    files: List[str] = []
    batch_deltas: Dict[str, Dict[str, Any]] = {}
    idx = 0

    def _flush(chunk: List[Tuple[str, Dict[str, Any]]]) -> None:
        nonlocal idx
        idx += 1
        fn = f'seed_{idx:05d}.sql'
        path = os.path.join(out_dir, fn)
        stmts: List[str] = []
        delta: Dict[str, Any] = {
            'delete_bundles': [],
            'delete_search': [],
            'upsert_bundles': [],
            'upsert_search': [],
            'delete_years': [],
            'upsert_metas': [],
        }
        for sql, info in chunk:
            stmts.append(sql)
            for k, v in info.items():
                delta[k].append(v)
        _atomic_write_text(path, '\n'.join(stmts) + '\n')
        files.append(path)
        batch_deltas[fn] = delta

    cur: List[Tuple[str, Dict[str, Any]]] = []
    cur_bytes = 0
    for op in ordered_ops:
        s_bytes = len(op[0].encode('utf-8')) + 1
        if cur and (len(cur) >= batch_size or cur_bytes + s_bytes > max_file_bytes):
            _flush(cur)
            cur = [op]
            cur_bytes = s_bytes
        else:
            cur.append(op)
            cur_bytes += s_bytes
    if cur:
        _flush(cur)

    deltas_path = os.path.join(out_dir, 'batch_deltas.json')
    _atomic_write_json(deltas_path, batch_deltas)
    return files, batch_deltas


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
    'report_uid',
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
    'report_uid',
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


TILE_LEVEL_SPECS: List[Tuple[int, int, int, int, float]] = [
    # (z, lod_tier, cols, rows, max_ratio)
    (1, 2, 4, 8, 0.28),
    (2, 3, 8, 24, 0.075),
]


def _atomic_write_json(path: str, payload: Any) -> int:
    """UTF-8 JSONを一時ファイル経由でアトミックに書き出し、ファイルサイズ(bytes)を返す。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp_path = f'{path}.tmp'
    with open(tmp_path, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(payload, f, ensure_ascii=False, separators=(',', ':'))
    for attempt in range(5):
        try:
            os.replace(tmp_path, path)
            return os.path.getsize(path)
        except OSError:
            if attempt == 4:
                raise
            time.sleep(0.1 * (attempt + 1))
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
    """Workers Static Assets 配信用の overview + 空間タイル JSON 群を出力する。"""
    os.makedirs(static_dir, exist_ok=True)
    for fn in os.listdir(static_dir):
        if fn.endswith('.json') or fn.endswith('.json.tmp') or fn == 'tiles':
            _remove_tree_safe(os.path.join(static_dir, fn))

    written_files: List[Dict[str, Any]] = []
    written_paths: List[str] = []

    def emit_json(rel_name: str, payload: Any) -> None:
        out_path = os.path.join(static_dir, *rel_name.split('/'))
        size_bytes = _atomic_write_json(out_path, payload)
        if size_bytes >= CLOUDFLARE_MAX_ASSET_BYTES:
            raise RuntimeError(
                f'[FAIL-FAST] Static asset {rel_name} is {size_bytes:,} bytes '
                f'(>= {CLOUDFLARE_MAX_ASSET_BYTES:,} bytes Cloudflare limit)'
            )
        written_files.append({'name': rel_name, 'bytes': size_bytes})
        written_paths.append(out_path)

    def _emit_compact_graph_asset(
        rel_base: str,
        fy: str,
        lod_val: int,
        g_nodes: List[Dict[str, Any]],
        g_edges: List[Dict[str, Any]],
    ) -> List[str]:
        """1つのグラフJSONが max_chunk_bytes 超の場合は分割出力し、生成された相対ファイル名リストを返す。"""
        node_tuples = [[n[c] for c in STATIC_NODE_COLS] for n in g_nodes]
        edge_tuples = [[e[c] for c in STATIC_EDGE_COLS] for e in g_edges]
        full_graph = {
            'fiscal_year': fy,
            'lod': lod_val,
            'node_cols': STATIC_NODE_COLS,
            'nodes': node_tuples,
            'edge_cols': STATIC_EDGE_COLS,
            'edges': edge_tuples,
        }
        if _json_utf8_bytes(full_graph) <= max_chunk_bytes:
            rel_fn = f'{rel_base}.json'
            emit_json(rel_fn, full_graph)
            return [rel_fn]

        graph_overhead = _json_utf8_bytes({
            'fiscal_year': fy,
            'lod': lod_val,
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
            p_name = f'{rel_base}_p{idx}.json'
            emit_json(
                p_name,
                {
                    'fiscal_year': fy,
                    'lod': lod_val,
                    'node_cols': STATIC_NODE_COLS,
                    'nodes': pn,
                    'edge_cols': STATIC_EDGE_COLS,
                    'edges': pe,
                },
            )
            part_filenames.append(p_name)
        return part_filenames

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

    nodes_by_fy: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for n in all_nodes:
        if n.get('node_type') in ('other_income', 'other_expense'):
            continue
        nodes_by_fy[str(n['fiscal_year'])].append(n)

    edges_by_fy: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for e in all_edges:
        src = str(e.get('source_id') or '')
        tgt = str(e.get('target_id') or '')
        if src.endswith('#other_in') or tgt.endswith('#other_out'):
            continue
        edges_by_fy[str(e['fiscal_year'])].append(e)

    # 2. Per-year overview_{fy}.json (Tier 1) + spatial tiles_{fy}_index.json & tiles/{fy}/{z}/{tx}_{ty}.json
    for m in years_sorted:
        fy = str(m['fiscal_year'])
        fy_nodes = nodes_by_fy.get(fy, [])
        fy_edges = edges_by_fy.get(fy, [])
        fy_node_map: Dict[str, Dict[str, Any]] = {str(n['node_id']): n for n in fy_nodes}

        if fy_nodes:
            min_x = min(float(n['x']) - float(n['size']) for n in fy_nodes)
            max_x = max(float(n['x']) + float(n['size']) for n in fy_nodes)
            min_y = min(float(n['y']) - float(n['size']) for n in fy_nodes)
            max_y = max(float(n['y']) + float(n['size']) for n in fy_nodes)
        else:
            min_x, max_x, min_y, max_y = -1000.0, 1000.0, -1000.0, 1000.0
        if max_x <= min_x:
            max_x = min_x + 1.0
        if max_y <= min_y:
            max_y = min_y + 1.0
        bounds = {
            'min_x': round(min_x, 2),
            'max_x': round(max_x, 2),
            'min_y': round(min_y, 2),
            'max_y': round(max_y, 2),
        }

        # 2-A. overview_{fy}.json (lod_tier == 1)
        ov_nodes = sorted(
            (n for n in fy_nodes if int(n.get('lod_tier') or 3) == 1),
            key=lambda n: (-int(n.get('total_volume') or 0), str(n['node_id'])),
        )
        ov_edges = sorted(
            (e for e in fy_edges if int(e.get('lod_tier') or 3) == 1),
            key=lambda e: (-int(e.get('amount') or 0), str(e['edge_id'])),
        )
        ov_parts = _emit_compact_graph_asset(f'overview_{fy}', fy, 1, ov_nodes, ov_edges)
        if len(ov_parts) > 1:
            emit_json(f'overview_{fy}.json', {'fiscal_year': fy, 'lod': 1, 'chunks': ov_parts})

        # 2-B. Spatial tiles (z=1: Tier 2 4x4, z=2: Tier 3 8x8)
        levels_meta: List[Dict[str, Any]] = []
        span_x = bounds['max_x'] - bounds['min_x']
        span_y = bounds['max_y'] - bounds['min_y']

        for z, target_lod, cols, rows, max_ratio in TILE_LEVEL_SPECS:
            cell_w = span_x / cols
            cell_h = span_y / rows

            def _cell_of(nid: str) -> Optional[Tuple[int, int]]:
                nd = fy_node_map.get(nid)
                if nd is None:
                    return None
                tx = min(cols - 1, max(0, int((float(nd['x']) - bounds['min_x']) / span_x * cols)))
                ty = min(rows - 1, max(0, int((float(nd['y']) - bounds['min_y']) / span_y * rows)))
                return (tx, ty)

            tile_primary_ids: Dict[Tuple[int, int], set[str]] = defaultdict(set)
            for n in fy_nodes:
                if int(n.get('lod_tier') or 3) == target_lod:
                    cid = _cell_of(str(n['node_id']))
                    if cid is not None:
                        tile_primary_ids[cid].add(str(n['node_id']))

            tile_edges_map: Dict[Tuple[int, int], Dict[str, Dict[str, Any]]] = defaultdict(dict)
            for e in fy_edges:
                if int(e.get('lod_tier') or 3) != target_lod:
                    continue
                src = str(e['source_id'])
                tgt = str(e['target_id'])
                eid = str(e['edge_id'])
                src_nd = fy_node_map.get(src)
                tgt_nd = fy_node_map.get(tgt)
                attached = False
                if src_nd is not None and int(src_nd.get('lod_tier') or 3) == target_lod:
                    c_src = _cell_of(src)
                    if c_src is not None:
                        tile_edges_map[c_src][eid] = e
                        attached = True
                if tgt_nd is not None and int(tgt_nd.get('lod_tier') or 3) == target_lod:
                    c_tgt = _cell_of(tgt)
                    if c_tgt is not None:
                        tile_edges_map[c_tgt][eid] = e
                        attached = True
                if not attached:
                    c_fb = _cell_of(src) or _cell_of(tgt)
                    if c_fb is not None:
                        tile_edges_map[c_fb][eid] = e

            all_tile_keys = sorted(set(tile_primary_ids.keys()) | set(tile_edges_map.keys()))
            level_tiles: List[Dict[str, Any]] = []
            for tx, ty in all_tile_keys:
                nids = set(tile_primary_ids.get((tx, ty), set()))
                t_edges = sorted(
                    tile_edges_map.get((tx, ty), {}).values(),
                    key=lambda e: (-int(e.get('amount') or 0), str(e['edge_id'])),
                )
                # Self-contained tile anchors: include non-Tier-1 endpoints so cross-tile edges always draw
                for e in t_edges:
                    for ep in (str(e['source_id']), str(e['target_id'])):
                        ep_nd = fy_node_map.get(ep)
                        if ep_nd is not None and int(ep_nd.get('lod_tier') or 3) != 1:
                            nids.add(ep)
                t_nodes = sorted(
                    (fy_node_map[nid] for nid in nids if nid in fy_node_map),
                    key=lambda n: (-int(n.get('total_volume') or 0), str(n['node_id'])),
                )
                if not t_nodes and not t_edges:
                    continue

                rel_base = f'tiles/{fy}/{z}/{tx}_{ty}'
                t_files = _emit_compact_graph_asset(rel_base, fy, target_lod, t_nodes, t_edges)
                level_tiles.append({
                    'key': f'{z}:{tx}_{ty}',
                    'tx': tx,
                    'ty': ty,
                    'min_x': round(bounds['min_x'] + tx * cell_w, 2),
                    'max_x': round(bounds['min_x'] + (tx + 1) * cell_w, 2),
                    'min_y': round(bounds['min_y'] + ty * cell_h, 2),
                    'max_y': round(bounds['min_y'] + (ty + 1) * cell_h, 2),
                    'files': t_files,
                    'node_count': len(t_nodes),
                    'edge_count': len(t_edges),
                })

            levels_meta.append({
                'z': z,
                'lod': target_lod,
                'cols': cols,
                'rows': rows,
                'max_ratio': max_ratio,
                'tiles': level_tiles,
            })

        emit_json(
            f'tiles_{fy}_index.json',
            {
                'fiscal_year': fy,
                'bounds': bounds,
                'levels': levels_meta,
            },
        )

    # 3. manifest.json
    emit_json(
        'manifest.json',
        {
            'target': target,
            'anonymize_individuals': anonymize_individuals,
            'architecture': 'hybrid-tiles-compact-d1',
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
    parser.add_argument('--diff', action='store_true', help='d1_ledger.sqlite と比較して差分 SQL バッチのみ出力する')
    parser.add_argument('--ledger', default=None, help='D1 ハッシュ台帳 SQLite パス (既定: migrations/d1_ledger.sqlite)')
    parser.add_argument('--years', default='R7', help='対象年度カンマ区切り')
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
    default_batch_sub = f'seed_batches_{args.target}_diff' if args.diff else f'seed_batches_{args.target}'
    out_dir = args.out_dir or os.path.join(BASE_DIR, 'migrations', default_batch_sub)
    static_dir = args.static_dir or os.path.join(BASE_DIR, 'public', 'data')
    ledger_path = args.ledger or d1_ledger.default_ledger_path(args.target)

    conn = sqlite3.connect(db_path)
    metas, all_nodes, all_edges = [], [], []
    redirects: Dict[str, str] = {}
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
        if args.diff:
            redirects, _ = _load_entity_resolution_maps(conn)
    finally:
        conn.close()

    sql_count = 0
    if not args.static_only:
        search_rows, bundle_rows = build_compact_d1_records(
            all_nodes,
            all_edges,
            target=args.target,
        )
        manifest_payload: Dict[str, Any]
        if args.diff:
            diff_plan = d1_ledger.compute_diff(
                ledger_path,
                metas,
                search_rows,
                bundle_rows,
                redirects=redirects,
            )
            files, _deltas = write_diff_sql_batches(diff_plan, out_dir)
            sql_count = len(files)
            summary = diff_plan['summary']
            print(
                f'[DIFF] upsert_bundles={summary["upsert_bundles"]:,}, delete_bundles={summary["delete_bundles"]:,}, '
                f'upsert_search={summary["upsert_search"]:,}, delete_search={summary["delete_search"]:,} '
                f'(redirects={summary["redirect_deleted_nodes"]:,}), upsert_metas={summary["upsert_metas"]:,}, batches={sql_count}'
            )
            manifest_payload = {
                'mode': 'diff',
                'schema_version': 'compact-v2',
                'target': args.target,
                'anonymize_individuals': anonymize_individuals,
                'years': [m['fiscal_year'] for m in metas],
                'search_count': len(search_rows),
                'bundle_count': len(bundle_rows),
                'batch_count': sql_count,
                'batch_size': 400,
                'diff_summary': summary,
            }
        else:
            files = write_sql_batches(metas, search_rows, bundle_rows, out_dir)
            sql_count = len(files)
            ledger_target_path = os.path.join(out_dir, 'ledger_target.sqlite')
            d1_ledger.write_full_ledger_snapshot(
                ledger_target_path,
                metas,
                search_rows,
                bundle_rows,
                target=args.target,
            )
            manifest_payload = {
                'mode': 'full',
                'schema_version': 'compact-v2',
                'target': args.target,
                'anonymize_individuals': anonymize_individuals,
                'years': [m['fiscal_year'] for m in metas],
                'search_count': len(search_rows),
                'bundle_count': len(bundle_rows),
                'total_rows_written_est': len(metas) + len(search_rows) + len(bundle_rows),
                'batch_count': sql_count,
                'batch_size': 400,
            }
        manifest_path = os.path.join(out_dir, 'manifest.json')
        tmp_manifest = f'{manifest_path}.tmp'
        with open(tmp_manifest, 'w', encoding='utf-8') as f:
            json.dump(manifest_payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp_manifest, manifest_path)
        print(
            f'[D1][{args.target}] entity_search={len(search_rows):,}, node_bundles={len(bundle_rows):,}, '
            f'est_writes={len(metas) + len(search_rows) + len(bundle_rows):,}, batches={sql_count}'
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
