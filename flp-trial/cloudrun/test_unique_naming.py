"""Unit tests for execution-unique naming, Drive collision avoidance, and report MD5/execution_id integrity."""
from __future__ import annotations

import datetime
import hashlib
import io
import json
import os
import pathlib
import re
import sys
import tempfile
import unittest
from unittest import mock

CLOUDRUN_DIR = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(CLOUDRUN_DIR))

import main  # noqa: E402


class _FakeDriveFiles:
    def __init__(self) -> None:
        self.files: list[dict] = []
        self._seq = 0

    def list(self, q: str = "", fields: str = "", pageSize: int = 10):
        name_match = re.search(r"name = '([^']+)'", q)
        parent_match = re.search(r"'([^']+)' in parents", q)
        target_name = name_match.group(1).replace("\\'", "'") if name_match else None
        target_parent = parent_match.group(1) if parent_match else None

        matched = [
            f for f in self.files
            if (target_name is None or f["name"] == target_name)
            and (target_parent is None or target_parent in f["parents"])
            and not f.get("trashed", False)
        ]

        class _Exec:
            def execute(self_inner):
                return {"files": [{"id": f["id"], "name": f["name"]} for f in matched[:pageSize]]}

        return _Exec()

    def create(self, body: dict, media_body=None, fields: str = ""):
        self._seq += 1
        fid = f"fake_id_{self._seq}"
        content = b""
        if media_body is not None:
            if hasattr(media_body, "_fd"):
                media_body._fd.seek(0)
                content = media_body._fd.read()
            elif hasattr(media_body, "filename"):
                content = pathlib.Path(media_body.filename()).read_bytes()
        entry = {
            "id": fid,
            "name": body["name"],
            "parents": list(body.get("parents", [])),
            "trashed": False,
            "content": content,
        }
        self.files.append(entry)

        class _Exec:
            def execute(self_inner):
                return {"id": fid, "name": body["name"], "webViewLink": f"https://drive.test/{fid}"}

        return _Exec()

    def update(self, fileId: str, media_body=None):
        for f in self.files:
            if f["id"] == fileId and media_body is not None and hasattr(media_body, "_fd"):
                media_body._fd.seek(0)
                f["content"] = media_body._fd.read()

        class _Exec:
            def execute(self_inner):
                return {"id": fileId}

        return _Exec()

    def get_media(self, fileId: str):
        for f in self.files:
            if f["id"] == fileId:
                return io.BytesIO(f["content"])
        raise FileNotFoundError(fileId)


class _FakeDriveService:
    def __init__(self) -> None:
        self._files = _FakeDriveFiles()

    def files(self) -> _FakeDriveFiles:
        return self._files


