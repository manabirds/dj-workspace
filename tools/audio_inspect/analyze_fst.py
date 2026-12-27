"""Generic FL Studio .fst preset binary inspector & diff CLI (read-only)."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
_FLP_SCRIPTS = _REPO_ROOT / "flp-builder" / "scripts"
if _FLP_SCRIPTS.is_dir() and str(_FLP_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_FLP_SCRIPTS))

try:
    from build_flp import parse_flp_events  # type: ignore
except ImportError:
    def parse_flp_events(data: bytes) -> tuple[bytes, int, list[tuple[int, bytes]]]:
        if data[:4] != b"FLhd" or data[14:18] != b"FLdt":
            raise ValueError("Not a valid FLhd/FLdt stream.")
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


_ASCII_RE = re.compile(rb"[\x20-\x7e]{4,}")
_UTF16_RE = re.compile(rb"(?:[\x20-\x7e]\x00){3,}")


def _extract_strings(data: bytes, limit: int = 30) -> tuple[list[str], list[str]]:
    ascii_seen: dict[str, None] = {}
    for m in _ASCII_RE.finditer(data):
        s = m.group(0).decode("ascii", errors="ignore").strip()
        if s and s not in ascii_seen:
            ascii_seen[s] = None
            if len(ascii_seen) >= limit:
                break

    utf16_seen: dict[str, None] = {}
    for m in _UTF16_RE.finditer(data):
        s = m.group(0).decode("utf-16-le", errors="ignore").strip()
        if s and s not in utf16_seen:
            utf16_seen[s] = None
            if len(utf16_seen) >= limit:
                break

    return list(ascii_seen.keys()), list(utf16_seen.keys())


def _decode_text(val: bytes) -> str:
    if not val:
        return ""
    if len(val) % 2 == 0 and len(val) >= 2 and val[1] == 0:
        return val.decode("utf-16-le", errors="ignore").rstrip("\x00")
    return val.decode("utf-8", errors="ignore").rstrip("\x00")


def analyze_fst(fst_path: Path, string_limit: int = 30) -> dict[str, Any]:
    """Inspect a .fst preset binary (read-only)."""
    raw = fst_path.read_bytes()
    md5 = hashlib.md5(raw).hexdigest()
    magic = raw[:4]
    has_flhd = magic == b"FLhd" and len(raw) >= 22 and raw[14:18] == b"FLdt"

    chunks: dict[str, Any] = {
        "has_flhd_fldt": has_flhd,
        "magic_hex": magic.hex(),
        "magic_ascii": magic.decode("ascii", errors="replace"),
    }
    meta: dict[str, Any] = {
        "fl_version": None,
        "plugin_name": None,
        "channel_name": None,
        "event_count": 0,
        "event_ids_summary": [],
    }

    if has_flhd:
        _, hd_size, fl_format, ch_count, ppq = struct.unpack("<4sIHHH", raw[:14])
        dt_size = struct.unpack("<I", raw[18:22])[0]
        chunks.update({
            "hd_size": hd_size,
            "format": fl_format,
            "channel_count": ch_count,
            "ppq": ppq,
            "dt_size": dt_size,
        })
        try:
            _, _, events = parse_flp_events(raw)
            meta["event_count"] = len(events)
            counts: dict[int, int] = {}
            for eid, val in events:
                counts[eid] = counts.get(eid, 0) + 1
                if eid == 199 and not meta["fl_version"]:
                    meta["fl_version"] = val.decode("ascii", errors="ignore").rstrip("\x00")
                elif eid == 201 and not meta["plugin_name"]:
                    meta["plugin_name"] = _decode_text(val)
                elif eid == 203 and not meta["channel_name"]:
                    meta["channel_name"] = _decode_text(val)
            meta["event_ids_summary"] = [
                {"eid": eid, "count": cnt}
                for eid, cnt in sorted(counts.items(), key=lambda x: (-x[1], x[0]))[:15]
            ]
        except Exception as exc:
            meta["parse_warning"] = str(exc)

    ascii_strings, utf16_strings = _extract_strings(raw, limit=string_limit)

    return {
        "file": fst_path.name,
        "path": str(fst_path),
        "file_size_bytes": len(raw),
        "md5": md5,
        "chunks": chunks,
        "meta": meta,
        "strings": {
            "ascii": ascii_strings,
            "utf16le": utf16_strings,
        },
    }


def diff_fst(path_a: Path, path_b: Path, max_ranges: int = 20) -> dict[str, Any]:
    """Compare two .fst files byte-by-byte."""
    raw_a = path_a.read_bytes()
    raw_b = path_b.read_bytes()
    len_a = len(raw_a)
    len_b = len(raw_b)
    max_len = max(len_a, len_b)
    min_len = min(len_a, len_b)

    same_bytes = sum(1 for i in range(min_len) if raw_a[i] == raw_b[i])
    similarity = round(same_bytes / max_len, 6) if max_len > 0 else 1.0

    ranges: list[dict[str, Any]] = []
    in_diff = False
    start = 0
    for i in range(max_len):
        byte_diff = i >= min_len or raw_a[i] != raw_b[i]
        if byte_diff and not in_diff:
            in_diff = True
            start = i
        elif not byte_diff and in_diff:
            in_diff = False
            ranges.append({
                "start": start,
                "end": i,
                "length": i - start,
                "hex_a": raw_a[start : min(i, len_a)][:16].hex(),
                "hex_b": raw_b[start : min(i, len_b)][:16].hex(),
            })
    if in_diff:
        ranges.append({
            "start": start,
            "end": max_len,
            "length": max_len - start,
            "hex_a": raw_a[start : min(max_len, len_a)][:16].hex(),
            "hex_b": raw_b[start : min(max_len, len_b)][:16].hex(),
        })

    return {
        "file_a": path_a.name,
        "file_b": path_b.name,
        "md5_a": hashlib.md5(raw_a).hexdigest(),
        "md5_b": hashlib.md5(raw_b).hexdigest(),
        "size_a": len_a,
        "size_b": len_b,
        "size_diff": len_b - len_a,
        "byte_similarity": similarity,
        "total_diff_ranges": len(ranges),
        "diff_ranges": ranges[:max_ranges],
    }


def format_markdown(report: dict[str, Any]) -> str:
    if "byte_similarity" in report:
        lines = [
            f"# FST Diff: {report['file_a']} vs {report['file_b']}",
            f"- **Size A**: `{report['size_a']}` bytes | **Size B**: `{report['size_b']}` bytes | **Delta**: `{report['size_diff']:+d}` bytes",
            f"- **Byte Similarity**: `{report['byte_similarity'] * 100:.2f}%`",
            f"- **Total Diff Ranges**: `{report['total_diff_ranges']}` (showing top {len(report['diff_ranges'])})",
            "",
            "## Diff Offset Ranges",
        ]
        for r in report["diff_ranges"]:
            lines.append(
                f"- `0x{r['start']:04X}..0x{r['end']:04X}` ({r['length']} B): A=`{r['hex_a']}` vs B=`{r['hex_b']}`"
            )
        return "\n".join(lines)

    ch = report["chunks"]
    m = report["meta"]
    lines = [
        f"# FST Analysis: {report['file']}",
        f"- **MD5**: `{report['md5']}` | Size: `{report['file_size_bytes']} bytes`",
        f"- **Magic**: `{ch['magic_ascii']}` (`0x{ch['magic_hex']}`) | Valid FLhd/FLdt: `{ch['has_flhd_fldt']}`",
    ]
    if ch["has_flhd_fldt"]:
        lines.append(
            f"- **FL Version**: `{m['fl_version'] or 'unknown'}` | Format: `{ch.get('format')}` | "
            f"PPQ: `{ch.get('ppq')}` | Events: `{m['event_count']}`"
        )
        lines.append(
            f"- **Plugin**: `{m['plugin_name'] or '(none)'}` | **Channel**: `{m['channel_name'] or '(none)'}`"
        )
    lines.append("")
    lines.append(f"## Visible Strings (ASCII: {len(report['strings']['ascii'])}, UTF-16LE: {len(report['strings']['utf16le'])})")
    if report["strings"]["utf16le"]:
        lines.append("- **UTF-16LE**: " + ", ".join(f"`{s}`" for s in report["strings"]["utf16le"][:15]))
    if report["strings"]["ascii"]:
        lines.append("- **ASCII**: " + ", ".join(f"`{s}`" for s in report["strings"]["ascii"][:15]))
    return "\n".join(lines)


def format_compact(report: dict[str, Any]) -> dict[str, Any]:
    """Return compact (<1 KB) JSON summary for LLM consumption."""
    if "byte_similarity" in report:
        return {
            "a": report["file_a"],
            "b": report["file_b"],
            "size_diff": report["size_diff"],
            "sim": report["byte_similarity"],
            "diff_ranges": report["total_diff_ranges"],
        }
    return {
        "file": report["file"],
        "size": report["file_size_bytes"],
        "flhd": report["chunks"]["has_flhd_fldt"],
        "plugin": report["meta"]["plugin_name"],
        "channel": report["meta"]["channel_name"],
        "events": report["meta"]["event_count"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect or diff FL Studio .fst preset files (read-only).")
    parser.add_argument("input_fst", type=Path, help="Path to input .fst file")
    parser.add_argument("--diff", type=Path, default=None, help="Optional second .fst file to diff against")
    parser.add_argument("--json", action="store_true", help="Output machine-readable JSON")
    parser.add_argument("--compact", action="store_true", help="Output compact 1-line JSON (<1 KB)")
    args = parser.parse_args(argv)

    if not args.input_fst.is_file():
        print(f"Error: File not found: {args.input_fst}", file=sys.stderr)
        return 1
    if args.diff is not None and not args.diff.is_file():
        print(f"Error: Diff target not found: {args.diff}", file=sys.stderr)
        return 1

    try:
        report = diff_fst(args.input_fst, args.diff) if args.diff is not None else analyze_fst(args.input_fst)
    except Exception as exc:
        print(f"Error analyzing FST: {exc}", file=sys.stderr)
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
