# -*- coding: utf-8 -*-
"""D1 差分投入用のハッシュ台帳 (migrations/d1_ledger.sqlite) 管理モジュール。"""

import hashlib
import json
import os
import shutil
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PUBLIC_LEDGER = os.path.join(BASE_DIR, 'migrations', 'd1_ledger.sqlite')
DEFAULT_LOCAL_LEDGER = os.path.join(BASE_DIR, 'migrations', 'd1_ledger_local.sqlite')

META_HASH_COLS = (
    'fiscal_year',
    'label',
    'org_count',
    'node_count',
    'edge_count',
    'total_income',
    'total_expense',
)

NODE_HASH_COLS = (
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
)

EDGE_HASH_COLS = (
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
)

LEDGER_DDL = """
CREATE TABLE IF NOT EXISTS ledger_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ledger_years (
    fiscal_year TEXT PRIMARY KEY,
    row_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ledger_nodes (
    fiscal_year TEXT NOT NULL,
    node_id TEXT NOT NULL,
    row_hash TEXT NOT NULL,
    PRIMARY KEY (fiscal_year, node_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS ledger_edges (
    fiscal_year TEXT NOT NULL,
    edge_id TEXT NOT NULL,
    row_hash TEXT NOT NULL,
    PRIMARY KEY (fiscal_year, edge_id)
) WITHOUT ROWID;
"""


def default_ledger_path(target: str) -> str:
    return DEFAULT_PUBLIC_LEDGER if target == 'public' else DEFAULT_LOCAL_LEDGER


def init_ledger(conn: sqlite3.Connection) -> None:
    conn.executescript(LEDGER_DDL)


def _canonical_hash(values: Iterable[Any]) -> str:
    raw = json.dumps(list(values), ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]


def hash_meta_row(row: Dict[str, Any]) -> str:
    return _canonical_hash([
        str(row.get('fiscal_year') or ''),
        str(row.get('label') or ''),
        int(row.get('org_count') or 0),
        int(row.get('node_count') or 0),
        int(row.get('edge_count') or 0),
        int(row.get('total_income') or 0),
        int(row.get('total_expense') or 0),
    ])


def hash_node_row(row: Dict[str, Any]) -> str:
    return _canonical_hash([
        str(row.get('fiscal_year') or ''),
        str(row.get('node_id') or ''),
        str(row.get('node_type') or ''),
        str(row.get('label') or ''),
        str(row.get('party_name') or ''),
        str(row.get('color') or ''),
        float(row.get('x') or 0.0),
        float(row.get('y') or 0.0),
        float(row.get('size') or 0.0),
        int(row.get('total_in') or 0),
        int(row.get('total_out') or 0),
        int(row.get('total_volume') or 0),
        int(row.get('lod_tier') or 3),
        str(row.get('org_category') or ''),
        str(row.get('prefecture') or ''),
        str(row.get('occupation') or ''),
        str(row.get('diet_member_id') or ''),
        str(row.get('house') or ''),
        str(row.get('source_pdf_name') or ''),
        str(row.get('source_pdf_url') or ''),
        int(row.get('report_uid') or 0),
    ])


def hash_edge_row(row: Dict[str, Any]) -> str:
    return _canonical_hash([
        str(row.get('fiscal_year') or ''),
        str(row.get('edge_id') or ''),
        str(row.get('source_id') or ''),
        str(row.get('target_id') or ''),
        str(row.get('edge_type') or ''),
        int(row.get('amount') or 0),
        int(row.get('tx_count') or 1),
        int(row.get('lod_tier') or 3),
        str(row.get('category') or ''),
        str(row.get('source_pdf_name') or ''),
        str(row.get('source_pdf_url') or ''),
        int(row.get('report_uid') or 0),
    ])


