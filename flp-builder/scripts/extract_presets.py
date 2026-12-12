"""Extract all Generator channels from a palette .flp into individual .fst files.

Workflow shortcut: Instead of clicking 'Save channel state as...' for each synth,
load 10-20 favorite synths/presets into one FL Studio project (e.g. palette.flp),
name each channel clearly, and run this script to export all .fst files at once.
"""

from __future__ import annotations

import argparse
import re
import struct
from pathlib import Path

from build_flp import (
    EID_CHANNEL_NAME,
    EID_CHAN_TYPE,
    EID_FL_VERSION,
    EID_MIXER_PARAMS,
    EID_NEW_ARRANGEMENT,
    EID_NEW_CHANNEL,
    EID_NEW_PATTERN,
    EID_PLUGIN_NAME,
    parse_flp_events,
    serialize_flp_events,
)


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", name).strip()
    return cleaned or "Preset"


def extract_channels_to_fst(flp_path: Path, out_dir: Path) -> list[Path]:
    """Split each generator channel in flp_path into standalone .fst files."""
    _, ppq, events = parse_flp_events(flp_path.read_bytes())
    out_dir.mkdir(parents=True, exist_ok=True)

    fl_ver = next((val for eid, val in events if eid == EID_FL_VERSION), b"26.1.7.5654\x00")
    fst_header = struct.pack("<4sIHHH", b"FLhd", 6, 0x30, 1, ppq)

    # Collect per-channel event slices
    blocks: list[list[tuple[int, bytes]]] = []
    current: list[tuple[int, bytes]] | None = None
    for eid, val in events:
        if eid in (EID_NEW_ARRANGEMENT, EID_NEW_PATTERN, EID_MIXER_PARAMS):
            if current is not None:
                blocks.append(current)
                current = None
            break
        if eid == EID_NEW_CHANNEL:
            if current is not None:
                blocks.append(current)
            current = []
        elif current is not None:
            current.append((eid, val))
    if current is not None:
        blocks.append(current)

    written: list[Path] = []
    for idx, block in enumerate(blocks):
        plugin_name = next(
            (v.decode("utf-16-le", errors="ignore").rstrip("\x00") for e, v in block if e == EID_PLUGIN_NAME),
            "",
        )
        ch_name = next(
            (v.decode("utf-16-le", errors="ignore").rstrip("\x00") for e, v in block if e == EID_CHANNEL_NAME),
            f"Channel_{idx}",
        )
        # Skip empty default Sampler channels without a plugin
        if not plugin_name and ch_name == "Sampler":
            continue

        fst_events: list[tuple[int, bytes]] = [(EID_FL_VERSION, fl_ver), (28, b"\x00")]
        for eid, val in block:
            if eid == EID_CHAN_TYPE:
                continue
            fst_events.append((eid, val))

        out_path = out_dir / f"{_safe_filename(ch_name)}.fst"
        out_path.write_bytes(serialize_flp_events(fst_header, fst_events))
        written.append(out_path)
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description="Batch-export channels from a .flp into .fst files.")
    parser.add_argument("palette_flp", type=Path, help="Path to a .flp containing your preset channels.")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path(__file__).resolve().parent.parent / "presets",
        help="Output folder for .fst files (defaults to flp-builder/presets).",
    )
    args = parser.parse_args()

    files = extract_channels_to_fst(args.palette_flp, args.out_dir)
    for f in files:
        print(f"Exported: {f.name}")
    print(f"Total exported: {len(files)} .fst file(s)")


if __name__ == "__main__":
    main()
