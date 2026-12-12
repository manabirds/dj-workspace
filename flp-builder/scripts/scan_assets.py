"""Local asset & plugin manifest scanner for FL Studio project builder.

Generates text-only JSON manifests (`samples_manifest.json` and `plugins_manifest.json`)
without copying or tracking audio/DLL binaries in Git.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

AUDIO_EXTENSIONS = {".wav", ".aiff", ".aif", ".flac", ".mp3", ".ogg", ".rx2"}
PLUGIN_EXTENSIONS = {".vst3", ".dll"}

DEFAULT_VST_DIRS = [
    Path(r"C:\Program Files\Common Files\VST3"),
    Path(r"C:\Program Files\VstPlugins"),
    Path(r"C:\Program Files\Steinberg\VstPlugins"),
]


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", text).strip("_").lower()
    return slug or "item"


def scan_samples(samples_dirs: list[Path]) -> dict:
    """Scan one or more local sample directories and return a metadata manifest dict."""
    items = []
    for samples_dir in samples_dirs:
        if not samples_dir.exists():
            continue
        for path in sorted(samples_dir.rglob("*")):
            if path.is_file() and path.suffix.lower() in AUDIO_EXTENSIONS:
                rel = path.relative_to(samples_dir).as_posix()
                items.append(
                    {
                        "sample_id": _slugify(path.stem),
                        "filename": path.name,
                        "relative_path": rel,
                        "root": samples_dir.name,
                        "category": path.parent.name if path.parent != samples_dir else "root",
                        "ext": path.suffix.lower(),
                    }
                )
    return {
        "roots": [str(d) for d in samples_dirs],
        "count": len(items),
        "samples": items,
    }


def scan_plugins(vst_dirs: list[Path]) -> dict:
    """Scan local VST3/VST2 directories and return a plugin manifest dict."""
    plugins = []
    seen = set()
    for base in vst_dirs:
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            suffix = path.suffix.lower()
            if suffix not in PLUGIN_EXTENSIONS:
                continue
            # .vst3 on Windows can be a bundle directory or a file
            if suffix == ".vst3" or path.is_file():
                key = (path.stem.lower(), suffix)
                if key in seen:
                    continue
                seen.add(key)
                plugins.append(
                    {
                        "name": path.stem,
                        "format": "VST3" if suffix == ".vst3" else "VST2",
                        "relative_path": path.relative_to(base).as_posix(),
                    }
                )
    return {
        "count": len(plugins),
        "plugins": plugins,
    }


def scan_presets(presets_dirs: list[Path]) -> dict:
    """Scan local .fst channel state presets across one or more folders."""
    presets = []
    seen: set[str] = set()
    for presets_dir in presets_dirs:
        if not presets_dir.exists():
            continue
        for path in sorted(presets_dir.rglob("*.fst")):
            if path.is_file() and path.name not in seen:
                seen.add(path.name)
                presets.append(
                    {
                        "preset_id": _slugify(path.stem),
                        "filename": path.name,
                        "relative_path": path.relative_to(presets_dir).as_posix(),
                        "root": str(presets_dir),
                    }
                )
    return {
        "count": len(presets),
        "presets": presets,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate local sample, plugin & preset manifests.")
    parser.add_argument(
        "--samples-dir",
        type=Path,
        action="append",
        default=[],
        help="Root folder(s) containing audio samples (repeatable).",
    )
    parser.add_argument(
        "--vst-dir",
        type=Path,
        action="append",
        default=[],
        help="Additional VST plugin folder(s) to scan.",
    )
    parser.add_argument(
        "--presets-dir",
        type=Path,
        action="append",
        default=[],
        help="Folder(s) containing .fst channel presets (repeatable).",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path(__file__).resolve().parent.parent / "manifests",
        help="Output directory for manifest JSON files.",
    )
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)

    if args.samples_dir:
        samples_data = scan_samples(args.samples_dir)
        out_samples = args.out_dir / "samples_manifest.json"
        out_samples.write_text(json.dumps(samples_data, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Wrote {out_samples} ({samples_data['count']} samples)")

    vst_dirs = DEFAULT_VST_DIRS + args.vst_dir
    plugins_data = scan_plugins(vst_dirs)
    out_plugins = args.out_dir / "plugins_manifest.json"
    out_plugins.write_text(json.dumps(plugins_data, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {out_plugins} ({plugins_data['count']} plugins)")

    default_presets_dirs = [
        Path(__file__).resolve().parent.parent / "presets",
        Path.home() / "Documents" / "Image-Line" / "FL Studio" / "Presets" / "Channel presets",
    ]
    presets_data = scan_presets(default_presets_dirs + args.presets_dir)
    out_presets = args.out_dir / "presets_manifest.json"
    out_presets.write_text(json.dumps(presets_data, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {out_presets} ({presets_data['count']} presets)")


if __name__ == "__main__":
    main()
