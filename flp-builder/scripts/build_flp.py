"""Inject AI-generated patterns and tempo into a template FL Studio project (.flp).

Uses Python standard library only (compatible with Python 3.15+ and FL Studio 26.x).
Preserves all existing template channels, plugins (Nexus, FLEX, Sytrus, etc.),
and mixer routing (Gross Beat, etc.) untouched.
"""

from __future__ import annotations

import argparse
import json
import shutil
import struct
import subprocess
from datetime import datetime
from pathlib import Path

from build_midi import pitch_to_midi

# FLP Event IDs
EID_LOOP_ACTIVE = 9       # BYTE (0=Pattern mode, 1=Song mode)
EID_CHAN_TYPE = 21        # BYTE (2 = Generator plugin)
EID_ROUTED_TO = 22        # I8 (signed byte: 0=Master, 1=Insert 1, ...)
EID_NEW_CHANNEL = 64      # WORD (uint16, 0-based channel index)
EID_NEW_PATTERN = 65      # WORD + 1 (uint16, 1-based pattern index)
EID_SLOT_INDEX = 98       # WORD + 34 (uint16, mixer FX slot 0..9)
EID_NEW_ARRANGEMENT = 99  # WORD + 35 (uint16, arrangement index)
EID_TEMPO = 156           # DWORD + 28 (uint32, bpm * 1000)
EID_PATTERN_NAME = 193    # TEXT + 1 (UTF-16-LE null-terminated)
EID_PROJECT_TITLE = 194   # TEXT + 2 (UTF-16-LE null-terminated)
EID_SAMPLE_PATH = 196     # TEXT + 4 (UTF-16-LE null-terminated)
EID_FL_VERSION = 199      # TEXT + 7 (ASCII)
EID_PLUGIN_NAME = 201     # TEXT + 9 (UTF-16-LE null-terminated)
EID_CHANNEL_NAME = 203    # TEXT + 11 (UTF-16-LE null-terminated)
EID_PLUGIN_INFO = 212     # DATA + 4 (52 bytes: insert_idx, slot_idx, ...)
EID_PATTERN_NOTES = 224   # DATA + 16 (24 bytes per note)
EID_PLAYLIST_ITEMS = 233  # DATA + 25 (88 bytes per playlist clip in FL 26.x)
EID_AUTOMATION = 234      # DATA + 26 (Automation Clip points payload)
EID_MIXER_PARAMS = 236    # DATA + 28 (mixer insert params)
CHAN_TYPE_AUTOMATION = 5  # FL Studio ChannelType.Automation

NOTE_STRUCT = struct.Struct("<IHHIHHBBBBBBBB")
PLAYLIST_ITEM_STRUCT = struct.Struct("<IHHIHH2sH4sIII52s")
PLAYLIST_FL26_TRAILER = bytes.fromhex(
    "00000000000000000000000000000000000000000000000000000000000000000000f03f00000000ffffffff0000000000000000"
)


def encode_varint(value: int) -> bytes:
    """Encode a non-negative integer as FLP VarInt."""
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            break
    return bytes(out)


def parse_flp_events(data: bytes) -> tuple[bytes, int, list[tuple[int, bytes]]]:
    """Parse an FLP file into (header_14_bytes, ppq, list_of_(eid, payload))."""
    if data[:4] != b"FLhd" or data[14:18] != b"FLdt":
        raise ValueError("Not a valid FL Studio .flp file.")
    _, _, _, _, ppq = struct.unpack("<4sIHHH", data[:14])
    dt_size = struct.unpack("<I", data[18:22])[0]
    pos = 22
    end = 22 + dt_size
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
            # FL Studio 26.x header quirk: EID 172 right before EID 192 ("FL Studio ...") has 3 payload bytes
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
            while True:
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


def serialize_flp_events(header_14: bytes, events: list[tuple[int, bytes]]) -> bytes:
    """Serialize header and events back into a valid .flp byte stream."""
    body = bytearray()
    for eid, val in events:
        body.append(eid)
        if eid < 192:
            body.extend(val)
        else:
            body.extend(encode_varint(len(val)))
            body.extend(val)
    return header_14 + b"FLdt" + struct.pack("<I", len(body)) + bytes(body)


def _is_ascii_fl_version(fst_events: list[tuple[int, bytes]]) -> bool:
    for eid, val in fst_events:
        if eid == EID_FL_VERSION:
            ver_str = val.decode("ascii", errors="ignore").rstrip("\x00")
            parts = [int(p) for p in ver_str.split(".") if p.isdigit()]
            return len(parts) >= 2 and (parts[0], parts[1]) < (11, 5)
    return False


