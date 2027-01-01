"""Output formatters for MixLog single-file and batch reports."""

from __future__ import annotations

import csv
import io
import json
from typing import Any

from .core import DEFAULT_KEEP_PAD_S, DEFAULT_MIN_KEEP_S, build_keep_segments


def format_json(report: dict[str, Any]) -> str:
    return json.dumps(report, indent=2) + "\n"


def format_csv(report: dict[str, Any]) -> str:
    windows = (report.get("profile") or {}).get("windows")
    if windows is None:
        raise ValueError("CSV output requires per-window measurements (do not pass --no-windows).")
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["start_s", "end_s", "rms_dbfs", "peak_dbfs", "clipping_samples"])
    for w in windows:
        writer.writerow([w["start_s"], w["end_s"], w["rms_dbfs"], w["peak_dbfs"], w["clipping_samples"]])
    return buf.getvalue()


def _marker_notes(report: dict[str, Any]) -> list[dict[str, Any]]:
    profile = report.get("profile") or {}
    notes: list[dict[str, Any]] = []
    silence_db = profile.get("silence_threshold_dbfs", -50.0)
    for span in profile.get("near_silence_spans") or []:
        notes.append(
            {
                "start": round(span["start_s"] * 1000),
                "end": round(span["end_s"] * 1000),
                "text": f"Near-silence (< {silence_db:g} dBFS, {span['duration_s']:.2f}s)",
            }
        )
    for ev in profile.get("clipping_events") or []:
        start_ms = round(ev["start_s"] * 1000)
        end_ms = round(ev["end_s"] * 1000)
        notes.append(
            {
                "start": start_ms,
                "end": end_ms if end_ms > start_ms else None,
                "text": f"Clipping ({ev['clipping_samples']} sample(s) near full scale)",
            }
        )
    notes.sort(key=lambda n: (n["start"], n["end"] if n["end"] is not None else n["start"]))
    return notes


def format_labels(report: dict[str, Any]) -> str:
    notes = _marker_notes(report)
    if not notes:
        return ""
    lines = []
    for n in notes:
        start_s = n["start"] / 1000.0
        end_s = (n["end"] if n["end"] is not None else n["start"]) / 1000.0
        label = n["text"].replace("\t", " ").replace("\n", " ")
        lines.append(f"{start_s:.3f}\t{end_s:.3f}\t{label}")
    return "\n".join(lines) + "\n"


def _fmt_clock(ms: int, sep: str) -> str:
    total_s, rem_ms = divmod(ms, 1000)
    hours, rem_s = divmod(total_s, 3600)
    minutes, seconds = divmod(rem_s, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}{sep}{rem_ms:03d}"


def format_srt(report: dict[str, Any]) -> str:
    """Export near-silence and clipping events as SRT sidecar subtitles."""
    notes = _marker_notes(report)
    if not notes:
        return ""
    blocks = []
    for idx, n in enumerate(notes, start=1):
        start_ms = n["start"]
        end_ms = n["end"] if n["end"] is not None else start_ms + 2000
        blocks.append(
            f"{idx}\r\n"
            f"{_fmt_clock(start_ms, ',')} --> {_fmt_clock(end_ms, ',')}\r\n"
            f"{n['text']}\r\n"
        )
    return "\r\n".join(blocks)


def format_vtt(report: dict[str, Any]) -> str:
    """Export near-silence and clipping events as WebVTT sidecar subtitles."""
    notes = _marker_notes(report)
    if not notes:
        return "WEBVTT\n"
    blocks = ["WEBVTT"]
    for idx, n in enumerate(notes, start=1):
        start_ms = n["start"]
        end_ms = n["end"] if n["end"] is not None else start_ms + 2000
        blocks.append(
            f"{idx}\n"
            f"{_fmt_clock(start_ms, '.')} --> {_fmt_clock(end_ms, '.')}\n"
            f"{n['text']}"
        )
    return "\n\n".join(blocks) + "\n"


def format_cuefold(report: dict[str, Any]) -> str:
    """Export near-silence and clipping events as CueFold-compatible cuefold/1 JSON."""
    payload = {
        "format": "cuefold/1",
        "notes": _marker_notes(report),
    }
    return json.dumps(payload, indent=2) + "\n"


def format_keeplist(
    report: dict[str, Any],
    *,
    pad_s: float = DEFAULT_KEEP_PAD_S,
    min_keep_s: float = DEFAULT_MIN_KEEP_S,
) -> str:
    """Export non-silence kept segments as LosslessCut / CueFold compatible CSV."""
    prof = report.get("profile") or {}
    duration_s = float(prof.get("duration_seconds") or 0.0)
    silences = prof.get("near_silence_spans") or []
    segments = build_keep_segments(duration_s, silences, pad_s=pad_s, min_keep_s=min_keep_s)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["start", "end", "name"])
    for seg in segments:
        writer.writerow([f"{seg['start_s']:.3f}", f"{seg['end_s']:.3f}", seg["name"]])
    return buf.getvalue()


