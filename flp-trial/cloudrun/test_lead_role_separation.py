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
            for cid, max_dur in [("ch_lead1", 1.5), ("ch_lead2", 1.0), ("ch_lead3", 0.5), ("ch_arp", 0.45)]:
                info = chs[cid]
                if info["note_count"] > 0:
                    self.assertLessEqual(info["max_poly"], 1, f"{cid} must be monophonic")
                    self.assertLessEqual(info["dur_max"], max_dur, f"{cid} exceeded max duration")
            self.assertLessEqual(lrm["max_simultaneous_voices"], 4)
            self.assertLessEqual(lrm["max_simultaneous_vel_sum"], 260)

    def test_piano_timbre_selection_and_placement(self) -> None:
        # Default must be Fat Saw Synth even in Fm + call_response
        spec_default = {
            "title": "Test Default Synth Lead",
            "bpm": 138,
            "key": "Fm",
            "pitch_shift": -4,
            "lead_topline_contour": "call_response",
            "legacy_fixed_arrangement": True,
        }
        proj_def = main.apply_variation_and_manifest(self.base_project, spec_default, seed=42)
        self.assertEqual(proj_def["meta"]["main_lead_timbre"], "synth")
        self.assertEqual(proj_def["meta"]["main_lead_preset"], "Sytrus_Lead_FatSaw.fst")

        # Explicit piano exception works once, then consecutive piano is blocked
        spec_piano = {
            **spec_default,
            "main_lead_timbre": "piano",
            "piano_exception_reason": "manual acoustic showcase",
        }
        proj_exc = main.apply_variation_and_manifest(self.base_project, spec_piano, seed=42)
        self.assertEqual(proj_exc["meta"]["main_lead_timbre"], "piano")
        self.assertEqual(proj_exc["meta"]["main_lead_preset"], "Sytrus_Piano_Grand.fst")
        self.assertIn("[EXCEPTION]", proj_exc["meta"]["main_lead_timbre_reason"])

        proj_blocked = main.apply_variation_and_manifest(
            self.base_project, spec_piano, seed=43, prev_main_lead_timbre="piano"
        )
        self.assertEqual(proj_blocked["meta"]["main_lead_timbre"], "synth")

        piano_sum = main.compute_piano_summary(proj_def)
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
        self.assertTrue(
            kick_ch.get("preset") == "FPC_Drums.fst" or "909 Kick.wav" in str(kick_ch.get("sample_path", "")),
            f"Unexpected kick channel config: {kick_ch}",
        )
        metrics = main.compute_manifest_metrics(proj)
        self.assertTrue(metrics["kick_ok"])
        self.assertTrue(metrics["mid_ok"])
        self.assertTrue(metrics["sub_ok"])
        self.assertTrue(metrics["arp_ok"])

    def test_drop_transition_piano_separation_and_call_response(self) -> None:
        for idx, seed in [(1, 213301), (2, 213302), (3, 213303)]:
            proj, _, _ = main.generate_track_json_with_gemini(idx, self.base_project, seed=seed, manifest_data=self.manifest_data)
            ov = main.compute_piano_overlap_metrics(proj)
            self.assertEqual(ov["simultaneous_bars_count"], 0, f"take {idx} piano overlap: {ov}")

            cr = main.compute_lead_call_response_metrics(proj)
            self.assertLess(cr["sub_overlap_time_pct"], 50.0, f"take {idx} sub lead time overlap: {cr}")
            self.assertLess(cr["sub_overlap_note_pct"], 50.0, f"take {idx} sub lead note overlap: {cr}")
            self.assertGreater(cr["sub_lead_notes"], 0)
            self.assertGreater(cr["main_lead_notes"], 0)

            dt = main.compute_drop_transition_metrics(proj)
            self.assertTrue(dt["pass"], f"take {idx} drop transition failed: {dt}")
            self.assertEqual(dt["buildup_tail_2beat_notes"], 0, f"take {idx} buildup tail not silent: {dt}")
            self.assertTrue(proj["meta"].get("pad_chord_names"))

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
            expected_ch = (
                len(proj["channels"])
                + len(proj.get("arrangement", {}).get("audio_clips", []))
                + len(proj.get("automation_clips", []))
            )
            self.assertEqual(val["stats"]["channels"], expected_ch)
            self.assertGreaterEqual(val["stats"]["automation_clips"], 2)
            self.assertEqual(val["stats"]["samples_missing"], 0)
            self.assertEqual(proj["meta"]["main_lead_timbre"], "synth")
            md = build_report_md("test_role_sep_t02", proj, val, report_meta["generation_mode"], report_meta=report_meta)
            self.assertIn("シンセリード FX・Automation & トランジションFX検証", md)
            self.assertIn("FLP実体 Automationクリップ数", md)
            self.assertIn("リバースシンバル配置小節", md)
            self.assertIn("ドロップ頭インパクト配置小節", md)
            self.assertIn("リード役割分離 & 配置検証", md)
            self.assertIn("ブレイク時単発スネア検出", md)
            self.assertIn("0件 (PASS)", md)
            self.assertIn("ドロップ演出 & ピアノ分離 & 掛け合い検証", md)
            self.assertIn("Main Piano / Break Piano 同時発音区間", md)
            self.assertIn("Sub Lead (ch_lead2) と Main Lead (ch_lead1) の重複割合", md)
            self.assertIn("パッドのコード進行 (実コード列)", md)
            self.assertIn("リード音域分割なし / フレーズ一貫性", md)
            self.assertIn("ch_lead1` (**Main Lead", md)
            self.assertIn("ch_lead2` (**Sub Lead", md)
            self.assertIn("ch_lead3` (**Lead Accent", md)

    def test_no_lead_register_split_or_sparse_accent_in_fallback(self) -> None:
        spec = {
            "title": "Test No Register Split",
            "bpm": 138,
            "key": "Gm",
            "pitch_shift": -2,
            "lead_topline_contour": "call_response",
            "legacy_fixed_arrangement": True,
        }
        proj = main.apply_variation_and_manifest(self.base_project, spec, seed=15701)
        lrm = main.compute_lead_role_metrics(proj)
        chs = lrm["channels"]
        c1, c2, c3 = chs["ch_lead1"], chs["ch_lead2"], chs["ch_lead3"]
        self.assertGreater(c1["note_count"], 0)
        self.assertGreater(c2["note_count"], 0)
        # Sub Lead must NOT be split strictly below Main Lead
        self.assertGreaterEqual(c2["midi_max"], c1["midi_min"])
        # Lead Accent must NOT be a sparse 8-note high-only hit
        self.assertTrue(c3["note_count"] == 0 or c3["note_count"] >= 16, f"Sparse lead_accent: {c3}")
        cr = main.compute_lead_call_response_metrics(proj)
        self.assertTrue(cr["sub_pass"], cr)

    def test_playlist_track_separation_and_reverb_cap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            flp_path, report_meta, json_path = main.run_generator(
                take_idx=3,
                seed=2026122903,
                manifest_data=self.manifest_data,
                manifest_trace=self.manifest_trace,
                work_dir=pathlib.Path(td),
                stem_override="test_track_sep_t03",
            )
            proj = json.loads(json_path.read_text(encoding="utf-8"))
            val = validate_flp(flp_path)
            self.assertTrue(val["valid"], val.get("errors"))
            self.assertEqual(val["stats"]["playlist_mixed_tracks"], [])
            self.assertGreaterEqual(len(val["stats"]["playlist_track_map"]), 8)
            for row in val["stats"]["playlist_track_map"]:
                self.assertLessEqual(len(row["channel_names"]), 1, f"Mixed track: {row}")

            rev_max = val["stats"]["lead_reverb_max_value"]
            self.assertIsNotNone(rev_max)
            self.assertLessEqual(rev_max, 0.50)
            self.assertTrue(val["stats"]["lead_reverb_pass"])

            md = build_report_md("test_track_sep_t03", proj, val, report_meta["generation_mode"], report_meta=report_meta)
            self.assertIn("Playlist Track 役割・チャンネル対応表", md)
            self.assertIn("同一Track音色混在**: 0件 (PASS)", md)
            self.assertIn("Lead Reverb Mix Automation 上限検証", md)
            self.assertIn("設定上限=0.5", md)

            # Negative check: clamping in _inject_transition_fx_and_automation
            test_proj = json.loads(json.dumps(proj))
            plan = test_proj["meta"]["arrangement_plan"]
            main._inject_transition_fx_and_automation(
                test_proj,
                plan,
                fx_profile={"reverb_base": 0.90, "reverb_break": 0.95, "reverb_drop": 0.85},
            )
            rev_clip = next(a for a in test_proj["automation_clips"] if a["id"] == "auto_lead_reverb")
            self.assertLessEqual(max(p["value"] for p in rev_clip["points"]), main.LEAD_REVERB_MAX)


if __name__ == "__main__":
    unittest.main()
