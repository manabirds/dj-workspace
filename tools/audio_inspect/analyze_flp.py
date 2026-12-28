"""FLP project binary analysis CLI (read-only)."""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path
from typing import Any

# Reuse existing FLP binary parser from flp-builder/scripts/build_flp.py when available
_REPO_ROOT = Path(__file__).resolve().parents[2]
_FLP_SCRIPTS = _REPO_ROOT / "flp-builder" / "scripts"
if _FLP_SCRIPTS.is_dir() and str(_FLP_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_FLP_SCRIPTS))

try:
    from build_flp import NOTE_STRUCT, parse_flp_events  # type: ignore
except ImportError:
    NOTE_STRUCT = struct.Struct("<IHHIHHBBBBBBBB")

    def parse_flp_events(data: bytes) -> tuple[bytes, int, list[tuple[int, bytes]]]:
        if data[:4] != b"FLhd" or data[14:18] != b"FLdt":
            raise ValueError("Not a valid FL Studio .flp file.")
        _, _, _, _, ppq = struct.unpack("<4sIHHH", data[:14])
        dt_size = struct.unpack("<I", data[18:22])[0]
        pos = 22
        end = min(len(data), 22 + dt_size)
        events: list[tuple[int, bytes]] = []
        while pos < end:
            eid = data[pos]
            pos += 1
            if eid < 64:
                val = data[pos : pos + 1]
                pos += 1
            elif eid < 128:
                val = data[pos : pos + 2]
                pos += 2
            elif eid < 192:
                if (
                    eid == 172
                    and pos + 11 <= end
                    and data[pos : pos + 4] == b"\x01\x01\x00\xc0"
                    and data[pos + 5 : pos + 11] == b"F\x00L\x00 \x00"
                ):
                    val = data[pos : pos + 3]
                    pos += 3
                else:
                    val = data[pos : pos + 4]
                    pos += 4
            else:
                sz = 0
                shift = 0
                while pos < end:
                    b = data[pos]
                    pos += 1
                    sz |= (b & 0x7F) << shift
                    if not (b & 0x80):
                        break
                    shift += 7
                val = data[pos : pos + sz]
                pos += sz
            events.append((eid, val))
        return data[:14], ppq, events


CHAN_TYPE_LABELS = {
    0: "Sampler",
    2: "Generator",
    3: "Layer",
    4: "AudioClip",
    5: "Automation",
}


def _decode_text(val: bytes) -> str:
    """Decode UTF-16LE or ASCII FLP text event."""
    if not val:
        return ""
    if len(val) >= 2 and b"\x00" in val[1::2]:
        return val.decode("utf-16-le", errors="ignore").rstrip("\x00")
    # Fallback: try UTF-16LE if even length and looks like UTF-16, else ASCII/UTF-8
    if len(val) % 2 == 0 and len(val) >= 4 and val[1] == 0:
        return val.decode("utf-16-le", errors="ignore").rstrip("\x00")
    return val.decode("utf-8", errors="ignore").rstrip("\x00")


def _is_kick_channel(name: str) -> bool:
    low = name.lower()
    return any(tok in low for tok in ("kick", "bd", "bassdrum", "bass_drum"))


