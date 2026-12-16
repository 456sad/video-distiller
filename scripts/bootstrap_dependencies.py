#!/usr/bin/env python3
"""Check and install portable per-user dependencies for video-distiller."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


# Core: needed for download + evidence + motion analysis.
REQUIRED = {
    "yt_dlp": "yt-dlp",
    "numpy": "numpy",
    "requests": "requests",
    "playwright": "playwright",
}
# Optional: only needed for narration transcription.
OPTIONAL = {
    "faster_whisper": "faster-whisper",
}
PROXY_ENV_KEYS = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "no_proxy",
)


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Bootstrap video-distiller dependencies.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Check only; make no changes.")
    mode.add_argument("--install", action="store_true", help="Install missing core packages per user.")
    parser.add_argument(
        "--with-whisper",
        action="store_true",
        help="Also install optional faster-whisper when installing.",
    )
    parser.add_argument(
        "--install-browser",
        action="store_true",
        help="Install Playwright Chromium even when a supported system browser exists.",
    )
    parser.add_argument(
        "--use-env-proxy",
        action="store_true",
        help="Keep proxy environment variables when downloading Playwright Chromium.",
    )
    return parser.parse_args()


def module_present(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def pip_install(packages: list[str]) -> None:
    if not packages:
        return
    pip_check = subprocess.run(
        [sys.executable, "-m", "pip", "--version"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if pip_check.returncode != 0:
        subprocess.run([sys.executable, "-m", "ensurepip", "--upgrade"], check=True)
    command = [sys.executable, "-m", "pip", "install", "--upgrade"]
    if sys.prefix == sys.base_prefix:
        command.append("--user")
    subprocess.run([*command, *packages], check=True)


def install_playwright_chromium(use_env_proxy: bool) -> None:
    env = os.environ.copy()
    if not use_env_proxy:
        # Playwright browser downloads frequently stall behind local proxy tunnels.
        for key in PROXY_ENV_KEYS:
            env.pop(key, None)
    subprocess.run(
        [sys.executable, "-m", "playwright", "install", "chromium"],
        env=env,
        check=True,
    )


def browser_candidates() -> list[Path]:
    found: list[Path] = []
    if sys.platform == "win32":
        roots = [
            os.environ.get("PROGRAMFILES", ""),
            os.environ.get("PROGRAMFILES(X86)", ""),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        suffixes = [
            ("Google", "Chrome", "Application", "chrome.exe"),
            ("Microsoft", "Edge", "Application", "msedge.exe"),
            ("BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
            ("Chromium", "Application", "chrome.exe"),
        ]
        for root in roots:
            if root:
                for suffix in suffixes:
                    found.append(Path(root).joinpath(*suffix))
    elif sys.platform == "darwin":
        found.extend([
            Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
            Path("/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"),
            Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
        ])
    else:
        for name in (
            "google-chrome",
            "google-chrome-stable",
            "chromium",
            "chromium-browser",
            "microsoft-edge",
            "brave-browser",
        ):
            executable = shutil.which(name)
            if executable:
                found.append(Path(executable))
    return [path for path in found if path.is_file()]


def playwright_browser() -> str | None:
    if not module_present("playwright"):
        return None
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            path = Path(playwright.chromium.executable_path)
            return str(path) if path.is_file() else None
    except Exception:
        return None


def ffmpeg_status() -> str | None:
    system = shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")
    if system:
        return system
    if not module_present("imageio_ffmpeg"):
        return None
    try:
        import imageio_ffmpeg

        path = Path(imageio_ffmpeg.get_ffmpeg_exe())
        return str(path) if path.is_file() else None
    except Exception:
        return None


def status_payload() -> dict:
    modules = {name: module_present(name) for name in {**REQUIRED, "imageio_ffmpeg": "imageio-ffmpeg"}}
    optional_modules = {name: module_present(name) for name in OPTIONAL}
    system_browsers = [str(path) for path in browser_candidates()]
    bundled_browser = playwright_browser()
    return {
        "python": sys.executable,
        "python_version": list(sys.version_info[:3]),
        "supported_python": sys.version_info >= (3, 10),
        "modules": modules,
        "optional_modules": optional_modules,
        "ffmpeg": ffmpeg_status(),
        "system_browsers": system_browsers,
        "playwright_chromium": bundled_browser,
        "browser_ready": bool(system_browsers or bundled_browser),
        "optional_missing": sorted(
            package for module, package in OPTIONAL.items() if not optional_modules.get(module)
        ),
        "note": (
            "faster-whisper is optional and only needed for narration transcription "
            "(install with --install --with-whisper). numpy is used by camera-motion measurement."
        ),
    }


def main() -> int:
    args = arguments()
    install_mode = args.install or (not args.check and not args.install)
    if sys.version_info < (3, 10):
        print("Python 3.10 or newer is required.", file=sys.stderr)
        return 2

    before = status_payload()
    missing = [package for module, package in REQUIRED.items() if not before["modules"][module]]
    if not before["ffmpeg"] and not before["modules"]["imageio_ffmpeg"]:
        missing.append("imageio-ffmpeg")
    if args.with_whisper:
        for module, package in OPTIONAL.items():
            if not before["optional_modules"].get(module):
                missing.append(package)

    if install_mode:
        try:
            pip_install(missing)
            after_packages = status_payload()
            if args.install_browser or not after_packages["browser_ready"]:
                install_playwright_chromium(use_env_proxy=args.use_env_proxy)
        except subprocess.CalledProcessError as exc:
            print(f"Dependency installation failed: {exc}", file=sys.stderr)
            return 5

    final = status_payload()
    final["missing_packages"] = [package for module, package in REQUIRED.items() if not final["modules"][module]]
    if not final["ffmpeg"] and not final["modules"]["imageio_ffmpeg"]:
        final["missing_packages"].append("imageio-ffmpeg")
    print(json.dumps(final, ensure_ascii=False, indent=2))
    if final["missing_packages"]:
        return 10
    if not final["ffmpeg"]:
        return 11
    if not final["browser_ready"]:
        return 12
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
