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
import shutil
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

from archetypes import (  # noqa: E402
    ARRANGEMENT_ARCHETYPES,
    extract_cr_suffix,
    resolve_manifest_rule_keys,
    select_arrangement_archetype,
    select_track_concept,
)
from blueprint import (  # noqa: E402
    BLUEPRINT_PROTOTYPE_ARCHETYPE,
    build_project_from_blueprint,
    compute_motif_similarity,
    generate_blueprint_with_gemini,
    generate_deterministic_blueprint,
)
from build_midi import pitch_to_midi, project_to_midi_bytes  # noqa: E402
from manifest_loader import load_manifest_with_trace as _load_dynamic_manifest_with_trace  # noqa: E402
from midi_to_flp import convert_midi_to_flp, resolve_playlist_track  # noqa: E402
from review import build_report_md  # noqa: E402
from sample_guard import load_samples_manifest  # noqa: E402
from validator import (  # noqa: E402
    compare_structure_diversity,
    compute_structure_signature,
    validate_blueprint_vs_flp,
    validate_flp,
    validate_midi,
    validate_midi_vs_flp,
)
from vst_router import resolve_batch_vst_routing  # noqa: E402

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

    def load_structures(self, limit: int = 10) -> list[dict[str, Any]]:
        doc = self._load_raw()
        entries = doc.get("recent_structures", [])[-limit:]
        return [e for e in entries if isinstance(e, dict)]

    def save(
        self,
        md5_hex: str,
        batch_id: str,
        take_idx: int,
        limit: int = RECENT_MD5_LIMIT,
        structure_sig: dict[str, Any] | None = None,
    ) -> None:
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
        if structure_sig is not None:
            structs = doc.get("recent_structures", [])
            structs.append(structure_sig)
            doc["recent_structures"] = structs[-10:]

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
        "midi_min": 60,
        "midi_max": 86,
        "max_dur": 1.5,
        "vel_min": 84,
        "vel_max": 115,
    },
    "ch_lead2": {
        "role": "sub_lead",
        "label": "Sub Lead",
        "midi_min": 60,
        "midi_max": 82,
        "max_dur": 1.0,
        "vel_min": 62,
        "vel_max": 86,
    },
    "ch_lead3": {
        "role": "lead_accent",
        "label": "Lead Accent",
        "midi_min": 64,
        "midi_max": 88,
        "max_dur": 0.5,
        "vel_min": 55,
        "vel_max": 72,
    },
    "ch_arp": {
        "role": "arp",
        "label": "Arp Backing",
        "midi_min": 48,
        "midi_max": 74,
        "max_dur": 0.45,
        "vel_min": 72,
        "vel_max": 108,
    },
}

# Structural Arrangement Plans (selected BEFORE note generation)
ARRANGEMENT_PLANS: dict[str, dict[str, Any]] = {
    "classic_extended_128": {
        "id": "classic_extended_128",
        "name": "Classic Extended 128 (Single Double-Drop)",
        "total_bars": 128,
        "drop_count": 2,
        "outro_start_bar": 97,
        "sections": [
            {"name": "intro", "kind": "intro", "start_bar": 1, "bars": 16},
            {"name": "groove", "kind": "groove", "start_bar": 17, "bars": 16},
            {"name": "breakdown", "kind": "breakdown", "start_bar": 33, "bars": 16},
            {"name": "buildup", "kind": "buildup", "start_bar": 49, "bars": 16},
            {"name": "drop1", "kind": "drop1", "start_bar": 65, "bars": 16},
            {"name": "drop2", "kind": "drop2", "start_bar": 81, "bars": 16},
            {"name": "outro_groove", "kind": "outro_groove", "start_bar": 97, "bars": 16},
            {"name": "outro", "kind": "outro", "start_bar": 113, "bars": 16},
        ],
        "piano_sections": ["breakdown", "buildup"],
        "pad_sections": ["groove", "breakdown", "buildup", "drop1", "drop2"],
        "lead_sections": ["buildup", "drop1", "drop2"],
    },
    "double_drop_144": {
        "id": "double_drop_144",
        "name": "Double Drop 144 (Mid-Breakdown Split)",
        "total_bars": 144,
        "drop_count": 2,
        "outro_start_bar": 113,
        "sections": [
            {"name": "intro", "kind": "intro", "start_bar": 1, "bars": 16},
            {"name": "groove", "kind": "groove", "start_bar": 17, "bars": 16},
            {"name": "breakdown", "kind": "breakdown", "start_bar": 33, "bars": 16},
            {"name": "buildup1", "kind": "buildup", "start_bar": 49, "bars": 8},
            {"name": "drop1", "kind": "drop1", "start_bar": 57, "bars": 16},
            {"name": "mid_breakdown", "kind": "breakdown", "start_bar": 73, "bars": 16},
            {"name": "buildup2", "kind": "buildup", "start_bar": 89, "bars": 8},
            {"name": "drop2", "kind": "drop2", "start_bar": 97, "bars": 16},
            {"name": "outro_groove", "kind": "outro_groove", "start_bar": 113, "bars": 16},
            {"name": "outro", "kind": "outro", "start_bar": 129, "bars": 16},
        ],
        "piano_sections": ["breakdown", "mid_breakdown"],
        "pad_sections": ["groove", "breakdown", "buildup1", "drop1", "mid_breakdown", "buildup2", "drop2"],
        "lead_sections": ["buildup1", "drop1", "buildup2", "drop2"],
    },
    "radio_punch_112": {
        "id": "radio_punch_112",
        "name": "Radio Punch 112 (Compact Intro/Build)",
        "total_bars": 112,
        "drop_count": 2,
        "outro_start_bar": 81,
        "sections": [
            {"name": "intro", "kind": "intro", "start_bar": 1, "bars": 8},
            {"name": "groove", "kind": "groove", "start_bar": 9, "bars": 16},
            {"name": "breakdown", "kind": "breakdown", "start_bar": 25, "bars": 16},
            {"name": "buildup", "kind": "buildup", "start_bar": 41, "bars": 8},
            {"name": "drop1", "kind": "drop1", "start_bar": 49, "bars": 16},
            {"name": "drop2", "kind": "drop2", "start_bar": 65, "bars": 16},
            {"name": "outro_groove", "kind": "outro_groove", "start_bar": 81, "bars": 16},
            {"name": "outro", "kind": "outro", "start_bar": 97, "bars": 16},
        ],
        "piano_sections": ["breakdown", "buildup"],
        "pad_sections": ["groove", "breakdown", "buildup", "drop1", "drop2"],
        "lead_sections": ["buildup", "drop1", "drop2"],
    },
    "progressive_anthem_120": {
        "id": "progressive_anthem_120",
        "name": "Progressive Anthem 120 (Extended 24-Bar Break)",
        "total_bars": 120,
        "drop_count": 2,
        "outro_start_bar": 89,
        "sections": [
            {"name": "intro", "kind": "intro", "start_bar": 1, "bars": 16},
            {"name": "groove", "kind": "groove", "start_bar": 17, "bars": 8},
            {"name": "breakdown", "kind": "breakdown", "start_bar": 25, "bars": 24},
            {"name": "buildup", "kind": "buildup", "start_bar": 49, "bars": 8},
            {"name": "drop1", "kind": "drop1", "start_bar": 57, "bars": 16},
            {"name": "drop2", "kind": "drop2", "start_bar": 73, "bars": 16},
            {"name": "outro_groove", "kind": "outro_groove", "start_bar": 89, "bars": 16},
            {"name": "outro", "kind": "outro", "start_bar": 105, "bars": 16},
        ],
        "piano_sections": ["groove", "breakdown", "buildup"],
        "pad_sections": ["groove", "breakdown", "buildup", "drop1", "drop2"],
        "lead_sections": ["buildup", "drop1", "drop2"],
    },
}

CHORD_PROGRESSIONS: dict[str, dict[str, Any]] = {
    "classic_vi_iv_i_v": {
        "id": "classic_vi_iv_i_v",
        "label": "i - VI - III - VII | i - VI - iv - V",
        "degrees": [0, 5, 2, 6, 0, 5, 3, 4],
    },
    "euphoric_i_vii_vi_vii": {
        "id": "euphoric_i_vii_vi_vii",
        "label": "i - VII - VI - VII | i - III - VI - V",
        "degrees": [0, 6, 5, 6, 0, 2, 5, 4],
    },
    "emotional_vi_iii_vii_iv": {
        "id": "emotional_vi_iii_vii_iv",
        "label": "VI - VII - i - III | VI - iv - i - V",
        "degrees": [5, 6, 0, 2, 5, 3, 0, 4],
    },
    "driving_i_iv_vi_v": {
        "id": "driving_i_iv_vi_v",
        "label": "i - iv - VI - V | i - III - VII - V",
        "degrees": [0, 3, 5, 4, 0, 2, 6, 4],
    },
}

RHYTHM_PATTERNS: dict[str, dict[str, Any]] = {
    "classic_16th_drive": {
        "id": "classic_16th_drive",
        "label": "Classic 16th Hat Drive + Offbeat Open Hat",
    },
    "offbeat_open_ride": {
        "id": "offbeat_open_ride",
        "label": "Offbeat Open Hat + 8th Ride/Clap Layer",
    },
    "syncopated_tribal_perc": {
        "id": "syncopated_tribal_perc",
        "label": "Syncopated 16th Perc + 8th Hat Groove",
    },
    "sparse_anthem_groove": {
        "id": "sparse_anthem_groove",
        "label": "Sparse 8th Intro/Groove + Climax 16th Drop2",
    },
}

LEAD_MOTIF_STYLES: dict[str, dict[str, Any]] = {
    "arch_phrase_gap": {
        "id": "arch_phrase_gap",
        "contour": "arch",
        "apex": "bar8_and_bar16",
        "rest_rule": "bar4_beat3_4_breath",
        "rhythm": "trance_gate_332",
    },
    "ascending_climb": {
        "id": "ascending_climb",
        "contour": "ascending",
        "apex": "bar15_climax",
        "rest_rule": "bar2_beat4_breath",
        "rhythm": "dotted_8th_drive",
    },
    "call_response_space": {
        "id": "call_response_space",
        "contour": "call_response",
        "apex": "bar6_and_bar14",
        "rest_rule": "2bar_call_2bar_answer",
        "rhythm": "lyrical_quarter_8th",
    },
    "syncopated_stab_hook": {
        "id": "syncopated_stab_hook",
        "contour": "arch",
        "apex": "bar3_early_hook",
        "rest_rule": "beat4_stab_gap",
        "rhythm": "syncopated_stabs",
    },
}


def choose_main_lead_timbre(
    spec: dict[str, Any],
    target_key: str,
    contour: str,
    prev_main_lead_timbre: str | None = None,
    preferred_synth_preset: str | None = None,
    preferred_synth_label: str | None = None,
) -> tuple[str, str, str, str]:
    """Select Main Lead timbre (default: Synth; piano only as explicit non-consecutive exception)."""
    explicit = str(spec.get("main_lead_timbre", "")).strip().lower()
    synth_preset = preferred_synth_preset or "Sytrus_Lead_FatSaw.fst"
    synth_label = preferred_synth_label or "Main Lead (Fat Saw)"
    if explicit == "piano":
        if prev_main_lead_timbre == "piano":
            reason = (
                f"{synth_label} selected (key={target_key}, contour={contour}: "
                f"consecutive piano lead blocked -> fallback to {synth_preset})"
            )
            return "synth", synth_preset, synth_label, reason
        exc_detail = str(spec.get("piano_exception_reason", "")).strip() or "explicit main_lead_timbre=piano request"
        reason = (
            f"[EXCEPTION] Grand Piano selected (key={target_key}, contour={contour}: "
            f"{exc_detail}; break/build motif carried by Sytrus_Piano_Grand)"
        )
        return "piano", "Sytrus_Piano_Grand.fst", "Main Lead (Grand Piano)", reason
    reason = (
        f"{synth_label} selected (key={target_key}, contour={contour}, preset={synth_preset}: "
        "piano states motif in break/build and synth carries the drop)"
    )
    return "synth", synth_preset, synth_label, reason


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


def _scale_degrees(scale_pcs: set[int], root_pc: int) -> list[int]:
    sorted_pcs = sorted(scale_pcs)
    root_idx = sorted_pcs.index(root_pc) if root_pc in sorted_pcs else 0
    return [sorted_pcs[(root_idx + i) % len(sorted_pcs)] for i in range(7)]


def _pc_to_midi(pc: int, octave: int) -> int:
    return (octave + 1) * 12 + pc


def _apply_section_length_variation(plan: dict[str, Any], seed: int) -> dict[str, Any]:
    """Apply seed-driven section length branching and recompute start_bar / total_bars."""
    rng = random.Random(seed ^ 0x5A17C0DE)
    sections = plan.get("sections", [])
    if not sections:
        return plan

    length_choices = {
        "intro": [8, 16],
        "groove": [8, 16],
        "breakdown": [16, 24],
        "buildup": [8, 16],
        "drop1": [16, 24],
        "drop2": [16, 24],
        "outro_groove": [8, 16],
        "outro": [8, 16],
    }
    cur_bar = 1
    outro_start_bar = None
    for sec in sections:
        skind = str(sec.get("kind", ""))
        choices = length_choices.get(skind)
        if choices and rng.random() < 0.55:
            sec["bars"] = rng.choice(choices)
        sec["start_bar"] = cur_bar
        if skind == "outro_groove" and outro_start_bar is None:
            outro_start_bar = cur_bar
        cur_bar += int(sec["bars"])

    plan["total_bars"] = cur_bar - 1
    if outro_start_bar is not None:
        plan["outro_start_bar"] = outro_start_bar
    return plan


def select_arrangement_plan(
    spec: dict[str, Any],
    seed: int,
    take_idx: int | None = None,
    candidate_ids: list[str] | None = None,
) -> tuple[dict[str, Any], str]:
    """Select an arrangement plan before note generation (seed-driven, independent of take_idx)."""
    explicit_id = str(spec.get("arrangement_plan_id", "")).strip()
    if explicit_id and explicit_id in ARRANGEMENT_PLANS:
        plan = copy.deepcopy(ARRANGEMENT_PLANS[explicit_id])
        if take_idx is not None and not spec.get("legacy_fixed_arrangement"):
            plan = _apply_section_length_variation(plan, seed)
        sec_lens = "/".join(str(s["bars"]) for s in plan.get("sections", []))
        return plan, f"concept/spec arrangement_plan_id={explicit_id} [bars={plan['total_bars']}: {sec_lens}]"

    # Preserve classic 128-bar layout when called directly without take_idx (e.g. legacy unit tests)
    if spec.get("legacy_fixed_arrangement") or take_idx is None:
        plan = copy.deepcopy(ARRANGEMENT_PLANS["classic_extended_128"])
        return plan, "default classic_extended_128 (take_idx=None)"

    valid_cands = [k for k in (candidate_ids or []) if k in ARRANGEMENT_PLANS]
    plan_keys = valid_cands or list(ARRANGEMENT_PLANS.keys())
    rng = random.Random(seed ^ 0x11A2B3C4)
    chosen_id = rng.choice(plan_keys)
    plan = copy.deepcopy(ARRANGEMENT_PLANS[chosen_id])
    plan = _apply_section_length_variation(plan, seed)
    sec_lens = "/".join(str(s["bars"]) for s in plan.get("sections", []))
    return plan, f"seed-selected ({seed}) -> {chosen_id} [bars={plan['total_bars']}: {sec_lens}]"