def analyze_flp(flp_path: Path) -> dict[str, Any]:
    """Parse an FLP file (read-only) and return structured diagnostics."""
    raw = flp_path.read_bytes()
    md5 = hashlib.md5(raw).hexdigest()
    header_14, ppq, events = parse_flp_events(raw)
    _, hd_size, fl_format, header_ch_count, _ = struct.unpack("<4sIHHH", header_14)

    fl_version = ""
    project_title = ""
    for eid, val in events:
        if eid == 199 and not fl_version:
            fl_version = val.decode("ascii", errors="ignore").rstrip("\x00")
        elif eid == 194 and not project_title:
            project_title = _decode_text(val)
        if fl_version and project_title:
            break

    # Tempo events (EID=156)
    tempos_bpm = [
        round(struct.unpack("<I", val)[0] / 1000.0, 3)
        for eid, val in events
        if eid == 156 and len(val) >= 4
    ]

    # Parse channels (between EID=64 and pattern/arrangement/mixer sections)
    channels: list[dict[str, Any]] = []
    cur_ch: dict[str, Any] | None = None
    in_channels = True
    automation_events = 0

    for eid, val in events:
        if eid == 234:
            automation_events += 1
        if eid in (65, 99, 236):
            in_channels = False
        if not in_channels:
            continue
        if eid == 64 and len(val) >= 2:
            if cur_ch is not None:
                channels.append(cur_ch)
            ch_idx = struct.unpack("<H", val[:2])[0]
            cur_ch = {
                "index": ch_idx,
                "name": "",
                "type": None,
                "type_label": "Unknown",
                "plugin_name": "",
                "sample_path": "",
                "preset": "",
                "empty_preset": False,
                "mixer_insert": None,
            }
        elif cur_ch is not None:
            if eid == 21 and len(val) >= 1:
                ct = val[0]
                cur_ch["type"] = ct
                cur_ch["type_label"] = CHAN_TYPE_LABELS.get(ct, f"Type({ct})")
            elif eid == 22 and len(val) >= 1:
                cur_ch["mixer_insert"] = struct.unpack("<b", val[:1])[0]
            elif eid == 203:
                cur_ch["name"] = _decode_text(val)
            elif eid == 201:
                cur_ch["plugin_name"] = _decode_text(val)
            elif eid == 196:
                cur_ch["sample_path"] = _decode_text(val)

    if cur_ch is not None:
        channels.append(cur_ch)

    for ch in channels:
        preset = ch["plugin_name"] or ch["sample_path"]
        ch["preset"] = preset
        # Empty preset check: named non-automation channel with neither plugin nor sample
        is_auto = ch["type"] == 5
        ch["empty_preset"] = bool(ch["name"]) and not is_auto and not preset

    ch_by_idx = {ch["index"]: ch for ch in channels}

    # Structure metrics
    pattern_count = sum(1 for eid, _ in events if eid == 65)
    playlist_clip_count = sum(
        len(val) // 88 for eid, val in events if eid == 233
    )
    automation_channel_count = max(
        sum(1 for ch in channels if ch["type"] == 5),
        automation_events,
    )

    # Note statistics per channel (EID=224)
    notes_by_ch: dict[int, list[tuple[int, int, int]]] = {}
    for eid, val in events:
        if eid != 224:
            continue
        for off in range(0, len(val) - (NOTE_STRUCT.size - 1), NOTE_STRUCT.size):
            unpacked = NOTE_STRUCT.unpack_from(val, off)
            rack_ch = int(unpacked[2])
            dur_tick = int(unpacked[3])
            key = int(unpacked[4])
            vel = int(unpacked[11])
            notes_by_ch.setdefault(rack_ch, []).append((key, vel, dur_tick))

    note_stats: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    for ch in channels:
        if ch["empty_preset"]:
            warnings.append({
                "flag": "EMPTY_PRESET_CHANNEL",
                "channel_index": ch["index"],
                "channel_name": ch["name"],
                "detail": f"Channel '{ch['name']}' has no plugin_name or sample_path.",
            })

    for rack_ch in sorted(notes_by_ch):
        recs = notes_by_ch[rack_ch]
        ch_info = ch_by_idx.get(rack_ch, {})
        ch_name = ch_info.get("name", f"Channel_{rack_ch}")
        pitches = [r[0] for r in recs]
        vels = [r[1] for r in recs]
        durs_beats = [round(r[2] / ppq, 4) if ppq > 0 else float(r[2]) for r in recs]
        durs_ticks = [r[2] for r in recs]

        stat = {
            "channel_index": rack_ch,
            "channel_name": ch_name,
            "note_count": len(recs),
            "pitch_min": min(pitches),
            "pitch_max": max(pitches),
            "velocity_min": min(vels),
            "velocity_avg": round(sum(vels) / len(vels), 2),
            "velocity_max": max(vels),
            "duration_min_beats": min(durs_beats),
            "duration_avg_beats": round(sum(durs_beats) / len(durs_beats), 4),
            "duration_max_beats": max(durs_beats),
        }
        note_stats.append(stat)

        if len(recs) >= 32 and min(durs_ticks) == max(durs_ticks):
            warnings.append({
                "flag": "ROBOTIC_UNIFORM_DURATION",
                "channel_index": rack_ch,
                "channel_name": ch_name,
                "detail": f"{len(recs)} notes all have identical duration {stat['duration_min_beats']} beats.",
            })
        if len(recs) >= 32 and min(vels) == max(vels) and not _is_kick_channel(ch_name):
            warnings.append({
                "flag": "FLAT_VELOCITY",
                "channel_index": rack_ch,
                "channel_name": ch_name,
                "detail": f"{len(recs)} notes all have identical velocity {stat['velocity_min']}.",
            })

    return {
        "file": flp_path.name,
        "path": str(flp_path),
        "file_size_bytes": len(raw),
        "md5": md5,
        "header": {
            "fl_version": fl_version,
            "project_title": project_title,
            "hd_size": hd_size,
            "format": fl_format,
            "header_channel_count": header_ch_count,
            "parsed_channel_count": len(channels),
            "ppq": ppq,
        },
        "tempo": {
            "event_count": len(tempos_bpm),
            "bpm_values": tempos_bpm,
            "bpm": tempos_bpm[-1] if tempos_bpm else None,
        },
        "structure": {
            "pattern_count": pattern_count,
            "playlist_clip_count": playlist_clip_count,
            "automation_channel_count": automation_channel_count,
        },
        "channels": channels,
        "note_stats": note_stats,
        "warnings": warnings,
    }


