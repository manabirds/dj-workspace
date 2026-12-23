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
import subprocess
import sys
from typing import Any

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
    expected_version = os.environ.get("EXPECTED_MANIFEST_VERSION", "").strip()
    manifest_commit = os.environ.get("MANIFEST_COMMIT", "unknown").strip()
    raw = manifest_path.read_bytes()
    sha256_12 = hashlib.sha256(raw).hexdigest()[:12]
    data = json.loads(raw.decode("utf-8"))
    actual_version = str(data.get("version", "unknown"))

    if not expected_version:
        manifest_match = "UNSPECIFIED"
    elif actual_version == expected_version:
        manifest_match = "MATCH"
    else:
        manifest_match = f"WARN_MISMATCH(expected={expected_version},actual={actual_version})"
        print(f"[WARN] MANIFEST_VERSION_{manifest_match} path={manifest_path}")

    trace = {
        "manifest_path": str(manifest_path),
        "manifest_version": actual_version,
        "manifest_commit": manifest_commit,
        "manifest_sha256_12": sha256_12,
        "manifest_match": manifest_match,
    }
    return data, trace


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


def apply_variation_and_manifest(
    base_project: dict[str, Any],
    spec: dict[str, Any],
    seed: int,
) -> dict[str, Any]:
    """Apply musical variation spec + Manifest numerical standards to base_project (pitch/start_beat/duration_beat)."""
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
    lead_step_shift = float(spec.get("lead_rhythm_shift_beats", 0.0))
    lead_dur_scale = float(spec.get("lead_duration_scale", 1.0))
    arp_mode = str(spec.get("arp_pattern_mode", "octave_jump"))
    piano_mode = str(spec.get("piano_motif_mode", "spread"))
    arp_cutoff_base = max(140, min(175, int(spec.get("arp_cutoff_base", 158))))
    mid_vel_target = max(94, min(112, int(spec.get("mid_bass_vel_target", 103))))
    sub_vel_target = max(112, min(118, int(spec.get("sub_bass_vel_target", 114))))

    # Align JSON channels with actual FLP-instantiated channels (exclude uninstantiated SFX sample channels)
    # Fix ch_kick_dsp to use FPC_Kit.fst so it actually produces audible 4-on-the-floor kick instead of empty Sampler
    # Reduce Lead reverb: remove Fruity Reeverb 2 from ch_lead1 and ch_lead2 so dry lead cuts through
    for ch in proj.get("channels", []):
        cid = ch.get("id", "")
        if cid == "ch_kick_dsp":
            ch["preset"] = "FPC_Kit.fst"
            ch.pop("sample_id", None)
        elif cid == "ch_lead1":
            ch["fx"] = ["Fruity Parametric EQ 2", "Fruity Delay 3"]
        elif cid == "ch_lead2":
            ch["fx"] = ["Fruity Parametric EQ 2"]

    instantiated_ids = {
        ch.get("id")
        for ch in proj.get("channels", [])
        if ch.get("preset") or ch.get("id") == "ch_kick_dsp"
    }
    proj["channels"] = [ch for ch in proj.get("channels", []) if ch.get("id") in instantiated_ids]

    arp_density = float(spec.get("arp_density", 1.0))
    lead_gate_density = float(spec.get("lead_gate_density", 1.0))

    for pat in proj.get("patterns", []):
        pid = str(pat.get("id", ""))
        pat_len_beats = float(pat.get("length_bars", 4)) * 4.0
        pat["tracks"] = [tr for tr in pat.get("tracks", []) if tr.get("channel_id") in instantiated_ids]
        for tr in pat.get("tracks", []):
            cid = str(tr.get("channel_id", ""))
            if cid == "ch_kick_dsp":
                # Map Sampler C4 to FPC Kick C2 (MIDI 36) with Manifest standard velocity=127
                for n in tr.get("notes", []):
                    n["pitch"] = "C2"
                    n["velocity"] = 127
                continue
            if cid == "ch_drums":
                # Keep snare/clap (D2/D#2) strictly on beats 2 & 4 outside buildup (pat_drm_bld)
                if pid != "pat_drm_bld":
                    filtered = []
                    for n in tr.get("notes", []):
                        p_str = str(n.get("pitch", ""))
                        sb = float(n.get("start_beat", 0.0))
                        if p_str in ("D2", "D#2") and (round(sb % 4.0, 2) not in (1.0, 3.0)):
                            continue
                        filtered.append(n)
                    tr["notes"] = filtered
                continue
            if any(k in cid for k in ("kick", "hh", "clap", "snare", "perc")):
                continue
            notes = tr.get("notes", [])
            new_notes: list[dict[str, Any]] = []
            for idx, note in enumerate(notes):
                # Note-count variation (avoid identical 5830 notes across takes)
                if "arp" in cid and arp_density < 0.99 and rng.random() > arp_density and (idx % 4 != 0):
                    continue
                if "lead" in cid and lead_gate_density < 0.99 and rng.random() > lead_gate_density and (idx % 4 == 2):
                    continue

                # 1. Pitch transformation
                if "pitch" in note:
                    m = pitch_to_midi(str(note["pitch"]))
                    delta = pitch_shift
                    if "lead" in cid:
                        if contour == "arch" and (idx % 4 == 2):
                            delta += 2
                        elif contour == "ascending" and (idx % 4 == 3):
                            delta += 3
                        elif contour == "call_response" and (idx % 8 >= 4):
                            delta -= 2
                    elif "arp" in cid and arp_mode == "octave_jump" and (idx % 4 == 3):
                        delta += 12
                    elif "arp" in cid and arp_mode == "fifth_accent" and (idx % 4 == 2):
                        delta += 7
                    snapped = snap_to_scale(m + delta, scale_pcs)
                    if "sub_bass" in cid:
                        # Lift sub_bass out of inaudible sub-36 MIDI range into audible 36..48 range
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

                # 2. Start & duration transformation (no intentional off-timing on ch_piano)
                if "start_beat" in note:
                    sb = float(note["start_beat"])
                    if "lead" in cid and lead_step_shift != 0.0 and (idx % 2 == 1):
                        sb = max(0.0, min(pat_len_beats - 0.125, sb + lead_step_shift))
                    elif "arp" in cid and arp_mode == "syncopated" and (idx % 4 == 1):
                        sb = max(0.0, min(pat_len_beats - 0.125, sb + 0.25))
                    note["start_beat"] = round(sb, 3)

                if "duration_beat" in note:
                    db = float(note["duration_beat"])
                    if "lead" in cid and lead_dur_scale != 1.0:
                        db = max(0.125, round(db * lead_dur_scale, 3))
                    elif "mid_bass" in cid:
                        db = max(0.125, round(db * (0.85 if (idx % 2 == 0) else 1.05), 3))
                    note["duration_beat"] = db

                # 3. Manifest numerical standards (velocity 1..127, mod_x cutoff 0..255)
                if "mid_bass" in cid:
                    note["velocity"] = max(94, min(112, mid_vel_target + rng.randint(-5, 5)))
                elif "sub_bass" in cid:
                    note["velocity"] = sub_vel_target
                elif "velocity" in note:
                    note["velocity"] = max(55, min(127, int(note["velocity"]) + rng.randint(-6, 6)))

                if "arp" in cid:
                    note["cutoff"] = max(140, min(175, arp_cutoff_base + rng.randint(-12, 12)))
                elif "sub_bass" in cid:
                    note["cutoff"] = max(160, min(190, 175 + rng.randint(-10, 10)))
                elif "cutoff" in note:
                    note["cutoff"] = max(40, min(220, int(note["cutoff"]) + rng.randint(-10, 10)))
                new_notes.append(note)
                if "lead" in cid and spec.get("lead_subdivide") and float(note.get("duration_beat", 0)) >= 1.0 and (idx % 5 == 0):
                    extra = copy.deepcopy(note)
                    extra["start_beat"] = round(min(pat_len_beats - 0.125, float(note.get("start_beat", 0)) + 0.5), 3)
                    extra["duration_beat"] = 0.375
                    new_notes.append(extra)
            tr["notes"] = new_notes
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
        "kick_channel": "DSP Kick 138 (FPC_Kit.fst / C2)",
        "kick": kick_n,
        "kick_vel": kick_vel,
        "snare_clap": snare_n,
        "hat": hat_n,
        "other_perc": perc_n,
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
        "lead_reverb_setting": "ch_lead1/ch_lead2: Fruity Reeverb 2 OFF (Dry, Delay 3 only on ch_lead1)",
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


