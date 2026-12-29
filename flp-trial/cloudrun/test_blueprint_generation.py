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
                    self.assertIn("役割別バッチ生成 & 依存順序検証", report_md)
                    self.assertIn("pad_progression -> melody -> lead -> rhythm_arp", report_md)

                    # Role-batch anti-regression checks
                    mval = report_meta.get("midi_validation", {})
                    if mval:
                        self.assertTrue(mval["chords_7th"]["pass"], mval["chords_7th"])
                        self.assertFalse(mval["chords_7th"]["all_chords_7th_detected"])
                        self.assertTrue(mval["piano_consecutive"]["pass"], mval["piano_consecutive"])
                        self.assertTrue(mval["single_accent"]["pass"], mval["single_accent"])
                        self.assertTrue(mval["register_separation"]["pass"], mval["register_separation"])

                    bp = report_meta["blueprint"]
                    self.assertEqual(
                        bp["role_batches"]["dependency_order"],
                        ["pad_progression", "melody", "lead", "rhythm_arp"],
                    )
                    self.assertLessEqual(bp["motif"]["max_consecutive_same_pitch"], 2)
                    self.assertFalse(bp["lead_roles"]["main_lead"]["register_split"])
                    self.assertFalse(bp["lead_roles"]["lead_accent"]["enabled"])
                    self.assertIn("aggression", bp["chord_progression"])
                    self.assertIn("fill_style", bp["rhythm"])
                    self.assertTrue(bp["rhythm"]["arp_chord_sway"])
                    motifs.append(bp["motif"])
                    section_sigs.append(tuple((s["kind"], s["bars"]) for s in bp["sections"]))
                    refs.append(report_meta["structure_signature"])

            # Verify 3 tracks are structurally or motivically distinct
            self.assertEqual(len({tuple(m["pitches"]) for m in motifs}), 3)
            self.assertGreaterEqual(len(set(section_sigs)), 2)

    def test_role_manifest_filtering_and_isolated_batch_fallback(self) -> None:
        # 1. Each role batch receives ONLY its own Manifest rule keys
        pad_keys, _ = blueprint.extract_role_manifest_rules("pad_progression", self.manifest_data)
        mel_keys, _ = blueprint.extract_role_manifest_rules("melody", self.manifest_data)
        lead_keys, _ = blueprint.extract_role_manifest_rules("lead", self.manifest_data)
        rhy_keys, _ = blueprint.extract_role_manifest_rules("rhythm_arp", self.manifest_data)
        self.assertTrue(set(pad_keys).isdisjoint(set(lead_keys)))
        self.assertTrue(set(mel_keys).isdisjoint(set(rhy_keys)))

        # 2. If melody batch fails Gemini (even after retry), ONLY melody falls back; others succeed
        call_log: list[str] = []

        def fake_gemini(model_name: str, api_key: str, prompt: str, api_seed: int) -> str:
            if "[Batch 1/4: pad_progression]" in prompt:
                call_log.append("pad_progression")
                return json.dumps({
                    "sections": [
                        {"name": "Intro", "kind": "intro", "bars": 16},
                        {"name": "Buildup 1", "kind": "buildup", "bars": 16},
                        {"name": "Drop 1", "kind": "drop", "bars": 24},
                        {"name": "Breakdown", "kind": "break", "bars": 24},
                        {"name": "Outro", "kind": "outro", "bars": 16},
                    ],
                    "chord_progression": {
                        "id": "custom_prog",
                        "label": "vi-IV-I-V",
                        "degrees": [5, 3, 0, 4],
                        "aggression": "adventurous",
                        "aggression_score": 0.85,
                        "seventh_chord_positions": [2],
                    },
                })
            if "[Batch 2/4: melody]" in prompt:
                call_log.append("melody_fail")
                return "{invalid json"
            if "[Batch 3/4: lead]" in prompt:
                call_log.append("lead")
                return json.dumps({
                    "lead_roles": {
                        "main_lead": {"preset": "Sytrus_Lead_FatSaw.fst", "sections": ["drop"], "role": "motif_handoff_lead", "register_split": False, "sustain_synth": True},
                        "sub_lead": {"preset": "Sytrus_Lead_Solist.fst", "sections": ["drop"], "role": "call_response_counter", "independent_counter": True},
                        "lead_accent": {"preset": "Sytrus_Lead_Hypersaw.fst", "sections": [], "role": "disabled_no_single_accent", "enabled": False, "single_hit_prohibited": True},
                    }
                })
            call_log.append("rhythm_arp")
            return json.dumps({
                "rhythm": {
                    "mode": "offbeat_open_ride",
                    "kick_vel": 127,
                    "mid_bass_pattern": "rolling_16th",
                    "mid_bass_vel": 104,
                    "sub_bass_vel": 114,
                    "hat_density": 0.85,
                    "fill_style": "tom_cascade",
                    "arp_chord_sway": True,
                    "arp_section_density": {"break": 0.5, "buildup": 0.75, "drop": 1.0},
                },
                "arp_cutoff_base": 156,
            })

        bp, _, batch_meta = blueprint.generate_blueprint_role_batches(
            index=1,
            seed=4242,
            manifest_data=self.manifest_data,
            allow_gemini=True,
            gemini_call_fn=fake_gemini,
            max_retries_per_batch=1,
        )
        self.assertEqual(bp["chord_progression"]["aggression"], "adventurous")
        self.assertEqual(bp["rhythm"]["fill_style"], "tom_cascade")
        self.assertEqual(len(batch_meta["batch_fallbacks"]), 1)
        self.assertEqual(batch_meta["batch_fallbacks"][0]["batch"], "melody")
        self.assertFalse(bp["role_batches"]["batches"]["pad_progression"]["fallback_used"])
        self.assertTrue(bp["role_batches"]["batches"]["melody"]["fallback_used"])
        self.assertEqual(bp["role_batches"]["batches"]["melody"]["retries"], 1)
        self.assertFalse(bp["role_batches"]["batches"]["lead"]["fallback_used"])
        self.assertFalse(bp["role_batches"]["batches"]["rhythm_arp"]["fallback_used"])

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

    def test_production_default_runs_role_batch_for_all_archetypes_and_legacy_switch_works(self) -> None:
        base_proj = json.loads(main.BASE_JSON_PATH.read_text(encoding="utf-8"))
        # 1. Default blueprint mode must route non-piano_anthem archetypes to 0210 role-batch
        with mock.patch.dict(os.environ, {"GENERATION_MODE": "blueprint", "BLUEPRINT_ALLOW_LOCAL_SYNTH": "1", "GEMINI_API_KEY": "", "GEMINI_API_KEY_DSP": ""}):
            concept = {"id": "test_c1", "title": "Test Classic", "slug": "test_classic", "archetype_id": "classic_uplifting", "design_directives": {}}
            proj, source_mode, _ = main.generate_track_json_with_gemini(
                index=1,
                base_project=base_proj,
                seed=777,
                manifest_data=self.manifest_data,
                concept=concept,
            )
            self.assertTrue(proj["meta"].get("is_blueprint_mode"))
            self.assertEqual(proj["meta"].get("arrangement_archetype_id"), "classic_uplifting")
            self.assertIn("Blueprint", source_mode)
            arp_m = main.compute_arp_metrics(proj)
            for sec_k, sec_v in arp_m["section_density"].items():
                self.assertGreater(sec_v["bars"], 0, f"Arp section {sec_k} reported 0b: {sec_v}")

        # 2. Legacy switch (GENERATION_MODE=legacy) must bypass role-batch blueprint
        with mock.patch.dict(os.environ, {"GENERATION_MODE": "legacy", "BLUEPRINT_ALLOW_LOCAL_SYNTH": "1", "GEMINI_API_KEY": "", "GEMINI_API_KEY_DSP": ""}):
            concept = {"id": "test_c2", "title": "Test Legacy", "slug": "test_legacy", "archetype_id": "piano_anthem", "design_directives": {}}
            proj_leg, source_leg, _ = main.generate_track_json_with_gemini(
                index=1,
                base_project=base_proj,
                seed=778,
                manifest_data=self.manifest_data,
                concept=concept,
            )
            self.assertFalse(proj_leg["meta"].get("is_blueprint_mode", False))
            self.assertNotIn("Blueprint", source_leg)
            arp_m_leg = main.compute_arp_metrics(proj_leg)
            for sec_k, sec_v in arp_m_leg["section_density"].items():
                self.assertGreater(sec_v["bars"], 0, f"Legacy Arp section {sec_k} reported 0b: {sec_v}")

    def test_pad_progression_invalid_sections_triggers_isolated_fallback(self) -> None:
        def fake_gemini_bad_sections(model_name: str, api_key: str, prompt: str, api_seed: int) -> str:
            if "[Batch 1/4: pad_progression]" in prompt:
                return json.dumps({
                    "sections": [{"name": "Intro", "kind": "intro", "bars": 16}],
                    "chord_progression": {"id": "p1", "label": "vi-IV-I-V", "degrees": [5, 3, 0, 4]},
                })
            if "[Batch 2/4: melody]" in prompt:
                return json.dumps({"motif": {"pitches": ["A4", "C5", "E5", "G5"], "start_beats": [0.0, 0.5, 1.0, 1.5], "durations": [0.5, 0.5, 0.5, 0.5], "contour": "arch"}})
            if "[Batch 3/4: lead]" in prompt:
                return json.dumps({"lead_roles": {"main_lead": {"preset": "Sytrus_Lead_FatSaw.fst"}, "sub_lead": {"preset": "Sytrus_Lead_Solist.fst"}}})
            return json.dumps({"rhythm": {"mode": "offbeat_open_ride", "kick_vel": 127, "mid_bass_pattern": "rolling_16th", "mid_bass_vel": 102, "sub_bass_vel": 114, "hat_density": 0.85, "fill_style": "tom_cascade", "arp_chord_sway": True, "arp_section_density": {"break": 0.5, "buildup": 0.75, "drop": 1.0}}})

        bp, _, batch_meta = blueprint.generate_blueprint_role_batches(
            index=1,
            seed=5555,
            manifest_data=self.manifest_data,
            allow_gemini=True,
            gemini_call_fn=fake_gemini_bad_sections,
            max_retries_per_batch=1,
        )
        self.assertGreaterEqual(len(bp["sections"]), 5)
        self.assertEqual(len(batch_meta["batch_fallbacks"]), 1)
        self.assertEqual(batch_meta["batch_fallbacks"][0]["batch"], "pad_progression")
        self.assertTrue(bp["role_batches"]["batches"]["pad_progression"]["fallback_used"])
        self.assertFalse(bp["role_batches"]["batches"]["melody"]["fallback_used"])


if __name__ == "__main__":
    unittest.main()
