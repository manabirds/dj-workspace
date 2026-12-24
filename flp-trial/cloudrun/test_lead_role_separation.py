"""Unit tests for lead role separation, piano placement, kick config, and break single-snare detection."""
from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import unittest

CLOUDRUN_DIR = pathlib.Path(__file__).resolve().parent
ROOT_DIR = CLOUDRUN_DIR.parents[1]
sys.path.insert(0, str(CLOUDRUN_DIR))

import main  # noqa: E402
from review import build_report_md  # noqa: E402
from validator import validate_flp  # noqa: E402


class LeadRoleAndArrangementTest(unittest.TestCase):
    def setUp(self) -> None:
        self.base_project = json.loads(main.BASE_JSON_PATH.read_text(encoding="utf-8"))
        self.manifest_data, self.manifest_trace = main.load_manifest_with_trace(main.MANIFEST_PATH)

    def test_role_separation_monophonic_and_duration_caps(self) -> None:
        for idx, seed in [(1, 101), (2, 202), (3, 303)]:
            proj, _, _ = main.generate_track_json_with_gemini(idx, self.base_project, seed=seed, manifest_data=self.manifest_data)
            lrm = main.compute_lead_role_metrics(proj)
            chs = lrm["channels"]
            for cid, max_dur in [("ch_lead1", 1.5), ("ch_lead2", 1.0), ("ch_lead3", 0.5), ("ch_arp", 0.20)]:
                info = chs[cid]
                if info["note_count"] > 0:
                    self.assertLessEqual(info["max_poly"], 1, f"{cid} must be monophonic")
                    self.assertLessEqual(info["dur_max"], max_dur, f"{cid} exceeded max duration")
            self.assertLessEqual(lrm["max_simultaneous_voices"], 4)
            self.assertLessEqual(lrm["max_simultaneous_vel_sum"], 260)

    def test_piano_timbre_selection_and_placement(self) -> None:
        spec_piano = {
            "title": "Test Piano Lead",
            "bpm": 138,
            "key": "Fm",
            "pitch_shift": -4,
            "lead_topline_contour": "call_response",
        }
        proj = main.apply_variation_and_manifest(self.base_project, spec_piano, seed=42)
        self.assertEqual(proj["meta"]["main_lead_timbre"], "piano")
        self.assertEqual(proj["meta"]["main_lead_preset"], "Sytrus_Piano_Grand.fst")

        piano_sum = main.compute_piano_summary(proj)
        self.assertFalse(piano_sum["in_outro"])
        self.assertGreaterEqual(len(piano_sum["sections"]), 2)
        bar_ranges = [(s["start_bar"], s["end_bar"]) for s in piano_sum["sections"]]
        self.assertIn((33, 48), bar_ranges)
        self.assertIn((49, 64), bar_ranges)

    def test_break_single_snare_zero_and_kick_preset(self) -> None:
        proj, _, _ = main.generate_track_json_with_gemini(1, self.base_project, seed=777, manifest_data=self.manifest_data)
        snare_check = main.detect_and_fix_break_single_snares(proj, fix=False)
        self.assertEqual(snare_check["count"], 0, f"Single snare found: {snare_check['details']}")

        kick_ch = next(c for c in proj["channels"] if c["id"] == "ch_kick_dsp")
        self.assertEqual(kick_ch["preset"], "FPC_Drums.fst")
        metrics = main.compute_manifest_metrics(proj)
        self.assertTrue(metrics["kick_ok"])
        self.assertTrue(metrics["mid_ok"])
        self.assertTrue(metrics["sub_ok"])
        self.assertTrue(metrics["arp_ok"])

    def test_end_to_end_flp_and_report(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            flp_path, report_meta, json_path = main.run_generator(
                take_idx=2,
                seed=20261225,
                manifest_data=self.manifest_data,
                manifest_trace=self.manifest_trace,
                work_dir=pathlib.Path(td),
                stem_override="test_role_sep_t02",
            )
            proj = json.loads(json_path.read_text(encoding="utf-8"))
            val = validate_flp(flp_path)
            self.assertTrue(val["valid"], val.get("errors"))
            self.assertEqual(val["stats"]["channels"], 10)
            md = build_report_md("test_role_sep_t02", proj, val, report_meta["generation_mode"], report_meta=report_meta)
            self.assertIn("リード役割分離 & 配置検証", md)
            self.assertIn("ブレイク時単発スネア検出", md)
            self.assertIn("0件 (PASS)", md)


if __name__ == "__main__":
    unittest.main()
