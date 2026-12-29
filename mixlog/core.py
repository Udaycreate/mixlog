"""Core FFprobe/FFmpeg mixed-audio measurement and QC routines.

All measurements describe the mixed audio stream only. No AI models,
external Python packages, or network calls are used.
"""

from __future__ import annotations

from array import array
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
import subprocess
import sys
from typing import Any, Sequence

VERSION = "0.2.0"
SCHEMA = "mixlog/1"
BATCH_SCHEMA = "mixlog/batch-1"
MEDIA_EXTENSIONS = frozenset(
    {
        ".mp4",
        ".mkv",
        ".mov",
        ".m4v",
        ".webm",
        ".avi",
        ".wav",
        ".mp3",
        ".m4a",
        ".flac",
        ".aac",
        ".ogg",
        ".opus",
    }
)
DEFAULT_SAMPLE_RATE = 16000
DEFAULT_WINDOW_MS = 100
DEFAULT_SILENCE_DB = -50.0
DEFAULT_MIN_SILENCE_S = 0.5
DEFAULT_TARGET_LUFS = -16.0
DEFAULT_LUFS_TOLERANCE = 2.0
DEFAULT_MAX_TRUE_PEAK = -1.0
FULL_SCALE_THRESHOLD = 32766

LIMITATIONS = [
    "Measurements reflect the mixed audio stream only and cannot separate speech, music, effects, or ambience.",
    "Loud windows may be narration or any other sound; level changes are not editorial or musical labels.",
    "Near-silence and clipping rules are technical thresholds, not perceptual quality judgments.",
    "Source files are read strictly without modification or normalization.",
]


def _percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = (len(ordered) - 1) * q
    lo = int(idx)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (idx - lo)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _parse_float(raw: str | None) -> float | None:
    if raw is None:
        return None
    text = raw.strip().lower()
    if not text or text in {"nan", "-inf", "+inf", "inf", "n/a"}:
        return None
    try:
        val = float(text)
    except ValueError:
        return None
    return val if math.isfinite(val) else None


