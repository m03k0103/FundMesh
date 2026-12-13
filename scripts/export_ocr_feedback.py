#!/usr/bin/env python3
"""ローカル D1 の ocr_feedback テーブルを JSON および Giin AGENTS.md §6 準拠の 2 行ヘッダ CSV へ出力する。"""

import argparse
import csv
import glob
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

if sys.platform == 'win32':
    for _stream in (sys.stdout, sys.stderr):
        if _stream and hasattr(_stream, 'reconfigure'):
            try:
                _stream.reconfigure(encoding='utf-8', errors='replace')
            except Exception:
                pass

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FEEDBACK_COLUMNS: List[Tuple[str, str]] = [
    ('feedback_id', 'レビュー記録ID'),
    ('fiscal_year', '対象会計年度'),
    ('report_uid', '論理報告書ID'),
    ('node_id', 'ノードID'),
    ('label', '表示名称'),
    ('node_type', 'ノード種別'),
    ('issue_type', '不整合種別'),
    ('note', '指摘メモ'),
    ('source_pdf_name', '出典PDFファイル名'),
    ('source_pdf_url', '出典PDF_URL'),
    ('status', '対応ステータス'),
    ('created_at', '作成日時'),
    ('updated_at', '更新日時'),
]


def _atomic_replace(tmp_path: str, dst_path: str) -> None:
    for attempt in range(5):
        try:
            os.replace(tmp_path, dst_path)
            return
        except OSError:
            if attempt == 4:
                raise
            time.sleep(0.1 * (attempt + 1))


def find_local_d1_sqlite(base_dir: str = BASE_DIR) -> str:
    d1_dir = os.path.join(base_dir, '.wrangler', 'state', 'v3', 'd1', 'miniflare-D1DatabaseObject')
    candidates = sorted(glob.glob(os.path.join(d1_dir, '*.sqlite')), key=lambda p: -os.path.getsize(p))
    for p in candidates:
        try:
            conn = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
            try:
                has_tbl = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ocr_feedback'"
                ).fetchone()
                if has_tbl:
                    return p
            finally:
                conn.close()
        except sqlite3.Error:
            continue
    raise FileNotFoundError(
        f'Local D1 SQLite containing ocr_feedback not found under {d1_dir}. '
        'Run "npm run d1:seed:local" first.'
    )


def _csv_cell(value: Any) -> str:
    if value is None:
        return 'NULL'
    return str(value)


def export_feedback_from_conn(
    conn: sqlite3.Connection,
    json_path: str,
    csv_path: str,
) -> Dict[str, Any]:
    """SQLite 接続から ocr_feedback 全件を読み取り JSON + 2行ヘッダ UTF-8-BOM CSV をアトミック出力する。"""
    phys_cols = [c[0] for c in FEEDBACK_COLUMNS]
    logic_cols = [c[1] for c in FEEDBACK_COLUMNS]
    rows = conn.execute(
        f'SELECT {", ".join(phys_cols)} FROM ocr_feedback ORDER BY feedback_id ASC'
    ).fetchall()

    items: List[Dict[str, Any]] = []
    for r in rows:
        item = {col: r[idx] for idx, col in enumerate(phys_cols)}
        items.append(item)

    os.makedirs(os.path.dirname(os.path.abspath(json_path)), exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(csv_path)), exist_ok=True)

    payload = {
        'exported_at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'count': len(items),
        'items': items,
    }
    json_tmp = f'{json_path}.tmp'
    with open(json_tmp, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    _atomic_replace(json_tmp, json_path)

    csv_tmp = f'{csv_path}.tmp'
    with open(csv_tmp, 'w', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(phys_cols)
        writer.writerow(logic_cols)
        for r in rows:
            writer.writerow([_csv_cell(v) for v in r])
    _atomic_replace(csv_tmp, csv_path)

    return {'count': len(items), 'json_path': json_path, 'csv_path': csv_path}


def main() -> None:
    parser = argparse.ArgumentParser(description='ローカル D1 の ocr_feedback を JSON / 2行ヘッダ CSV へエクスポート')
    parser.add_argument('--sqlite', default=None, help='ローカル D1 SQLite ファイルパス')
    parser.add_argument('--out-dir', default=os.path.join(BASE_DIR, 'data'), help='出力ディレクトリ (既定: data/)')
    args = parser.parse_args()

    sqlite_path = args.sqlite or find_local_d1_sqlite(BASE_DIR)
    conn = sqlite3.connect(f'file:{sqlite_path}?mode=ro', uri=True)
    try:
        res = export_feedback_from_conn(
            conn,
            json_path=os.path.join(args.out_dir, 'ocr_feedback_queue.json'),
            csv_path=os.path.join(args.out_dir, 'ocr_feedback_queue.csv'),
        )
    finally:
        conn.close()

    print(
        f'[OK] Exported {res["count"]} ocr_feedback record(s) -> '
        f'{res["json_path"]} & {res["csv_path"]}'
    )


if __name__ == '__main__':
    main()
