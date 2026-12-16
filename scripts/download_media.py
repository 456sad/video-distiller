#!/usr/bin/env python3
"""Download one video from any supported platform.

Strategy, in order:
1. Extract and normalize the URL from raw text/share copy (including Douyin modal_id links).
2. yt-dlp directly (fast path; covers YouTube, Bilibili, SoundCloud and most open sites).
3. Visible persistent browser:
   - Douyin works try the authenticated page detail API first (avoids ads/feed contamination),
     waiting for lawful login/verification when needed.
   - Other sites (Xiaohongshu, X, etc.) inspect active <video> elements and network responses,
     waiting for login/verification when no media is observed immediately.

The browser fallback never reads the user's everyday browser profile. It uses an isolated
profile under ~/.cache/video-distiller/browser-profile so login stays scoped to this tool.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import mimetypes
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time
from urllib.parse import parse_qs, urlparse


MEDIA_SUFFIXES = {".mp4", ".m4v", ".mov", ".webm", ".mkv", ".flv", ".ts"}
MEDIA_HINTS = (
    "video", "play", "douyinvod", "bytecdn", "aweme", "xhscdn",
    "twimg", "googlevideo", "bilivideo", "akamaized", "cloudfront", "m3u8",
)
HLS_SUFFIXES = (".m3u8", ".mpd")
SKIP_HINTS = (
    "avatar", "cover", "thumb", "poster", "preview", "logo", "icon", "emoji",
    "sprite", "/ad/", "ad.", "doubleclick", "captcha", "verify", "login-bg",
)
URL_RE = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+", re.I)
TRAILING_PUNCT = ".,;!?)]}\"'"
PROXY_ENV_KEYS = (
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
    "http_proxy", "https_proxy", "all_proxy",
)

# Domains that resolve directly from mainland networks. Avoid proxies so domestic CDN
# throughput stays high and signed URLs do not fail exit-IP checks.
DOMESTIC_HINTS = (
    "douyin", "iesdouyin", "douyinvod", "douyinpic", "snssdk",
    "xiaohongshu", "xhslink", "xhscdn",
    "bilibili", "b23.tv", "bilivideo", "hdslb", "acgvideo",
    "163.com", "music.126", "qq.com", "kugou", "kuwo",
    "iqiyi", "youku", "mgtv", "weibo", "t.cn", "sinaimg", "zhihu",
    "kuaishou", "gifshow", "ixigua", "toutiao", "weixin.qq.com",
)
# Domains that commonly require a proxy from mainland networks.
OVERSEAS_HINTS = (
    "x.com", "twitter.com", "t.co", "twimg.com",
    "youtube.com", "youtu.be", "googlevideo",
    "instagram", "facebook", "fbcdn", "threads.net",
    "soundcloud", "bandcamp", "vimeo", "twitch",
    "tiktok", "spotify", "reddit", "pinterest", "tumblr", "dailymotion",
)
DEFAULT_PROXY_CANDIDATES = (
    "http://127.0.0.1:7890",
    "http://127.0.0.1:7897",
    "http://127.0.0.1:10809",
    "http://127.0.0.1:1080",
)


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Download one video from a supported platform.")
    parser.add_argument("url", help="Video URL or share text containing a URL.")
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--name", default="source", help="Base filename, no extension.")
    parser.add_argument(
        "--browser",
        default="",
        help="Visible-browser fallback: chrome/edge/brave/chromium or an executable path.",
    )
    parser.add_argument("--no-browser", action="store_true", help="Do not fall back to a browser session.")
    parser.add_argument("--wait-seconds", type=int, default=12, help="Initial page settle time before harvesting.")
    parser.add_argument(
        "--login-wait-seconds",
        type=int,
        default=120,
        help="Max time to wait for manual login/verification in the visible browser window.",
    )
    parser.add_argument(
        "--proxy",
        default="auto",
        help=(
            "auto = proxy overseas/unreachable sites and keep domestic sites direct (default); "
            "off = never proxy; or an explicit http(s) proxy URL."
        ),
    )
    parser.add_argument("--install-dependency", action="store_true")
    return parser.parse_args()


def extract_and_normalize_url(raw: str) -> tuple[str, dict]:
    matches = [m.rstrip(TRAILING_PUNCT) for m in URL_RE.findall(raw or "")]
    unique = list(dict.fromkeys(m for m in matches if m))
    if not unique:
        raise ValueError("No valid http(s) URL found in input.")
    extracted = unique[0]
    parsed = urlparse(extracted)
    host = (parsed.hostname or "").lower()
    aweme_id: str | None = None
    normalized = extracted

    if host in {"douyin.com", "www.douyin.com", "m.douyin.com", "iesdouyin.com"}:
        modal_id = (parse_qs(parsed.query).get("modal_id") or [""])[0]
        video_match = re.search(r"/video/(\d{10,25})", parsed.path)
        note_match = re.search(r"/note/(\d{10,25})", parsed.path)
        if video_match:
            aweme_id = video_match.group(1)
            normalized = f"https://www.douyin.com/video/{aweme_id}"
        elif re.fullmatch(r"\d{10,25}", modal_id):
            aweme_id = modal_id
            normalized = f"https://www.douyin.com/video/{aweme_id}"
        elif note_match:
            aweme_id = note_match.group(1)
        elif "/user/" in parsed.path:
            raise ValueError("Douyin profile links are not supported; provide a single video work link.")

    meta = {
        "extracted_url": extracted,
        "normalized_url": normalized,
        "aweme_id": aweme_id,
    }
    return normalized, meta


def proxy_available(candidate: str) -> bool:
    parsed = urlparse(candidate if "://" in candidate else f"http://{candidate}")
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 7890
    try:
        with socket.create_connection((host, port), timeout=1.5):
            return True
    except OSError:
        return False


def find_available_proxy() -> str | None:
    env_candidates: list[str] = []
    for key in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"):
        value = (os.environ.get(key) or "").strip()
        if value and value not in env_candidates:
            env_candidates.append(value)
    for candidate in [*env_candidates, *DEFAULT_PROXY_CANDIDATES]:
        if proxy_available(candidate):
            return candidate
    return None


def resolve_proxy(url: str, setting: str) -> str | None:
    """Decide whether this URL should go through a proxy."""
    if setting == "off":
        return None
    if setting and setting not in {"auto", ""}:
        return setting
    host = (urlparse(url).hostname or "").lower()
    if any(hint in host for hint in DOMESTIC_HINTS):
        return None
    available = find_available_proxy()
    if any(hint in host for hint in OVERSEAS_HINTS):
        return available
    if not host:
        return None
    try:
        with socket.create_connection((host, 443), timeout=3):
            return None
    except OSError:
        return available


def build_subprocess_env(proxy: str | None) -> dict[str, str]:
    env = os.environ.copy()
    for key in PROXY_ENV_KEYS:
        env.pop(key, None)
    if proxy:
        env["HTTP_PROXY"] = proxy
        env["HTTPS_PROXY"] = proxy
        env["http_proxy"] = proxy
        env["https_proxy"] = proxy
    return env


def resolve_ffmpeg() -> str | None:
    found = shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")
    if found:
        return found
    if importlib.util.find_spec("imageio_ffmpeg") is not None:
        try:
            import imageio_ffmpeg

            bundled = imageio_ffmpeg.get_ffmpeg_exe()
            if bundled and Path(bundled).is_file():
                return bundled
        except Exception:  # noqa: BLE001
            return None
    return None


def yt_dlp_runner() -> list[str] | None:
    try:
        import yt_dlp  # noqa: F401
        return [sys.executable, "-m", "yt_dlp"]
    except ImportError:
        exe = shutil.which("yt-dlp") or shutil.which("yt-dlp.exe")
        return [exe] if exe else None


def install_yt_dlp() -> None:
    command = [sys.executable, "-m", "pip", "install", "--upgrade"]
    if sys.prefix == sys.base_prefix:
        command.append("--user")
    subprocess.run([*command, "yt-dlp"], check=True)


def is_media_url(url: str, content_type: str = "") -> bool:
    if not url or url.startswith(("blob:", "data:")):
        return False
    lowered = url.lower()
    if any(hint in lowered for hint in SKIP_HINTS):
        return False
    ctype = (content_type or "").lower()
    if ctype:
        if ctype.startswith("video/") or "mpegurl" in ctype or "dash+xml" in ctype:
            return True
        if ctype.startswith(("text/", "image/", "font/", "audio/")) or "json" in ctype or "javascript" in ctype:
            return False
    path = urlparse(lowered).path
    if any(path.endswith(suffix) for suffix in HLS_SUFFIXES):
        return True
    if any(path.endswith(suffix) for suffix in MEDIA_SUFFIXES):
        return True
    return any(hint in lowered for hint in MEDIA_HINTS) and ("video" in ctype or ".mp4" in lowered)


def try_yt_dlp(url: str, out: Path, name: str, proxy: str | None) -> tuple[bool, str]:
    runner = yt_dlp_runner()
    if runner is None:
        return False, "yt-dlp not installed"
    target = str(out / f"{name}.%(ext)s")
    command = runner + [
        "--no-playlist", "--no-overwrites", "--no-warnings", "--newline",
        "--output", target,
        "--format", "bv*+ba/b",
        "--merge-output-format", "mp4",
        "--print", "after_move:filepath",
        "--proxy", proxy if proxy else "",
    ]
    ffmpeg = resolve_ffmpeg()
    if ffmpeg:
        command.extend(["--ffmpeg-location", ffmpeg])
    if sys.platform == "win32":
        command.insert(4, "--windows-filenames")
    command.append(url)
    completed = subprocess.run(
        command,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=build_subprocess_env(proxy),
        check=False,
    )
    produced = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
    if completed.returncode == 0 and produced and Path(produced[-1]).is_file():
        return True, produced[-1]
    tail = (completed.stderr or "").strip().splitlines()
    return False, tail[-1] if tail else f"exit {completed.returncode}"


def browser_executable(preference: str) -> str | None:
    if preference and Path(preference).is_file():
        return preference
    candidates: list[Path] = []
    if sys.platform == "win32":
        roots = [
            os.environ.get("PROGRAMFILES", ""),
            os.environ.get("PROGRAMFILES(X86)", ""),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        order = [preference] if preference else ["chrome", "edge", "brave", "chromium"]
        mapping = {
            "chrome": ("Google", "Chrome", "Application", "chrome.exe"),
            "edge": ("Microsoft", "Edge", "Application", "msedge.exe"),
            "brave": ("BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
            "chromium": ("Chromium", "Application", "chrome.exe"),
        }
        for key in order:
            if key not in mapping:
                continue
            for root in roots:
                if root:
                    candidates.append(Path(root).joinpath(*mapping[key]))
    elif sys.platform == "darwin":
        candidates.extend([
            Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
            Path("/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"),
            Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
        ])
    else:
        for key in (
            ["google-chrome-stable", "google-chrome", "microsoft-edge", "chromium", "brave-browser"]
            if not preference
            else [preference]
        ):
            found = shutil.which(key)
            if found:
                candidates.append(Path(found))
    return next((str(path) for path in candidates if path.is_file()), None)


def collect_douyin_urls(value: object) -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        for child in value.values():
            found.extend(collect_douyin_urls(child))
    elif isinstance(value, list):
        for child in value:
            found.extend(collect_douyin_urls(child))
    elif isinstance(value, str) and value.startswith(("http://", "https://")):
        lowered = value.lower()
        if any(token in lowered for token in ("video", "play", "douyinvod", "bytecdn", "aweme")):
            if not any(skip in lowered for skip in SKIP_HINTS):
                found.append(value)
    return list(dict.fromkeys(found))


def preferred_douyin_urls(detail: dict) -> list[str]:
    video = detail.get("video") or {}
    groups: list[object] = [
        (video.get("play_addr") or {}).get("url_list") or [],
        (video.get("download_addr") or {}).get("url_list") or [],
    ]
    for rate in video.get("bit_rate") or []:
        groups.append((rate.get("play_addr") or {}).get("url_list") or [])
    ordered: list[str] = []
    for group in groups:
        ordered.extend(collect_douyin_urls(group))
    ordered.extend(collect_douyin_urls(video))
    return list(dict.fromkeys(ordered))


def fetch_douyin_detail(page, aweme_id: str) -> dict | None:
    endpoint = (
        f"https://www.douyin.com/aweme/v1/web/aweme/detail/"
        f"?aweme_id={aweme_id}&aid=6383&cookie_enabled=true"
    )
    try:
        result = page.evaluate(
            """async (url) => {
                try {
                    const response = await fetch(url, {credentials: 'include'});
                    const text = await response.text();
                    return JSON.parse(text);
                } catch (error) {
                    return {error: String(error)};
                }
            }""",
            endpoint,
        )
        return result.get("aweme_detail") if isinstance(result, dict) else None
    except Exception:  # noqa: BLE001
        return None


def inspect_dom_videos(page) -> tuple[list[str], bool]:
    """Return active non-blob <video> URLs and whether the page looks like an XHS image note."""
    try:
        info = page.evaluate(
            """() => {
                const urls = [];
                for (const v of document.querySelectorAll('video')) {
                    const src = v.currentSrc || v.src || '';
                    if (src && !src.startsWith('blob:')) urls.push(src);
                    for (const s of v.querySelectorAll('source')) {
                        if (s.src && !s.src.startsWith('blob:')) urls.push(s.src);
                    }
                }
                const isXhs = location.hostname.includes('xiaohongshu.com');
                const hasVideoEl = document.querySelectorAll('video').length > 0;
                const hasSliderImg = document.querySelectorAll('.swiper-slide img, .note-slider img').length > 0;
                return { urls, xhsImageNote: isXhs && !hasVideoEl && hasSliderImg };
            }"""
        )
        if isinstance(info, dict):
            return list(dict.fromkeys(info.get("urls") or [])), bool(info.get("xhsImageNote"))
    except Exception:  # noqa: BLE001
        pass
    return [], False


def detect_douyin_id(url: str) -> str | None:
    parsed = urlparse(url)
    modal_id = (parse_qs(parsed.query).get("modal_id") or [""])[0]
    match = re.search(r"/video/(\d{10,25})", parsed.path)
    if match:
        return match.group(1)
    if re.fullmatch(r"\d{10,25}", modal_id):
        return modal_id
    return None


def looks_like_html_bytes(chunk: bytes) -> bool:
    prefix = chunk[:64].lstrip().lower()
    return prefix.startswith((b"<!doctype", b"<html", b"<?xml", b"{"))


def harvest_via_browser(
    url: str,
    out: Path,
    name: str,
    preference: str,
    wait_seconds: int,
    login_wait_seconds: int,
    proxy: str | None,
    proxy_setting: str,
    known_aweme_id: str | None = None,
) -> tuple[bool, str, dict]:
    extra: dict = {}
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False, "playwright not installed", extra
    try:
        import requests
    except ImportError:
        return False, "requests not installed", extra

    profile = Path.home() / ".cache" / "video-distiller" / "browser-profile"
    profile.mkdir(parents=True, exist_ok=True)
    seen: list[tuple[str, str, int]] = []
    priority_urls: list[str] = []
    final_page_url = url
    user_agent = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    xhs_image_note = False

    with sync_playwright() as playwright:
        launch_args = ["--no-first-run"]
        if not proxy:
            launch_args.append("--no-proxy-server")
        launch: dict = {
            "user_data_dir": str(profile),
            "headless": False,
            "args": launch_args,
        }
        if proxy:
            launch["proxy"] = {"server": proxy}
        executable = browser_executable(preference)
        if executable:
            launch["executable_path"] = executable
        try:
            context = playwright.chromium.launch_persistent_context(**launch)
        except Exception as exc:  # noqa: BLE001
            return False, f"could not start browser: {exc}", extra

        page = context.pages[0] if context.pages else context.new_page()

        def on_response(response) -> None:
            try:
                request_type = response.request.resource_type
                if request_type not in {"media", "xhr", "fetch", "other"}:
                    return
                headers = response.headers or {}
                content_type = headers.get("content-type", "")
                raw_len = headers.get("content-length") or "0"
                length = int(raw_len) if raw_len.isdigit() else 0
                if length == 0 and "content-range" in headers:
                    total_match = re.search(r"/(\d+)$", headers["content-range"])
                    if total_match:
                        length = int(total_match.group(1))
                if is_media_url(response.url, content_type):
                    seen.append((response.url, content_type, length))
            except Exception:  # noqa: BLE001
                return

        page.on("response", on_response)
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        except Exception:  # noqa: BLE001
            pass

        try:
            user_agent = page.evaluate("() => navigator.userAgent") or user_agent
        except Exception:  # noqa: BLE001
            pass

        # Give redirects a moment to settle (short links like v.douyin.com / xhslink.com).
        initial_deadline = time.time() + max(4, wait_seconds)
        total_deadline = time.time() + max(wait_seconds, login_wait_seconds)
        aweme_id = known_aweme_id
        douyin_detail: dict | None = None
        login_prompted = False
        first_media_at: float | None = None

        while time.time() < total_deadline:
            if page.is_closed():
                break
            final_page_url = page.url or final_page_url
            if not aweme_id and "douyin.com" in final_page_url.lower():
                aweme_id = detect_douyin_id(final_page_url)
                if aweme_id and f"/video/{aweme_id}" not in final_page_url:
                    try:
                        page.goto(
                            f"https://www.douyin.com/video/{aweme_id}",
                            wait_until="domcontentloaded",
                            timeout=45_000,
                        )
                        final_page_url = page.url or final_page_url
                    except Exception:  # noqa: BLE001
                        pass

            # Douyin dedicated detail API path (highest accuracy, avoids ad/feed mix-ups).
            if aweme_id and douyin_detail is None and "douyin.com" in final_page_url.lower():
                douyin_detail = fetch_douyin_detail(page, aweme_id)
                if douyin_detail:
                    priority_urls.extend(preferred_douyin_urls(douyin_detail))
                    author = douyin_detail.get("author") or {}
                    extra.update({
                        "platform": "douyin",
                        "aweme_id": aweme_id,
                        "title": douyin_detail.get("desc", ""),
                        "author": author.get("nickname", ""),
                    })
                    break

            dom_urls, is_xhs_img = inspect_dom_videos(page)
            if dom_urls:
                for candidate in dom_urls:
                    if candidate not in priority_urls:
                        priority_urls.append(candidate)
            if is_xhs_img:
                xhs_image_note = True

            has_media = bool(priority_urls) or any(
                length > 200_000 or any(u.lower().split("?")[0].endswith(s) for s in HLS_SUFFIXES)
                for u, _, length in seen
            )
            if has_media:
                if first_media_at is None:
                    first_media_at = time.time()
                # Allow 2 extra seconds for higher-bitrate streams to finish registering.
                if time.time() - first_media_at >= 2.0:
                    break
            elif xhs_image_note and time.time() >= initial_deadline:
                break
            elif time.time() >= initial_deadline and not login_prompted:
                login_prompted = True
                print("BROWSER_LOGIN_OR_VERIFICATION_REQUIRED", flush=True)
                print(
                    "Complete login or verification in the opened browser window; "
                    "the script will keep checking automatically.",
                    flush=True,
                )

            try:
                page.wait_for_timeout(1500)
            except Exception:  # noqa: BLE001
                break

        try:
            cookies = context.cookies()
        except Exception:  # noqa: BLE001
            cookies = []
        try:
            context.close()
        except Exception:  # noqa: BLE001
            pass

    if xhs_image_note and not priority_urls and not seen:
        extra["note"] = "Target page appears to be a Xiaohongshu image/text note without a video stream."
        return False, "xiaohongshu_image_note_or_no_video", extra

    if not priority_urls and not seen:
        return False, "no media URL observed in browser network traffic", extra

    unique: dict[str, int] = {}
    for media_url, _, length in seen:
        unique[media_url] = max(length, unique.get(media_url, 0))
    ranked_seen = [item[0] for item in sorted(unique.items(), key=lambda item: item[1], reverse=True)]
    ordered_candidates = list(dict.fromkeys([*priority_urls, *ranked_seen]))

    jar = {cookie["name"]: cookie["value"] for cookie in cookies if cookie.get("name")}
    parsed_final = urlparse(final_page_url)
    referer = f"{parsed_final.scheme or 'https'}://{parsed_final.netloc}/" if parsed_final.netloc else ""
    headers = {"User-Agent": user_agent}
    if referer:
        headers["Referer"] = referer

    ffmpeg = resolve_ffmpeg()
    for media_url in ordered_candidates:
        media_proxy = resolve_proxy(media_url, proxy_setting)
        if any(media_url.lower().split("?")[0].endswith(suffix) for suffix in HLS_SUFFIXES):
            if not ffmpeg:
                continue
            destination = out / f"{name}.mp4"
            cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
            if referer:
                cmd.extend(["-headers", f"Referer: {referer}\r\nUser-Agent: {user_agent}\r\n"])
            cmd.extend(["-i", media_url, "-c", "copy", str(destination)])
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=build_subprocess_env(media_proxy),
                check=False,
            )
            if result.returncode == 0 and destination.is_file() and destination.stat().st_size > 50_000:
                return True, str(destination), extra
            destination.unlink(missing_ok=True)
            continue

        try:
            session = requests.Session()
            session.trust_env = False
            proxies = {"http": media_proxy, "https": media_proxy} if media_proxy else None
            with session.get(
                media_url,
                headers=headers,
                cookies=jar,
                timeout=120,
                stream=True,
                proxies=proxies,
            ) as response:
                if response.status_code not in (200, 206):
                    continue
                content_type = (response.headers.get("content-type") or "").lower()
                if content_type and not (
                    content_type.startswith("video/")
                    or content_type.startswith("application/octet-stream")
                    or content_type.startswith("binary/")
                    or "mp4" in content_type
                ):
                    continue
                suffix = (
                    Path(urlparse(media_url).path).suffix.lower()
                    or mimetypes.guess_extension(content_type.split(";")[0].strip())
                    or ".mp4"
                )
                if suffix not in MEDIA_SUFFIXES:
                    suffix = ".mp4"
                destination = out / f"{name}{suffix}"
                written = 0
                first_chunk = b""
                with destination.open("wb") as handle:
                    for chunk in response.iter_content(chunk_size=1 << 20):
                        if not chunk:
                            continue
                        if not first_chunk:
                            first_chunk = chunk[:64]
                        handle.write(chunk)
                        written += len(chunk)
                if written > 50_000 and not looks_like_html_bytes(first_chunk):
                    return True, str(destination), extra
                destination.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            continue

    return False, f"observed {len(ordered_candidates)} media URLs but none downloaded", extra


def main() -> int:
    args = arguments()
    try:
        normalized_url, url_meta = extract_and_normalize_url(args.url)
    except ValueError as exc:
        print(f"INPUT_ERROR: {exc}", file=sys.stderr)
        return 2

    out = Path(args.output_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)

    if yt_dlp_runner() is None and args.install_dependency:
        install_yt_dlp()

    attempts: list[dict] = []
    proxy = resolve_proxy(normalized_url, args.proxy)
    ok, detail = try_yt_dlp(normalized_url, out, args.name, proxy)
    attempts.append({"strategy": "yt-dlp", "ok": ok, "detail": detail})
    path = detail if ok else None
    browser_extra: dict = {}

    if not ok and not args.no_browser:
        ok, detail, browser_extra = harvest_via_browser(
            normalized_url,
            out,
            args.name,
            args.browser,
            args.wait_seconds,
            args.login_wait_seconds,
            proxy,
            args.proxy,
            known_aweme_id=url_meta.get("aweme_id"),
        )
        attempts.append({"strategy": "browser", "ok": ok, "detail": detail})
        path = detail if ok else None

    payload = {
        "source_url": normalized_url,
        "extracted_url": url_meta.get("extracted_url"),
        "video_path": str(Path(path).resolve()) if path else None,
        "proxy_used": proxy,
        "attempts": attempts,
    }
    if browser_extra:
        payload["metadata"] = browser_extra

    (out / "download_result.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if not path:
        print("DOWNLOAD_FAILED", file=sys.stderr)
        for attempt in attempts:
            print(f"- {attempt['strategy']}: {attempt['detail']}", file=sys.stderr)
        return 4

    print(f"VIDEO_PATH={Path(path).resolve()}")
    print(f"RESULT_JSON={out / 'download_result.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