def probe_media(path: Path, ffprobe: str = "ffprobe", audio_stream: int = 0) -> dict[str, Any]:
    """Inspect container and selected audio stream metadata using ffprobe."""
    cmd = [
        ffprobe,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise RuntimeError(f"ffprobe not found ({ffprobe}). Install FFmpeg and ensure it is on PATH.") from exc
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed ({proc.returncode}): {proc.stderr.strip()[-1000:]}")
    data = json.loads(proc.stdout)
    streams = data.get("streams") or []
    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
    if not audio_streams:
        raise ValueError(f"No audio streams found in {path.name}.")
    if audio_stream < 0 or audio_stream >= len(audio_streams):
        raise ValueError(
            f"Audio stream index {audio_stream} out of range (found {len(audio_streams)} audio stream(s))."
        )
    selected = audio_streams[audio_stream]
    fmt = data.get("format") or {}
    return {
        "file_name": path.name,
        "size_bytes": path.stat().st_size,
        "format_name": fmt.get("format_name"),
        "duration_seconds": _parse_float(fmt.get("duration")) or _parse_float(selected.get("duration")),
        "audio_stream_count": len(audio_streams),
        "audio_stream_index": audio_stream,
        "codec_name": selected.get("codec_name"),
        "sample_rate_hz": int(selected["sample_rate"]) if selected.get("sample_rate") else None,
        "channels": int(selected["channels"]) if selected.get("channels") is not None else None,
        "channel_layout": selected.get("channel_layout"),
    }


def _merge_spans(
    spans: list[tuple[float, float, int]],
    min_duration_s: float = 0.0,
) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    for start, end, count in spans:
        if merged and start <= merged[-1]["end_s"] + 1e-4:
            merged[-1]["end_s"] = end
            merged[-1]["duration_s"] = round(merged[-1]["end_s"] - merged[-1]["start_s"], 4)
            merged[-1]["count"] += count
        else:
            merged.append(
                {
                    "start_s": start,
                    "end_s": end,
                    "duration_s": round(end - start, 4),
                    "count": count,
                }
            )
    return [row for row in merged if row["duration_s"] + 1e-6 >= min_duration_s]


def measure_pcm(
    path: Path,
    ffmpeg: str = "ffmpeg",
    audio_stream: int = 0,
    window_ms: int = DEFAULT_WINDOW_MS,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    silence_db: float = DEFAULT_SILENCE_DB,
    min_silence_s: float = DEFAULT_MIN_SILENCE_S,
) -> dict[str, Any]:
    """Decode the selected audio stream to mono s16le PCM and profile fixed windows."""
    if not (20 <= window_ms <= 1000):
        raise ValueError("window_ms must be between 20 and 1000.")
    if sample_rate < 8000:
        raise ValueError("sample_rate must be at least 8000 Hz.")
    if min_silence_s < 0:
        raise ValueError("min_silence_s must be non-negative.")

    cmd = [
        ffmpeg,
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(path),
        "-map",
        f"0:a:{audio_stream}",
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-f",
        "s16le",
        "-acodec",
        "pcm_s16le",
        "pipe:1",
    ]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except FileNotFoundError as exc:
        raise RuntimeError(f"ffmpeg not found ({ffmpeg}). Install FFmpeg and ensure it is on PATH.") from exc

    assert proc.stdout is not None
    samples_per_window = max(1, round(sample_rate * (window_ms / 1000.0)))
    bytes_per_window = samples_per_window * 2
    windows: list[dict[str, Any]] = []
    quiet_raw: list[tuple[float, float, int]] = []
    clip_raw: list[tuple[float, float, int]] = []
    total_clipping = 0
    total_samples = 0

    try:
        while True:
            data = proc.stdout.read(bytes_per_window)
            if not data:
                break
            if len(data) % 2:
                data += b"\0"
            samples = array("h")
            samples.frombytes(data)
            if sys.byteorder != "little":
                samples.byteswap()
            count = len(samples)
            if count == 0:
                continue
            sum_sq = sum(v * v for v in samples)
            peak = max(abs(v) for v in samples)
            rms = math.sqrt(sum_sq / count) / 32768.0
            peak_lin = peak / 32768.0
            start_s = round(total_samples / sample_rate, 4)
            end_s = round((total_samples + count) / sample_rate, 4)
            rms_db = round(20.0 * math.log10(max(rms, 1e-10)), 3)
            peak_db = round(20.0 * math.log10(max(peak_lin, 1e-10)), 3)
            clip_count = sum(1 for v in samples if abs(v) >= FULL_SCALE_THRESHOLD)
            windows.append(
                {
                    "start_s": start_s,
                    "end_s": end_s,
                    "rms_dbfs": rms_db,
                    "peak_dbfs": peak_db,
                    "clipping_samples": clip_count,
                }
            )
            if rms_db < silence_db:
                quiet_raw.append((start_s, end_s, 1))
            if clip_count > 0:
                clip_raw.append((start_s, end_s, clip_count))
                total_clipping += clip_count
            total_samples += count
    finally:
        stderr = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
        if proc.stdout:
            proc.stdout.close()
        if proc.stderr:
            proc.stderr.close()
        rc = proc.wait()

    if rc != 0:
        raise RuntimeError(f"ffmpeg audio decode failed ({rc}): {stderr.strip()[-1000:]}")
    if total_samples == 0:
        raise ValueError("Selected audio stream contains no decodable samples.")

    levels = [w["rms_dbfs"] for w in windows]
    peaks = [w["peak_dbfs"] for w in windows]
    silence_spans = [
        {
            "start_s": s["start_s"],
            "end_s": s["end_s"],
            "duration_s": s["duration_s"],
            "rule": f"{window_ms} ms RMS below {silence_db:g} dBFS",
        }
        for s in _merge_spans(quiet_raw, min_duration_s=min_silence_s)
    ]
    clipping_events = [
        {
            "start_s": c["start_s"],
            "end_s": c["end_s"],
            "duration_s": c["duration_s"],
            "clipping_samples": c["count"],
        }
        for c in _merge_spans(clip_raw, min_duration_s=0.0)
    ]

    return {
        "analysis_sample_rate_hz": sample_rate,
        "analysis_channels": 1,
        "window_ms": window_ms,
        "decoded_sample_count": total_samples,
        "duration_seconds": round(total_samples / sample_rate, 4),
        "rms_dbfs_min": round(min(levels), 3),
        "rms_dbfs_p10": round(_percentile(levels, 0.1) or 0.0, 3),
        "rms_dbfs_median": round(statistics.median(levels), 3),
        "rms_dbfs_p90": round(_percentile(levels, 0.9) or 0.0, 3),
        "peak_dbfs_max": round(max(peaks), 3),
        "silence_threshold_dbfs": silence_db,
        "min_silence_seconds": min_silence_s,
        "near_silence_spans": silence_spans,
        "clipping_samples_total": total_clipping,
        "clipping_events": clipping_events,
        "windows": windows,
    }


def measure_loudness(
    path: Path,
    ffmpeg: str = "ffmpeg",
    audio_stream: int = 0,
) -> dict[str, float | None]:
    """Measure EBU R128 integrated loudness, loudness range (LRA), and true peak."""
    cmd = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-i",
        str(path),
        "-map",
        f"0:a:{audio_stream}",
        "-vn",
        "-af",
        "ebur128=peak=true",
        "-f",
        "null",
        "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace", check=False)
    except FileNotFoundError as exc:
        raise RuntimeError(f"ffmpeg not found ({ffmpeg}). Install FFmpeg and ensure it is on PATH.") from exc
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg ebur128 failed ({proc.returncode}): {proc.stderr.strip()[-1000:]}")

    text = proc.stderr
    summary_idx = text.rfind("Summary:")
    block = text[summary_idx:] if summary_idx != -1 else text

    integrated = re.search(r"Integrated loudness:\s*\r?\n\s*I:\s*([+-]?(?:\d+(?:\.\d+)?|inf|nan))\s*LUFS", block, re.I)
    lra = re.search(r"Loudness range:\s*\r?\n\s*LRA:\s*([+-]?(?:\d+(?:\.\d+)?|inf|nan))\s*LU", block, re.I)
    true_peak = re.search(r"(?:True\s+peak|Peak):\s*([+-]?(?:\d+(?:\.\d+)?|inf|nan))\s*dB(?:FS|TP)?", block, re.I)

    return {
        "integrated_lufs": _parse_float(integrated.group(1)) if integrated else None,
        "lra_lu": _parse_float(lra.group(1)) if lra else None,
        "true_peak_dbtp": _parse_float(true_peak.group(1)) if true_peak else None,
    }


