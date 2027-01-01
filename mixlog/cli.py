"""Command-line interface for MixLog."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Sequence

from .core import (
    DEFAULT_KEEP_PAD_S,
    DEFAULT_LUFS_TOLERANCE,
    DEFAULT_MAX_TRUE_PEAK,
    DEFAULT_MIN_KEEP_S,
    DEFAULT_MIN_SILENCE_S,
    DEFAULT_SAMPLE_RATE,
    DEFAULT_SILENCE_DB,
    DEFAULT_TARGET_LRA,
    DEFAULT_TARGET_LUFS,
    DEFAULT_WINDOW_MS,
    VERSION,
    analyze,
    analyze_batch,
)
from .formatters import (
    format_batch_csv,
    format_batch_markdown,
    format_csv,
    format_cuefold,
    format_json,
    format_keeplist,
    format_labels,
    format_loudnorm_plan,
    format_markdown,
    format_srt,
    format_vtt,
)

SINGLE_ONLY_FORMATS = frozenset({"labels", "cuefold", "srt", "vtt", "keeplist", "loudnorm"})


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mixlog",
        description=(
            "Fast, model-free mixed-audio measurement and batch render QC using FFmpeg/FFprobe. "
            "Exports JSON, CSV, Markdown, Audacity labels, SRT, WebVTT, CueFold JSON, "
            "LosslessCut/CueFold keep-list CSV, and two-pass FFmpeg loudnorm plans."
        ),
    )
    parser.add_argument(
        "paths",
        nargs="+",
        help="One or more audio/video files or directories to scan (read-only).",
    )
    parser.add_argument(
        "-r",
        "--recursive",
        action="store_true",
        help="Scan directories recursively for media files.",
    )
    parser.add_argument(
        "--format",
        choices=["json", "csv", "md", "labels", "cuefold", "srt", "vtt", "keeplist", "loudnorm"],
        default="json",
        help="Output format (default: json). Batch mode supports json, csv, and md.",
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
        "--keep-pad",
        type=float,
        default=DEFAULT_KEEP_PAD_S,
        help=f"Padding in seconds kept around non-silence segments for --format keeplist (default: {DEFAULT_KEEP_PAD_S}).",
    )
    parser.add_argument(
        "--min-keep",
        type=float,
        default=DEFAULT_MIN_KEEP_S,
        help=f"Minimum kept segment duration in seconds for --format keeplist (default: {DEFAULT_MIN_KEEP_S}).",
    )
    parser.add_argument(
        "--target-lufs",
        type=float,
        default=DEFAULT_TARGET_LUFS,
        help=f"Target integrated loudness in LUFS for --check / loudnorm (default: {DEFAULT_TARGET_LUFS}).",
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
        help=f"Max true peak in dBTP for --check / loudnorm (default: {DEFAULT_MAX_TRUE_PEAK}).",
    )
    parser.add_argument(
        "--target-lra",
        type=float,
        default=DEFAULT_TARGET_LRA,
        help=f"Target loudness range (LRA) in LU for loudnorm planning (default: {DEFAULT_TARGET_LRA}).",
    )
    parser.add_argument(
        "--loudnorm-plan",
        action="store_true",
        help="Run FFmpeg loudnorm pass 1 and include a safe pass-2 command in JSON/Markdown output.",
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


def _is_batch_invocation(paths: Sequence[str]) -> bool:
    return len(paths) > 1 or Path(paths[0]).is_dir()


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    is_batch = _is_batch_invocation(args.paths)

    if is_batch and args.format in SINGLE_ONLY_FORMATS:
        print(
            f"mixlog: format '{args.format}' requires a single file input; use json, csv, or md for batch scans.",
            file=sys.stderr,
        )
        return 1

    common_kwargs = {
        "ffmpeg": args.ffmpeg,
        "ffprobe": args.ffprobe,
        "audio_stream": args.stream,
        "window_ms": args.window_ms,
        "sample_rate": args.sample_rate,
        "silence_db": args.silence_db,
        "min_silence_s": args.min_silence,
        "include_loudness": not args.no_loudness,
        "target_lufs": args.target_lufs,
        "lufs_tolerance": args.lufs_tolerance,
        "max_true_peak": args.max_true_peak,
        "include_windows": not args.no_windows,
    }

    try:
        if is_batch:
            batch = analyze_batch(args.paths, recursive=args.recursive, **common_kwargs)
            if args.format == "json":
                output = format_json(batch)
            elif args.format == "csv":
                output = format_batch_csv(batch)
            elif args.format == "md":
                output = format_batch_markdown(batch)
            else:
                raise ValueError(f"Unsupported batch format: {args.format}")
            sys.stdout.write(output)
            summary = batch["summary"]
            if summary["error_files"] > 0:
                print(
                    f"mixlog: {summary['error_files']} file(s) failed analysis (see report).",
                    file=sys.stderr,
                )
                return 1
            if args.check and summary["warn_files"] > 0:
                print(
                    f"QC WARN: {summary['warn_files']} of {summary['total_files']} file(s) triggered QC warnings.",
                    file=sys.stderr,
                )
                return 2
            return 0

        report = analyze(
            args.paths[0],
            include_loudnorm_plan=(args.loudnorm_plan or args.format == "loudnorm"),
            target_lra=args.target_lra,
            **common_kwargs,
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
        elif args.format == "srt":
            output = format_srt(report)
        elif args.format == "vtt":
            output = format_vtt(report)
        elif args.format == "keeplist":
            output = format_keeplist(report, pad_s=args.keep_pad, min_keep_s=args.min_keep)
        elif args.format == "loudnorm":
            output = format_loudnorm_plan(report)
            if not (report.get("loudnorm_plan") or {}).get("available"):
                print("mixlog: source audio is silent or non-finite; no loudnorm command emitted.", file=sys.stderr)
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