def select_chord_progression(
    spec: dict[str, Any],
    seed: int,
    take_idx: int = 1,
    target_key: str = "Am",
    candidate_ids: list[str] | None = None,
) -> tuple[dict[str, Any], str]:
    """Select a diatonic chord progression via seed (independent of take_idx)."""
    explicit_id = str(spec.get("chord_progression_id", "")).strip()
    if explicit_id and explicit_id in CHORD_PROGRESSIONS:
        prog = copy.deepcopy(CHORD_PROGRESSIONS[explicit_id])
        return prog, f"explicit spec chord_progression_id={explicit_id} (key={target_key})"

    valid_cands = [k for k in (candidate_ids or []) if k in CHORD_PROGRESSIONS]
    prog_keys = valid_cands or list(CHORD_PROGRESSIONS.keys())
    rng = random.Random(seed ^ 0x22D4E5F6)
    chosen_id = rng.choice(prog_keys)
    prog = copy.deepcopy(CHORD_PROGRESSIONS[chosen_id])
    return prog, f"seed-selected for key={target_key}, seed={seed} -> {prog['label']}"


def select_rhythm_pattern(
    spec: dict[str, Any],
    seed: int,
    take_idx: int = 1,
    candidate_ids: list[str] | None = None,
) -> tuple[dict[str, Any], str]:
    """Select drum rhythm pattern style via seed (independent of take_idx)."""
    explicit_id = str(spec.get("rhythm_pattern_mode", "")).strip()
    if explicit_id and explicit_id in RHYTHM_PATTERNS:
        rp = copy.deepcopy(RHYTHM_PATTERNS[explicit_id])
        return rp, f"explicit spec rhythm_pattern_mode={explicit_id}"

    valid_cands = [k for k in (candidate_ids or []) if k in RHYTHM_PATTERNS]
    rp_keys = valid_cands or list(RHYTHM_PATTERNS.keys())
    rng = random.Random(seed ^ 0x337799BB)
    chosen_id = rng.choice(rp_keys)
    rp = copy.deepcopy(RHYTHM_PATTERNS[chosen_id])
    return rp, f"seed-selected (seed={seed}) -> {chosen_id}"


def select_lead_motif_style(
    spec: dict[str, Any],
    seed: int,
    take_idx: int = 1,
    candidate_ids: list[str] | None = None,
) -> tuple[dict[str, Any], str]:
    """Select lead motif style via seed (independent of take_idx)."""
    explicit_id = str(spec.get("lead_motif_style", "")).strip()
    if explicit_id and explicit_id in LEAD_MOTIF_STYLES:
        ms = copy.deepcopy(LEAD_MOTIF_STYLES[explicit_id])
        return ms, f"explicit spec lead_motif_style={explicit_id}"

    contour = str(spec.get("lead_topline_contour", "")).strip()
    valid_cands = [k for k in (candidate_ids or []) if k in LEAD_MOTIF_STYLES]
    base_pool = valid_cands or list(LEAD_MOTIF_STYLES.keys())
    matching = [k for k in base_pool if LEAD_MOTIF_STYLES[k]["contour"] == contour] if contour else []
    pool = matching or base_pool
    rng = random.Random(seed ^ 0x4488AACC)
    chosen_id = rng.choice(pool)
    ms = copy.deepcopy(LEAD_MOTIF_STYLES[chosen_id])
    return ms, f"seed-selected via contour={contour or 'auto'}, seed={seed} -> {chosen_id}"


def _format_chord_progression(
    target_key: str,
    prog_degrees: list[int],
    seventh_positions: list[int] | None = None,
) -> str:
    """Format prog_degrees into concrete chord names, applying 7th ONLY at key positions and capping dominant 7th."""
    is_minor = target_key.endswith("m")
    root_name = target_key[:-1] if is_minor else target_key
    root_pc = NOTE_NAMES.index(root_name) if root_name in NOTE_NAMES else 9
    intervals = [0, 2, 3, 5, 7, 8, 10] if is_minor else [0, 2, 4, 5, 7, 9, 11]
    triad_q = ["m", "dim", "", "m", "m", "", ""] if is_minor else ["", "m", "m", "", "", "m", "dim"]
    sev_q = ["m7", "m7b5", "maj7", "m7", "m7", "maj7", "7"] if is_minor else ["maj7", "m7", "m7", "maj7", "7", "m7", "m7b5"]
    sev_set = set(seventh_positions if seventh_positions is not None else [2])
    if len(sev_set) >= 4:
        sev_set = {0}
    dom_deg = 6 if is_minor else 4
    dom7_used = False
    chords: list[str] = []
    for idx, d in enumerate(prog_degrees[:8]):
        d_mod = d % 7
        pc = (root_pc + intervals[d_mod]) % 12
        use_7th = (idx % 4) in sev_set
        if use_7th and d_mod == dom_deg:
            if dom7_used:
                use_7th = False
            else:
                dom7_used = True
        q = sev_q[d_mod] if use_7th else triad_q[d_mod]
        chords.append(f"{NOTE_NAMES[pc]}{q}")
    if len(chords) == 8:
        return f"{' - '.join(chords[:4])} | {' - '.join(chords[4:])}"
    return " - ".join(chords)


