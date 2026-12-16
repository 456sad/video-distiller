#!/usr/bin/env python3
"""Measure camera translation between consecutive frames.

This reports objective numbers only: how far the frame content moved horizontally and
vertically, expressed as a fraction of frame width/height. It does not classify shots,
does not name camera moves, and does not judge quality. Interpretation is left to the caller.

Zoom and rotation are not measured. They are visually obvious to a vision-capable model.

Method: FFmpeg decodes a rotation-corrected downscaled grayscale stream; numpy computes
phase correlation between consecutive frames to recover dominant global translation while
filtering out likely hard-cut boundaries so window summaries stay clean.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys

WIDTH = 256
CUT_SHARPNESS_THRESHOLD = 4.0


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Measure per-window camera translation.")
    parser.add_argument("video")
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--sample-fps", type=float, default=8.0)
    parser.add_argument("--window-seconds", type=float, default=1.0)
    parser.add_argument(
        "--max-frames",
        type=int,
        default=1200,
        help="Cap decoded grayscale frames for long videos by lowering effective fps.",
    )
    return parser.parse_args()


def ffmpeg_path() -> str | None:
    found = shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return None


def probe_size(ffmpeg: str, video: Path) -> tuple[int, int, float, float]:
    run = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(video)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    text = run.stderr
    video_line = next((line for line in text.splitlines() if "Video:" in line), "")
    size = re.search(r"(?<!\d)(\d{2,5})x(\d{2,5})(?!\d)", video_line)
    duration = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if not size or not duration:
        raise RuntimeError("Could not read video geometry or duration.")
    stored_w, stored_h = int(size.group(1)), int(size.group(2))
    rotation_match = re.search(r"rotation of\s*(-?\d+(?:\.\d+)?)", text, re.I)
    rotation = float(rotation_match.group(1)) if rotation_match else 0.0
    display_w, display_h = stored_w, stored_h
    if round(abs(rotation)) % 180 == 90:
        display_w, display_h = stored_h, stored_w
    height = max(2, int(display_h * WIDTH / display_w))
    height -= height % 2
    hours, minutes, seconds = duration.groups()
    total = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    return WIDTH, height, total, rotation


def decode_gray(ffmpeg: str, video: Path, width: int, height: int, fps: float, max_frames: int) -> bytes:
    command = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(video),
        "-vf", f"fps={fps:.6f},scale={width}:{height}:flags=area,format=gray",
        "-frames:v", str(max_frames),
        "-f", "rawvideo", "-pix_fmt", "gray", "-",
    ]
    completed = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.decode("utf-8", "replace").strip()[:300] or "decode failed")
    return completed.stdout


def load_known_scene_cuts(workspace: Path) -> list[float]:
    index_path = workspace / "frames_index.json"
    if not index_path.is_file():
        return []
    try:
        payload = json.loads(index_path.read_text(encoding="utf-8"))
        cuts = []
        for item in payload.get("scene_changes") or []:
            ts = item.get("timestamp_seconds")
            if isinstance(ts, (int, float)):
                cuts.append(float(ts))
        return cuts
    except Exception:  # noqa: BLE001
        return []


def phase_shift(previous, current, width: int, height: int, np, window) -> tuple[float, float, float]:
    a = np.frombuffer(previous, dtype=np.uint8).reshape(height, width).astype(np.float32)
    b = np.frombuffer(current, dtype=np.uint8).reshape(height, width).astype(np.float32)
    a -= a.mean()
    b -= b.mean()
    spectrum = np.fft.fft2(a * window) * np.conj(np.fft.fft2(b * window))
    magnitude = np.abs(spectrum)
    spectrum /= np.where(magnitude < 1e-9, 1.0, magnitude)
    correlation = np.fft.ifft2(spectrum).real
    peak = np.unravel_index(int(np.argmax(correlation)), correlation.shape)
    shift_y = peak[0] if peak[0] <= height // 2 else peak[0] - height
    shift_x = peak[1] if peak[1] <= width // 2 else peak[1] - width
    deviation = float(correlation.std())
    sharpness = float((correlation[peak] - correlation.mean()) / (deviation + 1e-9))
    return float(shift_x) / width, float(shift_y) / height, sharpness


def main() -> int:
    args = arguments()
    video = Path(args.video).expanduser().resolve()
    if not video.is_file():
        print(f"Video not found: {video}", file=sys.stderr)
        return 2
    ffmpeg = ffmpeg_path()
    if not ffmpeg:
        print("FFmpeg is required.", file=sys.stderr)
        return 3
    try:
        import numpy as np
    except ImportError:
        print("numpy is required for motion analysis.", file=sys.stderr)
        return 5

    workspace = Path(args.workspace).expanduser().resolve()
    workspace.mkdir(parents=True, exist_ok=True)

    width, height, duration, rotation = probe_size(ffmpeg, video)
    if duration <= 0:
        print("Invalid zero-length video.", file=sys.stderr)
        return 4

    requested_fps = max(1.0, min(args.sample_fps, 15.0))
    max_frames = max(16, args.max_frames)
    fps = requested_fps
    if duration * fps > max_frames:
        fps = max(0.5, max_frames / duration)

    raw = decode_gray(ffmpeg, video, width, height, fps, max_frames=max_frames)
    frame_bytes = width * height
    count = len(raw) // frame_bytes
    if count < 2:
        print("Not enough frames to measure motion.", file=sys.stderr)
        return 4

    known_cuts = load_known_scene_cuts(workspace)
    cut_margin = max(0.15, 1.0 / fps)
    window = np.outer(np.hanning(height), np.hanning(width)).astype(np.float32)

    samples = []
    for index in range(1, count):
        previous = raw[(index - 1) * frame_bytes:index * frame_bytes]
        current = raw[index * frame_bytes:(index + 1) * frame_bytes]
        dx, dy, sharpness = phase_shift(previous, current, width, height, np, window)
        ts = round(index / fps, 3)
        near_scene_cut = any(abs(ts - cut_ts) <= cut_margin for cut_ts in known_cuts)
        likely_cut = near_scene_cut or (sharpness < CUT_SHARPNESS_THRESHOLD)
        samples.append({
            "timestamp_seconds": ts,
            "dx_fraction": round(dx, 5),
            "dy_fraction": round(dy, 5),
            "peak_sharpness": round(sharpness, 2),
            "likely_cut": likely_cut,
        })

    per_window = max(1, int(round(args.window_seconds * fps)))
    windows = []
    for start in range(0, len(samples), per_window):
        chunk = samples[start:start + per_window]
        if not chunk:
            continue
        valid = [item for item in chunk if not item["likely_cut"]]
        excluded = len(chunk) - len(valid)
        if valid:
            mean_dx = sum(item["dx_fraction"] for item in valid) / len(valid)
            mean_dy = sum(item["dy_fraction"] for item in valid) / len(valid)
            magnitude = math.hypot(
                sum(item["dx_fraction"] for item in valid),
                sum(item["dy_fraction"] for item in valid),
            )
            mean_sharpness = sum(item["peak_sharpness"] for item in valid) / len(valid)
        else:
            mean_dx = 0.0
            mean_dy = 0.0
            magnitude = 0.0
            mean_sharpness = sum(item["peak_sharpness"] for item in chunk) / len(chunk)

        windows.append({
            "start_seconds": round(start / fps, 3),
            "end_seconds": round(chunk[-1]["timestamp_seconds"], 3),
            "mean_dx_fraction_per_frame": round(mean_dx, 5),
            "mean_dy_fraction_per_frame": round(mean_dy, 5),
            "cumulative_displacement_fraction": round(magnitude, 4),
            "mean_peak_sharpness": round(mean_sharpness, 2),
            "cut_samples_excluded": excluded,
        })

    payload = {
        "source_video": str(video),
        "requested_sample_fps": round(requested_fps, 4),
        "sample_fps": round(fps, 4),
        "rotation_degrees": rotation,
        "analysis_width": width,
        "analysis_height": height,
        "duration_seconds": round(duration, 3),
        "method": "phase correlation on rotation-corrected downscaled grayscale frames",
        "measures": ["horizontal translation", "vertical translation"],
        "does_not_measure": ["zoom", "rotation", "subject motion versus camera motion"],
        "note": (
            "Translation values are the shift of frame content between consecutive samples, "
            "as a fraction of frame width (dx) or height (dy). Positive dx means content moved "
            "right within the frame. Samples flagged likely_cut (scene cut or low peak sharpness) "
            "are excluded from window sums. These are measurements, not shot classifications."
        ),
        "windows": windows,
        "samples": samples,
    }
    (workspace / "camera_motion.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(
        {key: payload[key] for key in ("duration_seconds", "sample_fps", "method", "windows")},
        ensure_ascii=False,
        indent=2,
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
