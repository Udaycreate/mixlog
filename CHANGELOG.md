# Changelog

All notable changes to MixLog are documented here.

## [0.3.0] — 2027-01-01

### Added
- **Non-silence keep-list CSV export (`build_keep_segments`, `format_keeplist`, `--format keeplist`):** Inverts merged near-silence spans into LosslessCut / CueFold-compatible `start,end,name` CSV rows with configurable `--keep-pad` (default `0.10 s`) and `--min-keep` (default `0.25 s`), clamped to media duration and merging overlapping padded ranges.
- **Two-pass FFmpeg `loudnorm` measurement & command generator (`measure_loudnorm_plan`, `format_loudnorm_plan`, `--format loudnorm`, `--loudnorm-plan`, `--target-lra`):** Runs FFmpeg's real `loudnorm=print_format=json` pass 1, handles silent/non-finite audio cleanly (`available: false`, strict JSON with no `NaN`/`Infinity`), detects `dynamic` mode honestly, preserves source sample rate via explicit `-ar` (avoiding FFmpeg's 192 kHz default), copies video streams (`-c:v copy`) when video is present, picks container-appropriate audio codecs, and emits a safe `-n` pass-2 command writing to `<stem>_normalized<ext>` without leaking full local directory paths.
- Added additive `has_video` field on `source` in `mixlog/1` reports.
- Added 3 synthetic integration tests covering keep-list segment math, real CueFold `cli.js --keep` round-trip, real pass-2 FFmpeg `loudnorm` execution verifying target `-16 LUFS` & `<= -1.0 dBTP`, silent input handling, and batch format guards (13 tests total).

### Preserved
- Full backward compatibility with `v0.1.0` and `v0.2.0` CLI flags, `mixlog/1` JSON (the `loudnorm_plan` object is attached only when requested via `--loudnorm-plan` or `--format loudnorm`), `mixlog/batch-1` JSON, CSV, Markdown, Audacity labels, SRT, WebVTT, and CueFold `cuefold/1` JSON.

## [0.2.0] — 2026-12-29

### Added
- **Batch folder & multi-file QC (`analyze_batch`, `iter_media_files`):** Pass multiple files or directories (with `-r` / `--recursive`) to scan renders or raw takes together. Deduplicates paths, filters known audio/video extensions inside directories, and isolates per-file errors (e.g., video-only clips) without aborting the batch.
- **Batch comparison outputs:** Added `mixlog/batch-1` JSON schema, side-by-side Markdown comparison table (`--format md`), and one-row-per-file summary CSV (`--format csv`).
- **Subtitle QC marker exports (`--format srt` and `--format vtt`):** Export near-silence spans and clipping events as SRT or WebVTT sidecar tracks (verified directly against CueFold v0.3.1's `cuefold.js` parser).
- Expanded synthetic FFmpeg integration tests from 6 to 10 tests covering recursive batching, error resilience, batch CSV/MD/JSON, subtitle exports, empty clean output, format guards, and exit codes (`0`/`1`/`2`).

### Preserved
- Full backward compatibility with `v0.1.0` single-file CLI flags, `mixlog/1` JSON, per-window single-file CSV, Audacity labels, and CueFold `cuefold/1` JSON.

## [0.1.0] — 2026-12-26

### Added
- Zero-dependency Python 3.10+ CLI and library wrapping FFprobe/FFmpeg (`mixlog`, `python -m mixlog`).
- SHA-256 streaming source provenance and stream metadata probing (`probe_media`).
- Fixed-window mono PCM profiling (`100 ms` default, configurable `20–1000 ms`): RMS min/p10/median/p90, max peak dBFS, clipping sample counts, merged clipping events, and merged near-silence spans.
- EBU R128 integrated loudness (`LUFS`), loudness range (`LRA`), and true peak (`dBTP`) pass via FFmpeg `ebur128`, with safe `None` normalization for pure silence.
- Output formatters: `json` (`mixlog/1`), `csv`, `md` (Markdown QC summary), `labels` (Audacity tab-separated labels), and `cuefold` (`cuefold/1` JSON).
- Configurable `--check` thresholds (`--target-lufs`, `--lufs-tolerance`, `--max-true-peak`, `--silence-db`, `--min-silence`) exiting `2` on warnings.
- Synthetic FFmpeg integration test suite (`tests/test_mixlog.py`) and GitHub Actions CI workflow (`.github/workflows/test.yml`).