def check_thresholds(
    report: dict[str, Any],
    target_lufs: float = DEFAULT_TARGET_LUFS,
    lufs_tolerance: float = DEFAULT_LUFS_TOLERANCE,
    max_true_peak: float = DEFAULT_MAX_TRUE_PEAK,
) -> list[dict[str, Any]]:
    """Evaluate technical QC warnings against configurable targets."""
    findings: list[dict[str, Any]] = []
    loud = report.get("loudness") or {}
    integrated = loud.get("integrated_lufs")
    true_peak = loud.get("true_peak_dbtp")
    profile = report.get("profile") or {}

    if integrated is not None and abs(integrated - target_lufs) > lufs_tolerance:
        findings.append(
            {
                "kind": "loudness_off_target",
                "severity": "warn",
                "value": integrated,
                "message": (
                    f"Integrated loudness {integrated:.1f} LUFS is outside "
                    f"{target_lufs - lufs_tolerance:.1f} to {target_lufs + lufs_tolerance:.1f} LUFS."
                ),
            }
        )
    if true_peak is not None and true_peak > max_true_peak:
        findings.append(
            {
                "kind": "true_peak_high",
                "severity": "warn",
                "value": true_peak,
                "message": f"True peak {true_peak:.1f} dBTP exceeds {max_true_peak:.1f} dBTP limit.",
            }
        )
    clip_total = profile.get("clipping_samples_total", 0)
    if clip_total > 0:
        findings.append(
            {
                "kind": "clipping",
                "severity": "warn",
                "value": clip_total,
                "message": f"Detected {clip_total} sample(s) at or near full scale across {len(profile.get('clipping_events', []))} event(s).",
            }
        )
    silence_spans = profile.get("near_silence_spans") or []
    if silence_spans:
        total_silent = sum(s["duration_s"] for s in silence_spans)
        findings.append(
            {
                "kind": "near_silence",
                "severity": "info",
                "value": round(total_silent, 3),
                "message": f"Found {len(silence_spans)} near-silence span(s) totaling {total_silent:.2f} s.",
            }
        )
    return findings


