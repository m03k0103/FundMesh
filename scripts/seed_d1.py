#!/usr/bin/env python3
"""D1 (local / remote) へマイグレーションおよび seed_*.sql を日次書込上限内で分割適用するヘルパー。"""

import argparse
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

if sys.platform == 'win32':
    if sys.stdout and hasattr(sys.stdout, 'reconfigure'):
        try:
            sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass
    if sys.stderr and hasattr(sys.stderr, 'reconfigure'):
        try:
            sys.stderr.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import d1_ledger

BASE_DIR = os.path.dirname(_SCRIPT_DIR)
DEFAULT_REMOTE_MAX_WRITES = 95_000  # D1 Free プラン日次上限 100,000 rows_written に対する安全予算
DEFAULT_MULT_NODES = 3.0

_BATCH_NUM_RE = re.compile(r'(\d+)')
_QUOTA_ERR_RE = re.compile(
    r'(?:daily|rows[ _]?written|free|write).{0,40}(?:limit|exceeded|quota)'
    r'|(?:exceeded|reached).{0,40}(?:limit|quota|writes)'
    r'|too many writes',
    re.IGNORECASE,
)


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


def _batch_sort_key(path: str) -> Tuple[int, str]:
    base = os.path.basename(path)
    m = _BATCH_NUM_RE.search(base)
    return (int(m.group(1)) if m else 0, base)


