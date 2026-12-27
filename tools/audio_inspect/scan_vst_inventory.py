"""Read-only Windows VST2/VST3 plugin inventory scanner."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any


def default_vst_roots() -> list[Path]:
    """Return standard Windows VST2/VST3 directories (read-only)."""
    candidates = [
        Path(r"C:\Program Files\Common Files\VST3"),
        Path(r"C:\Program Files\VstPlugins"),
        Path(r"C:\Program Files\VSTPlugins"),
        Path(r"C:\Program Files\Steinberg\VstPlugins"),
        Path(r"C:\Program Files (x86)\Common Files\VST3"),
        Path(r"C:\Program Files (x86)\VstPlugins"),
        Path(r"C:\Program Files (x86)\Steinberg\VstPlugins"),
    ]
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(Path(local_app_data) / "Programs" / "Common" / "VST3")

    # Deduplicate while preserving order (case-insensitive on Windows)
    seen: set[str] = set()
    unique: list[Path] = []
    for p in candidates:
        key = str(p).lower()
        if key not in seen:
            seen.add(key)
            unique.append(p)
    return unique


def _scan_dir(root: Path, plugins: list[dict[str, str]]) -> None:
    """Walk a VST root directory without descending into .vst3 bundles."""
    try:
        entries = sorted(root.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return

    for entry in entries:
        low_name = entry.name.lower()
        if low_name.endswith(".vst3"):
            plugins.append({
                "name": entry.stem,
                "format": "VST3",
                "path": str(entry),
            })
            # Do not descend inside .vst3 bundle directories
            continue
        if entry.is_file() and low_name.endswith(".dll"):
            plugins.append({
                "name": entry.stem,
                "format": "VST2",
                "path": str(entry),
            })
        elif entry.is_dir():
            _scan_dir(entry, plugins)


def scan_vst_inventory(roots: list[Path] | None = None) -> dict[str, Any]:
    """Scan VST directories (read-only) and return lightweight plugin inventory."""
    target_roots = roots if roots is not None else default_vst_roots()
    scanned_roots: list[str] = []
    plugins: list[dict[str, str]] = []

    for root in target_roots:
        if root.is_dir():
            scanned_roots.append(str(root))
            _scan_dir(root, plugins)

    # Sort deterministically by (format, name, path)
    plugins.sort(key=lambda item: (item["format"], item["name"].lower(), item["path"].lower()))

    vst3_count = sum(1 for p in plugins if p["format"] == "VST3")
    vst2_count = sum(1 for p in plugins if p["format"] == "VST2")

    return {
        "scanned_roots": scanned_roots,
        "total": len(plugins),
        "vst3_count": vst3_count,
        "vst2_count": vst2_count,
        "plugins": plugins,
    }


def format_compact(report: dict[str, Any], max_bytes: int = 1000) -> dict[str, Any]:
    """Return compact (<1 KB) JSON summary for LLM consumption."""
    names: list[str] = []
    seen: set[str] = set()
    for p in report["plugins"]:
        tag = f"{p['name']}({p['format']})"
        if tag not in seen:
            seen.add(tag)
            names.append(tag)

    payload: dict[str, Any] = {
        "total": report["total"],
        "vst3": report["vst3_count"],
        "vst2": report["vst2_count"],
        "plugins": [],
        "truncated": False,
    }
    for name in names:
        candidate = {**payload, "plugins": [*payload["plugins"], name]}
        encoded = json.dumps(candidate, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        if len(encoded) > max_bytes:
            payload["truncated"] = True
            break
        payload["plugins"].append(name)

    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scan local VST2/VST3 plugin directories (read-only).")
    parser.add_argument(
        "--roots",
        nargs="*",
        type=Path,
        default=None,
        help="Optional custom directories to scan instead of Windows defaults",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to write full JSON inventory (e.g. vst_inventory.json)",
    )
    parser.add_argument("--json", action="store_true", help="Output full JSON to stdout")
    parser.add_argument("--compact", action="store_true", help="Output compact 1-line JSON (<1 KB) to stdout")
    args = parser.parse_args(argv)

    report = scan_vst_inventory(args.roots)

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    if args.compact:
        print(json.dumps(format_compact(report), separators=(",", ":"), ensure_ascii=False))
    elif args.json or args.output is None:
        print(json.dumps(report, indent=2, ensure_ascii=False))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