def analyze(
    path: str | Path,
    *,
    ffmpeg: str = "ffmpeg",
    ffprobe: str = "ffprobe",
    audio_stream: int = 0,
    window_ms: int = DEFAULT_WINDOW_MS,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    silence_db: float = DEFAULT_SILENCE_DB,
    min_silence_s: float = DEFAULT_MIN_SILENCE_S,
    include_loudness: bool = True,
    target_lufs: float = DEFAULT_TARGET_LUFS,
    lufs_tolerance: float = DEFAULT_LUFS_TOLERANCE,
    max_true_peak: float = DEFAULT_MAX_TRUE_PEAK,
    include_windows: bool = True,
) -> dict[str, Any]:
    """Run full model-free mixed-audio analysis and return a mixlog/1 report dict."""
    media_path = Path(path)
    if not media_path.is_file():
        raise FileNotFoundError(f"Input file not found: {media_path}")

    media = probe_media(media_path, ffprobe=ffprobe, audio_stream=audio_stream)
    sha256 = _sha256_file(media_path)
    profile = measure_pcm(
        media_path,
        ffmpeg=ffmpeg,
        audio_stream=audio_stream,
        window_ms=window_ms,
        sample_rate=sample_rate,
        silence_db=silence_db,
        min_silence_s=min_silence_s,
    )
    loudness = measure_loudness(media_path, ffmpeg=ffmpeg, audio_stream=audio_stream) if include_loudness else None

    if not include_windows:
        profile = {k: v for k, v in profile.items() if k != "windows"}

    report: dict[str, Any] = {
        "schema": SCHEMA,
        "generator": f"mixlog {VERSION}",
        "source": {
            **media,
            "sha256": sha256,
        },
        "loudness": loudness,
        "profile": profile,
        "limitations": list(LIMITATIONS),
    }
    report["findings"] = check_thresholds(
        report,
        target_lufs=target_lufs,
        lufs_tolerance=lufs_tolerance,
        max_true_peak=max_true_peak,
    )
    return report


