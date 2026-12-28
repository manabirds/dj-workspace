"""Blueprint-driven, motif-first arrangement generator for FLP tracks (A+C architecture)."""
from __future__ import annotations

import copy
import json
import pathlib
import random
import re
import sys
from typing import Any

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_SCRIPTS_DIR = str(_ROOT / "flp-builder" / "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from archetypes import ARRANGEMENT_ARCHETYPES, resolve_manifest_rule_keys  # noqa: E402
from build_midi import pitch_to_midi  # noqa: E402

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
BLUEPRINT_PROTOTYPE_ARCHETYPE = "piano_anthem"
BLUEPRINT_SCHEMA_PATH = pathlib.Path(__file__).resolve().parent / "blueprint_schema.json"

# Channel definitions borrow ONLY presets and mixer/FX routing from the template;
# no template patterns, notes, or arrangement clips are copied.
TEMPLATE_CHANNEL_DEFS: list[dict[str, Any]] = [
    {
        "id": "ch_lead1",
        "name": "Main Lead (Fat Saw)",
        "role": "main_lead",
        "source_type": "stock_synth",
        "plugin": "Sytrus",
        "preset": "Sytrus_Lead_FatSaw.fst",
        "mixer_insert": 1,
        "fx": ["Fruity Parametric EQ 2", "Fruity Love Philter", "Fruity Delay 3", "Fruity Reeverb 2"],
    },
    {
        "id": "ch_lead2",
        "name": "Sub Lead (Solist)",
        "role": "sub_lead",
        "source_type": "stock_synth",
        "plugin": "Sytrus",
        "preset": "Sytrus_Lead_Solist.fst",
        "mixer_insert": 2,
        "fx": ["Fruity Parametric EQ 2", "Fruity Reeverb 2"],
    },
    {
        "id": "ch_lead3",
        "name": "Lead Accent (Hypersaw)",
        "role": "lead_accent",
        "source_type": "stock_synth",
        "plugin": "Sytrus",
        "preset": "Sytrus_Lead_Hypersaw.fst",
        "mixer_insert": 3,
        "fx": ["Fruity Parametric EQ 2", "Fruity Delay 3", "Fruity Reeverb 2"],
    },
    {
        "id": "ch_pad",
        "name": "Warm Pad",
        "role": "pad",
        "source_type": "stock_synth",
        "plugin": "Sytrus",
        "preset": "Sytrus_Pad_Warmth.fst",
        "mixer_insert": 4,
        "fx": ["Fruity Parametric EQ 2", "Fruity Reeverb 2"],
    },
    {
        "id": "ch_piano",
        "name": "Break & Build Piano",
        "role": "piano_backing",
        "source_type": "stock_synth",
        "plugin": "Sytrus",
        "preset": "Sytrus_Piano_Grand.fst",
        "mixer_insert": 5,
        "fx": ["Fruity Parametric EQ 2"],
    },
    {
        "id": "ch_arp",
        "name": "Arp Backing (Trance Pluck)",
        "role": "arp",
        "source_type": "stock_synth",
        "plugin": "Sytrus",
        "preset": "Sytrus_Pluck_Trance2.fst",
        "mixer_insert": 6,
        "fx": ["Fruity Parametric EQ 2", "Fruity Love Philter"],
    },
    {
        "id": "ch_mid_bass",
        "name": "Mid Rolling Bass",
        "role": "bass",
        "source_type": "stock_synth",
        "plugin": "Sytrus",
        "preset": "Sytrus_Bass_Deep.fst",
        "mixer_insert": 7,
        "fx": ["Fruity Parametric EQ 2"],
    },
    {
        "id": "ch_sub_bass",
        "name": "Sub Bass",
        "role": "bass",
        "source_type": "stock_synth",
        "plugin": "3x Osc",
        "preset": "3xOsc_Bass.fst",
        "mixer_insert": 8,
        "fx": ["Fruity Parametric EQ 2"],
    },
    {
        "id": "ch_drums",
        "name": "TR-909 Drums",
        "role": "drums",
        "source_type": "stock_synth",
        "plugin": "FPC",
        "preset": "FPC_Kit.fst",
        "mixer_insert": 9,
        "fx": ["Fruity Parametric EQ 2", "Fruity Compressor"],
    },
    {
        "id": "ch_kick_dsp",
        "name": "DSP Kick 138 (909 Kick)",
        "role": "drums",
        "source_type": "sample",
        "plugin": "Sampler",
        "sample_path": r"C:\Program Files\Image-Line\FL Studio 2026\Data\Patches\Packs\Drums\Kicks\909 Kick.wav",
        "mixer_insert": 10,
        "fx": ["Fruity Parametric EQ 2", "Fruity Compressor"],
    },
]

MANIFEST_BLUEPRINT_RULE_KEYS = [
    "reference_tracks",
    "reference_derived_rules_v3",
    "deadline_technique",
    "arp_main_lead_method_2026_12_17",
    "harmony_rules",
    "fx_rules",
    "lead_rules",
    "trial_candidates_2026_12_24_web",
    "trial_candidates_2026_12_24_c",
]


def _midi_to_pitch(midi_num: int) -> str:
    m = max(0, min(127, int(midi_num)))
    return f"{NOTE_NAMES[m % 12]}{(m // 12) - 1}"


def _key_scale_info(target_key: str) -> tuple[int, set[int], list[int]]:
    root_name = target_key[:-1] if target_key.endswith("m") else target_key
    root_pc = NOTE_NAMES.index(root_name) if root_name in NOTE_NAMES else 9
    intervals = (0, 2, 3, 5, 7, 8, 10) if target_key.endswith("m") else (0, 2, 4, 5, 7, 9, 11)
    scale_pcs = {(root_pc + iv) % 12 for iv in intervals}
    degrees = [(root_pc + iv) % 12 for iv in intervals]
    return root_pc, scale_pcs, degrees


def _snap_midi_to_scale(midi_num: int, scale_pcs: set[int]) -> int:
    if (midi_num % 12) in scale_pcs:
        return midi_num
    for offset in (1, -1, 2, -2, 3, -3):
        cand = midi_num + offset
        if 0 <= cand <= 127 and (cand % 12) in scale_pcs:
            return cand
    return midi_num


def _clamp_register(midi_num: int, midi_min: int, midi_max: int, scale_pcs: set[int]) -> int:
    m = int(midi_num)
    while m < midi_min:
        m += 12
    while m > midi_max:
        m -= 12
    m = _snap_midi_to_scale(m, scale_pcs)
    return max(midi_min, min(midi_max, m))


def _format_chord_progression(target_key: str, degrees: list[int]) -> str:
    root_name = target_key[:-1] if target_key.endswith("m") else target_key
    root_pc = NOTE_NAMES.index(root_name) if root_name in NOTE_NAMES else 9
    is_minor = target_key.endswith("m")
    intervals = [0, 2, 3, 5, 7, 8, 10] if is_minor else [0, 2, 4, 5, 7, 9, 11]
    qualities = ["m", "dim", "", "m", "m", "", ""] if is_minor else ["", "m", "m", "", "", "m", "dim"]
    return " - ".join(
        f"{NOTE_NAMES[(root_pc + intervals[d % 7]) % 12]}{qualities[d % 7]}"
        for d in degrees
    )


def extract_manifest_rule_summaries(
    manifest_data: dict[str, Any] | None,
    archetype_id: str = BLUEPRINT_PROTOTYPE_ARCHETYPE,
) -> tuple[list[str], str]:
    """Extract verified Manifest rule keys and a compact prompt summary."""
    arch = ARRANGEMENT_ARCHETYPES.get(archetype_id, ARRANGEMENT_ARCHETYPES[BLUEPRINT_PROTOTYPE_ARCHETYPE])
    resolved = resolve_manifest_rule_keys(arch, manifest_data)
    used_keys: list[str] = list(dict.fromkeys(resolved["confirmed"] + resolved["trial"]))

    if not manifest_data:
        return used_keys, "Use standard Uplifting Trance rules (138 BPM, minor key, 4-bar motif handoff, rolling 16th arp, kick vel=127, mid bass 94-112, sub bass 114)."

    snippets: list[str] = []
    for k in MANIFEST_BLUEPRINT_RULE_KEYS:
        if k in manifest_data:
            if k not in used_keys:
                used_keys.append(k)
            val = manifest_data[k]
            if isinstance(val, dict):
                sub_keys = list(val.keys())[:5]
                snippets.append(f"- {k}: {', '.join(sub_keys)}")
            elif isinstance(val, list):
                snippets.append(f"- {k}: {len(val)} items")
            else:
                snippets.append(f"- {k}: {str(val)[:80]}")
    return used_keys, "\n".join(snippets[:8])


def build_blueprint_prompt(
    index: int,
    seed: int,
    target_key: str,
    target_bpm: int,
    archetype_id: str,
    manifest_data: dict[str, Any] | None,
    recent_motifs: list[dict[str, Any]] | None = None,
) -> tuple[str, list[str]]:
    """Build a compact Gemini prompt requesting a Blueprint JSON."""
    used_keys, manifest_summary = extract_manifest_rule_summaries(manifest_data, archetype_id)
    api_seed = (seed & 0x7FFFFFFF) or 1
    avoid_str = ""
    if recent_motifs:
        recent_pitches = [
            ",".join(str(p) for p in m.get("pitches", [])[:8])
            for m in recent_motifs[-3:]
            if isinstance(m, dict) and m.get("pitches")
        ]
        if recent_pitches:
            avoid_str = "Avoid repeating these recent motifs: " + " | ".join(recent_pitches) + "\n"

    prompt = (
        f"Design a compact Uplifting Trance Blueprint JSON for track #{index} (seed={api_seed}, archetype={archetype_id}).\n"
        f"Target BPM: {target_bpm}, Target Key: {target_key}.\n"
        f"Motif-first rule: First invent a distinctive 4-bar melodic motif (6-10 notes in {target_key} scale, MIDI 64..84, leaving beats 10..15.5 open in rest_windows for Sub Lead call-and-response). "
        f"The Break/Buildup Piano presents this motif, then the Drop Fat Saw Main Lead inherits it, and the Rolling Arp follows its topline.\n"
        f"Manifest rules to apply and cite:\n{manifest_summary}\n"
        f"{avoid_str}"
        "Return ONLY one compact JSON object with these exact keys (no markdown):\n"
        '{"schema_version":"1.0","generation_mode":"blueprint_v1",'
        f'"title":"Aurora Ascent BP-{index:02d}","bpm":{target_bpm},"key":"{target_key}",'
        f'"arrangement_archetype_id":"{archetype_id}",'
        f'"manifest_rules_used":{json.dumps(used_keys[:6])},'
        '"sections":[{"name":"Intro","kind":"intro","bars":16},{"name":"Buildup 1","kind":"buildup","bars":16},'
        '{"name":"Drop 1","kind":"drop","bars":24},{"name":"Breakdown","kind":"break","bars":24},'
        '{"name":"Buildup 2","kind":"buildup","bars":16},{"name":"Drop 2","kind":"drop","bars":24},{"name":"Outro","kind":"outro","bars":16}],'
        '"chord_progression":{"id":"custom_prog","label":"vi-IV-I-V","degrees":[5,3,0,4]},'
        '"motif":{"pitches":["A4","C5","E5","G5","F5","E5","D5","C5"],"start_beats":[0.0,1.5,3.0,4.0,5.5,7.0,8.0,9.0],'
        '"durations":[1.0,1.0,0.75,1.0,1.0,0.75,0.75,0.75],"rest_windows":[[10.0,16.0]],"contour":"arch"},'
        '"rhythm":{"mode":"offbeat_open_ride","kick_vel":127,"mid_bass_pattern":"rolling_16th","mid_bass_vel":102,"sub_bass_vel":114,"hat_density":0.85},'
        '"lead_roles":{"main_lead":{"preset":"Sytrus_Lead_FatSaw.fst","sections":["drop"],"role":"motif_handoff_lead"},'
        '"sub_lead":{"preset":"Sytrus_Lead_Solist.fst","sections":["drop"],"role":"call_response_counter"},'
        '"lead_accent":{"preset":"Sytrus_Lead_Hypersaw.fst","sections":["drop2"],"role":"peak_octave_accent"},'
        '"piano":{"preset":"Sytrus_Piano_Grand.fst","sections":["break","buildup"],"role":"motif_presentation"},'
        '"arp":{"preset":"Sytrus_Pluck_Trance2.fst","sections":["buildup","drop","break"],"role":"motif_topline_arp","cutoff_base":154}},'
        '"fx_policy":{"cutoff_curve":"smooth_build_rise","reverb_base":0.48,"reverb_break":0.70,"reverb_drop":0.44,"reverse_bars_before_drop":2,"drop_impact":true}}\n'
        "Vary section bar counts (multiples of 4, total 104-144), chord_progression degrees, motif pitches/rhythm, and rhythm mode uniquely for this seed."
    )
    return prompt, used_keys


def _strip_json_fences(raw_text: str) -> str:
    txt = raw_text.strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", txt)
        txt = re.sub(r"\s*```$", "", txt)
    return txt.strip()


def parse_and_validate_blueprint(
    raw_or_dict: str | dict[str, Any],
    manifest_data: dict[str, Any] | None = None,
    fallback_keys: list[str] | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """Parse and normalize a Blueprint JSON; return (blueprint, error_reason)."""
    try:
        bp = json.loads(_strip_json_fences(raw_or_dict)) if isinstance(raw_or_dict, str) else copy.deepcopy(raw_or_dict)
    except Exception as exc:
        return None, f"blueprint_json_parse_error: {exc}"

    if not isinstance(bp, dict):
        return None, "blueprint_not_object"

    required = ("sections", "chord_progression", "motif", "rhythm")
    for req in required:
        if req not in bp:
            return None, f"blueprint_missing_{req}"

    target_key = str(bp.get("key", "Am")).strip()
    if target_key not in ("Am", "Fm", "Dm", "Gm", "Cm", "Em"):
        target_key = "Am"
    bp["key"] = target_key
    bp["bpm"] = max(128, min(146, int(bp.get("bpm", 138))))
    bp["schema_version"] = "1.0"
    bp["generation_mode"] = "blueprint_v1"
    arch_id = str(bp.get("arrangement_archetype_id", BLUEPRINT_PROTOTYPE_ARCHETYPE)).strip()
    if arch_id not in ARRANGEMENT_ARCHETYPES:
        arch_id = BLUEPRINT_PROTOTYPE_ARCHETYPE
    bp["arrangement_archetype_id"] = arch_id

    _, scale_pcs, _ = _key_scale_info(target_key)

    # Validate & normalize sections
    raw_secs = bp.get("sections", [])
    if not isinstance(raw_secs, list) or len(raw_secs) < 5:
        return None, "blueprint_invalid_sections"
    norm_secs: list[dict[str, Any]] = []
    valid_kinds = {"intro", "buildup", "drop", "break", "outro"}
    for idx_s, s in enumerate(raw_secs):
        if not isinstance(s, dict):
            continue
        kind = str(s.get("kind", "")).lower().strip()
        if kind not in valid_kinds:
            name_l = str(s.get("name", "")).lower()
            if "intro" in name_l:
                kind = "intro"
            elif "build" in name_l:
                kind = "buildup"
            elif "drop" in name_l:
                kind = "drop"
            elif "break" in name_l:
                kind = "break"
            elif "outro" in name_l:
                kind = "outro"
            else:
                kind = "drop" if idx_s % 2 == 0 else "break"
        bars = max(4, min(40, int(round(float(s.get("bars", 16)) / 4.0) * 4)))
        name = str(s.get("name", kind.title())).strip() or kind.title()
        norm_secs.append({"name": name, "kind": kind, "bars": bars})

    if len(norm_secs) < 5 or not any(s["kind"] == "drop" for s in norm_secs):
        return None, "blueprint_missing_drop_section"
    bp["sections"] = norm_secs

    # Validate & normalize chord progression
    cp = bp.get("chord_progression", {})
    degs = cp.get("degrees", [5, 3, 0, 4])
    if not isinstance(degs, list) or len(degs) < 4:
        degs = [5, 3, 0, 4]
    degs = [int(d) % 7 for d in degs[:4]]
    bp["chord_progression"] = {
        "id": str(cp.get("id", "bp_prog")),
        "label": str(cp.get("label", _format_chord_progression(target_key, degs))),
        "degrees": degs,
    }

    # Validate & normalize motif (snap pitches to target scale, enforce call-response window)
    motif = bp.get("motif", {})
    pitches = motif.get("pitches", [])
    starts = motif.get("start_beats", [])
    durs = motif.get("durations", [])
    if not (isinstance(pitches, list) and isinstance(starts, list) and isinstance(durs, list)):
        return None, "blueprint_invalid_motif_arrays"
    n_notes = min(len(pitches), len(starts), len(durs))
    if n_notes < 4:
        return None, "blueprint_motif_too_short"

    norm_pairs: list[tuple[float, float, str]] = []
    for i in range(n_notes):
        try:
            sb = float(starts[i])
            dur = max(0.25, min(2.0, float(durs[i])))
            midi_val = _clamp_register(pitch_to_midi(str(pitches[i])), 64, 84, scale_pcs)
        except Exception:
            continue
        if 0.0 <= sb < 10.0:
            norm_pairs.append((round(sb * 4.0) / 4.0, round(dur * 4.0) / 4.0, _midi_to_pitch(midi_val)))
    if len(norm_pairs) < 4:
        return None, "blueprint_motif_no_valid_lead_notes"
    norm_pairs.sort(key=lambda x: x[0])

    # Deduplicate overlapping starts to keep Main Lead monophonic
    dedup_pairs: list[tuple[float, float, str]] = []
    for sb, dur, p_str in norm_pairs:
        if dedup_pairs and abs(sb - dedup_pairs[-1][0]) < 0.24:
            continue
        if dedup_pairs:
            prev_sb, prev_dur, prev_p = dedup_pairs[-1]
            if prev_sb + prev_dur > sb:
                dedup_pairs[-1] = (prev_sb, max(0.25, round((sb - prev_sb) * 4.0) / 4.0), prev_p)
        max_dur = max(0.25, min(dur, 10.0 - sb))
        dedup_pairs.append((sb, max_dur, p_str))

    bp["motif"] = {
        "pitches": [p for _, _, p in dedup_pairs],
        "start_beats": [sb for sb, _, _ in dedup_pairs],
        "durations": [dur for _, dur, _ in dedup_pairs],
        "rest_windows": motif.get("rest_windows") or [[10.0, 16.0]],
        "contour": str(motif.get("contour", "arch")),
    }

    # Normalize rhythm & velocities (Manifest standards)
    rhy = bp.get("rhythm", {})
    mb_pat = str(rhy.get("mid_bass_pattern", "rolling_16th"))
    if mb_pat not in ("rolling_16th", "offbeat_gallop", "syncopated_16th"):
        mb_pat = "rolling_16th"
    bp["rhythm"] = {
        "mode": str(rhy.get("mode", "offbeat_open_ride")),
        "kick_vel": 127,
        "mid_bass_pattern": mb_pat,
        "mid_bass_vel": max(94, min(112, int(rhy.get("mid_bass_vel", 102)))),
        "sub_bass_vel": max(112, min(118, int(rhy.get("sub_bass_vel", 114)))),
        "hat_density": max(0.4, min(1.0, float(rhy.get("hat_density", 0.85)))),
    }

    # Normalize lead_roles & fx_policy
    arch_def = ARRANGEMENT_ARCHETYPES[arch_id]
    lr = bp.get("lead_roles") if isinstance(bp.get("lead_roles"), dict) else {}
    arp_cfg = lr.get("arp") if isinstance(lr.get("arp"), dict) else {}
    cutoff_base = max(140, min(175, int(arp_cfg.get("cutoff_base", arch_def.get("arp_cutoff_base", 154)))))
    bp["lead_roles"] = {
        "main_lead": lr.get("main_lead") or {"preset": arch_def["main_lead_preset"], "sections": ["drop"], "role": "motif_handoff_lead"},
        "sub_lead": lr.get("sub_lead") or {"preset": "Sytrus_Lead_Solist.fst", "sections": ["drop"], "role": "call_response_counter"},
        "lead_accent": lr.get("lead_accent") or {"preset": "Sytrus_Lead_Hypersaw.fst", "sections": ["drop2"], "role": "peak_octave_accent"},
        "piano": lr.get("piano") or {"preset": "Sytrus_Piano_Grand.fst", "sections": ["break", "buildup"], "role": "motif_presentation"},
        "arp": {"preset": "Sytrus_Pluck_Trance2.fst", "sections": ["buildup", "drop", "break"], "role": "motif_topline_arp", "cutoff_base": cutoff_base},
    }

    fxp = bp.get("fx_policy") if isinstance(bp.get("fx_policy"), dict) else {}
    bp["fx_policy"] = {
        "cutoff_curve": str(fxp.get("cutoff_curve", arch_def["fx_profile"]["cutoff_curve"])),
        "reverb_base": float(fxp.get("reverb_base", arch_def["fx_profile"]["reverb_base"])),
        "reverb_break": float(fxp.get("reverb_break", arch_def["fx_profile"]["reverb_break"])),
        "reverb_drop": float(fxp.get("reverb_drop", arch_def["fx_profile"]["reverb_drop"])),
        "reverse_bars_before_drop": max(1, min(4, int(fxp.get("reverse_bars_before_drop", 2)))),
        "drop_impact": bool(fxp.get("drop_impact", True)),
    }

    used_keys = bp.get("manifest_rules_used")
    if not isinstance(used_keys, list) or not used_keys:
        used_keys, _ = extract_manifest_rule_summaries(manifest_data, arch_id)
    if fallback_keys:
        for fk in fallback_keys:
            if fk not in used_keys:
                used_keys.append(fk)
    bp["manifest_rules_used"] = [str(k) for k in used_keys]
    return bp, ""


def generate_blueprint_with_gemini(
    index: int,
    seed: int,
    manifest_data: dict[str, Any] | None = None,
    archetype_id: str = BLUEPRINT_PROTOTYPE_ARCHETYPE,
    recent_motifs: list[dict[str, Any]] | None = None,
    validate_model_fn: Any = None,
) -> tuple[dict[str, Any] | None, str, str]:
    """Call Gemini to generate a compact Blueprint JSON. Returns (blueprint, model_name, fallback_reason)."""
    import os

    api_key = (os.environ.get("GEMINI_API_KEY_DSP") or os.environ.get("GEMINI_API_KEY", "")).strip()
    if not api_key:
        return None, "", "GEMINI_API_KEY is not set"

    raw_model = os.environ.get("GEMINI_MODEL")
    if validate_model_fn is not None:
        model_name, model_err = validate_model_fn(raw_model)
        if model_err:
            print(f"[WARN] Invalid GEMINI_MODEL for track {index}: actual={raw_model!r} reason={model_err}")
            return None, "", f"invalid_gemini_model: {model_err} (actual={raw_model!r})"
    else:
        model_name = (raw_model or "gemini-3.5-flash-lite").strip()

    rng = random.Random(seed)
    target_key = rng.choice(["Am", "Fm", "Dm", "Gm"])
    target_bpm = rng.choice([138, 138, 140])
    prompt, used_keys = build_blueprint_prompt(
        index=index,
        seed=seed,
        target_key=target_key,
        target_bpm=target_bpm,
        archetype_id=archetype_id,
        manifest_data=manifest_data,
        recent_motifs=recent_motifs,
    )
    api_seed = (seed & 0x7FFFFFFF) or 1

    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        resp = client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.85,
                seed=api_seed,
                max_output_tokens=2048,
            ),
        )
        bp, err = parse_and_validate_blueprint(resp.text, manifest_data=manifest_data, fallback_keys=used_keys)
        if bp is None:
            return None, model_name, f"gemini_blueprint_invalid: {err}"
        return bp, model_name, ""
    except Exception as exc:
        return None, model_name, f"gemini_blueprint_error: {exc}"