def _format_loudnorm_lines(plan: dict[str, Any]) -> list[str]:
    target = plan.get("target") or {}
    lines = [
        "## Two-Pass Loudnorm Plan",
        "",
        (
            f"- **Target:** `{target.get('integrated_lufs', '?')} LUFS` · "
            f"TP `{target.get('max_true_peak_dbtp', '?')} dBTP` · "
            f"LRA `{target.get('lra_lu', '?')} LU`"
        ),
    ]
    if not plan.get("available"):
        lines.append(f"- **Status:** Unavailable — {plan.get('reason') or 'non-finite loudness values.'}")
        return lines
    measured = plan.get("measured") or {}
    lines.extend(
        [
            f"- **Mode predicted by pass 1:** `{plan.get('normalization_type') or 'unknown'}`",
            (
                f"- **Measured:** I `{measured.get('input_i')} LUFS` · "
                f"TP `{measured.get('input_tp')} dBTP` · "
                f"LRA `{measured.get('input_lra')} LU` · "
                f"Thresh `{measured.get('input_thresh')} LUFS` · "
                f"Offset `{measured.get('target_offset')}`"
            ),
            f"- **Suggested output file:** `{plan.get('output_file')}` (never overwrites original)",
            "",
            "```sh",
            str(plan.get("command") or ""),
            "```",
        ]
    )
    for note in plan.get("notes") or []:
        lines.append(f"- {note}")
    return lines


def format_loudnorm_plan(report: dict[str, Any]) -> str:
    """Format a standalone two-pass FFmpeg loudnorm plan as Markdown."""
    plan = report.get("loudnorm_plan")
    if plan is None:
        raise ValueError("Report does not include loudnorm_plan (pass include_loudnorm_plan=True).")
    src = report.get("source") or {}
    lines = [f"# MixLog Loudnorm Plan — {src.get('file_name', 'unknown')}", ""]
    lines.extend(_format_loudnorm_lines(plan))
    return "\n".join(lines) + "\n"


def _fmt_num(val: float | None, unit: str) -> str:
    return f"{val:.1f} {unit}" if val is not None else "n/a"


def format_markdown(report: dict[str, Any]) -> str:
    src = report.get("source") or {}
    prof = report.get("profile") or {}
    loud = report.get("loudness")
    findings = report.get("findings") or []

    lines = [
        f"# MixLog Audio QC — {src.get('file_name', 'unknown')}",
        "",
        f"- **SHA-256:** `{src.get('sha256', '')}`",
        f"- **Container / Codec:** `{src.get('format_name', 'unknown')}` / `{src.get('codec_name', 'unknown')}`",
        f"- **Source Audio:** `{src.get('sample_rate_hz', '?')} Hz`, `{src.get('channels', '?')} ch`, duration `{prof.get('duration_seconds', '?')} s`",
        f"- **Window Profile:** `{prof.get('window_ms', 100)} ms` RMS min `{prof.get('rms_dbfs_min')} dBFS`, median `{prof.get('rms_dbfs_median')} dBFS`, p90 `{prof.get('rms_dbfs_p90')} dBFS`, max peak `{prof.get('peak_dbfs_max')} dBFS`",
        f"- **Clipping Samples (near full scale):** `{prof.get('clipping_samples_total', 0)}`",
    ]
    if loud is not None:
        lines.append(
            f"- **EBU R128 Loudness:** `{_fmt_num(loud.get('integrated_lufs'), 'LUFS')}` · "
            f"LRA `{_fmt_num(loud.get('lra_lu'), 'LU')}` · "
            f"True Peak `{_fmt_num(loud.get('true_peak_dbtp'), 'dBTP')}`"
        )

    lines.append("")
    lines.append("## QC Findings")
    if findings:
        for f in findings:
            lines.append(f"- **[{f['severity'].upper()}]** {f['message']}")
    else:
        lines.append("- No threshold warnings.")

    silences = prof.get("near_silence_spans") or []
    if silences:
        lines.extend(
            [
                "",
                "## Near-Silence Spans",
                "",
                "| Start (s) | End (s) | Duration (s) | Rule |",
                "| ---: | ---: | ---: | --- |",
            ]
        )
        for s in silences:
            lines.append(f"| {s['start_s']:.3f} | {s['end_s']:.3f} | {s['duration_s']:.3f} | {s['rule']} |")

    clips = prof.get("clipping_events") or []
    if clips:
        lines.extend(
            [
                "",
                "## Clipping Events",
                "",
                "| Start (s) | End (s) | Samples |",
                "| ---: | ---: | ---: |",
            ]
        )
        for c in clips:
            lines.append(f"| {c['start_s']:.3f} | {c['end_s']:.3f} | {c['clipping_samples']} |")

    loudnorm_plan = report.get("loudnorm_plan")
    if loudnorm_plan is not None:
        lines.extend(["", *_format_loudnorm_lines(loudnorm_plan)])

    lines.extend(["", "## Limitations"])
    for item in report.get("limitations") or []:
        lines.append(f"- {item}")

    return "\n".join(lines) + "\n"