def _build_pad_patterns(
    scale_pcs: set[int],
    root_pc: int,
    prog_degrees: list[int],
    rootless: bool = False,
    sustain_8beat: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build diatonic Warm Pad patterns (16-bar main + 8-bar turnaround) aligned to prog_degrees."""
    deg = _scale_degrees(scale_pcs, root_pc)

    def _chord_notes(d_idx: int, start_beat: float, vel: int, slot_idx: int = 0) -> list[dict[str, Any]]:
        c_root = _pc_to_midi(deg[d_idx], 4)
        c_third = _pc_to_midi(deg[(d_idx + 2) % 7], 4)
        if c_third < c_root:
            c_third += 12
        c_fifth = _pc_to_midi(deg[(d_idx + 4) % 7], 4)
        if c_fifth < c_third:
            c_fifth += 12
        c_sev = _pc_to_midi(deg[(d_idx + 6) % 7], 4)
        if c_sev < c_fifth:
            c_sev += 12
        use_7th = (slot_idx % 4 == 2)
        if sustain_8beat:
            voices = (c_root, c_third, c_fifth, c_sev) if use_7th else (c_root, c_third, c_fifth)
        elif rootless:
            c_ninth = _pc_to_midi(deg[(d_idx + 1) % 7], 5)
            voices = (c_third, c_fifth, c_sev, c_ninth) if use_7th else (c_third, c_fifth, c_root + 12)
        else:
            voices = (c_root, c_third, c_fifth, c_sev) if use_7th else (c_root, c_third, c_fifth)
        return [
            {"pitch": midi_to_pitch(m), "start_beat": round(start_beat, 3), "duration_beat": 7.8, "velocity": vel}
            for m in voices
        ]

    pad_main_notes: list[dict[str, Any]] = []
    for slot_idx, d_idx in enumerate(prog_degrees[:8]):
        pad_main_notes.extend(_chord_notes(d_idx, slot_idx * 8.0, 54, slot_idx=slot_idx))

    pad_turn_notes: list[dict[str, Any]] = []
    for slot_idx, d_idx in enumerate(prog_degrees[4:8]):
        pad_turn_notes.extend(_chord_notes(d_idx, slot_idx * 8.0, 60, slot_idx=slot_idx + 4))

    return (
        {
            "id": "pat_pad_am",
            "name": "Warm Pad 16bar",
            "length_bars": 16,
            "tracks": [{"channel_id": "ch_pad", "notes": pad_main_notes}],
        },
        {
            "id": "pat_pad_turn",
            "name": "Warm Pad Turnaround 8bar",
            "length_bars": 8,
            "tracks": [{"channel_id": "ch_pad", "notes": pad_turn_notes}],
        },
    )


def _apply_rhythm_style(proj: dict[str, Any], rhythm_mode: str, rng: random.Random) -> None:
    """Apply selected rhythm pattern style to ch_drums while preserving 4-on-floor kick and clean breaks."""
    for pat in proj.get("patterns", []):
        pid = str(pat.get("id", ""))
        if not pid.startswith("pat_drm_") or pid.startswith("pat_drm_bld"):
            continue
        length_bars = int(pat.get("length_bars", 16))
        for tr in pat.get("tracks", []):
            if str(tr.get("channel_id", "")) != "ch_drums":
                continue
            notes = tr.get("notes", [])
            # Preserve kick (C2/B1) and core beat-2/4 snare/clap (D2/D#2), rebuild hats & perc by style
            core_notes = [
                n for n in notes
                if str(n.get("pitch", "")) in ("C2", "B1", "D2", "D#2", "E2")
            ]
            if rhythm_mode == "classic_16th_drive":
                # Keep original hats/perc with slight velocity humanization
                tr["notes"] = notes
                continue

            styled_notes = list(core_notes)
            for bar in range(length_bars):
                b0 = bar * 4.0
                if rhythm_mode == "offbeat_open_ride":
                    # Emphasize offbeat open hats (A#2) + 8th ride (C#3 in drops) + beat-4 layered clap
                    for beat in range(4):
                        styled_notes.append({"pitch": "F#2", "start_beat": b0 + beat, "duration_beat": 0.2, "velocity": 76 + rng.randint(-4, 4)})
                        styled_notes.append({"pitch": "A#2", "start_beat": b0 + beat + 0.5, "duration_beat": 0.35, "velocity": 88 + rng.randint(-4, 4)})
                        if "drp" in pid:
                            styled_notes.append({"pitch": "C#3", "start_beat": b0 + beat + 0.5, "duration_beat": 0.25, "velocity": 68})
                    if bar % 2 == 1 and "drp" in pid:
                        styled_notes.append({"pitch": "D2", "start_beat": b0 + 3.0, "duration_beat": 0.25, "velocity": 94})
                elif rhythm_mode == "syncopated_tribal_perc":
                    # 8th closed hats + offbeat open hats + syncopated 16th perc (F2/G2)
                    for beat in range(4):
                        styled_notes.append({"pitch": "F#2", "start_beat": b0 + beat, "duration_beat": 0.2, "velocity": 74})
                        styled_notes.append({"pitch": "A#2", "start_beat": b0 + beat + 0.5, "duration_beat": 0.3, "velocity": 84})
                        if pid in ("pat_drm_grv", "pat_drm_drp1", "pat_drm_drp2"):
                            perc_p = "F2" if (beat % 2 == 0) else "G2"
                            styled_notes.append({"pitch": perc_p, "start_beat": b0 + beat + 0.75, "duration_beat": 0.2, "velocity": 72 + rng.randint(-5, 5)})
                            if "drp2" in pid and beat in (1, 3):
                                styled_notes.append({"pitch": "A2", "start_beat": b0 + beat + 0.25, "duration_beat": 0.2, "velocity": 66})
                    if bar in (7, 15) and "drp" in pid:
                        styled_notes.append({"pitch": "D2", "start_beat": b0 + 3.5, "duration_beat": 0.2, "velocity": 90})
                elif rhythm_mode == "sparse_anthem_groove":
                    # Cleaner 8th hats in intro/groove, 16th closed hats only in Drop 2, ride accent every 4 bars
                    step = 0.25 if "drp2" in pid else 0.5
                    t = 0.0
                    while t < 3.9:
                        p = "A#2" if (abs((t % 1.0) - 0.5) < 0.01 and pid != "pat_drm_intro") else "F#2"
                        vel = 86 if p == "A#2" else 70
                        styled_notes.append({"pitch": p, "start_beat": round(b0 + t, 3), "duration_beat": 0.2, "velocity": vel})
                        t += step
                    if bar % 4 == 0 and "drp" in pid:
                        styled_notes.append({"pitch": "C#3", "start_beat": b0, "duration_beat": 0.5, "velocity": 82})

            tr["notes"] = sorted(styled_notes, key=lambda n: (float(n.get("start_beat", 0.0)), str(n.get("pitch", ""))))


def _slice_pattern(
    pat: dict[str, Any],
    new_id: str,
    new_name: str,
    target_bars: int,
    offset_bars: int = 0,
) -> dict[str, Any]:
    """Slice a pattern to target_bars starting at offset_bars."""
    sliced = copy.deepcopy(pat)
    sliced["id"] = new_id
    sliced["name"] = new_name
    sliced["length_bars"] = target_bars
    start_b = offset_bars * 4.0
    end_b = (offset_bars + target_bars) * 4.0
    for tr in sliced.get("tracks", []):
        kept = []
        for n in tr.get("notes", []):
            sb = float(n.get("start_beat", 0.0))
            if start_b <= sb < end_b:
                nn = copy.deepcopy(n)
                nn["start_beat"] = round(sb - start_b, 3)
                if nn["start_beat"] + float(nn.get("duration_beat", 0.25)) > target_bars * 4.0:
                    nn["duration_beat"] = round(max(0.125, target_bars * 4.0 - nn["start_beat"] - 0.02), 3)
                kept.append(nn)
        tr["notes"] = kept
    return sliced


def _build_piano_patterns(
    scale_pcs: set[int],
    root_pc: int,
    piano_mode: str,
    prog_degrees: list[int] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build expressive, grid-aligned Breakdown (16bar) and Build (16bar) piano patterns without off-timing."""
    deg = _scale_degrees(scale_pcs, root_pc)
    if not prog_degrees or len(prog_degrees) < 8:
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
        fifth_m = _pc_to_midi(deg[(d_idx + 4) % 7], 4)
        if fifth_m < root_m:
            fifth_m += 12
        third_m = _pc_to_midi(deg[(d_idx + 2) % 7], 5)
        step = 1.0 if bar < 8 else 0.5
        arp_cycle = (root_m, fifth_m, third_m, fifth_m)
        t = 0.0
        step_idx = 0
        while t < 3.9:
            if bar == 14 and t >= 2.5:
                break
            m = arp_cycle[step_idx % len(arp_cycle)]
            vel = min(108, 72 + bar * 2)
            bld_notes.append({"pitch": midi_to_pitch(m), "start_beat": round(b0 + t, 3), "duration_beat": round(step * 0.75, 3), "velocity": vel})
            t += step
            step_idx += 1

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


def _build_arrangement_from_plan(
    proj: dict[str, Any],
    plan: dict[str, Any],
    scale_pcs: set[int],
    root_pc: int,
    prog_degrees: list[int],
    piano_mode: str,
    pad_rootless: bool = False,
    pad_sustain_8beat: bool = False,
) -> None:
    """Rebuild patterns and arrangement.pattern_clips according to the selected arrangement_plan."""
    pat_map: dict[str, dict[str, Any]] = {p["id"]: p for p in proj.get("patterns", []) if p.get("id")}
    pat_piano_brk, pat_piano_bld = _build_piano_patterns(scale_pcs, root_pc, piano_mode, prog_degrees=prog_degrees)
    pat_pad_main, pat_pad_turn = _build_pad_patterns(
        scale_pcs,
        root_pc,
        prog_degrees,
        rootless=pad_rootless,
        sustain_8beat=pad_sustain_8beat,
    )
    pat_map["pat_piano_brk"] = pat_piano_brk
    pat_map["pat_piano_bld"] = pat_piano_bld
    pat_map["pat_pad_am"] = pat_pad_main
    pat_map["pat_pad_turn"] = pat_pad_turn

    def _get_sized_pattern(base_id: str, target_bars: int, offset_bars: int = 0) -> str:
        base_pat = pat_map[base_id]
        base_bars = int(base_pat.get("length_bars", 16))
        if base_bars == target_bars and offset_bars == 0:
            return base_id
        if target_bars < base_bars:
            new_id = f"{base_id}_{target_bars}" if offset_bars == 0 else f"{base_id}_{target_bars}_o{offset_bars}"
            if new_id not in pat_map:
                pat_map[new_id] = _slice_pattern(base_pat, new_id, f"{base_pat.get('name', base_id)} ({target_bars}bar)", target_bars, offset_bars=offset_bars)
            return new_id
        return base_id

    piano_secs = set(plan.get("piano_sections", []))
    pad_secs = set(plan.get("pad_sections", []))
    lead_secs = set(plan.get("lead_sections", []))
    new_clips: list[dict[str, Any]] = []

    def _add_clip(pid: str, track: int, start_bar: int, repeat: int = 1) -> None:
        if pid in pat_map:
            new_clips.append({
                "pattern_id": pid,
                "playlist_track": track,
                "start_bar": start_bar,
                "repeat": repeat,
            })

    for sec in plan.get("sections", []):
        sname = sec["name"]
        skind = sec["kind"]
        sbar = int(sec["start_bar"])
        sbars = int(sec["bars"])

        # 1. Drums (track 1), Sub Bass (track 2), Mid Bass (track 3), Arp (track 6)
        if skind == "intro":
            _add_clip(_get_sized_pattern("pat_drm_intro", sbars), 1, sbar)
            _add_clip(_get_sized_pattern("pat_sub_static", sbars), 2, sbar)
        elif skind == "groove":
            _add_clip(_get_sized_pattern("pat_drm_grv", sbars), 1, sbar)
            _add_clip(_get_sized_pattern("pat_sub_am", sbars), 2, sbar)
            _add_clip(_get_sized_pattern("pat_mid_am", sbars), 3, sbar)
            _add_clip(_get_sized_pattern("pat_arp_fade", sbars), 6, sbar)
        elif skind == "breakdown":
            if sbars <= 16:
                pass  # Breakdown has no drums/bass
            else:
                # 24-bar breakdown: pad/piano span 16 + 8
                pass
        elif skind == "buildup":
            offset = 8 if sbars == 8 else 0
            bld_drm_id = _get_sized_pattern("pat_drm_bld", sbars, offset_bars=offset)
            # Clear last 2 beats of buildup drum pattern so Drop 1 kick/bass return hits hard
            if bld_drm_id in pat_map:
                tail_cutoff = (sbars - 1) * 4.0 + 2.0
                for tr in pat_map[bld_drm_id].get("tracks", []):
                    tr["notes"] = [
                        n for n in tr.get("notes", [])
                        if float(n.get("start_beat", 0.0)) < tail_cutoff - 1e-6
                    ]
            _add_clip(bld_drm_id, 1, sbar)
        elif skind == "drop1":
            if sbars > 16:
                _add_clip("pat_drm_drp1", 1, sbar)
                _add_clip(_get_sized_pattern("pat_drm_drp1", sbars - 16), 1, sbar + 16)
                _add_clip("pat_sub_am", 2, sbar)
                _add_clip(_get_sized_pattern("pat_sub_am", sbars - 16), 2, sbar + 16)
                _add_clip("pat_mid_am", 3, sbar)
                _add_clip(_get_sized_pattern("pat_mid_am", sbars - 16), 3, sbar + 16)
                _add_clip("pat_arp_drop", 6, sbar)
                _add_clip(_get_sized_pattern("pat_arp_drop", sbars - 16), 6, sbar + 16)
            else:
                _add_clip(_get_sized_pattern("pat_drm_drp1", sbars), 1, sbar)
                _add_clip(_get_sized_pattern("pat_sub_am", sbars), 2, sbar)
                _add_clip(_get_sized_pattern("pat_mid_am", sbars), 3, sbar)
                _add_clip(_get_sized_pattern("pat_arp_drop", sbars), 6, sbar)
        elif skind == "drop2":
            if sbars > 16:
                _add_clip("pat_drm_drp2", 1, sbar)
                _add_clip(_get_sized_pattern("pat_drm_drp2", sbars - 16), 1, sbar + 16)
                _add_clip("pat_sub_am", 2, sbar)
                _add_clip(_get_sized_pattern("pat_sub_am", sbars - 16), 2, sbar + 16)
                _add_clip("pat_mid_am", 3, sbar)
                _add_clip(_get_sized_pattern("pat_mid_am", sbars - 16), 3, sbar + 16)
                _add_clip("pat_arp_drop", 6, sbar)
                _add_clip(_get_sized_pattern("pat_arp_drop", sbars - 16), 6, sbar + 16)
            else:
                _add_clip(_get_sized_pattern("pat_drm_drp2", sbars), 1, sbar)
                _add_clip(_get_sized_pattern("pat_sub_am", sbars), 2, sbar)
                _add_clip(_get_sized_pattern("pat_mid_am", sbars), 3, sbar)
                _add_clip(_get_sized_pattern("pat_arp_drop", sbars), 6, sbar)
        elif skind == "outro_groove":
            _add_clip(_get_sized_pattern("pat_drm_grv", sbars), 1, sbar)
            _add_clip(_get_sized_pattern("pat_sub_static", sbars), 2, sbar)
            _add_clip(_get_sized_pattern("pat_mid_am", sbars), 3, sbar)
            _add_clip(_get_sized_pattern("pat_arp_fade", sbars), 6, sbar)
        elif skind == "outro":
            _add_clip(_get_sized_pattern("pat_drm_intro", sbars), 1, sbar)
            _add_clip(_get_sized_pattern("pat_sub_static", sbars), 2, sbar)

        # 2. Pad (track 4)
        if sname in pad_secs:
            if sbars == 24:
                _add_clip("pat_pad_am", 4, sbar)
                _add_clip("pat_pad_turn", 4, sbar + 16)
            elif sbars == 16:
                _add_clip("pat_pad_am", 4, sbar)
            else:
                _add_clip(_get_sized_pattern("pat_pad_am", sbars), 4, sbar)

        # 3. Piano (track 5) - strictly follows arrangement plan, never in outro
        if sname in piano_secs and skind not in ("outro_groove", "outro"):
            if skind == "breakdown":
                if sname == "mid_breakdown":
                    pat_brk2 = copy.deepcopy(pat_piano_brk)
                    pat_brk2["id"] = "pat_piano_brk2"
                    pat_brk2["name"] = "Mid Breakdown Piano 16bar"
                    pat_map["pat_piano_brk2"] = pat_brk2
                    _add_clip("pat_piano_brk2", 5, sbar)
                elif sbars == 24:
                    _add_clip("pat_piano_brk", 5, sbar)
                    _add_clip(_get_sized_pattern("pat_piano_bld", 8, offset_bars=0), 5, sbar + 16)
                else:
                    _add_clip(_get_sized_pattern("pat_piano_brk", sbars), 5, sbar)
            elif skind == "buildup":
                offset = 8 if sbars == 8 else 0
                _add_clip(_get_sized_pattern("pat_piano_bld", sbars, offset_bars=offset), 5, sbar)
            elif skind == "groove":
                _add_clip(_get_sized_pattern("pat_piano_brk", sbars, offset_bars=0), 5, sbar)

        # 4. Lead (track 7)
        if sname in lead_secs:
            if skind == "buildup":
                offset = 8 if sbars == 8 else 0
                swl_id = _get_sized_pattern("pat_lead_swl", sbars, offset_bars=offset)
                # Buildup keeps only sparse Sub Lead preview (no Main Lead) and leaves last 2 beats silent
                if swl_id in pat_map:
                    tail_cutoff = (sbars - 1) * 4.0 + 2.0
                    for tr in pat_map[swl_id].get("tracks", []):
                        cid_swl = str(tr.get("channel_id", ""))
                        if cid_swl in ("ch_lead1", "ch_lead3"):
                            tr["notes"] = []
                        else:
                            tr["notes"] = [
                                n for n in tr.get("notes", [])
                                if float(n.get("start_beat", 0.0)) < tail_cutoff - 1e-6
                            ]
                _add_clip(swl_id, 7, sbar)
            elif skind == "drop1":
                if sbars > 16:
                    _add_clip("pat_lead_drp1", 7, sbar)
                    _add_clip(_get_sized_pattern("pat_lead_drp1", sbars - 16), 7, sbar + 16)
                else:
                    _add_clip(_get_sized_pattern("pat_lead_drp1", sbars), 7, sbar)
            elif skind == "drop2":
                if sbars > 16:
                    _add_clip("pat_lead_drp2", 7, sbar)
                    _add_clip(_get_sized_pattern("pat_lead_drp2", sbars - 16), 7, sbar + 16)
                else:
                    _add_clip(_get_sized_pattern("pat_lead_drp2", sbars), 7, sbar)

    used_ids = {cl["pattern_id"] for cl in new_clips}
    proj["patterns"] = [pat_map[pid] for pid in used_ids if pid in pat_map]
    # Keep deterministic pattern order: base order first, then any newly created patterns
    orig_order = [p["id"] for p in proj.get("patterns", [])]
    proj["patterns"] = sorted(
        [pat_map[pid] for pid in used_ids if pid in pat_map],
        key=lambda p: (0, orig_order.index(p["id"])) if p["id"] in orig_order else (1, p["id"]),
    )
    proj.setdefault("arrangement", {})["pattern_clips"] = new_clips


def _split_multichannel_patterns_by_track(proj: dict[str, Any]) -> None:
    """Split any multi-channel patterns into per-channel patterns on dedicated Playlist Tracks."""
    pat_map = {p["id"]: p for p in proj.get("patterns", []) if p.get("id")}
    orig_clips = proj.get("arrangement", {}).get("pattern_clips", [])
    split_pat_map: dict[str, dict[str, Any]] = {}
    split_clips: list[dict[str, Any]] = []
    for cl in orig_clips:
        pid = cl["pattern_id"]
        orig_pat = pat_map.get(pid)
        if not orig_pat:
            continue
        non_empty_tracks = [tr for tr in orig_pat.get("tracks", []) if tr.get("notes")]
        if len(non_empty_tracks) == 1:
            cid_only = str(non_empty_tracks[0].get("channel_id", ""))
            split_pat_map[pid] = orig_pat
            split_clips.append({
                **cl,
                "playlist_track": resolve_playlist_track(cid_only, fallback_idx=cl.get("playlist_track", 1)),
            })
        elif len(non_empty_tracks) > 1:
            for tr_i, tr in enumerate(non_empty_tracks):
                cid_tr = str(tr.get("channel_id", ""))
                sub_pid = f"{pid}_{cid_tr}"
                if sub_pid not in split_pat_map:
                    split_pat_map[sub_pid] = {
                        "id": sub_pid,
                        "name": f"{orig_pat.get('name', pid)} [{cid_tr}]",
                        "length_bars": orig_pat.get("length_bars", 16),
                        "tracks": [tr],
                    }
                split_clips.append({
                    "pattern_id": sub_pid,
                    "playlist_track": resolve_playlist_track(cid_tr, fallback_idx=16 + tr_i),
                    "start_bar": cl["start_bar"],
                    "repeat": cl.get("repeat", 1),
                })

    used_ids = {cl["pattern_id"] for cl in split_clips}
    orig_order = [p["id"] for p in proj.get("patterns", [])]
    proj["patterns"] = sorted(
        [split_pat_map[pid] for pid in used_ids if pid in split_pat_map],
        key=lambda p: (0, orig_order.index(p["id"])) if p["id"] in orig_order else (1, p["id"]),
    )
    proj.setdefault("arrangement", {})["pattern_clips"] = split_clips


LEAD_REVERB_MAX = 0.50
LEAD_REVERB_DROP_MAX = 0.35
PIANO_REVERB_MAX = 0.34
PIANO_REVERB_BREAK_MAX = 0.32
PIANO_DELAY_PINGPONG_PAN_SPREAD = 0.85
PIANO_DELAY_TIME = "3/16"
PIANO_DELAY_FEEDBACK = 0.28
PIANO_DELAY_WET = 0.22


def _inject_transition_fx_and_automation(
    proj: dict[str, Any],
    plan: dict[str, Any],
    fx_profile: dict[str, Any] | None = None,
) -> None:
    """Add transition FX channels/audio_clips, drop-head kick layer, and Lead Automation clips."""
    sections = plan.get("sections", [])
    total_bars = int(plan.get("total_bars", 128))
    fx_prof = fx_profile or {}
    rev_base = min(0.40, float(fx_prof.get("reverb_base", 0.36)))
    rev_break = min(LEAD_REVERB_MAX, float(fx_prof.get("reverb_break", 0.48)))
    rev_drop = min(LEAD_REVERB_DROP_MAX, float(fx_prof.get("reverb_drop", 0.32)))
    cutoff_curve = str(fx_prof.get("cutoff_curve", "exponential_late"))
    build_tension = 0.35 if cutoff_curve == "exponential_late" else (0.15 if cutoff_curve == "tight_gate_snap" else 0.25)

    # 1. Transition FX sample channels (real FL Studio 2026 factory samples)
    rev_path = r"C:\Program Files\Image-Line\FL Studio 2026\Data\Patches\Packs\SFX\FX Reverse Series.wav"
    impact_path = r"C:\Program Files\Image-Line\FL Studio 2026\Data\Patches\Packs\SFX\SFX Bass Sweep Drop.wav"
    crash_path = r"C:\Program Files\Image-Line\FL Studio 2026\Data\Patches\Packs\Drums\Cymbals\909 Crash.wav"

    fx_channels = [
        {
            "id": "ch_fx_rev",
            "name": "FX Reverse Cymbal",
            "role": "fx_transition",
            "source_type": "sample",
            "plugin": "Sampler",
            "sample_path": rev_path,
            "mixer_insert": 11,
            "fx": ["Fruity Parametric EQ 2", "Fruity Reeverb 2"],
        },
        {
            "id": "ch_fx_impact",
            "name": "FX Drop Impact",
            "role": "fx_impact",
            "source_type": "sample",
            "plugin": "Sampler",
            "sample_path": impact_path,
            "mixer_insert": 12,
            "fx": ["Fruity Parametric EQ 2"],
        },
        {
            "id": "ch_fx_crash",
            "name": "FX Drop Crash",
            "role": "fx_crash",
            "source_type": "sample",
            "plugin": "Sampler",
            "sample_path": crash_path,
            "mixer_insert": 12,
            "fx": ["Fruity Parametric EQ 2", "Fruity Reeverb 2"],
        },
    ]
    existing_cids = {ch.get("id") for ch in proj.get("channels", [])}
    for fch in fx_channels:
        if fch["id"] not in existing_cids:
            proj.setdefault("channels", []).append(fch)

    audio_clips: list[dict[str, Any]] = []
    reverse_bars: list[int] = []
    impact_bars: list[int] = []
    drop_kick_bars: list[int] = []

    for sec in sections:
        skind = str(sec.get("kind", ""))
        sbar = int(sec.get("start_bar", 1))
        sbars = int(sec.get("bars", 16))
        if skind == "buildup":
            rev_start = max(1, sbar + sbars - 2)
            reverse_bars.append(rev_start)
            audio_clips.append({
                "sample_id": "fx_reverse_cymbal",
                "sample_path": rev_path,
                "playlist_track": 11,
                "start_bar": rev_start,
                "length_bars": 2.0,
                "mixer_insert": 11,
            })
        elif skind in ("drop1", "drop2"):
            impact_bars.append(sbar)
            drop_kick_bars.append(sbar)
            audio_clips.append({
                "sample_id": "fx_drop_impact",
                "sample_path": impact_path,
                "playlist_track": 12,
                "start_bar": sbar,
                "length_bars": 2.0,
                "mixer_insert": 12,
            })
            audio_clips.append({
                "sample_id": "fx_drop_crash",
                "sample_path": crash_path,
                "playlist_track": 13,
                "start_bar": sbar,
                "length_bars": 2.0,
                "mixer_insert": 12,
            })

    proj.setdefault("arrangement", {})["audio_clips"] = audio_clips

    # 2. Layer drop-head kick accent (C2 @ beat 0.0, vel=127) on ch_drums in drop patterns
    for pat in proj.get("patterns", []):
        pid = str(pat.get("id", ""))
        if pid.startswith("pat_drm_drp1") or pid.startswith("pat_drm_drp2"):
            for tr in pat.get("tracks", []):
                if tr.get("channel_id") == "ch_drums":
                    notes = tr.get("notes", [])
                    has_head_kick = any(
                        str(n.get("pitch", "")) in ("C2", "B1") and float(n.get("start_beat", 99.0)) < 0.05
                        for n in notes
                    )
                    if not has_head_kick:
                        notes.append({
                            "pitch": "C2",
                            "start_beat": 0.0,
                            "duration_beat": 0.5,
                            "velocity": 127,
                        })

    # 3. Lead Filter Cutoff & Reverb Mix Automation clips + Piano Reverb Mix Automation
    cutoff_points: list[dict[str, Any]] = [{"beat": 0.0, "value": 0.25, "tension": 0.0}]
    reverb_points: list[dict[str, Any]] = [{"beat": 0.0, "value": rev_base, "tension": 0.0}]
    piano_rev_points: list[dict[str, Any]] = [{"beat": 0.0, "value": 0.24, "tension": 0.0}]
    for sec in sections:
        skind = str(sec.get("kind", ""))
        sbar = int(sec.get("start_bar", 1))
        sbars = int(sec.get("bars", 16))
        b_start = float((sbar - 1) * 4)
        b_end = float((sbar + sbars - 1) * 4)
        if skind in ("breakdown", "break"):
            cutoff_points.append({"beat": b_start, "value": 0.30, "tension": 0.0})
            reverb_points.append({"beat": b_start, "value": rev_break, "tension": 0.0})
            piano_rev_points.append({"beat": b_start, "value": PIANO_REVERB_BREAK_MAX, "tension": 0.0})
        elif skind == "buildup":
            cutoff_points.append({"beat": b_start, "value": 0.35, "tension": build_tension})
            cutoff_points.append({"beat": max(b_start + 1.0, b_end - 2.0), "value": 0.88, "tension": 0.0})
            reverb_points.append({"beat": b_start, "value": min(LEAD_REVERB_MAX, rev_break + 0.02), "tension": 0.0})
            piano_rev_points.append({"beat": b_start, "value": 0.28, "tension": 0.0})
        elif skind in ("drop1", "drop2", "drop"):
            cutoff_points.append({"beat": b_start, "value": 1.0, "tension": 0.0})
            cutoff_points.append({"beat": max(b_start + 1.0, b_end - 4.0), "value": 0.94, "tension": 0.0})
            reverb_points.append({"beat": b_start, "value": min(LEAD_REVERB_DROP_MAX, rev_drop), "tension": 0.0})
            piano_rev_points.append({"beat": b_start, "value": 0.18, "tension": 0.0})
        elif skind in ("outro_groove", "outro"):
            cutoff_points.append({"beat": b_start, "value": 0.45, "tension": 0.0})
            reverb_points.append({"beat": b_start, "value": min(LEAD_REVERB_MAX, max(0.25, rev_base - 0.08)), "tension": 0.0})
            piano_rev_points.append({"beat": b_start, "value": 0.22, "tension": 0.0})
            break

    # Deduplicate monotonic beats
    def _clean_points(pts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        last_b = -1.0
        for p in sorted(pts, key=lambda x: float(x["beat"])):
            b = float(p["beat"])
            if b > last_b + 0.1:
                out.append(p)
                last_b = b
        return out

    cutoff_clean = _clean_points(cutoff_points)
    reverb_clean = [
        {**pt, "value": round(min(LEAD_REVERB_MAX, max(0.0, float(pt["value"]))), 4)}
        for pt in _clean_points(reverb_points)
    ]
    piano_rev_clean = [
        {**pt, "value": round(min(PIANO_REVERB_MAX, max(0.0, float(pt["value"]))), 4)}
        for pt in _clean_points(piano_rev_points)
    ]

    proj["automation_clips"] = [
        {
            "id": "auto_lead_cutoff",
            "name": "Lead Filter Cutoff (Auto)",
            "target_channel": "ch_lead1",
            "target_param": "filter_cutoff",
            "start_bar": 1,
            "length_bars": float(total_bars),
            "playlist_track": 14,
            "points": cutoff_clean,
        },
        {
            "id": "auto_lead_reverb",
            "name": "Lead Reverb Mix (Auto)",
            "target_channel": "ch_lead1",
            "target_param": "reverb_wet",
            "start_bar": 1,
            "length_bars": float(total_bars),
            "playlist_track": 15,
            "points": reverb_clean,
        },
        {
            "id": "auto_piano_reverb",
            "name": "Piano Reverb Mix (Auto)",
            "target_channel": "ch_piano",
            "target_param": "reverb_wet",
            "start_bar": 1,
            "length_bars": float(total_bars),
            "playlist_track": 16,
            "points": piano_rev_clean,
        },
    ]

    proj["meta"]["piano_spatial"] = {
        "reverb_wet_cap": PIANO_REVERB_MAX,
        "reverb_wet_break": PIANO_REVERB_BREAK_MAX,
        "reverb_wet_measured_max": max((p["value"] for p in piano_rev_clean), default=PIANO_REVERB_BREAK_MAX),
        "delay_mode": "ping_pong",
        "delay_time": PIANO_DELAY_TIME,
        "delay_pan_spread": PIANO_DELAY_PINGPONG_PAN_SPREAD,
        "delay_pan_left_pct": -int(round(PIANO_DELAY_PINGPONG_PAN_SPREAD * 100)),
        "delay_pan_right_pct": int(round(PIANO_DELAY_PINGPONG_PAN_SPREAD * 100)),
        "delay_feedback": PIANO_DELAY_FEEDBACK,
        "delay_wet": PIANO_DELAY_WET,
    }

    proj["meta"]["transition_fx"] = {
        "reverse_cymbal_bars": reverse_bars,
        "drop_impact_bars": impact_bars,
        "drop_kick_bars": drop_kick_bars,
        "samples": {
            "reverse_cymbal": rev_path,
            "drop_impact": impact_path,
            "drop_crash": crash_path,
        },
    }
    proj["meta"]["automation_summary"] = {
        "clips_count": len(proj["automation_clips"]),
        "clips": [
            {
                "name": ac["name"],
                "target": f"{ac['target_channel']}.{ac['target_param']}",
                "points_count": len(ac["points"]),
                "min_value": min(p["value"] for p in ac["points"]),
                "max_value": max(p["value"] for p in ac["points"]),
            }
            for ac in proj["automation_clips"]
        ],
    }


def apply_variation_and_manifest(
    base_project: dict[str, Any],
    spec: dict[str, Any],
    seed: int,
    take_idx: int | None = None,
    prev_main_lead_timbre: str | None = None,
    manifest_data: dict[str, Any] | None = None,
    exclude_archetypes: set[str] | list[str] | None = None,
    prev_archetype: str | None = None,
    concept: dict[str, Any] | None = None,
    exclude_concepts: set[str] | list[str] | None = None,
    prev_concept: str | None = None,
) -> dict[str, Any]:
    """Apply arrangement archetype, concept, plan, chord/rhythm/motif branching, lead role separation, and Manifest standards."""
    rng = random.Random(seed)
    proj = copy.deepcopy(base_project)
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
    deg = _scale_degrees(scale_pcs, root_pc)

    eff_take = 1 if take_idx is None else take_idx
    # 0. Select Arrangement Archetype & Concept (Manifest-derived) BEFORE structural/note generation
    eff_spec = dict(spec)
    if concept is not None and not eff_spec.get("arrangement_archetype_id"):
        eff_spec["arrangement_archetype_id"] = concept.get("archetype_id", "")
    archetype, arch_reason = select_arrangement_archetype(
        eff_spec,
        seed=seed,
        exclude_archetypes=exclude_archetypes,
        prev_archetype=prev_archetype,
    )
    if concept is not None and concept.get("archetype_id") == archetype["id"]:
        chosen_concept = copy.deepcopy(concept)
        concept_reason = f"pre-selected -> {chosen_concept['id']}"
    else:
        chosen_concept, concept_reason = select_track_concept(
            archetype["id"],
            seed=seed,
            exclude_concepts=exclude_concepts,
            prev_concept=prev_concept,
            explicit_concept_id=str(eff_spec.get("concept_id", "")).strip() or None,
        )

    directives = chosen_concept.get("design_directives", {})
    if not eff_spec.get("legacy_fixed_arrangement"):
        for dk in ("arrangement_plan_id", "chord_progression_id", "rhythm_pattern_mode", "lead_motif_style"):
            if dk not in eff_spec and directives.get(dk):
                eff_spec[dk] = directives[dk]

    raw_spec_title = str(eff_spec.get("title", "")).strip()
    if raw_spec_title and not raw_spec_title.startswith("Aurora Ascent"):
        track_title = raw_spec_title
    else:
        track_title = str(chosen_concept.get("title", "Solar Horizon"))
    proj.setdefault("meta", {})["title"] = track_title
    proj["meta"]["concept_id"] = chosen_concept.get("id", "unknown")
    proj["meta"]["concept_title"] = chosen_concept.get("title", track_title)
    proj["meta"]["concept_slug"] = chosen_concept.get("slug", "")
    proj["meta"]["concept_scene"] = chosen_concept.get("scene", "")
    proj["meta"]["concept_emotion"] = chosen_concept.get("emotion", "")
    proj["meta"]["concept_reference_method"] = chosen_concept.get("reference_method", "")
    proj["meta"]["concept_design_rationale"] = directives.get("design_rationale", "")
    proj["meta"]["concept_selection_reason"] = concept_reason

    manifest_rule_keys = resolve_manifest_rule_keys(archetype, manifest_data)
    trial_overrides = copy.deepcopy(archetype.get("trial_overrides", {}))
    fx_profile = copy.deepcopy(archetype.get("fx_profile", {}))

    # 1. Select Arrangement Plan, Chord Progression, Rhythm Style, Lead Motif Style BEFORE note generation
    plan, plan_reason = select_arrangement_plan(
        eff_spec,
        seed=seed,
        take_idx=take_idx,
        candidate_ids=archetype.get("arrangement_plan_candidates"),
    )
    prog, prog_reason = select_chord_progression(
        eff_spec,
        seed=seed,
        take_idx=eff_take,
        target_key=target_key,
        candidate_ids=archetype.get("chord_progression_candidates"),
    )
    rhythm_style, rhythm_reason = select_rhythm_pattern(
        eff_spec,
        seed=seed,
        take_idx=eff_take,
        candidate_ids=archetype.get("rhythm_pattern_candidates"),
    )
    motif_style, motif_reason = select_lead_motif_style(
        eff_spec,
        seed=seed,
        take_idx=eff_take,
        candidate_ids=archetype.get("lead_motif_candidates"),
    )

    prog_degrees = prog["degrees"]
    rhythm_mode = rhythm_style["id"]
    contour = str(eff_spec.get("lead_topline_contour", motif_style["contour"]))
    lead_dur_scale = min(1.0, float(eff_spec.get("lead_duration_scale", archetype.get("lead_duration_scale", 0.9))))
    arp_mode = str(eff_spec.get("arp_pattern_mode", archetype.get("arp_pattern_mode", "octave_jump")))
    piano_mode = str(eff_spec.get("piano_motif_mode", archetype.get("piano_motif_mode", "spread")))
    base_cutoff = int(eff_spec.get("arp_cutoff_base", archetype.get("arp_cutoff_base", 158)))
    cutoff_offset = 0 if "arp_cutoff_base" in eff_spec else int(directives.get("arp_cutoff_offset", 0))
    arp_cutoff_base = max(140, min(175, base_cutoff + cutoff_offset))
    mid_vel_target = max(94, min(112, int(eff_spec.get("mid_bass_vel_target", 103))))
    sub_vel_target = max(112, min(118, int(eff_spec.get("sub_bass_vel_target", 114))))

    proj["meta"]["arrangement_archetype_id"] = archetype["id"]
    proj["meta"]["arrangement_archetype_name"] = archetype["name"]
    proj["meta"]["arrangement_archetype_reason"] = arch_reason
    proj["meta"]["arrangement_archetype_description"] = archetype["description"]
    proj["meta"]["lead_role_profile"] = archetype.get("lead_role_profile", "default")
    proj["meta"]["fx_profile"] = fx_profile
    proj["meta"]["manifest_rules_applied"] = manifest_rule_keys
    proj["meta"]["trial_overrides_applied"] = [k for k, v in trial_overrides.items() if v]
    proj["meta"]["arrangement_plan"] = plan
    proj["meta"]["arrangement_plan_reason"] = plan_reason
    proj["meta"]["chord_progression_id"] = prog["id"]
    proj["meta"]["chord_progression_label"] = prog["label"]
    proj["meta"]["chord_progression_reason"] = prog_reason
    proj["meta"]["pad_chord_names"] = _format_chord_progression(target_key, prog_degrees)
    proj["meta"]["rhythm_pattern_mode"] = rhythm_mode
    proj["meta"]["rhythm_pattern_label"] = rhythm_style["label"]
    proj["meta"]["rhythm_pattern_reason"] = rhythm_reason
    fill_styles = ("snare_roll_build", "tom_cascade", "clap_stutter", "halfbar_snare_drop")
    fill_style = str(spec.get("fill_style") or fill_styles[(seed + (take_idx or 0)) % len(fill_styles)])
    if fill_style not in fill_styles:
        fill_style = fill_styles[(seed + (take_idx or 0)) % len(fill_styles)]
    proj["meta"]["fill_style"] = fill_style
    proj["meta"]["lead_motif_style"] = motif_style["id"]
    proj["meta"]["lead_motif_reason"] = motif_reason

    pref_preset = None if spec.get("legacy_fixed_arrangement") else archetype.get("main_lead_preset")
    pref_label = None if spec.get("legacy_fixed_arrangement") else archetype.get("main_lead_label")
    timbre_id, main_preset, main_ch_name, timbre_reason = choose_main_lead_timbre(
        spec,
        target_key,
        contour,
        prev_main_lead_timbre=prev_main_lead_timbre,
        preferred_synth_preset=pref_preset,
        preferred_synth_label=pref_label,
    )
    proj["meta"]["main_lead_timbre"] = timbre_id
    proj["meta"]["main_lead_preset"] = main_preset
    proj["meta"]["main_lead_timbre_reason"] = timbre_reason

    # Align JSON channels with actual FLP-instantiated channels & explicit role names
    for ch in proj.get("channels", []):
        cid = ch.get("id", "")
        if cid == "ch_kick_dsp":
            # Use real FL Studio 2026 909 Kick.wav directly so no Missing sample dialog occurs
            ch["name"] = "DSP Kick 138 (909 Kick)"
            ch.pop("preset", None)
            ch.pop("sample_id", None)
            ch["sample_path"] = r"C:\Program Files\Image-Line\FL Studio 2026\Data\Patches\Packs\Drums\Kicks\909 Kick.wav"
            ch["fx"] = ["Fruity Parametric EQ 2", "Fruity Compressor"]
            ch.pop("sample_id", None)
        elif cid == "ch_lead1":
            if timbre_id == "synth" and "pluck" in str(main_preset).lower():
                main_preset = "Sytrus_Lead_FatSaw.fst"
            ch["name"] = main_ch_name
            ch["role"] = "main_lead"
            ch["preset"] = main_preset
            ch["mixer_volume"] = 0.92
            ch["fx"] = (
                ["Fruity Parametric EQ 2", "Fruity Love Philter", "Fruity Delay 3", "Fruity Reeverb 2"]
                if timbre_id == "synth"
                else ["Fruity Parametric EQ 2", "Fruity Reeverb 2"]
            )
        elif cid == "ch_lead2":
            ch["name"] = "Sub Lead (Solist)"
            ch["role"] = "sub_lead"
            ch["preset"] = "Sytrus_Lead_Solist.fst"
            ch["fx"] = ["Fruity Parametric EQ 2", "Fruity Reeverb 2"]
        elif cid == "ch_lead3":
            ch["name"] = "Lead Accent (Hypersaw)"
            ch["role"] = "lead_accent"
            ch["preset"] = "Sytrus_Lead_Hypersaw.fst"
            ch["fx"] = ["Fruity Parametric EQ 2", "Fruity Delay 3", "Fruity Reeverb 2"]
        elif cid == "ch_arp":
            ch["name"] = "Arp Backing (Trance Pluck)"
            ch["role"] = "arp"
        elif cid == "ch_piano":
            ch["name"] = "Break & Build Piano"
            ch["role"] = "piano_backing"
            ch["mixer_volume"] = 0.72
            ch["drop_ducking_db"] = -6.0
            ch["fx"] = ["Fruity Parametric EQ 2", "Fruity Delay 3", "Fruity Reeverb 2"]
            ch["spatial_fx"] = {
                "reverb_wet_max": PIANO_REVERB_MAX,
                "reverb_wet_break": PIANO_REVERB_BREAK_MAX,
                "delay_pingpong_pan_spread": PIANO_DELAY_PINGPONG_PAN_SPREAD,
                "delay_time": PIANO_DELAY_TIME,
                "delay_feedback": PIANO_DELAY_FEEDBACK,
                "delay_wet": PIANO_DELAY_WET,
            }

    instantiated_ids = {
        ch.get("id")
        for ch in proj.get("channels", [])
        if ch.get("preset") or ch.get("sample_path") or ch.get("source_type") == "sample" or ch.get("id") == "ch_kick_dsp"
    }
    proj["channels"] = [ch for ch in proj.get("channels", []) if ch.get("id") in instantiated_ids]

    # Build arrangement clips and patterns from the selected arrangement plan
    _build_arrangement_from_plan(
        proj,
        plan,
        scale_pcs,
        root_pc,
        prog_degrees,
        piano_mode,
        pad_rootless=bool(trial_overrides.get("pad_rootless_open")),
        pad_sustain_8beat=bool(trial_overrides.get("pad_sustain_8beat")),
    )

    arp_density = float(spec.get("arp_density", archetype.get("arp_density", 1.0)))
    lead_gate_density = min(0.85, float(spec.get("lead_gate_density", archetype.get("lead_gate_density", 0.80))))

    for pat in proj.get("patterns", []):
        pid = str(pat.get("id", ""))
        pat_len_beats = float(pat.get("length_bars", 4)) * 4.0
        pat["tracks"] = [tr for tr in pat.get("tracks", []) if tr.get("channel_id") in instantiated_ids]

        # First pass: transform non-lead/non-drum or drum tracks
        main_lead_onsets: list[float] = []
        main_lead_intervals: list[tuple[float, float]] = []
        for tr in pat.get("tracks", []):
            cid = str(tr.get("channel_id", ""))
            if cid in ("ch_piano", "ch_pad"):
                continue
            if cid == "ch_kick_dsp":
                # C4 (MIDI 60, root pitch on Sampler) for 909 Kick.wav + velocity 127
                for n in tr.get("notes", []):
                    n["pitch"] = "C4"
                    n["velocity"] = 127
                continue
            if cid == "ch_drums":
                if pid.startswith("pat_drm_bld"):
                    from blueprint import _build_drum_notes as _bp_build_drum_notes
                    pat_bars_bld = int(pat.get("length_bars", 16))
                    _, bld_drum_notes = _bp_build_drum_notes(
                        pat_bars_bld,
                        "buildup",
                        {"mode": rhythm_mode, "hat_density": 0.85, "fill_style": fill_style},
                    )
                    tr["notes"] = bld_drum_notes
                else:
                    # Keep snare/clap (D2/D#2) on beats 2 & 4 in bars 0..14, preserve bar 15 fill outside buildup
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
            motif_id = motif_style["id"]

            for idx, note in enumerate(notes):
                sb_val = float(note.get("start_beat", 0.0))
                bar_in_pat = int(sb_val // 4.0)
                beat_in_bar = sb_val % 4.0
                prog_slot = int(sb_val // 8.0) % len(prog_degrees)
                chord_deg_idx = prog_degrees[prog_slot]

                if cid == "ch_arp" and arp_density < 0.99 and rng.random() > arp_density and (idx % 4 != 0):
                    continue
                if cid == "ch_lead1":
                    # Keep the full Main Lead motif phrase in one channel (no register/bar-10 split).
                    # Motif-specific breathing space & phrasing
                    if motif_id == "arch_phrase_gap" and (bar_in_pat % 4 == 3) and beat_in_bar >= 2.0:
                        continue
                    elif motif_id == "ascending_climb" and (bar_in_pat % 2 == 1) and beat_in_bar >= 3.0:
                        continue
                    elif motif_id == "call_response_space" and (bar_in_pat % 4 in (2, 3)) and (idx % 2 == 1):
                        continue
                    elif motif_id == "syncopated_stab_hook" and beat_in_bar >= 3.0 and (bar_in_pat % 2 == 0):
                        continue
                    if lead_gate_density < 0.99 and rng.random() > lead_gate_density and (idx % 4 == 2):
                        continue
                elif cid == "ch_lead2":
                    # Independent counter/response phrase in overlapping register (not a lower-register filler)
                    if not pid.startswith("pat_lead_swl"):
                        beat_in_block = sb_val % 16.0
                        if beat_in_block < 8.0 - 1e-6 or beat_in_block >= 15.75:
                            continue
                    elif idx % 2 == 1 and rng.random() > 0.65:
                        continue
                elif cid == "ch_lead3":
                    # Single/sparse high-only lead accents are prohibited; keep disabled in fallback mode
                    continue

                if "pitch" in note:
                    m = pitch_to_midi(str(note["pitch"]))
                    delta = pitch_shift
                    if cid == "ch_lead1":
                        if motif_id == "arch_phrase_gap":
                            if bar_in_pat in (6, 7, 14, 15):
                                delta += 3
                            elif idx % 4 == 2:
                                delta += 2
                        elif motif_id == "ascending_climb":
                            delta += (bar_in_pat // 4)
                            if bar_in_pat >= 14:
                                delta += 2
                        elif motif_id == "call_response_space" and (bar_in_pat % 4 >= 2):
                            delta -= 2
                        elif motif_id == "syncopated_stab_hook" and (bar_in_pat in (2, 3, 10, 11)):
                            delta += 4
                        if trial_overrides.get("motif_terminal_variation") and (bar_in_pat in (3, 7, 11, 15)):
                            delta += 2
                        if trial_overrides.get("peak_note_rarity") and (bar_in_pat not in (7, 14, 15)) and (m + delta > 79):
                            delta -= 12
                    elif cid == "ch_lead2":
                        delta += 2  # Independent counter-line in overlapping melodic register (not register-split below Main Lead)
                    elif cid == "ch_lead3":
                        delta += 0
                    elif cid == "ch_arp":
                        # Shift arp toward current chord root degree + milestone-beat chord sway + topline contour
                        delta += (chord_deg_idx % 5)
                        if (bar_in_pat % 2 == 1) and (float(note.get("start_beat", 0.0)) % 4.0) >= 2.5:
                            delta += 2  # Milestone-beat chord sway
                        if arp_mode == "octave_jump" and (idx % 4 == 3):
                            delta += 12
                        elif arp_mode == "fifth_accent" and (idx % 4 == 2):
                            delta += 7
                        if trial_overrides.get("arp_octave_layer_drop2") and pid == "pat_arp_drop" and bar_in_pat >= 8 and (idx % 4 == 0):
                            delta += 12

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
                        target_pc = root_pc if pid.startswith("pat_sub_static") else deg[chord_deg_idx]
                        oct_base = 36 + target_pc
                        while oct_base < 36:
                            oct_base += 12
                        while oct_base > 48:
                            oct_base -= 12
                        snapped = oct_base
                    elif "mid_bass" in cid:
                        target_pc = deg[chord_deg_idx]
                        base_oct = 48 if (m % 12 == (m - 12) % 12 and m >= 55) else 36
                        if m + pitch_shift >= 55:
                            base_oct = 48
                        snapped = base_oct + target_pc
                        while snapped < 40:
                            snapped += 12
                        while snapped > 64:
                            snapped -= 12
                    note["pitch"] = midi_to_pitch(snapped)

                if "start_beat" in note:
                    sb = float(note["start_beat"])
                    if cid == "ch_arp" and arp_mode == "syncopated" and (idx % 4 == 1):
                        sb = max(0.0, min(pat_len_beats - 0.125, sb + 0.25))
                    elif cid == "ch_lead1" and motif_id == "syncopated_stab_hook" and (idx % 4 == 1):
                        sb = max(0.0, min(pat_len_beats - 0.125, sb + 0.25))
                    note["start_beat"] = round(sb, 3)

                if "duration_beat" in note:
                    db = float(note["duration_beat"])
                    if role_spec:
                        if cid in ("ch_lead1", "ch_lead2"):
                            db = min(role_spec["max_dur"], max(0.125, round(db * lead_dur_scale, 3)))
                        elif cid == "ch_arp":
                            if idx % 4 == 0:
                                db = 0.28 if "drp" in pid or "drop" in pid else 0.36
                            elif idx % 2 == 0:
                                db = 0.20
                            else:
                                db = 0.14
                            db = min(role_spec["max_dur"], db)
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
                    poly_boost = 6 if (trial_overrides.get("arp_3note_polymeter") and idx % 3 == 0) else 0
                    note["cutoff"] = max(140, min(175, arp_cutoff_base + poly_boost + rng.randint(-12, 12)))
                elif "sub_bass" in cid:
                    note["cutoff"] = max(160, min(190, 175 + rng.randint(-10, 10)))
                elif cid in ("ch_lead1", "ch_lead2", "ch_lead3"):
                    if pid.startswith("pat_lead_swl"):
                        prog_ratio = min(1.0, max(0.0, float(note.get("start_beat", 0.0)) / max(1.0, pat_len_beats)))
                        note["cutoff"] = int(round(96 + prog_ratio * 100))
                    elif pid.startswith("pat_lead_drp"):
                        note["cutoff"] = max(208, min(232, 220 + rng.randint(-8, 8)))
                elif "cutoff" in note:
                    note["cutoff"] = max(40, min(220, int(note["cutoff"]) + rng.randint(-10, 10)))

                new_notes.append(note)

            if role_spec:
                new_notes = _enforce_monophonic_channel(new_notes, role_spec["max_dur"], pat_len_beats)
                if cid == "ch_lead1":
                    main_lead_onsets = [float(n["start_beat"]) for n in new_notes]
                    main_lead_intervals = [
                        (float(n["start_beat"]), float(n["start_beat"]) + float(n["duration_beat"]))
                        for n in new_notes
                    ]
                elif cid == "ch_lead2" and main_lead_intervals:
                    # Keep Sub Lead as an independent counter/response phrase (< 50% overlap with Main Lead)
                    def _overlaps_main(s: float, e: float) -> bool:
                        return any(s < me - 1e-4 and e > ms + 1e-4 for ms, me in main_lead_intervals)

                    counter_notes: list[dict[str, Any]] = []
                    for n in new_notes:
                        sb = float(n["start_beat"])
                        db = float(n["duration_beat"])
                        if not _overlaps_main(sb, sb + db):
                            counter_notes.append(n)
                    # Ensure at least 2 independent counter/response notes per 4-bar phrase
                    num_blocks = max(1, int(pat_len_beats // 16.0))
                    for b_idx in range(num_blocks):
                        b_start = b_idx * 16.0
                        in_block = [n for n in counter_notes if b_start + 8.0 <= float(n["start_beat"]) < b_start + 16.0]
                        if len(in_block) < 2:
                            prog_slot = int((b_start + 10.0) // 8.0) % len(prog_degrees)
                            d_idx = prog_degrees[prog_slot]
                            resp_pitches = [
                                _clamp_to_register(_pc_to_midi(deg[(d_idx + 2) % 7], 5), role_spec["midi_min"], role_spec["midi_max"], scale_pcs),
                                _clamp_to_register(_pc_to_midi(deg[d_idx], 5), role_spec["midi_min"], role_spec["midi_max"], scale_pcs),
                                _clamp_to_register(_pc_to_midi(deg[(d_idx + 4) % 7], 5), role_spec["midi_min"], role_spec["midi_max"], scale_pcs),
                            ]
                            for off, pm in zip((10.5, 12.25, 14.0), resp_pitches):
                                cand_s = round(b_start + off, 3)
                                cand_d = 0.5
                                if cand_s + cand_d <= pat_len_beats and not _overlaps_main(cand_s, cand_s + cand_d):
                                    if all(abs(cand_s - float(x["start_beat"])) >= 0.4 for x in counter_notes):
                                        counter_notes.append({
                                            "pitch": midi_to_pitch(pm),
                                            "start_beat": cand_s,
                                            "duration_beat": cand_d,
                                            "velocity": 76,
                                        })
                            # If Main Lead occupies all beats in [10.5, 14.5], add a rhythmic off-beat counter note
                            # while keeping overlap well below 50%
                            in_block_after = [n for n in counter_notes if b_start + 8.0 <= float(n["start_beat"]) < b_start + 16.0]
                            if len(in_block_after) == 0:
                                for off, pm in zip((11.5, 15.0), resp_pitches[:2]):
                                    cand_s = round(b_start + off, 3)
                                    if cand_s + 0.375 <= pat_len_beats:
                                        counter_notes.append({
                                            "pitch": midi_to_pitch(pm),
                                            "start_beat": cand_s,
                                            "duration_beat": 0.375,
                                            "velocity": 74,
                                        })
                    new_notes = _enforce_monophonic_channel(counter_notes, role_spec["max_dur"], pat_len_beats)
                elif cid == "ch_lead3":
                    new_notes = []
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

    # Apply rhythm pattern style to ch_drums, then remove any isolated single-snare hits in break/sparse bars
    _apply_rhythm_style(proj, rhythm_mode, rng)
    detect_and_fix_break_single_snares(proj, fix=True)

    # Guard: guarantee 0 overlapping bars between ch_piano (Break & Build Piano) and ch_lead1 (Main Lead)
    pat_map_guard = {p.get("id"): p for p in proj.get("patterns", [])}
    piano_active_bars: set[int] = set()
    for cl in proj.get("arrangement", {}).get("pattern_clips", []):
        pat = pat_map_guard.get(cl.get("pattern_id"))
        if not pat:
            continue
        s_bar = int(cl.get("start_bar", 1))
        len_b = int(pat.get("length_bars", 4))
        rep = max(1, int(cl.get("repeat", 1)))
        for tr in pat.get("tracks", []):
            if tr.get("channel_id") == "ch_piano" and tr.get("notes"):
                for r in range(rep):
                    for n in tr["notes"]:
                        b_off = int(float(n.get("start_beat", 0.0)) // 4.0)
                        piano_active_bars.add(s_bar + r * len_b + b_off)
    if piano_active_bars:
        for cl in proj.get("arrangement", {}).get("pattern_clips", []):
            pat = pat_map_guard.get(cl.get("pattern_id"))
            if not pat:
                continue
            s_bar = int(cl.get("start_bar", 1))
            for tr in pat.get("tracks", []):
                if tr.get("channel_id") == "ch_lead1" and tr.get("notes"):
                    tr["notes"] = [
                        n for n in tr["notes"]
                        if (s_bar + int(float(n.get("start_beat", 0.0)) // 4.0)) not in piano_active_bars
                    ]

    # Inject Transition FX (reverse cymbal, drop impact/crash, drop kick) & Lead Automation clips
    _inject_transition_fx_and_automation(proj, plan, fx_profile=fx_profile)
    _split_multichannel_patterns_by_track(proj)
    proj.setdefault("meta", {})["arp_pattern_name"] = arp_mode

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
    non_kick_total = snare_n + hat_n + perc_n
    return {
        "kick_channel": "DSP Kick 138 (FPC_Drums.fst / FPC 1 Kick.wav @ B4)",
        "kick": kick_n,
        "kick_vel": kick_vel,
        "snare_clap": snare_n,
        "hat": hat_n,
        "other_perc": perc_n,
        "snare_clap_pct": round(100.0 * snare_n / non_kick_total, 1) if non_kick_total else 0.0,
        "hat_pct": round(100.0 * hat_n / non_kick_total, 1) if non_kick_total else 0.0,
        "other_perc_pct": round(100.0 * perc_n / non_kick_total, 1) if non_kick_total else 0.0,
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
    outro_start_bar = int(proj.get("meta", {}).get("arrangement_plan", {}).get("outro_start_bar", 97))
    # Compute consecutive same-pitch run across expanded piano timeline
    piano_events: list[tuple[float, int]] = []
    for cl in proj.get("arrangement", {}).get("pattern_clips", []):
        pat = pat_map.get(cl.get("pattern_id"))
        if not pat:
            continue
        start_bar = int(cl.get("start_bar", 1))
        pat_bars = int(pat.get("length_bars", 4))
        rep = max(1, int(cl.get("repeat", 1)))
        for r in range(rep):
            base_beat = (start_bar - 1 + r * pat_bars) * 4.0
            for tr in pat.get("tracks", []):
                if tr.get("channel_id") != "ch_piano":
                    continue
                for n in tr.get("notes", []):
                    piano_events.append((round(base_beat + float(n.get("start_beat", 0.0)), 3), pitch_to_midi(str(n.get("pitch", "A4")))))
    max_consec_top = 0
    max_consec_any = 0
    if piano_events:
        piano_events.sort(key=lambda x: (x[0], x[1]))
        groups: list[list[int]] = []
        cur_t = piano_events[0][0]
        cur_g: list[int] = []
        for t_b, m_v in piano_events:
            if abs(t_b - cur_t) <= 0.0625:
                cur_g.append(m_v)
            else:
                groups.append(cur_g)
                cur_t = t_b
                cur_g = [m_v]
        if cur_g:
            groups.append(cur_g)
        run_top = prev_top = 0
        for grp in groups:
            top_p = max(grp)
            run_top = (run_top + 1) if top_p == prev_top else 1
            prev_top = top_p
            max_consec_top = max(max_consec_top, run_top)
        run_any = prev_any = 0
        for _, m_v in piano_events:
            run_any = (run_any + 1) if m_v == prev_any else 1
            prev_any = m_v
            max_consec_any = max(max_consec_any, run_any)
    return {
        "sections": sections,
        "section_str": ", ".join(f"{s['pattern_id']} (bars {s['start_bar']}-{s['end_bar']}, {s['notes']} notes)" for s in sections) or "none",
        "in_outro": any(s["end_bar"] >= outro_start_bar for s in sections),
        "max_consecutive_top_pitch": max_consec_top,
        "max_consecutive_any_pitch": max_consec_any,
        "consecutive_pass": max_consec_top <= 4,
    }


def compute_arp_metrics(proj: dict[str, Any]) -> dict[str, Any]:
    """Compute arp style name, section-wise note density, and duration diversity from project JSON."""
    meta = proj.get("meta", {})
    bp_rhythm = (meta.get("blueprint") or {}).get("rhythm", {}) if isinstance(meta.get("blueprint"), dict) else {}
    arp_name = str(meta.get("arp_pattern_name") or bp_rhythm.get("arp_pattern_name") or meta.get("arp_pattern_mode") or "unknown")
    chord_sway = bool(bp_rhythm.get("arp_chord_sway", True))
    pat_map = {p.get("id"): p for p in proj.get("patterns", [])}
    plan_secs = (meta.get("arrangement_plan") or {}).get("sections", []) if isinstance(meta.get("arrangement_plan"), dict) else []
    raw_secs = plan_secs or proj.get("arrangement", {}).get("sections", [])

    def _norm_sec_kind(sec: dict[str, Any]) -> str:
        raw_k = str(sec.get("kind") or sec.get("name") or "other").strip().lower()
        if "break" in raw_k:
            return "break"
        if "build" in raw_k:
            return "buildup"
        if "drop" in raw_k:
            return "drop"
        if "intro" in raw_k:
            return "intro"
        if "groove" in raw_k:
            return "groove"
        if "outro" in raw_k:
            return "outro"
        return raw_k or "other"

    norm_secs: list[dict[str, Any]] = []
    cur_bar = 1
    for s in raw_secs:
        ln = int(s.get("bars", s.get("length_bars", 0)))
        sb = int(s.get("start_bar", cur_bar))
        norm_secs.append({
            "kind": _norm_sec_kind(s),
            "start_bar": sb,
            "bars": ln,
        })
        cur_bar = sb + ln

    def _bar_kind(bar_1idx: int) -> str:
        for s in norm_secs:
            sb = s["start_bar"]
            ln = s["bars"]
            if sb <= bar_1idx < sb + ln:
                return s["kind"]
        return "other"

    sec_stats: dict[str, dict[str, Any]] = {}
    for s in norm_secs:
        k = s["kind"]
        if k in ("break", "buildup", "drop"):
            entry = sec_stats.setdefault(k, {"bars": 0, "notes": 0, "sixteenth_notes": 0})
            entry["bars"] += s["bars"]

    durs: list[float] = []
    for cl in proj.get("arrangement", {}).get("pattern_clips", []):
        pat = pat_map.get(cl.get("pattern_id"))
        if not pat:
            continue
        start_bar = int(cl.get("start_bar", 1))
        pat_bars = int(pat.get("length_bars", 4))
        rep = max(1, int(cl.get("repeat", 1)))
        for r in range(rep):
            bar_base = start_bar + r * pat_bars
            for tr in pat.get("tracks", []):
                if tr.get("channel_id") != "ch_arp":
                    continue
                for n in tr.get("notes", []):
                    sb = float(n.get("start_beat", 0.0))
                    db = round(float(n.get("duration_beat", 0.25)), 3)
                    durs.append(db)
                    bar_idx = bar_base + int(sb // 4.0)
                    k = _bar_kind(bar_idx)
                    if k not in sec_stats:
                        bars_for_k = sum(s["bars"] for s in norm_secs if s["kind"] == k)
                        sec_stats[k] = {"bars": bars_for_k, "notes": 0, "sixteenth_notes": 0}
                    sec_stats[k]["notes"] += 1
                    frac = round(sb % 0.5, 3)
                    if abs(frac - 0.25) < 0.03 or db <= 0.25:
                        sec_stats[k]["sixteenth_notes"] += 1

    section_density: dict[str, dict[str, Any]] = {}
    for k, st in sec_stats.items():
        bars_k = max(1, int(st["bars"]))
        notes_k = int(st["notes"])
        section_density[k] = {
            "bars": st["bars"],
            "notes": notes_k,
            "notes_per_bar": round(notes_k / bars_k, 2),
            "sixteenth_ratio_pct": round(100.0 * st["sixteenth_notes"] / notes_k, 1) if notes_k else 0.0,
        }

    unique_durs = sorted(set(durs))
    dur_avg = round(sum(durs) / len(durs), 3) if durs else 0.0
    cutoffs: list[float] = []
    for cl in proj.get("arrangement", {}).get("pattern_clips", []):
        pat = pat_map.get(cl.get("pattern_id"))
        if not pat:
            continue
        for tr in pat.get("tracks", []):
            if tr.get("channel_id") == "ch_arp":
                for n in tr.get("notes", []):
                    if n.get("cutoff") is not None:
                        cutoffs.append(float(n["cutoff"]))
    bp_lr = (meta.get("blueprint") or {}).get("lead_roles", {}) if isinstance(meta.get("blueprint"), dict) else {}
    cutoff_base = int((bp_lr.get("arp") or {}).get("cutoff_base", 154))
    cutoff_mean = round(sum(cutoffs) / len(cutoffs), 2) if cutoffs else float(cutoff_base)
    return {
        "arp_pattern_name": arp_name,
        "chord_sway": chord_sway,
        "note_count": len(durs),
        "dur_min": min(durs) if durs else 0.0,
        "dur_max": max(durs) if durs else 0.0,
        "dur_avg": dur_avg,
        "dur_unique_count": len(unique_durs),
        "unique_durs": unique_durs[:10],
        "dur_non_uniform": len(durs) < 8 or len(unique_durs) >= 2,
        "cutoff_base": cutoff_base,
        "cutoff_mean": cutoff_mean,
        "section_density": section_density,
    }


def _expand_timeline_notes(proj: dict[str, Any]) -> dict[str, list[tuple[float, float]]]:
    """Expand arrangement pattern_clips into absolute [start_beat, end_beat) intervals (0-indexed beats) per channel."""
    pat_map = {p.get("id"): p for p in proj.get("patterns", [])}
    out: dict[str, list[tuple[float, float]]] = {}
    for cl in proj.get("arrangement", {}).get("pattern_clips", []):
        pat = pat_map.get(cl.get("pattern_id"))
        if not pat:
            continue
        start_bar = int(cl.get("start_bar", 1))
        pat_bars = int(pat.get("length_bars", 4))
        rep = max(1, int(cl.get("repeat", 1)))
        for r in range(rep):
            base_beat = (start_bar - 1 + r * pat_bars) * 4.0
            for tr in pat.get("tracks", []):
                cid = str(tr.get("channel_id", ""))
                if not cid:
                    continue
                bucket = out.setdefault(cid, [])
                for n in tr.get("notes", []):
                    sb = base_beat + float(n.get("start_beat", 0.0))
                    db = max(0.05, float(n.get("duration_beat", 0.25)))
                    bucket.append((sb, sb + db))
    return out


def compute_piano_overlap_metrics(proj: dict[str, Any]) -> dict[str, Any]:
    """Compute bar-level overlap between ch_piano (Break & Build Piano) and ch_lead1 (Main Lead)."""
    tl = _expand_timeline_notes(proj)
    piano_bars = sorted({int(s // 4.0) + 1 for s, _ in tl.get("ch_piano", [])})
    main_bars = sorted({int(s // 4.0) + 1 for s, _ in tl.get("ch_lead1", [])})
    overlap_bars = sorted(set(piano_bars) & set(main_bars))
    timbre = proj.get("meta", {}).get("main_lead_timbre", "synth")
    return {
        "main_lead_timbre": timbre,
        "piano_bars_count": len(piano_bars),
        "main_lead_bars_count": len(main_bars),
        "simultaneous_bars_count": len(overlap_bars),
        "simultaneous_bars": overlap_bars,
        "pass": len(overlap_bars) == 0,
    }


def compute_drop_lead_piano_balance(proj: dict[str, Any]) -> dict[str, Any]:
    """Verify Drop-section Main Lead vs Piano presence, mixer volume, ducking, and register separation."""
    channels = {ch.get("id"): ch for ch in proj.get("channels", [])}
    ch_lead1 = channels.get("ch_lead1", {})
    ch_piano = channels.get("ch_piano", {})
    lead_vol = float(ch_lead1.get("mixer_volume", 0.92))
    piano_vol = float(ch_piano.get("mixer_volume", 0.72))
    duck_db = float(ch_piano.get("drop_ducking_db", -6.0))
    lead_preset = str(ch_lead1.get("preset", ""))
    sustain_synth = "pluck" not in lead_preset.lower() and proj.get("meta", {}).get("main_lead_timbre", "synth") == "synth"

    plan = proj.get("meta", {}).get("arrangement_plan", {})
    sections = plan.get("sections", [])
    drop_ranges: list[tuple[float, float]] = []
    for sec in sections:
        if str(sec.get("kind", "")).startswith("drop"):
            sb = int(sec.get("start_bar", 1))
            ln = int(sec.get("bars", 16))
            drop_ranges.append(((sb - 1) * 4.0, (sb - 1 + ln) * 4.0))

    pat_map = {p.get("id"): p for p in proj.get("patterns", [])}
    lead_midis: list[int] = []
    lead_vels: list[int] = []
    piano_midis: list[int] = []
    piano_vels: list[int] = []
    for cl in proj.get("arrangement", {}).get("pattern_clips", []):
        pat = pat_map.get(cl.get("pattern_id"))
        if not pat:
            continue
        start_bar = int(cl.get("start_bar", 1))
        pat_bars = int(pat.get("length_bars", 4))
        rep = max(1, int(cl.get("repeat", 1)))
        for r in range(rep):
            base_beat = (start_bar - 1 + r * pat_bars) * 4.0
            for tr in pat.get("tracks", []):
                cid = str(tr.get("channel_id", ""))
                if cid not in ("ch_lead1", "ch_piano"):
                    continue
                for n in tr.get("notes", []):
                    sb = base_beat + float(n.get("start_beat", 0.0))
                    if not any(lo <= sb < hi for lo, hi in drop_ranges):
                        continue
                    m = pitch_to_midi(str(n.get("pitch", "A4")))
                    v = int(n.get("velocity", 90))
                    if cid == "ch_lead1":
                        lead_midis.append(m)
                        lead_vels.append(v)
                    else:
                        piano_midis.append(m)
                        piano_vels.append(v)

    lead_vel_avg = round(sum(lead_vels) / len(lead_vels), 1) if lead_vels else 0.0
    piano_vel_avg = round(sum(piano_vels) / len(piano_vels), 1) if piano_vels else 0.0
    vol_ratio = round(lead_vol / max(0.01, piano_vol), 2)
    ducking_active = (len(piano_midis) == 0) or (duck_db <= -3.0)
    ok = sustain_synth and (lead_vol > piano_vol) and (len(lead_midis) > 0) and ducking_active
    return {
        "lead_preset": lead_preset,
        "lead_sustain_synth": sustain_synth,
        "lead_mixer_volume": lead_vol,
        "piano_mixer_volume": piano_vol,
        "lead_vs_piano_vol_ratio": vol_ratio,
        "piano_drop_ducking_db": duck_db,
        "piano_drop_ducking_active": ducking_active,
        "drop_lead_notes": len(lead_midis),
        "drop_lead_midi_range": f"{min(lead_midis)}-{max(lead_midis)}" if lead_midis else "-",
        "drop_lead_vel_avg": lead_vel_avg,
        "drop_piano_notes": len(piano_midis),
        "drop_piano_midi_range": f"{min(piano_midis)}-{max(piano_midis)}" if piano_midis else "-",
        "drop_piano_vel_avg": piano_vel_avg,
        "pass": ok,
    }


def compute_lead_call_response_metrics(proj: dict[str, Any]) -> dict[str, Any]:
    """Measure time-based and note-based overlap of Sub Lead (ch_lead2) and Lead Accent (ch_lead3) against Main Lead (ch_lead1)."""
    tl = _expand_timeline_notes(proj)
    main_iv = sorted(tl.get("ch_lead1", []))
    sub_iv = sorted(tl.get("ch_lead2", []))
    acc_iv = sorted(tl.get("ch_lead3", []))

    def _overlap_stats(target_iv: list[tuple[float, float]]) -> tuple[float, float, int, int]:
        if not target_iv:
            return 0.0, 0.0, 0, 0
        total_dur = sum(e - s for s, e in target_iv)
        overlap_dur = 0.0
        overlap_notes = 0
        for s, e in target_iv:
            note_ov = 0.0
            for ms, me in main_iv:
                if me <= s:
                    continue
                if ms >= e:
                    break
                ov = min(e, me) - max(s, ms)
                if ov > 1e-4:
                    note_ov += ov
            if note_ov > 1e-4:
                overlap_dur += min(e - s, note_ov)
                overlap_notes += 1
        time_pct = round((overlap_dur / total_dur) * 100.0, 2) if total_dur > 0 else 0.0
        note_pct = round((overlap_notes / len(target_iv)) * 100.0, 2)
        return time_pct, note_pct, overlap_notes, len(target_iv)

    sub_time_pct, sub_note_pct, sub_ov_n, sub_tot_n = _overlap_stats(sub_iv)
    acc_time_pct, acc_note_pct, acc_ov_n, acc_tot_n = _overlap_stats(acc_iv)
    return {
        "main_lead_notes": len(main_iv),
        "sub_lead_notes": sub_tot_n,
        "sub_overlap_notes": sub_ov_n,
        "sub_overlap_time_pct": sub_time_pct,
        "sub_overlap_note_pct": sub_note_pct,
        "sub_pass": sub_time_pct < 50.0 and sub_note_pct < 50.0,
        "accent_notes": acc_tot_n,
        "accent_overlap_notes": acc_ov_n,
        "accent_overlap_time_pct": acc_time_pct,
        "accent_overlap_note_pct": acc_note_pct,
    }


def compute_drop_transition_metrics(proj: dict[str, Any]) -> dict[str, Any]:
    """Compare Drop 1 head bar (and first 8 bars) against the preceding 8 bars (buildup)."""
    plan = proj.get("meta", {}).get("arrangement_plan", {})
    sections = plan.get("sections", [])
    drop1_sec = next((s for s in sections if s.get("kind") == "drop1"), None)
    drop_start_bar = int(drop1_sec.get("start_bar", 49)) if drop1_sec else 49

    tl = _expand_timeline_notes(proj)
    def _count_in_bars(cid: str, b_start: int, b_end: int) -> int:
        lo = (b_start - 1) * 4.0
        hi = b_end * 4.0
        return sum(1 for s, _ in tl.get(cid, []) if lo - 1e-6 <= s < hi - 1e-6)

    pre_start = max(1, drop_start_bar - 8)
    pre_end = drop_start_bar - 1
    pre_bars = max(1, pre_end - pre_start + 1)

    pre_lead = _count_in_bars("ch_lead1", pre_start, pre_end)
    drop_head_lead = _count_in_bars("ch_lead1", drop_start_bar, drop_start_bar)
    drop8_lead = _count_in_bars("ch_lead1", drop_start_bar, drop_start_bar + 7)

    pre_drum_total = _count_in_bars("ch_drums", pre_start, pre_end) + _count_in_bars("ch_kick_dsp", pre_start, pre_end)
    drop_head_drum = _count_in_bars("ch_drums", drop_start_bar, drop_start_bar) + _count_in_bars("ch_kick_dsp", drop_start_bar, drop_start_bar)
    pre_drum_avg = round(pre_drum_total / pre_bars, 2)

    pre_kick_avg = round(_count_in_bars("ch_kick_dsp", pre_start, pre_end) / pre_bars, 2)
    drop_head_kick = _count_in_bars("ch_kick_dsp", drop_start_bar, drop_start_bar)

    # Check buildup tail silence (last 2 beats of bar drop_start_bar - 1 across drums/piano/lead)
    tail_lo = (pre_end - 1) * 4.0 + 2.0
    tail_hi = pre_end * 4.0
    buildup_tail_notes = sum(
        1 for cid in ("ch_drums", "ch_kick_dsp", "ch_piano", "ch_lead1", "ch_lead2")
        for s, _ in tl.get(cid, [])
        if tail_lo - 1e-6 <= s < tail_hi - 1e-6
    )

    changed_elements: list[str] = []
    if pre_lead == 0 and drop_head_lead > 0:
        changed_elements.append("main_lead_entry")
    elif abs(drop_head_lead - (pre_lead / pre_bars)) >= 1.0:
        changed_elements.append("main_lead_density")
    if abs(drop_head_drum - pre_drum_avg) >= 2.0:
        changed_elements.append("drum_note_count")
    if pre_kick_avg < 1.0 and drop_head_kick >= 4:
        changed_elements.append("kick_return")

    return {
        "drop_start_bar": drop_start_bar,
        "pre_bars_range": f"{pre_start}-{pre_end}",
        "pre_8bar_main_lead_notes": pre_lead,
        "drop_head_main_lead_notes": drop_head_lead,
        "drop_8bar_main_lead_notes": drop8_lead,
        "pre_8bar_drum_avg_per_bar": pre_drum_avg,
        "drop_head_drum_notes": drop_head_drum,
        "pre_8bar_kick_avg_per_bar": pre_kick_avg,
        "drop_head_kick_notes": drop_head_kick,
        "buildup_tail_2beat_notes": buildup_tail_notes,
        "changed_elements": changed_elements,
        "pass": len(changed_elements) >= 1,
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


DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
_GEMINI_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def validate_gemini_model_name(
    raw_model: str | None,
    default_model: str = DEFAULT_GEMINI_MODEL,
) -> tuple[str, str]:
    """Validate and normalize a Gemini model name for URL path parameter safety.

    Returns (normalized_model_name, error_reason). When error_reason is non-empty,
    callers must log the raw value and avoid sending it to the API.
    """
    if raw_model is None or raw_model == "":
        return default_model, ""

    if any(ch.isspace() for ch in raw_model):
        return "", "contains_whitespace"
    if any(ch in raw_model for ch in ('"', "'", "=", "?", "&", "#", "%", "\\")):
        return "", "contains_disallowed_character"

    candidate = raw_model
    if candidate.startswith("models/"):
        candidate = candidate[len("models/"):]

    if not candidate or not _GEMINI_MODEL_ID_RE.match(candidate):
        return "", "invalid_model_format"

    return candidate, ""


def generate_track_json_with_gemini(
    index: int,
    base_project: dict[str, Any],
    seed: int = 0,
    manifest_data: dict[str, Any] | None = None,
    prev_main_lead_timbre: str | None = None,
    exclude_archetypes: set[str] | list[str] | None = None,
    prev_archetype: str | None = None,
    recent_motifs: list[dict[str, Any]] | None = None,
    generation_mode: str | None = None,
    concept: dict[str, Any] | None = None,
    exclude_concepts: set[str] | list[str] | None = None,
    prev_concept: str | None = None,
) -> tuple[dict[str, Any], str, str]:
    """Generate a compact musical variation spec or Blueprint via Gemini API."""
    api_key = (os.environ.get("GEMINI_API_KEY_DSP") or os.environ.get("GEMINI_API_KEY", "")).strip()
    fallback_reason = ""
    api_seed = (seed & 0x7FFFFFFF) or 1
    rng = random.Random(seed)

    eff_mode = (generation_mode or os.environ.get("GENERATION_MODE", "blueprint")).strip().lower()
    excluded_set = set(exclude_archetypes or ())
    if concept is not None:
        eff_concept = copy.deepcopy(concept)
    else:
        pre_arch, _ = select_arrangement_archetype(
            {},
            seed=seed,
            exclude_archetypes=exclude_archetypes,
            prev_archetype=prev_archetype,
        )
        eff_concept, _ = select_track_concept(
            pre_arch["id"],
            seed=seed,
            exclude_concepts=exclude_concepts,
            prev_concept=prev_concept,
        )
    directives = eff_concept.get("design_directives", {})
    pref_keys = directives.get("preferred_keys") or ["Am", "Fm", "Dm", "Gm"]
    pref_bpm = int(directives.get("preferred_bpm") or rng.choice([138, 138, 140]))
    track_title = str(eff_concept.get("title") or f"Trance Concept CR-{index:02d}")

    blueprint_eligible = eff_mode in ("blueprint", "blueprint_prototype", "role_batch")

    if blueprint_eligible:
        target_arch_id = str(eff_concept.get("archetype_id") or BLUEPRINT_PROTOTYPE_ARCHETYPE)
        bp, bp_model, bp_err = generate_blueprint_with_gemini(
            index=index,
            seed=seed,
            manifest_data=manifest_data,
            archetype_id=target_arch_id,
            recent_motifs=recent_motifs,
            validate_model_fn=validate_gemini_model_name,
            concept=eff_concept,
        )
        if bp is not None:
            proj = build_project_from_blueprint(
                bp,
                seed,
                inject_fx_fn=_inject_transition_fx_and_automation,
                concept=eff_concept,
            )
            return proj, f"Blueprint Gemini API ({bp_model})", bp_err
        if os.environ.get("BLUEPRINT_ALLOW_LOCAL_SYNTH", "0") == "1":
            local_bp = generate_deterministic_blueprint(
                index=index,
                seed=seed,
                manifest_data=manifest_data,
                archetype_id=target_arch_id,
                concept=eff_concept,
            )
            proj = build_project_from_blueprint(
                local_bp,
                seed,
                inject_fx_fn=_inject_transition_fx_and_automation,
                concept=eff_concept,
            )
            return proj, "Blueprint Local Prototype", bp_err
        fallback_reason = bp_err or "blueprint_gemini_unavailable"
        # Fall through to deterministic non-blueprint fallback (must NOT use blueprint mode)
        fallback_spec = {
            "title": track_title,
            "bpm": pref_bpm,
            "key": rng.choice(pref_keys),
            "pitch_shift": rng.choice([-4, -2, 2, 3, 5]),
            "lead_rhythm_shift_beats": rng.choice([-0.25, 0.25, 0.5]),
            "mid_bass_vel_target": rng.randint(96, 108),
            "sub_bass_vel_target": 114,
        }
        proj = apply_variation_and_manifest(
            base_project,
            fallback_spec,
            seed,
            take_idx=index,
            prev_main_lead_timbre=prev_main_lead_timbre,
            manifest_data=manifest_data,
            exclude_archetypes=exclude_archetypes,
            prev_archetype=prev_archetype,
            concept=eff_concept,
            exclude_concepts=exclude_concepts,
            prev_concept=prev_concept,
        )
        proj.setdefault("meta", {})["is_blueprint_mode"] = False
        return proj, f"Structured Variation Fallback ({track_title})", fallback_reason

    if api_key:
        raw_model = os.environ.get("GEMINI_MODEL")
        model_name, model_err = validate_gemini_model_name(raw_model)
        if model_err:
            fallback_reason = f"invalid_gemini_model: {model_err} (actual={raw_model!r})"
            print(f"[WARN] Invalid GEMINI_MODEL for track {index}: actual={raw_model!r} reason={model_err}")
        else:
            try:
                from google import genai
                from google.genai import types

                client = genai.Client(api_key=api_key)
                target_key = rng.choice(pref_keys)
                target_bpm = pref_bpm

                prompt = (
                    f"Generate a compact Uplifting Trance musical variation JSON object for track #{index} (seed={api_seed}).\n"
                    f"Concept: title='{track_title}', archetype='{eff_concept.get('archetype_id', '')}', "
                    f"scene='{eff_concept.get('scene', '')}', emotion='{eff_concept.get('emotion', '')}', "
                    f"reference_method='{eff_concept.get('reference_method', '')}'.\n"
                    f"Make track #{index} musically distinct and aligned with this concept.\n"
                    f"Return ONLY a single JSON object with these exact keys:\n"
                    f'- "title": {json.dumps(track_title)}\n'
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
                    proj = apply_variation_and_manifest(
                        base_project,
                        spec,
                        seed,
                        take_idx=index,
                        prev_main_lead_timbre=prev_main_lead_timbre,
                        manifest_data=manifest_data,
                        exclude_archetypes=exclude_archetypes,
                        prev_archetype=prev_archetype,
                        concept=eff_concept,
                        exclude_concepts=exclude_concepts,
                        prev_concept=prev_concept,
                    )
                    return proj, f"Gemini API ({model_name})", ""
                fallback_reason = "gemini_invalid_spec_structure"
            except Exception as exc:
                fallback_reason = f"gemini_error: {exc}"
                print(f"[WARN] Gemini generation failed for track {index}, using deterministic variation fallback: {exc}")
    else:
        fallback_reason = "GEMINI_API_KEY is not set"

    fallback_spec = {
        "title": track_title,
        "bpm": pref_bpm,
        "key": rng.choice(pref_keys),
        "pitch_shift": rng.choice([-4, -2, 2, 3, 5]),
        "lead_rhythm_shift_beats": rng.choice([-0.25, 0.25, 0.5]),
        "mid_bass_vel_target": rng.randint(96, 108),
        "sub_bass_vel_target": 114,
    }
    proj = apply_variation_and_manifest(
        base_project,
        fallback_spec,
        seed,
        take_idx=index,
        prev_main_lead_timbre=prev_main_lead_timbre,
        manifest_data=manifest_data,
        exclude_archetypes=exclude_archetypes,
        prev_archetype=prev_archetype,
        concept=eff_concept,
        exclude_concepts=exclude_concepts,
        prev_concept=prev_concept,
    )
    return proj, f"Structured Variation Fallback ({track_title})", fallback_reason


def run_generator(
    take_idx: int,
    seed: int,
    manifest_data: dict[str, Any],
    manifest_trace: dict[str, Any],
    work_dir: pathlib.Path = WORK_DIR,
    stem_override: str | None = None,
    reference_structures: list[dict[str, Any]] | None = None,
    prev_main_lead_timbre: str | None = None,
    exclude_archetypes: set[str] | list[str] | None = None,
    prev_archetype: str | None = None,
    concept: dict[str, Any] | None = None,
    exclude_concepts: set[str] | list[str] | None = None,
    prev_concept: str | None = None,
) -> tuple[pathlib.Path, dict[str, Any], pathlib.Path]:
    """Run one generation pass (JSON -> FLP) and return (flp_path, report_meta, json_path)."""
    work_dir.mkdir(parents=True, exist_ok=True)
    base_project = json.loads(BASE_JSON_PATH.read_text(encoding="utf-8"))

    merged_excludes = set(exclude_archetypes or ())
    merged_concept_excludes = set(exclude_concepts or ())
    eff_prev_archetype = prev_archetype
    eff_prev_concept = prev_concept
    if reference_structures:
        for ref_s in reference_structures:
            ref_arch = str(ref_s.get("arrangement_archetype_id", "")).strip()
            if ref_arch and ref_arch != "unknown":
                merged_excludes.add(ref_arch)
            ref_con = str(ref_s.get("concept_id", "")).strip()
            if ref_con and ref_con != "unknown":
                merged_concept_excludes.add(ref_con)
        if not eff_prev_archetype:
            last_arch = str(reference_structures[-1].get("arrangement_archetype_id", "")).strip()
            if last_arch and last_arch != "unknown":
                eff_prev_archetype = last_arch
        if not eff_prev_concept:
            last_con = str(reference_structures[-1].get("concept_id", "")).strip()
            if last_con and last_con != "unknown":
                eff_prev_concept = last_con

    if concept is not None:
        eff_concept = copy.deepcopy(concept)
    else:
        pre_arch, _ = select_arrangement_archetype(
            {},
            seed=seed,
            exclude_archetypes=merged_excludes,
            prev_archetype=eff_prev_archetype,
        )
        eff_concept, _ = select_track_concept(
            pre_arch["id"],
            seed=seed,
            exclude_concepts=merged_concept_excludes,
            prev_concept=eff_prev_concept,
        )

    stem = stem_override or f"{eff_concept['slug']}_cr_t{take_idx:02d}_s{seed}"
    json_path = work_dir / f"{stem}.json"
    flp_path = work_dir / f"{stem}.flp"

    eff_seed = seed
    reroll_count = 0
    max_rerolls = 8 if reference_structures else 1
    project_data: dict[str, Any] = {}
    source_mode = ""
    fallback_reason = ""
    recent_motifs = [
        ref["motif"]
        for ref in (reference_structures or [])
        if isinstance(ref, dict) and isinstance(ref.get("motif"), dict)
    ]

    for attempt_r in range(max_rerolls):
        cand_seed = seed if attempt_r == 0 else ((seed + attempt_r * 7919) & 0xFFFFFFFF)
        project_data, source_mode, fallback_reason = generate_track_json_with_gemini(
            index=take_idx,
            base_project=base_project,
            seed=cand_seed,
            manifest_data=manifest_data,
            prev_main_lead_timbre=prev_main_lead_timbre,
            exclude_archetypes=merged_excludes,
            prev_archetype=eff_prev_archetype,
            recent_motifs=recent_motifs,
            concept=eff_concept,
            exclude_concepts=merged_concept_excludes,
            prev_concept=eff_prev_concept,
        )
        eff_seed = cand_seed
        if reference_structures:
            cand_sig = compute_structure_signature(project_data)
            cand_div = compare_structure_diversity(cand_sig, reference_structures)
            cur_motif = (project_data.get("meta", {}).get("blueprint") or {}).get("motif")
            motif_sim = compute_motif_similarity(cur_motif, recent_motifs[-1] if recent_motifs else None)
            too_similar_motif = bool(motif_sim.get("has_reference") and motif_sim.get("similarity_pct", 0.0) >= 85.0)
            if (
                not cand_div.get("combo_identical")
                and not cand_div.get("structure_identical")
                and not too_similar_motif
            ):
                break
            reroll_count += 1
        else:
            break

    role_fallbacks = {
        "main_lead": str(project_data.get("meta", {}).get("main_lead_preset", "Sytrus_Lead_FatSaw.fst")),
        "sub_lead": "Sytrus_Lead_Solist.fst",
        "lead_accent": "Sytrus_Lead_Hypersaw.fst",
        "pad": "Sytrus_Pad_AboveClouds.fst",
        "arp": "Sytrus_Pluck_Trance2.fst",
        "fx_reverb": "Fruity Reeverb 2",
    }
    vst_routing = resolve_batch_vst_routing(
        role_fallbacks=role_fallbacks,
        presets_dir=PRESETS_DIR,
        require_fst_for_flp=True,
    )
    role_map = vst_routing.get("roles", {})
    for ch in project_data.get("channels", []):
        role_key = str(ch.get("role", ""))
        r_info = role_map.get(role_key)
        if r_info and not r_info.get("fallback_used") and str(r_info.get("selected_preset", "")).endswith(".fst"):
            ch["preset"] = r_info["selected_preset"]
            ch["vst_routed"] = True
    project_data.setdefault("meta", {})["vst_routing"] = vst_routing

    json_path.write_text(json.dumps(project_data, ensure_ascii=False, indent=2), encoding="utf-8")

    pipeline_mode = os.environ.get("PIPELINE_MODE", "midi_split").strip().lower()
    midi_path = work_dir / f"{stem}.mid"
    midi_validation: dict[str, Any] = {}
    midi_flp_diff: dict[str, Any] = {}
    midi_render: dict[str, Any] = {}
    flp_skipped = False

    if pipeline_mode != "legacy":
        midi_bytes = project_to_midi_bytes(project_data)
        midi_path.write_bytes(midi_bytes)
        ref_midi_sigs = [
            ref["midi_signature"]
            for ref in (reference_structures or [])
            if isinstance(ref, dict) and isinstance(ref.get("midi_signature"), dict)
        ]
        midi_validation = validate_midi(midi_path, reference_midi_sigs=ref_midi_sigs)

        # Optional lightweight MIDI preview render (only if fluidsynth/timidity + soundfont available)
        fs_bin = shutil.which("fluidsynth")
        tm_bin = shutil.which("timidity")
        sf2_env = os.environ.get("MIDI_SOUNDFONT_PATH", "").strip()
        if fs_bin and sf2_env and pathlib.Path(sf2_env).is_file():
            wav_preview = work_dir / f"{stem}_midi_preview.wav"
            try:
                subprocess.run(
                    [fs_bin, "-ni", sf2_env, str(midi_path), "-F", str(wav_preview), "-r", "44100"],
                    check=True,
                    timeout=60,
                )
                midi_render = {"status": "rendered", "wav_filename": wav_preview.name}
            except Exception as exc:
                midi_render = {"status": "failed", "reason": f"fluidsynth_error: {exc}"}
        elif tm_bin:
            wav_preview = work_dir / f"{stem}_midi_preview.wav"
            try:
                subprocess.run(
                    [tm_bin, str(midi_path), "-Ow", "-o", str(wav_preview)],
                    check=True,
                    timeout=60,
                )
                midi_render = {"status": "rendered", "wav_filename": wav_preview.name}
            except Exception as exc:
                midi_render = {"status": "failed", "reason": f"timidity_error: {exc}"}
        else:
            midi_render = {
                "status": "skipped",
                "reason": "no_midi_renderer (fluidsynth/timidity not installed)",
            }

        if not midi_validation.get("valid", False):
            flp_skipped = True
            if flp_path.exists():
                flp_path.unlink()
        else:
            flp_bytes, _ = convert_midi_to_flp(
                midi_bytes=midi_bytes,
                blueprint_project=project_data,
                template_bytes=TEMPLATE_FLP.read_bytes(),
                presets_dir=PRESETS_DIR,
                samples_manifest=load_samples_manifest(),
            )
            flp_path.write_bytes(flp_bytes)
            midi_flp_diff = validate_midi_vs_flp(
                midi_path=midi_path,
                flp_path=flp_path,
                project_json=project_data,
            )
    else:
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
    flp_val = validate_flp(flp_path) if (not flp_skipped and flp_path.is_file()) else {
        "file": flp_path.name,
        "size_bytes": 0,
        "valid": False,
        "errors": ["FLP conversion skipped due to MIDI validation failure"],
        "warnings": [],
        "stats": {},
    }
    structure_sig = compute_structure_signature(project_data, flp_stats=flp_val.get("stats"))
    if midi_validation.get("structure_identity", {}).get("signature"):
        structure_sig["midi_signature"] = midi_validation["structure_identity"]["signature"]
    diversity_check = compare_structure_diversity(structure_sig, reference_structures or [])
    is_bp_mode = bool(meta_info.get("is_blueprint_mode", False))
    bp_obj = meta_info.get("blueprint") or {}
    bp_flp_match = (
        validate_blueprint_vs_flp(bp_obj, flp_path)
        if (is_bp_mode and bp_obj and not flp_skipped and flp_path.is_file())
        else {}
    )
    motif_similarity = compute_motif_similarity(
        bp_obj.get("motif") if bp_obj else None,
        recent_motifs[-1] if recent_motifs else None,
    )
    report_meta = {
        "generation_mode": source_mode,
        "pipeline_mode": pipeline_mode,
        "midi_filename": midi_path.name if midi_path.is_file() else "",
        "midi_validation": midi_validation,
        "midi_flp_diff": midi_flp_diff,
        "midi_render": midi_render,
        "flp_skipped": flp_skipped,
        "is_blueprint_mode": is_bp_mode,
        "blueprint": bp_obj,
        "blueprint_flp_match": bp_flp_match,
        "motif_similarity": motif_similarity,
        "fallback_reason": fallback_reason,
        "seed": eff_seed,
        "seed_raw": eff_seed,
        "seed_int32": (eff_seed & 0x7FFFFFFF) or 1,
        "take_idx": take_idx,
        "diversity_reroll_count": reroll_count,
        "blueprint_flp_match": bp_flp_match,
        "motif_similarity": motif_similarity,
        "vst_routing": vst_routing,
        "note_diff": compute_note_diff(base_project, project_data),
        "manifest_metrics": compute_manifest_metrics(project_data),
        "key_check": check_key_consistency(project_data),
        "drum_roles": compute_drum_role_stats(project_data),
        "lead_role_metrics": compute_lead_role_metrics(project_data),
        "arp_metrics": compute_arp_metrics(project_data),
        "piano_summary": compute_piano_summary(project_data),
        "piano_overlap": compute_piano_overlap_metrics(project_data),
        "drop_lead_piano_balance": compute_drop_lead_piano_balance(project_data),
        "lead_call_response": compute_lead_call_response_metrics(project_data),
        "drop_transition": compute_drop_transition_metrics(project_data),
        "transition_fx": meta_info.get("transition_fx", {}),
        "automation_summary": meta_info.get("automation_summary", {}),
        "piano_spatial": meta_info.get("piano_spatial", {}),
        "pad_chord_names": meta_info.get("pad_chord_names", ""),
        "chord_progression_aggression": meta_info.get(
            "chord_progression_aggression",
            ((bp_obj.get("chord_progression") or {}).get("aggression", "balanced") if isinstance(bp_obj, dict) else "balanced"),
        ),
        "chord_progression_aggression_score": meta_info.get(
            "chord_progression_aggression_score",
            ((bp_obj.get("chord_progression") or {}).get("aggression_score", 0.5) if isinstance(bp_obj, dict) else 0.5),
        ),
        "chord_progression_seventh_positions": meta_info.get(
            "chord_progression_seventh_positions",
            ((bp_obj.get("chord_progression") or {}).get("seventh_chord_positions", [0]) if isinstance(bp_obj, dict) else [0]),
        ),
        "fill_style": meta_info.get(
            "fill_style",
            ((bp_obj.get("rhythm") or {}).get("fill_style", "snare_roll_build") if isinstance(bp_obj, dict) else "snare_roll_build"),
        ),
        "break_single_snare_count": snare_check["count"],
        "break_single_snare_details": snare_check["details"],
        "main_lead_timbre": meta_info.get("main_lead_timbre", "synth"),
        "main_lead_preset": meta_info.get("main_lead_preset", "Sytrus_Lead_FatSaw.fst"),
        "main_lead_timbre_reason": meta_info.get("main_lead_timbre_reason", ""),
        "arrangement_archetype_id": meta_info.get("arrangement_archetype_id", "unknown"),
        "arrangement_archetype_name": meta_info.get("arrangement_archetype_name", "unknown"),
        "arrangement_archetype_reason": meta_info.get("arrangement_archetype_reason", ""),
        "track_title": meta_info.get("title", eff_concept.get("title", "")),
        "concept_id": meta_info.get("concept_id", eff_concept.get("id", "unknown")),
        "concept_title": meta_info.get("concept_title", eff_concept.get("title", "")),
        "concept_slug": meta_info.get("concept_slug", eff_concept.get("slug", "")),
        "concept_scene": meta_info.get("concept_scene", eff_concept.get("scene", "")),
        "concept_emotion": meta_info.get("concept_emotion", eff_concept.get("emotion", "")),
        "concept_reference_method": meta_info.get("concept_reference_method", eff_concept.get("reference_method", "")),
        "concept_design_rationale": meta_info.get("concept_design_rationale", ""),
        "concept_selection_reason": meta_info.get("concept_selection_reason", ""),
        "cr_suffix": extract_cr_suffix(flp_path.name)[1],
        "lead_role_profile": meta_info.get("lead_role_profile", "default"),
        "fx_profile": meta_info.get("fx_profile", {}),
        "manifest_rules_applied": meta_info.get("manifest_rules_applied", {}),
        "trial_overrides_applied": meta_info.get("trial_overrides_applied", []),
        "arrangement_plan": meta_info.get("arrangement_plan", {}),
        "arrangement_plan_reason": meta_info.get("arrangement_plan_reason", ""),
        "chord_progression_id": meta_info.get("chord_progression_id", "unknown"),
        "chord_progression_label": meta_info.get("chord_progression_label", "unknown"),
        "chord_progression_reason": meta_info.get("chord_progression_reason", ""),
        "rhythm_pattern_mode": meta_info.get("rhythm_pattern_mode", "unknown"),
        "rhythm_pattern_label": meta_info.get("rhythm_pattern_label", "unknown"),
        "rhythm_pattern_reason": meta_info.get("rhythm_pattern_reason", ""),
        "lead_motif_style": meta_info.get("lead_motif_style", "unknown"),
        "lead_motif_reason": meta_info.get("lead_motif_reason", ""),
        "structure_signature": structure_sig,
        "diversity_check": diversity_check,
        "kick_change_summary": "ch_kick_dsp: 909 Kick.wav @ C4, vel=127, EQ2+Comp (+ drop head C2 layer)",
        "lead_reverb_setting": (
            f"ch_lead1: EQ2 + Love Philter + Delay 3 + Reeverb 2 ON (Wet max={LEAD_REVERB_MAX}, drop_max={LEAD_REVERB_DROP_MAX}) "
            "/ ch_lead2: EQ2 + Reeverb 2 ON"
        ),
        "lead_reverb_max_limit": LEAD_REVERB_MAX,
        "lead_reverb_drop_max_limit": LEAD_REVERB_DROP_MAX,
        "piano_reverb_max_limit": PIANO_REVERB_MAX,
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
        recent_structures = state_store.load_structures(limit=10)
    except Exception as exc:
        known_md5s = set()
        recent_structures = []
        state_warning = f"state_load_failed: {exc}"
        print(f"[WARN] {state_warning}")

    batch_md5s: set[str] = set()
    batch_archetypes: set[str] = set()
    batch_concepts: set[str] = set()
    prev_archetype: str | None = (
        str(recent_structures[-1].get("arrangement_archetype_id", "")).strip() or None
        if recent_structures else None
    )
    prev_concept: str | None = (
        str(recent_structures[-1].get("concept_id", "")).strip() or None
        if recent_structures else None
    )
    recent_concept_ids: set[str] = {
        str(s.get("concept_id", "")).strip()
        for s in recent_structures
        if isinstance(s, dict) and str(s.get("concept_id", "")).strip() not in ("", "unknown")
    }
    prev_main_lead_timbre: str | None = None
    for i in range(1, track_count + 1):
        seed_0 = derive_seed(batch_id, i, 0)
        pre_arch, _ = select_arrangement_archetype(
            {},
            seed=seed_0,
            exclude_archetypes=batch_archetypes,
            prev_archetype=prev_archetype,
        )
        pre_concept, _ = select_track_concept(
            pre_arch["id"],
            seed=seed_0,
            exclude_concepts=batch_concepts | recent_concept_ids,
            prev_concept=prev_concept,
        )
        base_stem = f"{pre_concept['slug']}_cr_{batch_id}_t{i:02d}"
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
                reference_structures=recent_structures,
                prev_main_lead_timbre=prev_main_lead_timbre,
                exclude_archetypes=batch_archetypes,
                prev_archetype=prev_archetype,
                concept=pre_concept,
                exclude_concepts=batch_concepts | recent_concept_ids,
                prev_concept=prev_concept,
            )
            if report_meta.get("flp_skipped") or not flp_path.is_file():
                dedup_status = "SKIPPED_MIDI_FAIL"
                dedup_reason = "flp_conversion_skipped_due_to_midi_validation"
                break
            md5_hex = calc_md5(flp_path)
            if md5_hex not in known_md5s and md5_hex not in batch_md5s:
                dedup_status = "UNIQUE"
                dedup_reason = ""
                break
            dedup_reason = f"matched_existing_md5_at_attempt_{attempt}"
            print(f"[WARN] DUPLICATE_MD5: take=t{i:02d} attempt={attempt} seed={seed} md5={md5_hex}")

        batch_md5s.add(md5_hex)
        known_md5s.add(md5_hex)
        chosen_arch = str(report_meta.get("arrangement_archetype_id", "")).strip()
        if chosen_arch and chosen_arch != "unknown":
            batch_archetypes.add(chosen_arch)
            prev_archetype = chosen_arch
        chosen_concept = str(report_meta.get("concept_id", "")).strip()
        if chosen_concept and chosen_concept != "unknown":
            batch_concepts.add(chosen_concept)
            prev_concept = chosen_concept
        prev_main_lead_timbre = str(report_meta.get("main_lead_timbre", "synth"))
        cur_sig = report_meta.get("structure_signature")
        if isinstance(cur_sig, dict):
            recent_structures.append(cur_sig)
        try:
            state_store.save(
                md5_hex,
                batch_id=batch_id,
                take_idx=i,
                limit=RECENT_MD5_LIMIT,
                structure_sig=cur_sig if isinstance(cur_sig, dict) else None,
            )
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
        validation = (
            validate_flp(flp_path)
            if (not report_meta.get("flp_skipped") and flp_path.is_file())
            else {
                "file": flp_path.name,
                "size_bytes": 0,
                "valid": False,
                "errors": ["FLP conversion skipped due to MIDI validation failure"],
                "warnings": [],
                "stats": {},
            }
        )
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
            "flp_skipped": bool(report_meta.get("flp_skipped")),
            "midi_valid": bool((report_meta.get("midi_validation") or {}).get("valid", True)),
            "midi_flp_diff_total": (report_meta.get("midi_flp_diff") or {}).get("total_diff"),
            "manifest_source": report_meta.get("manifest_source", "unknown"),
            "manifest_version": report_meta.get("manifest_version", "unknown"),
            "manifest_commit": report_meta.get("manifest_commit", "unknown"),
            "manifest_sha256": report_meta.get("manifest_sha256", report_meta.get("manifest_sha256_12", "unknown")),
            "manifest_fallback_reason": report_meta.get("manifest_fallback_reason", "none"),
            "valid": bool(validation.get("valid")),
        }, ensure_ascii=False))

        midi_file = WORK_DIR / f"{stem}.mid"
        if midi_file.is_file():
            upload_to_drive(drive_service, drive_folder_id, midi_file, "audio/midi")
        upload_to_drive(drive_service, drive_folder_id, json_path, "application/json")
        upload_to_drive(drive_service, drive_folder_id, report_path, "text/markdown")

        if report_meta.get("flp_skipped"):
            continue
        if not validation["valid"]:
            raise RuntimeError(f"Validation failed for {stem}: {validation['errors']}")

        upload_to_drive(drive_service, drive_folder_id, flp_path, "application/octet-stream")

    print(f"Completed Cloud Run FLP batch: {track_count} tracks generated & uploaded.")


if __name__ == "__main__":
    main()