def format_markdown(report: dict[str, Any]) -> str:
    h = report["header"]
    t = report["tempo"]
    s = report["structure"]
    lines = [
        f"# FLP Analysis: {report['file']}",
        f"- **MD5**: `{report['md5']}` | Size: `{report['file_size_bytes']} bytes`",
        f"- **FL Version**: `{h['fl_version'] or 'unknown'}` | Title: `{h.get('project_title') or '(none)'}` | Format: `{h['format']}` | PPQ: `{h['ppq']}` | Channels: `{h['parsed_channel_count']}` (header: `{h['header_channel_count']}`)",
        f"- **Tempo (EID=156)**: count=`{t['event_count']}`, BPM=`{t['bpm_values']}`",
        f"- **Structure**: Patterns=`{s['pattern_count']}` | Playlist Clips=`{s['playlist_clip_count']}` | Automation Channels=`{s['automation_channel_count']}`",
        "",
        "## Channels",
    ]
    for ch in report["channels"]:
        empty_mark = " [EMPTY_PRESET]" if ch["empty_preset"] else ""
        lines.append(
            f"- `[{ch['index']}]` **{ch['name'] or '(unnamed)'}** ({ch['type_label']}) | "
            f"Preset: `{ch['preset'] or '(none)'}` | Mixer: `{ch['mixer_insert']}`{empty_mark}"
        )

    lines.append("")
    lines.append("## Note Statistics (EID=224)")
    if not report["note_stats"]:
        lines.append("- (no notes)")
    else:
        for ns in report["note_stats"]:
            lines.append(
                f"- `[{ns['channel_index']}]` **{ns['channel_name']}**: notes=`{ns['note_count']}`, "
                f"pitch=`{ns['pitch_min']}..{ns['pitch_max']}`, "
                f"vel=`{ns['velocity_min']}/{ns['velocity_avg']}/{ns['velocity_max']}`, "
                f"dur=`{ns['duration_min_beats']}/{ns['duration_avg_beats']}/{ns['duration_max_beats']}` beats"
            )

    lines.append("")
    lines.append("## Warnings")
    if not report["warnings"]:
        lines.append("- None")
    else:
        for w in report["warnings"]:
            lines.append(f"- **{w['flag']}** (`[{w['channel_index']}] {w['channel_name']}`): {w['detail']}")
    return "\n".join(lines)


def format_compact(report: dict[str, Any], max_bytes: int = 1000) -> dict[str, Any]:
    """Return compact (<1 KB) JSON summary for LLM consumption."""
    flags = list(dict.fromkeys(w["flag"] for w in report["warnings"]))
    payload: dict[str, Any] = {
        "file": report["file"],
        "bpm": report["tempo"]["bpm"],
        "ch": report["header"]["parsed_channel_count"],
        "pat": report["structure"]["pattern_count"],
        "clips": report["structure"]["playlist_clip_count"],
        "auto": report["structure"]["automation_channel_count"],
        "flags": [],
    }
    for flag in flags:
        candidate = {**payload, "flags": [*payload["flags"], flag]}
        if len(json.dumps(candidate, separators=(",", ":"), ensure_ascii=False).encode("utf-8")) > max_bytes:
            break
        payload["flags"].append(flag)
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Analyze an FL Studio .flp project file (read-only).")
    parser.add_argument("input_flp", type=Path, help="Path to input .flp file")
    parser.add_argument("--json", action="store_true", help="Output machine-readable JSON")
    parser.add_argument("--compact", action="store_true", help="Output compact 1-line JSON (<1 KB)")
    args = parser.parse_args(argv)

    if not args.input_flp.is_file():
        print(f"Error: File not found: {args.input_flp}", file=sys.stderr)
        return 1

    try:
        report = analyze_flp(args.input_flp)
    except Exception as exc:
        print(f"Error analyzing FLP: {exc}", file=sys.stderr)
        return 1

    if args.compact:
        print(json.dumps(format_compact(report), separators=(",", ":"), ensure_ascii=False))
    elif args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(format_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