def generate_deterministic_blueprint(
    index: int,
    seed: int,
    manifest_data: dict[str, Any] | None = None,
    archetype_id: str = BLUEPRINT_PROTOTYPE_ARCHETYPE,
) -> dict[str, Any]:
    """Synthesize a valid, seed-distinct Blueprint JSON locally (for prototype tests/audition)."""
    rng = random.Random(seed ^ 0xA51F3E7B)
    target_key = rng.choice(["Am", "Fm", "Dm", "Gm"])
    target_bpm = rng.choice([138, 138, 140])
    _, scale_pcs, degrees = _key_scale_info(target_key)
    used_keys, _ = extract_manifest_rule_summaries(manifest_data, archetype_id)

    section_templates = [
        [
            {"name": "Intro", "kind": "intro", "bars": 16},
            {"name": "Buildup 1", "kind": "buildup", "bars": 16},
            {"name": "Drop 1", "kind": "drop", "bars": 24},
            {"name": "Breakdown", "kind": "break", "bars": 24},
            {"name": "Buildup 2", "kind": "buildup", "bars": 16},
            {"name": "Drop 2", "kind": "drop", "bars": 24},
            {"name": "Outro", "kind": "outro", "bars": 16},
        ],
        [
            {"name": "Intro", "kind": "intro", "bars": 12},
            {"name": "Buildup 1", "kind": "buildup", "bars": 16},
            {"name": "Drop 1", "kind": "drop", "bars": 20},
            {"name": "Breakdown", "kind": "break", "bars": 24},
            {"name": "Buildup 2", "kind": "buildup", "bars": 12},
            {"name": "Drop 2", "kind": "drop", "bars": 24},
            {"name": "Outro", "kind": "outro", "bars": 12},
        ],
        [
            {"name": "Intro", "kind": "intro", "bars": 16},
            {"name": "Buildup 1", "kind": "buildup", "bars": 12},
            {"name": "Drop 1", "kind": "drop", "bars": 24},
            {"name": "Breakdown", "kind": "break", "bars": 20},
            {"name": "Buildup 2", "kind": "buildup", "bars": 16},
            {"name": "Drop 2", "kind": "drop", "bars": 28},
            {"name": "Outro", "kind": "outro", "bars": 16},
        ],
    ]
    sections = copy.deepcopy(section_templates[(seed + index) % len(section_templates)])

    prog_choices = [
        {"id": "emotional_vi_iii_vii_iv", "label": "vi-III-VII-IV", "degrees": [5, 2, 6, 3]},
        {"id": "classic_vi_iv_i_v", "label": "vi-IV-I-V", "degrees": [5, 3, 0, 4]},
        {"id": "euphoric_i_vii_vi_vii", "label": "i-VII-VI-VII", "degrees": [0, 6, 5, 6]},
        {"id": "driving_i_iv_vi_v", "label": "i-iv-VI-V", "degrees": [0, 3, 5, 4]},
    ]
    prog = copy.deepcopy(prog_choices[(seed // 7 + index) % len(prog_choices)])

    motif_contours = [
        ("arch", [0, 2, 4, 6, 5, 4, 2, 1], [0.0, 1.5, 3.0, 4.0, 5.5, 7.0, 8.0, 9.0], [1.0, 1.0, 0.75, 1.0, 1.0, 0.75, 0.75, 0.75]),
        ("ascending", [0, 1, 2, 4, 3, 5, 6, 7], [0.0, 1.0, 2.0, 3.5, 4.5, 6.0, 7.5, 8.5], [0.75, 0.75, 1.0, 0.75, 1.0, 1.0, 0.75, 1.0]),
        ("pendulum", [4, 2, 5, 2, 6, 4, 3, 0], [0.0, 1.25, 2.5, 4.0, 5.0, 6.5, 7.5, 8.75], [1.0, 1.0, 1.0, 0.75, 1.0, 0.75, 1.0, 0.75]),
        ("call_response", [2, 4, 5, 4, 2, 0, 1, 2], [0.0, 1.0, 2.5, 4.0, 5.25, 6.5, 8.0, 9.0], [0.75, 1.0, 1.0, 0.75, 1.0, 1.0, 0.75, 0.75]),
    ]
    contour_name, deg_seq, starts, durs = motif_contours[(seed + index * 3) % len(motif_contours)]
    base_oct = 5 if target_key in ("Am", "Gm") else 4
    pitches = []
    for d in deg_seq:
        oct_shift = d // 7
        pc = degrees[d % 7]
        midi_val = _clamp_register(12 * (base_oct + 1 + oct_shift) + pc, 64, 84, scale_pcs)
        pitches.append(_midi_to_pitch(midi_val))

    rhythm_modes = ["offbeat_open_ride", "classic_16th_drive", "sparse_anthem_groove"]
    mb_patterns = ["rolling_16th", "offbeat_gallop", "syncopated_16th"]

    raw_bp = {
        "schema_version": "1.0",
        "generation_mode": "blueprint_v1",
        "title": f"Aurora Ascent BP-{index:02d}",
        "bpm": target_bpm,
        "key": target_key,
        "arrangement_archetype_id": archetype_id,
        "manifest_rules_used": used_keys,
        "sections": sections,
        "chord_progression": prog,
        "motif": {
            "pitches": pitches,
            "start_beats": starts,
            "durations": durs,
            "rest_windows": [[10.0, 16.0]],
            "contour": contour_name,
        },
        "rhythm": {
            "mode": rhythm_modes[(seed + index) % len(rhythm_modes)],
            "kick_vel": 127,
            "mid_bass_pattern": mb_patterns[(seed + index) % len(mb_patterns)],
            "mid_bass_vel": 98 + (seed % 11),
            "sub_bass_vel": 114,
            "hat_density": 0.85,
        },
        "lead_roles": {
            "main_lead": {"preset": "Sytrus_Lead_FatSaw.fst", "sections": ["drop"], "role": "motif_handoff_lead"},
            "sub_lead": {"preset": "Sytrus_Lead_Solist.fst", "sections": ["drop"], "role": "call_response_counter"},
            "lead_accent": {"preset": "Sytrus_Lead_Hypersaw.fst", "sections": ["drop2"], "role": "peak_octave_accent"},
            "piano": {"preset": "Sytrus_Piano_Grand.fst", "sections": ["break", "buildup"], "role": "motif_presentation"},
            "arp": {"preset": "Sytrus_Pluck_Trance2.fst", "sections": ["buildup", "drop", "break"], "role": "motif_topline_arp", "cutoff_base": 150 + (seed % 15)},
        },
        "fx_policy": {
            "cutoff_curve": "smooth_build_rise",
            "reverb_base": 0.48,
            "reverb_break": 0.70,
            "reverb_drop": 0.44,
            "reverse_bars_before_drop": 2,
            "drop_impact": True,
        },
    }
    bp, err = parse_and_validate_blueprint(raw_bp, manifest_data=manifest_data, fallback_keys=used_keys)
    if bp is None:
        raise RuntimeError(f"Unexpected invalid deterministic blueprint: {err}")
    return bp


def compute_motif_similarity(motif_a: dict[str, Any] | None, motif_b: dict[str, Any] | None) -> dict[str, Any]:
    """Compute similarity (0..100%) between two motifs using pitch intervals and onset rhythm."""
    if not motif_a or not motif_b:
        return {"has_reference": False, "similarity_pct": 0.0, "interval_match_pct": 0.0, "rhythm_match_pct": 0.0}

    pa = [pitch_to_midi(str(p)) for p in motif_a.get("pitches", []) if p]
    pb = [pitch_to_midi(str(p)) for p in motif_b.get("pitches", []) if p]
    sa = [round(float(x), 2) for x in motif_a.get("start_beats", [])]
    sb = [round(float(x), 2) for x in motif_b.get("start_beats", [])]

    if len(pa) < 2 or len(pb) < 2:
        return {"has_reference": True, "similarity_pct": 0.0, "interval_match_pct": 0.0, "rhythm_match_pct": 0.0}

    iva = [pa[i + 1] - pa[i] for i in range(len(pa) - 1)]
    ivb = [pb[i + 1] - pb[i] for i in range(len(pb) - 1)]
    n_iv = max(len(iva), len(ivb))
    iv_matches = sum(1 for x, y in zip(iva, ivb) if x == y)
    interval_pct = (iv_matches / n_iv) * 100.0 if n_iv else 0.0

    set_a, set_b = set(sa), set(sb)
    union_s = len(set_a | set_b)
    rhythm_pct = (len(set_a & set_b) / union_s) * 100.0 if union_s else 0.0

    sim_pct = round(0.65 * interval_pct + 0.35 * rhythm_pct, 1)
    return {
        "has_reference": True,
        "similarity_pct": sim_pct,
        "interval_match_pct": round(interval_pct, 1),
        "rhythm_match_pct": round(rhythm_pct, 1),
    }


def _build_motif_lead_notes(
    motif: dict[str, Any],
    bars: int,
    scale_pcs: set[int],
    octave_lift_second_half: bool = False,
) -> list[dict[str, Any]]:
    pitches = motif["pitches"]
    starts = motif["start_beats"]
    durs = motif["durations"]
    notes: list[dict[str, Any]] = []
    for block_bar in range(0, bars, 4):
        block_offset = block_bar * 4.0
        lift = 12 if (octave_lift_second_half and block_bar >= bars // 2) else 0
        for i, (p_str, sb, dur) in enumerate(zip(pitches, starts, durs)):
            midi_val = _clamp_register(pitch_to_midi(p_str) + lift, 64, 84, scale_pcs)
            notes.append({
                "pitch": _midi_to_pitch(midi_val),
                "start_beat": round(block_offset + sb, 3),
                "duration_beat": dur,
                "velocity": 110 if i == 0 else 104,
            })
    return notes


def _build_sub_lead_response_notes(
    motif: dict[str, Any],
    bars: int,
    scale_pcs: set[int],
) -> list[dict[str, Any]]:
    pitches = motif["pitches"]
    rest_windows = motif.get("rest_windows") or [[10.0, 16.0]]
    w_start, w_end = float(rest_windows[0][0]), float(rest_windows[0][1])
    last_midi = pitch_to_midi(pitches[-1]) if pitches else 72
    resp_offsets = [0, 2, -1, 0]
    notes: list[dict[str, Any]] = []
    for block_bar in range(0, bars, 4):
        block_offset = block_bar * 4.0
        t = w_start + 0.5
        for k, off in enumerate(resp_offsets):
            if t + 0.75 > w_end - 0.25:
                break
            midi_val = _clamp_register(last_midi + off, 62, 81, scale_pcs)
            notes.append({
                "pitch": _midi_to_pitch(midi_val),
                "start_beat": round(block_offset + t, 3),
                "duration_beat": 0.75,
                "velocity": 92 if k == 0 else 86,
            })
            t += 1.25
    return notes


def _build_piano_from_motif(
    motif: dict[str, Any],
    bars: int,
    scale_pcs: set[int],
    degrees: list[int],
    prog_degrees: list[int],
    is_buildup: bool,
) -> list[dict[str, Any]]:
    """Present the blueprint motif on piano (Break: expressive motif + chord root; Build: octave-lifted drive)."""
    notes: list[dict[str, Any]] = []
    pitches = motif["pitches"]
    starts = motif["start_beats"]
    durs = motif["durations"]

    for bar_idx in range(bars):
        deg_idx = prog_degrees[(bar_idx // 2) % len(prog_degrees)]
        root_pc = degrees[deg_idx % len(degrees)]
        fifth_pc = degrees[(deg_idx + 4) % len(degrees)]
        bass_midi = _clamp_register(12 * 4 + root_pc, 48, 59, scale_pcs)
        fifth_midi = _clamp_register(12 * 5 + fifth_pc, 60, 71, scale_pcs)
        bar_off = bar_idx * 4.0
        notes.append({
            "pitch": _midi_to_pitch(bass_midi),
            "start_beat": bar_off,
            "duration_beat": 3.5 if not is_buildup else 1.5,
            "velocity": 82 if not is_buildup else 88,
        })
        if is_buildup:
            for beat_step in (0.0, 1.5, 3.0):
                notes.append({
                    "pitch": _midi_to_pitch(fifth_midi),
                    "start_beat": round(bar_off + beat_step, 3),
                    "duration_beat": 0.5,
                    "velocity": 84,
                })

    # Overlay the motif melody itself in Piano register so Piano -> Lead handoff is audible
    for block_bar in range(0, bars, 4):
        block_offset = block_bar * 4.0
        oct_shift = 12 if (is_buildup or block_bar >= bars // 2) else 0
        for p_str, sb, dur in zip(pitches, starts, durs):
            midi_val = _clamp_register(pitch_to_midi(p_str) + oct_shift, 60, 84, scale_pcs)
            notes.append({
                "pitch": _midi_to_pitch(midi_val),
                "start_beat": round(block_offset + sb, 3),
                "duration_beat": dur,
                "velocity": 94 if is_buildup else 88,
            })
    return notes


def _build_arp_from_motif(
    motif: dict[str, Any],
    bars: int,
    scale_pcs: set[int],
    degrees: list[int],
    prog_degrees: list[int],
    cutoff_base: int,
) -> list[dict[str, Any]]:
    """Build 16th rolling arp whose topline tracks the motif's pitch contour."""
    notes: list[dict[str, Any]] = []
    motif_midis = [pitch_to_midi(p) for p in motif["pitches"]]
    for bar_idx in range(bars):
        deg_idx = prog_degrees[(bar_idx // 2) % len(prog_degrees)]
        root_pc = degrees[deg_idx % len(degrees)]
        third_pc = degrees[(deg_idx + 2) % len(degrees)]
        fifth_pc = degrees[(deg_idx + 4) % len(degrees)]
        base_chord = [
            _clamp_register(12 * 5 + root_pc, 60, 74, scale_pcs),
            _clamp_register(12 * 5 + third_pc, 64, 78, scale_pcs),
            _clamp_register(12 * 5 + fifth_pc, 67, 81, scale_pcs),
        ]
        topline_midi = _clamp_register(motif_midis[bar_idx % len(motif_midis)], 67, 84, scale_pcs)
        arp_seq = [base_chord[0], base_chord[1], base_chord[2], topline_midi]
        bar_off = bar_idx * 4.0
        for step in range(16):
            sb = bar_off + step * 0.25
            midi_val = arp_seq[step % 4]
            cutoff_val = max(140, min(175, cutoff_base + ((step % 4) * 4) - 4))
            notes.append({
                "pitch": _midi_to_pitch(midi_val),
                "start_beat": round(sb, 3),
                "duration_beat": 0.22,
                "velocity": 96 if step % 4 == 0 else 86,
                "cutoff": cutoff_val,
            })
    return notes


def _build_pad_notes(
    bars: int,
    scale_pcs: set[int],
    degrees: list[int],
    prog_degrees: list[int],
) -> list[dict[str, Any]]:
    notes: list[dict[str, Any]] = []
    for bar_idx in range(0, bars, 2):
        deg_idx = prog_degrees[(bar_idx // 2) % len(prog_degrees)]
        c_root = 12 * 5 + degrees[deg_idx % len(degrees)]
        c_third = 12 * 5 + degrees[(deg_idx + 2) % len(degrees)]
        if c_third <= c_root:
            c_third += 12
        c_fifth = 12 * 5 + degrees[(deg_idx + 4) % len(degrees)]
        if c_fifth <= c_third:
            c_fifth += 12
        c_sev = 12 * 5 + degrees[(deg_idx + 6) % len(degrees)]
        if c_sev <= c_fifth:
            c_sev += 12
        sb = bar_idx * 4.0
        dur = min(8.0, (bars - bar_idx) * 4.0) - 0.1
        for k, m_raw in enumerate((c_root, c_third, c_fifth, c_sev)):
            midi_val = _clamp_register(m_raw, 55, 84, scale_pcs)
            notes.append({
                "pitch": _midi_to_pitch(midi_val),
                "start_beat": sb,
                "duration_beat": max(1.0, dur),
                "velocity": 76 if k == 0 else 72,
            })
    return notes


def _build_bass_notes(
    bars: int,
    scale_pcs: set[int],
    degrees: list[int],
    prog_degrees: list[int],
    rhythm: dict[str, Any],
    pedal_root: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    mid_notes: list[dict[str, Any]] = []
    sub_notes: list[dict[str, Any]] = []
    mb_pat = rhythm["mid_bass_pattern"]
    mb_vel = int(rhythm["mid_bass_vel"])
    sb_vel = int(rhythm["sub_bass_vel"])

    for bar_idx in range(bars):
        deg_idx = 0 if pedal_root else prog_degrees[(bar_idx // 2) % len(prog_degrees)]
        root_pc = degrees[deg_idx % len(degrees)]
        sub_midi = _clamp_register(12 * 3 + root_pc, 33, 45, scale_pcs)
        mid_midi = _clamp_register(12 * 4 + root_pc, 45, 57, scale_pcs)
        bar_off = bar_idx * 4.0

        # Sub bass: offbeat & sustained root foundation
        for beat in (0.5, 1.5, 2.5, 3.5):
            sub_notes.append({
                "pitch": _midi_to_pitch(sub_midi),
                "start_beat": round(bar_off + beat, 3),
                "duration_beat": 0.45,
                "velocity": sb_vel,
            })

        # Mid bass: pattern driven by blueprint rhythm
        if mb_pat == "offbeat_gallop":
            steps = [0.5, 0.75, 1.5, 1.75, 2.5, 2.75, 3.5, 3.75]
        elif mb_pat == "syncopated_16th":
            steps = [0.25, 0.75, 1.25, 1.75, 2.25, 2.75, 3.25, 3.5, 3.75]
        else:  # rolling_16th
            steps = [0.25, 0.5, 0.75, 1.25, 1.5, 1.75, 2.25, 2.5, 2.75, 3.25, 3.5, 3.75]
        for st in steps:
            mid_notes.append({
                "pitch": _midi_to_pitch(mid_midi),
                "start_beat": round(bar_off + st, 3),
                "duration_beat": 0.22,
                "velocity": mb_vel,
            })
    return mid_notes, sub_notes


def _build_drum_notes(
    bars: int,
    kind: str,
    rhythm: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    kick_notes: list[dict[str, Any]] = []
    drum_notes: list[dict[str, Any]] = []
    hat_density = float(rhythm.get("hat_density", 0.85))
    mode = str(rhythm.get("mode", "offbeat_open_ride"))

    for bar_idx in range(bars):
        bar_off = bar_idx * 4.0
        if kind in ("intro", "drop", "outro"):
            for beat in range(4):
                kick_notes.append({
                    "pitch": "C4",
                    "start_beat": bar_off + beat,
                    "duration_beat": 0.5,
                    "velocity": 127,
                })
        elif kind == "buildup":
            # Buildup tail 2-beat silence on final bar
            if bar_idx < bars - 1:
                for beat in (0.0, 2.0):
                    kick_notes.append({
                        "pitch": "C4",
                        "start_beat": bar_off + beat,
                        "duration_beat": 0.5,
                        "velocity": 127,
                    })

        if kind == "drop":
            for beat in (1.0, 3.0):
                drum_notes.append({"pitch": "D#2", "start_beat": bar_off + beat, "duration_beat": 0.25, "velocity": 106})
            for beat in range(4):
                drum_notes.append({"pitch": "G#2", "start_beat": bar_off + beat + 0.5, "duration_beat": 0.25, "velocity": 98})
                if mode != "sparse_anthem_groove" or hat_density >= 0.8:
                    drum_notes.append({"pitch": "F#2", "start_beat": bar_off + beat + 0.25, "duration_beat": 0.2, "velocity": 78})
        elif kind == "intro":
            for beat in range(4):
                drum_notes.append({"pitch": "G#2", "start_beat": bar_off + beat + 0.5, "duration_beat": 0.25, "velocity": 88})
        elif kind == "outro":
            if bar_idx < bars // 2:
                for beat in (1.0, 3.0):
                    drum_notes.append({"pitch": "D#2", "start_beat": bar_off + beat, "duration_beat": 0.25, "velocity": 92})
            for beat in range(4):
                drum_notes.append({"pitch": "G#2", "start_beat": bar_off + beat + 0.5, "duration_beat": 0.25, "velocity": 84})
        elif kind == "buildup":
            # Snare roll in buildup (never in break, and leave final 2 beats silent for drop breath)
            if bar_idx < bars - 1:
                step = 0.5 if bar_idx >= bars // 2 else 1.0
                t = 0.0
                while t < 4.0:
                    drum_notes.append({"pitch": "D2", "start_beat": bar_off + t, "duration_beat": 0.2, "velocity": 85 + min(30, bar_idx * 2)})
                    t += step
            else:
                for t in (0.0, 0.5, 1.0, 1.5):
                    drum_notes.append({"pitch": "D2", "start_beat": bar_off + t, "duration_beat": 0.2, "velocity": 110})

    return kick_notes, drum_notes


def build_project_from_blueprint(
    blueprint: dict[str, Any],
    seed: int,
    inject_fx_fn: Any = None,
) -> dict[str, Any]:
    """Construct a full FLP-ready project JSON purely from a Blueprint (no template pattern/note reuse)."""
    target_key = blueprint["key"]
    target_bpm = int(blueprint["bpm"])
    root_pc, scale_pcs, degrees = _key_scale_info(target_key)
    prog = blueprint["chord_progression"]
    prog_degrees = prog["degrees"]
    motif = blueprint["motif"]
    rhythm = blueprint["rhythm"]
    lead_roles = blueprint["lead_roles"]
    fx_policy = blueprint["fx_policy"]
    arch_id = blueprint["arrangement_archetype_id"]
    arch_def = ARRANGEMENT_ARCHETYPES.get(arch_id, ARRANGEMENT_ARCHETYPES[BLUEPRINT_PROTOTYPE_ARCHETYPE])

    channels = copy.deepcopy(TEMPLATE_CHANNEL_DEFS)
    for ch in channels:
        if ch["id"] == "ch_lead1":
            ch["preset"] = lead_roles["main_lead"].get("preset", arch_def["main_lead_preset"])

    sections_out: list[dict[str, Any]] = []
    cur_bar = 1
    for sec in blueprint["sections"]:
        bars = int(sec["bars"])
        sections_out.append({
            "name": sec["name"],
            "kind": sec["kind"],
            "start_bar": cur_bar,
            "bars": bars,
            "length_bars": bars,
        })
        cur_bar += bars
    total_bars = cur_bar - 1

    cutoff_base = int(lead_roles["arp"].get("cutoff_base", 154))
    patterns: list[dict[str, Any]] = []
    pattern_clips: list[dict[str, Any]] = []

    drop_seen = 0
    for idx_s, sec in enumerate(sections_out):
        kind = sec["kind"]
        bars = sec["bars"]
        start_bar = sec["start_bar"]
        pat_id = f"pat_bp_{idx_s + 1:02d}_{kind}"
        tracks: list[dict[str, Any]] = []

        kick_n, drum_n = _build_drum_notes(bars, kind, rhythm)
        if kick_n:
            tracks.append({"channel_id": "ch_kick_dsp", "notes": kick_n})
        if drum_n:
            tracks.append({"channel_id": "ch_drums", "notes": drum_n})

        if kind in ("intro", "drop", "outro"):
            mid_n, sub_n = _build_bass_notes(
                bars,
                scale_pcs,
                degrees,
                prog_degrees,
                rhythm,
                pedal_root=(kind in ("intro", "outro")),
            )
            tracks.append({"channel_id": "ch_mid_bass", "notes": mid_n})
            tracks.append({"channel_id": "ch_sub_bass", "notes": sub_n})

        if kind in ("break", "drop", "buildup"):
            pad_n = _build_pad_notes(bars, scale_pcs, degrees, prog_degrees)
            tracks.append({"channel_id": "ch_pad", "notes": pad_n})

        if kind in ("break", "buildup"):
            piano_n = _build_piano_from_motif(motif, bars, scale_pcs, degrees, prog_degrees, is_buildup=(kind == "buildup"))
            tracks.append({"channel_id": "ch_piano", "notes": piano_n})

        if kind in ("buildup", "drop", "break"):
            arp_n = _build_arp_from_motif(motif, bars, scale_pcs, degrees, prog_degrees, cutoff_base)
            tracks.append({"channel_id": "ch_arp", "notes": arp_n})

        if kind == "drop":
            drop_seen += 1
            main_n = _build_motif_lead_notes(motif, bars, scale_pcs, octave_lift_second_half=(drop_seen >= 2))
            sub_n = _build_sub_lead_response_notes(motif, bars, scale_pcs)
            tracks.append({"channel_id": "ch_lead1", "notes": main_n})
            tracks.append({"channel_id": "ch_lead2", "notes": sub_n})
            if drop_seen >= 2:
                # Accent peak phrase notes on Drop 2 (2-note accent pairs to avoid isolated single-hit accents)
                acc_n = [
                    {
                        "pitch": _midi_to_pitch(_clamp_register(pitch_to_midi(n["pitch"]) + 12, 72, 91, scale_pcs)),
                        "start_beat": n["start_beat"],
                        "duration_beat": min(0.5, n["duration_beat"]),
                        "velocity": 96 if (i % 4 == 0) else 90,
                    }
                    for i, n in enumerate(main_n) if (i % 4) in (0, 1)
                ]
                if acc_n:
                    tracks.append({"channel_id": "ch_lead3", "notes": acc_n})

        patterns.append({
            "id": pat_id,
            "name": f"BP {sec['name']}",
            "length_bars": bars,
            "tracks": tracks,
        })
        pattern_clips.append({
            "pattern_id": pat_id,
            "start_bar": start_bar,
            "repeat": 1,
            "track_index": 0,
        })

    plan_meta = {
        "id": f"blueprint_{arch_id}",
        "total_bars": total_bars,
        "drop_count": drop_seen,
        "sections": [{"name": s["name"], "kind": s["kind"], "bars": s["bars"]} for s in sections_out],
        "piano_sections": [s["name"] for s in sections_out if s["kind"] in ("break", "buildup")],
        "pad_sections": [s["name"] for s in sections_out if s["kind"] in ("break", "buildup", "drop")],
        "lead_sections": [s["name"] for s in sections_out if s["kind"] == "drop"],
    }

    proj: dict[str, Any] = {
        "schema_version": "1.0",
        "meta": {
            "title": blueprint["title"],
            "bpm": target_bpm,
            "time_signature": [4, 4],
            "key": target_key,
            "genre": "Uplifting Trance",
            "seed": seed,
            "generation_mode": "blueprint_v1",
            "is_blueprint_mode": True,
            "blueprint": blueprint,
            "arrangement_archetype_id": arch_id,
            "arrangement_archetype_name": arch_def["name"],
            "arrangement_archetype_reason": f"blueprint_v1 prototype (seed={seed})",
            "lead_role_profile": arch_def.get("lead_role_profile", "piano_to_supersaw_handoff"),
            "fx_profile": fx_policy,
            "manifest_rules_applied": {
                "confirmed": blueprint["manifest_rules_used"],
                "trial": arch_def.get("trial_manifest_candidates", []),
            },
            "trial_overrides_applied": [k for k, v in arch_def.get("trial_overrides", {}).items() if v],
            "arrangement_plan": plan_meta,
            "arrangement_plan_reason": "Generated directly from Gemini/Blueprint sections",
            "chord_progression_id": prog["id"],
            "chord_progression_label": prog["label"],
            "chord_progression_reason": "Generated directly from Blueprint chord_progression",
            "pad_chord_names": _format_chord_progression(target_key, prog_degrees),
            "rhythm_pattern_mode": rhythm["mode"],
            "rhythm_pattern_label": f"{rhythm['mode']} ({rhythm['mid_bass_pattern']})",
            "rhythm_pattern_reason": "Generated directly from Blueprint rhythm",
            "lead_motif_style": motif["contour"],
            "lead_motif_reason": f"Motif-first ({len(motif['pitches'])} notes: {'-'.join(motif['pitches'][:6])})",
            "main_lead_timbre": "synth",
            "main_lead_preset": lead_roles["main_lead"].get("preset", "Sytrus_Lead_FatSaw.fst"),
            "main_lead_timbre_reason": "Blueprint prototype (piano_anthem handoff to Fat Saw)",
        },
        "channels": channels,
        "patterns": patterns,
        "arrangement": {
            "sections": sections_out,
            "pattern_clips": pattern_clips,
            "audio_clips": [],
        },
        "automation_clips": [],
    }

    if inject_fx_fn is not None:
        inject_fx_fn(proj, plan_meta, fx_profile=fx_policy)

    return proj
