# -*- coding: utf-8 -*-
"""Compact D1 差分投入用のハッシュ台帳 (migrations/d1_ledger.sqlite) 管理モジュール。"""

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

LEDGER_DDL = """
CREATE TABLE IF NOT EXISTS ledger_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ledger_years (
    fiscal_year TEXT PRIMARY KEY,
    row_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ledger_search (
    fiscal_year TEXT NOT NULL,
    node_id TEXT NOT NULL,
    neg_volume INTEGER NOT NULL,
    row_hash TEXT NOT NULL,
    PRIMARY KEY (fiscal_year, node_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS ledger_bundles (
    fiscal_year TEXT NOT NULL,
    node_id TEXT NOT NULL,
    row_hash TEXT NOT NULL,
    PRIMARY KEY (fiscal_year, node_id)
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


def hash_search_row(row: Dict[str, Any]) -> str:
    return _canonical_hash([
        str(row.get('fiscal_year') or ''),
        int(row.get('neg_volume') or 0),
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
        str(row.get('leaf_bundle_json') or ''),
    ])


def hash_bundle_row(row: Dict[str, Any]) -> str:
    return _canonical_hash([
        str(row.get('fiscal_year') or ''),
        str(row.get('node_id') or ''),
        str(row.get('bundle_json') or ''),
    ])


def write_full_ledger_snapshot(
    out_path: str,
    metas: List[Dict[str, Any]],
    search_rows: List[Dict[str, Any]],
    bundle_rows: List[Dict[str, Any]],
    *,
    target: str,
) -> str:
    """現在出力全体の Compact D1 ハッシュ台帳スナップショットをアトミックに保存する。"""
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
                    ('search_count', str(len(search_rows))),
                    ('bundle_count', str(len(bundle_rows))),
                ],
            )
            conn.executemany(
                'INSERT OR REPLACE INTO ledger_years (fiscal_year, row_hash) VALUES (?, ?)',
                [(str(m['fiscal_year']), hash_meta_row(m)) for m in metas],
            )
            conn.executemany(
                'INSERT OR REPLACE INTO ledger_search (fiscal_year, node_id, neg_volume, row_hash) VALUES (?, ?, ?, ?)',
                [
                    (str(r['fiscal_year']), str(r['node_id']), int(r['neg_volume']), hash_search_row(r))
                    for r in search_rows
                ],
            )
            conn.executemany(
                'INSERT OR REPLACE INTO ledger_bundles (fiscal_year, node_id, row_hash) VALUES (?, ?, ?)',
                [
                    (str(b['fiscal_year']), str(b['node_id']), hash_bundle_row(b))
                    for b in bundle_rows
                ],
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
    search_rows: List[Dict[str, Any]],
    bundle_rows: List[Dict[str, Any]],
    *,
    redirects: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """既存 Compact D1 ハッシュ台帳と現在出力を比較し、UPSERT / DELETE 差分計画を返す。"""
    if not ledger_path or not os.path.exists(ledger_path):
        raise FileNotFoundError(
            f'[FAIL-FAST] D1 hash ledger not found: {ledger_path}. '
            'Run a full seed (sync:giin + d1:seed:remote:reset) before using --diff.'
        )

    conn = sqlite3.connect(f'file:{ledger_path}?mode=ro', uri=True)
    try:
        init_check = {
            r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        for req in ('ledger_years', 'ledger_search', 'ledger_bundles'):
            if req not in init_check:
                raise RuntimeError(
                    f'[FAIL-FAST] Incompatible or corrupted Compact D1 ledger (missing {req}): {ledger_path}'
                )

        old_years: Dict[str, str] = {
            str(r[0]): str(r[1]) for r in conn.execute('SELECT fiscal_year, row_hash FROM ledger_years').fetchall()
        }
        old_search: Dict[Tuple[str, str], Tuple[int, str]] = {
            (str(r[0]), str(r[1])): (int(r[2]), str(r[3]))
            for r in conn.execute('SELECT fiscal_year, node_id, neg_volume, row_hash FROM ledger_search').fetchall()
        }
        old_bundles: Dict[Tuple[str, str], str] = {
            (str(r[0]), str(r[1])): str(r[2])
            for r in conn.execute('SELECT fiscal_year, node_id, row_hash FROM ledger_bundles').fetchall()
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

    cur_search_keys: set[Tuple[str, str]] = set()
    delete_search_keys: List[Tuple[str, int, str]] = []  # (fiscal_year, old_neg_volume, node_id)
    upsert_search: List[Tuple[Dict[str, Any], str]] = []

    for r in sorted(search_rows, key=lambda x: (str(x['fiscal_year']), int(x['neg_volume']), str(x['node_id']))):
        nk = (str(r['fiscal_year']), str(r['node_id']))
        cur_search_keys.add(nk)
        new_neg = int(r['neg_volume'])
        h = hash_search_row(r)
        prev = old_search.get(nk)
        if prev is None:
            upsert_search.append((r, h))
        else:
            old_neg, old_h = prev
            if old_neg != new_neg:
                # entity_search PK is (fiscal_year, neg_volume, node_id): delete old PK before inserting new neg_volume
                delete_search_keys.append((nk[0], old_neg, nk[1]))
                upsert_search.append((r, h))
            elif old_h != h:
                upsert_search.append((r, h))

    redir_map = redirects or {}
    redirect_deleted_nodes = 0
    for nk in sorted(old_search):
        if nk not in cur_search_keys:
            old_neg, _ = old_search[nk]
            delete_search_keys.append((nk[0], old_neg, nk[1]))
            if nk[1] in redir_map:
                redirect_deleted_nodes += 1

    cur_bundle_keys: set[Tuple[str, str]] = set()
    upsert_bundles: List[Tuple[Dict[str, Any], str]] = []
    for b in sorted(bundle_rows, key=lambda x: (str(x['fiscal_year']), str(x['node_id']))):
        bk = (str(b['fiscal_year']), str(b['node_id']))
        cur_bundle_keys.add(bk)
        h = hash_bundle_row(b)
        if old_bundles.get(bk) != h:
            upsert_bundles.append((b, h))

    delete_bundle_keys: List[Tuple[str, str]] = []
    for bk in sorted(old_bundles):
        if bk not in cur_bundle_keys:
            delete_bundle_keys.append(bk)

    return {
        'upsert_metas': upsert_metas,
        'delete_years': delete_years,
        'upsert_search': upsert_search,
        'delete_search_keys': delete_search_keys,
        'upsert_bundles': upsert_bundles,
        'delete_bundle_keys': delete_bundle_keys,
        'summary': {
            'upsert_metas': len(upsert_metas),
            'delete_years': len(delete_years),
            'upsert_search': len(upsert_search),
            'delete_search': len(delete_search_keys),
            'redirect_deleted_nodes': redirect_deleted_nodes,
            'upsert_bundles': len(upsert_bundles),
            'delete_bundles': len(delete_bundle_keys),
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
            del_bundles = delta.get('delete_bundles') or []
            if del_bundles:
                conn.executemany(
                    'DELETE FROM ledger_bundles WHERE fiscal_year = ? AND node_id = ?',
                    [(str(fy), str(nid)) for fy, nid in del_bundles],
                )
            del_search = delta.get('delete_search') or []
            if del_search:
                conn.executemany(
                    'DELETE FROM ledger_search WHERE fiscal_year = ? AND node_id = ? AND neg_volume = ?',
                    [(str(fy), str(nid), int(neg_vol)) for fy, neg_vol, nid in del_search],
                )
            up_bundles = delta.get('upsert_bundles') or []
            if up_bundles:
                conn.executemany(
                    'INSERT OR REPLACE INTO ledger_bundles (fiscal_year, node_id, row_hash) VALUES (?, ?, ?)',
                    [(str(fy), str(nid), str(h)) for fy, nid, h in up_bundles],
                )
            up_search = delta.get('upsert_search') or []
            if up_search:
                conn.executemany(
                    'INSERT OR REPLACE INTO ledger_search (fiscal_year, node_id, neg_volume, row_hash) VALUES (?, ?, ?, ?)',
                    [(str(fy), str(nid), int(neg_vol), str(h)) for fy, neg_vol, nid, h in up_search],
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
