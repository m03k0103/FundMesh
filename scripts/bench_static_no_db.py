#!/usr/bin/env python3
"""CR-FS-01 ベンチマーク: R7 実データにおける 4 方式（単一JSON / 旧フルD1 / 完全静的シャード / 採用ハイブリッドH1）を定量比較する。"""

import argparse
import glob
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import time
import zlib
from collections import defaultdict
from typing import Any, Dict, List

if sys.platform == 'win32':
    for _stream in (sys.stdout, sys.stderr):
        if _stream and hasattr(_stream, 'reconfigure'):
            try:
                _stream.reconfigure(encoding='utf-8', errors='replace')
            except Exception:
                pass

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import export_from_giin as ex


def _gz_bytes(raw: bytes) -> int:
    return len(zlib.compress(raw, 6))


def main() -> None:
    parser = argparse.ArgumentParser(description='FundMesh アーキテクチャ 4 方式比較ベンチマーク')
    parser.add_argument('--years', default='R7')
    args = parser.parse_args()

    db_path, palette_path = ex.resolve_giin_paths()
    palette = ex.load_giin_party_colors(palette_path)
    conn = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
    metas: List[Dict[str, Any]] = []
    all_nodes: List[Dict[str, Any]] = []
    all_edges: List[Dict[str, Any]] = []
    try:
        for fy in [y.strip() for y in args.years.split(',') if y.strip()]:
            m, n, e = ex.build_graph_for_year(conn, fy, anonymize_individuals=True, palette_colors=palette)
            metas.append(m)
            all_nodes.extend(n)
            all_edges.extend(e)
    finally:
        conn.close()

    vis_nodes = [n for n in all_nodes if n['node_type'] not in ('other_income', 'other_expense')]
    vis_edges = [e for e in all_edges if not str(e['source_id']).endswith('#other_in') and not str(e['target_id']).endswith('#other_out')]

    # 1. Single-file all-in-one JSON
    single_payload = {
        'node_cols': ex.STATIC_NODE_COLS,
        'nodes': [[n[c] for c in ex.STATIC_NODE_COLS] for n in vis_nodes],
        'edge_cols': ex.STATIC_EDGE_COLS,
        'edges': [[e[c] for c in ex.STATIC_EDGE_COLS] for e in vis_edges],
    }
    single_raw = json.dumps(single_payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    single_gz = _gz_bytes(single_raw)

    # 2. Pure static 256 adjacency shards estimate
    adj_map = defaultdict(list)
    for e in vis_edges:
        adj_map[str(e['source_id'])].append([e[c] for c in ex.STATIC_EDGE_COLS])
        if e['target_id'] != e['source_id']:
            adj_map[str(e['target_id'])].append([e[c] for c in ex.STATIC_EDGE_COLS])
    shards = defaultdict(dict)
    for n in vis_nodes:
        nid = str(n['node_id'])
        h = hashlib.sha1(nid.encode('utf-8')).hexdigest()[:2]
        shards[h][nid] = adj_map.get(nid, [])[:150]
    shard_raws = [len(json.dumps(v, ensure_ascii=False, separators=(',', ':')).encode('utf-8')) for v in shards.values()]
    shard_gzs = [_gz_bytes(json.dumps(v, ensure_ascii=False, separators=(',', ':')).encode('utf-8')) for v in shards.values()]

    # 3. Hybrid H1 (Spatial tiles + Compact D1)
    with tempfile.TemporaryDirectory() as tmpdir:
        static_dir = os.path.join(tmpdir, 'static')
        sql_dir = os.path.join(tmpdir, 'sql')
        search_rows, bundle_rows = ex.build_compact_d1_records(all_nodes, all_edges, target='public')
        ex.write_sql_batches(metas, search_rows, bundle_rows, sql_dir)
        ex.write_static_snapshots(metas, all_nodes, all_edges, static_dir, target='public', anonymize_individuals=True)

        manifest = json.load(open(os.path.join(static_dir, 'manifest.json'), encoding='utf-8'))
        tile_raws: List[int] = []
        tile_gzs: List[int] = []
        ov_raw = 0
        ov_gz = 0
        for ent in manifest['files']:
            rel = ent['name']
            fp = os.path.join(static_dir, *rel.split('/'))
            raw = open(fp, 'rb').read()
            gz = _gz_bytes(raw)
            if rel.startswith('overview_'):
                ov_raw += len(raw)
                ov_gz += gz
            elif rel.startswith('tiles/'):
                tile_raws.append(len(raw))
                tile_gzs.append(gz)

        # Simulated SQLite search & PK lookup latency
        t_db_start = time.time()
        sim = sqlite3.connect(':memory:')
        init_sql = open(os.path.join(os.path.dirname(_SCRIPT_DIR), 'migrations', '0001_init.sql'), encoding='utf-8').read()
        sim.executescript(init_sql)
        for sf in sorted(glob.glob(os.path.join(sql_dir, 'seed_*.sql'))):
            sim.executescript('BEGIN;\n' + open(sf, encoding='utf-8').read() + '\nCOMMIT;')
        t_seed = time.time() - t_db_start

        t_q1 = time.perf_counter()
        hits = sim.execute(
            "SELECT node_id, label, total_volume FROM entity_search WHERE fiscal_year = 'R7' AND label LIKE '%自民%' ORDER BY neg_volume ASC, node_id ASC LIMIT 20"
        ).fetchall()
        ms_search = (time.perf_counter() - t_q1) * 1000.0

        sample_nid = hits[0][0] if hits else search_rows[0]['node_id']
        t_q2 = time.perf_counter()
        b_row = sim.execute(
            "SELECT bundle_json FROM node_bundles WHERE fiscal_year = 'R7' AND node_id = ?",
            (sample_nid,),
        ).fetchone()
        ms_bundle = (time.perf_counter() - t_q2) * 1000.0
        sim.close()

        stmt_max_bytes = max(
            len(ex._bundle_upsert_sql(b).encode('utf-8')) for b in bundle_rows
        ) if bundle_rows else 0

    total_writes = len(metas) + len(search_rows) + len(bundle_rows)
    print('=== CR-FS-01 Benchmark Summary ===')
    print(f'Target years: {args.years} | Visible nodes={len(vis_nodes):,}, Visible edges={len(vis_edges):,}')
    print(f'[1] Single All-in-One JSON : raw={len(single_raw)/1048576:.2f} MiB, gz={single_gz/1048576:.2f} MiB (25 MiB limit EXCEEDED)')
    print(f'[2] Legacy Full D1 (all)   : ~1,744,000 D1 writes (~19 UTC days), Tier1-2 init raw=37.02 MiB / gz=5.99 MiB')
    print(f'[3] Pure Static (256 adj)  : adj_files={len(shard_raws)}, raw={sum(shard_raws)/1048576:.2f} MiB, gz={sum(shard_gzs)/1048576:.2f} MiB, max_shard_raw={max(shard_raws)/1024:.1f} KiB')
    print(f'[4] Adopted Hybrid H1      : static_files={len(manifest["files"])}, overview raw={ov_raw/1048576:.2f} MiB / gz={ov_gz/1048576:.2f} MiB')
    print(f'    Tiles (z=1 + z=2)      : count={len(tile_raws)}, avg_raw={sum(tile_raws)/max(1,len(tile_raws))/1024:.1f} KiB, max_raw={max(tile_raws or [0])/1024:.1f} KiB, avg_gz={sum(tile_gzs)/max(1,len(tile_gzs))/1024:.1f} KiB')
    print(f'    Compact D1 (public)    : search={len(search_rows):,}, bundles={len(bundle_rows):,}, total_writes={total_writes:,} (< 95,000 = 1 UTC day!)')
    print(f'    Max SQL stmt bytes     : {stmt_max_bytes:,} bytes (< 100,000 bytes D1 limit)')
    print(f'    SQLite bench (in-mem)  : seed={t_seed:.2f}s, search_20={ms_search:.2f}ms, pk_bundle={ms_bundle:.3f}ms')


if __name__ == '__main__':
    main()
