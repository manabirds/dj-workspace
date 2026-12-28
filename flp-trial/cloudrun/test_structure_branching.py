"""Unit tests for structural branching, chord/rhythm/motif selection, and diversity validation."""
from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import unittest

CLOUDRUN_DIR = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(CLOUDRUN_DIR))

import main  # noqa: E402
from review import build_report_md  # noqa: E402
from validator import (  # noqa: E402
    compare_structure_diversity,
    compute_structure_signature,
    validate_flp,
)


class StructureBranchingTest(unittest.TestCase):
    def setUp(self) -> None:
        self.base_project = json.loads(main.BASE_JSON_PATH.read_text(encoding="utf-8"))
        self.manifest_data, self.manifest_trace = main.load_manifest_with_trace(main.MANIFEST_PATH)

    def test_three_track_batch_has_diverse_plans_chords_rhythm_motif_and_flp_match(self) -> None:
        sigs = []
        plans = set()
        progs = set()
        rhythms = set()
        motifs = set()
        piano_ranges = []

        with tempfile.TemporaryDirectory() as td:
            td_path = pathlib.Path(td)
            for idx in (1, 2, 3):
                seed = main.derive_seed("20261225_064000_test", idx, 0)
                flp_path, rm, json_path = main.run_generator(
                    take_idx=idx,
                    seed=seed,
                    manifest_data=self.manifest_data,
                    manifest_trace=self.manifest_trace,
                    work_dir=td_path,
                    stem_override=f"branch_test_t{idx:02d}",
                    reference_structures=sigs,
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
                self.assertTrue(val["stats"]["tempo_consistent"])
                self.assertTrue(rm["key_check"]["pass"], rm["key_check"])
                self.assertEqual(rm["break_single_snare_count"], 0)
                self.assertFalse(rm["piano_summary"]["in_outro"])

                mm = rm["manifest_metrics"]
                self.assertTrue(mm["kick_ok"])
                self.assertTrue(mm["mid_ok"])
                self.assertTrue(mm["sub_ok"])
                self.assertTrue(mm["arp_ok"])

                sig = rm["structure_signature"]
                # Verify FLP binary stats match structural signature (midi_split builds section-sliced patterns from MIDI)
                if rm.get("pipeline_mode") == "legacy":
                    self.assertEqual(val["stats"]["patterns"], sig["json_patterns_count"])
                    self.assertEqual(val["stats"]["playlist_clips"], sig["json_clips_count"])
                else:
                    self.assertGreaterEqual(val["stats"]["patterns"], 4)
                    self.assertTrue(rm["midi_flp_diff"]["pass"])
                    self.assertEqual(rm["midi_flp_diff"]["total_diff"], 0)

                if idx > 1:
                    div = rm["diversity_check"]
                    self.assertTrue(div["has_reference"])
                    self.assertFalse(div["identical_to_previous"])
                    self.assertFalse(div["combo_identical"])
                    self.assertEqual(div["status"], "PASS (DIVERSE)")

                sigs.append(sig)
                plans.add(sig["arrangement_plan_id"])
                progs.add(sig["chord_progression_id"])
                rhythms.add(sig["rhythm_pattern_mode"])
                motifs.add(sig["lead_motif_style"])
                piano_ranges.append(rm["piano_summary"]["section_str"])

        self.assertGreaterEqual(len(plans), 2)
        self.assertGreaterEqual(len(progs), 2)
        self.assertGreaterEqual(len(rhythms), 2)
        self.assertGreaterEqual(len(motifs), 2)
        # Ensure not all tracks have identical pattern/clip counts (20/43)
        pat_clip_pairs = {(s["patterns_count"], s["clips_count"]) for s in sigs}
        self.assertGreaterEqual(len(pat_clip_pairs), 2)
        self.assertGreaterEqual(len(set(piano_ranges)), 2)

    def test_same_take_idx_produces_diverse_combos(self) -> None:
        combos = set()
        sigs = []
        with tempfile.TemporaryDirectory() as td:
            td_path = pathlib.Path(td)
            for k in range(3):
                seed = main.derive_seed(f"same_take_batch_{k}", 2, 0)
                _, rm, _ = main.run_generator(
                    take_idx=2,
                    seed=seed,
                    manifest_data=self.manifest_data,
                    manifest_trace=self.manifest_trace,
                    work_dir=td_path,
                    stem_override=f"same_take_t02_{k}",
                    reference_structures=sigs,
                )
                sig = rm["structure_signature"]
                sigs.append(sig)
                combos.add((
                    sig["arrangement_plan_id"],
                    sig["chord_progression_id"],
                    sig["rhythm_pattern_mode"],
                    sig["lead_motif_style"],
                ))
        self.assertGreaterEqual(len(combos), 2)

    def test_identical_structure_triggers_warning_and_not_plain_pass(self) -> None:
        proj, _, _ = main.generate_track_json_with_gemini(1, self.base_project, seed=111, manifest_data=self.manifest_data)
        sig = compute_structure_signature(proj)
        div = compare_structure_diversity(sig, [sig])
        self.assertTrue(div["identical_to_previous"])
        self.assertEqual(div["status"], "WARN (IDENTICAL_STRUCTURE)")
        self.assertTrue(div["warnings"])

        with tempfile.TemporaryDirectory() as td:
            flp_path, rm, json_path = main.run_generator(
                take_idx=1,
                seed=111,
                manifest_data=self.manifest_data,
                manifest_trace=self.manifest_trace,
                work_dir=pathlib.Path(td),
                stem_override="ident_test_t01",
                reference_structures=[sig],
            )
            val = validate_flp(flp_path)
            proj_loaded = json.loads(json_path.read_text(encoding="utf-8"))
            # Force identical reference to verify report status
            rm["diversity_check"] = compare_structure_diversity(rm["structure_signature"], [rm["structure_signature"]])
            md = build_report_md("ident_test_t01", proj_loaded, val, rm["generation_mode"], report_meta=rm)
            self.assertIn("WARN / FAIL (構成または組み合わせ完全一致", md)
            self.assertIn("構成完全一致警告", md)
            self.assertNotIn("**PASS (Invalid data 無し)**", md)


if __name__ == "__main__":
    unittest.main()