def iter_media_files(
    paths: Sequence[str | Path],
    *,
    recursive: bool = False,
    extensions: frozenset[str] = MEDIA_EXTENSIONS,
) -> list[Path]:
    """Expand files and directories into a deduplicated, sorted list of media paths.

    Explicit file arguments are always included regardless of extension.
    Directory scans include only files matching ``extensions`` (case-insensitive).
    """
    if not paths:
        raise ValueError("Provide at least one media file or directory.")

    found: list[Path] = []
    seen: set[str] = set()

    def _add(candidate: Path) -> None:
        key = str(candidate.resolve())
        if key not in seen:
            seen.add(key)
            found.append(candidate)

    for raw in paths:
        target = Path(raw)
        if not target.exists():
            raise FileNotFoundError(f"Input path not found: {target}")
        if target.is_file():
            _add(target)
        elif target.is_dir():
            iterator = target.rglob("*") if recursive else target.iterdir()
            entries = sorted(
                (p for p in iterator if p.is_file() and p.suffix.lower() in extensions),
                key=lambda p: p.as_posix().lower(),
            )
            for entry in entries:
                _add(entry)
        else:
            raise ValueError(f"Unsupported path type: {target}")

    if not found:
        raise ValueError("No matching audio/video files found in the provided directory.")
    return found


def analyze_batch(
    paths: Sequence[str | Path],
    *,
    recursive: bool = False,
    ffmpeg: str = "ffmpeg",
    ffprobe: str = "ffprobe",
    audio_stream: int = 0,
    window_ms: int = DEFAULT_WINDOW_MS,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    silence_db: float = DEFAULT_SILENCE_DB,
    min_silence_s: float = DEFAULT_MIN_SILENCE_S,
    include_loudness: bool = True,
    target_lufs: float = DEFAULT_TARGET_LUFS,
    lufs_tolerance: float = DEFAULT_LUFS_TOLERANCE,
    max_true_peak: float = DEFAULT_MAX_TRUE_PEAK,
    include_windows: bool = True,
) -> dict[str, Any]:
    """Analyze multiple files or directories, isolating per-file errors cleanly."""
    targets = iter_media_files(paths, recursive=recursive)
    items: list[dict[str, Any]] = []
    ok_files = 0
    warn_files = 0
    error_files = 0
    total_duration_s = 0.0
    total_clipping = 0
    total_silence_s = 0.0

    for target in targets:
        try:
            report = analyze(
                target,
                ffmpeg=ffmpeg,
                ffprobe=ffprobe,
                audio_stream=audio_stream,
                window_ms=window_ms,
                sample_rate=sample_rate,
                silence_db=silence_db,
                min_silence_s=min_silence_s,
                include_loudness=include_loudness,
                target_lufs=target_lufs,
                lufs_tolerance=lufs_tolerance,
                max_true_peak=max_true_peak,
                include_windows=include_windows,
            )
            warnings = [f for f in report.get("findings", []) if f.get("severity") == "warn"]
            status = "warn" if warnings else "ok"
            if status == "warn":
                warn_files += 1
            else:
                ok_files += 1
            prof = report.get("profile") or {}
            total_duration_s += float(prof.get("duration_seconds") or 0.0)
            total_clipping += int(prof.get("clipping_samples_total") or 0)
            total_silence_s += sum(float(s.get("duration_s") or 0.0) for s in prof.get("near_silence_spans") or [])
            items.append(
                {
                    "file": target.as_posix(),
                    "file_name": target.name,
                    "status": status,
                    "report": report,
                    "error": None,
                }
            )
        except Exception as exc:
            error_files += 1
            items.append(
                {
                    "file": target.as_posix(),
                    "file_name": target.name,
                    "status": "error",
                    "report": None,
                    "error": str(exc),
                }
            )

    return {
        "schema": BATCH_SCHEMA,
        "generator": f"mixlog {VERSION}",
        "targets": {
            "target_lufs": target_lufs,
            "lufs_tolerance": lufs_tolerance,
            "max_true_peak_dbtp": max_true_peak,
            "silence_threshold_dbfs": silence_db,
            "min_silence_seconds": min_silence_s,
        },
        "summary": {
            "total_files": len(items),
            "ok_files": ok_files,
            "warn_files": warn_files,
            "error_files": error_files,
            "total_duration_s": round(total_duration_s, 3),
            "total_clipping_samples": total_clipping,
            "total_silence_s": round(total_silence_s, 3),
        },
        "items": items,
        "limitations": list(LIMITATIONS),
    }
