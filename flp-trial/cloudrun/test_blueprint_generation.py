"""Tests for Blueprint-driven, motif-first FLP generation (A+C)."""
from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

CLOUDRUN_DIR = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(CLOUDRUN_DIR))

import blueprint  # noqa: E402
import main  # noqa: E402
from review import build_report_md  # noqa: E402
from validator import validate_blueprint_vs_flp, validate_flp  # noqa: E402


class TestBlueprintGeneration(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.manifest_data, cls.manifest_trace = main.load_manifest_with_trace(main.MANIFEST_PATH)

    def test_schema_exists_and_valid_json(self) -> None:
        schema = json.loads(blueprint.BLUEPRINT_SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(schema["title"], "FLP Arrangement Blueprint Schema v1.0")
        self.assertIn("motif", schema["required"])
        self.assertIn("sections", schema["required"])

    def test_manifest_rule_extraction(self) -> None:
        keys, summary = blueprint.extract_manifest_rule_summaries(self.manifest_data, "piano_anthem")
        self.assertIn("deadline_technique", keys)
        self.assertIn("arp_main_lead_method_2026_12_17", keys)
        self.assertTrue(len(summary) > 20)

    def test_parse_truncated_and_valid_blueprint(self) -> None:
        # Truncated JSON must be rejected cleanly
        bp_bad, err_bad = blueprint.parse_and_validate_blueprint('{"schema_version":"1.0","sections":[{"name":"Intro"', self.manifest_data)
        self.assertIsNone(bp_bad)
        self.assertIn("blueprint_json_parse_error", err_bad)

        # Valid JSON wrapped in markdown fences must parse and normalize
        sample_bp = blueprint.generate_deterministic_blueprint(1, 12345, manifest_data=self.manifest_data)
        fenced = "```json\n" + json.dumps(sample_bp, ensure_ascii=False) + "\n```"
        bp_ok, err_ok = blueprint.parse_and_validate_blueprint(fenced, self.manifest_data)
        self.assertEqual(err_ok, "")
        self.assertIsNotNone(bp_ok)
        self.assertEqual(bp_ok["generation_mode"], "blueprint_v1")

    def test_three_prototype_tracks_distinct_and_flp_match(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = pathlib.Path(td)
            refs: list[dict] = []
            motifs: list[dict] = []
            section_sigs: list[tuple] = []

            with mock.patch.dict(os.environ, {"GENERATION_MODE": "blueprint_prototype", "BLUEPRINT_ALLOW_LOCAL_SYNTH": "1"}):
                for idx in range(1, 4):
                    seed = 20261226 + idx * 101
                    flp_path, report_meta, json_path = main.run_generator(
                        take_idx=idx,
                        seed=seed,
                        manifest_data=self.manifest_data,
                        manifest_trace=self.manifest_trace,
                        work_dir=out_dir,
                        stem_override=f"bp_proto_t{idx:02d}",
                        reference_structures=refs,
                    )
                    self.assertTrue(flp_path.exists())
                    proj = json.loads(json_path.read_text(encoding="utf-8"))
                    val = validate_flp(flp_path)
                    self.assertTrue(val["valid"], f"Invalid FLP for t{idx:02d}: {val['errors']}")
                    self.assertTrue(report_meta["is_blueprint_mode"])

                    bp_match = report_meta["blueprint_flp_match"]
                    self.assertTrue(bp_match["pass"], f"Blueprint vs FLP mismatch: {bp_match}")
                    self.assertTrue(bp_match["section_bars_match"])
                    self.assertTrue(bp_match["motif_match"])

                    # Traditional Manifest & role checks
                    mm = report_meta["manifest_metrics"]
                    self.assertTrue(mm["kick_ok"], mm)
                    self.assertTrue(mm["mid_ok"], mm)
                    self.assertTrue(mm["sub_ok"], mm)
                    self.assertTrue(mm["arp_ok"], mm)
                    self.assertTrue(report_meta["key_check"]["pass"], report_meta["key_check"])
                    self.assertTrue(report_meta["lead_call_response"]["sub_pass"], report_meta["lead_call_response"])
                    self.assertTrue(report_meta["drop_transition"]["pass"], report_meta["drop_transition"])
                    self.assertEqual(report_meta["break_single_snare_count"], 0)
                    self.assertFalse(report_meta["piano_summary"]["in_outro"])

                    report_md = build_report_md(
                        f"bp_proto_t{idx:02d}",
                        proj,
                        val,
                        report_meta["generation_mode"],
                        report_meta=report_meta,
                    )
                    self.assertIn("設計図方式 (blueprint_v1)", report_md)
                    self.assertIn("設計図 vs FLP実体", report_md)
                    self.assertIn("直近曲とのモチーフ類似度", report_md)

                    bp = report_meta["blueprint"]
                    motifs.append(bp["motif"])
                    section_sigs.append(tuple((s["kind"], s["bars"]) for s in bp["sections"]))
                    refs.append(report_meta["structure_signature"])

            # Verify 3 tracks are structurally or motivically distinct
            self.assertEqual(len({tuple(m["pitches"]) for m in motifs}), 3)
            self.assertGreaterEqual(len(set(section_sigs)), 2)

    def test_fallback_is_explicitly_marked_non_blueprint(self) -> None:
        base_proj = json.loads(main.BASE_JSON_PATH.read_text(encoding="utf-8"))
        with mock.patch.dict(os.environ, {"GENERATION_MODE": "blueprint", "GEMINI_API_KEY": "", "GEMINI_API_KEY_DSP": "", "BLUEPRINT_ALLOW_LOCAL_SYNTH": "0"}):
            proj, source_mode, fallback_reason = main.generate_track_json_with_gemini(
                index=1,
                base_project=base_proj,
                seed=999,
                manifest_data=self.manifest_data,
            )
        self.assertFalse(proj["meta"].get("is_blueprint_mode", False))
        self.assertIn("Fallback", source_mode)
        self.assertTrue(bool(fallback_reason))

        with tempfile.TemporaryDirectory() as td:
            out_dir = pathlib.Path(td)
            json_path = out_dir / "fb.json"
            flp_path = out_dir / "fb.flp"
            json_path.write_text(json.dumps(proj, ensure_ascii=False), encoding="utf-8")
            import subprocess
            subprocess.run(
                [sys.executable, str(main.BUILD_FLP_PY), "--template", str(main.TEMPLATE_FLP), "--presets-dir", str(main.PRESETS_DIR), "--out", str(flp_path), str(json_path)],
                check=True,
            )
            val = validate_flp(flp_path)
            md = build_report_md("fb", proj, val, source_mode, report_meta={"is_blueprint_mode": False, "fallback_reason": fallback_reason})
            self.assertIn("非設計図方式 / fallback", md)
            self.assertIn("設計図方式（blueprint_v1）ではなく", md)


if __name__ == "__main__":
    unittest.main()
