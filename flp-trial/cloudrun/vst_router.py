"""Dynamic VST routing with probe-verified inventory gate and FL stock fallback."""
from __future__ import annotations

import json
import os
import pathlib
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFAULT_INVENTORY_PATH = ROOT / "tools" / "audio_inspect" / "vst_inventory.json"

# Metadata-only candidate preferences per musical role.
# Commercial DLLs and factory presets are NEVER stored in Git;
# only plugin names and FL stock fallback preset names are defined here.
VST_ROLE_CANDIDATES: dict[str, list[dict[str, str]]] = {
    "main_lead": [
        {"plugin": "Odin2", "fst_stem": "Odin2_Lead"},
        {"plugin": "Surge XT", "fst_stem": "SurgeXT_Lead"},
        {"plugin": "SynthMaster2", "fst_stem": "SynthMaster2_Lead"},
    ],
    "sub_lead": [
        {"plugin": "Surge XT", "fst_stem": "SurgeXT_SubLead"},
        {"plugin": "Odin2", "fst_stem": "Odin2_SubLead"},
    ],
    "lead_accent": [
        {"plugin": "SynthMaster2", "fst_stem": "SynthMaster2_Accent"},
        {"plugin": "Odin2", "fst_stem": "Odin2_Accent"},
    ],
    "pad": [
        {"plugin": "Surge XT", "fst_stem": "SurgeXT_Pad"},
        {"plugin": "Dexed", "fst_stem": "Dexed_Pad"},
    ],
    "arp": [
        {"plugin": "Odin2", "fst_stem": "Odin2_Pluck"},
        {"plugin": "Dexed", "fst_stem": "Dexed_Pluck"},
    ],
    "fx_reverb": [
        {"plugin": "Surge XT Effects", "fst_stem": "Surge XT Effects"},
    ],
}


def _parse_csv_env(name: str) -> set[str]:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return set()
    return {item.strip().lower() for item in raw.split(",") if item.strip()}


def load_verified_vst_inventory(inventory_path: pathlib.Path | None = None) -> dict[str, Any]:
    """Load local VST inventory metadata and retain only probe-verified plugins."""
    env_path = os.environ.get("VST_INVENTORY_PATH", "").strip()
    target_path = inventory_path or (pathlib.Path(env_path) if env_path else DEFAULT_INVENTORY_PATH)

    if os.environ.get("VST_FORCE_DISABLE", "").strip() in ("1", "true", "TRUE", "yes"):
        return {
            "available": False,
            "reason": "vst_force_disabled",
            "inventory_path": str(target_path),
            "total_scanned": 0,
            "verified_count": 0,
            "verified_plugins": {},
        }

    if not target_path.is_file():
        return {
            "available": False,
            "reason": "no_vst_inventory",
            "inventory_path": str(target_path),
            "total_scanned": 0,
            "verified_count": 0,
            "verified_plugins": {},
        }

    try:
        data = json.loads(target_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "available": False,
            "reason": f"inventory_read_error: {type(exc).__name__}",
            "inventory_path": str(target_path),
            "total_scanned": 0,
            "verified_count": 0,
            "verified_plugins": {},
        }

    plugins = data.get("plugins", []) if isinstance(data, dict) else []
    allow_only = _parse_csv_env("VST_ALLOW_ONLY")
    disabled = _parse_csv_env("VST_DISABLE_PLUGINS")

    verified: dict[str, dict[str, Any]] = {}
    for item in plugins:
        if not isinstance(item, dict):
            continue
        if item.get("probe_status") != "verified":
            continue
        name = str(item.get("name", "")).strip()
        if not name:
            continue
        low = name.lower()
        if allow_only and low not in allow_only:
            continue
        if low in disabled:
            continue
        # Keep metadata only (never expose binary payloads)
        verified[low] = {
            "name": name,
            "format": item.get("format", "VST3"),
            "is_instrument": item.get("is_instrument"),
            "is_effect": item.get("is_effect"),
            "parameter_count": item.get("parameter_count"),
            "audio_render_ok": bool(item.get("audio_render_ok", False)),
        }

    return {
        "available": bool(verified),
        "reason": "ok" if verified else "no_probe_verified_vst",
        "inventory_path": str(target_path),
        "total_scanned": len(plugins),
        "verified_count": len(verified),
        "verified_plugins": verified,
    }


