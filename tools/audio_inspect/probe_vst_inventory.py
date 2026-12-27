"""Probe local VST3 plugins in isolated subprocesses using pedalboard (metadata only)."""

from __future__ import annotations

import argparse
import datetime
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from scan_vst_inventory import scan_vst_inventory

_PROBE_SNIPPET = """
import json, sys
import numpy as np
from pedalboard import load_plugin
from mido import Message

path = sys.argv[1]
p = load_plugin(path)
is_inst = bool(getattr(p, "is_instrument", False))
is_fx = bool(getattr(p, "is_effect", False))
param_count = len(getattr(p, "parameters", {}) or {})
render_ok = False
render_rms = 0.0
try:
    sr = 44100
    if is_inst:
        msgs = [Message("note_on", note=60, velocity=100, time=0.0), Message("note_off", note=60, velocity=0, time=0.3)]
        audio = p(msgs, duration=0.5, sample_rate=sr)
        render_rms = float(np.sqrt(np.mean(np.square(audio)))) if audio.size else 0.0
        render_ok = audio.ndim == 2 and audio.shape[1] > 0
    else:
        buf = np.zeros((2, sr // 4), dtype=np.float32)
        buf[0, 0] = 0.5
        buf[1, 0] = 0.5
        audio = p(buf, sr)
        render_rms = float(np.sqrt(np.mean(np.square(audio)))) if audio.size else 0.0
        render_ok = audio.shape == buf.shape
except Exception as exc:
    print(json.dumps({"probe_status": "verified_no_render", "is_instrument": is_inst, "is_effect": is_fx, "parameter_count": param_count, "audio_render_ok": False, "error": f"{type(exc).__name__}: {exc}"}))
    sys.exit(0)

print(json.dumps({
    "probe_status": "verified",
    "is_instrument": is_inst,
    "is_effect": is_fx,
    "parameter_count": param_count,
    "audio_render_ok": render_ok,
    "render_rms": round(render_rms, 6),
    "error": "",
}))
"""


def probe_single_plugin(plugin: dict[str, str], timeout_sec: int = 35) -> dict[str, Any]:
    """Probe one plugin entry in an isolated subprocess."""
    entry: dict[str, Any] = {
        "name": plugin["name"],
        "format": plugin["format"],
        "path": plugin["path"],
    }
    if plugin["format"] != "VST3":
        entry.update({
            "probe_status": "unprobed_vst2",
            "is_instrument": None,
            "is_effect": None,
            "parameter_count": None,
            "audio_render_ok": False,
            "error": "pedalboard_vst3_only",
        })
        return entry

    try:
        proc = subprocess.run(
            [sys.executable, "-c", _PROBE_SNIPPET, plugin["path"]],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired:
        entry.update({
            "probe_status": "load_failed",
            "is_instrument": None,
            "is_effect": None,
            "parameter_count": None,
            "audio_render_ok": False,
            "error": f"timeout_after_{timeout_sec}s",
        })
        return entry

    if proc.returncode != 0 or not proc.stdout.strip():
        err_line = (proc.stderr or proc.stdout or "").strip().splitlines()
        msg = err_line[-1][:180] if err_line else f"exit_code_{proc.returncode}"
        entry.update({
            "probe_status": "load_failed",
            "is_instrument": None,
            "is_effect": None,
            "parameter_count": None,
            "audio_render_ok": False,
            "error": msg,
        })
        return entry

    try:
        res = json.loads(proc.stdout.strip().splitlines()[-1])
        entry.update(res)
    except json.JSONDecodeError as exc:
        entry.update({
            "probe_status": "load_failed",
            "is_instrument": None,
            "is_effect": None,
            "parameter_count": None,
            "audio_render_ok": False,
            "error": f"invalid_probe_json: {exc}",
        })
    return entry


def probe_inventory(roots: list[Path] | None = None, timeout_sec: int = 35) -> dict[str, Any]:
    """Scan local VST directories and probe VST3 plugins."""
    inv = scan_vst_inventory(roots)
    probed_plugins = [probe_single_plugin(p, timeout_sec=timeout_sec) for p in inv["plugins"]]
    verified = [p for p in probed_plugins if p.get("probe_status") == "verified"]
    failed = [p for p in probed_plugins if p.get("probe_status") == "load_failed"]

    return {
        "probed_at": datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).isoformat(timespec="seconds"),
        "scanned_roots": inv["scanned_roots"],
        "total": inv["total"],
        "vst3_count": inv["vst3_count"],
        "vst2_count": inv["vst2_count"],
        "verified_count": len(verified),
        "failed_count": len(failed),
        "plugins": probed_plugins,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Probe local VST3 plugins and update metadata inventory.")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parent / "vst_inventory.json",
        help="Path to write probed vst_inventory.json (gitignored)",
    )
    parser.add_argument("--timeout", type=int, default=35, help="Per-plugin probe timeout seconds")
    parser.add_argument("--compact", action="store_true", help="Print compact 1-line summary")
    args = parser.parse_args(argv)

    report = probe_inventory(timeout_sec=args.timeout)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    if args.compact:
        verified_names = [p["name"] for p in report["plugins"] if p.get("probe_status") == "verified"]
        failed_names = [p["name"] for p in report["plugins"] if p.get("probe_status") == "load_failed"]
        summary = {
            "total": report["total"],
            "verified_count": report["verified_count"],
            "failed_count": report["failed_count"],
            "verified": verified_names,
            "failed": failed_names,
            "output": str(args.output),
        }
        print(json.dumps(summary, separators=(",", ":"), ensure_ascii=False))
    else:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
