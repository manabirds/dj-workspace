"""Cloud Run Job: Generate 3 Uplifting Trance tracks (JSON + FLP + Verification Report) and upload to Drive."""
from __future__ import annotations

import copy
import datetime
import hashlib
import io
import json
import os
import pathlib
import random
import re
import subprocess
import sys
import uuid
from typing import Any, Mapping

try:
    import google.auth
    from google.cloud import storage
    from google.oauth2.credentials import Credentials as UserCredentials
    from googleapiclient.discovery import build as build_drive_service
    from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload, MediaIoBaseUpload
except ImportError:  # Allow local seed verification without Cloud Run GCP packages
    google = None  # type: ignore[assignment]
    storage = None  # type: ignore[assignment]
    UserCredentials = None  # type: ignore[assignment]
    build_drive_service = None  # type: ignore[assignment]
    MediaFileUpload = None  # type: ignore[assignment]
    MediaIoBaseDownload = None  # type: ignore[assignment]
    MediaIoBaseUpload = None  # type: ignore[assignment]

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "flp-builder" / "scripts"))

from build_midi import pitch_to_midi  # noqa: E402
from manifest_loader import load_manifest_with_trace as _load_dynamic_manifest_with_trace  # noqa: E402
from review import build_report_md  # noqa: E402
from validator import validate_flp  # noqa: E402

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def midi_to_pitch(midi_num: int) -> str:
    m = max(0, min(127, int(midi_num)))
    return f"{NOTE_NAMES[m % 12]}{(m // 12) - 1}"

TEMPLATE_FLP = ROOT / "flp-builder" / "templates" / "Template.flp"
PRESETS_DIR = ROOT / "flp-builder" / "presets"
BUILD_FLP_PY = ROOT / "flp-builder" / "scripts" / "build_flp.py"
BASE_JSON_PATH = ROOT / "flp-builder" / "projects" / "solaris_uplift_v13.json"
MANIFEST_PATH = ROOT / "flp-builder" / "manifests" / "papirun_generation_manifest.json"
WORK_DIR = pathlib.Path("/tmp/flp_cloudrun_out")

JST = datetime.timezone(datetime.timedelta(hours=9))
MAX_DEDUP_ATTEMPTS = 3
RECENT_MD5_LIMIT = 30
STATE_FOLDER_NAME = "_state"
STATE_FILE_NAME = "recent_flp_md5.json"
RECENT_MD5_DRIVE_PARENT_ID = os.environ.get(
    "RECENT_MD5_DRIVE_PARENT_ID",
    "1AkQ6OFDqvzb7Ynz54jeej6d_Fp-2C6lA",
).strip()


class DriveStateStore:
    """Google Drive 上の dj-workspace_handoff/_state/recent_flp_md5.json を直接読み書きする永続アダプタ。"""

    def __init__(self, drive_service: Any, handoff_parent_id: str = RECENT_MD5_DRIVE_PARENT_ID):
        if not handoff_parent_id:
            raise ValueError("RECENT_MD5_DRIVE_PARENT_ID must not be empty")
        self.drive = drive_service
        self.handoff_parent_id = handoff_parent_id
        self._state_folder_id: str | None = None
        self._state_file_id: str | None = None

    def _ensure_state_folder(self) -> str:
        if self._state_folder_id:
            return self._state_folder_id
        q = (
            f"'{self.handoff_parent_id}' in parents "
            f"and name = '{STATE_FOLDER_NAME}' "
            f"and mimeType = 'application/vnd.google-apps.folder' "
            f"and trashed = false"
        )
        res = self.drive.files().list(q=q, fields="files(id, name)", pageSize=5).execute()
        files = res.get("files", [])
        if files:
            self._state_folder_id = files[0]["id"]
            return self._state_folder_id
        created = self.drive.files().create(
            body={
                "name": STATE_FOLDER_NAME,
                "mimeType": "application/vnd.google-apps.folder",
                "parents": [self.handoff_parent_id],
            },
            fields="id",
        ).execute()
        self._state_folder_id = created["id"]
        return self._state_folder_id

    def _find_state_file(self, folder_id: str) -> str | None:
        if self._state_file_id:
            return self._state_file_id
        q = (
            f"'{folder_id}' in parents "
            f"and name = '{STATE_FILE_NAME}' "
            f"and trashed = false"
        )
        res = self.drive.files().list(q=q, fields="files(id, name)", pageSize=5).execute()
        files = res.get("files", [])
        if files:
            self._state_file_id = files[0]["id"]
            return self._state_file_id
        return None

    def _load_raw(self) -> dict[str, Any]:
        folder_id = self._ensure_state_folder()
        file_id = self._find_state_file(folder_id)
        if not file_id:
            return {"schema_version": "1.0", "limit": RECENT_MD5_LIMIT, "recent_md5s": []}

        buf = io.BytesIO()
        req = self.drive.files().get_media(fileId=file_id)
        downloader = MediaIoBaseDownload(buf, req)
        done = False
        while not done:
            _, done = downloader.next_chunk()
        return json.loads(buf.getvalue().decode("utf-8"))

    def load(self, limit: int = RECENT_MD5_LIMIT) -> list[str]:
        doc = self._load_raw()
        entries = doc.get("recent_md5s", [])[-limit:]
        return [e["md5"] for e in entries if isinstance(e, dict) and e.get("md5")]

    def save(self, md5_hex: str, batch_id: str, take_idx: int, limit: int = RECENT_MD5_LIMIT) -> None:
        folder_id = self._ensure_state_folder()
        file_id = self._find_state_file(folder_id)
        doc = self._load_raw()
        entries = doc.get("recent_md5s", [])
        entries.append({
            "md5": md5_hex,
            "batch_id": batch_id,
            "take_idx": take_idx,
            "recorded_at": datetime.datetime.now(JST).isoformat(),
        })
        doc["limit"] = limit
        doc["recent_md5s"] = entries[-limit:]

        payload = json.dumps(doc, ensure_ascii=False, indent=2).encode("utf-8")
        media = MediaIoBaseUpload(io.BytesIO(payload), mimetype="application/json", resumable=False)
        if file_id:
            self.drive.files().update(fileId=file_id, media_body=media).execute()
        else:
            created = self.drive.files().create(
                body={
                    "name": STATE_FILE_NAME,
                    "parents": [folder_id],
                    "mimeType": "application/json",
                },
                media_body=media,
                fields="id",
            ).execute()
            self._state_file_id = created["id"]


def derive_seed(batch_id: str, take_idx: int, attempt: int) -> int:
    token = f"{batch_id}:t{take_idx:02d}:a{attempt}"
    return int(hashlib.sha256(token.encode("utf-8")).hexdigest()[:8], 16)


