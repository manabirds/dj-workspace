"""Dynamic Manifest loader for Cloud Run FLP generator with bundled fallback."""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import urllib.error
import urllib.request
from typing import Any

DEFAULT_GITHUB_REPO = "manabirds/dj-workspace"
DEFAULT_GITHUB_REF = "main"
DEFAULT_GITHUB_PATH = "flp-builder/manifests/papirun_generation_manifest.json"
DEFAULT_GCS_OBJECT = "manifests/papirun_generation_manifest.json"
DEFAULT_TIMEOUT_SEC = 10.0

REQUIRED_MANIFEST_SECTIONS = (
    "version",
    "defaults",
    "rhythm_and_bass_rules",
    "lead_rules",
    "filter_rules",
)


class ManifestValidationError(ValueError):
    """Raised when fetched manifest JSON fails lightweight schema validation."""


def validate_manifest_bytes(raw: bytes) -> tuple[dict[str, Any], str]:
    """Parse raw manifest bytes and validate required version and top-level sections.

    Returns (parsed_dict, version_str).
    """
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ManifestValidationError(f"UTF-8 decode failed: {exc}") from exc

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ManifestValidationError(f"Invalid JSON: {exc}") from exc

    if not isinstance(data, dict):
        raise ManifestValidationError(f"Manifest root must be JSON object, got {type(data).__name__}")

    version = data.get("version")
    if not isinstance(version, str) or not version.strip():
        raise ManifestValidationError("Missing or empty 'version' key")

    missing = [key for key in REQUIRED_MANIFEST_SECTIONS if key not in data]
    if missing:
        raise ManifestValidationError(f"Missing required sections: {', '.join(missing)}")

    return data, version.strip()


def _format_exception_summary(exc: BaseException) -> str:
    msg = str(exc).strip().replace("\n", " ")
    if len(msg) > 200:
        msg = msg[:197] + "..."
    return f"{type(exc).__name__}: {msg}" if msg else type(exc).__name__


