"""FLP conversion patch: build an FL Studio .flp from role-separated MIDI + Blueprint JSON.

Separates musical note data (from .mid) from sound design, mixer routing,
automation clips, transition audio clips, and FX settings (from Blueprint JSON).
Notes read from MIDI are injected without altering pitch, start time, duration,
or velocity.
"""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
from typing import Any

from build_flp import build_flp_from_template, write_build_report
from build_midi import (
    ROLE_NAME_TO_CHANNEL,
    midi_to_pitch,
    parse_midi_bytes,
    resolve_role_track_name,
)

PLAYLIST_TRACK_BY_CHANNEL: dict[str, int] = {
    "ch_kick_dsp": 1,
    "ch_drums": 2,
    "ch_sub_bass": 3,
    "ch_mid_bass": 4,
    "ch_pad": 5,
    "ch_piano": 6,
    "ch_arp": 7,
    "ch_lead1": 8,
    "ch_lead2": 9,
    "ch_lead3": 10,
}


def resolve_playlist_track(channel_id: str, fallback_idx: int = 16) -> int:
    """Return the dedicated 1-based Playlist Track for a channel ID (1 track = 1 role/timbre)."""
    return PLAYLIST_TRACK_BY_CHANNEL.get(channel_id, fallback_idx)


def _build_role_to_channel_map(channels: list[dict[str, Any]]) -> dict[str, str]:
    """Map canonical role track names to channel IDs defined in the Blueprint JSON."""
    role_map: dict[str, str] = {}
    for ch in channels:
        cid = str(ch.get("id", ""))
        if not cid:
            continue
        rname = resolve_role_track_name(cid, ch)
        if rname not in role_map:
            role_map[rname] = cid
        role_map.setdefault(cid, cid)
    for rname, cid in ROLE_NAME_TO_CHANNEL.items():
        if rname not in role_map and any(str(c.get("id")) == cid for c in channels):
            role_map[rname] = cid
    return role_map