def _normalize_text_event(val: bytes, is_ascii: bool) -> bytes:
    if not is_ascii:
        return val
    text = val.decode("ascii", errors="ignore").rstrip("\x00")
    return (text + "\x00").encode("utf-16-le")


def extract_fst_channel_events(
    fst_bytes: bytes, channel_idx: int, channel_name: str, mixer_insert: int = 0
) -> list[tuple[int, bytes]]:
    """Extract generator events from a .fst channel state file for dynamic insertion."""
    _, _, fst_events = parse_flp_events(fst_bytes)
    is_ascii = _is_ascii_fl_version(fst_events)
    out: list[tuple[int, bytes]] = [
        (EID_NEW_CHANNEL, struct.pack("<H", channel_idx)),
        (EID_CHAN_TYPE, b"\x02"),
    ]
    name_bytes = (channel_name + "\x00").encode("utf-16-le")
    name_written = False
    routed_written = False
    started = False
    mixer_byte = struct.pack("<b", max(-1, min(125, int(mixer_insert))))
    for eid, val in fst_events:
        # Skip .fst header/padding events before PluginName (201)
        if not started:
            if eid == EID_PLUGIN_NAME:
                started = True
            else:
                continue
        if eid in (EID_FL_VERSION, EID_NEW_CHANNEL, EID_CHAN_TYPE):
            continue
        if eid == EID_PLUGIN_NAME:
            out.append((EID_PLUGIN_NAME, _normalize_text_event(val, is_ascii)))
        elif eid == EID_CHANNEL_NAME:
            out.append((EID_CHANNEL_NAME, name_bytes))
            name_written = True
        elif eid == EID_ROUTED_TO:
            out.append((EID_ROUTED_TO, mixer_byte))
            routed_written = True
        else:
            out.append((eid, val))
    if not name_written:
        out.append((EID_CHANNEL_NAME, name_bytes))
    if not routed_written and mixer_insert > 0:
        out.append((EID_ROUTED_TO, mixer_byte))
    return out


def _resolve_sample_path(
    sample_id: str | None,
    sample_path_str: str | None,
    samples_manifest: dict | None,
) -> str | None:
    """Resolve a local sample file path from explicit path or samples_manifest.json."""
    if sample_path_str:
        return sample_path_str
    if not sample_id or not samples_manifest:
        return None
    roots = [Path(r) for r in samples_manifest.get("roots", [])]
    if not roots and samples_manifest.get("root_hint"):
        roots = [Path(samples_manifest["root_hint"])]
    for item in samples_manifest.get("samples", []):
        if item.get("sample_id") == sample_id:
            rel = item.get("relative_path", "")
            root_name = item.get("root")
            for r in roots:
                if root_name and r.name != root_name:
                    continue
                cand = r / rel
                if cand.is_file():
                    return str(cand)
            for r in roots:
                cand = r / rel
                if cand.is_file():
                    return str(cand)
    return None


def create_sample_channel_events(
    sampler_fst_bytes: bytes,
    channel_idx: int,
    channel_name: str,
    sample_path: str,
    mixer_insert: int = 0,
    is_audio_clip: bool = False,
) -> list[tuple[int, bytes]]:
    """Create a Sampler (0) or AudioClip (4) channel pointing to a local .wav file."""
    _, _, fst_events = parse_flp_events(sampler_fst_bytes)
    chan_type = b"\x04" if is_audio_clip else b"\x00"
    out: list[tuple[int, bytes]] = [
        (EID_NEW_CHANNEL, struct.pack("<H", channel_idx)),
        (EID_CHAN_TYPE, chan_type),
    ]
    name_bytes = (channel_name + "\x00").encode("utf-16-le")
    sample_bytes = (sample_path + "\x00").encode("utf-16-le")
    mixer_byte = struct.pack("<b", max(-1, min(125, int(mixer_insert))))
    started = False
    sample_written = False
    routed_written = False
    for eid, val in fst_events:
        if not started:
            if eid == EID_PLUGIN_NAME:
                started = True
            else:
                continue
        if eid in (EID_FL_VERSION, EID_NEW_CHANNEL, EID_CHAN_TYPE):
            continue
        if eid == EID_CHANNEL_NAME:
            out.append((EID_CHANNEL_NAME, name_bytes))
        elif eid == EID_SAMPLE_PATH:
            out.append((EID_SAMPLE_PATH, sample_bytes))
            sample_written = True
        elif eid == EID_ROUTED_TO:
            out.append((EID_ROUTED_TO, mixer_byte))
            routed_written = True
        else:
            out.append((eid, val))
    if not sample_written:
        out.append((EID_SAMPLE_PATH, sample_bytes))
    if not routed_written and mixer_insert > 0:
        out.append((EID_ROUTED_TO, mixer_byte))
    return out


