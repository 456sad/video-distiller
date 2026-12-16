#!/usr/bin/env python3
"""Transcribe one source video with faster-whisper and emit JSON plus SRT."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys


DEFAULT_HF_MIRROR = "https://hf-mirror.com"


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Transcribe one video with faster-whisper.")
    parser.add_argument("video")
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--model", default="small")
    parser.add_argument(
        "--language",
        default="",
        help="ISO language code (e.g. zh, en, ja). Empty = auto-detect.",
    )
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--compute-type", default="int8")
    parser.add_argument(
        "--hf-mirror",
        default="",
        help="Optional HuggingFace mirror endpoint (e.g. https://hf-mirror.com).",
    )
    parser.add_argument("--install-dependency", action="store_true")
    return parser.parse_args()


def srt_time(seconds: float) -> str:
    milliseconds = round(seconds * 1000)
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def load_whisper_model(model_name: str, device: str, compute_type: str, hf_mirror: str):
    if hf_mirror:
        os.environ["HF_ENDPOINT"] = hf_mirror
    from faster_whisper import WhisperModel

    try:
        return WhisperModel(model_name, device=device, compute_type=compute_type)
    except Exception as exc:
        if hf_mirror or os.environ.get("HF_ENDPOINT"):
            raise
        # Fallback to domestic HuggingFace mirror if initial model download hits network issues.
        print(
            f"Initial Whisper model load failed ({exc}); retrying with HF_ENDPOINT={DEFAULT_HF_MIRROR}",
            file=sys.stderr,
        )
        os.environ["HF_ENDPOINT"] = DEFAULT_HF_MIRROR
        return WhisperModel(model_name, device=device, compute_type=compute_type)


def main() -> int:
    args = arguments()
    video = Path(args.video).expanduser().resolve()
    if not video.is_file():
        print(f"Video not found: {video}", file=sys.stderr)
        return 2
    if importlib.util.find_spec("faster_whisper") is None and args.install_dependency:
        command = [sys.executable, "-m", "pip", "install", "--upgrade"]
        if sys.prefix == sys.base_prefix:
            command.append("--user")
        subprocess.run([*command, "faster-whisper"], check=True)
    if importlib.util.find_spec("faster_whisper") is None:
        print("faster-whisper is required. Rerun with --install-dependency after approval.", file=sys.stderr)
        return 3

    out = Path(args.output_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    model = load_whisper_model(args.model, args.device, args.compute_type, args.hf_mirror)
    segments_iter, info = model.transcribe(
        str(video),
        language=args.language.strip() or None,
        vad_filter=True,
        word_timestamps=True,
    )
    segments = []
    for item in segments_iter:
        words = [
            {"start": word.start, "end": word.end, "word": word.word, "probability": word.probability}
            for word in (item.words or [])
        ]
        segments.append({
            "start": round(item.start, 3),
            "end": round(item.end, 3),
            "text": item.text.strip(),
            "words": words,
        })
    modality = "spoken_dialogue_candidate" if segments else "no_spoken_dialogue_candidate"
    detected_language = getattr(info, "language", None) or (args.language.strip() or None)
    payload = {
        "source_video": str(video),
        "model": args.model,
        "language": detected_language,
        "language_probability": getattr(info, "language_probability", None),
        "modality": modality,
        "review_required": True,
        "segments": segments,
    }
    (out / "transcript.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = []
    for index, segment in enumerate(segments, 1):
        lines.extend([
            str(index),
            f"{srt_time(segment['start'])} --> {srt_time(segment['end'])}",
            segment["text"],
            "",
        ])
    (out / "transcript.srt").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(
        {
            "segments": len(segments),
            "language": detected_language,
            "modality": modality,
            "output_dir": str(out),
        },
        ensure_ascii=False,
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
