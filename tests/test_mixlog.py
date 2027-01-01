"""Unit and synthetic FFmpeg integration tests for MixLog."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from mixlog import (
    BATCH_SCHEMA,
    VERSION,
    analyze,
    analyze_batch,
    build_keep_segments,
    format_batch_csv,
    format_batch_markdown,
    format_csv,
    format_cuefold,
    format_keeplist,
    format_labels,
    format_loudnorm_plan,
    format_markdown,
    format_srt,
    format_vtt,
    iter_media_files,
)


def _ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def _run_ffmpeg(*args: str) -> None:
    proc = subprocess.run(["ffmpeg", "-y", "-v", "error", *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg fixture failed: {proc.stderr}")


@unittest.skipUnless(_ffmpeg_available(), "ffmpeg/ffprobe required for integration tests")
class MixLogIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="mixlog-test-")
        cls.root = Path(cls.tmp.name)

        # 1. Clean tone (1s) + silence (1.5s) + tone (1s) at comfortable -18 dBFS amplitude
        cls.silence_wav = cls.root / "tone_silence_tone.wav"
        _run_ffmpeg(
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1",
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono:d=1.5",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1",
            "-filter_complex", "[0:a]volume=0.18[a0];[2:a]volume=0.18[a2];[a0][1:a][a2]concat=n=3:v=0:a=1[out]",
            "-map", "[out]", "-c:a", "pcm_s16le", str(cls.silence_wav),
        )

        # 2. Hot clipping wave (amplified sine wave clipped to full scale in PCM)
        cls.clip_wav = cls.root / "clipped.wav"
        _run_ffmpeg(
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1",
            "-af", "volume=12", "-c:a", "pcm_s16le", str(cls.clip_wav),
        )

        # 3. Pure silence file (tests -inf EBU R128 handling)
        cls.pure_silence = cls.root / "silent.wav"
        _run_ffmpeg(
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono:d=1.2",
            "-c:a", "pcm_s16le", str(cls.pure_silence),
        )

        # 4. Video-only MP4 (no audio stream)
        cls.video_only = cls.root / "video_only.mp4"
        _run_ffmpeg(
            "-f", "lavfi", "-i", "color=c=black:s=160x120:r=24:d=0.5",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(cls.video_only),
        )

        # 5. MP4 with audio (container probing + SHA-256 provenance)
        cls.av_mp4 = cls.root / "sample_av.mp4"
        _run_ffmpeg(
            "-f", "lavfi", "-i", "color=c=blue:s=160x120:r=24:d=2",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
            "-af", "volume=0.2",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k",
            str(cls.av_mp4),
        )

        # 6. Nested directory layout for batch & recursive scanning
        cls.batch_dir = cls.root / "batch"
        cls.nested_dir = cls.batch_dir / "nested"
        cls.nested_dir.mkdir(parents=True)
        shutil.copy2(cls.silence_wav, cls.batch_dir / "a_take.wav")
        shutil.copy2(cls.clip_wav, cls.nested_dir / "b_clip.wav")
        (cls.batch_dir / "notes.txt").write_text("ignore me", encoding="utf-8")

        # 7. Clean directory containing only non-clipping, near-target-loudness tones
        cls.clean_dir = cls.root / "clean_batch"
        cls.clean_dir.mkdir()
        for name, freq in [("t1.wav", 440), ("t2.wav", 523)]:
            _run_ffmpeg(
                "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:duration=1",
                "-af", "volume=1.5", "-c:a", "pcm_s16le", str(cls.clean_dir / name),
            )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def test_detects_silence_and_exports_all_formats(self) -> None:
        report = analyze(self.silence_wav, min_silence_s=0.5, silence_db=-50.0)
        self.assertEqual(report["schema"], "mixlog/1")
        self.assertEqual(len(report["source"]["sha256"]), 64)
        self.assertEqual(report["profile"]["clipping_samples_total"], 0)
        silences = report["profile"]["near_silence_spans"]
        self.assertEqual(len(silences), 1)
        self.assertAlmostEqual(silences[0]["start_s"], 1.0, delta=0.15)
        self.assertAlmostEqual(silences[0]["end_s"], 2.5, delta=0.15)
        self.assertIsNotNone(report["loudness"]["integrated_lufs"])

        csv_text = format_csv(report)
        self.assertTrue(csv_text.startswith("start_s,end_s,rms_dbfs,peak_dbfs,clipping_samples\n"))

        labels = format_labels(report)
        self.assertIn("Near-silence", labels)
        self.assertEqual(len(labels.strip().splitlines()), 1)

        cuefold_obj = json.loads(format_cuefold(report))
        self.assertEqual(cuefold_obj["format"], "cuefold/1")
        self.assertEqual(len(cuefold_obj["notes"]), 1)
        self.assertIsInstance(cuefold_obj["notes"][0]["start"], int)
        self.assertIsInstance(cuefold_obj["notes"][0]["end"], int)

        md = format_markdown(report)
        self.assertIn("## Near-Silence Spans", md)
        self.assertIn("## Limitations", md)

    def test_detects_clipping_and_cli_check_exit_code_2(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "mixlog", str(self.clip_wav), "--check", "--format", "json"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 2, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertGreater(data["profile"]["clipping_samples_total"], 0)
        self.assertTrue(any(f["kind"] == "clipping" for f in data["findings"]))
        self.assertIn("QC WARN:", proc.stderr)

    def test_pure_silence_handles_non_finite_loudness(self) -> None:
        report = analyze(self.pure_silence)
        self.assertEqual(len(report["profile"]["near_silence_spans"]), 1)
        self.assertIn("loudness", report)
        # Non-finite values normalize safely to None (strict JSON compatible)
        json.dumps(report, allow_nan=False)

    def test_video_without_audio_errors_cleanly(self) -> None:
        with self.assertRaisesRegex(ValueError, "No audio streams"):
            analyze(self.video_only)

    def test_mp4_container_and_no_windows_flag(self) -> None:
        report = analyze(self.av_mp4, include_windows=False, include_loudness=False)
        self.assertNotIn("windows", report["profile"])
        self.assertIsNone(report["loudness"])
        self.assertEqual(report["source"]["codec_name"], "aac")
        with self.assertRaisesRegex(ValueError, "requires per-window"):
            format_csv(report)

    def test_cli_version_and_cuefold_roundtrip(self) -> None:
        ver = subprocess.run(
            [sys.executable, "-m", "mixlog", "--version"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(ver.returncode, 0)
        self.assertIn(VERSION, ver.stdout)

        cf_proc = subprocess.run(
            [sys.executable, "-m", "mixlog", str(self.silence_wav), "--format", "cuefold"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(cf_proc.returncode, 0, cf_proc.stderr)
        parsed = json.loads(cf_proc.stdout)
        self.assertEqual(parsed["format"], "cuefold/1")
        self.assertGreaterEqual(len(parsed["notes"]), 1)

        # Cross-tool verification against CueFold v0.3.1 if present next to repo
        cuefold_js = Path(__file__).resolve().parents[2] / "2026-12-27" / "cuefold" / "cuefold.js"
        if cuefold_js.is_file() and shutil.which("node"):
            for fmt in ("cuefold", "srt", "vtt"):
                out = subprocess.run(
                    [sys.executable, "-m", "mixlog", str(self.silence_wav), "--format", fmt],
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout
                check = subprocess.run(
                    [
                        "node",
                        "-e",
                        (
                            "const C=require(process.argv[1]); "
                            "const notes=C.parse(process.argv[2]); "
                            "if(!notes.length) process.exit(1);"
                        ),
                        str(cuefold_js),
                        out,
                    ],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(check.returncode, 0, f"{fmt}: {check.stderr}")

    def test_srt_and_vtt_marker_exports_and_empty_clean_output(self) -> None:
        report = analyze(self.silence_wav, min_silence_s=0.5, silence_db=-50.0)
        srt_text = format_srt(report)
        self.assertIn("00:00:01,000 --> 00:00:02,500", srt_text)
        self.assertIn("Near-silence", srt_text)

        vtt_text = format_vtt(report)
        self.assertTrue(vtt_text.startswith("WEBVTT\n\n"))
        self.assertIn("00:00:01.000 --> 00:00:02.500", vtt_text)

        clean_report = analyze(self.clean_dir / "t1.wav")
        self.assertEqual(format_srt(clean_report), "")
        self.assertEqual(format_vtt(clean_report), "WEBVTT\n")

    def test_iter_media_files_filters_extensions_and_deduplicates(self) -> None:
        non_rec = iter_media_files([self.batch_dir, self.batch_dir / "a_take.wav"], recursive=False)
        self.assertEqual([p.name for p in non_rec], ["a_take.wav"])

        rec = iter_media_files([self.batch_dir], recursive=True)
        self.assertEqual([p.name for p in rec], ["a_take.wav", "b_clip.wav"])

        with self.assertRaisesRegex(ValueError, "No matching audio/video"):
            empty_dir = self.root / "empty_dir"
            empty_dir.mkdir()
            iter_media_files([empty_dir])

    def test_analyze_batch_resilience_and_comparison_outputs(self) -> None:
        # Mix valid, clipping, and video-only error in one batch
        batch = analyze_batch(
            [self.silence_wav, self.clip_wav, self.video_only],
            include_windows=False,
        )
        self.assertEqual(batch["schema"], BATCH_SCHEMA)
        self.assertEqual(batch["summary"]["total_files"], 3)
        self.assertEqual(batch["summary"]["error_files"], 1)
        self.assertGreaterEqual(batch["summary"]["warn_files"], 1)
        self.assertGreater(batch["summary"]["total_clipping_samples"], 0)

        csv_out = format_batch_csv(batch)
        rows = csv_out.strip().splitlines()
        self.assertEqual(len(rows), 4)  # header + 3 files
        self.assertTrue(rows[0].startswith("file,status,duration_s,integrated_lufs"))
        self.assertIn("error", csv_out)

        md_out = format_batch_markdown(batch)
        self.assertIn("# MixLog Batch Audio QC", md_out)
        self.assertIn("| File | Status | Dur (s) |", md_out)
        self.assertIn("No audio streams", md_out)

    def test_cli_batch_modes_exit_codes_and_format_guards(self) -> None:
        # Recursive batch with clipping warning exits 2 under --check and prints Markdown table
        warn_proc = subprocess.run(
            [
                sys.executable, "-m", "mixlog",
                str(self.batch_dir), "-r", "--format", "md", "--check",
                "--target-lufs", "-18", "--lufs-tolerance", "10",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(warn_proc.returncode, 2, warn_proc.stderr)
        self.assertIn("a_take.wav", warn_proc.stdout)
        self.assertIn("b_clip.wav", warn_proc.stdout)
        self.assertIn("QC WARN:", warn_proc.stderr)

        # Clean batch under generous loudness tolerance exits 0 and emits batch CSV
        clean_proc = subprocess.run(
            [
                sys.executable, "-m", "mixlog",
                str(self.clean_dir), "--format", "csv", "--check",
                "--target-lufs", "-16", "--lufs-tolerance", "10",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(clean_proc.returncode, 0, clean_proc.stderr)
        self.assertEqual(len(clean_proc.stdout.strip().splitlines()), 3)

        # Batch with a video-only file still prints JSON report and exits 1
        err_proc = subprocess.run(
            [sys.executable, "-m", "mixlog", str(self.av_mp4), str(self.video_only), "--format", "json"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(err_proc.returncode, 1)
        data = json.loads(err_proc.stdout)
        self.assertEqual(data["summary"]["error_files"], 1)

        # Single-file-only format rejected cleanly in batch mode
        guard_proc = subprocess.run(
            [sys.executable, "-m", "mixlog", str(self.clean_dir), "--format", "srt"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(guard_proc.returncode, 1)
        self.assertIn("requires a single file", guard_proc.stderr)

        for single_fmt in ("keeplist", "loudnorm"):
            gp = subprocess.run(
                [sys.executable, "-m", "mixlog", str(self.clean_dir), "--format", single_fmt],
                capture_output=True,
                text=True,
            )
            self.assertEqual(gp.returncode, 1)
            self.assertIn("requires a single file", gp.stderr)

    def test_build_keep_segments_padding_merge_and_min_keep(self) -> None:
        # Adjacent silence spans merge, padding clamps to [0, duration], tiny blip dropped
        spans = [
            {"start_s": 1.0, "end_s": 2.0},
            {"start_s": 2.05, "end_s": 2.1},  # tiny 0.05s blip -> dropped with pad=0 & min_keep=0.25
            {"start_s": 2.1, "end_s": 3.5},
        ]
        segs = build_keep_segments(5.0, spans, pad_s=0.0, min_keep_s=0.25)
        self.assertEqual(len(segs), 2)
        self.assertEqual((segs[0]["start_s"], segs[0]["end_s"]), (0.0, 1.0))
        self.assertEqual((segs[1]["start_s"], segs[1]["end_s"]), (3.5, 5.0))

        # Large padding merges overlapping kept segments cleanly
        merged = build_keep_segments(4.0, [{"start_s": 1.5, "end_s": 2.0}], pad_s=0.4, min_keep_s=0.2)
        self.assertEqual(len(merged), 1)
        self.assertEqual((merged[0]["start_s"], merged[0]["end_s"]), (0.0, 4.0))

        # Full-duration silence yields empty keep list
        self.assertEqual(build_keep_segments(2.0, [{"start_s": 0.0, "end_s": 2.0}], pad_s=0.1), [])

    def test_keeplist_csv_export_and_cuefold_keep_roundtrip(self) -> None:
        proc = subprocess.run(
            [
                sys.executable, "-m", "mixlog",
                str(self.silence_wav), "--format", "keeplist", "--keep-pad", "0.05", "--min-keep", "0.25",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rows = proc.stdout.strip().splitlines()
        self.assertEqual(rows[0], "start,end,name")
        self.assertEqual(len(rows), 3)  # header + 2 kept segments around the 1.5s silence

        # Pure silence yields header only
        silent_report = analyze(self.pure_silence)
        self.assertEqual(format_keeplist(silent_report).strip(), "start,end,name")

        # Cross-tool verification against real CueFold parseKeepList & cli.js --keep
        cuefold_dir = Path(__file__).resolve().parents[2] / "2026-12-27" / "cuefold"
        cuefold_cli = cuefold_dir / "cli.js"
        cuefold_js = cuefold_dir / "cuefold.js"
        if cuefold_cli.is_file() and cuefold_js.is_file() and shutil.which("node"):
            keep_file = self.root / "mixlog_keep.csv"
            keep_file.write_text(proc.stdout, encoding="utf-8")
            srt_file = self.root / "sample.srt"
            srt_file.write_text(
                "1\n00:00:00,100 --> 00:00:00,900\nFirst line\n\n"
                "2\n00:00:01,200 --> 00:00:02,000\nSilent gap cue\n\n"
                "3\n00:00:02,600 --> 00:00:03,400\nSecond line\n",
                encoding="utf-8",
            )
            cf_out = subprocess.run(
                ["node", str(cuefold_cli), str(srt_file), "--keep", str(keep_file), "--format", "vtt"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(cf_out.returncode, 0, cf_out.stderr)
            self.assertIn("First line", cf_out.stdout)
            self.assertNotIn("Silent gap cue", cf_out.stdout)
            self.assertIn("Second line", cf_out.stdout)

    def test_loudnorm_plan_executes_real_pass2_and_handles_silence(self) -> None:
        # 1. Measure quiet MP4 and verify the generated command actually hits target loudness
        proc = subprocess.run(
            [
                sys.executable, "-m", "mixlog",
                str(self.av_mp4), "--loudnorm-plan", "--target-lufs", "-16", "--max-true-peak", "-1.0",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        plan = data["loudnorm_plan"]
        self.assertTrue(plan["available"])
        self.assertEqual(plan["output_file"], "sample_av_normalized.mp4")
        self.assertIn("-ar", plan["command_args"])
        self.assertIn("48000", plan["command_args"])
        self.assertIn("-c:v", plan["command_args"])
        self.assertIn("copy", plan["command_args"])
        self.assertNotIn(str(self.root), plan["command"])  # no local dir paths leaked

        # Actually execute the generated pass-2 command inside the temp directory
        work_dir = self.root / "ln_exec"
        work_dir.mkdir()
        shutil.copy2(self.av_mp4, work_dir / self.av_mp4.name)
        exec_proc = subprocess.run(plan["command_args"], cwd=work_dir, capture_output=True, text=True)
        self.assertEqual(exec_proc.returncode, 0, exec_proc.stderr)
        norm_file = work_dir / plan["output_file"]
        self.assertTrue(norm_file.is_file())
        after = analyze(norm_file, target_lufs=-16.0, lufs_tolerance=1.5, max_true_peak=-1.0)
        self.assertAlmostEqual(after["loudness"]["integrated_lufs"], -16.0, delta=1.5)
        self.assertLessEqual(after["loudness"]["true_peak_dbtp"], -1.0)
        self.assertEqual(after["source"]["sample_rate_hz"], 48000)

        # 2. Markdown standalone format renders copy-paste shell block
        md_proc = subprocess.run(
            [sys.executable, "-m", "mixlog", str(self.av_mp4), "--format", "loudnorm"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(md_proc.returncode, 0, md_proc.stderr)
        self.assertIn("# MixLog Loudnorm Plan", md_proc.stdout)
        self.assertIn("loudnorm=I=-16", md_proc.stdout)

        # 3. Markdown report embeds loudnorm section when --loudnorm-plan is passed
        md_rep = format_markdown(data)
        self.assertIn("## Two-Pass Loudnorm Plan", md_rep)
        self.assertIn("## Limitations", md_rep)

        # 4. Pure silence reports available=False cleanly without NaN/Inf
        silent_proc = subprocess.run(
            [sys.executable, "-m", "mixlog", str(self.pure_silence), "--loudnorm-plan"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(silent_proc.returncode, 0, silent_proc.stderr)
        silent_data = json.loads(silent_proc.stdout)
        self.assertFalse(silent_data["loudnorm_plan"]["available"])
        json.dumps(silent_data, allow_nan=False)

        silent_md = subprocess.run(
            [sys.executable, "-m", "mixlog", str(self.pure_silence), "--format", "loudnorm"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(silent_md.returncode, 0)
        self.assertIn("Unavailable", silent_md.stdout)
        self.assertIn("silent or non-finite", silent_md.stderr)

        # 5. Missing loudnorm_plan raises clear error in formatter
        with self.assertRaisesRegex(ValueError, "loudnorm_plan"):
            format_loudnorm_plan(analyze(self.av_mp4, include_loudnorm_plan=False))


if __name__ == "__main__":
    unittest.main()