def _build_github_headers(token: str) -> dict[str, str]:
    headers = {
        "User-Agent": "dj-workspace-flp-generator/1.0",
        "Accept": "application/vnd.github.v3+json",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _fetch_from_github(timeout: float) -> tuple[bytes, str]:
    """Fetch manifest raw bytes and commit SHA from GitHub."""
    repo = os.environ.get("MANIFEST_GITHUB_REPO", DEFAULT_GITHUB_REPO).strip() or DEFAULT_GITHUB_REPO
    ref = os.environ.get("MANIFEST_GITHUB_REF", DEFAULT_GITHUB_REF).strip() or DEFAULT_GITHUB_REF
    path = os.environ.get("MANIFEST_GITHUB_PATH", DEFAULT_GITHUB_PATH).strip().lstrip("/") or DEFAULT_GITHUB_PATH
    raw_url_override = os.environ.get("MANIFEST_RAW_URL", "").strip()
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    headers = _build_github_headers(token)

    commit_sha = "unknown"
    if not raw_url_override:
        commits_url = (
            f"https://api.github.com/repos/{repo}/commits"
            f"?path={path}&sha={ref}&per_page=1"
        )
        try:
            req = urllib.request.Request(commits_url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                commits = json.loads(resp.read().decode("utf-8"))
                if isinstance(commits, list) and commits and isinstance(commits[0], dict):
                    sha = str(commits[0].get("sha", "")).strip()
                    if sha:
                        commit_sha = sha
        except Exception:
            # Non-fatal: raw fetch can still proceed against ref with commit_sha="unknown"
            commit_sha = "unknown"

    fetch_ref = commit_sha if commit_sha != "unknown" else ref
    raw_url = raw_url_override or f"https://raw.githubusercontent.com/{repo}/{fetch_ref}/{path}"

    raw_headers = {"User-Agent": "dj-workspace-flp-generator/1.0"}
    if token:
        raw_headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(raw_url, headers=raw_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    return raw, commit_sha


def _fetch_from_gcs(timeout: float, storage_module: Any = None) -> tuple[bytes, str]:
    """Fetch manifest raw bytes from a private GCS bucket."""
    if storage_module is None:
        from google.cloud import storage as gcs_storage  # type: ignore[import-untyped]

        storage_module = gcs_storage

    bucket_name = os.environ.get("MANIFEST_GCS_BUCKET", "").strip()
    if not bucket_name:
        raise ValueError("MANIFEST_GCS_BUCKET is not set")
    object_name = os.environ.get("MANIFEST_GCS_OBJECT", DEFAULT_GCS_OBJECT).strip() or DEFAULT_GCS_OBJECT

    client = storage_module.Client()
    bucket = client.bucket(bucket_name)
    blob = bucket.blob(object_name)
    raw = blob.download_as_bytes(timeout=timeout)
    commit_sha = "unknown"
    metadata = getattr(blob, "metadata", None)
    if isinstance(metadata, dict) and metadata.get("manifest_commit"):
        commit_sha = str(metadata["manifest_commit"]).strip() or "unknown"
    return raw, commit_sha


def load_manifest_with_trace(
    bundled_manifest_path: pathlib.Path,
    storage_module: Any = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Load latest Manifest dynamically (github or gcs) with safe fallback to bundled file.

    Returns (manifest_data, trace_dict) and emits a structured JSON log line to stdout.
    """
    expected_version = os.environ.get("EXPECTED_MANIFEST_VERSION", "").strip()
    source_mode = os.environ.get("MANIFEST_SOURCE_MODE", "github").strip().lower() or "github"
    timeout_raw = os.environ.get("MANIFEST_FETCH_TIMEOUT_SEC", str(DEFAULT_TIMEOUT_SEC)).strip()
    try:
        timeout = max(1.0, float(timeout_raw))
    except ValueError:
        timeout = DEFAULT_TIMEOUT_SEC

    manifest_source = "bundled_fallback"
    manifest_commit = os.environ.get("MANIFEST_COMMIT", "unknown").strip() or "unknown"
    manifest_fallback_reason = "none"
    raw: bytes | None = None
    data: dict[str, Any] | None = None
    actual_version = "unknown"

    if source_mode in ("github", "gcs"):
        try:
            if source_mode == "github":
                raw, fetched_commit = _fetch_from_github(timeout=timeout)
            else:
                raw, fetched_commit = _fetch_from_gcs(timeout=timeout, storage_module=storage_module)

            data, actual_version = validate_manifest_bytes(raw)
            manifest_source = source_mode
            manifest_commit = fetched_commit or "unknown"
            manifest_fallback_reason = "none"
        except Exception as exc:
            manifest_fallback_reason = _format_exception_summary(exc)
            print(
                f"[WARN] Dynamic manifest fetch failed (mode={source_mode}), "
                f"falling back to bundled manifest: {manifest_fallback_reason}"
            )
            raw = None
            data = None
    elif source_mode in ("bundled", "bundled_fallback"):
        manifest_fallback_reason = f"configured_mode:{source_mode}"
    else:
        manifest_fallback_reason = f"unsupported_source_mode:{source_mode}"
        print(f"[WARN] Unsupported MANIFEST_SOURCE_MODE={source_mode}, falling back to bundled manifest")

    if raw is None or data is None:
        raw = bundled_manifest_path.read_bytes()
        data, actual_version = validate_manifest_bytes(raw)
        manifest_source = "bundled_fallback"
        manifest_commit = os.environ.get("MANIFEST_COMMIT", "unknown").strip() or "unknown"

    sha256_12 = hashlib.sha256(raw).hexdigest()[:12]

    if not expected_version:
        manifest_match = "UNSPECIFIED"
    elif actual_version == expected_version:
        manifest_match = "MATCH"
    else:
        manifest_match = f"WARN_MISMATCH(expected={expected_version},actual={actual_version})"
        print(f"[WARN] MANIFEST_VERSION_{manifest_match} source={manifest_source}")

    trace = {
        "manifest_path": str(bundled_manifest_path) if manifest_source == "bundled_fallback" else f"{manifest_source}://{DEFAULT_GITHUB_PATH}",
        "manifest_source": manifest_source,
        "manifest_version": actual_version,
        "manifest_commit": manifest_commit,
        "manifest_sha256": sha256_12,
        "manifest_sha256_12": sha256_12,
        "manifest_fallback_reason": manifest_fallback_reason,
        "manifest_match": manifest_match,
    }
    print(json.dumps({
        "event": "manifest_loaded",
        "manifest_source": manifest_source,
        "manifest_version": actual_version,
        "manifest_commit": manifest_commit,
        "manifest_sha256": sha256_12,
        "manifest_fallback_reason": manifest_fallback_reason,
    }, ensure_ascii=False))
    return data, trace
