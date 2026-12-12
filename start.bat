@echo off & (where python >nul 2>&1 && python -x "%~f0" %* || (where py >nul 2>&1 && py -x "%~f0" %* || (echo [ERROR] Python is not installed. & pause))) & exit /b
# -*- coding: utf-8 -*-
r"""
FundMesh ローカルサーバー起動スクリプト
- プライマリポート: 8012 (D:\dev\Orchestration\ports.json 準拠)
- フォールバックポート: 8062 (8062..8099)
- 二重起動防止: すでに 8012 (または記録ポート) で稼働中なら既存サーバーを再利用しブラウザを開く
- 未稼働時: dist/ を確認（未ビルド時は npm run build）し、wrangler dev --local をバックグラウンド起動して .server_port / .server_pid を記録
"""

import argparse
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT_DIR = Path(__file__).resolve().parent
DIST_DIR = ROOT_DIR / "dist"
PRIMARY_PORT = 8012
FALLBACK_PORT = 8062
HEALTH_PATH = "/"
PORT_FILE = ROOT_DIR / ".server_port"
PID_FILE = ROOT_DIR / ".server_pid"


def is_http_alive(port: int, health_path: str = HEALTH_PATH, timeout: float = 1.0) -> bool:
    """指定ポートのサーバーが正常な HTTP 応答 (2xx/3xx) を返せるかを判定 (404 等の陳腐化サーバーは不可)"""
    url = f"http://127.0.0.1:{port}{health_path}"
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 400
    except urllib.error.HTTPError as e:
        return 200 <= e.code < 400
    except Exception:
        return False


def _kill_pid_tree(pid: int) -> None:
    """指定 PID のプロセスツリーを安全に終了する"""
    if pid <= 0:
        return
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        try:
            os.kill(pid, 15)
        except OSError:
            pass


def _is_stale_build(pid_file: Path, dist_index: Path) -> bool:
    """現在の起動プロセスより新しい dist/index.html がビルドされているかを判定"""
    if not pid_file.exists() or not dist_index.exists():
        return False
    try:
        return dist_index.stat().st_mtime > pid_file.stat().st_mtime
    except OSError:
        return False


