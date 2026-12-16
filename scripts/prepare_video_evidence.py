#!/usr/bin/env python3
"""Probe a video and create bounded visual/audio evidence with FFmpeg."""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Prepare evidence for one source video.")
    parser.add_argument("video")
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--sample-fps", type=float, default=2.0)
    parser.add_argument("--max-frames", type=int, default=120)
    parser.add_argument("--scene-threshold", type=float, default=0.4)
    parser.add_argument("--overwrite", action="store_true", help="Clear existing evidence frames before writing.")
    parser.add_argument("--install-dependency", action="store_true")
    return parser.parse_args()


def ffmpeg_capable(executable: str) -> bool:
    try:
        demuxers = subprocess.run(
            [executable, "-hide_banner", "-demuxers"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=15, check=False,
        )
        filters = subprocess.run(
            [executable, "-hide_banner", "-filters"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=15, check=False,
        )
        decoders = subprocess.run(
            [executable, "-hide_banner", "-decoders"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=15, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    demuxer_text = demuxers.stdout + demuxers.stderr
    filter_text = filters.stdout + filters.stderr
    decoder_text = decoders.stdout + decoders.stderr
    return (
        "mov,mp4" in demuxer_text
        and " h264 " in decoder_text
        and all(re.search(rf"\b{name}\b", filter_text) for name in ("fps", "tile", "select", "showinfo"))
    )


def supports_fps_mode(executable: str) -> bool:
    try:
        help_run = subprocess.run(
            [executable, "-hide_banner", "-h"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
        return "-fps_mode" in (help_run.stdout + help_run.stderr)
    except (OSError, subprocess.TimeoutExpired):
        return False


def ffmpeg_path(install_dependency: bool) -> str | None:
    found = shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")
    if found and ffmpeg_capable(found):
        return found
    if importlib.util.find_spec("imageio_ffmpeg") is None and install_dependency:
        command = [sys.executable, "-m", "pip", "install", "--upgrade"]
        if sys.prefix == sys.base_prefix:
            command.append("--user")
        subprocess.run([*command, "imageio-ffmpeg"], check=True)
    if importlib.util.find_spec("imageio_ffmpeg") is not None:
        import imageio_ffmpeg

        bundled = imageio_ffmpeg.get_ffmpeg_exe()
        return bundled if ffmpeg_capable(bundled) else None
    return None


def probe(ffmpeg: str, video: Path) -> tuple[dict, str]:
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
    duration_match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if not duration_match:
        raise RuntimeError("Could not read video duration from FFmpeg output.")
    hours, minutes, seconds = duration_match.groups()
    duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)

    video_line = next((line for line in text.splitlines() if "Video:" in line), "")
    size_match = re.search(r"(?<!\d)(\d{2,5})x(\d{2,5})(?!\d)", video_line)
    if not size_match:
        raise RuntimeError("Could not read video dimensions from FFmpeg output.")
    stored_width, stored_height = map(int, size_match.groups())
    fps_match = re.search(r"(\d+(?:\.\d+)?)\s*fps", video_line)
    fps = float(fps_match.group(1)) if fps_match else None
    rotation_match = re.search(r"rotation of\s*(-?\d+(?:\.\d+)?)", text, re.I)
    rotation = float(rotation_match.group(1)) if rotation_match else 0.0
    width, height = stored_width, stored_height
    if round(abs(rotation)) % 180 == 90:
        width, height = stored_height, stored_width
    divisor = math.gcd(width, height)
    aspect = f"{width // divisor}:{height // divisor}"
    orientation = "portrait" if height > width else "landscape" if width > height else "square"
    codec_match = re.search(r"Video:\s*([^,]+)", video_line)
    metadata = {
        "duration_seconds": round(duration, 3),
        "long_video": duration > 180.0,
        "width": width,
        "height": height,
        "stored_width": stored_width,
        "stored_height": stored_height,
        "rotation_degrees": rotation,
        "orientation": orientation,
        "aspect_ratio": aspect,
        "fps": fps,
        "video_codec": codec_match.group(1).strip() if codec_match else "unknown",
        "audio_present": any("Audio:" in line for line in text.splitlines()),
    }
    return metadata, text


def run_checked(cmd: list[str], capture: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
        stderr=subprocess.PIPE if capture else subprocess.DEVNULL,
        text=capture,
        encoding="utf-8" if capture else None,
        errors="replace" if capture else None,
        check=True,
    )


def clear_existing(workspace: Path, frames: Path, scenes: Path, sheets: Path) -> None:
    for folder in (frames, scenes, sheets):
        for item in folder.glob("*.jpg"):
            item.unlink(missing_ok=True)
    for name in ("final_frame.jpg", "audio.wav"):
        (workspace / name).unlink(missing_ok=True)


def main() -> int:
    args = arguments()
    video = Path(args.video).expanduser().resolve()
    if not video.is_file():
        print(f"Video not found: {video}", file=sys.stderr)
        return 2
    workspace = Path(args.workspace).expanduser().resolve()
    frames = workspace / "frames_fixed"
    scenes = workspace / "frames_scene_changes"
    sheets = workspace / "contact_sheets"
    for folder in (workspace, frames, scenes, sheets):
        folder.mkdir(parents=True, exist_ok=True)
    if any(frames.glob("*.jpg")) or any(scenes.glob("*.jpg")):
        if args.overwrite:
            clear_existing(workspace, frames, scenes, sheets)
        else:
            print("Evidence frames already exist; pass --overwrite or use a new workspace.", file=sys.stderr)
            return 2

    ffmpeg = ffmpeg_path(args.install_dependency)
    if not ffmpeg:
        print("FFmpeg is required. Install it or rerun with --install-dependency.", file=sys.stderr)
        return 3
    try:
        metadata, raw_probe = probe(ffmpeg, video)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 4

    duration = metadata["duration_seconds"]
    if duration <= 0:
        print("Invalid zero-length video.", file=sys.stderr)
        return 4
    sample_fps = min(args.sample_fps, args.max_frames / duration)
    sample_fps = max(sample_fps, 0.001)
    expected = max(1, min(args.max_frames, math.ceil(duration * sample_fps)))

    fixed_filter = f"fps={sample_fps:.9f}"
    run_checked([
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(video),
        "-vf", fixed_filter, "-frames:v", str(expected), "-q:v", "2",
        str(frames / "frame_%05d.jpg"),
    ])

    sheet_count = max(1, math.ceil(expected / 20))
    sheet_filter = f"fps={sample_fps:.9f},scale=320:-2,tile=4x5:padding=4:margin=4"
    run_checked([
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(video),
        "-vf", sheet_filter, "-frames:v", str(sheet_count), "-q:v", "3",
        str(sheets / "contact_%03d.jpg"),
    ])

    vfr_flag = ["-fps_mode", "vfr"] if supports_fps_mode(ffmpeg) else ["-vsync", "vfr"]
    scene_filter = f"select='gt(scene,{args.scene_threshold})',showinfo"
    scene_run = subprocess.run([
        ffmpeg, "-y", "-hide_banner", "-i", str(video), "-vf", scene_filter,
        *vfr_flag, "-frames:v", "200", "-q:v", "2",
        str(scenes / "scene_%04d.jpg"),
    ], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
       encoding="utf-8", errors="replace", check=False)
    if scene_run.returncode != 0 and not list(scenes.glob("*.jpg")):
        print(f"Scene detection failed: {scene_run.stderr.strip()[:300]}", file=sys.stderr)
    scene_times = [float(value) for value in re.findall(r"pts_time:([0-9.]+)", scene_run.stderr)]

    final_time = max(0.0, duration - 0.05)
    final_frame_path = workspace / "final_frame.jpg"
    final_result = subprocess.run([
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{final_time:.3f}",
        "-i", str(video), "-frames:v", "1", "-q:v", "2", str(final_frame_path),
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    if final_result.returncode != 0 or not final_frame_path.is_file():
        fallback_frames = sorted(frames.glob("*.jpg"))
        if not fallback_frames:
            print("Could not extract a decodable final frame.", file=sys.stderr)
            return 5
        shutil.copy2(fallback_frames[-1], final_frame_path)
        final_time = min(duration, (len(fallback_frames) - 1) / sample_fps)

    if metadata["audio_present"]:
        run_checked([
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(video),
            "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(workspace / "audio.wav"),
        ])

    fixed_files = sorted(frames.glob("*.jpg"))
    fixed_index = [
        {"file": str(path), "timestamp_seconds": round(index / sample_fps, 3)}
        for index, path in enumerate(fixed_files)
    ]
    scene_files = sorted(scenes.glob("*.jpg"))
    scene_index = [
        {"file": str(path), "timestamp_seconds": round(scene_times[index], 3) if index < len(scene_times) else None}
        for index, path in enumerate(scene_files)
    ]
    metadata.update({
        "source_video": str(video),
        "ffmpeg": str(ffmpeg),
        "sample_fps": round(sample_fps, 6),
        "fixed_frame_count": len(fixed_files),
        "scene_change_frame_count": len(scene_files),
        "final_frame_timestamp": round(final_time, 3),
    })
    (workspace / "metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    (workspace / "frames_index.json").write_text(
        json.dumps({"fixed": fixed_index, "scene_changes": scene_index}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (workspace / "ffmpeg_probe.txt").write_text(raw_probe, encoding="utf-8")
    print(json.dumps(metadata, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