def write_full_ledger_snapshot(
    out_path: str,
    metas: List[Dict[str, Any]],
    all_nodes: List[Dict[str, Any]],
    all_edges: List[Dict[str, Any]],
    *,
    target: str,
) -> str:
    """現在出力全体のハッシュ台帳スナップショットをアトミックに保存する。"""
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    tmp_path = f'{out_path}.tmp'
    if os.path.exists(tmp_path):
        os.remove(tmp_path)

    now_iso = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    conn = sqlite3.connect(tmp_path)
    try:
        conn.execute('PRAGMA journal_mode=OFF')
        conn.execute('PRAGMA synchronous=OFF')
        init_ledger(conn)
        with conn:
            conn.executemany(
                'INSERT OR REPLACE INTO ledger_meta (key, value) VALUES (?, ?)',
                [
                    ('target', str(target)),
                    ('updated_at', now_iso),
                    ('node_count', str(len(all_nodes))),
                    ('edge_count', str(len(all_edges))),
                ],
            )
            conn.executemany(
                'INSERT OR REPLACE INTO ledger_years (fiscal_year, row_hash) VALUES (?, ?)',
                [(str(m['fiscal_year']), hash_meta_row(m)) for m in metas],
            )
            conn.executemany(
                'INSERT OR REPLACE INTO ledger_nodes (fiscal_year, node_id, row_hash) VALUES (?, ?, ?)',
                [(str(n['fiscal_year']), str(n['node_id']), hash_node_row(n)) for n in all_nodes],
            )
            conn.executemany(
                'INSERT OR REPLACE INTO ledger_edges (fiscal_year, edge_id, row_hash) VALUES (?, ?, ?)',
                [(str(e['fiscal_year']), str(e['edge_id']), hash_edge_row(e)) for e in all_edges],
            )
    finally:
        conn.close()

    os.replace(tmp_path, out_path)
    return out_path


def install_ledger_snapshot(src_path: str, dst_path: str) -> str:
    """完了済みの ledger_target.sqlite を本番台帳パスへアトミックに配置する。"""
    os.makedirs(os.path.dirname(os.path.abspath(dst_path)), exist_ok=True)
    tmp_path = f'{dst_path}.tmp'
    shutil.copy2(src_path, tmp_path)
    os.replace(tmp_path, dst_path)
    return dst_path


