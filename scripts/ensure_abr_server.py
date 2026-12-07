#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
FundMesh 起動時に Giin 配下の Digital Agency ABR Geocoder REST サーバー (Port 8013) を
必ず同時起動・死活確認する。未導入・DB未構築・起動失敗時はフォールバックせず即時終了する。
"""

import argparse
import os
from pathlib import Path
import subprocess
import sys

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

FUNDMESH_ROOT = Path(__file__).resolve().parent.parent


def resolve_giin_dir(giin_dir: str | None = None) -> Path:
    if giin_dir and giin_dir.strip():
        return Path(os.path.expanduser(giin_dir.strip())).resolve()
    env_dir = os.environ.get("GIIN_DIR", "").strip()
    if env_dir:
        return Path(os.path.expanduser(env_dir)).resolve()
    return (FUNDMESH_ROOT.parent / "Giin").resolve()


def ensure_abr_running(giin_dir: Path, build_if_missing: bool = False) -> None:
    starter = giin_dir / "scripts" / "start_abr_server.py"
    if not starter.exists():
        raise FileNotFoundError(
            f"[FAIL-FAST] Giin ABR server starter not found: {starter}. "
            "Set GIIN_DIR environment variable if Giin is located elsewhere."
        )
    cmd = [sys.executable, str(starter)]
    if build_if_missing:
        cmd.append("--build-if-missing")
    proc = subprocess.run(cmd, cwd=str(giin_dir), check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"[FAIL-FAST] Failed to start AbrGeocoder server via {starter} (exit={proc.returncode})."
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Ensure AbrGeocoder server is running for FundMesh")
    parser.add_argument("--giin-dir", default=None, help="Path to Giin repository root")
    parser.add_argument("--build-if-missing", action="store_true", help="Allow building ABR DB if missing")
    args = parser.parse_args()

    try:
        ensure_abr_running(resolve_giin_dir(args.giin_dir), build_if_missing=args.build_if_missing)
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
