"""Google Drive Inbox watcher & silent agy CLI runner for dj-workspace."""
from __future__ import annotations

import fnmatch
import io
import json
import logging
from logging.handlers import RotatingFileHandler
import pathlib
import subprocess
import sys
from typing import Any

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

SCOPES = ["https://www.googleapis.com/auth/drive"]
BASE_DIR = pathlib.Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
CREDENTIALS_PATH = BASE_DIR / "credentials.json"
TOKEN_PATH = BASE_DIR / "token.json"
AGY_EXE = r"C:\Users\manab\AppData\Local\agy\bin\agy.EXE"


def setup_logger(log_file: pathlib.Path) -> logging.Logger:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("dj_inbox_watcher")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()

    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    fh = RotatingFileHandler(str(log_file), maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    # pythonw.exe safe: only attach StreamHandler when stdout is available
    if sys.stdout is not None:
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        logger.addHandler(sh)
    return logger


def get_drive_service(logger: logging.Logger) -> Any:
    creds: Credentials | None = None
    if TOKEN_PATH.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except RefreshError as exc:
                logger.error("OAuth token refresh failed (%s). Re-run with python.exe to re-authenticate.", exc)
                raise SystemExit(1) from exc
        else:
            if not CREDENTIALS_PATH.exists():
                logger.error("Missing credentials.json at %s", CREDENTIALS_PATH)
                raise SystemExit(1)
            flow = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS_PATH), SCOPES)
            creds = flow.run_local_server(port=0)
        TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")
    return build("drive", "v3", credentials=creds)


def download_file(service: Any, file_id: str, mime_type: str, dest: pathlib.Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if mime_type == "application/vnd.google-apps.document":
        request = service.files().export_media(fileId=file_id, mimeType="text/plain")
    else:
        request = service.files().get_media(fileId=file_id)
    with io.FileIO(str(dest), "wb") as fh:
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()


def move_file(service: Any, file_id: str, from_folder: str, to_folder: str) -> None:
    service.files().update(
        fileId=file_id,
        addParents=to_folder,
        removeParents=from_folder,
        fields="id, parents",
    ).execute()


def build_agy_prompt(local_md: pathlib.Path, work_dir: str) -> str:
    return (
        f"対象指示書: {local_md}\n"
        f"作業ディレクトリ: {work_dir}\n\n"
        "以下のルールを厳守して自動実行してください:\n"
        "1. 対象指示書を読み、実在するファイルパスを確認して改修・検証・実物照合（reportのPASS表示だけでなく実物との照合）を実施すること。\n"
        "2. 検証通過時のみ git commit / git push を実行すること（コミットメッセージ先頭に [gemini] を付与）。\n"
        "3. Manifest本体の更新は承認制のため、自動更新せず変更案・差分を報告に出力してスキップすること。\n"
        "4. 検証失敗（構文エラー・テスト失敗・実物照合エラー）時は git push を中止し、非ゼロの終了コードで停止すること。\n"
        "5. 認証情報・ログ・一時ファイル・工場バイナリを Git にコミットしないこと。\n"
    )


def main() -> int:
    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    logger = setup_logger(pathlib.Path(cfg["log_file"]))

    inbox_id = cfg["inbox_folder_id"]
    done_id = cfg["done_folder_id"]
    failed_id = cfg["failed_folder_id"]
    pattern = cfg.get("filename_pattern", "*改修指示書*.md")
    work_dir = cfg["work_dir"]
    tmp_dir = pathlib.Path(cfg["local_tmp_dir"])
    dry_run = bool(cfg.get("dry_run", True))

    service = get_drive_service(logger)

    allowed_mimes = {
        "text/markdown",
        "text/plain",
        "application/vnd.google-apps.document",
    }
    query = f"'{inbox_id}' in parents and trashed = false"
    resp = service.files().list(q=query, fields="files(id, name, mimeType)").execute()
    candidates = resp.get("files", [])

    targets = [
        f for f in candidates
        if f.get("mimeType") in allowed_mimes and fnmatch.fnmatch(f.get("name", ""), pattern)
    ]
    if not targets:
        logger.info("No matching instruction files in inbox (%s). Exiting.", pattern)
        return 0

    logger.info("Found %d matching file(s) (dry_run=%s).", len(targets), dry_run)
    for f in targets:
        fid = f["id"]
        fname = f["name"]
        fmime = f["mimeType"]
        local_name = f"{fid[:6]}_{fname}"
        if not local_name.lower().endswith(".md"):
            local_name += ".md"
        local_path = tmp_dir / local_name

        download_file(service, fid, fmime, local_path)
        logger.info("Downloaded: %s -> %s", fname, local_path)
        prompt = build_agy_prompt(local_path, work_dir)

        if dry_run:
            logger.info("[DRY_RUN] Prompt prepared for %s:\n%s", fname, prompt)
            continue

        try:
            proc = subprocess.run(
                [AGY_EXE, "-p", prompt, "--dangerously-skip-permissions"],
                cwd=work_dir,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=1200,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            fl_check = subprocess.run(
                ["tasklist", "/NH", "/FI", "IMAGENAME eq FL*"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            fl_procs = [
                line.strip()
                for line in fl_check.stdout.splitlines()
                if line.strip() and "No tasks are running" not in line and "情報:" not in line
            ]
            logger.error(
                "agy timed out after 1200s for %s; moving to failed. Active FL processes: %s",
                fname,
                fl_procs if fl_procs else "none",
            )
            move_file(service, fid, inbox_id, failed_id)
            continue

        logger.info("agy exit=%d for %s", proc.returncode, fname)
        if proc.stdout:
            logger.info("agy stdout:\n%s", proc.stdout[-2000:])
        if proc.stderr:
            logger.warning("agy stderr:\n%s", proc.stderr[-2000:])

        if proc.returncode == 0:
            move_file(service, fid, inbox_id, done_id)
            logger.info("Moved %s to done (%s).", fname, done_id)
            if bool(cfg.get("auto_redeploy_cloudrun", True)):
                redeploy_script = pathlib.Path(work_dir) / "flp-trial" / "cloudrun" / "redeploy.ps1"
                if redeploy_script.is_file():
                    logger.info("Checking Cloud Run auto-redeploy (-IfChanged)...")
                    rd_proc = subprocess.run(
                        [
                            "powershell",
                            "-NoProfile",
                            "-ExecutionPolicy",
                            "Bypass",
                            "-File",
                            str(redeploy_script),
                            "-IfChanged",
                        ],
                        cwd=work_dir,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        check=False,
                        timeout=900,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    logger.info("Auto-redeploy exit=%d\n%s", rd_proc.returncode, (rd_proc.stdout or "")[-1500:])
                    if rd_proc.returncode != 0:
                        logger.error("Auto-redeploy stderr:\n%s", (rd_proc.stderr or "")[-1500:])
        else:
            move_file(service, fid, inbox_id, failed_id)
            logger.error("Moved %s to failed (%s) due to non-zero exit.", fname, failed_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
