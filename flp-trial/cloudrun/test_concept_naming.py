"""Unit tests for per-archetype concept selection, track naming, FLP title embedding, and report fields."""
from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import unittest

CLOUDRUN_DIR = pathlib.Path(__file__).resolve().parent
REPO_ROOT = CLOUDRUN_DIR.parents[1]
TOOLS_DIR = REPO_ROOT / "tools" / "audio_inspect"
if str(CLOUDRUN_DIR) not in sys.path:
    sys.path.insert(0, str(CLOUDRUN_DIR))
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from analyze_flp import analyze_flp  # noqa: E402
from archetypes import (  # noqa: E402
    ARCHETYPE_CONCEPTS,
    ARRANGEMENT_ARCHETYPES,
    extract_cr_suffix,
    select_arrangement_archetype,
    select_track_concept,
)
import main  # noqa: E402
from review import build_report_md  # noqa: E402
from validator import compute_structure_signature, validate_flp  # noqa: E402


class TestConceptAndNaming(unittest.TestCase):
    def test_every_archetype_has_multiple_concepts(self) -> None:
        for arch_id in ARRANGEMENT_ARCHETYPES:
            concepts = ARCHETYPE_CONCEPTS.get(arch_id, [])
            self.assertGreaterEqual(len(concepts), 3, f"Archetype {arch_id} needs >= 3 concepts")
            for c in concepts:
                self.assertEqual(c["archetype_id"], arch_id)
                self.assertTrue(c["title"])
                self.assertTrue(c["slug"])
                self.assertNotIn("aurora_ascent", c["slug"])
                self.assertTrue(c["scene"])
                self.assertTrue(c["emotion"])
                self.assertTrue(c["reference_method"])
                self.assertIn("design_directives", c)

    def test_extract_cr_suffix_compatible_with_legacy_and_new(self) -> None:
        song_old, suf_old = extract_cr_suffix("aurora_ascent_cr_20261224_200005_2kpnr_t01.flp")
        self.assertEqual(song_old, "aurora_ascent")
        self.assertEqual(suf_old, "_cr_20261224_200005_2kpnr_t01")

        song_new, suf_new = extract_cr_suffix("glass_cathedral_cr_20261229_051500_abc123_t02_r2_report.md")
        self.assertEqual(song_new, "glass_cathedral")
        self.assertEqual(suf_new, "_cr_20261229_051500_abc123_t02_r2")

    def test_batch_three_tracks_avoid_duplicate_concepts_and_prev_concept(self) -> None:
        batch_archs: set[str] = set()
        batch_concepts: set[str] = set()
        prev_arch: str | None = "classic_uplifting"
        prev_concept: str | None = "solar_horizon"

        chosen_concepts: list[str] = []
        for idx in range(1, 4):
            seed = main.derive_seed("20261229_051500_test01", idx, 0)
            arch, _ = select_arrangement_archetype(
                {},
                seed=seed,
                exclude_archetypes=batch_archs,
                prev_archetype=prev_arch,
            )
            concept, _ = select_track_concept(
                arch["id"],
                seed=seed,
                exclude_concepts=batch_concepts | {"solar_horizon"},
                prev_concept=prev_concept,
            )
            self.assertNotEqual(concept["id"], prev_concept)
            self.assertNotIn(concept["id"], batch_concepts)
            batch_archs.add(arch["id"])
            batch_concepts.add(concept["id"])
            prev_arch = arch["id"]
            prev_concept = concept["id"]
            chosen_concepts.append(concept["id"])

        self.assertEqual(len(set(chosen_concepts)), 3)
        self.assertNotEqual(chosen_concepts[0], "solar_horizon")

    def test_three_track_generation_creates_distinct_titles_flp_titles_and_reports(self) -> None:
        manifest_data, manifest_trace = main.load_manifest_with_trace(main.MANIFEST_PATH)
        old_key = os.environ.pop("GEMINI_API_KEY", None)
        old_dsp = os.environ.pop("GEMINI_API_KEY_DSP", None)
        try:
            with tempfile.TemporaryDirectory() as td:
                wd = pathlib.Path(td)
                batch_archs: set[str] = set()
                batch_concepts: set[str] = set()
                prev_arch: str | None = None
                prev_concept: str | None = None
                prev_timbre: str | None = None
                recent_structs: list[dict] = []

                titles: list[str] = []
                filenames: list[str] = []
                for idx in range(1, 4):
                    seed = main.derive_seed("20261229_051500_batch", idx, 0)
                    arch, _ = select_arrangement_archetype(
                        {},
                        seed=seed,
                        exclude_archetypes=batch_archs,
                        prev_archetype=prev_arch,
                    )
                    concept, _ = select_track_concept(
                        arch["id"],
                        seed=seed,
                        exclude_concepts=batch_concepts,
                        prev_concept=prev_concept,
                    )
                    stem = f"{concept['slug']}_cr_20261229_051500_batch_t{idx:02d}"
                    flp_path, report_meta, json_path = main.run_generator(
                        take_idx=idx,
                        seed=seed,
                        manifest_data=manifest_data,
                        manifest_trace=manifest_trace,
                        work_dir=wd,
                        stem_override=stem,
                        reference_structures=recent_structs,
                        prev_main_lead_timbre=prev_timbre,
                        exclude_archetypes=batch_archs,
                        prev_archetype=prev_arch,
                        concept=concept,
                        exclude_concepts=batch_concepts,
                        prev_concept=prev_concept,
                    )
                    self.assertTrue(flp_path.is_file())
                    self.assertTrue(json_path.is_file())
                    proj = json.loads(json_path.read_text(encoding="utf-8"))
                    val = validate_flp(flp_path)
                    self.assertTrue(val["valid"], f"validate_flp failed: {val['errors']}")

                    # Real-object inspection via analyze_flp.py
                    flp_info = analyze_flp(flp_path)
                    self.assertEqual(flp_info["header"]["project_title"], concept["title"])
                    self.assertEqual(proj["meta"]["title"], concept["title"])
                    self.assertIn("fallback", report_meta["generation_mode"].lower())
                    self.assertTrue(report_meta["fallback_reason"])

                    # Report verification
                    report_md = build_report_md(
                        stem,
                        proj,
                        val,
                        report_meta["generation_mode"],
                        report_meta=report_meta,
                    )
                    self.assertIn(concept["title"], report_md)
                    self.assertIn(concept["id"], report_md)
                    self.assertIn(concept["scene"], report_md)
                    self.assertIn(arch["id"], report_md)
                    self.assertIn("適用Manifestルールキー", report_md)
                    self.assertIn("fallback_reason", report_md)

                    titles.append(concept["title"])
                    filenames.append(flp_path.name)
                    batch_archs.add(arch["id"])
                    batch_concepts.add(concept["id"])
                    prev_arch = arch["id"]
                    prev_concept = concept["id"]
                    prev_timbre = report_meta["main_lead_timbre"]
                    recent_structs.append(compute_structure_signature(proj, flp_stats=val["stats"]))

                self.assertEqual(len(set(titles)), 3)
                self.assertEqual(len(set(filenames)), 3)
                for fn in filenames:
                    self.assertNotIn("aurora_ascent", fn)
        finally:
            if old_key is not None:
                os.environ["GEMINI_API_KEY"] = old_key
            if old_dsp is not None:
                os.environ["GEMINI_API_KEY_DSP"] = old_dsp


if __name__ == "__main__":
    unittest.main()