def create_automation_channel_events(
    channel_idx: int,
    channel_name: str,
    points: list[dict],
    lfo_amount: int = 0,
) -> list[tuple[int, bytes]]:
    """Create an FL Studio Automation Clip channel (ChanType=5) with EID_AUTOMATION (234)."""
    ordered = sorted(points, key=lambda p: float(p.get("beat", 0.0)))
    if not ordered:
        ordered = [{"beat": 0.0, "value": 0.5, "tension": 0.0}]
    blob = bytearray(struct.pack("<IiBHHII", 1, int(lfo_amount), 0, 0, 0, 0, len(ordered)))
    prev_beat = 0.0
    for idx, pt in enumerate(ordered):
        cur_beat = max(prev_beat, float(pt.get("beat", 0.0)))
        offset = cur_beat if idx == 0 else (cur_beat - prev_beat)
        prev_beat = cur_beat
        val = max(0.0, min(1.0, float(pt.get("value", 0.5))))
        tension = float(pt.get("tension", 0.0))
        blob.extend(struct.pack("<ddf4s", offset, val, tension, b"\x00\x00\x00\x00"))
    return [
        (EID_NEW_CHANNEL, struct.pack("<H", channel_idx)),
        (EID_CHAN_TYPE, bytes([CHAN_TYPE_AUTOMATION])),
        (EID_CHANNEL_NAME, (channel_name + "\x00").encode("utf-16-le")),
        (EID_AUTOMATION, bytes(blob)),
    ]


def _find_fx_fst(fx_name: str, presets_dir: Path | None) -> Path | None:
    """Resolve an effect plugin .fst path by name or '<Plugin>/<Preset>'."""
    rel = fx_name if fx_name.lower().endswith(".fst") else f"{fx_name}.fst"
    rel_path = Path(rel)
    filename = rel_path.name
    roots = [
        (presets_dir / "fx") if presets_dir else None,
        presets_dir,
        Path.home() / "Documents" / "Image-Line" / "FL Studio" / "Presets" / "Plugin presets" / "Effects",
        Path(r"C:\Program Files\Image-Line\FL Studio 2026\Data\Patches\Plugin presets\Effects"),
        Path.home() / "Documents" / "Image-Line" / "FL Studio" / "Presets" / "Plugin database" / "Effects",
        Path(r"C:\Program Files\Image-Line\FL Studio 2026\Data\Patches\Plugin database\Effects"),
    ]
    for root in roots:
        if not root or not root.exists():
            continue
        direct = root / rel_path
        if direct.is_file():
            return direct
        if len(rel_path.parts) >= 2:
            sub_root = root / rel_path.parts[0]
            if sub_root.exists():
                for hit in sub_root.rglob(filename):
                    if hit.is_file():
                        return hit
        else:
            for hit in root.rglob(filename):
                if hit.is_file():
                    return hit
    return None


def extract_fx_slot_events(
    fst_bytes: bytes, insert_idx: int, slot_idx: int
) -> list[tuple[int, bytes]]:
    """Extract effect plugin events from an effect .fst for Mixer slot injection."""
    _, _, fst_events = parse_flp_events(fst_bytes)
    is_ascii = _is_ascii_fl_version(fst_events)
    out: list[tuple[int, bytes]] = []
    started = False
    for eid, val in fst_events:
        if not started:
            if eid == EID_PLUGIN_NAME:
                started = True
            else:
                continue
        # Only keep Mixer-slot safe events; never inject EID_CHANNEL_NAME (203) into Mixer slots
        if eid in (EID_FL_VERSION, EID_SLOT_INDEX, EID_CHANNEL_NAME, EID_NEW_CHANNEL, EID_CHAN_TYPE):
            continue
        if eid == EID_PLUGIN_NAME:
            out.append((EID_PLUGIN_NAME, _normalize_text_event(val, is_ascii)))
        elif eid == EID_PLUGIN_INFO and len(val) >= 8:
            # Patch target (insert_idx, slot_idx) in PluginInfo so FL routes FX to the right insert/slot
            out.append((EID_PLUGIN_INFO, struct.pack("<II", insert_idx, slot_idx) + val[8:]))
        else:
            out.append((eid, val))
    return out


