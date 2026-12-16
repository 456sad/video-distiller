#!/usr/bin/env python3
"""Validate a strict 1:1 replication delivery folder and exact Clip timeline."""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys


IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
ALLOWED_DIRECTORIES = {"首帧参考图"}
REQUIRED_HEADINGS_FULL = [
    "# 视频提示词",
    "## 原片硬参数",
    "## 首帧与分镜映射",
    "## 分镜视频提示词",
    "## 整体连续性与合成",
]
REQUIRED_HEADINGS_PROMPTS_ONLY = [
    "# 视频提示词",
    "## 原片硬参数",
    "## 分镜视频提示词",
    "## 整体连续性与合成",
]
LAZY_PLACEHOLDERS = ("同上", "保持一致", "参考前文", "如前所述", "见片段", "同片段")


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate a strict 1:1 video-distiller delivery folder.")
    parser.add_argument("delivery")
    parser.add_argument(
        "--prompts-only",
        action="store_true",
        help="Validate a prompts-only delivery (no 首帧参考图/ folder required).",
    )
    return parser.parse_args()


def main() -> int:
    args = arguments()
    root = Path(args.delivery).expanduser().resolve()
    errors: list[str] = []
    if not root.is_dir():
        print(f"Delivery folder not found: {root}", file=sys.stderr)
        return 2

    entries = list(root.iterdir())
    markdown = [p for p in entries if p.is_file() and p.suffix.lower() == ".md"]
    if len(markdown) != 1 or (markdown and markdown[0].name != "视频提示词.md"):
        errors.append("Delivery must contain exactly one Markdown file named 视频提示词.md.")

    allowed_dirs = set() if args.prompts_only else ALLOWED_DIRECTORIES
    for entry in entries:
        if entry.is_dir() and entry.name not in allowed_dirs:
            errors.append(f"Unexpected directory: {entry.name}")
        if entry.is_file() and entry.suffix.lower() != ".md":
            errors.append(f"Unexpected root file: {entry.name}")

    image_files: list[Path] = []
    if not args.prompts_only:
        first_frame_dir = root / "首帧参考图"
        if not first_frame_dir.is_dir() or not any(
            p.suffix.lower() in IMAGE_EXTENSIONS for p in first_frame_dir.iterdir() if p.is_file()
        ):
            errors.append("首帧参考图 must exist and contain generated first-frame images.")
        else:
            for item in first_frame_dir.rglob("*"):
                if item.is_dir():
                    errors.append(f"Nested directory is not allowed: {item.relative_to(root)}")
                elif item.suffix.lower() not in IMAGE_EXTENSIONS:
                    errors.append(f"Non-image reference file: {item.relative_to(root)}")
                else:
                    image_files.append(item)
                    if not re.match(r"^F\d{2,3}_", item.name):
                        errors.append(f"First-frame filename must start with sequential F01_: {item.name}")
                    if "_candidate" not in item.stem and "_approved" not in item.stem:
                        errors.append(f"Reference status (_candidate or _approved) missing from filename: {item.name}")

    if markdown:
        text = markdown[0].read_text(encoding="utf-8")
        required_headings = REQUIRED_HEADINGS_PROMPTS_ONLY if args.prompts_only else REQUIRED_HEADINGS_FULL
        positions = []
        for heading in required_headings:
            pos = text.find(heading)
            if pos < 0:
                errors.append(f"Missing heading: {heading}")
            positions.append(pos)
        if all(pos >= 0 for pos in positions) and positions != sorted(positions):
            errors.append("Required headings are out of order.")

        duration_match = re.search(r"原片总时长：\s*(\d+(?:\.\d+)?)秒", text)
        if not duration_match:
            errors.append("Missing machine-readable 原片总时长：N.NNN秒.")
            expected_duration = None
        else:
            expected_duration = float(duration_match.group(1))

        ranges = [
            (float(start), float(end))
            for start, end in re.findall(r"时间：\s*(\d+(?:\.\d+)?)s\s*[–-]\s*(\d+(?:\.\d+)?)s", text)
        ]
        if not ranges:
            errors.append("No machine-readable Clip ranges such as 时间：0.000s–5.000s were found.")
        else:
            if abs(ranges[0][0]) > 0.001:
                errors.append("The first Clip must start at 0.000s.")
            for index, (start, end) in enumerate(ranges):
                if end <= start:
                    errors.append(f"Clip {index + 1} has non-positive duration.")
                if index and abs(start - ranges[index - 1][1]) > 0.01:
                    errors.append(f"Gap or overlap before Clip {index + 1}.")
            if expected_duration is not None and abs(ranges[-1][1] - expected_duration) > 0.05:
                errors.append("Final Clip end does not match original duration within 0.05s.")
            summed = sum(end - start for start, end in ranges)
            if expected_duration is not None and abs(summed - expected_duration) > 0.05:
                errors.append("Clip-duration sum does not match original duration within 0.05s.")

        clip_sections = re.findall(
            r"(?ms)^### 片段\s+(\d+)\s*$\n(.*?)(?=^### 片段\s+\d+\s*$|^## 整体连续性与合成)",
            text,
        )
        if len(clip_sections) != len(ranges):
            errors.append("Clip heading count must match machine-readable time-range count.")
        if not args.prompts_only and len(image_files) != len(clip_sections):
            errors.append("First-frame image count must equal Clip count.")

        used_images: list[str] = []
        for index, (clip_number, body) in enumerate(clip_sections, start=1):
            if int(clip_number) != index:
                errors.append(f"Clip numbering is not sequential at 片段 {clip_number}.")
            prompt_blocks = re.findall(r"```[^\n]*\n(.*?)```", body, re.S)
            if not prompt_blocks:
                errors.append(f"Clip {index} is missing a fenced prompt code block.")
            else:
                prompt_text = "\n".join(prompt_blocks)
                for lazy in LAZY_PLACEHOLDERS:
                    if lazy in prompt_text:
                        errors.append(
                            f"Clip {index} prompt contains shortcut wording '{lazy}'; repeat full locks instead."
                        )
            if not args.prompts_only:
                mapped = [image for image in image_files if image.name in body]
                if len(mapped) != 1:
                    errors.append(f"Clip {index} must reference exactly one first-frame image.")
                    continue
                image = mapped[0]
                used_images.append(image.name)
                expected_prefix = f"F{index:02d}_"
                if not image.name.startswith(expected_prefix):
                    errors.append(f"Clip {index} must map to a filename starting with {expected_prefix}.")
                if "首帧参考图：" not in body:
                    errors.append(f"Clip {index} is missing 首帧参考图： mapping.")

        if not args.prompts_only:
            if len(set(used_images)) != len(used_images):
                errors.append("Each Clip must use a unique first-frame image.")
            for image in image_files:
                if used_images.count(image.name) != 1:
                    errors.append(f"First-frame image must be mapped by exactly one Clip: {image.name}")

    if errors:
        print("DELIVERY_INVALID")
        for error in errors:
            print(f"- {error}")
        return 1
    print(f"DELIVERY_VALID: {root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