def upload_to_drive(drive_service: Any, folder_id: str, file_path: pathlib.Path, mime_type: str) -> str:
    """Upload a local file to the target Google Drive folder."""
    metadata = {"name": file_path.name, "parents": [folder_id]}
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
    ts = datetime.datetime.now(JST).strftime("%Y%m%d_%H%M")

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
        stem = f"aurora_ascent_cr_{ts}_t{i:02d}"
        flp_path = WORK_DIR / f"{stem}.flp"
        json_path = WORK_DIR / f"{stem}.json"
        report_path = WORK_DIR / f"{stem}_report.md"

        report_meta: dict[str, Any] = {}
        md5_hex = ""
        seed = 0
        dedup_status = "DUPLICATE"
        dedup_reason = ""

        for attempt in range(MAX_DEDUP_ATTEMPTS):
            seed = derive_seed(ts, i, attempt)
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
            state_store.save(md5_hex, batch_id=ts, take_idx=i, limit=RECENT_MD5_LIMIT)
        except Exception as exc:
            save_warn = f"state_save_failed: {exc}"
            state_warning = f"{state_warning}; {save_warn}".strip("; ")
            print(f"[WARN] {save_warn}")

        report_meta.update({
            "batch_id": ts,
            "take_idx": i,
            "seed": seed,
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

        if not validation["valid"]:
            raise RuntimeError(f"Validation failed for {stem}: {validation['errors']}")

        upload_to_drive(drive_service, drive_folder_id, json_path, "application/json")
        upload_to_drive(drive_service, drive_folder_id, flp_path, "application/octet-stream")
        upload_to_drive(drive_service, drive_folder_id, report_path, "text/markdown")

    print(f"Completed Cloud Run FLP batch: {track_count} tracks generated & uploaded.")


if __name__ == "__main__":
    main()