class UniqueNamingTest(unittest.TestCase):
    def test_execution_context_differs_across_cloud_run_executions_same_timestamp(self) -> None:
        now = datetime.datetime(2026, 12, 24, 20, 0, 5, tzinfo=main.JST)
        ctx_a = main.build_execution_context(now=now, env={"CLOUD_RUN_EXECUTION": "flp-generator-2kpnr"})
        ctx_b = main.build_execution_context(now=now, env={"CLOUD_RUN_EXECUTION": "flp-generator-9x8yz"})

        self.assertEqual(ctx_a["ts"], "20261224_200005")
        self.assertEqual(ctx_a["execution_id"], "flp-generator-2kpnr")
        self.assertEqual(ctx_a["execution_short"], "2kpnr")
        self.assertEqual(ctx_a["batch_id"], "20261224_200005_2kpnr")

        self.assertEqual(ctx_b["execution_id"], "flp-generator-9x8yz")
        self.assertEqual(ctx_b["execution_short"], "9x8yz")
        self.assertEqual(ctx_b["batch_id"], "20261224_200005_9x8yz")
        self.assertNotEqual(ctx_a["batch_id"], ctx_b["batch_id"])

    def test_execution_context_differs_across_local_runs_same_timestamp(self) -> None:
        now = datetime.datetime(2026, 12, 24, 20, 0, 5, tzinfo=main.JST)
        ctx_a = main.build_execution_context(now=now, env={})
        ctx_b = main.build_execution_context(now=now, env={})
        self.assertNotEqual(ctx_a["batch_id"], ctx_b["batch_id"])
        self.assertTrue(ctx_a["execution_id"].startswith("local-"))

    def test_drive_stem_and_upload_avoid_duplicate_names(self) -> None:
        drive = _FakeDriveService()
        folder_id = "folder_test"
        drive.files().create(body={"name": "aurora_ascent_cr_20261224_200005_2kpnr_t01.flp", "parents": [folder_id]}).execute()

        unique_stem = main.ensure_unique_drive_stem(drive, folder_id, "aurora_ascent_cr_20261224_200005_2kpnr_t01")
        self.assertEqual(unique_stem, "aurora_ascent_cr_20261224_200005_2kpnr_t01_r2")

        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td) / "aurora_ascent_cr_20261224_200005_2kpnr_t01.flp"
            p.write_bytes(b"FLhd_dummy")
            with mock.patch.object(main, "MediaFileUpload", side_effect=lambda path, mimetype, resumable: mock.MagicMock(_fd=io.BytesIO(pathlib.Path(path).read_bytes()))):
                main.upload_to_drive(drive, folder_id, p, "application/octet-stream")

        names = [f["name"] for f in drive.files().files]
        self.assertEqual(len(names), len(set(names)), f"Duplicate names found: {names}")

    def test_two_batches_same_minute_produce_unique_files_and_matching_md5(self) -> None:
        drive = _FakeDriveService()
        folder_id = "folder_handoff"

        with tempfile.TemporaryDirectory() as td:
            work_dir = pathlib.Path(td)

            def fake_media_upload(path, mimetype, resumable=True):
                return mock.MagicMock(_fd=io.BytesIO(pathlib.Path(path).read_bytes()))

            for exec_name in ("flp-generator-sched1", "flp-generator-man2"):
                env_patch = {
                    "CLOUD_RUN_EXECUTION": exec_name,
                    "TRACK_COUNT": "3",
                    "DRIVE_FOLDER_ID": folder_id,
                    "DRIVE_OAUTH_TOKEN_JSON": json.dumps({"token": "x", "refresh_token": "y", "client_id": "z", "client_secret": "w"}),
                }
                with (
                    mock.patch.dict(os.environ, env_patch, clear=False),
                    mock.patch.object(main, "WORK_DIR", work_dir),
                    mock.patch.object(main, "download_fx_presets_from_gcs", return_value=0),
                    mock.patch.object(main, "UserCredentials") as mock_creds,
                    mock.patch.object(main, "build_drive_service", return_value=drive),
                    mock.patch.object(main, "MediaFileUpload", side_effect=fake_media_upload),
                    mock.patch.object(main, "DriveStateStore") as mock_store_cls,
                ):
                    mock_creds.from_authorized_user_info.return_value = mock.MagicMock()
                    mock_store = mock_store_cls.return_value
                    mock_store.load.return_value = []
                    main.main()

            uploaded_names = [f["name"] for f in drive.files().files]
            self.assertEqual(len(uploaded_names), 24)  # 4 files (.mid, .json, _report.md, .flp) x 3 tracks x 2 batches
            self.assertEqual(len(uploaded_names), len(set(uploaded_names)), f"Collision detected: {uploaded_names}")

            by_name = {f["name"]: f["content"] for f in drive.files().files}
            reports = [n for n in uploaded_names if n.endswith("_report.md")]
            self.assertEqual(len(reports), 6)
            for rpt_name in reports:
                rpt_text = by_name[rpt_name].decode("utf-8")
                flp_match = re.search(r"\*\*対象FLP\*\*:\s*`([^`]+)`", rpt_text)
                md5_match = re.search(r"\*\*FLP MD5\*\*:\s*`([0-9a-f]{32})`", rpt_text)
                exec_match = re.search(r"\*\*実行ID \(Execution ID\)\*\*:\s*`([^`]+)`", rpt_text)
                self.assertIsNotNone(flp_match, f"Missing 対象FLP in {rpt_name}")
                self.assertIsNotNone(md5_match, f"Missing FLP MD5 in {rpt_name}")
                self.assertIsNotNone(exec_match, f"Missing 実行ID in {rpt_name}")

                flp_name = flp_match.group(1)
                expected_md5 = hashlib.md5(by_name[flp_name]).hexdigest()
                self.assertEqual(md5_match.group(1), expected_md5, f"MD5 mismatch for {flp_name}")


if __name__ == "__main__":
    unittest.main()
