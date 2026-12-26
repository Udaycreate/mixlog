# MixLog

Fast, model-free mixed-audio measurement and render QC CLI powered by **FFmpeg** and **FFprobe** — with zero Python dependencies.

MixLog inspects a finished render or raw recording (read-only), records its SHA-256 digest, profiles RMS/peak levels, detects clipping and near-silence spans, measures EBU R128 loudness (`LUFS` / `LRA` / `dBTP`), and exports findings as **JSON**, **CSV**, **Markdown**, **Audacity labels**, or **[CueFold](https://github.com/Udaycreate/cuefold) `cuefold/1` JSON**.

## Why MixLog exists

Heavy audio ML models are slow and brittle when all you actually want before editing or uploading a video is trustworthy technical evidence: *Is it too quiet? Did it clip? Where is dead air? Did the file hash change?*

MixLog stays intentionally small, deterministic, and offline — using only Python's standard library plus the FFmpeg/FFprobe already installed on your machine.

## Requirements

- **Python 3.10+** (zero third-party packages)
- **FFmpeg** and **FFprobe** on `PATH` (or pass `--ffmpeg` / `--ffprobe`)

## Quick start

Run directly from a clone:

```sh
git clone https://github.com/Udaycreate/mixlog.git
cd mixlog
python -m mixlog render.mp4 --format md
```

Or install the `mixlog` command locally:

```sh
pip install .
mixlog render.mp4 --check --format md
```

## Common workflows

```sh
# Full JSON report (schema: mixlog/1) with SHA-256, loudness, and 100 ms windows
mixlog render.mp4

# Compact summary JSON without per-window array
mixlog render.mp4 --no-windows

# Per-window RMS / peak / clipping table as CSV
mixlog render.mp4 --format csv > levels.csv

# Export near-silence & clipping markers for Audacity
mixlog render.mp4 --format labels > markers.txt

# Pipe directly into CueFold v0.3.0 to inspect or export Resolve marker EDL / SRT / WebVTT
mixlog render.mp4 --format cuefold > audio-markers.json
node ../cuefold/cli.js audio-markers.json --format edl --fps 30 > markers.edl

# Fail a script/CI check (exit code 2) if loudness, true peak, or clipping exceeds targets
mixlog render.mp4 --check --target-lufs -14 --max-true-peak -1.0 --silence-db -48 --min-silence 0.8
```

Exit codes: `0` ok, `1` input/FFmpeg error, `2` QC warning(s) triggered under `--check`.

## Example output

Running `mixlog mixlog_sample.mp4 --format md` on a 4 s synthetic clip containing 1.4 s of silence between two tones:

```markdown
# MixLog Audio QC — mixlog_sample.mp4

- **SHA-256:** `a898bce3db46d5bfa1ea62bfbe3203132ba63ffcc098670d99fa5c9984619f3e`
- **Container / Codec:** `mov,mp4,m4a,3gp,3g2,mj2` / `aac`
- **Source Audio:** `48000 Hz`, `1 ch`, duration `4.0 s`
- **Window Profile:** `100 ms` RMS min `-200.0 dBFS`, median `-34.23 dBFS`, p90 `-34.217 dBFS`, max peak `-30.318 dBFS`
- **Clipping Samples (near full scale):** `0`
- **EBU R128 Loudness:** `-35.4 LUFS` · LRA `0.0 LU` · True Peak `-30.3 dBTP`

## QC Findings
- **[WARN]** Integrated loudness -35.4 LUFS is outside -18.0 to -14.0 LUFS.
- **[INFO]** Found 1 near-silence span(s) totaling 1.40 s.

## Near-Silence Spans

| Start (s) | End (s) | Duration (s) | Rule |
| ---: | ---: | ---: | --- |
| 1.200 | 2.600 | 1.400 | 100 ms RMS below -50 dBFS |
```

And `--format cuefold`:

```json
{
  "format": "cuefold/1",
  "notes": [
    {
      "start": 1200,
      "end": 2600,
      "text": "Near-silence (< -50 dBFS, 1.40s)"
    }
  ]
}
```

## Works with TakeSift & CueFold

Part of a small set of offline creator tools:

- **[TakeSift](https://github.com/Udaycreate/takesift)** — match scripts to repeated takes across multiple recordings.
- **[CueFold](https://github.com/Udaycreate/cuefold)** — retime review notes and subtitles after cuts (directly consumes `mixlog --format cuefold`).
- **MixLog** — inspect mixed-audio levels, loudness, clipping, and near-silence spans with SHA-256 provenance.

## Honest limitations

- **Mixed audio only:** Measurements reflect the mixed stream; MixLog cannot separate speech, background music, sound effects, or ambience.
- **Technical thresholds, not taste:** A loud spike may be narration or any other sound, and a `-50 dBFS` near-silence span is a technical rule — not a listener judgment.
- **Read-only:** MixLog never modifies, normalizes, or re-encodes your source files.
- **Downmixed PCM profile:** Per-window RMS, peak, and clipping counts are measured on a declared mono `s16le` decode (`16 kHz` default). True peak and integrated LUFS come from FFmpeg's `ebur128=peak=true` filter on the original stream layout.

## Testing

The test suite generates its own small synthetic FFmpeg fixtures in a temporary directory and checks silence detection, clipping warnings, pure-silence `ebur128` handling, missing-audio errors, MP4 probing, CLI flags, and CueFold `cuefold/1` compatibility:

```sh
python -m unittest discover -s tests -v
```

## License

MIT — see [LICENSE](LICENSE). Built by Uday Pratap Singh.