def _md_cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def format_batch_csv(batch: dict[str, Any]) -> str:
    """Export one summary row per analyzed file for spreadsheets or CI."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "file",
            "status",
            "duration_s",
            "integrated_lufs",
            "lra_lu",
            "true_peak_dbtp",
            "rms_median_dbfs",
            "peak_max_dbfs",
            "clipping_samples",
            "silence_spans",
            "silence_total_s",
            "warnings",
            "sha256",
            "error",
        ]
    )
    for item in batch.get("items") or []:
        rep = item.get("report")
        if rep is None:
            writer.writerow([item.get("file", ""), item.get("status", "error"), "", "", "", "", "", "", "", "", "", "", "", item.get("error") or ""])
            continue
        prof = rep.get("profile") or {}
        loud = rep.get("loudness") or {}
        src = rep.get("source") or {}
        silences = prof.get("near_silence_spans") or []
        warnings = [f["kind"] for f in rep.get("findings") or [] if f.get("severity") == "warn"]
        writer.writerow(
            [
                item.get("file", ""),
                item.get("status", "ok"),
                prof.get("duration_seconds", ""),
                loud.get("integrated_lufs", "") if loud.get("integrated_lufs") is not None else "",
                loud.get("lra_lu", "") if loud.get("lra_lu") is not None else "",
                loud.get("true_peak_dbtp", "") if loud.get("true_peak_dbtp") is not None else "",
                prof.get("rms_dbfs_median", ""),
                prof.get("peak_dbfs_max", ""),
                prof.get("clipping_samples_total", 0),
                len(silences),
                round(sum(float(s.get("duration_s") or 0.0) for s in silences), 3),
                ";".join(warnings),
                src.get("sha256", ""),
                "",
            ]
        )
    return buf.getvalue()


def format_batch_markdown(batch: dict[str, Any]) -> str:
    """Render a side-by-side Markdown comparison table for a batch of files."""
    summary = batch.get("summary") or {}
    lines = [
        "# MixLog Batch Audio QC",
        "",
        (
            f"- **Files:** `{summary.get('total_files', 0)}` total "
            f"(`{summary.get('ok_files', 0)}` OK · "
            f"`{summary.get('warn_files', 0)}` WARN · "
            f"`{summary.get('error_files', 0)}` ERROR)"
        ),
        f"- **Total Duration:** `{summary.get('total_duration_s', 0)} s`",
        f"- **Total Clipping Samples:** `{summary.get('total_clipping_samples', 0)}`",
        f"- **Total Near-Silence:** `{summary.get('total_silence_s', 0)} s`",
        "",
        "| File | Status | Dur (s) | LUFS | LRA | True Peak | Median RMS | Clip | Silence (s) |",
        "| --- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    detail_lines: list[str] = []
    for item in batch.get("items") or []:
        name = _md_cell(str(item.get("file_name") or item.get("file") or "unknown"))
        status = str(item.get("status") or "ok").upper()
        rep = item.get("report")
        if rep is None:
            lines.append(f"| {name} | {status} | — | — | — | — | — | — | — |")
            detail_lines.append(f"- **{name}** (`ERROR`): {item.get('error') or 'Unknown error'}")
            continue
        prof = rep.get("profile") or {}
        loud = rep.get("loudness") or {}
        sil_total = sum(float(s.get("duration_s") or 0.0) for s in prof.get("near_silence_spans") or [])
        lines.append(
            f"| {name} | {status} | "
            f"{float(prof.get('duration_seconds') or 0.0):.2f} | "
            f"{_fmt_num(loud.get('integrated_lufs'), '') .strip()} | "
            f"{_fmt_num(loud.get('lra_lu'), '').strip()} | "
            f"{_fmt_num(loud.get('true_peak_dbtp'), '').strip()} | "
            f"{float(prof.get('rms_dbfs_median') or 0.0):.1f} | "
            f"{int(prof.get('clipping_samples_total') or 0)} | "
            f"{sil_total:.2f} |"
        )
        warnings = [f for f in rep.get("findings") or [] if f.get("severity") == "warn"]
        for w in warnings:
            detail_lines.append(f"- **{name}** (`WARN`): {w['message']}")

    if detail_lines:
        lines.extend(["", "## Details", *detail_lines])

    lines.extend(["", "## Limitations"])
    for lim in batch.get("limitations") or []:
        lines.append(f"- {lim}")
    return "\n".join(lines) + "\n"