def atomic_write_json(path: str, payload: Any) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp_path = f'{path}.tmp'
    with open(tmp_path, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def count_sql_statements(sql_path: str) -> Dict[str, int]:
    """SQL バッチ内のテーブル別 INSERT / DELETE 行数を集計する。"""
    counts = {'meta': 0, 'nodes': 0, 'edges': 0, 'other': 0}
    with open(sql_path, 'r', encoding='utf-8') as f:
        for line in f:
            s = line.lstrip()
            if not s or s.startswith('--'):
                continue
            if 'INTO graph_nodes' in s or 'FROM graph_nodes' in s:
                counts['nodes'] += 1
            elif 'INTO graph_edges' in s or 'FROM graph_edges' in s:
                counts['edges'] += 1
            elif 'INTO meta_years' in s or 'FROM meta_years' in s:
                counts['meta'] += 1
            else:
                counts['other'] += 1
    return counts


def estimate_batch_writes(
    counts: Dict[str, int],
    mult_nodes: float = 2.0,
    mult_edges: float = 4.0,
) -> int:
    """実測インデックス係数を用いて D1 rows_written 消費見込みを保守的に算出する。"""
    est = (
        counts.get('nodes', 0) * max(1.0, mult_nodes)
        + counts.get('edges', 0) * max(1.0, mult_edges)
        + counts.get('meta', 0) * 1.0
        + counts.get('other', 0) * 10.0
    )
    return max(1, int(round(est)))


def parse_wrangler_json_rows_written(output_text: str) -> int:
    """`npx wrangler d1 execute --json` の標準出力から meta.rows_written 合計を抽出する。"""
    text = (output_text or '').strip()
    if not text:
        return 0
    parsed: Any = None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start = text.find('[')
        end = text.rfind(']')
        if start != -1 and end > start:
            try:
                parsed = json.loads(text[start:end + 1])
            except json.JSONDecodeError:
                parsed = None
    if isinstance(parsed, dict):
        parsed = [parsed]
    if not isinstance(parsed, list):
        return 0
    total = 0
    for item in parsed:
        if not isinstance(item, dict):
            continue
        meta = item.get('meta')
        if isinstance(meta, dict) and meta.get('rows_written') is not None:
            total += int(meta['rows_written'])
    return total


def is_daily_write_limit_error(err_text: str) -> bool:
    return bool(_QUOTA_ERR_RE.search(err_text or ''))


def run_wrangler_sql(db_name: str, sql_path: str, remote: bool) -> Tuple[bool, int, str]:
    cmd = [
        'npx.cmd' if os.name == 'nt' else 'npx',
        'wrangler', 'd1', 'execute', db_name,
        '--remote' if remote else '--local',
        '--yes',
        '--json',
        '--file', sql_path,
    ]
    res = subprocess.run(cmd, cwd=BASE_DIR, capture_output=True, text=True, encoding='utf-8', errors='replace')
    rows_written = parse_wrangler_json_rows_written(res.stdout)
    if res.returncode != 0:
        err_msg = f'{res.stdout}\n{res.stderr}'.strip()
        return False, rows_written, err_msg
    return True, rows_written, ''


def _compute_manifest_hash(manifest_path: str) -> str:
    with open(manifest_path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()[:16]


def _default_state(db_name: str, manifest_hash: str, total_batches: int) -> Dict[str, Any]:
    return {
        'db_name': db_name,
        'manifest_hash': manifest_hash,
        'total_batches': total_batches,
        'init_applied': False,
        'last_completed_index': 0,
        'total_rows_inserted': 0,
        'total_d1_rows_written': 0,
        'mult_nodes': DEFAULT_MULT_NODES,
        'mult_edges': 4.0,
        'runs': [],
    }


def _print_status(state_path: Optional[str], total_batches: int, max_writes: int) -> None:
    if not state_path or not os.path.exists(state_path):
        print(f'[STATUS] 未実行 (0/{total_batches} バッチ, 次回開始: #1, 日次予算上限: {max_writes:,} rows_written)')
        return
    with open(state_path, 'r', encoding='utf-8') as f:
        st = json.load(f)
    done = int(st.get('last_completed_index', 0))
    tot = int(st.get('total_batches', total_batches)) or total_batches
    pct = (done * 100.0 / tot) if tot else 0.0
    today_utc = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    today_writes = sum(int(r.get('d1_rows_written', 0)) for r in st.get('runs', []) if r.get('utc_date') == today_utc)
    remaining = max(0, tot - done)
    print(
        f'[STATUS] {done}/{tot} バッチ完了 ({pct:.1f}%), '
        f'挿入行数累計={int(st.get("total_rows_inserted", 0)):,}, '
        f'D1書込累計={int(st.get("total_d1_rows_written", 0)):,}, '
        f'本日(UTC {today_utc})={today_writes:,}/{max_writes:,}, '
        f'残={remaining} バッチ'
    )


def seed_batches(
    *,
    db_name: str,
    batches_dir: str,
    remote: bool,
    start_index: Optional[int] = None,
    skip_init: bool = False,
    max_writes: Optional[int] = None,
    state_file: Optional[str] = None,
    reset: bool = False,
    force_today: bool = False,
    init_sql_path: Optional[str] = None,
    diff_mode: bool = False,
    ledger_path: Optional[str] = None,
    sql_runner: Optional[Callable[[str, str, bool], Tuple[bool, int, str]]] = None,
    utc_date_provider: Optional[Callable[[], str]] = None,
) -> Dict[str, Any]:
    mode = 'REMOTE' if remote else 'LOCAL'
    if diff_mode:
        mode = f'{mode}][DIFF'
        skip_init = True
    runner = sql_runner or run_wrangler_sql
    today_utc = utc_date_provider() if utc_date_provider else datetime.now(timezone.utc).strftime('%Y-%m-%d')
    eff_max_writes = DEFAULT_REMOTE_MAX_WRITES if (max_writes is None and remote) else (0 if max_writes is None else max(0, int(max_writes)))

    manifest_path = os.path.join(batches_dir, 'manifest.json')
    with open(manifest_path, 'r', encoding='utf-8') as f:
        manifest_obj = json.load(f)
    manifest_hash = _compute_manifest_hash(manifest_path)
    batch_files = sorted(glob.glob(os.path.join(batches_dir, 'seed_*.sql')), key=_batch_sort_key)
    total = len(batch_files)
    if total == 0:
        if diff_mode and int(manifest_obj.get('batch_count', 0)) == 0:
            print(f'[{mode}] 差分 0 件のため投入不要です。')
            return _default_state(db_name, manifest_hash, 0)
        print(f'[ERROR] No seed_*.sql files found in {batches_dir}', file=sys.stderr)
        sys.exit(1)

    eff_ledger_path = ledger_path or d1_ledger.default_ledger_path('public' if remote else 'local')
    batch_deltas: Dict[str, Dict[str, Any]] = {}
    if diff_mode:
        if not os.path.exists(eff_ledger_path):
            print(f'[ERROR] Refusing --diff seed: ledger not found at {eff_ledger_path}', file=sys.stderr)
            sys.exit(1)
        deltas_path = os.path.join(batches_dir, 'batch_deltas.json')
        if os.path.exists(deltas_path):
            with open(deltas_path, 'r', encoding='utf-8') as f:
                batch_deltas = json.load(f)

    eff_state_file = state_file
    if eff_state_file is None and remote:
        eff_state_file = os.path.join(batches_dir, '.remote_seed_state.json')

    if eff_state_file and os.path.exists(eff_state_file) and not reset:
        with open(eff_state_file, 'r', encoding='utf-8') as f:
            state = json.load(f)
        if state.get('manifest_hash') != manifest_hash:
            if diff_mode:
                # 新しい diff バッチ生成時は状態ファイルを新 manifest で安全にリセット
                state = _default_state(db_name, manifest_hash, total)
            elif int(state.get('last_completed_index', 0)) > 0:
                print(
                    '[ERROR] manifest.json has changed since partial seed started. '
                    'Pass --reset to recreate remote tables cleanly.',
                    file=sys.stderr,
                )
                sys.exit(1)
        state['total_batches'] = total
    else:
        state = _default_state(db_name, manifest_hash, total)

    if start_index is not None:
        effective_start = max(1, int(start_index))
    else:
        effective_start = int(state.get('last_completed_index', 0)) + 1

    if effective_start > total:
        print(f'[{mode}] すでに全 {total}/{total} バッチ投入完了済みです。')
        return state

    today_prior_writes = 0
    if not force_today:
        today_prior_writes = sum(
            int(r.get('d1_rows_written', 0))
            for r in state.get('runs', [])
            if r.get('utc_date') == today_utc
        )

    if eff_max_writes > 0 and today_prior_writes >= eff_max_writes:
        print(
            f'[{mode}] 本日(UTC {today_utc})の書込予算に到達済みです '
            f'({today_prior_writes:,} / {eff_max_writes:,} rows_written)。'
            f'次回(UTC 00:00 / JST 09:00 以降)にバッチ #{effective_start}/{total} から再開してください: '
            'npm run d1:seed:remote'
        )
        return state

    session_writes = 0
    session_rows_inserted = 0
    session_batches = 0
    session_start_batch: Optional[int] = None
    run_entry: Optional[Dict[str, Any]] = None

    def _record_progress(d1_writes: int, inserted_rows: int, batch_idx: Optional[int]) -> None:
        nonlocal run_entry, session_start_batch
        state['total_d1_rows_written'] = int(state.get('total_d1_rows_written', 0)) + d1_writes
        state['total_rows_inserted'] = int(state.get('total_rows_inserted', 0)) + inserted_rows
        if batch_idx is not None:
            state['last_completed_index'] = batch_idx
            if session_start_batch is None:
                session_start_batch = batch_idx
        if eff_state_file:
            if run_entry is None:
                run_entry = {
                    'utc_date': today_utc,
                    'start_batch': session_start_batch or effective_start,
                    'end_batch': int(state['last_completed_index']),
                    'batches': session_batches,
                    'rows_inserted': session_rows_inserted,
                    'd1_rows_written': session_writes,
                }
                state.setdefault('runs', []).append(run_entry)
            else:
                run_entry['end_batch'] = int(state['last_completed_index'])
                run_entry['batches'] = session_batches
                run_entry['rows_inserted'] = session_rows_inserted
                run_entry['d1_rows_written'] = session_writes
            atomic_write_json(eff_state_file, state)

    if not skip_init and not state.get('init_applied', False) and effective_start == 1:
        eff_init_sql = init_sql_path or os.path.join(BASE_DIR, 'migrations', '0001_init.sql')
        if not os.path.exists(eff_init_sql):
            print(f'[ERROR] Required migration SQL not found: {eff_init_sql}', file=sys.stderr)
            sys.exit(1)
        print(f'[{mode}] Applying {os.path.basename(eff_init_sql)}...')
        ok, init_writes, err_msg = runner(db_name, eff_init_sql, remote)
        if not ok:
            print(f'[ERROR] {os.path.basename(eff_init_sql)} failed:\n{err_msg}', file=sys.stderr)
            sys.exit(1)
        state['init_applied'] = True
        session_writes += init_writes
        _record_progress(init_writes, 0, None)

    mult_nodes = float(state.get('mult_nodes', DEFAULT_MULT_NODES))
    mult_edges = float(state.get('mult_edges', 4.0))

    print(
        f'[{mode}] Seeding batches #{effective_start}..#{total} from {batches_dir} '
        f'(budget={eff_max_writes if eff_max_writes > 0 else "unlimited"}, today_used={today_prior_writes:,})...'
    )

    stopped_reason = 'completed'
    for idx in range(effective_start, total + 1):
        bf = batch_files[idx - 1]
        counts = count_sql_statements(bf)
        row_cnt = counts['nodes'] + counts['edges'] + counts['meta']
        est_writes = estimate_batch_writes(counts, mult_nodes=mult_nodes, mult_edges=mult_edges)

        if eff_max_writes > 0 and (today_prior_writes + session_writes + est_writes) > eff_max_writes:
            can_force_first = (today_prior_writes == 0 and session_batches == 0 and est_writes <= 100_000)
            if not can_force_first:
                stopped_reason = 'budget'
                break

        ok, actual_writes, err_msg = runner(db_name, bf, remote)
        if not ok:
            if is_daily_write_limit_error(err_msg):
                stopped_reason = 'quota'
                print(
                    f'[{mode}] D1 daily write quota hit at batch #{idx} ({os.path.basename(bf)}); '
                    f'stopping cleanly at batch #{idx - 1}.',
                    file=sys.stderr,
                )
                break
            print(f'[ERROR] {os.path.basename(bf)} failed:\n{err_msg}', file=sys.stderr)
            sys.exit(1)

        eff_writes = actual_writes if actual_writes > 0 else est_writes
        # Update observed per-row D1 index multiplier
        if actual_writes > 0 and row_cnt > 0:
            obs_ratio = max(1.0, actual_writes / float(row_cnt))
            if counts['edges'] == 0 and counts['nodes'] > 0:
                mult_nodes = round(max(1.0, obs_ratio), 3)
                state['mult_nodes'] = mult_nodes
            elif counts['nodes'] == 0 and counts['edges'] > 0:
                mult_edges = round(max(1.0, obs_ratio), 3)
                state['mult_edges'] = mult_edges

        session_batches += 1
        session_rows_inserted += row_cnt
        session_writes += eff_writes
        if diff_mode and eff_ledger_path and batch_deltas:
            bf_name = os.path.basename(bf)
            if bf_name in batch_deltas:
                d1_ledger.apply_batch_delta(eff_ledger_path, batch_deltas[bf_name])
        _record_progress(eff_writes, row_cnt, idx)

        if session_batches % 10 == 0 or idx == total:
            pct = idx * 100.0 / total
            print(
                f'  [{mode}] {idx}/{total} ({pct:.1f}%) '
                f'session_writes={session_writes:,} (today={today_prior_writes + session_writes:,})'
            )

    done_idx = int(state.get('last_completed_index', 0))
    remaining = max(0, total - done_idx)
    if remaining == 0:
        if not diff_mode and eff_ledger_path:
            ledger_target_src = os.path.join(batches_dir, 'ledger_target.sqlite')
            if os.path.exists(ledger_target_src):
                d1_ledger.install_ledger_snapshot(ledger_target_src, eff_ledger_path)
                print(f'[{mode}] ハッシュ台帳を最新化しました: {eff_ledger_path}')
        print(
            f'[{mode}] 完了! 全 {total}/{total} バッチ投入済み '
            f'(累計挿入={int(state["total_rows_inserted"]):,}行, 累計D1書込={int(state["total_d1_rows_written"]):,})'
        )
    else:
        pct = done_idx * 100.0 / total
        print(
            f'[{mode}] 本日分停止 ({stopped_reason}): {done_idx}/{total} バッチ完了 ({pct:.1f}%), '
            f'今回書込={session_writes:,} (本日累計={today_prior_writes + session_writes:,}), '
            f'残={remaining} バッチ。次回(UTC 00:00 / JST 09:00 以降)は "npm run d1:seed:remote" で再開してください。'
        )
    return state


def main():
    parser = argparse.ArgumentParser(description='Seed FundMesh Cloudflare D1 database with daily quota splitting')
    parser.add_argument('--db-name', default='fundmesh-db')
    parser.add_argument('--remote', action='store_true', help='リモート本番D1へ投入する')
    parser.add_argument('--batches-dir', default=None, help='SQLバッチディレクトリ')
    parser.add_argument('--start-index', type=int, default=None, help='再開用バッチ番号 (1始まり)')
    parser.add_argument('--skip-init', action='store_true', help='0001_init.sql をスキップ')
    parser.add_argument('--max-writes', type=int, default=None, help='1日あたりの D1 rows_written 上限 (remote既定: 95000, local既定: 0=無制限)')
    parser.add_argument('--state-file', default=None, help='再開状態の保存JSONファイルパス')
    parser.add_argument('--reset', action='store_true', help='再開状態を初期化し、0001_init.sql から再投入する')
    parser.add_argument('--status', action='store_true', help='現在の分割投入進捗を表示して終了する')
    parser.add_argument('--force-today', action='store_true', help='同日(UTC)の累計消費チェックを無視して追記実行する')
    parser.add_argument('--diff', action='store_true', help='差分 SQL バッチを投入し、成功バッチごとに d1_ledger.sqlite を更新する')
    parser.add_argument('--ledger', default=None, help='D1 ハッシュ台帳 SQLite パス')
    args = parser.parse_args()

    default_sub = ('seed_batches_public' if args.remote else 'seed_batches_local') + ('_diff' if args.diff else '')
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
    with open(manifest_path, 'r', encoding='utf-8') as f:
        manifest_obj = json.load(f)

    batch_files = sorted(glob.glob(os.path.join(batches_dir, 'seed_*.sql')), key=_batch_sort_key)
    total = len(batch_files)
    if total == 0:
        if args.diff and int(manifest_obj.get('batch_count', 0)) == 0:
            print('[DIFF] 差分 0 件のため投入不要です。')
            return
        print(f'[ERROR] No seed_*.sql files found in {batches_dir}', file=sys.stderr)
        sys.exit(1)

    eff_max_writes = DEFAULT_REMOTE_MAX_WRITES if (args.max_writes is None and args.remote) else (0 if args.max_writes is None else max(0, int(args.max_writes)))
    eff_state_file = args.state_file if args.state_file is not None else (os.path.join(batches_dir, '.remote_seed_state.json') if args.remote else None)

    if args.status:
        _print_status(eff_state_file, total, eff_max_writes)
        return

    seed_batches(
        db_name=args.db_name,
        batches_dir=batches_dir,
        remote=args.remote,
        start_index=args.start_index,
        skip_init=args.skip_init,
        max_writes=args.max_writes,
        state_file=args.state_file,
        reset=args.reset,
        force_today=args.force_today,
        diff_mode=args.diff,
        ledger_path=args.ledger,
    )


if __name__ == '__main__':
    main()
