"""Unit tests for dynamic Manifest loader and Cloud Run batch snapshot consistency."""
from __future__ import annotations

import hashlib
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

CLOUDRUN_DIR = pathlib.Path(__file__).resolve().parent
ROOT_DIR = CLOUDRUN_DIR.parents[1]
sys.path.insert(0, str(CLOUDRUN_DIR))

import main  # noqa: E402
import manifest_loader  # noqa: E402
from review import build_report_md  # noqa: E402


BUNDLED_MANIFEST_PATH = ROOT_DIR / "flp-builder" / "manifests" / "papirun_generation_manifest.json"


def _make_valid_manifest_bytes(version: str = "0.56.0") -> bytes:
    doc = {
        "version": version,
        "defaults": {"bpm_range": [136, 140]},
        "rhythm_and_bass_rules": {"kick": {"velocity": 127}},
        "lead_rules": {"layers": []},
        "filter_rules": {"curve": "exponential"},
    }
    return json.dumps(doc, ensure_ascii=False, indent=2).encode("utf-8")


class _FakeResponse:
    def __init__(self, payload: bytes):
        self._payload = payload

    def read(self) -> bytes:
        return self._payload

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


class ManifestLoaderTest(unittest.TestCase):
    def test_github_dynamic_fetch_success(self) -> None:
        remote_bytes = _make_valid_manifest_bytes("0.56.0")
        expected_sha256 = hashlib.sha256(remote_bytes).hexdigest()[:12]
        commit_sha = "fa06847c398ea9f37e034221078ccc90683c928d"
        commits_payload = json.dumps([{"sha": commit_sha}]).encode("utf-8")

        def fake_urlopen(req, timeout=10.0):
            url = req.full_url
            if "api.github.com" in url:
                return _FakeResponse(commits_payload)
            if "raw.githubusercontent.com" in url:
                self.assertIn(commit_sha, url)
                return _FakeResponse(remote_bytes)
            raise AssertionError(f"Unexpected URL: {url}")

        with mock.patch.dict(os.environ, {"MANIFEST_SOURCE_MODE": "github"}, clear=False):
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                data, trace = manifest_loader.load_manifest_with_trace(BUNDLED_MANIFEST_PATH)

        self.assertEqual(data["version"], "0.56.0")
        self.assertEqual(trace["manifest_source"], "github")
        self.assertEqual(trace["manifest_version"], "0.56.0")
        self.assertEqual(trace["manifest_commit"], commit_sha)
        self.assertEqual(trace["manifest_sha256"], expected_sha256)
        self.assertEqual(trace["manifest_fallback_reason"], "none")

    def test_gcs_dynamic_fetch_success(self) -> None:
        remote_bytes = _make_valid_manifest_bytes("0.56.0")
        expected_sha256 = hashlib.sha256(remote_bytes).hexdigest()[:12]

        fake_blob = mock.MagicMock()
        fake_blob.download_as_bytes.return_value = remote_bytes
        fake_blob.metadata = {"manifest_commit": "fa06847c398ea9f37e034221078ccc90683c928d"}
        fake_bucket = mock.MagicMock()
        fake_bucket.blob.return_value = fake_blob
        fake_client = mock.MagicMock()
        fake_client.bucket.return_value = fake_bucket
        fake_storage = mock.MagicMock()
        fake_storage.Client.return_value = fake_client

        with mock.patch.dict(
            os.environ,
            {
                "MANIFEST_SOURCE_MODE": "gcs",
                "MANIFEST_GCS_BUCKET": "dj-workspace-flp-assets",
                "MANIFEST_GCS_OBJECT": "manifests/papirun_generation_manifest.json",
            },
            clear=False,
        ):
            data, trace = manifest_loader.load_manifest_with_trace(
                BUNDLED_MANIFEST_PATH,
                storage_module=fake_storage,
            )

        self.assertEqual(data["version"], "0.56.0")
        self.assertEqual(trace["manifest_source"], "gcs")
        self.assertEqual(trace["manifest_version"], "0.56.0")
        self.assertEqual(trace["manifest_sha256"], expected_sha256)
        self.assertEqual(trace["manifest_fallback_reason"], "none")

    def test_timeout_and_404_fallback_to_bundled(self) -> None:
        bundled_raw = BUNDLED_MANIFEST_PATH.read_bytes()
        bundled_version = json.loads(bundled_raw.decode("utf-8"))["version"]
        bundled_sha256 = hashlib.sha256(bundled_raw).hexdigest()[:12]

        # 1) TimeoutError
        with mock.patch.dict(os.environ, {"MANIFEST_SOURCE_MODE": "github"}, clear=False):
            with mock.patch("urllib.request.urlopen", side_effect=TimeoutError("timed out")):
                data_t, trace_t = manifest_loader.load_manifest_with_trace(BUNDLED_MANIFEST_PATH)

        self.assertEqual(data_t["version"], bundled_version)
        self.assertEqual(trace_t["manifest_source"], "bundled_fallback")
        self.assertEqual(trace_t["manifest_version"], bundled_version)
        self.assertEqual(trace_t["manifest_sha256"], bundled_sha256)
        self.assertIn("TimeoutError", trace_t["manifest_fallback_reason"])

        # 2) HTTP 404
        err_404 = urllib.error.HTTPError(
            url="https://raw.githubusercontent.com/manabirds/dj-workspace/main/flp-builder/manifests/papirun_generation_manifest.json",
            code=404,
            msg="Not Found",
            hdrs=None,  # type: ignore[arg-type]
            fp=io.BytesIO(b"404"),
        )
        with mock.patch.dict(os.environ, {"MANIFEST_SOURCE_MODE": "github"}, clear=False):
            with mock.patch("urllib.request.urlopen", side_effect=err_404):
                data_404, trace_404 = manifest_loader.load_manifest_with_trace(BUNDLED_MANIFEST_PATH)

        self.assertEqual(data_404["version"], bundled_version)
        self.assertEqual(trace_404["manifest_source"], "bundled_fallback")
        self.assertEqual(trace_404["manifest_sha256"], bundled_sha256)
        self.assertIn("HTTPError", trace_404["manifest_fallback_reason"])

    def test_invalid_json_and_schema_fallback_to_bundled(self) -> None:
        bundled_raw = BUNDLED_MANIFEST_PATH.read_bytes()
        bundled_version = json.loads(bundled_raw.decode("utf-8"))["version"]
        bundled_sha256 = hashlib.sha256(bundled_raw).hexdigest()[:12]

        # 1) Broken JSON
        with mock.patch.dict(os.environ, {"MANIFEST_SOURCE_MODE": "github"}, clear=False):
            with mock.patch("urllib.request.urlopen", return_value=_FakeResponse(b"{broken json")):
                data_bad, trace_bad = manifest_loader.load_manifest_with_trace(BUNDLED_MANIFEST_PATH)

        self.assertEqual(data_bad["version"], bundled_version)
        self.assertEqual(trace_bad["manifest_source"], "bundled_fallback")
        self.assertEqual(trace_bad["manifest_sha256"], bundled_sha256)
        self.assertIn("ManifestValidationError", trace_bad["manifest_fallback_reason"])

        # 2) Valid JSON but missing required sections
        incomplete = json.dumps({"version": "9.9.9"}).encode("utf-8")
        with mock.patch.dict(os.environ, {"MANIFEST_SOURCE_MODE": "github"}, clear=False):
            with mock.patch("urllib.request.urlopen", return_value=_FakeResponse(incomplete)):
                data_inc, trace_inc = manifest_loader.load_manifest_with_trace(BUNDLED_MANIFEST_PATH)

        self.assertEqual(data_inc["version"], bundled_version)
        self.assertEqual(trace_inc["manifest_source"], "bundled_fallback")
        self.assertIn("Missing required sections", trace_inc["manifest_fallback_reason"])

    def test_batch_three_tracks_share_single_manifest_snapshot(self) -> None:
        remote_v1 = _make_valid_manifest_bytes("0.56.0")
        remote_v2 = _make_valid_manifest_bytes("0.57.0")
        expected_sha = hashlib.sha256(remote_v1).hexdigest()[:12]
        commit_sha = "fa06847c398ea9f37e034221078ccc90683c928d"

        fetch_count = {"raw": 0}

        def fake_urlopen(req, timeout=10.0):
            url = req.full_url
            if "api.github.com" in url:
                return _FakeResponse(json.dumps([{"sha": commit_sha}]).encode("utf-8"))
            fetch_count["raw"] += 1
            return _FakeResponse(remote_v1 if fetch_count["raw"] == 1 else remote_v2)

        with mock.patch.dict(os.environ, {"MANIFEST_SOURCE_MODE": "github"}, clear=False):
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                manifest_data, manifest_trace = main.load_manifest_with_trace(BUNDLED_MANIFEST_PATH)

        # Even if remote changes later, batch holds one snapshot
        with tempfile.TemporaryDirectory() as tmpdir:
            work_dir = pathlib.Path(tmpdir)
            traces = []
            reports = []
            for take_idx in (1, 2, 3):
                seed = main.derive_seed("20261224_1825", take_idx, 0)
                flp_path, report_meta, json_path = main.run_generator(
                    take_idx=take_idx,
                    seed=seed,
                    manifest_data=manifest_data,
                    manifest_trace=manifest_trace,
                    work_dir=work_dir,
                    stem_override=f"test_t{take_idx:02d}",
                )
                self.assertTrue(flp_path.exists())
                project_data = json.loads(json_path.read_text(encoding="utf-8"))
                validation = main.validate_flp(flp_path)
                report_md = build_report_md(
                    f"test_t{take_idx:02d}",
                    project_data,
                    validation,
                    report_meta.get("generation_mode", "unknown"),
                    report_meta=report_meta,
                )
                traces.append((
                    report_meta["manifest_source"],
                    report_meta["manifest_version"],
                    report_meta["manifest_commit"],
                    report_meta["manifest_sha256"],
                    report_meta["manifest_fallback_reason"],
                ))
                reports.append(report_md)

        self.assertEqual(fetch_count["raw"], 1)
        self.assertEqual(len(set(traces)), 1)
        self.assertEqual(traces[0], ("github", "0.56.0", commit_sha, expected_sha, "none"))
        for rpt in reports:
            self.assertIn("- **manifest_source**: github", rpt)
            self.assertIn("- **manifest_version**: 0.56.0", rpt)
            self.assertIn(f"- **manifest_commit**: {commit_sha}", rpt)
            self.assertIn(f"- **manifest_sha256**: {expected_sha}", rpt)
            self.assertIn("- **manifest_fallback_reason**: none", rpt)


if __name__ == "__main__":
    unittest.main(verbosity=2)
