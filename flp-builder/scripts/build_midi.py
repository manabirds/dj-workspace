"""Convert an AI-generated project JSON blueprint into Standard MIDI Files (.mid).

Uses Python standard library only (no external dependencies).
Generates a role-separated SMF Type 1 MIDI file with Tempo, Time Signature,
Key Signature, and role-named tracks (main_lead, sub_lead, pad, piano, arp,
mid_bass, sub_bass, kick, drums, etc.), plus a lightweight SMF Type 1 parser
so downstream validation and MIDI-to-FLP patching can read exact MIDI bytes.
"""

from __future__ import annotations

import argparse
import json
import re
import struct
from pathlib import Path
from typing import Any

PPQ = 480
# Base FLP PPQ is 96 (480 / 5 = 96), so snapping ticks to multiples of 5
# guarantees zero rounding loss when converting MIDI -> FLP.
FLP_BASE_PPQ = 96
TICK_QUANTUM = PPQ // FLP_BASE_PPQ  # 5

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
NOTE_MAP = {
    "C": 0, "C#": 1, "DB": 1,
    "D": 2, "D#": 3, "EB": 3,
    "E": 4,
    "F": 5, "F#": 6, "GB": 6,
    "G": 7, "G#": 8, "AB": 8,
    "A": 9, "A#": 10, "BB": 10,
    "B": 11,
}
PITCH_RE = re.compile(r"^([A-Ga-g][#bB]?)(-?\d+)$")

CHANNEL_TO_ROLE_NAME: dict[str, str] = {
    "ch_lead1": "main_lead",
    "ch_lead2": "sub_lead",
    "ch_lead3": "lead_accent",
    "ch_pad": "pad",
    "ch_piano": "piano",
    "ch_arp": "arp",
    "ch_mid_bass": "mid_bass",
    "ch_sub_bass": "sub_bass",
    "ch_kick_dsp": "kick",
    "ch_drums": "drums",
}

ROLE_NAME_TO_CHANNEL: dict[str, str] = {v: k for k, v in CHANNEL_TO_ROLE_NAME.items()}

# MIDI Key Signature (sf: -7..+7, mi: 0=major, 1=minor)
KEY_SIGNATURE_MAP: dict[str, tuple[int, int]] = {
    "C": (0, 0), "G": (1, 0), "D": (2, 0), "A": (3, 0), "E": (4, 0), "B": (5, 0), "F#": (6, 0), "C#": (7, 0),
    "F": (-1, 0), "BB": (-2, 0), "EB": (-3, 0), "AB": (-4, 0), "DB": (-5, 0), "GB": (-6, 0), "CB": (-7, 0),
    "AM": (0, 1), "EM": (1, 1), "BM": (2, 1), "F#M": (3, 1), "C#M": (4, 1), "G#M": (5, 1), "D#M": (6, 1), "A#M": (7, 1),
    "DM": (-1, 1), "GM": (-2, 1), "CM": (-3, 1), "FM": (-4, 1), "BBM": (-5, 1), "EBM": (-6, 1), "ABM": (-7, 1),
}


def pitch_to_midi(pitch: str) -> int:
    """Convert scientific pitch notation (e.g. 'F#2', 'C4') to MIDI note number (0..127)."""
    match = PITCH_RE.match(pitch.strip())
    if not match:
        raise ValueError(f"Invalid pitch string: {pitch!r}")
    name, octave_str = match.group(1).upper(), match.group(2)
    if name not in NOTE_MAP:
        raise ValueError(f"Unknown note name: {name!r}")
    midi_num = (int(octave_str) + 1) * 12 + NOTE_MAP[name]
    if not 0 <= midi_num <= 127:
        raise ValueError(f"MIDI note out of range (0..127): {pitch} -> {midi_num}")
    return midi_num


def midi_to_pitch(midi_num: int) -> str:
    """Convert MIDI note number (0..127) to scientific pitch notation."""
    m = max(0, min(127, int(midi_num)))
    return f"{NOTE_NAMES[m % 12]}{(m // 12) - 1}"


def key_to_sf_mi(key_str: str) -> tuple[int, int]:
    """Convert key string (e.g. 'Am', 'F#m', 'C') into MIDI Key Signature (sf, mi)."""
    cleaned = key_str.strip()
    upper = cleaned.upper()
    if upper in KEY_SIGNATURE_MAP:
        return KEY_SIGNATURE_MAP[upper]
    # Normalize minor suffix
    if cleaned.endswith("m"):
        cand = cleaned[:-1].upper() + "M"
        if cand in KEY_SIGNATURE_MAP:
            return KEY_SIGNATURE_MAP[cand]
    return (0, 1)  # Default Am


