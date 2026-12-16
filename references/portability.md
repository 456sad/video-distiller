# Portability and bootstrap contract

Use only paths derived from the skill directory, the current working directory, the user's explicit output directory, `CODEX_HOME`, or the user's home directory. Never depend on a fixed drive, repository or machine-specific project.

## Supported runtime

- Windows, macOS or Linux with Python 3.10 or newer.
- Per-user Python packages: `yt-dlp` (download), `numpy` (camera-motion measurement), `requests` (browser-stream download), `playwright` (visible-browser fallback).
- Optional: `faster-whisper` — only needed when transcribing narration (supports automatic language detection and `hf-mirror.com` fallback).
- FFmpeg from the system PATH, or the portable `imageio-ffmpeg` binary as a fallback (used by `download_media.py`, `prepare_video_evidence.py` and `analyze_camera_motion.py`).

## Bootstrap policy

Run `bootstrap_dependencies.py --check` at the start of every new machine. When it reports missing local packages or FFmpeg, run `bootstrap_dependencies.py --install` (add `--with-whisper` if transcription is needed). The install is per-user and does not require a fixed virtual environment.

Python itself is the bootstrap prerequisite. If neither a system Python nor a bundled workspace Python exists, stop and request permission for an operating-system-level Python installation; do not silently invoke an administrator package manager.

If no supported system browser exists, `--install` automatically installs Playwright Chromium with proxy environment variables cleared (to prevent local proxy tunnels from stalling browser downloads; pass `--use-env-proxy` if a proxy is required). The persistent browser fallback stores its isolated profile under `~/.cache/video-distiller/browser-profile` and may open a visible browser window for lawful login or verification.

## Download fallback order

1. `download_media.py` extracts and normalizes URLs from raw share copy (including Douyin `modal_id` links).
2. It routes domestic hosts directly (disabling `requests` `trust_env` and Chromium system proxy) and overseas hosts via a detected local proxy (`--proxy auto` default).
3. It tries `yt-dlp` directly (with `--ffmpeg-location` resolved automatically).
4. If `yt-dlp` fails, it opens a visible persistent browser: Douyin works try the authenticated page detail API first; other sites harvest `<video>` sources and network traffic, waiting up to `--login-wait-seconds` (default 120s) for manual login/verification.
5. If both fail, report the exact failure from `download_result.json` and ask the user for a local file or manual verification.

The browser profile is isolated from the user's everyday browser. Never copy, print or package cookie values.

## Agent-agnostic placement

This skill works across Agents (WorkBuddy, Codex, Doubao Workspace, Claude Code, Cursor, Antigravity). Place the `video-distiller/` folder into the target Agent's skills directory:
- WorkBuddy: `~/.workbuddy/skills/video-distiller`
- Codex: `~/.codex/skills/video-distiller` (or run `python video-distiller/scripts/install_portable.py`)
- Cross-agent shared: `~/.agents/skills/video-distiller`
- Claude Code: `~/.claude/skills/video-distiller`

## Platform notes

- `yt-dlp` direct works for most open sites (YouTube, Bilibili, SoundCloud, Bandcamp, Vimeo, Twitch, NetEase, QQ Music).
- Sites requiring page-generated signatures (Douyin, Xiaohongshu, X) usually fall back to the visible browser window; X and Xiaohongshu may require logging in inside that window. Xiaohongshu image-only notes are explicitly reported as lacking a video stream.
- `analyze_camera_motion.py` corrects portrait rotation metadata, caps long-video frame decoding, and filters likely scene cuts from window displacement totals, while measuring translation only (no zoom/rotation).
