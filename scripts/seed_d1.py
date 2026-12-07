#!/usr/bin/env python3
"""D1 (local / remote) へマイグレーションおよび seed_batches/*.sql を順次適用するヘルパー。"""

import argparse
import glob
import json
import os
import subprocess
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def verify_remote_safe(batches_dir: str) -> None:
    manifest_path = os.path.join(batches_dir, 'manifest.json')
    if not os.path.exists(manifest_path):
        print(
            f'[ERROR] Refusing --remote seed: manifest.json not found in {batches_dir}. '
            'Run "npm run sync:giin:public" first.',
            file=sys.stderr,
        )
        sys.exit(1)
    with open(manifest_path, 'r', encoding='utf-8') as f:
        manifest = json.load(f)
    if manifest.get('target') != 'public' or manifest.get('anonymize_individuals') is not True:
        print(
            f'[ERROR] Refusing --remote seed: {batches_dir} is not an anonymized public export '
            f'(target={manifest.get("target")}, anonymize_individuals={manifest.get("anonymize_individuals")}).',
            file=sys.stderr,
        )
        sys.exit(1)


def run_wrangler_sql(db_name: str, sql_path: str, remote: bool):
    cmd = [
        'npx.cmd' if os.name == 'nt' else 'npx',
        'wrangler', 'd1', 'execute', db_name,
        '--remote' if remote else '--local',
        '--yes',
        '--file', sql_path,
    ]
    res = subprocess.run(cmd, cwd=BASE_DIR, capture_output=True, text=True, encoding='utf-8', errors='replace')
    if res.returncode != 0:
        print(f'[ERROR] {os.path.basename(sql_path)} failed:\n{res.stdout}\n{res.stderr}', file=sys.stderr)
        sys.exit(res.returncode)


def main():
    parser = argparse.ArgumentParser(description='Seed FundMesh Cloudflare D1 database')
    parser.add_argument('--db-name', default='fundmesh-db')
    parser.add_argument('--remote', action='store_true', help='リモート本番D1へ投入する')
    parser.add_argument('--batches-dir', default=None, help='SQLバッチディレクトリ')
    parser.add_argument('--start-index', type=int, default=1, help='再開用バッチ番号 (1始まり)')
    parser.add_argument('--skip-init', action='store_true', help='0001_init.sql をスキップ')
    args = parser.parse_args()

    mode = 'REMOTE' if args.remote else 'LOCAL'
    default_sub = 'seed_batches_public' if args.remote else 'seed_batches_local'
    batches_dir = args.batches_dir or os.path.join(BASE_DIR, 'migrations', default_sub)

    if args.remote:
        verify_remote_safe(batches_dir)

    if not os.path.isdir(batches_dir):
        print(f'[ERROR] Seed batches directory not found: {batches_dir}', file=sys.stderr)
        sys.exit(1)

    manifest_path = os.path.join(batches_dir, 'manifest.json')
    if not os.path.exists(manifest_path):
        print(f'[ERROR] Required manifest.json not found in {batches_dir}', file=sys.stderr)
        sys.exit(1)

    batch_files = sorted(glob.glob(os.path.join(batches_dir, 'seed_*.sql')))
    total = len(batch_files)
    if total == 0:
        print(f'[ERROR] No seed_*.sql files found in {batches_dir}', file=sys.stderr)
        sys.exit(1)

    if not args.skip_init:
        init_sql = os.path.join(BASE_DIR, 'migrations', '0001_init.sql')
        if not os.path.exists(init_sql):
            print(f'[ERROR] Required migration SQL not found: {init_sql}', file=sys.stderr)
            sys.exit(1)
        print(f'[{mode}] Applying {os.path.basename(init_sql)}...')
        run_wrangler_sql(args.db_name, init_sql, args.remote)

    print(f'[{mode}] Seeding {total} SQL batches from {batches_dir} (starting at #{args.start_index})...')
    for idx, bf in enumerate(batch_files, 1):
        if idx < args.start_index:
            continue
        run_wrangler_sql(args.db_name, bf, args.remote)
        if idx % 20 == 0 or idx == total:
            print(f'  [{mode}] {idx}/{total} batches applied')
    print(f'[{mode}] Done!')


if __name__ == '__main__':
    main()
