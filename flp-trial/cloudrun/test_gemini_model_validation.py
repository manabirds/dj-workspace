"""Tests for Gemini model name validation and fallback logging."""
from __future__ import annotations

import contextlib
import io
import json
import os
import pathlib
import sys
import unittest
from unittest import mock

CLOUDRUN_DIR = pathlib.Path(__file__).resolve().parent
ROOT = CLOUDRUN_DIR.parents[1]
sys.path.insert(0, str(CLOUDRUN_DIR))
sys.path.insert(0, str(ROOT / "flp-builder" / "scripts"))

import main as cloudrun_main  # noqa: E402


class GeminiModelValidationTest(unittest.TestCase):
    def test_valid_and_normalized_models(self) -> None:
        self.assertEqual(
            cloudrun_main.validate_gemini_model_name(None),
            ("gemini-3.5-flash-lite", ""),
        )
        self.assertEqual(
            cloudrun_main.validate_gemini_model_name(""),
            ("gemini-3.5-flash-lite", ""),
        )
        self.assertEqual(
            cloudrun_main.validate_gemini_model_name("gemini-3.5-flash-lite"),
            ("gemini-3.5-flash-lite", ""),
        )
        self.assertEqual(
            cloudrun_main.validate_gemini_model_name("models/gemini-3.5-flash-lite"),
            ("gemini-3.5-flash-lite", ""),
        )

    def test_rejects_disallowed_characters(self) -> None:
        bad_cases = [
            ("gemini-3.5-flash-lite MANIFEST_COMMIT=74da6b5", "contains_whitespace"),
            ("gemini-3.5-flash-lite\n", "contains_whitespace"),
            ('"gemini-3.5-flash-lite"', "contains_disallowed_character"),
            ("gemini-3.5-flash-lite?key=1", "contains_disallowed_character"),
            ("models/models/gemini-3.5-flash-lite", "invalid_model_format"),
            ("models/", "invalid_model_format"),
        ]
        for raw, expected_err in bad_cases:
            model, err = cloudrun_main.validate_gemini_model_name(raw)
            self.assertEqual(model, "", msg=f"expected empty model for {raw!r}")
            self.assertEqual(err, expected_err, msg=f"unexpected err for {raw!r}")

    def test_generate_track_logs_actual_invalid_model_without_calling_api(self) -> None:
        base_project = json.loads(
            (ROOT / "flp-builder" / "projects" / "solaris_uplift_v13.json").read_text(encoding="utf-8")
        )
        bad_value = "gemini-3.5-flash-lite MANIFEST_COMMIT=74da6b5"
        buf = io.StringIO()
        with mock.patch.dict(
            os.environ,
            {"GEMINI_API_KEY": "dummy-key", "GEMINI_MODEL": bad_value},
            clear=False,
        ):
            with contextlib.redirect_stdout(buf):
                _, source_mode, fallback_reason = cloudrun_main.generate_track_json_with_gemini(
                    index=1,
                    base_project=base_project,
                    seed=12345,
                )

        self.assertTrue(source_mode.startswith("Structured Variation Fallback ("), source_mode)
        self.assertNotIn("Aurora Ascent", source_mode)
        self.assertIn("invalid_gemini_model: contains_whitespace", fallback_reason)
        self.assertIn(repr(bad_value), fallback_reason)
        self.assertIn(repr(bad_value), buf.getvalue())


if __name__ == "__main__":
    unittest.main()