def _find_fst_preset(fst_stem: str, presets_dir: pathlib.Path | None, is_fx: bool = False) -> str | None:
    if presets_dir is None:
        return None
    filename = fst_stem if fst_stem.lower().endswith(".fst") else f"{fst_stem}.fst"
    search_dirs = [presets_dir / "fx", presets_dir] if is_fx else [presets_dir]
    for d in search_dirs:
        if (d / filename).is_file():
            return filename
    return None


def resolve_role_routing(
    role: str,
    stock_fallback: str,
    inventory: dict[str, Any],
    presets_dir: pathlib.Path | None = None,
    require_fst_for_flp: bool = True,
    is_fx: bool = False,
) -> dict[str, Any]:
    """Resolve one musical role to a probe-verified VST or FL stock fallback."""
    candidates = VST_ROLE_CANDIDATES.get(role, [])
    candidate_names = [c["plugin"] for c in candidates]
    verified_map: dict[str, dict[str, Any]] = inventory.get("verified_plugins", {})

    if not inventory.get("available"):
        return {
            "role": role,
            "requested_candidates": candidate_names,
            "selected_plugin": stock_fallback,
            "selected_preset": stock_fallback,
            "selected_source": "fl_stock_fallback",
            "vst_used": None,
            "fallback_used": True,
            "fallback_reason": str(inventory.get("reason", "no_vst_inventory")),
        }

    missing_fst_reasons: list[str] = []
    for cand in candidates:
        plugin_name = cand["plugin"]
        meta = verified_map.get(plugin_name.lower())
        if not meta:
            continue
        if is_fx and meta.get("is_effect") is False:
            continue
        if not is_fx and meta.get("is_instrument") is False:
            continue

        fst_name = _find_fst_preset(cand["fst_stem"], presets_dir, is_fx=is_fx)
        if require_fst_for_flp and not fst_name:
            missing_fst_reasons.append(f"no_fst_wrapper_for_{plugin_name}")
            continue

        return {
            "role": role,
            "requested_candidates": candidate_names,
            "selected_plugin": plugin_name,
            "selected_preset": fst_name or plugin_name,
            "selected_source": "verified_vst3",
            "vst_used": plugin_name,
            "parameter_count": meta.get("parameter_count"),
            "fallback_used": False,
            "fallback_reason": "",
        }

    reason = "; ".join(missing_fst_reasons) if missing_fst_reasons else "no_verified_candidate_for_role"
    return {
        "role": role,
        "requested_candidates": candidate_names,
        "selected_plugin": stock_fallback,
        "selected_preset": stock_fallback,
        "selected_source": "fl_stock_fallback",
        "vst_used": None,
        "fallback_used": True,
        "fallback_reason": reason,
    }


def resolve_batch_vst_routing(
    role_fallbacks: dict[str, str] | None = None,
    inventory_path: pathlib.Path | None = None,
    presets_dir: pathlib.Path | None = None,
    require_fst_for_flp: bool = True,
) -> dict[str, Any]:
    """Resolve VST routing for all core roles with FL stock fallback."""
    inv = load_verified_vst_inventory(inventory_path=inventory_path)
    defaults = {
        "main_lead": "Sytrus_Lead_FatSaw.fst",
        "sub_lead": "Sytrus_Lead_Solist.fst",
        "lead_accent": "Sytrus_Lead_Hypersaw.fst",
        "pad": "Sytrus_Pad_AboveClouds.fst",
        "arp": "Sytrus_Pluck_Trance2.fst",
        "fx_reverb": "Fruity Reeverb 2",
    }
    if role_fallbacks:
        defaults.update(role_fallbacks)

    roles: dict[str, dict[str, Any]] = {}
    for role, stock in defaults.items():
        roles[role] = resolve_role_routing(
            role=role,
            stock_fallback=stock,
            inventory=inv,
            presets_dir=presets_dir,
            require_fst_for_flp=require_fst_for_flp,
            is_fx=(role == "fx_reverb"),
        )

    verified_names = sorted(v["name"] for v in inv.get("verified_plugins", {}).values())
    return {
        "inventory_available": bool(inv.get("available")),
        "inventory_reason": inv.get("reason", "unknown"),
        "total_scanned": int(inv.get("total_scanned", 0)),
        "verified_count": int(inv.get("verified_count", 0)),
        "verified_plugins": verified_names,
        "roles": roles,
    }
