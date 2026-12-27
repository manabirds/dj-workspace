"""Check local Python libraries and external audio CLI tools (read-only)."""

from __future__ import annotations

import argparse
import importlib
import importlib.util
import json
import platform
import shutil
import sys
from typing import Any

REQUIRED_PYTHON_LIBS = ("numpy", "scipy", "soundfile", "pyloudnorm", "mido")
OPTIONAL_PYTHON_LIBS = ("librosa", "pretty_midi", "pytest")
EXTERNAL_CLIS = ("ffmpeg", "ffprobe", "sox")


def _probe_python_lib(name: str) -> dict[str, Any]:
    spec = importlib.util.find_spec(name)
    if spec is None:
        return {"available": False, "version": None}
    version = None
    try:
        mod = importlib.import_module(name)
        version = getattr(mod, "__version__", None)
    except Exception:
        version = None
    return {"available": True, "version": version}


def _probe_cli(name: str) -> dict[str, Any]:
    path = shutil.which(name)
    return {"available": path is not None, "path": path}


def check_environment() -> dict[str, Any]:
    """Inspect available Python libraries and external CLI backends."""
    py_libs: dict[str, dict[str, Any]] = {}
    for pkg in REQUIRED_PYTHON_LIBS + OPTIONAL_PYTHON_LIBS:
        py_libs[pkg] = _probe_python_lib(pkg)

    clis: dict[str, dict[str, Any]] = {cli: _probe_cli(cli) for cli in EXTERNAL_CLIS}

    missing_required = [pkg for pkg in REQUIRED_PYTHON_LIBS if not py_libs[pkg]["available"]]
    backends = {
        "lufs": "pyloudnorm" if py_libs["pyloudnorm"]["available"] else "numpy_approx",
        "wav_io": "soundfile" if py_libs["soundfile"]["available"] else "wave_riff_fallback",
        "fft_filter": "scipy" if py_libs["scipy"]["available"] else "numpy_fft",
        "midi": "mido" if py_libs["mido"]["available"] else "unavailable",
        "ffmpeg": clis["ffmpeg"]["available"],
        "ffprobe": clis["ffprobe"]["available"],
        "sox": clis["sox"]["available"],
    }

    return {
        "python": {
            "version": platform.python_version(),
            "executable": sys.executable,
            "platform": platform.platform(),
        },
        "python_libs": py_libs,
        "external_clis": clis,
        "backends": backends,
        "missing_required": missing_required,
        "ready": len(missing_required) == 0,
    }


def format_compact(report: dict[str, Any]) -> dict[str, Any]:
    """Return compact (<1 KB) environment summary for LLM consumption."""
    return {
        "py": report["python"]["version"],
        "ready": report["ready"],
        "missing": report["missing_required"],
        "backends": report["backends"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check local audio/MIDI inspection environment.")
    parser.add_argument("--compact", action="store_true", help="Output compact 1-line JSON (<1 KB)")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if required Python libs are missing")
    args = parser.parse_args(argv)

    report = check_environment()
    if args.compact:
        print(json.dumps(format_compact(report), separators=(",", ":"), ensure_ascii=False))
    else:
        print(json.dumps(report, indent=2, ensure_ascii=False))

    if args.strict and not report["ready"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