def calc_md5(path: pathlib.Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_manifest_with_trace(manifest_path: pathlib.Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Load latest Manifest dynamically with bundled fallback and trace metadata."""
    return _load_dynamic_manifest_with_trace(manifest_path, storage_module=storage)


def download_fx_presets_from_gcs() -> int:
    """Download factory FX presets from private GCS bucket into presets/fx."""
    bucket_name = os.environ.get("GCS_FX_BUCKET", "dj-workspace-flp-assets")
    prefix = os.environ.get("GCS_FX_PREFIX", "fx_presets").strip("/")
    fx_dir = PRESETS_DIR / "fx"
    fx_dir.mkdir(parents=True, exist_ok=True)

    client = storage.Client()
    blobs = list(client.list_blobs(bucket_name, prefix=prefix))
    count = 0
    for blob in blobs:
        if blob.name.endswith(".fst"):
            dest = fx_dir / pathlib.Path(blob.name).name
            blob.download_to_filename(str(dest))
            count += 1
    print(f"Downloaded {count} factory FX presets from gs://{bucket_name}/{prefix}/")
    return count


def snap_to_scale(midi_num: int, scale_pcs: set[int]) -> int:
    """Snap a MIDI note number to the nearest pitch class in scale_pcs."""
    m = max(24, min(108, int(midi_num)))
    if (m % 12) in scale_pcs:
        return m
    for offset in (1, -1, 2, -2):
        cand = m + offset
        if 24 <= cand <= 108 and (cand % 12) in scale_pcs:
            return cand
    return m


# Role definitions for Lead / Sub-Lead / Accent / Arp / Piano separation
LEAD_ROLE_SPECS: dict[str, dict[str, Any]] = {
    "ch_lead1": {
        "role": "main_lead",
        "label": "Main Lead",
        "midi_min": 64,
        "midi_max": 86,
        "max_dur": 1.5,
        "vel_min": 84,
        "vel_max": 115,
    },
    "ch_lead2": {
        "role": "sub_lead",
        "label": "Sub Lead",
        "midi_min": 52,
        "midi_max": 74,
        "max_dur": 1.0,
        "vel_min": 62,
        "vel_max": 86,
    },
    "ch_lead3": {
        "role": "lead_accent",
        "label": "Lead Accent",
        "midi_min": 76,
        "midi_max": 96,
        "max_dur": 0.5,
        "vel_min": 55,
        "vel_max": 72,
    },
    "ch_arp": {
        "role": "arp",
        "label": "Arp Backing",
        "midi_min": 48,
        "midi_max": 74,
        "max_dur": 0.20,
        "vel_min": 72,
        "vel_max": 108,
    },
}


def choose_main_lead_timbre(spec: dict[str, Any], target_key: str, contour: str) -> tuple[str, str, str, str]:
    """Select Main Lead timbre (Grand Piano vs Fat Saw Synth) and return (timbre_id, preset, channel_name, reason)."""
    explicit = str(spec.get("main_lead_timbre", "")).strip().lower()
    if explicit == "piano" or (explicit != "synth" and (target_key in ("Fm", "Dm", "Cm") or contour == "call_response")):
        reason = (
            f"Grand Piano selected (key={target_key}, contour={contour}: "
            "lyrical/emotional minor call-response topline suits Sytrus_Piano_Grand)"
        )
        return "piano", "Sytrus_Piano_Grand.fst", "Main Lead (Grand Piano)", reason
    reason = (
        f"Fat Saw Synth selected (key={target_key}, contour={contour}: "
        "high-energy uplifting anthem topline suits Sytrus_Lead_FatSaw)"
    )
    return "synth", "Sytrus_Lead_FatSaw.fst", "Main Lead (Fat Saw)", reason


def _clamp_to_register(midi_num: int, midi_min: int, midi_max: int, scale_pcs: set[int]) -> int:
    """Shift by octaves into [midi_min, midi_max] and snap to scale."""
    m = int(midi_num)
    while m < midi_min:
        m += 12
    while m > midi_max:
        m -= 12
    m = max(midi_min, min(midi_max, m))
    return snap_to_scale(m, scale_pcs)


def _enforce_monophonic_channel(notes: list[dict[str, Any]], max_dur: float, pat_len_beats: float) -> list[dict[str, Any]]:
    """Ensure strictly monophonic non-overlapping notes with duration <= max_dur."""
    if not notes:
        return []
    ordered = sorted(notes, key=lambda n: (float(n.get("start_beat", 0.0)), pitch_to_midi(str(n.get("pitch", "A4")))))
    deduped: list[dict[str, Any]] = []
    for n in ordered:
        sb = float(n.get("start_beat", 0.0))
        if deduped and abs(sb - float(deduped[-1].get("start_beat", 0.0))) < 0.05:
            continue
        deduped.append(n)
    for i, n in enumerate(deduped):
        sb = float(n.get("start_beat", 0.0))
        db = min(float(n.get("duration_beat", 0.25)), max_dur)
        next_sb = float(deduped[i + 1].get("start_beat", pat_len_beats)) if i + 1 < len(deduped) else pat_len_beats
        max_allowed = max(0.125, next_sb - sb - 0.02)
        db = min(db, max_allowed, max(0.125, pat_len_beats - sb - 0.02))
        n["start_beat"] = round(sb, 3)
        n["duration_beat"] = round(max(0.125, db), 3)
    return deduped


def _build_piano_patterns(scale_pcs: set[int], root_pc: int, piano_mode: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build expressive, grid-aligned Breakdown (16bar) and Build (16bar) piano patterns without off-timing."""
    # Diatonic triad/add9 degrees in minor/major scale
    sorted_pcs = sorted(scale_pcs)
    root_idx = sorted_pcs.index(root_pc) if root_pc in sorted_pcs else 0
    deg = [sorted_pcs[(root_idx + i) % len(sorted_pcs)] for i in range(7)]

    def _pc_to_midi(pc: int, octave: int) -> int:
        return (octave + 1) * 12 + pc

    # Progression: i (0) -> VI (5) -> III (2) -> VII (6) -> i (0) -> VI (5) -> iv (3) -> V (4)
    prog_degrees = [0, 5, 2, 6, 0, 5, 3, 4]
    brk_notes: list[dict[str, Any]] = []
    for bar_pair_idx, d_idx in enumerate(prog_degrees):
        bar_start = bar_pair_idx * 2
        b0 = bar_start * 4.0
        root_m = _pc_to_midi(deg[d_idx], 4)
        fifth_m = _pc_to_midi(deg[(d_idx + 4) % 7], 4)
        if fifth_m < root_m:
            fifth_m += 12
        third_m = _pc_to_midi(deg[(d_idx + 2) % 7], 5)
        ninth_m = _pc_to_midi(deg[(d_idx + 1) % 7], 5)

        if bar_pair_idx < 2:
            # Bars 1-4: sparse open voicing with breathing space (rest on bar 4 beat 3-4)
            brk_notes.append({"pitch": midi_to_pitch(root_m), "start_beat": b0, "duration_beat": 3.5, "velocity": 76})
            brk_notes.append({"pitch": midi_to_pitch(fifth_m), "start_beat": b0, "duration_beat": 3.5, "velocity": 74})
            brk_notes.append({"pitch": midi_to_pitch(third_m), "start_beat": b0 + 4.0, "duration_beat": 2.0, "velocity": 80})
        elif bar_pair_idx < 4:
            # Bars 5-8: rhythmic 8th/quarter motif with rising top voice
            pattern = [
                (root_m, 0.0, 1.5, 80),
                (fifth_m, 1.5, 1.0, 78),
                (third_m, 2.5, 1.0, 84),
                (ninth_m, 4.0, 1.5, 86),
                (third_m, 6.0, 1.0, 82),
            ]
            if piano_mode == "broken_arp":
                pattern.append((fifth_m, 5.5, 0.5, 76))
            for m, off, dur, vel in pattern:
                brk_notes.append({"pitch": midi_to_pitch(m), "start_beat": b0 + off, "duration_beat": dur, "velocity": vel})
        elif bar_pair_idx < 6:
            # Bars 9-12: octave-lifted motif (grid-aligned, no intentional off-timing)
            for off, m, dur, vel in [
                (0.0, root_m, 1.5, 84),
                (1.5, third_m, 1.0, 88),
                (3.0, ninth_m, 1.0, 90),
                (4.0, third_m + 12, 1.5, 92),
                (6.0, fifth_m + 12, 1.5, 88),
            ]:
                brk_notes.append({"pitch": midi_to_pitch(m), "start_beat": b0 + off, "duration_beat": dur, "velocity": vel})
        else:
            # Bars 13-16: V7 dominant climax with rising velocity and clear apex at bar 15
            vel_base = 88 if bar_pair_idx == 6 else 96
            for off, m, dur, vel in [
                (0.0, root_m, 1.0, vel_base),
                (1.0, fifth_m, 1.0, vel_base + 2),
                (2.0, third_m, 1.0, vel_base + 4),
                (3.0, ninth_m, 1.0, vel_base + 6),
                (4.0, third_m + 12, 1.5, vel_base + 8),
                (5.5, fifth_m + 12, 1.0, vel_base + 6),
            ]:
                brk_notes.append({"pitch": midi_to_pitch(m), "start_beat": b0 + off, "duration_beat": dur, "velocity": min(110, vel)})

    # Build pattern (16 bars = 64 beats): rhythmic support thinning out before beat 63 (1-beat silence before drop)
    bld_notes: list[dict[str, Any]] = []
    for bar in range(15):  # Stop at bar 15 (beat 60) -> clean 4-beat/1-beat breath before Drop 1
        d_idx = prog_degrees[(bar // 2) % len(prog_degrees)]
        b0 = bar * 4.0
        root_m = _pc_to_midi(deg[d_idx], 4)
        third_m = _pc_to_midi(deg[(d_idx + 2) % 7], 5)
        step = 1.0 if bar < 8 else 0.5
        t = 0.0
        while t < 3.9:
            if bar == 14 and t >= 2.5:
                break
            m = root_m if (int(t * 2) % 2 == 0) else third_m
            vel = min(108, 72 + bar * 2)
            bld_notes.append({"pitch": midi_to_pitch(m), "start_beat": round(b0 + t, 3), "duration_beat": round(step * 0.75, 3), "velocity": vel})
            t += step

    pat_brk = {
        "id": "pat_piano_brk",
        "name": "Breakdown Piano 16bar",
        "length_bars": 16,
        "tracks": [{"channel_id": "ch_piano", "notes": brk_notes}],
    }
    pat_bld = {
        "id": "pat_piano_bld",
        "name": "Build Piano 16bar",
        "length_bars": 16,
        "tracks": [{"channel_id": "ch_piano", "notes": bld_notes}],
    }
    return pat_brk, pat_bld


def detect_and_fix_break_single_snares(proj: dict[str, Any], fix: bool = True) -> dict[str, Any]:
    """Detect (and optionally fix) isolated single snare/clap hits in break/sparse bars."""
    SNARE_PITCHES = ("D2", "D#2", "E2")
    detections: list[dict[str, Any]] = []

    for pat in proj.get("patterns", []):
        pid = str(pat.get("id", ""))
        if not pid.startswith("pat_drm_"):
            continue
        length_bars = int(pat.get("length_bars", 16))
        kick_by_bar: dict[int, int] = {}
        for tr in pat.get("tracks", []):
            cid = str(tr.get("channel_id", ""))
            if cid == "ch_kick_dsp":
                for n in tr.get("notes", []):
                    b = int(float(n.get("start_beat", 0.0)) // 4.0)
                    kick_by_bar[b] = kick_by_bar.get(b, 0) + 1
            elif cid == "ch_drums":
                for n in tr.get("notes", []):
                    if str(n.get("pitch", "")) in ("C2", "B1"):
                        b = int(float(n.get("start_beat", 0.0)) // 4.0)
                        kick_by_bar[b] = kick_by_bar.get(b, 0) + 1

        for tr in pat.get("tracks", []):
            if str(tr.get("channel_id", "")) != "ch_drums":
                continue
            notes = tr.get("notes", [])
            snare_by_bar: dict[int, list[dict[str, Any]]] = {}
            for n in notes:
                if str(n.get("pitch", "")) in SNARE_PITCHES:
                    b = int(float(n.get("start_beat", 0.0)) // 4.0)
                    snare_by_bar.setdefault(b, []).append(n)

            bad_bars: set[int] = set()
            for b in range(length_bars):
                bar_snares = snare_by_bar.get(b, [])
                bar_kicks = kick_by_bar.get(b, 0)
                is_break_bar = (bar_kicks < 4) or (pid in ("pat_drm_intro", "pat_drm_bld"))
                if is_break_bar and len(bar_snares) == 1:
                    bad_bars.add(b)
                    detections.append({
                        "pattern_id": pid,
                        "bar": b + 1,
                        "kick_count": bar_kicks,
                        "snare_beat": round(float(bar_snares[0].get("start_beat", 0.0)) % 4.0, 2),
                    })

            if fix and bad_bars:
                tr["notes"] = [
                    n for n in notes
                    if not (
                        str(n.get("pitch", "")) in SNARE_PITCHES
                        and int(float(n.get("start_beat", 0.0)) // 4.0) in bad_bars
                    )
                ]

    return {"count": len(detections), "details": detections}


def apply_variation_and_manifest(
    base_project: dict[str, Any],
    spec: dict[str, Any],
    seed: int,
) -> dict[str, Any]:
    """Apply musical variation spec, lead role separation, piano placement, kick fix, and Manifest standards."""
    rng = random.Random(seed)
    proj = copy.deepcopy(base_project)
    proj.setdefault("meta", {})["title"] = spec.get("title", proj.get("meta", {}).get("title", "Aurora Ascent"))
    if "bpm" in spec:
        proj["meta"]["bpm"] = int(spec["bpm"])
    target_key = str(spec.get("key", proj.get("meta", {}).get("key", "Am"))).strip()
    proj["meta"]["key"] = target_key
    proj["meta"]["seed"] = seed

    key_shift_map = {"Am": 0, "Gm": -2, "Fm": -4, "Dm": 5, "Cm": 3, "Em": -5}
    pitch_shift = key_shift_map.get(target_key, int(spec.get("pitch_shift", 0)))
    root_name = target_key[:-1] if target_key.endswith("m") else target_key
    root_pc = NOTE_NAMES.index(root_name) if root_name in NOTE_NAMES else 9
    intervals = {0, 2, 3, 5, 7, 8, 10} if target_key.endswith("m") else {0, 2, 4, 5, 7, 9, 11}
    scale_pcs = {(root_pc + iv) % 12 for iv in intervals}

    contour = str(spec.get("lead_topline_contour", "arch"))
    lead_dur_scale = min(1.0, float(spec.get("lead_duration_scale", 0.9)))
    arp_mode = str(spec.get("arp_pattern_mode", "octave_jump"))
    piano_mode = str(spec.get("piano_motif_mode", "spread"))
    arp_cutoff_base = max(140, min(175, int(spec.get("arp_cutoff_base", 158))))
    mid_vel_target = max(94, min(112, int(spec.get("mid_bass_vel_target", 103))))
    sub_vel_target = max(112, min(118, int(spec.get("sub_bass_vel_target", 114))))

    timbre_id, main_preset, main_ch_name, timbre_reason = choose_main_lead_timbre(spec, target_key, contour)
    proj["meta"]["main_lead_timbre"] = timbre_id
    proj["meta"]["main_lead_preset"] = main_preset
    proj["meta"]["main_lead_timbre_reason"] = timbre_reason

    # Align JSON channels with actual FLP-instantiated channels & explicit role names
    for ch in proj.get("channels", []):
        cid = ch.get("id", "")
        if cid == "ch_kick_dsp":
            # Use dedicated Sampler kick (FPC_Drums.fst -> FPC 1 Kick.wav) instead of duplicating FPC_Kit.fst
            ch["name"] = "DSP Kick 138 (Sub-Punch)"
            ch["preset"] = "FPC_Drums.fst"
            ch["fx"] = ["Fruity Parametric EQ 2", "Fruity Compressor"]
            ch.pop("sample_id", None)
        elif cid == "ch_lead1":
            ch["name"] = main_ch_name
            ch["role"] = "main_lead"
            ch["preset"] = main_preset
            ch["fx"] = ["Fruity Parametric EQ 2", "Fruity Delay 3"] if timbre_id == "synth" else ["Fruity Parametric EQ 2"]
        elif cid == "ch_lead2":
            ch["name"] = "Sub Lead (Solist)"
            ch["role"] = "sub_lead"
            ch["preset"] = "Sytrus_Lead_Solist.fst"
            ch["fx"] = ["Fruity Parametric EQ 2"]
        elif cid == "ch_lead3":
            ch["name"] = "Lead Accent (Hypersaw)"
            ch["role"] = "lead_accent"
            ch["preset"] = "Sytrus_Lead_Hypersaw.fst"
            ch["fx"] = ["Fruity Parametric EQ 2", "Fruity Delay 3"]
        elif cid == "ch_arp":
            ch["name"] = "Arp Backing (Trance Pluck)"
            ch["role"] = "arp"
        elif cid == "ch_piano":
            ch["name"] = "Break & Build Piano"
            ch["role"] = "piano_backing"

    instantiated_ids = {
        ch.get("id")
        for ch in proj.get("channels", [])
        if ch.get("preset") or ch.get("id") == "ch_kick_dsp"
    }
    proj["channels"] = [ch for ch in proj.get("channels", []) if ch.get("id") in instantiated_ids]

    # Replace Breakdown Piano with expressive 16-bar pattern + add Build Piano pattern
    pat_piano_brk, pat_piano_bld = _build_piano_patterns(scale_pcs, root_pc, piano_mode)
    new_patterns: list[dict[str, Any]] = []
    for pat in proj.get("patterns", []):
        if pat.get("id") == "pat_piano_brk":
            new_patterns.append(pat_piano_brk)
        else:
            new_patterns.append(pat)
    if not any(p.get("id") == "pat_piano_bld" for p in new_patterns):
        new_patterns.append(pat_piano_bld)
    proj["patterns"] = new_patterns

    # Update arrangement clips for piano (Breakdown 33-48 + Build 49-64, never Outro)
    arr = proj.get("arrangement", {})
    clips = arr.get("pattern_clips", [])
    updated_clips: list[dict[str, Any]] = []
    has_bld_piano = False
    for cl in clips:
        if cl.get("pattern_id") == "pat_piano_brk":
            updated_clips.append({
                "pattern_id": "pat_piano_brk",
                "playlist_track": cl.get("playlist_track", 5),
                "start_bar": 33,
                "repeat": 1,
            })
        elif cl.get("pattern_id") == "pat_piano_bld":
            has_bld_piano = True
            updated_clips.append(cl)
        else:
            updated_clips.append(cl)
    if not has_bld_piano:
        updated_clips.append({
            "pattern_id": "pat_piano_bld",
            "playlist_track": 5,
            "start_bar": 49,
            "repeat": 1,
        })
    arr["pattern_clips"] = updated_clips

    arp_density = float(spec.get("arp_density", 1.0))
    lead_gate_density = min(0.85, float(spec.get("lead_gate_density", 0.80)))

    for pat in proj.get("patterns", []):
        pid = str(pat.get("id", ""))
        pat_len_beats = float(pat.get("length_bars", 4)) * 4.0
        pat["tracks"] = [tr for tr in pat.get("tracks", []) if tr.get("channel_id") in instantiated_ids]

        # First pass: transform non-lead/non-drum or drum tracks
        main_lead_onsets: list[float] = []
        for tr in pat.get("tracks", []):
            cid = str(tr.get("channel_id", ""))
            if cid == "ch_piano":
                continue
            if cid == "ch_kick_dsp":
                # B4 (MIDI 59, -1 semitone on FPC_Drums.fst Sampler) for thick sub-punch + velocity 127
                for n in tr.get("notes", []):
                    n["pitch"] = "B4"
                    n["velocity"] = 127
                continue
            if cid == "ch_drums":
                # Keep snare/clap (D2/D#2) on beats 2 & 4 in bars 0..14, preserve bar 15 fill outside buildup
                if pid != "pat_drm_bld":
                    filtered = []
                    for n in tr.get("notes", []):
                        p_str = str(n.get("pitch", ""))
                        sb = float(n.get("start_beat", 0.0))
                        bar_idx = int(sb // 4.0)
                        if p_str in ("D2", "D#2") and bar_idx < 15 and (round(sb % 4.0, 2) not in (1.0, 3.0)):
                            continue
                        filtered.append(n)
                    tr["notes"] = filtered
                continue
            if any(k in cid for k in ("kick", "hh", "clap", "snare", "perc")):
                continue

            role_spec = LEAD_ROLE_SPECS.get(cid)
            notes = tr.get("notes", [])
            new_notes: list[dict[str, Any]] = []
            prev_sub_midi: int | None = None

            for idx, note in enumerate(notes):
                if cid == "ch_arp" and arp_density < 0.99 and rng.random() > arp_density and (idx % 4 != 0):
                    continue
                if cid == "ch_lead1":
                    # Leave breathing room in Main Lead (phrases with rests)
                    if lead_gate_density < 0.99 and rng.random() > lead_gate_density and (idx % 4 == 2):
                        continue
                elif cid == "ch_lead2":
                    # Counter-line: sparser than Main Lead
                    if idx % 2 == 1 and rng.random() > 0.65:
                        continue
                elif cid == "ch_lead3":
                    # High accent only in Drop 2 climax, sparse phrase peaks
                    if pid != "pat_lead_drp2" or (idx % 8 != 0):
                        continue

                if "pitch" in note:
                    m = pitch_to_midi(str(note["pitch"]))
                    delta = pitch_shift
                    if cid == "ch_lead1":
                        if contour == "arch" and (idx % 4 == 2):
                            delta += 2
                        elif contour == "ascending" and (idx % 4 == 3):
                            delta += 3
                        elif contour == "call_response" and (idx % 8 >= 4):
                            delta -= 2
                    elif cid == "ch_lead2":
                        delta -= 7  # Counter-line sits below Main Lead
                    elif cid == "ch_lead3":
                        delta += 12  # High octave sparkle accent
                    elif cid == "ch_arp" and arp_mode == "octave_jump" and (idx % 4 == 3):
                        delta += 12
                    elif cid == "ch_arp" and arp_mode == "fifth_accent" and (idx % 4 == 2):
                        delta += 7

                    snapped = snap_to_scale(m + delta, scale_pcs)
                    if role_spec:
                        snapped = _clamp_to_register(snapped, role_spec["midi_min"], role_spec["midi_max"], scale_pcs)
                        if cid == "ch_lead2" and prev_sub_midi is not None:
                            # Restrain melodic leaps on Sub Lead counter-line (<= 7 semitones)
                            while snapped - prev_sub_midi > 7 and snapped - 12 >= role_spec["midi_min"]:
                                snapped -= 12
                            while prev_sub_midi - snapped > 7 and snapped + 12 <= role_spec["midi_max"]:
                                snapped += 12
                            snapped = snap_to_scale(snapped, scale_pcs)
                        if cid == "ch_lead2":
                            prev_sub_midi = snapped
                    elif "sub_bass" in cid:
                        while snapped < 36:
                            snapped += 12
                        if idx % 4 == 0:
                            oct_base = ((snapped // 12) * 12) + root_pc
                            while oct_base < 36:
                                oct_base += 12
                            while oct_base > 48:
                                oct_base -= 12
                            snapped = oct_base
                    note["pitch"] = midi_to_pitch(snapped)

                if "start_beat" in note:
                    sb = float(note["start_beat"])
                    if cid == "ch_arp" and arp_mode == "syncopated" and (idx % 4 == 1):
                        sb = max(0.0, min(pat_len_beats - 0.125, sb + 0.25))
                    note["start_beat"] = round(sb, 3)

                if "duration_beat" in note:
                    db = float(note["duration_beat"])
                    if role_spec:
                        if cid in ("ch_lead1", "ch_lead2"):
                            db = min(role_spec["max_dur"], max(0.125, round(db * lead_dur_scale, 3)))
                        else:
                            db = min(role_spec["max_dur"], max(0.125, round(db, 3)))
                    elif "mid_bass" in cid:
                        db = max(0.125, round(db * (0.85 if (idx % 2 == 0) else 1.05), 3))
                    note["duration_beat"] = db

                if "mid_bass" in cid:
                    note["velocity"] = max(94, min(112, mid_vel_target + rng.randint(-5, 5)))
                elif "sub_bass" in cid:
                    note["velocity"] = sub_vel_target
                elif role_spec and "velocity" in note:
                    v = int(note["velocity"]) + rng.randint(-5, 5)
                    note["velocity"] = max(role_spec["vel_min"], min(role_spec["vel_max"], v))
                elif "velocity" in note:
                    note["velocity"] = max(55, min(127, int(note["velocity"]) + rng.randint(-6, 6)))

                if cid == "ch_arp":
                    note["cutoff"] = max(140, min(175, arp_cutoff_base + rng.randint(-12, 12)))
                elif "sub_bass" in cid:
                    note["cutoff"] = max(160, min(190, 175 + rng.randint(-10, 10)))
                elif "cutoff" in note:
                    note["cutoff"] = max(40, min(220, int(note["cutoff"]) + rng.randint(-10, 10)))

                new_notes.append(note)

            if role_spec:
                new_notes = _enforce_monophonic_channel(new_notes, role_spec["max_dur"], pat_len_beats)
                if cid == "ch_lead1":
                    main_lead_onsets = [float(n["start_beat"]) for n in new_notes]
                elif cid == "ch_lead2" and main_lead_onsets:
                    # Place Sub Lead as a true counter-line in Main Lead's spaces (offset +0.5 beat if colliding)
                    counter_notes: list[dict[str, Any]] = []
                    for n in new_notes:
                        sb = float(n["start_beat"])
                        if any(abs(sb - mo) < 0.24 for mo in main_lead_onsets):
                            cand = round(sb + 0.5, 3)
                            if cand + 0.25 <= pat_len_beats and all(abs(cand - mo) >= 0.24 for mo in main_lead_onsets):
                                n["start_beat"] = cand
                                counter_notes.append(n)
                        else:
                            counter_notes.append(n)
                    # Keep ~2-4 notes/bar so Sub Lead supports without crowding Main Lead
                    counter_notes = [n for k, n in enumerate(counter_notes) if k % 2 == 0]
                    new_notes = _enforce_monophonic_channel(counter_notes, role_spec["max_dur"], pat_len_beats)
            tr["notes"] = new_notes

        # Cross-channel simultaneous velocity sum cap across lead+arp channels (<= 240)
        lead_tracks = [tr for tr in pat.get("tracks", []) if tr.get("channel_id") in LEAD_ROLE_SPECS]
        if len(lead_tracks) > 1:
            active_by_beat: dict[float, list[tuple[str, dict[str, Any]]]] = {}
            for tr in lead_tracks:
                tcid = str(tr.get("channel_id"))
                for n in tr.get("notes", []):
                    bkey = round(float(n.get("start_beat", 0.0)) * 4.0) / 4.0
                    active_by_beat.setdefault(bkey, []).append((tcid, n))
            for _, group in active_by_beat.items():
                vel_sum = sum(int(n.get("velocity", 80)) for _, n in group)
                if vel_sum > 240:
                    for tcid, n in group:
                        if tcid != "ch_lead1":
                            n["velocity"] = max(45, int(int(n.get("velocity", 80)) * 0.78))

    # Remove any isolated single-snare hits in break/sparse bars
    detect_and_fix_break_single_snares(proj, fix=True)
    return proj


def compute_manifest_metrics(proj: dict[str, Any]) -> dict[str, Any]:
    """Compute kick/mid_bass/sub_bass velocity and arp cutoff averages against Manifest standards."""
    kick_v, mid_v, sub_v, arp_c = [], [], [], []
    for pat in proj.get("patterns", []):
        for tr in pat.get("tracks", []):
            cid = str(tr.get("channel_id", ""))
            for n in tr.get("notes", []):
                if cid == "ch_kick_dsp" and "velocity" in n:
                    kick_v.append(int(n["velocity"]))
                elif "mid_bass" in cid and "velocity" in n:
                    mid_v.append(int(n["velocity"]))
                elif "sub_bass" in cid and "velocity" in n:
                    sub_v.append(int(n["velocity"]))
                elif "arp" in cid and "cutoff" in n:
                    arp_c.append(int(n["cutoff"]))
    kick_mean = round(sum(kick_v) / len(kick_v), 1) if kick_v else 0.0
    mid_mean = round(sum(mid_v) / len(mid_v), 1) if mid_v else 0.0
    sub_mean = round(sum(sub_v) / len(sub_v), 1) if sub_v else 0.0
    arp_mean = round(sum(arp_c) / len(arp_c), 1) if arp_c else 0.0
    return {
        "kick_vel_mean": kick_mean,
        "kick_ok": bool(kick_v) and all(v == 127 for v in kick_v),
        "mid_vel_mean": mid_mean,
        "mid_ok": 94.0 <= mid_mean <= 112.0,
        "sub_vel_mean": sub_mean,
        "sub_ok": 110.0 <= sub_mean <= 118.0,
        "arp_cutoff_mean": arp_mean,
        "arp_ok": 140.0 <= arp_mean <= 175.0,
    }


def check_key_consistency(proj: dict[str, Any]) -> dict[str, Any]:
    """Verify meta.key against actual pitched notes (excluding non-pitched drum/percussion/SFX channels)."""
    key_str = str(proj.get("meta", {}).get("key", "Am")).strip()
    root_name = key_str[:-1] if key_str.endswith("m") else key_str
    root_pc = NOTE_NAMES.index(root_name) if root_name in NOTE_NAMES else 9  # default A
    intervals = {0, 2, 3, 5, 7, 8, 10} if key_str.endswith("m") else {0, 2, 4, 5, 7, 9, 11}
    scale_pcs = {(root_pc + iv) % 12 for iv in intervals}

    fpc_cids = {
        ch.get("id")
        for ch in proj.get("channels", [])
        if str(ch.get("preset", "")).startswith("FPC_")
    }

    total_pitched = 0
    in_scale = 0
    sub_pcs: list[int] = []
    for pat in proj.get("patterns", []):
        pid = str(pat.get("id", ""))
        if pid in ("pat_kick", "pat_drums") or pid.startswith("pat_drm_"):
            continue
        for tr in pat.get("tracks", []):
            cid = str(tr.get("channel_id", ""))
            if cid in fpc_cids or any(k in cid for k in ("drum", "kick", "hh", "clap", "snare", "perc", "sfx")):
                continue
            for n in tr.get("notes", []):
                if "pitch" not in n:
                    continue
                pc = pitch_to_midi(str(n["pitch"])) % 12
                total_pitched += 1
                if pc in scale_pcs:
                    in_scale += 1
                if "sub_bass" in cid:
                    sub_pcs.append(pc)
    ratio = round((in_scale / total_pitched) * 100.0, 1) if total_pitched else 0.0
    sub_has_root = (root_pc in sub_pcs) if sub_pcs else False
    passed = ratio >= 85.0 and sub_has_root
    return {"key": key_str, "in_scale_pct": ratio, "sub_has_root": sub_has_root, "pass": passed}


def compute_drum_role_stats(proj: dict[str, Any]) -> dict[str, Any]:
    """Count drum notes by role (kick, snare_clap, hat, other_perc) and identify kick channel."""
    kick_n = snare_n = hat_n = perc_n = 0
    kick_vels: list[int] = []
    for pat in proj.get("patterns", []):
        for tr in pat.get("tracks", []):
            cid = str(tr.get("channel_id", ""))
            if cid == "ch_kick_dsp":
                notes = tr.get("notes", [])
                kick_n += len(notes)
                for n in notes:
                    if "velocity" in n:
                        kick_vels.append(int(n["velocity"]))
            elif cid == "ch_drums":
                for n in tr.get("notes", []):
                    p = str(n.get("pitch", ""))
                    if p in ("C2", "B1"):
                        kick_n += 1
                    elif p in ("D2", "D#2", "E2"):
                        snare_n += 1
                    elif p in ("F#2", "G#2", "A#2"):
                        hat_n += 1
                    else:
                        perc_n += 1
    kick_vel = kick_vels[0] if (kick_vels and len(set(kick_vels)) == 1) else (round(sum(kick_vels) / len(kick_vels), 1) if kick_vels else "n/a")
    return {
        "kick_channel": "DSP Kick 138 (FPC_Drums.fst / FPC 1 Kick.wav @ B4)",
        "kick": kick_n,
        "kick_vel": kick_vel,
        "snare_clap": snare_n,
        "hat": hat_n,
        "other_perc": perc_n,
    }


def compute_lead_role_metrics(proj: dict[str, Any]) -> dict[str, Any]:
    """Compute per-role note count, register, duration distribution, and simultaneous polyphony/velocity."""
    target_cids = ("ch_lead1", "ch_lead2", "ch_lead3", "ch_arp", "ch_piano")
    ch_map = {ch.get("id"): ch for ch in proj.get("channels", [])}
    clip_repeats: dict[str, int] = {}
    for cl in proj.get("arrangement", {}).get("pattern_clips", []):
        pid = str(cl.get("pattern_id", ""))
        clip_repeats[pid] = clip_repeats.get(pid, 0) + int(cl.get("repeat", 1))

    per_channel: dict[str, Any] = {}
    max_sim_voices = 0
    max_sim_vel_sum = 0

    for cid in target_cids:
        ch = ch_map.get(cid, {})
        notes_all: list[tuple[float, float, int, int]] = []
        total_bars = 0
        max_ch_poly = 0
        for pat in proj.get("patterns", []):
            pid = str(pat.get("id", ""))
            reps = clip_repeats.get(pid, 1)
            pat_bars = int(pat.get("length_bars", 0))
            for tr in pat.get("tracks", []):
                if tr.get("channel_id") != cid:
                    continue
                tnotes = tr.get("notes", [])
                if not tnotes:
                    continue
                total_bars += pat_bars * max(1, reps)
                ev = []
                for n in tnotes:
                    sb = float(n.get("start_beat", 0.0))
                    db = float(n.get("duration_beat", 0.25))
                    m = pitch_to_midi(str(n.get("pitch", "A4")))
                    v = int(n.get("velocity", 80))
                    for _ in range(max(1, reps)):
                        notes_all.append((sb, db, m, v))
                    ev.append((sb, 1))
                    ev.append((sb + db, -1))
                ev.sort(key=lambda x: (x[0], x[1]))
                cur = 0
                for _, d in ev:
                    cur += d
                    if cur > max_ch_poly:
                        max_ch_poly = cur

        durs = [x[1] for x in notes_all]
        midis = [x[2] for x in notes_all]
        vels = [x[3] for x in notes_all]
        per_channel[cid] = {
            "name": ch.get("name", cid),
            "role": ch.get("role", "unknown"),
            "preset": ch.get("preset", ""),
            "note_count": len(notes_all),
            "bars": total_bars,
            "notes_per_bar": round(len(notes_all) / total_bars, 2) if total_bars else 0.0,
            "midi_min": min(midis) if midis else 0,
            "midi_max": max(midis) if midis else 0,
            "dur_min": round(min(durs), 3) if durs else 0.0,
            "dur_avg": round(sum(durs) / len(durs), 3) if durs else 0.0,
            "dur_max": round(max(durs), 3) if durs else 0.0,
            "dur_le_025": sum(1 for d in durs if d <= 0.25),
            "dur_025_100": sum(1 for d in durs if 0.25 < d <= 1.0),
            "dur_gt_100": sum(1 for d in durs if d > 1.0),
            "max_poly": max_ch_poly,
            "vel_avg": round(sum(vels) / len(vels), 1) if vels else 0.0,
        }

    # Cross-channel simultaneous polyphony & velocity sum across lead+arp channels
    lead_cids = ("ch_lead1", "ch_lead2", "ch_lead3", "ch_arp")
    for pat in proj.get("patterns", []):
        ev_all: list[tuple[float, int, int]] = []
        for tr in pat.get("tracks", []):
            if tr.get("channel_id") not in lead_cids:
                continue
            for n in tr.get("notes", []):
                sb = float(n.get("start_beat", 0.0))
                db = float(n.get("duration_beat", 0.25))
                v = int(n.get("velocity", 80))
                ev_all.append((sb, 1, v))
                ev_all.append((sb + db, -1, -v))
        if not ev_all:
            continue
        ev_all.sort(key=lambda x: (x[0], x[1]))
        cur_v = cur_vel = 0
        for _, dv, dvel in ev_all:
            cur_v += dv
            cur_vel += dvel
            if cur_v > max_sim_voices:
                max_sim_voices = cur_v
            if cur_vel > max_sim_vel_sum:
                max_sim_vel_sum = cur_vel

    return {
        "channels": per_channel,
        "max_simultaneous_voices": max_sim_voices,
        "max_simultaneous_vel_sum": max_sim_vel_sum,
    }


def compute_piano_summary(proj: dict[str, Any]) -> dict[str, Any]:
    """Summarize piano appearance bar ranges and note/rhythm characteristics."""
    pat_map = {p.get("id"): p for p in proj.get("patterns", [])}
    sections: list[dict[str, Any]] = []
    for cl in proj.get("arrangement", {}).get("pattern_clips", []):
        pid = cl.get("pattern_id")
        pat = pat_map.get(pid)
        if not pat:
            continue
        has_piano = any(tr.get("channel_id") == "ch_piano" and tr.get("notes") for tr in pat.get("tracks", []))
        if not has_piano:
            continue
        start_bar = int(cl.get("start_bar", 1))
        length_bars = int(pat.get("length_bars", 8)) * int(cl.get("repeat", 1))
        end_bar = start_bar + length_bars - 1
        note_count = sum(len(tr.get("notes", [])) for tr in pat.get("tracks", []) if tr.get("channel_id") == "ch_piano")
        sections.append({
            "pattern_id": pid,
            "start_bar": start_bar,
            "end_bar": end_bar,
            "bars": length_bars,
            "notes": note_count * int(cl.get("repeat", 1)),
        })
    return {
        "sections": sections,
        "section_str": ", ".join(f"{s['pattern_id']} (bars {s['start_bar']}-{s['end_bar']}, {s['notes']} notes)" for s in sections) or "none",
        "in_outro": any(s["end_bar"] >= 97 for s in sections),
    }


def compute_note_diff(base_project: dict[str, Any], target_project: dict[str, Any]) -> dict[str, Any]:
    """Count actual note differences (pitch, start_beat, duration_beat) total and by channel."""
    def _by_channel(p: dict[str, Any]) -> dict[str, list[tuple[str, float, float]]]:
        out: dict[str, list[tuple[str, float, float]]] = {}
        for pat in p.get("patterns", []):
            for tr in pat.get("tracks", []):
                cid = str(tr.get("channel_id", "unknown"))
                bucket = out.setdefault(cid, [])
                for n in tr.get("notes", []):
                    bucket.append((
                        str(n.get("pitch", "")),
                        float(n.get("start_beat", 0.0)),
                        float(n.get("duration_beat", 0.0)),
                    ))
        return out

    a_map = _by_channel(base_project)
    b_map = _by_channel(target_project)
    total_pitch = total_start = total_dur = 0
    by_channel: dict[str, dict[str, int]] = {}
    for cid in sorted(set(a_map) | set(b_map)):
        a = a_map.get(cid, [])
        b = b_map.get(cid, [])
        n = min(len(a), len(b))
        dp = sum(1 for i in range(n) if a[i][0] != b[i][0]) + abs(len(a) - len(b))
        ds = sum(1 for i in range(n) if abs(a[i][1] - b[i][1]) > 1e-6) + abs(len(a) - len(b))
        dd = sum(1 for i in range(n) if abs(a[i][2] - b[i][2]) > 1e-6) + abs(len(a) - len(b))
        total_pitch += dp
        total_start += ds
        total_dur += dd
        if dp or ds or dd:
            by_channel[cid] = {"pitch": dp, "start": ds, "duration": dd}
    return {"pitch": total_pitch, "start": total_start, "duration": total_dur, "by_channel": by_channel}


def generate_track_json_with_gemini(
    index: int,
    base_project: dict[str, Any],
    seed: int = 0,
    manifest_data: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], str, str]:
    """Generate a compact musical variation spec via Gemini API and apply to base_project."""
    api_key = (os.environ.get("GEMINI_API_KEY_DSP") or os.environ.get("GEMINI_API_KEY", "")).strip()
    fallback_reason = ""
    api_seed = (seed & 0x7FFFFFFF) or 1

    if api_key:
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=api_key)
            keys = ["Am", "Fm", "Dm", "Gm"]
            bpms = [138, 138, 140]
            target_key = keys[(index - 1) % len(keys)]
            target_bpm = bpms[(index - 1) % len(bpms)]
            model_name = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

            prompt = (
                f"Generate a compact Uplifting Trance musical variation JSON object for track #{index} (seed={api_seed}).\n"
                f"Make track #{index} musically distinct from other takes.\n"
                f"Return ONLY a single JSON object with these exact keys:\n"
                f'- "title": "Aurora Ascent CR-{index:02d}"\n'
                f'- "bpm": {target_bpm}\n'
                f'- "key": "{target_key}"\n'
                f'- "pitch_shift": integer chosen from [-4, -2, 2, 3, 5]\n'
                f'- "lead_topline_contour": one of ["arch", "ascending", "call_response"]\n'
                f'- "lead_rhythm_shift_beats": float chosen from [-0.25, 0.25, 0.5]\n'
                f'- "lead_duration_scale": float chosen from [0.75, 0.85, 1.15, 1.25]\n'
                f'- "arp_pattern_mode": one of ["octave_jump", "fifth_accent", "syncopated"]\n'
                f'- "piano_motif_mode": one of ["voicing_lift", "broken_arp", "spread"]\n'
                f'- "arp_cutoff_base": integer in [145..170]\n'
                f'- "arp_density": float chosen from [0.72, 0.85, 0.95, 1.0]\n'
                f'- "lead_gate_density": float chosen from [0.70, 0.85, 0.95, 1.0]\n'
                f'- "lead_subdivide": boolean (true or false)\n'
                f'- "mid_bass_vel_target": integer in [96..108]\n'
                f'- "sub_bass_vel_target": 114\n'
            )

            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.85,
                    seed=api_seed,
                    max_output_tokens=1024,
                ),
            )
            spec = json.loads(resp.text)
            if isinstance(spec, dict) and "pitch_shift" in spec:
                proj = apply_variation_and_manifest(base_project, spec, seed)
                return proj, f"Gemini API ({model_name})", ""
            fallback_reason = "gemini_invalid_spec_structure"
        except Exception as exc:
            fallback_reason = f"gemini_error: {exc}"
            print(f"[WARN] Gemini generation failed for track {index}, using deterministic variation fallback: {exc}")
    else:
        fallback_reason = "GEMINI_API_KEY is not set"

    rng = random.Random(seed)
    fallback_spec = {
        "title": f"Aurora Ascent CR-{index:02d}",
        "bpm": [138, 138, 140][(index - 1) % 3],
        "key": ["Am", "Fm", "Dm", "Gm"][(index - 1) % 4],
        "pitch_shift": [-4, -2, 2, 3, 5][rng.randrange(5)],
        "lead_topline_contour": ["arch", "ascending", "call_response"][(index - 1) % 3],
        "lead_rhythm_shift_beats": [-0.25, 0.25, 0.5][(index - 1) % 3],
        "lead_duration_scale": [0.8, 0.9, 1.15][(index - 1) % 3],
        "arp_pattern_mode": ["octave_jump", "fifth_accent", "syncopated"][(index - 1) % 3],
        "piano_motif_mode": ["voicing_lift", "broken_arp", "spread"][(index - 1) % 3],
        "arp_cutoff_base": rng.randint(145, 170),
        "mid_bass_vel_target": rng.randint(96, 108),
        "sub_bass_vel_target": 114,
    }
    proj = apply_variation_and_manifest(base_project, fallback_spec, seed)
    return proj, "Structured Variation Fallback (Aurora Ascent Spec)", fallback_reason


def run_generator(
    take_idx: int,
    seed: int,
    manifest_data: dict[str, Any],
    manifest_trace: dict[str, Any],
    work_dir: pathlib.Path = WORK_DIR,
    stem_override: str | None = None,
) -> tuple[pathlib.Path, dict[str, Any], pathlib.Path]:
    """Run one generation pass (JSON -> FLP) and return (flp_path, report_meta, json_path)."""
    work_dir.mkdir(parents=True, exist_ok=True)
    base_project = json.loads(BASE_JSON_PATH.read_text(encoding="utf-8"))
    stem = stem_override or f"aurora_ascent_cr_t{take_idx:02d}_s{seed}"
    json_path = work_dir / f"{stem}.json"
    flp_path = work_dir / f"{stem}.flp"

    project_data, source_mode, fallback_reason = generate_track_json_with_gemini(
        index=take_idx,
        base_project=base_project,
        seed=seed,
        manifest_data=manifest_data,
    )
    json_path.write_text(json.dumps(project_data, ensure_ascii=False, indent=2), encoding="utf-8")

    subprocess.run(
        [
            sys.executable,
            str(BUILD_FLP_PY),
            "--template",
            str(TEMPLATE_FLP),
            "--presets-dir",
            str(PRESETS_DIR),
            "--out",
            str(flp_path),
            str(json_path),
        ],
        check=True,
    )

    snare_check = detect_and_fix_break_single_snares(project_data, fix=False)
    meta_info = project_data.get("meta", {})
    report_meta = {
        "generation_mode": source_mode,
        "fallback_reason": fallback_reason,
        "seed": seed,
        "seed_raw": seed,
        "seed_int32": (seed & 0x7FFFFFFF) or 1,
        "take_idx": take_idx,
        "note_diff": compute_note_diff(base_project, project_data),
        "manifest_metrics": compute_manifest_metrics(project_data),
        "key_check": check_key_consistency(project_data),
        "drum_roles": compute_drum_role_stats(project_data),
        "lead_role_metrics": compute_lead_role_metrics(project_data),
        "piano_summary": compute_piano_summary(project_data),
        "break_single_snare_count": snare_check["count"],
        "break_single_snare_details": snare_check["details"],
        "main_lead_timbre": meta_info.get("main_lead_timbre", "synth"),
        "main_lead_preset": meta_info.get("main_lead_preset", "Sytrus_Lead_FatSaw.fst"),
        "main_lead_timbre_reason": meta_info.get("main_lead_timbre_reason", ""),
        "kick_change_summary": "ch_kick_dsp: FPC_Kit.fst(C2重複) -> FPC_Drums.fst(FPC 1 Kick.wav @ B4, vel=127, EQ2+Comp)",
        "lead_reverb_setting": "ch_lead1/ch_lead2: Fruity Reeverb 2 OFF (Dry, Delay 3 only on ch_lead1 synth)",
    }
    report_meta.update(manifest_trace)
    return flp_path, report_meta, json_path


def summarize_json_content_diff(json_a: dict[str, Any], json_b: dict[str, Any]) -> dict[str, Any]:
    """metaを除外し、生成JSONの音符・パラメータ実体に差分があるか検証する。"""
    def flatten_notes(doc: dict[str, Any]) -> list[tuple]:
        rows = []
        for pat in doc.get("patterns", []):
            pid = pat.get("id", "")
            for tr in pat.get("tracks", []):
                cid = tr.get("channel_id", "")
                for note in tr.get("notes", []):
                    rows.append((
                        pid,
                        cid,
                        note.get("pitch", note.get("midi")),
                        note.get("start_beat", note.get("step")),
                        note.get("duration_beat", note.get("len")),
                        note.get("velocity"),
                        note.get("cutoff"),
                    ))
        return rows

    notes_a = flatten_notes(json_a)
    notes_b = flatten_notes(json_b)
    min_len = min(len(notes_a), len(notes_b))
    note_diffs = 0
    first_diff = None
    for i in range(min_len):
        if notes_a[i] != notes_b[i]:
            note_diffs += 1
            if first_diff is None:
                first_diff = {"index": i, "a": list(notes_a[i]), "b": list(notes_b[i])}
    if len(notes_a) != len(notes_b):
        note_diffs += abs(len(notes_a) - len(notes_b))

    payload_a = {k: v for k, v in json_a.items() if k != "meta"}
    payload_b = {k: v for k, v in json_b.items() if k != "meta"}
    hash_a = hashlib.sha256(json.dumps(payload_a, sort_keys=True).encode("utf-8")).hexdigest()[:12]
    hash_b = hashlib.sha256(json.dumps(payload_b, sort_keys=True).encode("utf-8")).hexdigest()[:12]

    return {
        "note_count_a": len(notes_a),
        "note_count_b": len(notes_b),
        "note_diff_count": note_diffs,
        "first_note_diff": first_diff,
        "non_meta_sha256_a": hash_a,
        "non_meta_sha256_b": hash_b,
        "content_changed": (hash_a != hash_b) and (note_diffs > 0 or hash_a != hash_b),
    }


def verify_seed_effectiveness(
    batch_id: str,
    manifest_data: dict[str, Any],
    manifest_trace: dict[str, Any],
    fixed_take_idx: int = 1,
    work_dir: pathlib.Path = WORK_DIR,
) -> dict[str, Any]:
    """一変数対照: take_idx・manifestを固定し、seed（attempt 0 vs 1）のみを変更して差分を検証する。"""
    seed_a = derive_seed(batch_id, take_idx=fixed_take_idx, attempt=0)
    seed_b = derive_seed(batch_id, take_idx=fixed_take_idx, attempt=1)

    flp_a, meta_a, json_path_a = run_generator(
        take_idx=fixed_take_idx,
        seed=seed_a,
        manifest_data=manifest_data,
        manifest_trace=manifest_trace,
        work_dir=work_dir,
        stem_override=f"{batch_id}_t{fixed_take_idx:02d}_a0",
    )
    flp_b, meta_b, json_path_b = run_generator(
        take_idx=fixed_take_idx,
        seed=seed_b,
        manifest_data=manifest_data,
        manifest_trace=manifest_trace,
        work_dir=work_dir,
        stem_override=f"{batch_id}_t{fixed_take_idx:02d}_a1",
    )

    md5_a = calc_md5(flp_a)
    md5_b = calc_md5(flp_b)
    json_a = json.loads(json_path_a.read_text(encoding="utf-8"))
    json_b = json.loads(json_path_b.read_text(encoding="utf-8"))
    json_diff = summarize_json_content_diff(json_a, json_b)

    return {
        "fixed_take_idx": fixed_take_idx,
        "seed_a": seed_a,
        "md5_a": md5_a,
        "mode_a": meta_a.get("generation_mode"),
        "fallback_reason_a": meta_a.get("fallback_reason"),
        "seed_b": seed_b,
        "md5_b": md5_b,
        "mode_b": meta_b.get("generation_mode"),
        "fallback_reason_b": meta_b.get("fallback_reason"),
        "md5_changed": (md5_a != md5_b),
        "json_diff": json_diff,
        "seed_effective": (md5_a != md5_b) and json_diff["content_changed"],
    }


def build_execution_context(
    now: datetime.datetime | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build execution-unique timestamp, execution_id, and batch_id."""
    dt = (now or datetime.datetime.now(JST)).astimezone(JST)
    ts = dt.strftime("%Y%m%d_%H%M%S")
    env_map = env if env is not None else os.environ
    raw_exec = str(env_map.get("CLOUD_RUN_EXECUTION", "")).strip()
    if raw_exec:
        tail = raw_exec.split("-")[-1]
        cleaned_tail = re.sub(r"[^a-zA-Z0-9]", "", tail)[:8]
        cleaned_full = re.sub(r"[^a-zA-Z0-9]", "", raw_exec)[-8:]
        exec_short = cleaned_tail or cleaned_full or uuid.uuid4().hex[:6]
        execution_id = raw_exec
    else:
        exec_short = uuid.uuid4().hex[:6]
        execution_id = f"local-{exec_short}"
    return {
        "ts": ts,
        "execution_id": execution_id,
        "execution_short": exec_short,
        "batch_id": f"{ts}_{exec_short}",
    }


def drive_file_exists(drive_service: Any, folder_id: str, filename: str) -> bool:
    """Return True if a non-trashed file with the exact name already exists in folder_id."""
    escaped = filename.replace("'", "\\'")
    q = f"'{folder_id}' in parents and name = '{escaped}' and trashed = false"
    res = drive_service.files().list(q=q, fields="files(id, name)", pageSize=1).execute()
    return bool(res.get("files"))


def ensure_unique_drive_stem(drive_service: Any, folder_id: str, base_stem: str) -> str:
    """Ensure none of <stem>.json, <stem>.flp, <stem>_report.md already exist in Drive folder."""
    candidates = [base_stem] + [f"{base_stem}_r{n}" for n in range(2, 21)]
    for cand in candidates:
        targets = (f"{cand}.json", f"{cand}.flp", f"{cand}_report.md")
        if not any(drive_file_exists(drive_service, folder_id, name) for name in targets):
            return cand
    while True:
        cand = f"{base_stem}_{uuid.uuid4().hex[:4]}"
        targets = (f"{cand}.json", f"{cand}.flp", f"{cand}_report.md")
        if not any(drive_file_exists(drive_service, folder_id, name) for name in targets):
            return cand


def upload_to_drive(drive_service: Any, folder_id: str, file_path: pathlib.Path, mime_type: str) -> str:
    """Upload a local file to the target Google Drive folder without creating duplicate names."""
    upload_name = file_path.name
    while drive_file_exists(drive_service, folder_id, upload_name):
        upload_name = f"{file_path.stem}_{uuid.uuid4().hex[:4]}{file_path.suffix}"
    metadata = {"name": upload_name, "parents": [folder_id]}
    media = MediaFileUpload(str(file_path), mimetype=mime_type, resumable=True)
    created = (
        drive_service.files()
        .create(body=metadata, media_body=media, fields="id,name,webViewLink")
        .execute()
    )
    print(f"Uploaded to Drive: {created.get('name')} (id={created.get('id')})")
    return created.get("id", "")


def main() -> None:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    download_fx_presets_from_gcs()

    manifest_data, manifest_trace = load_manifest_with_trace(MANIFEST_PATH)
    track_count = int(os.environ.get("TRACK_COUNT", "3"))
    drive_folder_id = os.environ.get("DRIVE_FOLDER_ID", RECENT_MD5_DRIVE_PARENT_ID)
    exec_ctx = build_execution_context()
    batch_id = exec_ctx["batch_id"]
    execution_id = exec_ctx["execution_id"]
    execution_short = exec_ctx["execution_short"]

    oauth_json = os.environ.get("DRIVE_OAUTH_TOKEN_JSON", "").strip()
    if oauth_json:
        creds = UserCredentials.from_authorized_user_info(
            json.loads(oauth_json),
            scopes=["https://www.googleapis.com/auth/drive"],
        )
    else:
        creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/drive"])
    drive_service = build_drive_service("drive", "v3", credentials=creds)

    state_store = DriveStateStore(drive_service=drive_service, handoff_parent_id=drive_folder_id)
    state_warning = ""
    try:
        known_md5s = set(state_store.load(limit=RECENT_MD5_LIMIT))
    except Exception as exc:
        known_md5s = set()
        state_warning = f"state_load_failed: {exc}"
        print(f"[WARN] {state_warning}")

    batch_md5s: set[str] = set()
    for i in range(1, track_count + 1):
        base_stem = f"aurora_ascent_cr_{batch_id}_t{i:02d}"
        stem = ensure_unique_drive_stem(drive_service, drive_folder_id, base_stem)
        flp_path = WORK_DIR / f"{stem}.flp"
        json_path = WORK_DIR / f"{stem}.json"
        report_path = WORK_DIR / f"{stem}_report.md"

        report_meta: dict[str, Any] = {}
        md5_hex = ""
        seed = 0
        dedup_status = "DUPLICATE"
        dedup_reason = ""

        for attempt in range(MAX_DEDUP_ATTEMPTS):
            seed = derive_seed(batch_id, i, attempt)
            flp_path, report_meta, json_path = run_generator(
                take_idx=i,
                seed=seed,
                manifest_data=manifest_data,
                manifest_trace=manifest_trace,
                work_dir=WORK_DIR,
                stem_override=stem,
            )
            md5_hex = calc_md5(flp_path)
            if md5_hex not in known_md5s and md5_hex not in batch_md5s:
                dedup_status = "UNIQUE"
                dedup_reason = ""
                break
            dedup_reason = f"matched_existing_md5_at_attempt_{attempt}"
            print(f"[WARN] DUPLICATE_MD5: take=t{i:02d} attempt={attempt} seed={seed} md5={md5_hex}")

        batch_md5s.add(md5_hex)
        known_md5s.add(md5_hex)
        try:
            state_store.save(md5_hex, batch_id=batch_id, take_idx=i, limit=RECENT_MD5_LIMIT)
        except Exception as exc:
            save_warn = f"state_save_failed: {exc}"
            state_warning = f"{state_warning}; {save_warn}".strip("; ")
            print(f"[WARN] {save_warn}")

        report_meta.update({
            "batch_id": batch_id,
            "execution_id": execution_id,
            "execution_short": execution_short,
            "take_idx": i,
            "seed": seed,
            "flp_filename": flp_path.name,
            "flp_md5": md5_hex,
            "dedup_status": dedup_status,
            "dedup_reason": dedup_reason,
            "state_store_uri": f"gdrive://{drive_folder_id}/{STATE_FOLDER_NAME}/{STATE_FILE_NAME}",
            "state_warning": state_warning,
        })

        project_data = json.loads(json_path.read_text(encoding="utf-8"))
        validation = validate_flp(flp_path)
        report_md = build_report_md(
            stem,
            project_data,
            validation,
            report_meta.get("generation_mode", "unknown"),
            report_meta=report_meta,
        )
        report_path.write_text(report_md, encoding="utf-8")
        print(json.dumps({
            "event": "track_generated",
            "stem": stem,
            "batch_id": batch_id,
            "execution_id": execution_id,
            "take_idx": i,
            "flp_md5": md5_hex,
            "manifest_source": report_meta.get("manifest_source", "unknown"),
            "manifest_version": report_meta.get("manifest_version", "unknown"),
            "manifest_commit": report_meta.get("manifest_commit", "unknown"),
            "manifest_sha256": report_meta.get("manifest_sha256", report_meta.get("manifest_sha256_12", "unknown")),
            "manifest_fallback_reason": report_meta.get("manifest_fallback_reason", "none"),
            "valid": bool(validation.get("valid")),
        }, ensure_ascii=False))

        if not validation["valid"]:
            raise RuntimeError(f"Validation failed for {stem}: {validation['errors']}")

        upload_to_drive(drive_service, drive_folder_id, json_path, "application/json")
        upload_to_drive(drive_service, drive_folder_id, flp_path, "application/octet-stream")
        upload_to_drive(drive_service, drive_folder_id, report_path, "text/markdown")

    print(f"Completed Cloud Run FLP batch: {track_count} tracks generated & uploaded.")


if __name__ == "__main__":
    main()