def sf_mi_to_key(sf: int, mi: int) -> str:
    """Convert MIDI Key Signature (sf, mi) back to canonical key string."""
    maj_circle = {
        -7: "Cb", -6: "Gb", -5: "Db", -4: "Ab", -3: "Eb", -2: "Bb", -1: "F",
        0: "C", 1: "G", 2: "D", 3: "A", 4: "E", 5: "B", 6: "F#", 7: "C#",
    }
    min_circle = {
        -7: "Abm", -6: "Ebm", -5: "Bbm", -4: "Fm", -3: "Cm", -2: "Gm", -1: "Dm",
        0: "Am", 1: "Em", 2: "Bm", 3: "F#m", 4: "C#m", 5: "G#m", 6: "D#m", 7: "A#m",
    }
    return min_circle.get(sf, "Am") if mi == 1 else maj_circle.get(sf, "C")


def resolve_role_track_name(channel_id: str, ch_info: dict[str, Any] | None = None) -> str:
    """Map a project channel_id/definition to a canonical role track name."""
    if channel_id in CHANNEL_TO_ROLE_NAME:
        return CHANNEL_TO_ROLE_NAME[channel_id]
    if ch_info:
        role = str(ch_info.get("role", "")).strip()
        if role:
            if role == "piano_backing":
                return "piano"
            return role
    return channel_id


def encode_vlq(value: int) -> bytes:
    """Encode a non-negative integer as MIDI Variable-Length Quantity."""
    buf = [value & 0x7F]
    value >>= 7
    while value:
        buf.append((value & 0x7F) | 0x80)
        value >>= 7
    buf.reverse()
    return bytes(buf)


def decode_vlq(data: bytes, pos: int) -> tuple[int, int]:
    """Decode a MIDI Variable-Length Quantity starting at pos, returning (value, next_pos)."""
    val = 0
    while True:
        b = data[pos]
        pos += 1
        val = (val << 7) | (b & 0x7F)
        if not (b & 0x80):
            return val, pos


def build_track_chunk(events: list[tuple[int, bytes]]) -> bytes:
    """Sort absolute-tick MIDI events and serialize into an MTrk chunk."""
    # Sort by tick, placing Note Off (0x8n) before Note On (0x9n) at the same tick
    def _sort_key(item: tuple[int, bytes]) -> tuple[int, int]:
        tick, msg = item
        if len(msg) >= 1 and msg[0] == 0xFF:
            return (tick, 0)
        if len(msg) >= 1 and (msg[0] & 0xF0) == 0x80:
            return (tick, 1)
        return (tick, 2)

    events.sort(key=_sort_key)
    body = bytearray()
    last_tick = 0
    for tick, data in events:
        delta = max(0, tick - last_tick)
        body.extend(encode_vlq(delta))
        body.extend(data)
        last_tick = tick
    body.extend(b"\x00\xFF\x2F\x00")  # End of Track
    return b"MTrk" + struct.pack(">I", len(body)) + bytes(body)


def _snap_tick_for_flp(beat: float, is_duration: bool = False) -> int:
    """Convert beat offset/duration to 480-PPQ ticks snapped to 96-PPQ (5-tick) grid."""
    base_ticks = int(round(beat * FLP_BASE_PPQ))
    if is_duration:
        base_ticks = max(1, base_ticks)
    else:
        base_ticks = max(0, base_ticks)
    return base_ticks * TICK_QUANTUM