def inject_mixer_fx(
    events: list[tuple[int, bytes]],
    mixer_fx_map: dict[int, list[str]],
    presets_dir: Path | None,
) -> None:
    """Inject effect .fst plugins into specified Mixer Insert slots in-place."""
    if not mixer_fx_map:
        return
    # Collect positions of each Mixer Insert (EID_MIXER_PARAMS = 236)
    insert_positions = [i for i, (eid, _) in enumerate(events) if eid == EID_MIXER_PARAMS]
    # Process inserts in reverse index order so earlier list insertions don't shift later offsets
    for insert_idx in sorted(mixer_fx_map.keys(), reverse=True):
        if not (0 <= insert_idx < len(insert_positions)):
            continue
        fx_list = mixer_fx_map[insert_idx][:10]
        start_pos = insert_positions[insert_idx]
        end_pos = insert_positions[insert_idx + 1] if (insert_idx + 1 < len(insert_positions)) else len(events)

        # Find slot markers (EID_SLOT_INDEX = 98) in this insert
        slot_positions: dict[int, int] = {}
        for pos in range(start_pos + 1, end_pos):
            eid, val = events[pos]
            if eid == EID_SLOT_INDEX:
                slot_idx = int.from_bytes(val, "little")
                slot_positions[slot_idx] = pos

        for slot_idx in range(len(fx_list) - 1, -1, -1):
            if slot_idx not in slot_positions:
                continue
            fst_path = _find_fx_fst(fx_list[slot_idx], presets_dir)
            if not fst_path:
                continue
            fx_events = extract_fx_slot_events(fst_path.read_bytes(), insert_idx, slot_idx)
            pos = slot_positions[slot_idx] + 1
            events[pos:pos] = fx_events


