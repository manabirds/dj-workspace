"""Sample reference audit, auto-remediation, and safe unattended render guard for FLP files.

Prevents FL Studio (FL64.exe /R /Ewav) from blocking unattended batch exports with
modal "missing sample" alert popups by verifying all referenced audio samples before
opening/rendering an .flp.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import struct
import subprocess
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from build_flp import (  # noqa: E402
    EID_CHANNEL_NAME,
    EID_LOOP_ACTIVE,
    EID_NEW_CHANNEL,
    EID_PLAYLIST_ITEMS,
    EID_PLUGIN_NAME,
    EID_SAMPLE_PATH,
    EID_TEMPO,
    parse_flp_events,
    serialize_flp_events,
)

EID_PLUGIN_DATA = 213
AUDIO_EXT_RE = re.compile(
    r"([A-Za-z0-9_%:\\/ .\-()]+\.(?:wav|mp3|ogg|rx2|flac|aif|aiff))",
    re.IGNORECASE,
)

DEFAULT_MANIFEST_PATH = SCRIPT_DIR.parent / "manifests" / "samples_manifest.json"
DEFAULT_FL_FACTORY_CANDIDATES = [
    Path(r"C:\Program Files\Image-Line\FL Studio 2026"),
    Path(r"C:\Program Files\Image-Line\FL Studio 2025"),
    Path(r"C:\Program Files\Image-Line\FL Studio 2024"),
    Path(r"C:\Program Files\Image-Line\FL Studio 21"),
]
DEFAULT_FL_USER_DIR = Path.home() / "Documents" / "Image-Line" / "FL Studio"
VERIFIED_FACTORY_KICK_REL = r"Data\Patches\Packs\Drums\Kicks\FPC 1 Kick.wav"
VERIFIED_FACTORY_KICK_VAR = f"%FLStudioFactoryData%\\{VERIFIED_FACTORY_KICK_REL}"
KNOWN_FACTORY_PREFIX = "%FLStudioFactoryData%"
KNOWN_USER_PREFIX = "%FLStudioUserData%"
JST = timezone(timedelta(hours=9))


def load_samples_manifest(manifest_path: Path | None = None) -> dict[str, Any] | None:
    """Load samples_manifest.json if present (read-only)."""
    path = manifest_path or DEFAULT_MANIFEST_PATH
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return None


def detect_fl_factory_dir(fl_factory_dir: Path | None = None) -> Path | None:
    """Return an existing FL Studio factory data directory on this host, if any."""
    if fl_factory_dir and fl_factory_dir.is_dir():
        return fl_factory_dir
    for cand in DEFAULT_FL_FACTORY_CANDIDATES:
        if cand.is_dir():
            return cand
    return None


def resolve_sample_path_on_host(
    raw_path: str,
    fl_factory_dir: Path | None = None,
    fl_user_dir: Path | None = None,
) -> Path:
    """Expand FL Studio path variables (%FLStudioFactoryData%, %FLStudioUserData%) to a host Path."""
    cleaned = raw_path.strip().rstrip("\x00")
    if cleaned.startswith(KNOWN_FACTORY_PREFIX):
        rel = cleaned[len(KNOWN_FACTORY_PREFIX) :].lstrip("\\/")
        factory = detect_fl_factory_dir(fl_factory_dir)
        if factory:
            return factory / rel
        return Path(cleaned)
    if cleaned.startswith(KNOWN_USER_PREFIX):
        rel = cleaned[len(KNOWN_USER_PREFIX) :].lstrip("\\/")
        user_dir = fl_user_dir or DEFAULT_FL_USER_DIR
        return user_dir / rel
    return Path(cleaned)


def _manifest_index(samples_manifest: dict[str, Any] | None) -> tuple[set[str], set[str], list[Path]]:
    """Build (relative_paths_lower, filenames_lower, roots) from samples_manifest."""
    if not samples_manifest:
        return set(), set(), []
    rels: set[str] = set()
    names: set[str] = set()
    for item in samples_manifest.get("samples", []):
        rel = str(item.get("relative_path", "")).replace("\\", "/").lower()
        fn = str(item.get("filename", "")).lower()
        if rel:
            rels.add(rel)
        if fn:
            names.add(fn)
    roots = [Path(r) for r in samples_manifest.get("roots", [])]
    return rels, names, roots


def extract_flp_sample_references(flp_bytes: bytes) -> list[dict[str, Any]]:
    """Extract all sample file references (EID_SAMPLE_PATH and plugin-embedded paths) from FLP bytes."""
    _, _, events = parse_flp_events(flp_bytes)
    refs: list[dict[str, Any]] = []
    cur_idx = -1
    cur_name = ""
    cur_plugin = ""

    for ev_idx, (eid, val) in enumerate(events):
        if eid == EID_NEW_CHANNEL:
            cur_idx = int.from_bytes(val[:2], "little") if len(val) >= 2 else cur_idx + 1
            cur_name = ""
            cur_plugin = ""
        elif eid == EID_CHANNEL_NAME:
            cur_name = val.decode("utf-16-le", errors="ignore").rstrip("\x00")
        elif eid == EID_PLUGIN_NAME:
            pl = val.decode("utf-16-le", errors="ignore").rstrip("\x00")
            if pl and not cur_plugin:
                cur_plugin = pl
        elif eid == EID_SAMPLE_PATH:
            sp = val.decode("utf-16-le", errors="ignore").rstrip("\x00")
            if sp:
                refs.append(
                    {
                        "event_index": ev_idx,
                        "eid": EID_SAMPLE_PATH,
                        "channel_idx": cur_idx,
                        "channel_name": cur_name,
                        "plugin_name": cur_plugin,
                        "raw_path": sp,
                        "replaceable": True,
                    }
                )
        elif eid == EID_PLUGIN_DATA and len(val) > 16:
            decoded = val.decode("utf-16-le", errors="ignore")
            seen_in_ev: set[str] = set()
            for match in AUDIO_EXT_RE.findall(decoded):
                cand = match.strip()
                if cand in seen_in_ev or len(cand) < 5:
                    continue
                seen_in_ev.add(cand)
                refs.append(
                    {
                        "event_index": ev_idx,
                        "eid": EID_PLUGIN_DATA,
                        "channel_idx": cur_idx,
                        "channel_name": cur_name,
                        "plugin_name": cur_plugin,
                        "raw_path": cand,
                        "replaceable": False,
                    }
                )
    return refs


def check_sample_reference(
    raw_path: str,
    samples_manifest: dict[str, Any] | None = None,
    fl_factory_dir: Path | None = None,
    fl_user_dir: Path | None = None,
) -> dict[str, Any]:
    """Verify whether a referenced sample exists on host disk and/or in samples_manifest."""
    factory_dir = detect_fl_factory_dir(fl_factory_dir)
    resolved = resolve_sample_path_on_host(raw_path, factory_dir, fl_user_dir)
    rels, names, roots = _manifest_index(samples_manifest)
    norm_raw = raw_path.replace("\\", "/").lower()
    basename = Path(norm_raw).name.lower()

    in_manifest = any(norm_raw.endswith(r) for r in rels) or (basename in names and any(
        norm_raw.startswith(str(rt).replace("\\", "/").lower()) for rt in roots
    ))
    is_factory_var = raw_path.startswith(KNOWN_FACTORY_PREFIX)

    # On Windows with FL Studio installed, physical disk existence is authoritative.
    # On Linux/Cloud Run (where FL Studio is not installed and os.name != "nt"),
    # %FLStudioFactoryData% factory presets are allowed if they match known factory paths.
    if factory_dir is not None or os.name == "nt":
        exists_on_disk = resolved.is_file()
        ok = exists_on_disk
        reason = "ok_disk" if ok else "missing_on_disk"
    else:
        exists_on_disk = resolved.is_file()
        if exists_on_disk:
            ok = True
            reason = "ok_disk"
        elif (
            is_factory_var
            and ("Data/Patches/Packs/" in raw_path.replace("\\", "/"))
        ) or (
            "image-line/fl studio" in norm_raw
            and "data/patches/packs/" in norm_raw
        ):
            ok = True
            reason = "ok_factory_var_cloud"
        elif in_manifest:
            ok = True
            reason = "ok_manifest_cloud"
        else:
            ok = False
            reason = "missing_in_manifest_and_disk"

    return {
        "raw_path": raw_path,
        "resolved_path": str(resolved),
        "exists_on_disk": exists_on_disk,
        "in_manifest": in_manifest,
        "is_factory_var": is_factory_var,
        "ok": ok,
        "reason": reason,
    }


def find_fallback_sample(
    raw_path: str,
    channel_name: str,
    samples_manifest: dict[str, Any] | None = None,
    fl_factory_dir: Path | None = None,
) -> str | None:
    """Find a verified existing replacement sample path, prioritizing kick fallbacks."""
    factory_dir = detect_fl_factory_dir(fl_factory_dir)
    is_kick = "kick" in channel_name.lower() or "kick" in raw_path.lower()

    if is_kick:
        if factory_dir is not None:
            if (factory_dir / VERIFIED_FACTORY_KICK_REL).is_file():
                return VERIFIED_FACTORY_KICK_VAR
        elif os.name != "nt":
            return VERIFIED_FACTORY_KICK_VAR

    if samples_manifest:
        roots = [Path(r) for r in samples_manifest.get("roots", [])]
        target_name = Path(raw_path.replace("\\", "/")).name.lower()
        # 1. Exact filename match on disk
        for item in samples_manifest.get("samples", []):
            if str(item.get("filename", "")).lower() == target_name:
                rel = item.get("relative_path", "")
                for rt in roots:
                    cand = rt / rel
                    if cand.is_file():
                        return str(cand)
        # 2. Kick category fallback on disk
        if is_kick:
            for item in samples_manifest.get("samples", []):
                rel = str(item.get("relative_path", ""))
                if "kick" in rel.lower():
                    for rt in roots:
                        cand = rt / rel
                        if cand.is_file():
                            return str(cand)
    return None


def _append_audit_log(log_path: Path | None, record: dict[str, Any]) -> None:
    if not log_path:
        return
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def audit_and_remediate_flp_bytes(
    flp_bytes: bytes,
    flp_label: str,
    samples_manifest: dict[str, Any] | None = None,
    replace_missing: bool = True,
    fl_factory_dir: Path | None = None,
    fl_user_dir: Path | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """Audit sample references in FLP bytes; optionally replace missing EID_SAMPLE_PATH entries."""
    refs = extract_flp_sample_references(flp_bytes)
    checked: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    replacements: list[dict[str, str]] = []
    unresolvable: list[dict[str, Any]] = []

    header_14, _, events = parse_flp_events(flp_bytes)
    new_events = list(events)

    for ref in refs:
        status = check_sample_reference(
            ref["raw_path"],
            samples_manifest=samples_manifest,
            fl_factory_dir=fl_factory_dir,
            fl_user_dir=fl_user_dir,
        )
        entry = {**ref, **status}
        checked.append(entry)
        if not status["ok"]:
            missing.append(entry)
            fallback = (
                find_fallback_sample(
                    ref["raw_path"],
                    ref["channel_name"],
                    samples_manifest=samples_manifest,
                    fl_factory_dir=fl_factory_dir,
                )
                if (replace_missing and ref["replaceable"])
                else None
            )
            if fallback:
                ev_idx = ref["event_index"]
                eid, _ = new_events[ev_idx]
                if eid == EID_SAMPLE_PATH:
                    new_events[ev_idx] = (
                        EID_SAMPLE_PATH,
                        (fallback + "\x00").encode("utf-16-le"),
                    )
                    replacements.append(
                        {
                            "channel_name": ref["channel_name"],
                            "original": ref["raw_path"],
                            "replacement": fallback,
                        }
                    )
                else:
                    unresolvable.append(entry)
            else:
                unresolvable.append(entry)

    out_bytes = serialize_flp_events(header_14, new_events) if replacements else flp_bytes

    if not missing:
        overall_status = "PASS"
    elif not unresolvable:
        overall_status = "REPLACED"
    else:
        overall_status = "SKIPPED"

    report = {
        "timestamp": datetime.now(JST).isoformat(),
        "flp": flp_label,
        "status": overall_status,
        "total_samples": len(checked),
        "missing_count": len(missing),
        "replaced_count": len(replacements),
        "unresolvable_count": len(unresolvable),
        "checked": checked,
        "missing": missing,
        "replacements": replacements,
        "unresolvable": unresolvable,
    }
    return out_bytes, report


def audit_and_remediate_flp_file(
    flp_path: Path,
    samples_manifest: dict[str, Any] | None = None,
    replace_missing: bool = True,
    out_path: Path | None = None,
    log_path: Path | None = None,
    fl_factory_dir: Path | None = None,
    fl_user_dir: Path | None = None,
) -> dict[str, Any]:
    """Audit an .flp file on disk, remediating missing samples or marking SKIPPED."""
    raw = flp_path.read_bytes()
    out_bytes, report = audit_and_remediate_flp_bytes(
        raw,
        flp_label=str(flp_path),
        samples_manifest=samples_manifest,
        replace_missing=replace_missing,
        fl_factory_dir=fl_factory_dir,
        fl_user_dir=fl_user_dir,
    )
    if report["status"] == "REPLACED":
        target = out_path or flp_path
        target.write_bytes(out_bytes)
        report["remediated_flp"] = str(target)
    _append_audit_log(log_path, report)
    return report


def check_flp_song_mode_and_length(
    flp_bytes: bytes,
    min_bars: float = 32.0,
) -> dict[str, Any]:
    """Verify FLP is in Song mode (EID 9 == 1) and has a full-length playlist arrangement."""
    _, ppq, events = parse_flp_events(flp_bytes)
    loop_vals = [val[0] for eid, val in events if eid == EID_LOOP_ACTIVE and len(val) >= 1]
    loop_active = loop_vals[-1] if loop_vals else None
    is_song_mode = loop_active == 1

    bpm_vals = [
        struct.unpack("<I", val)[0] / 1000.0
        for eid, val in events
        if eid == EID_TEMPO and len(val) >= 4
    ]
    bpm = bpm_vals[-1] if bpm_vals else 0.0

    playlist_clips = 0
    max_tick = 0
    for eid, val in events:
        if eid == EID_PLAYLIST_ITEMS:
            for off in range(0, len(val) - 87, 88):
                pos_ticks, _, _, length_ticks = struct.unpack_from("<IHHI", val, off)
                max_tick = max(max_tick, pos_ticks + length_ticks)
                playlist_clips += 1

    total_bars = (max_tick / (4.0 * ppq)) if ppq > 0 else 0.0
    expected_duration_sec = (
        (max_tick / ppq) * (60.0 / bpm) if (ppq > 0 and bpm > 0) else 0.0
    )

    if not is_song_mode:
        ok = False
        reason = "pattern_mode_not_song"
    elif playlist_clips <= 0:
        ok = False
        reason = "no_playlist_clips"
    elif total_bars < min_bars:
        ok = False
        reason = "short_arrangement"
    else:
        ok = True
        reason = "ok"

    return {
        "ok": ok,
        "reason": reason,
        "loop_active": loop_active,
        "is_song_mode": is_song_mode,
        "bpm": bpm,
        "ppq": ppq,
        "playlist_clips": playlist_clips,
        "max_tick": max_tick,
        "total_bars": round(total_bars, 2),
        "expected_duration_sec": round(expected_duration_sec, 2),
    }


def _is_fl64_running() -> bool:
    """Return True if another FL64.exe instance is already running on Windows."""
    if os.name != "nt":
        return False
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq FL64.exe", "/NH"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return "FL64.exe" in proc.stdout
    except Exception:
        return False


def safe_render_flp(
    flp_path: Path,
    fl_exe: Path,
    samples_manifest: dict[str, Any] | None = None,
    replace_missing: bool = True,
    timeout_sec: int = 120,
    log_path: Path | None = None,
    fl_factory_dir: Path | None = None,
    require_song_mode: bool = True,
    min_bars: float = 32.0,
    check_running_fl64: bool = True,
) -> dict[str, Any]:
    """Pre-flight Song-mode/length + sample check + unattended FL64.exe /R /Ewav render."""
    mode_check = check_flp_song_mode_and_length(flp_path.read_bytes(), min_bars=min_bars)
    if require_song_mode and not mode_check["ok"]:
        status = (
            "SKIPPED_PATTERN_MODE"
            if not mode_check["is_song_mode"]
            else "SKIPPED_SHORT_ARRANGEMENT"
        )
        rec = {
            "timestamp": datetime.now(JST).isoformat(),
            "flp": str(flp_path),
            "status": status,
            "mode_check": mode_check,
        }
        _append_audit_log(log_path, rec)
        print(
            f"[{status}] {flp_path.name}: loop_active={mode_check['loop_active']}, "
            f"bars={mode_check['total_bars']}, reason={mode_check['reason']}"
        )
        return {"rendered": False, "status": status, "mode_check": mode_check}

    audit = audit_and_remediate_flp_file(
        flp_path,
        samples_manifest=samples_manifest,
        replace_missing=replace_missing,
        log_path=log_path,
        fl_factory_dir=fl_factory_dir,
    )
    if audit["status"] == "SKIPPED":
        reasons = [u["raw_path"] for u in audit["unresolvable"]]
        msg = f"[SKIP_RENDER] {flp_path.name}: missing samples without fallback: {reasons}"
        print(msg)
        return {"rendered": False, "status": "SKIPPED_MISSING_SAMPLE", "audit": audit}

    if not fl_exe.is_file():
        raise FileNotFoundError(f"FL64.exe not found at: {fl_exe}")

    if check_running_fl64 and _is_fl64_running():
        busy_rec = {
            "timestamp": datetime.now(JST).isoformat(),
            "flp": str(flp_path),
            "status": "FL64_BUSY",
        }
        _append_audit_log(log_path, busy_rec)
        print(f"[FL64_BUSY] Another FL64.exe instance is already running; skipping {flp_path.name}.")
        return {"rendered": False, "status": "FL64_BUSY", "audit": audit, "mode_check": mode_check}

    target_flp = Path(audit.get("remediated_flp", flp_path)).resolve()
    print(f"Rendering WAV via {fl_exe.name}: {target_flp.name} (timeout={timeout_sec}s)...")
    try:
        subprocess.run(
            [str(fl_exe), "/R", "/Ewav", str(target_flp)],
            check=True,
            timeout=timeout_sec,
        )
    except subprocess.TimeoutExpired:
        timeout_rec = {
            "timestamp": datetime.now(JST).isoformat(),
            "flp": str(target_flp),
            "status": "RENDER_TIMEOUT",
            "timeout_sec": timeout_sec,
        }
        _append_audit_log(log_path, timeout_rec)
        print(f"[TIMEOUT] FL64.exe exceeded {timeout_sec}s for {target_flp.name}; skipped.")
        return {"rendered": False, "status": "RENDER_TIMEOUT", "audit": audit}

    wav_path = target_flp.with_suffix(".wav")
    return {
        "rendered": wav_path.is_file(),
        "status": "RENDERED" if wav_path.is_file() else "RENDER_NO_WAV",
        "wav_path": str(wav_path) if wav_path.is_file() else None,
        "audit": audit,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Audit FLP sample references and optionally render safely via FL64.exe."
    )
    parser.add_argument("targets", nargs="+", type=Path, help=".flp file(s) or directory")
    parser.add_argument(
        "--samples-manifest",
        type=Path,
        default=DEFAULT_MANIFEST_PATH,
        help="Path to samples_manifest.json",
    )
    parser.add_argument(
        "--no-replace",
        action="store_true",
        help="Do not replace missing samples; mark as SKIPPED instead.",
    )
    parser.add_argument(
        "--render",
        action="store_true",
        help="Run safe_render_flp (FL64.exe /R /Ewav) for passing/remediated FLPs.",
    )
    parser.add_argument(
        "--fl-exe",
        type=Path,
        default=Path(r"C:\Program Files\Image-Line\FL Studio 2026\FL64.exe"),
        help="Path to FL64.exe",
    )
    parser.add_argument("--timeout", type=int, default=120, help="Render timeout in seconds")
    parser.add_argument("--log-file", type=Path, default=None, help="JSONL audit log file")
    args = parser.parse_args()

    manifest = load_samples_manifest(args.samples_manifest)
    flp_files: list[Path] = []
    for t in args.targets:
        if t.is_dir():
            flp_files.extend(sorted(t.glob("*.flp")))
        elif t.is_file():
            flp_files.append(t)

    results = []
    for fp in flp_files:
        if args.render:
            res = safe_render_flp(
                fp,
                args.fl_exe,
                samples_manifest=manifest,
                replace_missing=not args.no_replace,
                timeout_sec=args.timeout,
                log_path=args.log_file,
            )
        else:
            res = audit_and_remediate_flp_file(
                fp,
                samples_manifest=manifest,
                replace_missing=not args.no_replace,
                log_path=args.log_file,
            )
        results.append(res)

    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
