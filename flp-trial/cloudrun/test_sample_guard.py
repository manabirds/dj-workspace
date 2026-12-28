"""Tests for FLP sample extraction, missing-sample remediation, and safe render skip."""
from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "flp-builder" / "scripts"))
sys.path.insert(0, str(ROOT / "flp-trial" / "cloudrun"))

from build_flp import (  # noqa: E402
    EID_CHANNEL_NAME,
    EID_LOOP_ACTIVE,
    EID_SAMPLE_PATH,
    build_flp_from_template,
    parse_flp_events,
    serialize_flp_events,
)
from sample_guard import (  # noqa: E402
    VERIFIED_FACTORY_KICK_VAR,
    audit_and_remediate_flp_file,
    check_flp_song_mode_and_length,
    check_sample_reference,
    extract_flp_sample_references,
    load_samples_manifest,
    safe_render_flp,
)
from validator import validate_flp  # noqa: E402


def _set_loop_active(flp_bytes: bytes, value: int) -> bytes:
    header_14, _, events = parse_flp_events(flp_bytes)
    out = [(eid, bytes([value]) if eid == EID_LOOP_ACTIVE else val) for eid, val in events]
    if not any(eid == EID_LOOP_ACTIVE for eid, _ in out):
        out.insert(0, (EID_LOOP_ACTIVE, bytes([value])))
    return serialize_flp_events(header_14, out)


def _make_flp_with_sample(flp_bytes: bytes, target_channel: str, new_sample_path: str) -> bytes:
    header_14, _, events = parse_flp_events(flp_bytes)
    out = []
    cur_ch = ""
    replaced = False
    for eid, val in events:
        if eid == EID_CHANNEL_NAME:
            cur_ch = val.decode("utf-16-le", errors="ignore").rstrip("\x00")
            out.append((eid, val))
        elif eid == EID_SAMPLE_PATH and cur_ch == target_channel:
            out.append((EID_SAMPLE_PATH, (new_sample_path + "\x00").encode("utf-16-le")))
            replaced = True
        else:
            out.append((eid, val))
    if not replaced:
        raise AssertionError(f"Could not find EID_SAMPLE_PATH for channel {target_channel!r}")
    return serialize_flp_events(header_14, out)


class SampleGuardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.manifest = load_samples_manifest()
        cls.sample_flp = (
            ROOT
            / "tmp"
            / "batch_final_20261225_0627"
            / "aurora_ascent_cr_20261225_0627_t01.flp"
        )
        if not cls.sample_flp.is_file():
            raise unittest.SkipTest(f"Sample FLP not found: {cls.sample_flp}")
        cls.song_flp_bytes = _set_loop_active(cls.sample_flp.read_bytes(), 1)

    def test_real_flp_kick_sample_is_extracted_and_verified(self) -> None:
        refs = extract_flp_sample_references(self.song_flp_bytes)
        kick_refs = [r for r in refs if "Kick" in r["channel_name"] or "Kick" in r["raw_path"]]
        self.assertGreaterEqual(len(kick_refs), 1)
        with tempfile.TemporaryDirectory() as tmpdir:
            flp_path = pathlib.Path(tmpdir) / "song.flp"
            flp_path.write_bytes(self.song_flp_bytes)
            val = validate_flp(flp_path, samples_manifest=self.manifest, check_playlist_tracks=False)
            self.assertTrue(val["valid"], msg=val["errors"])
            self.assertTrue(val["stats"]["song_mode"])
            self.assertEqual(val["stats"]["samples_missing"], 0)
            self.assertTrue(val["stats"]["sample_check_pass"])

    def test_missing_kick_sample_is_detected_and_replaced(self) -> None:
        missing_path = r"C:\nonexistent\missing_kick_999.wav"
        broken_bytes = _make_flp_with_sample(
            self.song_flp_bytes, "DSP Kick 138 (Sub-Punch)", missing_path
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            td = pathlib.Path(tmpdir)
            flp_path = td / "broken_kick.flp"
            log_path = td / "audit.jsonl"
            flp_path.write_bytes(broken_bytes)

            pre_val = validate_flp(flp_path, samples_manifest=self.manifest)
            self.assertFalse(pre_val["valid"])
            self.assertEqual(pre_val["stats"]["samples_missing"], 1)

            audit = audit_and_remediate_flp_file(
                flp_path,
                samples_manifest=self.manifest,
                replace_missing=True,
                log_path=log_path,
            )
            self.assertEqual(audit["status"], "REPLACED")
            self.assertEqual(audit["replaced_count"], 1)
            self.assertEqual(audit["replacements"][0]["original"], missing_path)
            self.assertEqual(audit["replacements"][0]["replacement"], VERIFIED_FACTORY_KICK_VAR)

            post_val = validate_flp(flp_path, samples_manifest=self.manifest, check_playlist_tracks=False)
            self.assertTrue(post_val["valid"], msg=post_val["errors"])
            self.assertEqual(post_val["stats"]["samples_missing"], 0)
            self.assertTrue(log_path.is_file())
            log_entry = json.loads(log_path.read_text(encoding="utf-8").strip().splitlines()[-1])
            self.assertEqual(log_entry["status"], "REPLACED")

    def test_unresolvable_missing_sample_skips_render_and_logs(self) -> None:
        # Replace kick path with a non-kick missing path AND disable replacement
        missing_path = r"C:\nonexistent\missing_vocal_xyz.wav"
        broken_bytes = _make_flp_with_sample(
            self.song_flp_bytes, "DSP Kick 138 (Sub-Punch)", missing_path
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            td = pathlib.Path(tmpdir)
            flp_path = td / "broken_vocal.flp"
            log_path = td / "render_audit.jsonl"
            fake_fl = td / "FL64.exe"
            fake_fl.write_bytes(b"")
            flp_path.write_bytes(broken_bytes)

            with mock.patch("sample_guard.subprocess.run") as mock_run:
                res = safe_render_flp(
                    flp_path,
                    fake_fl,
                    samples_manifest=self.manifest,
                    replace_missing=False,
                    timeout_sec=30,
                    log_path=log_path,
                )
            mock_run.assert_not_called()
            self.assertFalse(res["rendered"])
            self.assertEqual(res["status"], "SKIPPED_MISSING_SAMPLE")
            log_text = log_path.read_text(encoding="utf-8")
            self.assertIn("SKIPPED", log_text)
            self.assertIn("missing_vocal_xyz.wav", log_text)

    def test_render_timeout_does_not_hang(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            td = pathlib.Path(tmpdir)
            flp_path = td / "valid.flp"
            log_path = td / "timeout_audit.jsonl"
            fake_fl = td / "FL64.exe"
            fake_fl.write_bytes(b"")
            flp_path.write_bytes(self.song_flp_bytes)

            import subprocess as sp

            with mock.patch("sample_guard._is_fl64_running", return_value=False), mock.patch(
                "sample_guard.subprocess.run",
                side_effect=sp.TimeoutExpired(cmd="FL64.exe", timeout=5),
            ):
                res = safe_render_flp(
                    flp_path,
                    fake_fl,
                    samples_manifest=self.manifest,
                    replace_missing=True,
                    timeout_sec=5,
                    log_path=log_path,
                )
            self.assertFalse(res["rendered"])
            self.assertEqual(res["status"], "RENDER_TIMEOUT")
            self.assertIn("RENDER_TIMEOUT", log_path.read_text(encoding="utf-8"))

    def test_pattern_mode_flp_skips_render_and_fails_validation(self) -> None:
        pattern_bytes = _set_loop_active(self.song_flp_bytes, 0)
        mode_check = check_flp_song_mode_and_length(pattern_bytes)
        self.assertFalse(mode_check["ok"])
        self.assertFalse(mode_check["is_song_mode"])
        self.assertEqual(mode_check["loop_active"], 0)

        with tempfile.TemporaryDirectory() as tmpdir:
            td = pathlib.Path(tmpdir)
            flp_path = td / "pattern_mode.flp"
            log_path = td / "pattern_audit.jsonl"
            fake_fl = td / "FL64.exe"
            fake_fl.write_bytes(b"")
            flp_path.write_bytes(pattern_bytes)

            val = validate_flp(flp_path, samples_manifest=self.manifest, check_playlist_tracks=False)
            self.assertFalse(val["valid"])
            self.assertFalse(val["stats"]["song_mode"])

            with mock.patch("sample_guard.subprocess.run") as mock_run:
                res = safe_render_flp(
                    flp_path,
                    fake_fl,
                    samples_manifest=self.manifest,
                    log_path=log_path,
                )
            mock_run.assert_not_called()
            self.assertFalse(res["rendered"])
            self.assertEqual(res["status"], "SKIPPED_PATTERN_MODE")
            self.assertIn("SKIPPED_PATTERN_MODE", log_path.read_text(encoding="utf-8"))

    def test_build_flp_forces_song_mode_from_template(self) -> None:
        tpl_path = ROOT / "flp-builder" / "templates" / "Template.flp"
        proj_path = ROOT / "flp-builder" / "projects" / "solaris_uplift_v13.json"
        if not tpl_path.is_file() or not proj_path.is_file():
            self.skipTest("Template or project JSON missing")
        project = json.loads(proj_path.read_text(encoding="utf-8"))
        out_bytes = build_flp_from_template(
            tpl_path.read_bytes(),
            project,
            presets_dir=ROOT / "flp-builder" / "presets",
            samples_manifest=self.manifest,
        )
        mode_check = check_flp_song_mode_and_length(out_bytes)
        self.assertTrue(mode_check["ok"], msg=mode_check)
        self.assertTrue(mode_check["is_song_mode"])
        self.assertEqual(mode_check["loop_active"], 1)
        self.assertGreaterEqual(mode_check["total_bars"], 64.0)

    def test_cloudrun_linux_allows_windows_factory_sample_path(self) -> None:
        raw_path = r"C:\Program Files\Image-Line\FL Studio 2099\Data\Patches\Packs\SFX\FX Reverse Series.wav"
        with mock.patch("sample_guard.os.name", "posix"), mock.patch(
            "sample_guard.detect_fl_factory_dir", return_value=None
        ):
            res = check_sample_reference(raw_path, self.manifest, fl_factory_dir=None)
        self.assertTrue(res["ok"], msg=res)
        self.assertEqual(res["reason"], "ok_factory_var_cloud")


if __name__ == "__main__":
    unittest.main()