def build_flp_from_template(
    template_bytes: bytes,
    project: dict,
    presets_dir: Path | None = None,
    samples_manifest: dict | None = None,
) -> bytes:
    """Inject tempo, optional .fst/sample channels, patterns, and playlist clips."""
    header_14, ppq, events = parse_flp_events(template_bytes)
    magic, hdr_sz, fmt, template_channels, _ = struct.unpack("<4sIHHH", header_14)

    # 1. Update all Tempo (156) events (no break; deduplicate to 1 event)
    bpm = float(project["meta"]["bpm"])
    tempo_bytes = struct.pack("<I", int(round(bpm * 1000)))
    events = [(eid, val) for eid, val in events if eid != EID_TEMPO]
    insert_idx = next(
        (i + 1 for i, (eid, _) in enumerate(events) if eid == EID_FL_VERSION),
        0,
    )
    events.insert(insert_idx, (EID_TEMPO, tempo_bytes))

    # 1b. Force Song mode (EID_LOOP_ACTIVE = 9 -> 1; 0 is Pattern mode)
    events = [(eid, val) for eid, val in events if eid != EID_LOOP_ACTIVE]
    events.insert(insert_idx + 1, (EID_LOOP_ACTIVE, b"\x01"))

    # 1c. Set Project Title (EID_PROJECT_TITLE = 194) from meta.title
    proj_title = str(project.get("meta", {}).get("title", "")).strip()
    if proj_title:
        title_bytes = (proj_title + "\x00").encode("utf-16-le")
        events = [(eid, val) for eid, val in events if eid != EID_PROJECT_TITLE]
        events.insert(insert_idx + 2, (EID_PROJECT_TITLE, title_bytes))

    # 2. Dynamically append .fst or sample channels
    # If template has only a single unused default "Sampler" channel and all JSON channels resolve,
    # strip the template's dummy Sampler so FLP channel count matches JSON 1:1.
    template_ch_names = [
        val.decode("utf-16-le", errors="ignore").rstrip("\x00")
        for eid, val in events
        if eid == EID_CHANNEL_NAME
    ]
    can_strip_dummy_sampler = (
        template_channels == 1
        and template_ch_names == ["Sampler"]
        and len(project.get("channels", [])) > 0
    )

    channel_index_map: dict[str, int] = {}
    total_channels = 0 if can_strip_dummy_sampler else template_channels
    new_channel_events: list[tuple[int, bytes]] = []
    sampler_tpl_path = (presets_dir / "FPC_Drums.fst") if presets_dir else None
    sampler_tpl_bytes = sampler_tpl_path.read_bytes() if (sampler_tpl_path and sampler_tpl_path.is_file()) else None

    for i, ch in enumerate(project.get("channels", [])):
        if ch.get("source_type") == "sample" and sampler_tpl_bytes:
            spath = _resolve_sample_path(ch.get("sample_id"), ch.get("sample_path"), samples_manifest)
            if spath:
                ch_idx = total_channels
                total_channels += 1
                new_channel_events.extend(
                    create_sample_channel_events(
                        sampler_tpl_bytes,
                        ch_idx,
                        ch["name"],
                        spath,
                        int(ch.get("mixer_insert", 0)),
                        is_audio_clip=False,
                    )
                )
                channel_index_map[ch["id"]] = ch_idx
                continue

        preset_name = ch.get("preset")
        fst_path = None
        if preset_name:
            search_roots = [
                presets_dir,
                Path.home() / "Documents" / "Image-Line" / "FL Studio" / "Presets" / "Channel presets",
            ]
            for root in search_roots:
                if root and (root / preset_name).is_file():
                    fst_path = root / preset_name
                    break
        if fst_path and fst_path.is_file():
            ch_idx = total_channels
            total_channels += 1
            new_channel_events.extend(
                extract_fst_channel_events(
                    fst_path.read_bytes(), ch_idx, ch["name"], int(ch.get("mixer_insert", 0))
                )
            )
            channel_index_map[ch["id"]] = ch_idx
        else:
            channel_index_map[ch["id"]] = min(i, max(0, template_channels - 1))

    # Create AudioClip channels for arrangement.audio_clips
    audio_clip_entries: list[tuple[int, dict]] = []
    for clip in project.get("arrangement", {}).get("audio_clips", []):
        if not sampler_tpl_bytes:
            break
        spath = _resolve_sample_path(clip.get("sample_id"), clip.get("sample_path"), samples_manifest)
        if not spath:
            continue
        ch_idx = total_channels
        total_channels += 1
        clip_name = clip.get("sample_id") or Path(spath).stem
        new_channel_events.extend(
            create_sample_channel_events(
                sampler_tpl_bytes,
                ch_idx,
                clip_name,
                spath,
                int(clip.get("mixer_insert", 0)),
                is_audio_clip=True,
            )
        )
        audio_clip_entries.append((ch_idx, clip))

    # Create Automation Clip channels for project.automation_clips
    automation_clip_entries: list[tuple[int, dict]] = []
    for ac in project.get("automation_clips", []):
        ch_idx = total_channels
        total_channels += 1
        ac_name = str(ac.get("name", f"Auto {ch_idx}"))
        pts = ac.get("points", [])
        new_channel_events.extend(
            create_automation_channel_events(
                ch_idx,
                ac_name,
                pts,
                lfo_amount=int(ac.get("lfo_amount", 0)),
            )
        )
        automation_clip_entries.append((ch_idx, ac))

    if new_channel_events:
        if can_strip_dummy_sampler and len(channel_index_map) == len(project.get("channels", [])):
            ch_start = next((i for i, (eid, _) in enumerate(events) if eid == EID_NEW_CHANNEL), None)
            ch_end = next(
                (
                    i
                    for i, (eid, _) in enumerate(events)
                    if eid in (EID_NEW_PATTERN, EID_NEW_ARRANGEMENT, EID_MIXER_PARAMS)
                ),
                None,
            )
            if ch_start is not None and ch_end is not None and ch_start < ch_end:
                del events[ch_start:ch_end]
        # Insert new channels right after existing channels (before patterns/arrangements/mixer)
        insert_pos = next(
            (
                i
                for i, (eid, _) in enumerate(events)
                if eid in (EID_NEW_PATTERN, EID_NEW_ARRANGEMENT, EID_MIXER_PARAMS)
            ),
            len(events),
        )
        events[insert_pos:insert_pos] = new_channel_events
        header_14 = struct.pack("<4sIHHH", magic, hdr_sz, fmt, total_channels, ppq)

    # Find highest existing pattern index
    existing_pat_ids = [
        int.from_bytes(val, "little")
        for eid, val in events
        if eid == EID_NEW_PATTERN
    ]
    next_pat_idx = (max(existing_pat_ids) + 1) if existing_pat_ids else 1

    # 3. Append patterns and Piano Roll notes
    pattern_idx_map: dict[str, tuple[int, int]] = {}
    for pat in project.get("patterns", []):
        pat_idx = next_pat_idx
        next_pat_idx += 1
        pattern_idx_map[pat["id"]] = (pat_idx, int(pat.get("length_bars", 4)))

        events.append((EID_NEW_PATTERN, struct.pack("<H", pat_idx)))
        pat_name_bytes = (pat.get("name", f"Pattern {pat_idx}") + "\x00").encode("utf-16-le")
        events.append((EID_PATTERN_NAME, pat_name_bytes))

        notes_blob = bytearray()
        raw_notes: list[tuple[int, int, int, int, int, int]] = []
        for track in pat.get("tracks", []):
            if track["channel_id"] not in channel_index_map:
                continue
            rack_ch = channel_index_map[track["channel_id"]]
            for note in track.get("notes", []):
                pos_tick = max(0, int(round(note["start_beat"] * ppq)))
                dur_tick = max(1, int(round(note["duration_beat"] * ppq)))
                key = pitch_to_midi(note["pitch"])
                vel = max(1, min(127, int(note["velocity"])))
                mod_x = max(0, min(255, int(note.get("cutoff", 128))))
                raw_notes.append((pos_tick, rack_ch, dur_tick, key, vel, mod_x))

        raw_notes.sort(key=lambda item: (item[0], item[1], item[3]))
        dedup_notes = []
        seen_note_keys = set()
        for item in raw_notes:
            nkey = (item[0], item[1], item[3])  # (pos_tick, rack_ch, key)
            if nkey in seen_note_keys:
                continue
            seen_note_keys.add(nkey)
            dedup_notes.append(item)
        raw_notes = dedup_notes
        for pos_tick, rack_ch, dur_tick, key, vel, mod_x in raw_notes:
            notes_blob.extend(
                NOTE_STRUCT.pack(
                    pos_tick,  # position
                    0,         # flags
                    rack_ch,   # rack_channel
                    dur_tick,  # length
                    key,       # key (MIDI note)
                    0,         # group
                    120,       # fine_pitch (default center)
                    0,         # _u1
                    64,        # release
                    0,         # midi_channel
                    64,        # pan (center)
                    vel,       # velocity
                    mod_x,     # mod_x (filter cutoff)
                    128,       # mod_y
                )
            )

        if notes_blob:
            events.append((EID_PATTERN_NOTES, bytes(notes_blob)))

    # 4. Populate Playlist arrangement clips (EID_PLAYLIST_ITEMS = 233, FL 26.x 88-byte format)
    num, den = project["meta"].get("time_signature", [4, 4])
    beats_per_bar = num * (4.0 / den)
    ticks_per_bar = int(round(beats_per_bar * ppq))
    playlist_blob = bytearray()
    clip_uid = 1

    for clip in project.get("arrangement", {}).get("pattern_clips", []):
        pat_info = pattern_idx_map.get(clip["pattern_id"])
        if not pat_info:
            continue
        pat_idx, pat_bars = pat_info
        clip_len_ticks = max(1, pat_bars * ticks_per_bar)
        pl_track = max(1, min(500, int(clip.get("playlist_track", 1))))
        track_rvidx = 500 - pl_track
        for rep in range(int(clip.get("repeat", 1))):
            start_bar = int(clip.get("start_bar", 1)) + rep * pat_bars
            pos_ticks = max(0, (start_bar - 1) * ticks_per_bar)
            playlist_blob.extend(
                PLAYLIST_ITEM_STRUCT.pack(
                    pos_ticks,                  # position
                    20480,                      # pattern_base
                    20480 + pat_idx,            # item_index (20480 + 1-based pattern)
                    clip_len_ticks,             # length
                    track_rvidx,                # track_rvidx (499 = Track 1)
                    0,                          # group
                    bytes([120, 0]),            # _u1
                    64,                         # item_flags
                    bytes([64, 100, 128, 128]), # _u2
                    0xFFFFFFFF,                 # start_offset (-1)
                    0xFFFFFFFF,                 # end_offset (-1)
                    clip_uid,                   # unique clip ID
                    PLAYLIST_FL26_TRAILER,      # 52-byte FL 26 trailer
                )
            )
            clip_uid += 1

    for ch_idx, clip in audio_clip_entries:
        len_bars = float(clip.get("length_bars", 2.0))
        clip_len_ticks = max(1, int(round(len_bars * ticks_per_bar)))
        pl_track = max(1, min(500, int(clip.get("playlist_track", 1))))
        track_rvidx = 500 - pl_track
        pos_ticks = max(0, int(round((float(clip.get("start_bar", 1)) - 1.0) * ticks_per_bar)))
        playlist_blob.extend(
            PLAYLIST_ITEM_STRUCT.pack(
                pos_ticks,
                0,                          # pattern_base = 0 for audio clip
                ch_idx,                     # item_index = channel rack index
                clip_len_ticks,
                track_rvidx,
                0,
                bytes([120, 0]),
                64,
                bytes([64, 100, 128, 128]),
                0xFFFFFFFF,
                0xFFFFFFFF,
                clip_uid,
                PLAYLIST_FL26_TRAILER,
            )
        )
        clip_uid += 1

    for ch_idx, ac in automation_clip_entries:
        len_bars = float(ac.get("length_bars", 16.0))
        clip_len_ticks = max(1, int(round(len_bars * ticks_per_bar)))
        pl_track = max(1, min(500, int(ac.get("playlist_track", 8))))
        track_rvidx = 500 - pl_track
        pos_ticks = max(0, int(round((float(ac.get("start_bar", 1)) - 1.0) * ticks_per_bar)))
        playlist_blob.extend(
            PLAYLIST_ITEM_STRUCT.pack(
                pos_ticks,
                0,                          # pattern_base = 0 for automation clip
                ch_idx,                     # item_index = channel rack index
                clip_len_ticks,
                track_rvidx,
                0,
                bytes([120, 0]),
                64,
                bytes([64, 100, 128, 128]),
                0xFFFFFFFF,
                0xFFFFFFFF,
                clip_uid,
                PLAYLIST_FL26_TRAILER,
            )
        )
        clip_uid += 1

    if playlist_blob:
        updated_pl = False
        for idx, (eid, existing_val) in enumerate(events):
            if eid == EID_PLAYLIST_ITEMS:
                events[idx] = (EID_PLAYLIST_ITEMS, existing_val + bytes(playlist_blob))
                updated_pl = True
                break
        if not updated_pl:
            events.append((EID_PLAYLIST_ITEMS, bytes(playlist_blob)))

    # 5. Inject Mixer FX slots from channels[].fx and project.mixer_fx
    mixer_fx_map: dict[int, list[str]] = {}
    for insert_str, fx_names in project.get("mixer_fx", {}).items():
        mixer_fx_map[int(insert_str)] = list(fx_names)
    for ch in project.get("channels", []):
        fx_names = ch.get("fx")
        if fx_names:
            mixer_fx_map[int(ch.get("mixer_insert", 0))] = list(fx_names)
    inject_mixer_fx(events, mixer_fx_map, presets_dir)

    out_bytes = serialize_flp_events(header_14, events)
    from sample_guard import audit_and_remediate_flp_bytes

    out_bytes, sample_audit = audit_and_remediate_flp_bytes(
        out_bytes,
        flp_label=str(project.get("meta", {}).get("title", "generated.flp")),
        samples_manifest=samples_manifest,
        replace_missing=True,
    )
    for rep in sample_audit.get("replacements", []):
        print(
            f"[sample_guard] Replaced missing sample on '{rep['channel_name']}': "
            f"{rep['original']} -> {rep['replacement']}"
        )
    for unres in sample_audit.get("unresolvable", []):
        print(
            f"[sample_guard][WARN] Unresolvable missing sample on '{unres.get('channel_name', '')}': "
            f"{unres.get('raw_path')}"
        )
    return out_bytes


