"""Convert an AI-generated project JSON blueprint into Standard MIDI Files (.mid).

Uses Python standard library only (no external dependencies).
Generates a full-arrangement multi-track SMF Type 1 MIDI file ready to import
into FL Studio (or to feed into a subsequent PyFLP template injector).
"""

from __future__ import annotations

import argparse
import json
import re
import struct
from pathlib import Path

PPQ = 480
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


def encode_vlq(value: int) -> bytes:
    """Encode a non-negative integer as MIDI Variable-Length Quantity."""
    buf = [value & 0x7F]
    value >>= 7
    while value:
        buf.append((value & 0x7F) | 0x80)
        value >>= 7
    buf.reverse()
    return bytes(buf)


def build_track_chunk(events: list[tuple[int, bytes]]) -> bytes:
    """Sort absolute-tick MIDI events and serialize into an MTrk chunk."""
    events.sort(key=lambda item: item[0])
    body = bytearray()
    last_tick = 0
    for tick, data in events:
        delta = max(0, tick - last_tick)
        body.extend(encode_vlq(delta))
        body.extend(data)
        last_tick = tick
    body.extend(b"\x00\xFF\x2F\x00")  # End of Track
    return b"MTrk" + struct.pack(">I", len(body)) + bytes(body)


def project_to_midi_bytes(project: dict) -> bytes:
    """Build an SMF Type 1 MIDI byte stream from a project blueprint dict."""
    meta = project["meta"]
    bpm = float(meta["bpm"])
    num, den = meta.get("time_signature", [4, 4])
    beats_per_bar = num * (4.0 / den)

    channels_by_id = {ch["id"]: ch for ch in project["channels"]}
    patterns_by_id = {pat["id"]: pat for pat in project["patterns"]}

    # Track 0: Tempo & Time Signature meta track
    tempo_us = int(round(60_000_000 / bpm))
    den_pow = {1: 0, 2: 1, 4: 2, 8: 3, 16: 4}.get(den, 2)
    meta_events: list[tuple[int, bytes]] = [
        (0, b"\xFF\x51\x03" + tempo_us.to_bytes(3, "big")),
        (0, bytes([0xFF, 0x58, 0x04, num, den_pow, 24, 8])),
    ]
    title_bytes = meta.get("title", "Untitled").encode("utf-8", errors="replace")
    meta_events.append((0, bytes([0xFF, 0x03]) + encode_vlq(len(title_bytes)) + title_bytes))

    # Collect note events per channel_id from arrangement clips
    channel_events: dict[str, list[tuple[int, bytes]]] = {cid: [] for cid in channels_by_id}
    for clip in project["arrangement"].get("pattern_clips", []):
        pat = patterns_by_id.get(clip["pattern_id"])
        if not pat:
            continue
        pat_len_bars = pat["length_bars"]
        for rep in range(clip.get("repeat", 1)):
            bar_offset = (clip["start_bar"] - 1) + rep * pat_len_bars
            base_tick = int(round(bar_offset * beats_per_bar * PPQ))
            for track in pat["tracks"]:
                cid = track["channel_id"]
                ev_list = channel_events.setdefault(cid, [])
                for note in track["notes"]:
                    midi_note = pitch_to_midi(note["pitch"])
                    vel = max(1, min(127, int(note["velocity"])))
                    start_tick = base_tick + int(round(note["start_beat"] * PPQ))
                    dur_tick = max(1, int(round(note["duration_beat"] * PPQ)))
                    ev_list.append((start_tick, bytes([0x90, midi_note, vel])))
                    ev_list.append((start_tick + dur_tick, bytes([0x80, midi_note, 0])))

    tracks = [build_track_chunk(meta_events)]
    for idx, (cid, ev_list) in enumerate(channel_events.items()):
        if not ev_list:
            continue
        ch_info = channels_by_id.get(cid, {"name": cid})
        name_bytes = ch_info["name"].encode("utf-8", errors="replace")
        midi_ch = idx % 16
        # Remap channel nibble (skipping drum ch 9 if needed, or keep sequential)
        remapped = [(0, bytes([0xFF, 0x03]) + encode_vlq(len(name_bytes)) + name_bytes)]
        for tick, msg in ev_list:
            remapped.append((tick, bytes([(msg[0] & 0xF0) | midi_ch, msg[1], msg[2]])))
        tracks.append(build_track_chunk(remapped))

    header = b"MThd" + struct.pack(">IHHH", 6, 1, len(tracks), PPQ)
    return header + b"".join(tracks)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build .mid from a project blueprint JSON.")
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
