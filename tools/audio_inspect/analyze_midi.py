"""Lightweight MIDI inspection CLI using mido (read-only)."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

try:
    import mido  # type: ignore
except ImportError:
    mido = None


def analyze_midi(midi_path: Path) -> dict[str, Any]:
    """Inspect a .mid/.midi file and return note/velocity/duration stats."""
    if mido is None:
        raise RuntimeError("mido is required to analyze MIDI files. Install requirements-inspect.txt.")

    raw = midi_path.read_bytes()
    md5 = hashlib.md5(raw).hexdigest()
    mid = mido.MidiFile(str(midi_path))

    tempos_bpm: list[float] = []
    velocities: list[int] = []
    pitches: list[int] = []
    durations_ticks: list[int] = []
    active_notes: dict[tuple[int, int, int], list[int]] = {}

    for track_idx, track in enumerate(mid.tracks):
        abs_tick = 0
        for msg in track:
            abs_tick += msg.time
            if msg.type == "set_tempo":
                tempos_bpm.append(round(mido.tempo2bpm(msg.tempo), 3))
            elif msg.type == "note_on" and msg.velocity > 0:
                velocities.append(msg.velocity)
                pitches.append(msg.note)
                active_notes.setdefault((track_idx, msg.channel, msg.note), []).append(abs_tick)
            elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
                key = (track_idx, msg.channel, msg.note)
                starts = active_notes.get(key)
                if starts:
                    start_tick = starts.pop(0)
                    durations_ticks.append(max(0, abs_tick - start_tick))

    tpb = mid.ticks_per_beat or 480
    durations_beats = [round(d / float(tpb), 4) for d in durations_ticks]

    flags: list[str] = []
    if len(velocities) >= 16 and len(set(velocities)) == 1:
        flags.append("FLAT_VELOCITY")
    if len(durations_ticks) >= 16 and len(set(durations_ticks)) == 1:
        flags.append("ROBOTIC_UNIFORM_DURATION")

    return {
        "file": midi_path.name,
        "path": str(midi_path),
        "md5": md5,
        "ticks_per_beat": tpb,
        "track_count": len(mid.tracks),
        "duration_sec": round(float(mid.length), 3),
        "bpm_values": tempos_bpm,
        "bpm": tempos_bpm[0] if tempos_bpm else None,
        "note_count": len(pitches),
        "pitch_min": min(pitches) if pitches else None,
        "pitch_max": max(pitches) if pitches else None,
        "velocity_min": min(velocities) if velocities else None,
        "velocity_avg": round(sum(velocities) / len(velocities), 2) if velocities else None,
        "velocity_max": max(velocities) if velocities else None,
        "duration_min_beats": min(durations_beats) if durations_beats else None,
        "duration_avg_beats": round(sum(durations_beats) / len(durations_beats), 4) if durations_beats else None,
        "duration_max_beats": max(durations_beats) if durations_beats else None,
        "flags": flags,
    }


def format_compact(report: dict[str, Any]) -> dict[str, Any]:
    """Return compact (<1 KB) JSON summary for LLM consumption."""
    return {
        "file": report["file"],
        "bpm": report["bpm"],
        "dur": report["duration_sec"],
        "tracks": report["track_count"],
        "notes": report["note_count"],
        "vel_avg": report["velocity_avg"],
        "flags": report["flags"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Analyze a MIDI file (read-only).")
    parser.add_argument("input_midi", type=Path, help="Path to input .mid/.midi file")
    parser.add_argument("--json", action="store_true", help="Output machine-readable JSON")
    parser.add_argument("--compact", action="store_true", help="Output compact 1-line JSON (<1 KB)")
    args = parser.parse_args(argv)

    if not args.input_midi.is_file():
        print(f"Error: File not found: {args.input_midi}", file=sys.stderr)
        return 1

    try:
        report = analyze_midi(args.input_midi)
    except Exception as exc:
        print(f"Error analyzing MIDI: {exc}", file=sys.stderr)
        return 1

    if args.compact:
        print(json.dumps(format_compact(report), separators=(",", ":"), ensure_ascii=False))
    elif args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