def project_to_midi_bytes(project: dict[str, Any]) -> bytes:
    """Build a role-separated SMF Type 1 MIDI byte stream from a project blueprint dict."""
    meta = project["meta"]
    bpm = float(meta["bpm"])
    num, den = meta.get("time_signature", [4, 4])
    beats_per_bar = num * (4.0 / den)
    key_str = str(meta.get("key", "Am"))
    sf, mi = key_to_sf_mi(key_str)

    channels_by_id = {ch["id"]: ch for ch in project["channels"]}
    patterns_by_id = {pat["id"]: pat for pat in project["patterns"]}

    # Track 0: Tempo, Time Signature, Key Signature & Title meta track
    tempo_us = int(round(60_000_000 / bpm))
    den_pow = {1: 0, 2: 1, 4: 2, 8: 3, 16: 4}.get(den, 2)
    sf_byte = sf & 0xFF
    meta_events: list[tuple[int, bytes]] = [
        (0, b"\xFF\x51\x03" + tempo_us.to_bytes(3, "big")),
        (0, bytes([0xFF, 0x58, 0x04, num, den_pow, 24, 8])),
        (0, bytes([0xFF, 0x59, 0x02, sf_byte, mi])),
    ]
    title_bytes = meta.get("title", "Untitled").encode("utf-8", errors="replace")
    meta_events.append((0, bytes([0xFF, 0x03]) + encode_vlq(len(title_bytes)) + title_bytes))
    info_bytes = f"key={key_str};bpm={bpm};ts={num}/{den}".encode("utf-8", errors="replace")
    meta_events.append((0, bytes([0xFF, 0x01]) + encode_vlq(len(info_bytes)) + info_bytes))

    # Collect unique notes per channel_id from arrangement clips
    # Keyed by (start_tick, midi_note) to prevent overlapping duplicates
    channel_notes: dict[str, dict[tuple[int, int], tuple[int, int]]] = {
        cid: {} for cid in channels_by_id
    }
    for clip in project["arrangement"].get("pattern_clips", []):
        pat = patterns_by_id.get(clip["pattern_id"])
        if not pat:
            continue
        pat_len_bars = pat["length_bars"]
        for rep in range(clip.get("repeat", 1)):
            bar_offset = (clip["start_bar"] - 1) + rep * pat_len_bars
            base_tick = int(round(bar_offset * beats_per_bar * FLP_BASE_PPQ)) * TICK_QUANTUM
            for track in pat["tracks"]:
                cid = track["channel_id"]
                note_map = channel_notes.setdefault(cid, {})
                for note in track["notes"]:
                    midi_note = pitch_to_midi(note["pitch"])
                    vel = max(1, min(127, int(note["velocity"])))
                    start_tick = base_tick + _snap_tick_for_flp(float(note["start_beat"]), is_duration=False)
                    dur_tick = _snap_tick_for_flp(float(note["duration_beat"]), is_duration=True)
                    nkey = (start_tick, midi_note)
                    prev = note_map.get(nkey)
                    if prev is None or dur_tick > prev[0]:
                        note_map[nkey] = (dur_tick, vel)

    tracks = [build_track_chunk(meta_events)]
    used_role_names: set[str] = set()
    midi_ch_idx = 0

    for cid, note_map in channel_notes.items():
        if not note_map:
            continue
        ch_info = channels_by_id.get(cid, {"name": cid})
        role_name = resolve_role_track_name(cid, ch_info)
        if role_name in used_role_names:
            role_name = f"{role_name}_{cid}"
        used_role_names.add(role_name)

        # Reserve MIDI ch 9 for drums/kick if appropriate, skip ch 9 for melodic tracks
        if role_name in ("kick", "drums"):
            midi_ch = 9
        else:
            if midi_ch_idx % 16 == 9:
                midi_ch_idx += 1
            midi_ch = midi_ch_idx % 16
            midi_ch_idx += 1

        name_bytes = role_name.encode("utf-8", errors="replace")
        track_events: list[tuple[int, bytes]] = [
            (0, bytes([0xFF, 0x03]) + encode_vlq(len(name_bytes)) + name_bytes),
        ]
        for (start_tick, midi_note), (dur_tick, vel) in sorted(note_map.items()):
            track_events.append((start_tick, bytes([0x90 | midi_ch, midi_note, vel])))
            track_events.append((start_tick + dur_tick, bytes([0x80 | midi_ch, midi_note, 0])))
        tracks.append(build_track_chunk(track_events))

    header = b"MThd" + struct.pack(">IHHH", 6, 1, len(tracks), PPQ)
    return header + b"".join(tracks)


