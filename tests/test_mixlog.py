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
    VERSION,
    analyze,
    format_csv,
    format_cuefold,
    format_labels,
    format_markdown,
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

        # Cross-tool verification against CueFold v0.3.0 if present next to repo
        cuefold_js = Path(__file__).resolve().parents[2] / "2026-12-25" / "cuefold-v030" / "cuefold.js"
        if cuefold_js.is_file() and shutil.which("node"):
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
                    cf_proc.stdout,
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(check.returncode, 0, check.stderr)


if __name__ == "__main__":
    unittest.main()