def compute_diff(
    ledger_path: str,
    metas: List[Dict[str, Any]],
    all_nodes: List[Dict[str, Any]],
    all_edges: List[Dict[str, Any]],
    *,
    redirects: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """既存 D1 ハッシュ台帳と現在グラフを比較し、UPSERT / DELETE 差分計画を返す。"""
    if not ledger_path or not os.path.exists(ledger_path):
        raise FileNotFoundError(
            f'[FAIL-FAST] D1 hash ledger not found: {ledger_path}. '
            'Run a full seed (sync:giin + d1:seed:remote --reset) before using --diff.'
        )

    conn = sqlite3.connect(f'file:{ledger_path}?mode=ro', uri=True)
    try:
        init_check = {
            r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        for req in ('ledger_years', 'ledger_nodes', 'ledger_edges'):
            if req not in init_check:
                raise RuntimeError(f'[FAIL-FAST] Corrupted D1 ledger (missing {req}): {ledger_path}')

        old_years: Dict[str, str] = {
            str(r[0]): str(r[1]) for r in conn.execute('SELECT fiscal_year, row_hash FROM ledger_years').fetchall()
        }
        old_nodes: Dict[Tuple[str, str], str] = {
            (str(r[0]), str(r[1])): str(r[2])
            for r in conn.execute('SELECT fiscal_year, node_id, row_hash FROM ledger_nodes').fetchall()
        }
        old_edges: Dict[Tuple[str, str], str] = {
            (str(r[0]), str(r[1])): str(r[2])
            for r in conn.execute('SELECT fiscal_year, edge_id, row_hash FROM ledger_edges').fetchall()
        }
    finally:
        conn.close()

    cur_year_hashes: Dict[str, str] = {}
    upsert_metas: List[Tuple[Dict[str, Any], str]] = []
    for m in sorted(metas, key=lambda x: str(x['fiscal_year'])):
        fy = str(m['fiscal_year'])
        h = hash_meta_row(m)
        cur_year_hashes[fy] = h
        if old_years.get(fy) != h:
            upsert_metas.append((m, h))
    delete_years = sorted(fy for fy in old_years if fy not in cur_year_hashes)

    cur_node_hashes: Dict[Tuple[str, str], str] = {}
    upsert_nodes: List[Tuple[Dict[str, Any], str]] = []
    for n in sorted(all_nodes, key=lambda x: (str(x['fiscal_year']), str(x['node_id']))):
        nk = (str(n['fiscal_year']), str(n['node_id']))
        h = hash_node_row(n)
        cur_node_hashes[nk] = h
        if old_nodes.get(nk) != h:
            upsert_nodes.append((n, h))

    redir_map = redirects or {}
    redirect_deleted_nodes = 0
    delete_node_keys: List[Tuple[str, str]] = []
    for nk in sorted(old_nodes):
        if nk not in cur_node_hashes:
            delete_node_keys.append(nk)
            base_nid = nk[1].split('#', 1)[0]
            if base_nid in redir_map:
                redirect_deleted_nodes += 1

    cur_edge_hashes: Dict[Tuple[str, str], str] = {}
    upsert_edges: List[Tuple[Dict[str, Any], str]] = []
    for e in sorted(all_edges, key=lambda x: (str(x['fiscal_year']), str(x['edge_id']))):
        ek = (str(e['fiscal_year']), str(e['edge_id']))
        h = hash_edge_row(e)
        cur_edge_hashes[ek] = h
        if old_edges.get(ek) != h:
            upsert_edges.append((e, h))
    delete_edge_keys = sorted(ek for ek in old_edges if ek not in cur_edge_hashes)

    return {
        'upsert_metas': upsert_metas,
        'delete_years': delete_years,
        'upsert_nodes': upsert_nodes,
        'delete_node_keys': delete_node_keys,
        'upsert_edges': upsert_edges,
        'delete_edge_keys': delete_edge_keys,
        'summary': {
            'upsert_metas': len(upsert_metas),
            'delete_years': len(delete_years),
            'upsert_nodes': len(upsert_nodes),
            'delete_nodes': len(delete_node_keys),
            'redirect_deleted_nodes': redirect_deleted_nodes,
            'upsert_edges': len(upsert_edges),
            'delete_edges': len(delete_edge_keys),
        },
    }


def apply_batch_delta(ledger_path: str, delta: Dict[str, Any]) -> None:
    """1 バッチ分の台帳差分を単一トランザクションで d1_ledger.sqlite へ反映する。"""
    if not os.path.exists(ledger_path):
        raise FileNotFoundError(f'[FAIL-FAST] Ledger not found for delta apply: {ledger_path}')

    now_iso = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    conn = sqlite3.connect(ledger_path)
    try:
        init_ledger(conn)
        with conn:
            del_edges = delta.get('delete_edges') or []
            if del_edges:
                conn.executemany(
                    'DELETE FROM ledger_edges WHERE fiscal_year = ? AND edge_id = ?',
                    [(str(fy), str(eid)) for fy, eid in del_edges],
                )
            del_nodes = delta.get('delete_nodes') or []
            if del_nodes:
                conn.executemany(
                    'DELETE FROM ledger_nodes WHERE fiscal_year = ? AND node_id = ?',
                    [(str(fy), str(nid)) for fy, nid in del_nodes],
                )
            up_nodes = delta.get('upsert_nodes') or []
            if up_nodes:
                conn.executemany(
                    'INSERT OR REPLACE INTO ledger_nodes (fiscal_year, node_id, row_hash) VALUES (?, ?, ?)',
                    [(str(fy), str(nid), str(h)) for fy, nid, h in up_nodes],
                )
            up_edges = delta.get('upsert_edges') or []
            if up_edges:
                conn.executemany(
                    'INSERT OR REPLACE INTO ledger_edges (fiscal_year, edge_id, row_hash) VALUES (?, ?, ?)',
                    [(str(fy), str(eid), str(h)) for fy, eid, h in up_edges],
                )
            del_years = delta.get('delete_years') or []
            if del_years:
                conn.executemany(
                    'DELETE FROM ledger_years WHERE fiscal_year = ?',
                    [(str(fy),) for fy in del_years],
                )
            up_metas = delta.get('upsert_metas') or []
            if up_metas:
                conn.executemany(
                    'INSERT OR REPLACE INTO ledger_years (fiscal_year, row_hash) VALUES (?, ?)',
                    [(str(fy), str(h)) for fy, h in up_metas],
                )
            conn.execute(
                'INSERT OR REPLACE INTO ledger_meta (key, value) VALUES (?, ?)',
                ('updated_at', now_iso),
            )
    finally:
        conn.close()