def parse_midi_bytes(data: bytes) -> dict[str, Any]:
    """Parse an SMF Type 0/1 MIDI byte stream into structured metadata and role tracks."""
    if len(data) < 14 or data[:4] != b"MThd":
        raise ValueError("Invalid MIDI header (missing MThd)")
    hdr_len, fmt, ntracks, ppq = struct.unpack(">IHHH", data[4:14])
    pos = 8 + hdr_len

    bpm = 138.0
    time_sig = [4, 4]
    key_sig = {"sf": 0, "mi": 1, "key": "Am"}
    title = ""
    tracks_out: list[dict[str, Any]] = []

    for trk_idx in range(ntracks):
        if pos + 8 > len(data) or data[pos : pos + 4] != b"MTrk":
            raise ValueError(f"Invalid MTrk chunk at track {trk_idx}")
        trk_len = struct.unpack(">I", data[pos + 4 : pos + 8])[0]
        pos += 8
        trk_end = pos + trk_len

        cur_tick = 0
        running_status = 0
        trk_name = ""
        active_notes: dict[tuple[int, int], list[tuple[int, int]]] = {}
        notes_out: list[dict[str, Any]] = []

        while pos < trk_end:
            delta, pos = decode_vlq(data, pos)
            cur_tick += delta
            if pos >= trk_end:
                break
            status = data[pos]
            if status < 0x80:
                status = running_status
            else:
                pos += 1
                if status < 0xF0:
                    running_status = status

            if status == 0xFF:
                meta_type = data[pos]
                pos += 1
                mlen, pos = decode_vlq(data, pos)
                mdata = data[pos : pos + mlen]
                pos += mlen
                if meta_type == 0x51 and len(mdata) == 3:
                    tempo_us = int.from_bytes(mdata, "big")
                    if tempo_us > 0:
                        bpm = round(60_000_000.0 / tempo_us, 3)
                elif meta_type == 0x58 and len(mdata) >= 2:
                    time_sig = [int(mdata[0]), 2 ** int(mdata[1])]
                elif meta_type == 0x59 and len(mdata) >= 2:
                    sf = struct.unpack("b", mdata[0:1])[0]
                    mi = int(mdata[1])
                    key_sig = {"sf": sf, "mi": mi, "key": sf_mi_to_key(sf, mi)}
                elif meta_type == 0x03:
                    decoded = mdata.decode("utf-8", errors="replace").strip()
                    if trk_idx == 0 and not title:
                        title = decoded
                    elif not trk_name:
                        trk_name = decoded
                elif meta_type == 0x2F:
                    break
            elif status in (0xF0, 0xF7):
                slen, pos = decode_vlq(data, pos)
                pos += slen
            else:
                ev_type = status & 0xF0
                ch = status & 0x0F
                if ev_type in (0xC0, 0xD0):
                    pos += 1
                else:
                    d1 = data[pos]
                    d2 = data[pos + 1]
                    pos += 2
                    if ev_type == 0x90 and d2 > 0:
                        active_notes.setdefault((ch, d1), []).append((cur_tick, d2))
                    elif ev_type == 0x80 or (ev_type == 0x90 and d2 == 0):
                        stack = active_notes.get((ch, d1))
                        if stack:
                            start_t, vel = stack.pop(0)
                            dur_t = max(1, cur_tick - start_t)
                            notes_out.append({
                                "pitch": d1,
                                "pitch_name": midi_to_pitch(d1),
                                "start_tick": start_t,
                                "duration_tick": dur_t,
                                "start_beat": round(start_t / ppq, 6),
                                "duration_beat": round(dur_t / ppq, 6),
                                "velocity": vel,
                            })

        if notes_out or trk_idx > 0:
            notes_out.sort(key=lambda n: (n["start_tick"], n["pitch"], n["duration_tick"]))
            tracks_out.append({
                "track_index": trk_idx,
                "name": trk_name or f"track_{trk_idx}",
                "notes": notes_out,
            })
        pos = trk_end

    return {
        "format": fmt,
        "ppq": ppq,
        "bpm": bpm,
        "time_signature": time_sig,
        "key_signature": key_sig,
        "title": title,
        "tracks": tracks_out,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build role-separated .mid from a project blueprint JSON.")
    parser.add_argument("input_json", type=Path, help="Path to project JSON file.")
    parser.add_argument("--out", type=Path, help="Output .mid path (defaults to dist/<stem>.mid).")
    args = parser.parse_args()

    project = json.loads(args.input_json.read_text(encoding="utf-8"))
    midi_bytes = project_to_midi_bytes(project)

    out_path = args.out
    if not out_path:
        dist_dir = Path(__file__).resolve().parent.parent.parent / "dist"
        dist_dir.mkdir(parents=True, exist_ok=True)
        out_path = dist_dir / f"{args.input_json.stem}.mid"
    else:
        out_path.parent.mkdir(parents=True, exist_ok=True)

    out_path.write_bytes(midi_bytes)
    print(f"Wrote {out_path} ({len(midi_bytes)} bytes)")


if __name__ == "__main__":
    main()