def is_port_in_use(port: int) -> bool:
    """Windows 特有の多重バインド防止 (SO_EXCLUSIVEADDRUSE) を含めてポート空き状況を判定"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.25)
        if s.connect_ex(("127.0.0.1", port)) == 0:
            return True

    for bind_host in ("0.0.0.0", "127.0.0.1"):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE") and sys.platform == "win32":
                try:
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                except OSError:
                    pass
            try:
                s.bind((bind_host, port))
            except OSError:
                return True
    return False


def find_available_port() -> int:
    """8012 -> 8062 -> 8063..8099 の順で空きポートを探索"""
    if not is_port_in_use(PRIMARY_PORT):
        return PRIMARY_PORT
    for p in range(FALLBACK_PORT, 8100):
        if not is_port_in_use(p):
            return p
    raise RuntimeError("ポート 8012 およびフォールバックポート 8062..8099 がすべて使用中です。")


def read_int_file(file_path: Path) -> int | None:
    if file_path.exists():
        try:
            txt = file_path.read_text(encoding="utf-8").strip()
            return int(txt) if txt.isdigit() else None
        except Exception:
            pass
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description="FundMesh Local Server Starter")
    parser.add_argument("-n", "--no-browser", action="store_true", help="起動後にブラウザを自動で開かない")
    parser.add_argument("-p", "--port", type=int, default=None, help="明示的に使用するポート番号")
    parser.add_argument("-r", "--restart", action="store_true", help="既存プロセスを再起動してから開始する")
    args = parser.parse_args()

    print("=" * 64)
    print("  FundMesh - 政治資金フロー ネットワーク可視化")
    print("  Local Server Starter (Workers + D1 + Assets)")
    print("=" * 64)

    # 0. ABR ジオコーダーサーバーの必須同時起動 (Fail-Fast: 未稼働・起動失敗時は即時停止)
    abr_ensurer = ROOT_DIR / "scripts" / "ensure_abr_server.py"
    if not abr_ensurer.exists():
        print(f"[エラー] 必須スクリプトが見つかりません: {abr_ensurer}", file=sys.stderr)
        if not args.no_browser:
            input("Enterキーを押して終了してください...")
        sys.exit(1)
    abr_proc = subprocess.run([sys.executable, str(abr_ensurer)], cwd=str(ROOT_DIR), check=False)
    if abr_proc.returncode != 0:
        print("[エラー] AbrGeocoder サーバーの起動または接続確認に失敗したため、FundMesh の起動を中止します。", file=sys.stderr)
        if not args.no_browser:
            input("Enterキーを押して終了してください...")
        sys.exit(abr_proc.returncode)

    # 1. 記録済みプロセスの陳腐化判定 (再ビルド後の 404/旧プロセス残存時はクリーンに再起動)
    saved_pid = read_int_file(PID_FILE)
    saved_port = read_int_file(PORT_FILE)
    dist_index = DIST_DIR / "index.html"
    check_port = saved_port or PRIMARY_PORT
    should_recycle = False
    if args.restart:
        should_recycle = True
    elif saved_pid is not None:
        if _is_stale_build(PID_FILE, dist_index) or not is_http_alive(check_port):
            should_recycle = True

    if should_recycle and saved_pid is not None:
        print(f"[*] 古い/応答不正なサーバープロセス (PID: {saved_pid}, Port: {check_port}) を停止して再起動します...")
        _kill_pid_tree(saved_pid)
        wait_t0 = time.time()
        while time.time() - wait_t0 < 5.0 and is_port_in_use(check_port):
            time.sleep(0.2)

    # 1b. すでに稼働中かチェック (8012 または .server_port の保存ポート)
    active_port = None
    if not args.restart:
        if is_http_alive(PRIMARY_PORT):
            active_port = PRIMARY_PORT
        elif saved_port and is_http_alive(saved_port):
            active_port = saved_port

    if active_port is not None:
        url = f"http://localhost:{active_port}/"
        print(f"[*] サーバーは既にポート {active_port} にて稼働中です。")
        if not args.no_browser:
            print(f"[*] ブラウザを開きます: {url}")
            webbrowser.open(url)
        else:
            print(f"[*] URL: {url}")
        print("=" * 64)
        return

    # 2. dist/index.html が無ければビルド
    if not (DIST_DIR / "index.html").exists():
        print("[*] dist/index.html が見つからないため npm run build を実行します...")
        npm_cmd = "npm.cmd" if sys.platform == "win32" else "npm"
        subprocess.run([npm_cmd, "run", "build"], cwd=str(ROOT_DIR), check=True)

    # 3. 空きポートを探索
    target_port = args.port
    if target_port is None:
        try:
            target_port = find_available_port()
        except RuntimeError as e:
            print(f"[エラー] {e}", file=sys.stderr)
            input("Enterキーを押して終了してください...")
            sys.exit(1)

    if target_port != PRIMARY_PORT:
        print(f"[!] デフォルトポート {PRIMARY_PORT} は使用中のため、フォールバックポート {target_port} を使用します。")

    print(f"[*] ポート {target_port} で wrangler dev --local を起動しています...")

    # 4. バックグラウンドで npx wrangler dev --local を起動
    creation_flags = 0
    if sys.platform == "win32":
        creation_flags = (
            subprocess.CREATE_NEW_PROCESS_GROUP
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )

    npx_cmd = "npx.cmd" if sys.platform == "win32" else "npx"
    server_cmd = [
        npx_cmd,
        "wrangler",
        "dev",
        "--local",
        "--ip",
        "127.0.0.1",
        "--port",
        str(target_port),
    ]
    try:
        proc = subprocess.Popen(
            server_cmd,
            cwd=str(ROOT_DIR),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creation_flags,
            close_fds=True,
        )
    except Exception as e:
        print(f"[エラー] サーバーの起動に失敗しました: {e}", file=sys.stderr)
        if not args.no_browser:
            input("Enterキーを押して終了してください...")
        sys.exit(1)

    # 5. .server_port と .server_pid に保存
    try:
        PORT_FILE.write_text(str(target_port), encoding="utf-8")
        PID_FILE.write_text(str(proc.pid), encoding="utf-8")
    except Exception as e:
        print(f"[警告] .server_port / .server_pid の記録に失敗しました: {e}", file=sys.stderr)

    # 6. サーバー応答待機 (ヘルスチェック / Fail-Fast)
    print(f"[*] サーバーの応答を確認中 (ポート: {target_port})...")
    t0 = time.time()
    ready = False
    while time.time() - t0 < 20.0:
        if proc.poll() is not None:
            print(f"[エラー] FundMesh サーバープロセスが異常終了しました (code={proc.returncode})。", file=sys.stderr)
            if not args.no_browser:
                input("Enterキーを押して終了してください...")
            sys.exit(1)
        if is_http_alive(target_port):
            ready = True
            break
        time.sleep(0.3)

    url = f"http://localhost:{target_port}/"
    if not ready:
        print(f"[エラー] ポート {target_port} での FundMesh サーバー応答待機がタイムアウトしました。", file=sys.stderr)
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            proc.terminate()
        if not args.no_browser:
            input("Enterキーを押して終了してください...")
        sys.exit(1)

    print(f"[*] サーバーが正常に起動しました (PID: {proc.pid}, Port: {target_port})")

    if not args.no_browser:
        print(f"[*] ブラウザを開きます: {url}")
        webbrowser.open(url)
    else:
        print(f"[*] URL: {url}")
    print("=" * 64)


if __name__ == "__main__":
    main()