def build_project_from_midi_and_blueprint(
    midi_bytes: bytes,
    blueprint_project: dict[str, Any],
) -> dict[str, Any]:
    """Construct an FLP-ready project dict using notes strictly from MIDI and non-note data from Blueprint JSON."""
    parsed = parse_midi_bytes(midi_bytes)
    proj = copy.deepcopy(blueprint_project)

    # Preserve MIDI tempo / time signature if present
    meta = proj.setdefault("meta", {})
    if parsed.get("bpm"):
        meta["bpm"] = parsed["bpm"]
    if parsed.get("time_signature"):
        meta["time_signature"] = parsed["time_signature"]
    meta["midi_source_ppq"] = parsed.get("ppq", 480)
    meta["midi_source_key"] = (parsed.get("key_signature") or {}).get("key", meta.get("key", "Am"))

    num, den = meta.get("time_signature", [4, 4])
    beats_per_bar = num * (4.0 / den)

    channels = proj.get("channels", [])
    role_to_cid = _build_role_to_channel_map(channels)

    # Optional non-note cutoff metadata for arp from blueprint (does not alter note pitch/start/dur/vel)
    bp_obj = meta.get("blueprint") or {}
    arp_cutoff_base = int(
        ((bp_obj.get("lead_roles") or {}).get("arp") or {}).get("cutoff_base", 154)
    )

    # Collect all notes from MIDI tracks keyed by channel_id
    notes_by_cid: dict[str, list[dict[str, Any]]] = {}
    max_end_beat = 0.0
    for trk in parsed.get("tracks", []):
        role_name = str(trk.get("name", "")).strip()
        cid = role_to_cid.get(role_name)
        if not cid:
            continue
        dst = notes_by_cid.setdefault(cid, [])
        for n in trk.get("notes", []):
            sb = float(n["start_beat"])
            db = float(n["duration_beat"])
            max_end_beat = max(max_end_beat, sb + db)
            note_entry: dict[str, Any] = {
                "pitch": midi_to_pitch(int(n["pitch"])),
                "start_beat": sb,
                "duration_beat": db,
                "velocity": int(n["velocity"]),
            }
            if cid == "ch_arp":
                note_entry["cutoff"] = max(140, min(175, arp_cutoff_base))
            dst.append(note_entry)

    # Build section slices from blueprint arrangement.sections (or fallback to 16-bar chunks)
    arr = proj.setdefault("arrangement", {})
    raw_sections = arr.get("sections") or []
    sections: list[dict[str, Any]] = []
    if raw_sections:
        cur_bar = 1
        for idx, s in enumerate(raw_sections):
            bars = int(s.get("length_bars") or s.get("bars") or 0)
            if bars <= 0:
                continue
            sb = int(s.get("start_bar") or cur_bar)
            sections.append({
                "name": s.get("name", f"Section {idx + 1}"),
                "kind": s.get("kind", "section"),
                "start_bar": sb,
                "length_bars": bars,
            })
            cur_bar = sb + bars
    else:
        total_bars = max(16, int((max_end_beat + beats_per_bar - 1e-6) // beats_per_bar) + 1)
        for b in range(1, total_bars + 1, 16):
            bars = min(16, total_bars - b + 1)
            sections.append({
                "name": f"Part {(b - 1) // 16 + 1}",
                "kind": "section",
                "start_bar": b,
                "length_bars": bars,
            })

    # Assign each MIDI note to the section containing its start_beat (zero loss, zero mutation)
    patterns: list[dict[str, Any]] = []
    pattern_clips: list[dict[str, Any]] = []
    assigned_flags: dict[str, list[bool]] = {
        cid: [False] * len(nlist) for cid, nlist in notes_by_cid.items()
    }

    for idx_s, sec in enumerate(sections):
        sec_start_bar = int(sec["start_bar"])
        sec_bars = int(sec["length_bars"])
        sec_start_beat = (sec_start_bar - 1) * beats_per_bar
        sec_end_beat = sec_start_beat + sec_bars * beats_per_bar
        kind = sec.get("kind", "sec")

        for ch_idx_order, ch in enumerate(channels):
            cid = str(ch.get("id", ""))
            nlist = notes_by_cid.get(cid)
            if not nlist:
                continue
            flags = assigned_flags[cid]
            sec_notes: list[dict[str, Any]] = []
            for n_i, note in enumerate(nlist):
                if flags[n_i]:
                    continue
                if sec_start_beat - 1e-6 <= note["start_beat"] < sec_end_beat - 1e-6:
                    flags[n_i] = True
                    rel_note = dict(note)
                    rel_note["start_beat"] = max(0.0, note["start_beat"] - sec_start_beat)
                    sec_notes.append(rel_note)
            if sec_notes:
                pl_track = resolve_playlist_track(cid, fallback_idx=16 + ch_idx_order)
                pat_id = f"pat_midi_{idx_s + 1:02d}_{kind}_{cid}"
                patterns.append({
                    "id": pat_id,
                    "name": f"MIDI {sec['name']} [{cid}]",
                    "length_bars": sec_bars,
                    "tracks": [{"channel_id": cid, "notes": sec_notes}],
                })
                pattern_clips.append({
                    "pattern_id": pat_id,
                    "playlist_track": pl_track,
                    "start_bar": sec_start_bar,
                    "repeat": 1,
                })

    # Safety net: if any MIDI notes fell outside defined sections, place them in per-channel tail patterns
    min_tail_bar = (sections[-1]["start_bar"] + sections[-1]["length_bars"]) if sections else 1
    min_tail_beat = (min_tail_bar - 1) * beats_per_bar
    for ch_idx_order, ch in enumerate(channels):
        cid = str(ch.get("id", ""))
        nlist = notes_by_cid.get(cid)
        if not nlist:
            continue
        flags = assigned_flags[cid]
        rem = [n for i, n in enumerate(nlist) if not flags[i]]
        if rem:
            max_tail_beat = max(r["start_beat"] + r["duration_beat"] for r in rem)
            tail_bars = max(1, int(((max_tail_beat - min_tail_beat) + beats_per_bar - 1e-6) // beats_per_bar) + 1)
            pl_track = resolve_playlist_track(cid, fallback_idx=16 + ch_idx_order)
            tail_pat_id = f"pat_midi_tail_{cid}"
            patterns.append({
                "id": tail_pat_id,
                "name": f"MIDI Tail [{cid}]",
                "length_bars": tail_bars,
                "tracks": [{
                    "channel_id": cid,
                    "notes": [
                        {**r, "start_beat": max(0.0, r["start_beat"] - min_tail_beat)}
                        for r in rem
                    ],
                }],
            })
            pattern_clips.append({
                "pattern_id": tail_pat_id,
                "playlist_track": pl_track,
                "start_bar": min_tail_bar,
                "repeat": 1,
            })

    proj["patterns"] = patterns
    arr["pattern_clips"] = pattern_clips
    return proj


def convert_midi_to_flp(
    midi_bytes: bytes,
    blueprint_project: dict[str, Any],
    template_bytes: bytes,
    presets_dir: Path | None = None,
    samples_manifest: dict[str, Any] | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """Convert role-separated MIDI bytes + Blueprint JSON into FLP binary bytes."""
    proj = build_project_from_midi_and_blueprint(midi_bytes, blueprint_project)
    flp_bytes = build_flp_from_template(
        template_bytes,
        proj,
        presets_dir=presets_dir,
        samples_manifest=samples_manifest,
    )
    return flp_bytes, proj


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Convert a role-separated .mid + Blueprint JSON into an .flp file."
    )
    parser.add_argument("--midi", type=Path, required=True, help="Path to role-separated .mid file.")
    parser.add_argument("--blueprint", type=Path, required=True, help="Path to Blueprint/project JSON file.")
    parser.add_argument("--template", type=Path, required=True, help="Path to Template.flp.")
    parser.add_argument(
        "--presets-dir",
        type=Path,
        default=Path(__file__).resolve().parent.parent / "presets",
        help="Folder containing .fst channel presets.",
    )
    parser.add_argument(
        "--samples-manifest",
        type=Path,
        default=Path(__file__).resolve().parent.parent / "manifests" / "samples_manifest.json",
        help="Path to samples_manifest.json.",
    )
    parser.add_argument("--out", type=Path, required=True, help="Output .flp path.")
    args = parser.parse_args()

    midi_bytes = args.midi.read_bytes()
    blueprint_project = json.loads(args.blueprint.read_text(encoding="utf-8"))
    template_bytes = args.template.read_bytes()
    manifest = (
        json.loads(args.samples_manifest.read_text(encoding="utf-8"))
        if args.samples_manifest.is_file()
        else None
    )

    flp_bytes, proj = convert_midi_to_flp(
        midi_bytes=midi_bytes,
        blueprint_project=blueprint_project,
        template_bytes=template_bytes,
        presets_dir=args.presets_dir,
        samples_manifest=manifest,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(flp_bytes)
    print(f"Wrote {args.out} ({len(flp_bytes)} bytes)")
    report_path = write_build_report(args.out, proj)
    print(f"Wrote {report_path}")


if __name__ == "__main__":
    main()
