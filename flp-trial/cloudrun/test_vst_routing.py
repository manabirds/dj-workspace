"""Unit and single-variable A/B tests for dynamic VST routing and FL stock fallback."""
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

import vst_router  # noqa: E402
from review import build_report_md  # noqa: E402


class TestVstRouting(unittest.TestCase):
    def _write_inventory(self, path: pathlib.Path, plugins: list[dict]) -> None:
        path.write_text(
            json.dumps({"total": len(plugins), "plugins": plugins}, ensure_ascii=False),
            encoding="utf-8",
        )

    def test_cloudrun_missing_inventory_falls_back_to_fl_stock(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            missing_inv = pathlib.Path(td) / "nonexistent_vst_inventory.json"
            res = vst_router.resolve_batch_vst_routing(
                inventory_path=missing_inv,
                presets_dir=pathlib.Path(td),
                require_fst_for_flp=True,
            )
            self.assertFalse(res["inventory_available"])
            self.assertEqual(res["inventory_reason"], "no_vst_inventory")
            self.assertEqual(res["verified_count"], 0)
            self.assertEqual(res["roles"]["main_lead"]["selected_plugin"], "Sytrus_Lead_FatSaw.fst")
            self.assertEqual(res["roles"]["main_lead"]["selected_source"], "fl_stock_fallback")
            self.assertTrue(res["roles"]["main_lead"]["fallback_used"])
            self.assertEqual(res["roles"]["fx_reverb"]["selected_plugin"], "Fruity Reeverb 2")

    def test_single_variable_ab_odin2_verified_vs_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = pathlib.Path(td)
            inv_path = td_path / "vst_inventory.json"
            presets_dir = td_path / "presets"
            presets_dir.mkdir()
            (presets_dir / "Odin2_Lead.fst").write_bytes(b"FLhd\x06\x00\x00\x00")

            self._write_inventory(
                inv_path,
                [
                    {
                        "name": "Odin2",
                        "format": "VST3",
                        "probe_status": "verified",
                        "is_instrument": True,
                        "is_effect": False,
                        "parameter_count": 259,
                        "audio_render_ok": True,
                    },
                    {
                        "name": "Surge XT",
                        "format": "VST3",
                        "probe_status": "load_failed",
                        "is_instrument": None,
                        "is_effect": None,
                        "audio_render_ok": False,
                    },
                ],
            )

            # A: Baseline (VST disabled -> FL stock)
            with mock.patch.dict(os.environ, {"VST_FORCE_DISABLE": "1"}):
                res_a = vst_router.resolve_batch_vst_routing(
                    inventory_path=inv_path,
                    presets_dir=presets_dir,
                    require_fst_for_flp=True,
                )
            self.assertFalse(res_a["inventory_available"])
            self.assertEqual(res_a["roles"]["main_lead"]["selected_plugin"], "Sytrus_Lead_FatSaw.fst")
            self.assertTrue(res_a["roles"]["main_lead"]["fallback_used"])

            # B: Single-variable VST (Odin2 only, verified + .fst wrapper present)
            with mock.patch.dict(os.environ, {"VST_ALLOW_ONLY": "Odin2"}, clear=False):
                os.environ.pop("VST_FORCE_DISABLE", None)
                res_b = vst_router.resolve_batch_vst_routing(
                    inventory_path=inv_path,
                    presets_dir=presets_dir,
                    require_fst_for_flp=True,
                )
            self.assertTrue(res_b["inventory_available"])
            self.assertEqual(res_b["verified_plugins"], ["Odin2"])
            self.assertEqual(res_b["roles"]["main_lead"]["selected_plugin"], "Odin2")
            self.assertEqual(res_b["roles"]["main_lead"]["selected_preset"], "Odin2_Lead.fst")
            self.assertEqual(res_b["roles"]["main_lead"]["selected_source"], "verified_vst3")
            self.assertFalse(res_b["roles"]["main_lead"]["fallback_used"])
            # Unverified Surge XT must fall back to FL stock
            self.assertTrue(res_b["roles"]["sub_lead"]["fallback_used"])
            self.assertEqual(res_b["roles"]["sub_lead"]["selected_plugin"], "Sytrus_Lead_Solist.fst")

            # B2: Without .fst wrapper in presets_dir, Odin2 safely falls back to FL stock
            empty_presets = td_path / "empty_presets"
            empty_presets.mkdir()
            res_b2 = vst_router.resolve_batch_vst_routing(
                inventory_path=inv_path,
                presets_dir=empty_presets,
                require_fst_for_flp=True,
            )
            self.assertTrue(res_b2["roles"]["main_lead"]["fallback_used"])
            self.assertIn("no_fst_wrapper_for_Odin2", res_b2["roles"]["main_lead"]["fallback_reason"])

    def test_report_includes_vst_routing_section(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            res = vst_router.resolve_batch_vst_routing(inventory_path=pathlib.Path(td) / "missing.json")
        md = build_report_md(
            "vst_test",
            {"meta": {"bpm": 138, "key": "Am"}, "channels": [], "patterns": [], "arrangement": {}},
            {"valid": True, "stats": {"bpm": 138, "tempos": [138], "tempo_consistent": True, "channels": 0}},
            "test",
            report_meta={"vst_routing": res},
        )
        self.assertIn("VSTインベントリ & 動的ルーティング検証", md)
        self.assertIn("fl_stock_fallback", md)
        self.assertIn("Fruity Reeverb 2", md)


if __name__ == "__main__":
    unittest.main()