def write_build_report(out_path: Path, project: dict) -> Path:
    """Write a companion '<track>_<timestamp>_改善点.md' summary alongside the .flp."""
    ts = datetime.now().strftime("%Y%m%d_%H%M")
    report_path = out_path.parent / f"{out_path.stem}_{ts}_改善点.md"
    meta = project.get("meta", {})
    channels = project.get("channels", [])
    sections = project.get("arrangement", {}).get("sections", [])
    audio_clips = project.get("arrangement", {}).get("audio_clips", [])
    improvements = meta.get("improvements", [])

    lines = [
        "---",
        f"date: {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        f"track: {meta.get('title', out_path.stem)}",
        f"bpm: {meta.get('bpm', '')}",
        f"key: {meta.get('key', '')}",
        f"flp: {out_path.name}",
        "---",
        "",
        f"# {meta.get('title', out_path.stem)} ビルドメモ & 改善点",
        "",
        "## 1. 変更点・改善ポイント",
    ]
    if improvements:
        for item in improvements:
            lines.append(f"- {item}")
    else:
        lines.append("- （JSON の `meta.improvements` に変更点を記載するとここに自動出力されます）")

    lines.extend(["", "## 2. チャンネル & Mixer FX 構成"])
    for ch in channels:
        fx_str = ", ".join(ch.get("fx", [])) or "なし"
        src = ch.get("preset") or ch.get("sample_id") or ch.get("plugin", "")
        lines.append(
            f"- **Insert {ch.get('mixer_insert', 0)}** `{ch.get('name', ch['id'])}` (`{src}`) — FX: {fx_str}"
        )

    lines.extend(["", "## 3. セクション構成"])
    for sec in sections:
        end_bar = int(sec["start_bar"]) + int(sec["length_bars"]) - 1
        lines.append(f"- **{sec['name']}**: {sec['start_bar']}〜{end_bar} 小節 ({sec['length_bars']}小節)")

    if audio_clips:
        lines.extend(["", f"## 4. トランジション / Audio Clips ({len(audio_clips)}件)"])
        for clip in audio_clips:
            lines.append(f"- Bar {clip['start_bar']}: `{clip.get('sample_id', clip.get('sample_path'))}` (Track {clip.get('playlist_track', 1)})")

    lines.extend([
        "",
        "## 5. 試聴レビュー欄（次回改善メモ）",
        "- [ ] 低域（Kick / Sub / Mid Bass の分離・音圧）:",
        "- [ ] 空間・FX（Reverb / Delay / Riser / Transition）:",
        "- [ ] 展開・メロディ（単調さ・盛り上がり）:",
        "",
    ])
    report_path.write_text("\n".join(lines), encoding="utf-8")
    return report_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Inject project JSON into a template .flp.")
    parser.add_argument("input_json", type=Path, help="Path to project JSON file.")
    parser.add_argument("--template", type=Path, required=True, help="Path to template .flp file.")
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
        help="Path to samples_manifest.json for resolving sample_id.",
    )
    parser.add_argument("--out", type=Path, help="Output .flp path (defaults to dist/<stem>.flp).")
    parser.add_argument(
        "--archive-old",
        action="store_true",
        help="Move older .flp/.wav files in output folder to a 'Reviewed' subfolder before writing.",
    )
    parser.add_argument(
        "--render",
        action="store_true",
        help="Also render .wav via FL64.exe /R /Ewav after generating the .flp.",
    )
    parser.add_argument(
        "--fl-exe",
        type=Path,
        default=Path(r"C:\Program Files\Image-Line\FL Studio 2026\FL64.exe"),
        help="Path to FL64.exe for --render.",
    )
    parser.add_argument(
        "--render-timeout",
        type=int,
        default=120,
        help="Timeout in seconds for FL64.exe --render.",
    )
    parser.add_argument(
        "--audit-log",
        type=Path,
        default=None,
        help="Optional JSONL log path for sample preflight and render status.",
    )
    args = parser.parse_args()

    project = json.loads(args.input_json.read_text(encoding="utf-8"))
    manifest = (
        json.loads(args.samples_manifest.read_text(encoding="utf-8"))
        if args.samples_manifest.is_file()
        else None
    )
    out_bytes = build_flp_from_template(
        args.template.read_bytes(), project, args.presets_dir, manifest
    )

    out_path = args.out
    if not out_path:
        dist_dir = Path(__file__).resolve().parent.parent.parent / "dist"
        dist_dir.mkdir(parents=True, exist_ok=True)
        out_path = dist_dir / f"{args.input_json.stem}.flp"
    else:
        out_path.parent.mkdir(parents=True, exist_ok=True)

    if args.archive_old:
        reviewed_dir = out_path.parent / "Reviewed"
        reviewed_dir.mkdir(parents=True, exist_ok=True)
        for ext in ("*.flp", "*.wav", "*_改善点.md"):
            for old_file in out_path.parent.glob(ext):
                if old_file.resolve() == out_path.resolve():
                    continue
                try:
                    shutil.move(str(old_file), str(reviewed_dir / old_file.name))
                    print(f"Archived: {old_file.name} -> Reviewed/")
                except PermissionError:
                    print(f"Skipped (in use): {old_file.name}")

    out_path.write_bytes(out_bytes)
    print(f"Wrote {out_path} ({len(out_bytes)} bytes)")

    report_path = write_build_report(out_path, project)
    print(f"Wrote {report_path}")

    if args.render:
        from sample_guard import safe_render_flp

        render_res = safe_render_flp(
            out_path,
            args.fl_exe,
            samples_manifest=manifest,
            replace_missing=True,
            timeout_sec=args.render_timeout,
            log_path=args.audit_log,
        )
        if render_res.get("rendered") and render_res.get("wav_path"):
            wav_path = Path(render_res["wav_path"])
            print(f"Rendered: {wav_path} ({wav_path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
