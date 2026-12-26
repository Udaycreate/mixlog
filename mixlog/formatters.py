"""Output formatters for MixLog reports (JSON, CSV, Markdown, Audacity labels, CueFold)."""

from __future__ import annotations

import csv
import io
import json
from typing import Any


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


def format_cuefold(report: dict[str, Any]) -> str:
    """Export near-silence and clipping events as CueFold-compatible cuefold/1 JSON."""
    payload = {
        "format": "cuefold/1",
        "notes": _marker_notes(report),
    }
    return json.dumps(payload, indent=2) + "\n"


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

    lines.extend(["", "## Limitations"])
    for item in report.get("limitations") or []:
        lines.append(f"- {item}")

    return "\n".join(lines) + "\n"
