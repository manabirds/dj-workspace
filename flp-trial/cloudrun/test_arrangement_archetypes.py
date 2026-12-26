"""Unit and integration tests for Manifest-driven arrangement archetypes."""
from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import unittest

CLOUDRUN_DIR = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(CLOUDRUN_DIR))

import archetypes  # noqa: E402
import main  # noqa: E402
from review import build_report_md  # noqa: E402
from validator import validate_flp  # noqa: E402


class ArrangementArchetypesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.manifest_data, self.manifest_trace = main.load_manifest_with_trace(main.MANIFEST_PATH)

    def test_archetypes_reference_real_manifest_keys(self) -> None:
        self.assertGreaterEqual(len(archetypes.ARRANGEMENT_ARCHETYPES), 5)
        for aid, arch in archetypes.ARRANGEMENT_ARCHETYPES.items():
            resolved = archetypes.resolve_manifest_rule_keys(arch, self.manifest_data)
            self.assertTrue(resolved["confirmed"], f"{aid} missing confirmed manifest rules")
            self.assertTrue(resolved["trial"], f"{aid} missing trial manifest candidates")
            for key in arch["confirmed_manifest_rules"]:
                base = key.split("[", 1)[0].split(".", 1)[0]
                self.assertIn(base, self.manifest_data, f"{aid}: confirmed key {base} not in manifest")
            for key in arch["trial_manifest_candidates"]:
                parts = key.split(".")
                self.assertEqual(len(parts), 2, f"{aid}: expected section.key format, got {key}")
                self.assertIn(parts[0], self.manifest_data, f"{aid}: trial section {parts[0]} not in manifest")
                self.assertIn(parts[1], self.manifest_data[parts[0]], f"{aid}: trial key {key} not in manifest")

    def test_prev_archetype_is_never_repeated_consecutively(self) -> None:
        for prev_id in archetypes.ARRANGEMENT_ARCHETYPES:
            for s in (1001, 2002, 3003, 4004, 5005):
                chosen, _ = archetypes.select_arrangement_archetype({}, seed=s, prev_archetype=prev_id)
                self.assertNotEqual(chosen["id"], prev_id)

    def test_three_track_batch_distinct_archetypes_and_report_evidence(self) -> None:
        sigs = []
        arch_ids = []
        combos = set()

        with tempfile.TemporaryDirectory() as td:
            td_path = pathlib.Path(td)
            for idx in (1, 2, 3):
                seed = main.derive_seed("20261226_113000_archtest", idx, 0)
                flp_path, rm, json_path = main.run_generator(
                    take_idx=idx,
                    seed=seed,
                    manifest_data=self.manifest_data,
                    manifest_trace=self.manifest_trace,
                    work_dir=td_path,
                    stem_override=f"arch_batch_t{idx:02d}",
                    reference_structures=sigs,
                )
                proj = json.loads(json_path.read_text(encoding="utf-8"))
                val = validate_flp(flp_path)
                self.assertTrue(val["valid"], val.get("errors"))
                self.assertTrue(val["stats"]["tempo_consistent"])
                self.assertEqual(val["stats"]["samples_missing"], 0)
                self.assertTrue(rm["key_check"]["pass"], rm["key_check"])

                mm = rm["manifest_metrics"]
                self.assertTrue(mm["kick_ok"], mm)
                self.assertTrue(mm["mid_ok"], mm)
                self.assertTrue(mm["sub_ok"], mm)
                self.assertTrue(mm["arp_ok"], mm)

                md = build_report_md(f"arch_batch_t{idx:02d}", proj, val, rm["generation_mode"], report_meta=rm)
                self.assertIn("編曲タイプ (Archetype)", md)
                self.assertIn("適用Manifestルール (合意事項)", md)
                self.assertIn("適用Manifestルール (試験候補)", md)
                self.assertIn(rm["arrangement_archetype_id"], md)

                sig = rm["structure_signature"]
                sigs.append(sig)
                arch_ids.append(rm["arrangement_archetype_id"])
                combos.add((
                    sig["arrangement_plan_id"],
                    sig["chord_progression_id"],
                    sig["rhythm_pattern_mode"],
                    sig["lead_motif_style"],
                    rm["main_lead_preset"],
                ))

        self.assertEqual(len(set(arch_ids)), 3, f"Expected 3 distinct archetypes, got {arch_ids}")
        self.assertEqual(len(combos), 3, f"Expected 3 distinct combos, got {combos}")

    def test_same_take_idx_different_seed_changes_archetype(self) -> None:
        seen_archetypes = set()
        with tempfile.TemporaryDirectory() as td:
            td_path = pathlib.Path(td)
            for k in range(5):
                seed = main.derive_seed(f"same_take_arch_{k}", 2, 0)
                flp_path, rm, json_path = main.run_generator(
                    take_idx=2,
                    seed=seed,
                    manifest_data=self.manifest_data,
                    manifest_trace=self.manifest_trace,
                    work_dir=td_path,
                    stem_override=f"same_take_arch_t02_{k}",
                )
                proj = json.loads(json_path.read_text(encoding="utf-8"))
                val = validate_flp(flp_path)
                self.assertTrue(val["valid"], val.get("errors"))
                md = build_report_md(f"same_take_arch_t02_{k}", proj, val, rm["generation_mode"], report_meta=rm)
                self.assertIn(rm["arrangement_archetype_id"], md)
                seen_archetypes.add(rm["arrangement_archetype_id"])
        self.assertGreaterEqual(len(seen_archetypes), 2, f"Same take_idx=2 should vary archetype by seed, got {seen_archetypes}")


if __name__ == "__main__":
    unittest.main()
