#!/usr/bin/env python3
"""Install this extracted skill into the current user's Codex skills directory."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys


SKILL_NAME = "video-distiller"


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Install the portable video-distiller skill.")
    parser.add_argument("--target", default="", help="Override the destination skill directory.")
    parser.add_argument("--skip-dependencies", action="store_true")
    parser.add_argument("--install-browser", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = arguments()
    source = Path(__file__).resolve().parent.parent
    codex_root = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))).expanduser().resolve()
    target = Path(args.target).expanduser().resolve() if args.target else codex_root / "skills" / SKILL_NAME
    if source != target:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, target, dirs_exist_ok=True)
    if not args.skip_dependencies:
        command = [sys.executable, str(target / "scripts" / "bootstrap_dependencies.py"), "--install"]
        if args.install_browser:
            command.append("--install-browser")
        subprocess.run(command, check=True)
    print(f"SKILL_PATH={target}")
    print(f"Invoke with: ${SKILL_NAME}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
