"""FLP binary validator for Cloud Run FLP pipeline."""
from __future__ import annotations

import pathlib
import struct
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "flp-builder" / "scripts"))

from build_flp import parse_flp_events  # noqa: E402


def validate_flp(flp_path: pathlib.Path) -> dict:
    """Validate an FLP binary file for structural integrity and required events."""
    raw = flp_path.read_bytes()
    result = {
        "file": flp_path.name,
        "size_bytes": len(raw),
        "valid": False,
        "errors": [],
        "warnings": [],
        "stats": {},
    }

    if len(raw) < 22 or raw[:4] != b"FLhd":
        result["errors"].append("Missing or invalid FLhd header")
        return result

    try:
        header_14, ppq, events = parse_flp_events(raw)
        _, _, _, ch_count, _ = struct.unpack("<4sIHHH", header_14)
    except Exception as exc:
        result["errors"].append(f"FLP binary parse error (Invalid data risk): {exc}")
        return result

    eids = [eid for eid, _ in events]
    pat_count = eids.count(65)
    note_events = [val for eid, val in events if eid == 224]
    total_notes = sum(len(v) // 24 for v in note_events)
    playlist_events = [val for eid, val in events if eid == 233]
    total_clips = sum(len(v) // 88 for v in playlist_events)

    tempo_entries = [
        {"idx": idx, "bpm": struct.unpack("<I", v)[0] / 1000.0}
        for idx, (eid, v) in enumerate(events)
        if eid == 156 and len(v) >= 4
    ]
    tempos = [e["bpm"] for e in tempo_entries]
    tempo_indices = [e["idx"] for e in tempo_entries]
    flp_bpm = tempos[-1] if tempos else 0.0
    tempo_consistent = len(tempos) == 1
    channel_names = [
        v.decode("utf-16-le", errors="ignore").rstrip("\x00")
        for eid, v in events
        if eid == 203
    ]

    result["stats"] = {
        "ppq": ppq,
        "bpm": flp_bpm,
        "tempos": tempos,
        "tempo_indices": tempo_indices,
        "tempo_entries": tempo_entries,
        "tempo_consistent": tempo_consistent,
        "channels": ch_count,
        "channel_names": channel_names,
        "patterns": pat_count,
        "notes": total_notes,
        "playlist_clips": total_clips,
        "total_events": len(events),
    }

    if ch_count < 4:
        result["errors"].append(f"Too few channels: {ch_count}")
    if pat_count < 4:
        result["errors"].append(f"Too few patterns: {pat_count}")
    if total_notes < 32:
        result["errors"].append(f"Too few notes: {total_notes}")
    if total_clips < 4:
        result["errors"].append(f"Too few playlist clips (event 233): {total_clips}")

    result["valid"] = len(result["errors"]) == 0
    return result
