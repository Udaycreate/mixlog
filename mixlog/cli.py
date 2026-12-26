"""Command-line interface for MixLog."""

from __future__ import annotations

import argparse
import sys
from typing import Sequence

from .core import (
    DEFAULT_LUFS_TOLERANCE,
    DEFAULT_MAX_TRUE_PEAK,
    DEFAULT_MIN_SILENCE_S,
    DEFAULT_SAMPLE_RATE,
    DEFAULT_SILENCE_DB,
    DEFAULT_TARGET_LUFS,
    DEFAULT_WINDOW_MS,
    VERSION,
    analyze,
)
from .formatters import (
    format_csv,
    format_cuefold,
    format_json,
    format_labels,
    format_markdown,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mixlog",
        description=(
            "Fast, model-free mixed-audio measurement and render QC using FFmpeg/FFprobe. "
            "Exports JSON, CSV, Markdown, Audacity labels, and CueFold cuefold/1 JSON."
        ),
    )
    parser.add_argument("file", help="Path to an audio or video file (read-only).")
    parser.add_argument(
        "--format",
        choices=["json", "csv", "md", "labels", "cuefold"],
        default="json",
        help="Output format (default: json).",
    )
    parser.add_argument("--stream", type=int, default=0, help="Audio stream index (default: 0).")
    parser.add_argument(
        "--window-ms",
        type=int,
        default=DEFAULT_WINDOW_MS,
        help=f"Analysis window in milliseconds, 20-1000 (default: {DEFAULT_WINDOW_MS}).",
    )
    parser.add_argument(
        "--sample-rate",
        type=int,
        default=DEFAULT_SAMPLE_RATE,
        help=f"Analysis mono PCM sample rate in Hz (default: {DEFAULT_SAMPLE_RATE}).",
    )
    parser.add_argument(
        "--silence-db",
        type=float,
        default=DEFAULT_SILENCE_DB,
        help=f"Near-silence RMS threshold in dBFS (default: {DEFAULT_SILENCE_DB}).",
    )
    parser.add_argument(
        "--min-silence",
        type=float,
        default=DEFAULT_MIN_SILENCE_S,
        help=f"Minimum near-silence span duration in seconds (default: {DEFAULT_MIN_SILENCE_S}).",
    )
    parser.add_argument(
        "--target-lufs",
        type=float,
        default=DEFAULT_TARGET_LUFS,
        help=f"Target integrated loudness in LUFS for --check (default: {DEFAULT_TARGET_LUFS}).",
    )
    parser.add_argument(
        "--lufs-tolerance",
        type=float,
        default=DEFAULT_LUFS_TOLERANCE,
        help=f"Allowed +/- LUFS deviation for --check (default: {DEFAULT_LUFS_TOLERANCE}).",
    )
    parser.add_argument(
        "--max-true-peak",
        type=float,
        default=DEFAULT_MAX_TRUE_PEAK,
        help=f"Max true peak in dBTP for --check (default: {DEFAULT_MAX_TRUE_PEAK}).",
    )
    parser.add_argument(
        "--no-loudness",
        action="store_true",
        help="Skip the FFmpeg ebur128 loudness pass for faster scanning.",
    )
    parser.add_argument(
        "--no-windows",
        action="store_true",
        help="Omit per-window measurements from JSON output.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit with code 2 when loudness, true-peak, or clipping warnings are found.",
    )
    parser.add_argument("--ffmpeg", default="ffmpeg", help="Path to ffmpeg executable.")
    parser.add_argument("--ffprobe", default="ffprobe", help="Path to ffprobe executable.")
    parser.add_argument("--version", action="version", version=f"mixlog {VERSION}")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        report = analyze(
            args.file,
            ffmpeg=args.ffmpeg,
            ffprobe=args.ffprobe,
            audio_stream=args.stream,
            window_ms=args.window_ms,
            sample_rate=args.sample_rate,
            silence_db=args.silence_db,
            min_silence_s=args.min_silence,
            include_loudness=not args.no_loudness,
            target_lufs=args.target_lufs,
            lufs_tolerance=args.lufs_tolerance,
            max_true_peak=args.max_true_peak,
            include_windows=not args.no_windows,
        )
        if args.format == "json":
            output = format_json(report)
        elif args.format == "csv":
            output = format_csv(report)
        elif args.format == "md":
            output = format_markdown(report)
        elif args.format == "labels":
            output = format_labels(report)
        elif args.format == "cuefold":
            output = format_cuefold(report)
        else:
            raise ValueError(f"Unsupported format: {args.format}")
    except Exception as exc:
        print(f"mixlog: {exc}", file=sys.stderr)
        return 1

    sys.stdout.write(output)
    if args.check:
        warnings = [f for f in report.get("findings", []) if f.get("severity") == "warn"]
        if warnings:
            for w in warnings:
                print(f"QC WARN: {w['message']}", file=sys.stderr)
            return 2
    return 0
