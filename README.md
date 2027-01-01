# MixLog

Fast, model-free mixed-audio measurement and **batch render QC CLI** powered by **FFmpeg** and **FFprobe** — with zero Python dependencies.

MixLog inspects single recordings or whole folders of renders (read-only), records SHA-256 digests, profiles RMS/peak levels, detects clipping and near-silence spans, measures EBU R128 loudness (`LUFS` / `LRA` / `dBTP`), and exports findings as **JSON**, **CSV**, **Markdown comparison tables**, **SRT**, **WebVTT**, **Audacity labels**, **[CueFold](https://github.com/Udaycreate/cuefold) `cuefold/1` JSON**, **LosslessCut/CueFold keep-list CSV**, or **two-pass FFmpeg `loudnorm` plans**.

## Why MixLog exists

Heavy audio ML models are slow and brittle when all you actually want before editing or uploading a video is trustworthy technical evidence: *Is it too quiet? Did it clip? Where is dead air? How do these five renders compare? Did the file hash change?*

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
mixlog renders/ -r --format md --check
```

## Single-file workflows

```sh
# Full JSON report (schema: mixlog/1) with SHA-256, loudness, and 100 ms windows
mixlog render.mp4

# Compact summary JSON without per-window array
mixlog render.mp4 --no-windows

# Per-window RMS / peak / clipping table as CSV
mixlog render.mp4 --format csv > levels.csv

# Export near-silence & clipping markers for Audacity, VLC/editors, or CueFold
mixlog render.mp4 --format labels > markers.txt
mixlog render.mp4 --format srt > qc-markers.srt
mixlog render.mp4 --format vtt > qc-markers.vtt
mixlog render.mp4 --format cuefold > audio-markers.json

# Pipe directly into CueFold v0.3.1 to export Resolve marker EDL
node ../cuefold/cli.js audio-markers.json --format edl --fps 30 > markers.edl

# Export non-silence kept segments as LosslessCut / CueFold CSV (default pad 0.10 s, min keep 0.25 s)
mixlog render.mp4 --format keeplist --keep-pad 0.10 --min-keep 0.25 > keep.csv
node ../cuefold/cli.js captions.srt --keep keep.csv --format vtt > synced.vtt

# Measure FFmpeg loudnorm pass 1 and print a safe copy-paste pass-2 command (never modifies original)
mixlog render.mp4 --format loudnorm --target-lufs -16 --max-true-peak -1.0 --target-lra 11
mixlog render.mp4 --loudnorm-plan --format json > report_with_loudnorm.json
```

## What's new in v0.3.0

- **Non-silence keep-list CSV (`--format keeplist`):** Inverts detected near-silence spans into padded kept segments (`start,end,name` CSV) with `--keep-pad` (default `0.10 s`) and `--min-keep` (default `0.25 s`), ready to load directly into **LosslessCut** or **CueFold `--keep`**.
- **Two-pass FFmpeg `loudnorm` planning (`--format loudnorm` / `--loudnorm-plan`):** Runs FFmpeg's real `loudnorm=print_format=json` pass 1, returns structured measurements (`input_i`, `input_tp`, `input_lra`, `input_thresh`, `target_offset`, `normalization_type`), and emits a safe `-n` copy-paste pass-2 command (writing `<stem>_normalized<ext>`, keeping `-c:v copy` for video, setting explicit `-ar` to avoid 192 kHz resampling, and flagging `dynamic` mode or silent inputs honestly).

## Batch folder & comparison workflows (v0.2.0)

Pass multiple files or a directory (`-r` / `--recursive` for subfolders) to compare renders or raw takes side-by-side. Directory scans filter standard audio/video extensions (`.mp4`, `.mkv`, `.mov`, `.m4v`, `.webm`, `.avi`, `.wav`, `.mp3`, `.m4a`, `.flac`, `.aac`, `.ogg`, `.opus`) and isolate per-file errors (such as video-only B-roll clips) without aborting the batch.

```sh
# Side-by-side Markdown comparison table
mixlog renders/ -r --format md --check --target-lufs -14 --max-true-peak -1.0

# One-row-per-file summary CSV for spreadsheets or automation
mixlog take_a.wav take_b.wav take_c.wav --format csv > batch_qc.csv

# Machine-readable batch JSON (schema: mixlog/batch-1)
mixlog renders/ --no-windows --format json > batch_qc.json
```

Exit codes: `0` clean, `1` input/FFmpeg/per-file analysis error (or single-file-only format requested for a batch), `2` QC warning(s) triggered under `--check`.

## Example outputs

Single-file `--format md`:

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
```

Batch `--format md`:

```markdown
# MixLog Batch Audio QC

- **Files:** `3` total (`0` OK · `2` WARN · `1` ERROR)
- **Total Duration:** `4.5 s`
- **Total Clipping Samples:** `4560`
- **Total Near-Silence:** `1.5 s`

| File | Status | Dur (s) | LUFS | LRA | True Peak | Median RMS | Clip | Silence (s) |
| --- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| a_take.wav | WARN | 3.50 | -37.4 | 0.0 | -33.0 | -36.0 | 0 | 1.50 |
| b_clip.wav | WARN | 1.00 | -2.2 | 0.0 | 0.0 | -1.5 | 4560 | 0.00 |
| video_only.mp4 | ERROR | — | — | — | — | — | — | — |

## Details
- **a_take.wav** (`WARN`): Integrated loudness -37.4 LUFS is outside -22.0 to -14.0 LUFS.
- **b_clip.wav** (`WARN`): Integrated loudness -2.2 LUFS is outside -22.0 to -14.0 LUFS.
- **b_clip.wav** (`WARN`): True peak 0.0 dBTP exceeds -1.0 dBTP limit.
- **b_clip.wav** (`WARN`): Detected 4560 sample(s) at or near full scale across 1 event(s).
- **video_only.mp4** (`ERROR`): No audio streams found in video_only.mp4.
```

## Works with TakeSift & CueFold

Part of a small set of offline creator tools:

- **[TakeSift](https://github.com/Udaycreate/takesift)** — match scripts to repeated takes across multiple recordings.
- **[CueFold](https://github.com/Udaycreate/cuefold)** — retime review notes and subtitles after cuts (directly consumes `mixlog --format cuefold`, `srt`, `vtt`, and `keeplist` CSV).
- **MixLog** — inspect mixed-audio levels, loudness, clipping, and near-silence spans across single files or folders with SHA-256 provenance.

## Honest limitations

- **Mixed audio only:** Measurements reflect the mixed stream; MixLog cannot separate speech, background music, sound effects, or ambience.
- **Technical thresholds, not taste:** A loud spike may be narration or any other sound, and a `-50 dBFS` near-silence span is a technical rule — not a listener judgment.
- **Read-only:** MixLog never modifies, normalizes, or re-encodes your source files.
- **Downmixed PCM profile:** Per-window RMS, peak, and clipping counts are measured on a declared mono `s16le` decode (`16 kHz` default). True peak and integrated LUFS come from FFmpeg's `ebur128=peak=true` filter on the original stream layout.
- **Single-file formats:** `--format labels`, `cuefold`, `srt`, `vtt`, `keeplist`, and `loudnorm` apply to single-file inputs; batch scans support `json`, `csv`, and `md`.
- **Keep-list cuts are audio-level only:** `--format keeplist` splits strictly on mixed-audio RMS thresholds — review padded joins before exporting final cuts, especially for music, breaths, or quiet speech.
- **Loudnorm command is advisory:** MixLog never executes the pass-2 command or modifies your original file; the suggested command writes to `<stem>_normalized<ext>` using `-n` (no overwrite). When a source has multiple audio streams, it maps only the selected `-map 0:a:<index>` stream.

## Testing

The test suite generates its own small synthetic FFmpeg fixtures in a temporary directory and checks silence/clipping detection, pure-silence `ebur128` handling, non-silence keep-list CSV inversion/padding/CueFold round-trip, real end-to-end two-pass `loudnorm` execution, recursive batch scanning, per-file error isolation, CSV/Markdown/JSON comparison tables, SRT/WebVTT exports, CLI exit codes, and CueFold v0.3.1 compatibility:

```sh
python -m unittest discover -s tests -v
```

## License

MIT — see [LICENSE](LICENSE). Built by Uday Pratap Singh.
