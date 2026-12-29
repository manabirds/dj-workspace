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
from midi_to_flp import resolve_playlist_track  # noqa: E402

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
        "mixer_volume": 0.92,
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
        "mixer_volume": 0.72,
        "drop_ducking_db": -6.0,
        "fx": ["Fruity Parametric EQ 2", "Fruity Delay 3", "Fruity Reeverb 2"],
        "spatial_fx": {
            "reverb_wet_max": 0.34,
            "reverb_wet_break": 0.32,
            "reverb_wet_buildup": 0.28,
            "delay_pingpong_pan_spread": 0.85,
            "delay_time": "3/16",
            "delay_feedback": 0.28,
            "delay_wet": 0.22,
        },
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

BATCH_DEPENDENCY_ORDER: tuple[str, ...] = (
    "pad_progression",
    "melody",
    "lead",
    "rhythm_arp",
)

ROLE_MANIFEST_RULE_KEYS: dict[str, list[str]] = {
    "pad_progression": [
        "harmony_rules",
        "harmony_breaking_rules",
        "arrangement_rules",
        "arrangement_pacing",
        "trial_candidates_2026_12_24_c",
    ],
    "melody": [
        "melody_rules",
        "reference_derived_rules_v3",
        "deadline_technique",
        "trial_candidates_2026_12_24_web",
    ],
    "lead": [
        "lead_rules",
        "lead_rules_v9",
        "lead_rules_v14",
        "lead_thickness_rules",
        "lead_clean_rule",
        "lead_direction",
    ],
    "rhythm_arp": [
        "rhythm_and_bass_rules",
        "rhythm_rules",
        "mid_bass_rules",
        "arp_main_lead_method_2026_12_17",
        "filter_rules",
        "fx_transition_rules",
        "fx_rules",
    ],
}

BATCH_OWNED_KEYS: dict[str, tuple[str, ...]] = {
    "pad_progression": ("title", "bpm", "key", "sections", "chord_progression"),
    "melody": ("motif",),
    "lead": ("lead_roles",),
    "rhythm_arp": ("rhythm", "fx_policy"),
}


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


def _format_chord_progression(
    target_key: str,
    degrees: list[int],
    seventh_positions: list[int] | None = None,
) -> str:
    root_name = target_key[:-1] if target_key.endswith("m") else target_key
    root_pc = NOTE_NAMES.index(root_name) if root_name in NOTE_NAMES else 9
    is_minor = target_key.endswith("m")
    intervals = [0, 2, 3, 5, 7, 8, 10] if is_minor else [0, 2, 4, 5, 7, 9, 11]
    triad_q = ["m", "dim", "", "m", "m", "", ""] if is_minor else ["", "m", "m", "", "", "m", "dim"]
    sev_q = ["m7", "m7b5", "maj7", "m7", "m7", "maj7", "7"] if is_minor else ["maj7", "m7", "m7", "maj7", "7", "m7", "m7b5"]
    sev_set = set(seventh_positions or [])
    if len(sev_set) >= max(1, len(degrees)):
        sev_set = {0}
    dom_deg = 6 if is_minor else 4
    dom7_used = False
    out: list[str] = []
    for idx, d in enumerate(degrees):
        d_mod = d % 7
        use_7th = (idx % 4) in sev_set
        if use_7th and d_mod == dom_deg:
            if dom7_used:
                use_7th = False
            else:
                dom7_used = True
        q = sev_q[d_mod] if use_7th else triad_q[d_mod]
        out.append(f"{NOTE_NAMES[(root_pc + intervals[d_mod]) % 12]}{q}")
    return " - ".join(out)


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


def extract_role_manifest_rules(
    role_name: str,
    manifest_data: dict[str, Any] | None,
    archetype_id: str = BLUEPRINT_PROTOTYPE_ARCHETYPE,
) -> tuple[list[str], str]:
    """Extract ONLY the Manifest rule keys relevant to a specific role batch.

    Ensures each batch receives focused rules without diluting judgment with unrelated rules.
    """
    allowed_keys = ROLE_MANIFEST_RULE_KEYS.get(role_name, [])
    if not manifest_data:
        return list(allowed_keys), f"Apply standard {role_name} Uplifting Trance rules (archetype={archetype_id})."

    used_keys: list[str] = []
    snippets: list[str] = []
    for k in allowed_keys:
        if k in manifest_data:
            used_keys.append(k)
            val = manifest_data[k]
            if isinstance(val, dict):
                sub_keys = list(val.keys())[:6]
                snippets.append(f"- {k}: {', '.join(sub_keys)}")
            elif isinstance(val, list):
                snippets.append(f"- {k}: {len(val)} items")
            else:
                snippets.append(f"- {k}: {str(val)[:100]}")

    if not used_keys:
        return list(allowed_keys), f"Apply standard {role_name} Uplifting Trance rules (archetype={archetype_id})."
    return used_keys, "\n".join(snippets)


def _compute_max_consecutive_same_pitch(pitches: list[str]) -> int:
    """Compute max consecutive identical pitch strings in a melodic sequence."""
    max_run = 0
    cur_run = 0
    prev = None
    for p in pitches:
        p_norm = str(p).strip()
        cur_run = (cur_run + 1) if p_norm == prev else 1
        prev = p_norm
        if cur_run > max_run:
            max_run = cur_run
    return max_run


def _assert_prior_keys_unchanged(
    locked_snapshot: dict[str, Any],
    bp: dict[str, Any],
) -> None:
    """Guard against a downstream batch overwriting any locked upstream batch output."""
    for key, expected_val in locked_snapshot.items():
        if bp.get(key) != expected_val:
            raise ValueError(f"Batch overwrite violation on locked key '{key}'")


def build_blueprint_prompt(
    index: int,
    seed: int,
    target_key: str,
    target_bpm: int,
    archetype_id: str,
    manifest_data: dict[str, Any] | None,
    recent_motifs: list[dict[str, Any]] | None = None,
    concept: dict[str, Any] | None = None,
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

    track_title = str((concept or {}).get("title") or f"Trance Concept BP-{index:02d}")
    concept_line = ""
    if concept:
        concept_line = (
            f"Concept: title='{track_title}', scene='{concept.get('scene', '')}', "
            f"emotion='{concept.get('emotion', '')}', method='{concept.get('reference_method', '')}'.\n"
        )

    prompt = (
        f"Design a compact Uplifting Trance Blueprint JSON for track #{index} (seed={api_seed}, archetype={archetype_id}).\n"
        f"{concept_line}"
        f"Target BPM: {target_bpm}, Target Key: {target_key}.\n"
        f"Motif-first rule: First invent a distinctive 4-bar melodic motif (6-10 notes in {target_key} scale, MIDI 64..84, leaving beats 10..15.5 open in rest_windows for Sub Lead call-and-response). "
        f"The Break/Buildup Piano presents this motif, then the Drop Fat Saw Main Lead inherits it, and the Rolling Arp follows its topline.\n"
        f"Manifest rules to apply and cite:\n{manifest_summary}\n"
        f"{avoid_str}"
        "Return ONLY one compact JSON object with these exact keys (no markdown):\n"
        '{"schema_version":"1.0","generation_mode":"blueprint_v1",'
        f'"title":{json.dumps(track_title)},"bpm":{target_bpm},"key":"{target_key}",'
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

    # Validate & normalize chord progression (avoid all-7th chords; 7th at key positions only)
    cp = bp.get("chord_progression", {})
    degs = cp.get("degrees", [5, 3, 0, 4])
    if not isinstance(degs, list) or len(degs) < 4:
        degs = [5, 3, 0, 4]
    degs = [int(d) % 7 for d in degs[:4]]
    agg_level = str(cp.get("aggression", "balanced")).strip().lower()
    if agg_level not in ("conservative", "balanced", "adventurous"):
        agg_level = "balanced"
    agg_score = float(cp.get("aggression_score", {"conservative": 0.3, "balanced": 0.55, "adventurous": 0.82}[agg_level]))
    agg_score = round(max(0.0, min(1.0, agg_score)), 2)
    raw_7th = cp.get("seventh_chord_positions", [2])
    if not isinstance(raw_7th, list):
        raw_7th = [2]
    sev_pos = sorted({int(x) % 4 for x in raw_7th if isinstance(x, (int, float))})
    if not sev_pos:
        sev_pos = [0]
    if len(sev_pos) > 2:
        sev_pos = sev_pos[:2]
    # Restrict dominant 7th (degree 6 in minor, degree 4 in major)
    is_minor_k = target_key.endswith("m")
    dom_deg = 6 if is_minor_k else 4
    filtered_sev: list[int] = []
    dom_count = 0
    for pos in sev_pos:
        if degs[pos % len(degs)] == dom_deg:
            if agg_level == "conservative" or dom_count >= 1:
                continue
            dom_count += 1
        filtered_sev.append(pos)
    if not filtered_sev:
        non_dom = [i for i, d in enumerate(degs) if d != dom_deg]
        filtered_sev = [non_dom[0]] if non_dom else [0]
    sev_pos = filtered_sev
    bp["chord_progression"] = {
        "id": str(cp.get("id", "bp_prog")),
        "label": str(cp.get("label", _format_chord_progression(target_key, degs, sev_pos))),
        "degrees": degs,
        "aggression": agg_level,
        "aggression_score": agg_score,
        "seventh_chord_positions": sev_pos,
        "voicing_style": str(cp.get("voicing_style", "open_triad_with_key_7ths")),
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

    norm_pitches = [p for _, _, p in dedup_pairs]
    max_consec = _compute_max_consecutive_same_pitch(norm_pitches)
    bp["motif"] = {
        "pitches": norm_pitches,
        "start_beats": [sb for sb, _, _ in dedup_pairs],
        "durations": [dur for _, dur, _ in dedup_pairs],
        "rest_windows": motif.get("rest_windows") or [[10.0, 16.0]],
        "contour": str(motif.get("contour", "arch")),
        "max_consecutive_same_pitch": max_consec,
    }

    # Normalize rhythm & velocities (Manifest standards)
    rhy = bp.get("rhythm", {})
    mb_pat = str(rhy.get("mid_bass_pattern", "rolling_16th"))
    if mb_pat not in ("rolling_16th", "offbeat_gallop", "syncopated_16th"):
        mb_pat = "rolling_16th"
    fill_style = str(rhy.get("fill_style", "snare_roll_build"))
    if fill_style not in ("snare_roll_build", "tom_cascade", "clap_stutter", "halfbar_snare_drop"):
        fill_style = "snare_roll_build"
    arp_pattern_name = str(rhy.get("arp_pattern_name", "rolling_sway_16th"))
    if arp_pattern_name not in ("rolling_sway_16th", "syncopated_topline_arp", "octave_bounce_sway"):
        arp_pattern_name = "rolling_sway_16th"
    raw_sec_dens = rhy.get("arp_section_density") if isinstance(rhy.get("arp_section_density"), dict) else {}
    arp_sec_dens = {
        "break": round(max(0.25, min(1.0, float(raw_sec_dens.get("break", 0.45)))), 2),
        "buildup": round(max(0.5, min(1.0, float(raw_sec_dens.get("buildup", 0.72)))), 2),
        "drop": round(max(0.75, min(1.0, float(raw_sec_dens.get("drop", 0.90)))), 2),
    }
    bp["rhythm"] = {
        "mode": str(rhy.get("mode", "offbeat_open_ride")),
        "kick_vel": 127,
        "mid_bass_pattern": mb_pat,
        "mid_bass_vel": max(94, min(112, int(rhy.get("mid_bass_vel", 102)))),
        "sub_bass_vel": max(112, min(118, int(rhy.get("sub_bass_vel", 114)))),
        "hat_density": max(0.4, min(1.0, float(rhy.get("hat_density", 0.85)))),
        "fill_style": fill_style,
        "arp_pattern_name": arp_pattern_name,
        "arp_chord_sway": bool(rhy.get("arp_chord_sway", True)),
        "arp_section_density": arp_sec_dens,
    }

    # Normalize lead_roles & fx_policy
    arch_def = ARRANGEMENT_ARCHETYPES[arch_id]
    lr = bp.get("lead_roles") if isinstance(bp.get("lead_roles"), dict) else {}
    arp_cfg = lr.get("arp") if isinstance(lr.get("arp"), dict) else {}
    cutoff_base = max(140, min(175, int(arp_cfg.get("cutoff_base", arch_def.get("arp_cutoff_base", 154)))))
    main_lead_cfg = dict(lr.get("main_lead") or {})
    main_preset = str(main_lead_cfg.get("preset") or arch_def["main_lead_preset"])
    # Drop default must be sustain synth, never Classic Pluck
    if "pluck" in main_preset.lower():
        cand_preset = arch_def["main_lead_preset"]
        main_preset = "Sytrus_Lead_FatSaw.fst" if "pluck" in cand_preset.lower() else cand_preset
    main_lead_norm = {
        "preset": main_preset,
        "sections": main_lead_cfg.get("sections") or ["drop"],
        "role": str(main_lead_cfg.get("role") or "motif_handoff_lead"),
        "register_split": False,
        "sustain_synth": True,
    }
    sub_lead_cfg = dict(lr.get("sub_lead") or {})
    sub_lead_norm = {
        "preset": str(sub_lead_cfg.get("preset") or "Sytrus_Lead_Solist.fst"),
        "sections": sub_lead_cfg.get("sections") or ["drop"],
        "role": str(sub_lead_cfg.get("role") or "call_response_counter"),
        "independent_counter": True,
    }
    accent_cfg = dict(lr.get("lead_accent") or {})
    accent_norm = {
        "preset": str(accent_cfg.get("preset") or "Sytrus_Lead_Hypersaw.fst"),
        "sections": accent_cfg.get("sections") or [],
        "role": str(accent_cfg.get("role") or "disabled_no_single_accent"),
        "enabled": bool(accent_cfg.get("enabled", False)),
        "single_hit_prohibited": True,
    }
    bp["lead_roles"] = {
        "main_lead": main_lead_norm,
        "sub_lead": sub_lead_norm,
        "lead_accent": accent_norm,
        "piano": lr.get("piano") or {"preset": "Sytrus_Piano_Grand.fst", "sections": ["break", "buildup"], "role": "motif_presentation"},
        "arp": {
            "preset": "Sytrus_Pluck_Trance2.fst",
            "sections": ["buildup", "drop", "break"],
            "role": "motif_topline_arp",
            "pattern_name": arp_pattern_name,
            "cutoff_base": cutoff_base,
            "chord_sway": bp["rhythm"]["arp_chord_sway"],
            "section_density": arp_sec_dens,
        },
    }

    fxp = bp.get("fx_policy") if isinstance(bp.get("fx_policy"), dict) else {}
    bp["fx_policy"] = {
        "cutoff_curve": str(fxp.get("cutoff_curve", arch_def["fx_profile"]["cutoff_curve"])),
        "reverb_base": min(0.40, float(fxp.get("reverb_base", arch_def["fx_profile"]["reverb_base"]))),
        "reverb_break": min(0.50, float(fxp.get("reverb_break", arch_def["fx_profile"]["reverb_break"]))),
        "reverb_drop": min(0.35, float(fxp.get("reverb_drop", arch_def["fx_profile"]["reverb_drop"]))),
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


def _deterministic_batch_pad_progression(
    index: int,
    seed: int,
    target_key: str,
    target_bpm: int,
    archetype_id: str,
    concept: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Batch 1 (local): decide sections, chord progression, aggression, and key 7th positions."""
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
        [
            {"name": "Intro", "kind": "intro", "bars": 12},
            {"name": "Buildup 1", "kind": "buildup", "bars": 12},
            {"name": "Drop 1", "kind": "drop", "bars": 20},
            {"name": "Breakdown", "kind": "break", "bars": 16},
            {"name": "Buildup 2", "kind": "buildup", "bars": 12},
            {"name": "Drop 2", "kind": "drop", "bars": 24},
            {"name": "Outro", "kind": "outro", "bars": 12},
        ],
    ]
    sections = copy.deepcopy(section_templates[(seed + (seed // 4) + index * 3) % len(section_templates)])

    prog_choices = [
        {"id": "classic_vi_iv_i_v", "label": "vi-IV-I-V", "degrees": [5, 3, 0, 4], "aggression": "conservative", "aggression_score": 0.30, "seventh_chord_positions": [1]},
        {"id": "calm_vi_iv_v_i", "label": "vi-IV-v-i", "degrees": [5, 3, 4, 0], "aggression": "conservative", "aggression_score": 0.32, "seventh_chord_positions": [0]},
        {"id": "emotional_vi_iii_vii_iv", "label": "vi-III-VII-IV", "degrees": [5, 2, 6, 3], "aggression": "balanced", "aggression_score": 0.50, "seventh_chord_positions": [0]},
        {"id": "classic_vi_iv_i_v", "label": "vi-IV-I-V", "degrees": [5, 3, 0, 4], "aggression": "conservative", "aggression_score": 0.35, "seventh_chord_positions": [1]},
        {"id": "driving_i_iv_vi_v", "label": "i-iv-VI-V", "degrees": [0, 3, 5, 4], "aggression": "balanced", "aggression_score": 0.55, "seventh_chord_positions": [2]},
        {"id": "euphoric_i_vii_vi_vii", "label": "i-VII-VI-VII", "degrees": [0, 6, 5, 6], "aggression": "adventurous", "aggression_score": 0.72, "seventh_chord_positions": [0, 2]},
    ]
    directives = (concept or {}).get("design_directives", {})
    pref_chord = directives.get("chord_progression_id")
    matched_prog = next((p for p in prog_choices if p["id"] == pref_chord), None) if pref_chord else None
    prog = copy.deepcopy(matched_prog or prog_choices[(seed // 7 + index) % len(prog_choices)])
    prog["voicing_style"] = "open_triad_with_key_7ths"
    track_title = str((concept or {}).get("title") or f"Trance Concept BP-{index:02d}")
    return {
        "title": track_title,
        "bpm": target_bpm,
        "key": target_key,
        "arrangement_archetype_id": archetype_id,
        "sections": sections,
        "chord_progression": prog,
    }


def _deterministic_batch_melody(
    index: int,
    seed: int,
    locked_bp: dict[str, Any],
    concept: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Batch 2 (local): decide piano/lead melodic motif from locked key & progression."""
    target_key = locked_bp["key"]
    _, scale_pcs, degrees = _key_scale_info(target_key)
    motif_contours = [
        ("arch", [0, 2, 4, 6, 5, 4, 2, 1], [0.0, 1.5, 3.0, 4.0, 5.5, 7.0, 8.0, 9.0], [1.0, 1.0, 0.75, 1.0, 1.0, 0.75, 0.75, 0.75]),
        ("ascending", [0, 1, 2, 4, 3, 5, 6, 7], [0.0, 1.0, 2.0, 3.5, 4.5, 6.0, 7.5, 8.5], [0.75, 0.75, 1.0, 0.75, 1.0, 1.0, 0.75, 1.0]),
        ("pendulum", [4, 2, 5, 2, 6, 4, 3, 0], [0.0, 1.25, 2.5, 4.0, 5.0, 6.5, 7.5, 8.75], [1.0, 1.0, 1.0, 0.75, 1.0, 0.75, 1.0, 0.75]),
        ("call_response", [2, 4, 5, 4, 2, 0, 1, 2], [0.0, 1.0, 2.5, 4.0, 5.25, 6.5, 8.0, 9.0], [0.75, 1.0, 1.0, 0.75, 1.0, 1.0, 0.75, 0.75]),
    ]
    directives = (concept or {}).get("design_directives", {})
    pref_motif_style = str(directives.get("lead_motif_style", ""))
    pref_contour = (
        "arch" if "arch" in pref_motif_style
        else "ascending" if "ascending" in pref_motif_style
        else "call_response" if "call_response" in pref_motif_style
        else ""
    )
    matched = next((mc for mc in motif_contours if mc[0] == pref_contour), None) if pref_contour else None
    contour_name, deg_seq, starts, durs = matched or motif_contours[(seed + index * 3) % len(motif_contours)]
    base_oct = 5 if target_key in ("Am", "Gm") else 4
    pitches = []
    for d in deg_seq:
        oct_shift = d // 7
        pc = degrees[d % 7]
        midi_val = _clamp_register(12 * (base_oct + 1 + oct_shift) + pc, 64, 84, scale_pcs)
        pitches.append(_midi_to_pitch(midi_val))
    return {
        "motif": {
            "pitches": pitches,
            "start_beats": starts,
            "durations": durs,
            "rest_windows": [[10.0, 16.0]],
            "contour": contour_name,
            "max_consecutive_same_pitch": _compute_max_consecutive_same_pitch(pitches),
        }
    }


def _deterministic_batch_lead(
    archetype_id: str,
) -> dict[str, Any]:
    """Batch 3 (local): decide main/sub lead call-and-response without register split or single accents."""
    arch_def = ARRANGEMENT_ARCHETYPES.get(archetype_id, ARRANGEMENT_ARCHETYPES[BLUEPRINT_PROTOTYPE_ARCHETYPE])
    main_preset = arch_def["main_lead_preset"]
    if "pluck" in main_preset.lower():
        main_preset = "Sytrus_Lead_FatSaw.fst"
    return {
        "lead_roles": {
            "main_lead": {
                "preset": main_preset,
                "sections": ["drop"],
                "role": "motif_handoff_lead",
                "register_split": False,
                "sustain_synth": True,
            },
            "sub_lead": {
                "preset": "Sytrus_Lead_Solist.fst",
                "sections": ["drop"],
                "role": "call_response_counter",
                "independent_counter": True,
            },
            "lead_accent": {
                "preset": "Sytrus_Lead_Hypersaw.fst",
                "sections": [],
                "role": "disabled_no_single_accent",
                "enabled": False,
                "single_hit_prohibited": True,
            },
            "piano": {
                "preset": "Sytrus_Piano_Grand.fst",
                "sections": ["break", "buildup"],
                "role": "motif_presentation",
            },
            "arp": {
                "preset": "Sytrus_Pluck_Trance2.fst",
                "sections": ["buildup", "drop", "break"],
                "role": "motif_topline_arp",
                "cutoff_base": arch_def.get("arp_cutoff_base", 154),
            },
        }
    }


def _deterministic_batch_rhythm_arp(
    index: int,
    seed: int,
    archetype_id: str,
    concept: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Batch 4 (local): decide kick, fill style, arp pattern/sway/density, and FX policy."""
    arch_def = ARRANGEMENT_ARCHETYPES.get(archetype_id, ARRANGEMENT_ARCHETYPES[BLUEPRINT_PROTOTYPE_ARCHETYPE])
    rhythm_modes = ["offbeat_open_ride", "classic_16th_drive", "syncopated_tribal_perc", "sparse_anthem_groove"]
    mb_patterns = ["rolling_16th", "offbeat_gallop", "syncopated_16th"]
    fill_styles = ["snare_roll_build", "tom_cascade", "clap_stutter", "halfbar_snare_drop"]
    arp_styles = ["rolling_sway_16th", "syncopated_topline_arp", "octave_bounce_sway"]
    directives = (concept or {}).get("design_directives", {})
    pref_rhythm = directives.get("rhythm_pattern_mode")
    chosen_rhythm_mode = pref_rhythm if pref_rhythm in rhythm_modes else rhythm_modes[(seed + index) % len(rhythm_modes)]
    chosen_arp_style = arp_styles[(seed + index) % len(arp_styles)]
    cutoff_offset = int(directives.get("arp_cutoff_offset", 0))
    arp_cutoff = max(140, min(175, 150 + (seed % 15) + cutoff_offset))
    return {
        "rhythm": {
            "mode": chosen_rhythm_mode,
            "kick_vel": 127,
            "mid_bass_pattern": mb_patterns[(seed + index) % len(mb_patterns)],
            "mid_bass_vel": 98 + (seed % 11),
            "sub_bass_vel": 114,
            "hat_density": 0.85,
            "fill_style": fill_styles[(seed + index) % len(fill_styles)],
            "arp_pattern_name": chosen_arp_style,
            "arp_chord_sway": True,
            "arp_section_density": {"break": 0.45, "buildup": 0.72, "drop": 0.90},
        },
        "arp_cutoff_base": arp_cutoff,
        "fx_policy": {
            "cutoff_curve": arch_def["fx_profile"]["cutoff_curve"],
            "reverb_base": arch_def["fx_profile"]["reverb_base"],
            "reverb_break": arch_def["fx_profile"]["reverb_break"],
            "reverb_drop": arch_def["fx_profile"]["reverb_drop"],
            "reverse_bars_before_drop": 2,
            "drop_impact": True,
        },
    }


def _build_role_batch_prompt(
    role_name: str,
    index: int,
    seed: int,
    locked_bp: dict[str, Any],
    archetype_id: str,
    manifest_data: dict[str, Any] | None,
    recent_motifs: list[dict[str, Any]] | None = None,
    concept: dict[str, Any] | None = None,
) -> tuple[str, list[str]]:
    """Build a focused Gemini prompt for a single role batch with role-filtered Manifest rules."""
    role_keys, role_summary = extract_role_manifest_rules(role_name, manifest_data, archetype_id)
    api_seed = (seed & 0x7FFFFFFF) or 1
    concept_ctx = ""
    if concept:
        concept_ctx = (
            f"Track Concept: '{concept.get('title', '')}' | Scene: {concept.get('scene', '')} | "
            f"Emotion: {concept.get('emotion', '')} | Method: {concept.get('reference_method', '')}.\n"
        )

    if role_name == "pad_progression":
        prompt = (
            f"[Batch 1/4: pad_progression] Track #{index}, seed={api_seed}, archetype={archetype_id}.\n"
            f"{concept_ctx}"
            f"Target BPM={locked_bp['bpm']}, Key={locked_bp['key']}.\n"
            "Decide ONLY arrangement sections and chord_progression + pad voicing.\n"
            "Rules: Avoid making ALL chords 7th; use 7th only at 1-2 key positions (seventh_chord_positions). "
            "Include progression aggression ('conservative'|'balanced'|'adventurous') and aggression_score (0..1).\n"
            f"Role Manifest Rules:\n{role_summary}\n"
            "Return ONLY JSON: {\"sections\":[...],\"chord_progression\":{\"id\":\"...\",\"label\":\"...\",\"degrees\":[5,3,0,4],\"aggression\":\"balanced\",\"aggression_score\":0.55,\"seventh_chord_positions\":[2],\"voicing_style\":\"open_triad_with_key_7ths\"}}"
        )
    elif role_name == "melody":
        avoid_str = ""
        if recent_motifs:
            recent_p = [",".join(str(p) for p in m.get("pitches", [])[:8]) for m in recent_motifs[-3:] if isinstance(m, dict)]
            if recent_p:
                avoid_str = "Avoid repeating recent motifs: " + " | ".join(recent_p) + "\n"
        prompt = (
            f"[Batch 2/4: melody] Track #{index}, Key={locked_bp['key']}, Progression={locked_bp['chord_progression']['label']}.\n"
            "Decide ONLY the 4-bar melodic motif for piano/lead.\n"
            "Rules: Do NOT repeat a single pitch tracing chords; use pitch movement, rest_windows ([10.0,16.0]), and varied rhythm. "
            "Include max_consecutive_same_pitch (<=2).\n"
            f"{avoid_str}"
            f"Role Manifest Rules:\n{role_summary}\n"
            "Return ONLY JSON: {\"motif\":{\"pitches\":[...],\"start_beats\":[...],\"durations\":[...],\"rest_windows\":[[10.0,16.0]],\"contour\":\"arch\",\"max_consecutive_same_pitch\":1}}"
        )
    elif role_name == "lead":
        prompt = (
            f"[Batch 3/4: lead] Track #{index}, Key={locked_bp['key']}, Motif={locked_bp['motif']['pitches']}.\n"
            "Decide ONLY lead_roles (main_lead, sub_lead, lead_accent).\n"
            "Rules: Main lead plays full phrase on 1 channel (register_split=false, sustain synth default like Sytrus_Lead_FatSaw.fst, NEVER Classic Pluck). "
            "Sub lead is an independent counter/response in rest_windows. Single-hit accents are prohibited (lead_accent.enabled=false).\n"
            f"Role Manifest Rules:\n{role_summary}\n"
            "Return ONLY JSON: {\"lead_roles\":{\"main_lead\":{\"preset\":\"Sytrus_Lead_FatSaw.fst\",\"sections\":[\"drop\"],\"role\":\"motif_handoff_lead\",\"register_split\":false,\"sustain_synth\":true},\"sub_lead\":{\"preset\":\"Sytrus_Lead_Solist.fst\",\"sections\":[\"drop\"],\"role\":\"call_response_counter\",\"independent_counter\":true},\"lead_accent\":{\"preset\":\"Sytrus_Lead_Hypersaw.fst\",\"sections\":[],\"role\":\"disabled_no_single_accent\",\"enabled\":false,\"single_hit_prohibited\":true}}}"
        )
    else:  # rhythm_arp
        prompt = (
            f"[Batch 4/4: rhythm_arp] Track #{index}, Sections={len(locked_bp['sections'])}, Motif={locked_bp['motif']['contour']}.\n"
            "Decide ONLY rhythm, fill_style, arp chord sway/section density, and fx_policy.\n"
            "Rules: kick_vel=127, mid_bass_vel in 94..112, sub_bass_vel in 112..118. "
            "Select fill_style from ['snare_roll_build','tom_cascade','clap_stutter','halfbar_snare_drop']. "
            "Enable arp_chord_sway=true on milestone beats and vary arp_section_density across break/buildup/drop.\n"
            f"Role Manifest Rules:\n{role_summary}\n"
            "Return ONLY JSON: {\"rhythm\":{\"mode\":\"offbeat_open_ride\",\"kick_vel\":127,\"mid_bass_pattern\":\"rolling_16th\",\"mid_bass_vel\":102,\"sub_bass_vel\":114,\"hat_density\":0.85,\"fill_style\":\"tom_cascade\",\"arp_chord_sway\":true,\"arp_section_density\":{\"break\":0.5,\"buildup\":0.75,\"drop\":1.0}},\"arp_cutoff_base\":154,\"fx_policy\":{\"cutoff_curve\":\"smooth_build_rise\",\"reverb_base\":0.48,\"reverb_break\":0.70,\"reverb_drop\":0.44,\"reverse_bars_before_drop\":2,\"drop_impact\":true}}"
        )
    return prompt, role_keys


def _call_gemini_json(
    model_name: str,
    api_key: str,
    prompt: str,
    api_seed: int,
) -> str:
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
            max_output_tokens=1536,
        ),
    )
    return resp.text


def generate_blueprint_role_batches(
    index: int,
    seed: int,
    manifest_data: dict[str, Any] | None = None,
    archetype_id: str = BLUEPRINT_PROTOTYPE_ARCHETYPE,
    recent_motifs: list[dict[str, Any]] | None = None,
    validate_model_fn: Any = None,
    allow_gemini: bool = True,
    gemini_call_fn: Any = None,
    max_retries_per_batch: int = 1,
    concept: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], str, dict[str, Any]]:
    """Execute the 4-stage role-based batch pipeline with isolated per-batch fallback.

    Returns (blueprint, model_name, batch_meta).
    """
    import os

    rng = random.Random(seed ^ 0xA51F3E7B)
    directives = (concept or {}).get("design_directives", {})
    pref_keys = directives.get("preferred_keys")
    target_key = rng.choice(pref_keys) if pref_keys else rng.choice(["Am", "Fm", "Dm", "Gm"])
    target_bpm = int(directives["preferred_bpm"]) if directives.get("preferred_bpm") else rng.choice([138, 138, 140])

    api_key = ""
    model_name = "local_role_batch"
    if allow_gemini:
        api_key = (os.environ.get("GEMINI_API_KEY_DSP") or os.environ.get("GEMINI_API_KEY", "")).strip()
        if api_key or gemini_call_fn is not None:
            raw_model = os.environ.get("GEMINI_MODEL")
            if validate_model_fn is not None:
                m_name, m_err = validate_model_fn(raw_model)
                model_name = "" if m_err else m_name
            else:
                model_name = (raw_model or "gemini-3.5-flash-lite").strip()

    call_fn = gemini_call_fn or _call_gemini_json
    can_call_gemini = allow_gemini and bool(model_name) and (bool(api_key) or gemini_call_fn is not None)

    track_title = str((concept or {}).get("title") or f"Trance Concept BP-{index:02d}")
    accumulated: dict[str, Any] = {
        "schema_version": "1.0",
        "generation_mode": "blueprint_v1",
        "title": track_title,
        "bpm": target_bpm,
        "key": target_key,
        "arrangement_archetype_id": archetype_id,
    }
    locked_snapshot: dict[str, Any] = {}
    batch_records: dict[str, Any] = {}
    all_used_keys: list[str] = []
    batch_fallbacks: list[dict[str, str]] = []

    for batch_idx, role_name in enumerate(BATCH_DEPENDENCY_ORDER):
        prompt, role_keys = _build_role_batch_prompt(
            role_name=role_name,
            index=index,
            seed=seed + batch_idx * 17,
            locked_bp=accumulated,
            archetype_id=archetype_id,
            manifest_data=manifest_data,
            recent_motifs=recent_motifs,
            concept=concept,
        )
        for rk in role_keys:
            if rk not in all_used_keys:
                all_used_keys.append(rk)

        batch_data: dict[str, Any] | None = None
        fallback_used = False
        fallback_reason = ""
        retries_used = 0

        if can_call_gemini:
            for attempt in range(max_retries_per_batch + 1):
                try:
                    raw_txt = call_fn(model_name, api_key, prompt, ((seed + batch_idx) & 0x7FFFFFFF) or 1)
                    parsed = json.loads(_strip_json_fences(raw_txt))
                    if not isinstance(parsed, dict):
                        raise ValueError(f"{role_name}_not_dict")
                    # Validate required batch keys & basic structure per batch so bad Gemini output triggers per-batch retry/fallback
                    if role_name == "pad_progression":
                        if "sections" not in parsed or "chord_progression" not in parsed:
                            raise ValueError("pad_progression_missing_keys")
                        raw_secs = parsed.get("sections")
                        if not isinstance(raw_secs, list) or len(raw_secs) < 5 or not all(isinstance(s, dict) for s in raw_secs):
                            raise ValueError("pad_progression_invalid_sections")
                        if not isinstance(parsed.get("chord_progression"), dict):
                            raise ValueError("pad_progression_invalid_chord_progression")
                    if role_name == "melody":
                        if not isinstance(parsed.get("motif"), dict) or not parsed["motif"].get("pitches"):
                            raise ValueError("melody_missing_motif")
                    if role_name == "lead" and not isinstance(parsed.get("lead_roles"), dict):
                        raise ValueError("lead_missing_lead_roles")
                    if role_name == "rhythm_arp" and not isinstance(parsed.get("rhythm"), dict):
                        raise ValueError("rhythm_arp_missing_rhythm")
                    batch_data = parsed
                    break
                except Exception as exc:
                    fallback_reason = f"{role_name}_gemini_error: {exc}"
                    if attempt < max_retries_per_batch:
                        retries_used += 1
                    else:
                        fallback_used = True
        else:
            fallback_used = allow_gemini
            fallback_reason = "gemini_unavailable_for_batch" if allow_gemini else ""

        if batch_data is None:
            if role_name == "pad_progression":
                batch_data = _deterministic_batch_pad_progression(
                    index, seed, target_key, target_bpm, archetype_id, concept=concept
                )
            elif role_name == "melody":
                batch_data = _deterministic_batch_melody(index, seed, accumulated, concept=concept)
            elif role_name == "lead":
                batch_data = _deterministic_batch_lead(archetype_id)
            else:
                batch_data = _deterministic_batch_rhythm_arp(index, seed, archetype_id, concept=concept)
            if fallback_used and fallback_reason:
                batch_fallbacks.append({"batch": role_name, "reason": fallback_reason})

        # Merge ONLY this batch's owned keys; never overwrite prior locked batches
        _assert_prior_keys_unchanged(locked_snapshot, accumulated)
        if role_name == "pad_progression":
            accumulated["sections"] = copy.deepcopy(batch_data["sections"])
            accumulated["chord_progression"] = copy.deepcopy(batch_data["chord_progression"])
            for k in ("title", "bpm", "key", "arrangement_archetype_id"):
                if k in batch_data and k not in locked_snapshot:
                    accumulated[k] = batch_data[k]
            locked_snapshot["sections"] = copy.deepcopy(accumulated["sections"])
            locked_snapshot["chord_progression"] = copy.deepcopy(accumulated["chord_progression"])
            locked_snapshot["key"] = accumulated["key"]
            locked_snapshot["bpm"] = accumulated["bpm"]
        elif role_name == "melody":
            accumulated["motif"] = copy.deepcopy(batch_data["motif"])
            locked_snapshot["motif"] = copy.deepcopy(accumulated["motif"])
        elif role_name == "lead":
            lr_in = copy.deepcopy(batch_data["lead_roles"])
            det_lr = _deterministic_batch_lead(archetype_id)["lead_roles"]
            for lr_k in ("main_lead", "sub_lead", "lead_accent", "piano", "arp"):
                if lr_k not in lr_in:
                    lr_in[lr_k] = det_lr[lr_k]
            accumulated["lead_roles"] = lr_in
            locked_snapshot["lead_roles"] = copy.deepcopy(accumulated["lead_roles"])
        else:  # rhythm_arp
            accumulated["rhythm"] = copy.deepcopy(batch_data["rhythm"])
            if "arp_cutoff_base" in batch_data:
                accumulated["lead_roles"]["arp"]["cutoff_base"] = batch_data["arp_cutoff_base"]
            accumulated["fx_policy"] = copy.deepcopy(
                batch_data.get("fx_policy") or _deterministic_batch_rhythm_arp(index, seed, archetype_id)["fx_policy"]
            )

        batch_records[role_name] = {
            "order": batch_idx + 1,
            "depends_on": list(BATCH_DEPENDENCY_ORDER[:batch_idx]),
            "manifest_rules_used": role_keys,
            "fallback_used": fallback_used,
            "fallback_reason": fallback_reason or "none",
            "retries": retries_used,
            "owned_keys": list(BATCH_OWNED_KEYS[role_name]),
        }

    accumulated["manifest_rules_used"] = all_used_keys
    bp, err = parse_and_validate_blueprint(accumulated, manifest_data=manifest_data, fallback_keys=all_used_keys)
    if bp is None:
        raise RuntimeError(f"Role-batch blueprint assembly invalid: {err}")

    # Attach concise summaries for each batch after normalization
    cp = bp["chord_progression"]
    mt = bp["motif"]
    lr = bp["lead_roles"]
    rh = bp["rhythm"]
    batch_records["pad_progression"]["summary"] = (
        f"prog={cp['label']} (aggression={cp['aggression']}/{cp['aggression_score']}, 7th_pos={cp['seventh_chord_positions']})"
    )
    batch_records["melody"]["summary"] = (
        f"contour={mt['contour']}, notes={len(mt['pitches'])}, max_consec_pitch={mt['max_consecutive_same_pitch']}"
    )
    batch_records["lead"]["summary"] = (
        f"main={lr['main_lead']['preset']}(split={lr['main_lead']['register_split']}), "
        f"sub={lr['sub_lead']['preset']}(counter={lr['sub_lead']['independent_counter']}), "
        f"accent_enabled={lr['lead_accent']['enabled']}"
    )
    batch_records["rhythm_arp"]["summary"] = (
        f"mode={rh['mode']}, mb={rh['mid_bass_pattern']}, fill={rh['fill_style']}, "
        f"arp_sway={rh['arp_chord_sway']}, arp_density={rh['arp_section_density']}"
    )

    bp["role_batches"] = {
        "dependency_order": list(BATCH_DEPENDENCY_ORDER),
        "batches": batch_records,
        "batch_fallbacks": batch_fallbacks,
    }
    return bp, model_name, {
        "batch_fallbacks": batch_fallbacks,
        "role_batches": bp["role_batches"],
    }


def generate_blueprint_with_gemini(
    index: int,
    seed: int,
    manifest_data: dict[str, Any] | None = None,
    archetype_id: str = BLUEPRINT_PROTOTYPE_ARCHETYPE,
    recent_motifs: list[dict[str, Any]] | None = None,
    validate_model_fn: Any = None,
    concept: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str, str]:
    """Call Gemini via 4-stage role-based batches. Returns (blueprint, model_name, fallback_reason)."""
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

    bp, used_model, batch_meta = generate_blueprint_role_batches(
        index=index,
        seed=seed,
        manifest_data=manifest_data,
        archetype_id=archetype_id,
        recent_motifs=recent_motifs,
        validate_model_fn=validate_model_fn,
        allow_gemini=True,
        concept=concept,
    )
    fbs = batch_meta.get("batch_fallbacks", [])
    if len(fbs) == len(BATCH_DEPENDENCY_ORDER):
        # All 4 batches failed Gemini -> treat as Gemini unavailable so caller can handle non-blueprint fallback
        return None, used_model, "; ".join(f"{f['batch']}:{f['reason']}" for f in fbs)
    fb_summary = "; ".join(f"{f['batch']}:{f['reason']}" for f in fbs) if fbs else ""
    return bp, used_model, fb_summary


def generate_deterministic_blueprint(
    index: int,
    seed: int,
    manifest_data: dict[str, Any] | None = None,
    archetype_id: str = BLUEPRINT_PROTOTYPE_ARCHETYPE,
    concept: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Synthesize a valid, seed-distinct Blueprint JSON locally via the 4-stage role-batch pipeline."""
    bp, _, _ = generate_blueprint_role_batches(
        index=index,
        seed=seed,
        manifest_data=manifest_data,
        archetype_id=archetype_id,
        allow_gemini=False,
        concept=concept,
    )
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
            midi_val = _clamp_register(pitch_to_midi(p_str) + lift, 60, 86, scale_pcs)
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
            midi_val = _clamp_register(last_midi + off, 60, 82, scale_pcs)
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
    """Present the blueprint motif on piano as an expressive riff/melody without mechanical single-note repeats."""
    notes: list[dict[str, Any]] = []
    pitches = motif["pitches"]
    starts = motif["start_beats"]
    durs = motif["durations"]

    for bar_idx in range(bars):
        # Leave final 2 beats of buildup silent for clean drop breath
        if is_buildup and bar_idx == bars - 1:
            continue
        deg_idx = prog_degrees[(bar_idx // 2) % len(prog_degrees)]
        root_pc = degrees[deg_idx % len(degrees)]
        third_pc = degrees[(deg_idx + 2) % len(degrees)]
        fifth_pc = degrees[(deg_idx + 4) % len(degrees)]
        ninth_pc = degrees[(deg_idx + 1) % len(degrees)]
        bass_midi = _clamp_register(12 * 4 + root_pc, 48, 59, scale_pcs)
        third_midi = _clamp_register(12 * 5 + third_pc, 60, 72, scale_pcs)
        fifth_midi = _clamp_register(12 * 5 + fifth_pc, 60, 74, scale_pcs)
        ninth_midi = _clamp_register(12 * 5 + ninth_pc, 62, 76, scale_pcs)
        bar_off = bar_idx * 4.0

        if not is_buildup:
            # Break: alternate root and moving inner voice across bars so no single pitch repeats mechanically
            if bar_idx % 2 == 0:
                notes.append({"pitch": _midi_to_pitch(bass_midi), "start_beat": bar_off, "duration_beat": 2.5, "velocity": 80})
                notes.append({"pitch": _midi_to_pitch(fifth_midi), "start_beat": round(bar_off + 2.5, 3), "duration_beat": 1.0, "velocity": 76})
            else:
                notes.append({"pitch": _midi_to_pitch(third_midi), "start_beat": bar_off, "duration_beat": 1.5, "velocity": 78})
                notes.append({"pitch": _midi_to_pitch(ninth_midi), "start_beat": round(bar_off + 2.0, 3), "duration_beat": 1.0, "velocity": 82})
        else:
            # Buildup: rhythmic melodic riff (moving chord tones + space, never repeating same single note)
            riff_steps = (
                (0.0, bass_midi, 1.0, 84),
                (1.5, fifth_midi, 0.75, 86),
                (2.5, third_midi if bar_idx % 2 == 0 else ninth_midi, 0.75, 88),
            )
            for beat_step, m_val, dur_b, vel_b in riff_steps:
                notes.append({
                    "pitch": _midi_to_pitch(m_val),
                    "start_beat": round(bar_off + beat_step, 3),
                    "duration_beat": dur_b,
                    "velocity": vel_b,
                })

    # Overlay the motif melody itself in Piano register so Piano -> Lead handoff is audible,
    # clamping consecutive identical melody pitches to <= 2.
    prev_mel_midi: int | None = None
    mel_consec = 0
    for block_bar in range(0, bars, 4):
        block_offset = block_bar * 4.0
        oct_shift = 12 if (is_buildup or block_bar >= bars // 2) else 0
        for p_str, sb, dur in zip(pitches, starts, durs):
            abs_sb = round(block_offset + sb, 3)
            if is_buildup and abs_sb >= (bars * 4.0 - 2.0):
                continue
            midi_val = _clamp_register(pitch_to_midi(p_str) + oct_shift, 60, 84, scale_pcs)
            if prev_mel_midi is not None and midi_val == prev_mel_midi:
                mel_consec += 1
                if mel_consec >= 2:
                    alt_step = 2 if (midi_val + 2) <= 84 else -2
                    midi_val = _clamp_register(midi_val + alt_step, 60, 84, scale_pcs)
                    mel_consec = 1
            else:
                mel_consec = 1
            prev_mel_midi = midi_val
            notes.append({
                "pitch": _midi_to_pitch(midi_val),
                "start_beat": abs_sb,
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
    section_kind: str = "drop",
    chord_sway: bool = True,
    section_density: dict[str, float] | None = None,
    arp_pattern_name: str = "rolling_sway_16th",
) -> list[dict[str, Any]]:
    """Build expressive arp with named style, section-based density, milestone-beat chord sway, topline contour, and rests."""
    notes: list[dict[str, Any]] = []
    motif_midis = [pitch_to_midi(p) for p in motif["pitches"]]
    dens_map = section_density or {"break": 0.45, "buildup": 0.72, "drop": 0.90}
    target_density = float(dens_map.get(section_kind, 0.90))
    topline_contour = (0, 2, 4, -2)

    for bar_idx in range(bars):
        deg_idx = prog_degrees[(bar_idx // 2) % len(prog_degrees)]
        root_pc = degrees[deg_idx % len(degrees)]
        third_pc = degrees[(deg_idx + 2) % len(degrees)]
        fifth_pc = degrees[(deg_idx + 4) % len(degrees)]
        seventh_pc = degrees[(deg_idx + 6) % len(degrees)]
        ninth_pc = degrees[(deg_idx + 1) % len(degrees)]
        base_chord = [
            _clamp_register(12 * 5 + root_pc, 60, 74, scale_pcs),
            _clamp_register(12 * 5 + third_pc, 64, 78, scale_pcs),
            _clamp_register(12 * 5 + fifth_pc, 67, 81, scale_pcs),
        ]
        sway_7th = _clamp_register(12 * 5 + seventh_pc, 67, 84, scale_pcs)
        sway_9th = _clamp_register(12 * 5 + ninth_pc, 67, 84, scale_pcs)
        contour_shift = topline_contour[bar_idx % len(topline_contour)]
        topline_midi = _clamp_register(motif_midis[bar_idx % len(motif_midis)] + contour_shift, 67, 84, scale_pcs)

        if arp_pattern_name == "syncopated_topline_arp":
            arp_seq = [base_chord[0], topline_midi, base_chord[2], base_chord[1]]
        elif arp_pattern_name == "octave_bounce_sway":
            hi_root = _clamp_register(base_chord[0] + 12, 67, 84, scale_pcs)
            arp_seq = [base_chord[0], base_chord[2], hi_root, topline_midi]
        else:  # rolling_sway_16th
            arp_seq = [base_chord[0], base_chord[1], base_chord[2], topline_midi]

        is_milestone_bar = (bar_idx % 2 == 1)
        is_phrase_end_bar = (bar_idx % 4 == 3)
        bar_off = bar_idx * 4.0

        for step in range(16):
            # Clean 2-beat breath before drop on final buildup bar
            if section_kind == "buildup" and bar_idx == bars - 1 and step >= 8:
                continue
            # Purposeful breathing rests at 4-bar phrase boundaries
            if is_phrase_end_bar and step in (14, 15):
                continue
            # Pattern & section-based density gating (drop = 16th-heavy backing arp; break = sparse)
            if section_kind == "break":
                if target_density <= 0.50 and (step % 2 == 1):
                    continue
                if step in (6, 7, 15):
                    continue
            elif section_kind == "buildup":
                if target_density <= 0.80 and (step % 4 == 3):
                    continue
            else:  # drop: 16th backing arp with style-specific micro-rests
                if arp_pattern_name == "syncopated_topline_arp" and step in (4, 12):
                    continue
                if arp_pattern_name == "octave_bounce_sway" and (bar_idx % 2 == 0) and step == 15:
                    continue

            sb = bar_off + step * 0.25
            midi_val = arp_seq[step % 4]
            # Milestone-beat chord sway: shift chord color on beat 3-4 of even-numbered phrase bars
            if chord_sway and is_milestone_bar and step >= 10:
                if step % 4 in (0, 2):
                    midi_val = sway_7th
                elif step % 4 == 1:
                    midi_val = sway_9th
                else:
                    midi_val = _clamp_register(topline_midi + 2, 67, 84, scale_pcs)

            # Non-uniform durations by metric accent & section
            if section_kind == "break":
                dur = 0.42 if (step % 4 == 0) else 0.30
            elif step % 4 == 0:
                dur = 0.28
            elif step % 2 == 0:
                dur = 0.22
            else:
                dur = 0.16

            cutoff_val = max(140, min(175, cutoff_base + ((step % 4) * 4) - 4))
            notes.append({
                "pitch": _midi_to_pitch(midi_val),
                "start_beat": round(sb, 3),
                "duration_beat": dur,
                "velocity": 96 if step % 4 == 0 else (88 if step % 2 == 0 else 80),
                "cutoff": cutoff_val,
            })
    return notes


def _build_pad_notes(
    bars: int,
    scale_pcs: set[int],
    degrees: list[int],
    prog_degrees: list[int],
    seventh_positions: list[int] | None = None,
    is_minor: bool = True,
    aggression: str = "balanced",
) -> list[dict[str, Any]]:
    """Build open-voiced pad chords; add 7th ONLY at key positions (never all chords 7th, cap dominant 7th)."""
    notes: list[dict[str, Any]] = []
    sev_set = set(seventh_positions if seventh_positions is not None else [0])
    if len(sev_set) >= len(prog_degrees):
        sev_set = {0}
    dom_deg = 6 if is_minor else 4
    dom7_used = False
    for bar_idx in range(0, bars, 2):
        chord_slot = (bar_idx // 2) % len(prog_degrees)
        deg_idx = prog_degrees[chord_slot]
        c_root = 12 * 5 + degrees[deg_idx % len(degrees)]
        c_third = 12 * 5 + degrees[(deg_idx + 2) % len(degrees)]
        if c_third <= c_root:
            c_third += 12
        c_fifth = 12 * 5 + degrees[(deg_idx + 4) % len(degrees)]
        if c_fifth <= c_third:
            c_fifth += 12
        chord_tones = [c_root, c_third, c_fifth]
        allow_7th = chord_slot in sev_set
        if allow_7th and (deg_idx % 7) == dom_deg:
            if aggression == "conservative" or dom7_used:
                allow_7th = False
            else:
                dom7_used = True
        if allow_7th:
            c_sev = 12 * 5 + degrees[(deg_idx + 6) % len(degrees)]
            if c_sev <= c_fifth:
                c_sev += 12
            chord_tones.append(c_sev)
        sb = bar_idx * 4.0
        dur = min(8.0, (bars - bar_idx) * 4.0) - 0.1
        for k, m_raw in enumerate(chord_tones):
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
            if mode == "classic_16th_drive":
                # High-density 16th closed hats + offbeat open hats + minimal 8-bar crash/ride
                for beat in range(4):
                    drum_notes.append({"pitch": "G#2", "start_beat": bar_off + beat + 0.5, "duration_beat": 0.25, "velocity": 98})
                    for sub in (0.25, 0.75):
                        drum_notes.append({"pitch": "F#2", "start_beat": bar_off + beat + sub, "duration_beat": 0.18, "velocity": 76})
                if bar_idx % 8 == 0:
                    drum_notes.append({"pitch": "C#3", "start_beat": bar_off, "duration_beat": 0.5, "velocity": 92})
            elif mode == "offbeat_open_ride":
                # Offbeat open hats + 8th ride (other_perc) + layered beat-4 snare every 2nd bar
                for beat in range(4):
                    drum_notes.append({"pitch": "G#2", "start_beat": bar_off + beat + 0.5, "duration_beat": 0.28, "velocity": 98})
                    drum_notes.append({"pitch": "C#3", "start_beat": bar_off + beat + 0.5, "duration_beat": 0.25, "velocity": 72})
                    if beat % 2 == 0:
                        drum_notes.append({"pitch": "F#2", "start_beat": bar_off + beat, "duration_beat": 0.2, "velocity": 74})
                if bar_idx % 2 == 1:
                    drum_notes.append({"pitch": "D2", "start_beat": bar_off + 3.0, "duration_beat": 0.25, "velocity": 94})
            elif mode == "syncopated_tribal_perc":
                # 8th hats + rich syncopated tribal percussion (F2/G2/A2) + ghost snare on bar-4 turnaround
                for beat in range(4):
                    drum_notes.append({"pitch": "F#2", "start_beat": bar_off + beat, "duration_beat": 0.2, "velocity": 76})
                    drum_notes.append({"pitch": "G#2", "start_beat": bar_off + beat + 0.5, "duration_beat": 0.25, "velocity": 94})
                    perc_p = "F2" if (beat % 2 == 0) else "G2"
                    drum_notes.append({"pitch": perc_p, "start_beat": bar_off + beat + 0.75, "duration_beat": 0.2, "velocity": 78})
                    if beat in (1, 3):
                        drum_notes.append({"pitch": "A2", "start_beat": bar_off + beat + 0.25, "duration_beat": 0.2, "velocity": 70})
                if bar_idx % 4 == 3:
                    drum_notes.append({"pitch": "D2", "start_beat": bar_off + 3.5, "duration_beat": 0.2, "velocity": 90})
            else:  # sparse_anthem_groove
                # Spacious anthem groove: offbeat open hat + sparse closed hat on beats 2 & 4 + rare 4-bar ride
                for beat in range(4):
                    drum_notes.append({"pitch": "G#2", "start_beat": bar_off + beat + 0.5, "duration_beat": 0.28, "velocity": 96})
                    if beat in (1, 3):
                        drum_notes.append({"pitch": "F#2", "start_beat": bar_off + beat + 0.25, "duration_beat": 0.18, "velocity": 72})
                if bar_idx % 4 == 0:
                    drum_notes.append({"pitch": "C#3", "start_beat": bar_off, "duration_beat": 0.5, "velocity": 86})
        elif kind == "intro":
            for beat in range(4):
                if mode == "sparse_anthem_groove" and beat % 2 == 0:
                    continue
                drum_notes.append({"pitch": "G#2", "start_beat": bar_off + beat + 0.5, "duration_beat": 0.25, "velocity": 88})
                if mode == "classic_16th_drive":
                    drum_notes.append({"pitch": "F#2", "start_beat": bar_off + beat + 0.25, "duration_beat": 0.18, "velocity": 70})
                elif mode == "syncopated_tribal_perc" and beat in (1, 3):
                    drum_notes.append({"pitch": "F2", "start_beat": bar_off + beat + 0.75, "duration_beat": 0.2, "velocity": 70})
        elif kind == "outro":
            if bar_idx < bars // 2:
                for beat in (1.0, 3.0):
                    drum_notes.append({"pitch": "D#2", "start_beat": bar_off + beat, "duration_beat": 0.25, "velocity": 92})
            for beat in range(4):
                if mode == "sparse_anthem_groove" and bar_idx >= bars // 2 and beat % 2 == 1:
                    continue
                drum_notes.append({"pitch": "G#2", "start_beat": bar_off + beat + 0.5, "duration_beat": 0.25, "velocity": 84})
                if mode == "offbeat_open_ride" and bar_idx < bars // 2:
                    drum_notes.append({"pitch": "C#3", "start_beat": bar_off + beat + 0.5, "duration_beat": 0.22, "velocity": 68})
        elif kind == "buildup":
            fill_style = str(rhythm.get("fill_style", "snare_roll_build"))
            # Buildup final 8 bars: progressive snare roll note-value halving + velocity rise + 2-beat breath before drop
            tail_start = max(0, bars - 8)
            if bar_idx < tail_start:
                # Early buildup bars: sparse half-bar/quarter pulse
                for beat in (0.0, 2.0):
                    drum_notes.append({"pitch": "D2", "start_beat": bar_off + beat, "duration_beat": 0.25, "velocity": 76 + bar_idx * 2})
                continue

            rel_bar = bar_idx - tail_start  # 0..7 over the final 8 buildup bars
            if rel_bar < 7:
                if fill_style == "tom_cascade":
                    # 1/4 (0..2) -> 1/8 (3..4) -> 1/16 snare+tom cascade (5..6)
                    if rel_bar < 3:
                        steps = [0.0, 1.0, 2.0, 3.0]
                        pitches = ["D2"] * 4
                    elif rel_bar < 5:
                        steps = [i * 0.5 for i in range(8)]
                        pitches = ["D2" if i % 2 == 0 else "A2" for i in range(8)]
                    else:
                        steps = [i * 0.25 for i in range(16)]
                        pitches = [("C3", "A2", "F2", "D2")[i % 4] for i in range(16)]
                    for idx_s_hit, (t, p_hit) in enumerate(zip(steps, pitches)):
                        vel = min(124, 78 + rel_bar * 6 + idx_s_hit // 2)
                        drum_notes.append({"pitch": p_hit, "start_beat": bar_off + t, "duration_beat": 0.18, "velocity": vel})
                elif fill_style == "clap_stutter":
                    # 1/4 clap (0..1) -> 1/8 snare+clap (2..4) -> syncopated 1/16 stutter (5..6)
                    if rel_bar < 2:
                        steps = [0.0, 1.0, 2.0, 3.0]
                        pitches = ["D#2"] * 4
                    elif rel_bar < 5:
                        steps = [i * 0.5 for i in range(8)]
                        pitches = ["D2" if i % 2 == 0 else "D#2" for i in range(8)]
                    else:
                        steps = [0.0, 0.25, 0.75, 1.0, 1.5, 2.0, 2.25, 2.75, 3.0, 3.5]
                        pitches = ["D#2" if i % 3 == 0 else "D2" for i in range(len(steps))]
                    for idx_s_hit, (t, p_hit) in enumerate(zip(steps, pitches)):
                        vel = min(124, 80 + rel_bar * 6 + idx_s_hit)
                        drum_notes.append({"pitch": p_hit, "start_beat": bar_off + t, "duration_beat": 0.16, "velocity": vel})
                elif fill_style == "halfbar_snare_drop":
                    # 1/4 (0..3) -> 1/8 (4..5) -> 1/8+1/16 acceleration (6)
                    if rel_bar < 4:
                        steps = [0.0, 1.0, 2.0, 3.0]
                    elif rel_bar < 6:
                        steps = [i * 0.5 for i in range(8)]
                    else:
                        steps = [0.0, 0.5, 1.0, 1.5, 2.0, 2.25, 2.5, 2.75, 3.0, 3.25, 3.5, 3.75]
                    for idx_s_hit, t in enumerate(steps):
                        vel = min(125, 78 + rel_bar * 6 + idx_s_hit)
                        drum_notes.append({"pitch": "D2", "start_beat": bar_off + t, "duration_beat": 0.16, "velocity": vel})
                else:  # snare_roll_build: classic 1/2 -> 1/4 -> 1/8 -> 1/16 halving + velocity climb
                    if rel_bar < 2:
                        steps = [0.0, 2.0]
                    elif rel_bar < 4:
                        steps = [0.0, 1.0, 2.0, 3.0]
                    elif rel_bar < 6:
                        steps = [i * 0.5 for i in range(8)]
                    else:
                        steps = [i * 0.25 for i in range(16)]
                    for idx_s_hit, t in enumerate(steps):
                        vel = min(125, 76 + rel_bar * 7 + idx_s_hit // 2)
                        drum_notes.append({"pitch": "D2", "start_beat": bar_off + t, "duration_beat": 0.16, "velocity": vel})
            else:
                # Final buildup bar (rel_bar == 7): crescendo roll in beats 0..2, then 2-beat silence before drop (beats 2..4)
                if fill_style == "tom_cascade":
                    for idx_s_hit, (t, p_hit) in enumerate(((0.0, "C3"), (0.25, "C3"), (0.5, "A2"), (0.75, "A2"), (1.0, "F2"), (1.25, "F2"), (1.5, "D2"), (1.75, "D2"))):
                        drum_notes.append({"pitch": p_hit, "start_beat": bar_off + t, "duration_beat": 0.18, "velocity": min(127, 112 + idx_s_hit * 2)})
                elif fill_style == "clap_stutter":
                    for idx_s_hit, t in enumerate((0.0, 0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75)):
                        p_hit = "D#2" if idx_s_hit % 2 == 0 else "D2"
                        drum_notes.append({"pitch": p_hit, "start_beat": bar_off + t, "duration_beat": 0.15, "velocity": min(127, 112 + idx_s_hit * 2)})
                elif fill_style == "halfbar_snare_drop":
                    for idx_s_hit, t in enumerate((0.0, 0.25, 0.5, 0.75, 1.0, 1.125, 1.25, 1.375, 1.5, 1.625, 1.75, 1.875)):
                        drum_notes.append({"pitch": "D2", "start_beat": bar_off + t, "duration_beat": 0.12, "velocity": min(127, 110 + idx_s_hit * 2)})
                else:  # snare_roll_build
                    for idx_s_hit, t in enumerate((0.0, 0.125, 0.25, 0.375, 0.5, 0.625, 0.75, 0.875, 1.0, 1.125, 1.25, 1.375, 1.5, 1.625, 1.75, 1.875)):
                        drum_notes.append({"pitch": "D2", "start_beat": bar_off + t, "duration_beat": 0.11, "velocity": min(127, 108 + idx_s_hit)})

    return kick_notes, drum_notes


def build_project_from_blueprint(
    blueprint: dict[str, Any],
    seed: int,
    inject_fx_fn: Any = None,
    concept: dict[str, Any] | None = None,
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
            pad_n = _build_pad_notes(
                bars,
                scale_pcs,
                degrees,
                prog_degrees,
                seventh_positions=prog.get("seventh_chord_positions"),
                is_minor=target_key.endswith("m"),
                aggression=str(prog.get("aggression", "balanced")),
            )
            tracks.append({"channel_id": "ch_pad", "notes": pad_n})

        if kind in ("break", "buildup"):
            piano_n = _build_piano_from_motif(motif, bars, scale_pcs, degrees, prog_degrees, is_buildup=(kind == "buildup"))
            tracks.append({"channel_id": "ch_piano", "notes": piano_n})

        if kind in ("buildup", "drop", "break"):
            arp_n = _build_arp_from_motif(
                motif,
                bars,
                scale_pcs,
                degrees,
                prog_degrees,
                cutoff_base,
                section_kind=kind,
                chord_sway=bool(rhythm.get("arp_chord_sway", True)),
                section_density=rhythm.get("arp_section_density"),
                arp_pattern_name=str(rhythm.get("arp_pattern_name", "rolling_sway_16th")),
            )
            tracks.append({"channel_id": "ch_arp", "notes": arp_n})

        if kind == "drop":
            drop_seen += 1
            main_n = _build_motif_lead_notes(motif, bars, scale_pcs, octave_lift_second_half=(drop_seen >= 2))
            sub_n = _build_sub_lead_response_notes(motif, bars, scale_pcs)
            tracks.append({"channel_id": "ch_lead1", "notes": main_n})
            tracks.append({"channel_id": "ch_lead2", "notes": sub_n})
            # Single-hit / sparse accents (e.g., 8-note high-only) are prohibited; only emit ch_lead3 if explicitly enabled with >= 16 non-isolated notes
            if drop_seen >= 2 and bool((lead_roles.get("lead_accent") or {}).get("enabled", False)):
                acc_n = [
                    {
                        "pitch": _midi_to_pitch(_clamp_register(pitch_to_midi(n["pitch"]) + 12, 68, 91, scale_pcs)),
                        "start_beat": n["start_beat"],
                        "duration_beat": min(0.5, n["duration_beat"]),
                        "velocity": 96 if (i % 4 == 0) else 90,
                    }
                    for i, n in enumerate(main_n) if (i % 4) in (0, 1)
                ]
                if len(acc_n) >= 16:
                    tracks.append({"channel_id": "ch_lead3", "notes": acc_n})

        for tr_idx_order, tr in enumerate(tracks):
            cid_tr = str(tr.get("channel_id", ""))
            if not cid_tr or not tr.get("notes"):
                continue
            sub_pat_id = f"{pat_id}_{cid_tr}"
            pl_track = resolve_playlist_track(cid_tr, fallback_idx=16 + tr_idx_order)
            patterns.append({
                "id": sub_pat_id,
                "name": f"BP {sec['name']} [{cid_tr}]",
                "length_bars": bars,
                "tracks": [tr],
            })
            pattern_clips.append({
                "pattern_id": sub_pat_id,
                "playlist_track": pl_track,
                "start_bar": start_bar,
                "repeat": 1,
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
            "title": (concept or {}).get("title") or blueprint["title"],
            "concept_id": (concept or {}).get("id", "unknown"),
            "concept_title": (concept or {}).get("title") or blueprint["title"],
            "concept_slug": (concept or {}).get("slug", ""),
            "concept_scene": (concept or {}).get("scene", ""),
            "concept_emotion": (concept or {}).get("emotion", ""),
            "concept_reference_method": (concept or {}).get("reference_method", ""),
            "concept_design_rationale": ((concept or {}).get("design_directives") or {}).get("design_rationale", ""),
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
            "chord_progression_aggression": prog.get("aggression", "balanced"),
            "chord_progression_aggression_score": prog.get("aggression_score", 0.5),
            "chord_progression_seventh_positions": prog.get("seventh_chord_positions", [0]),
            "chord_progression_reason": "Generated directly from Blueprint chord_progression",
            "pad_chord_names": _format_chord_progression(target_key, prog_degrees, prog.get("seventh_chord_positions")),
            "rhythm_pattern_mode": rhythm["mode"],
            "rhythm_pattern_label": f"{rhythm['mode']} ({rhythm['mid_bass_pattern']})",
            "rhythm_pattern_reason": "Generated directly from Blueprint rhythm",
            "fill_style": rhythm.get("fill_style", "snare_roll_build"),
            "arp_pattern_name": rhythm.get("arp_pattern_name", "rolling_sway_16th"),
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
