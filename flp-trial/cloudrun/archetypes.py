"""Arrangement archetypes derived from Manifest rules and reference tracks."""
from __future__ import annotations

import copy
import random
from typing import Any

ARRANGEMENT_ARCHETYPES: dict[str, dict[str, Any]] = {
    "classic_uplifting": {
        "id": "classic_uplifting",
        "name": "Classic Uplifting (Rolling Arp Driven)",
        "description": "Rolling 16th arp主導の王道ジャーマン/アップリフティング。3-3-2ゲートと終端変化で推進力を保つ。",
        "confirmed_manifest_rules": [
            "arp_main_lead_method_2026_12_17",
            "reference_tracks[System F - Out of the Blue, Gouryella - Gouryella]",
            "reference_derived_rules_v3",
            "lead_rules",
            "fx_transition_rules",
        ],
        "trial_manifest_candidates": [
            "trial_candidates_2026_12_18.motif_terminal_variation",
            "trial_candidates_2026_12_22_c.dj_friendly_structure_second_drop_variation",
        ],
        "arrangement_plan_candidates": ["classic_extended_128", "double_drop_144"],
        "chord_progression_candidates": ["classic_vi_iv_i_v", "euphoric_i_vii_vi_vii"],
        "rhythm_pattern_candidates": ["classic_16th_drive", "offbeat_open_ride"],
        "lead_motif_candidates": ["arch_phrase_gap", "ascending_climb"],
        "piano_motif_mode": "spread",
        "arp_pattern_mode": "octave_jump",
        "arp_density": 1.0,
        "arp_cutoff_base": 162,
        "lead_duration_scale": 0.85,
        "lead_gate_density": 0.80,
        "lead_role_profile": "rolling_arp_support",
        "main_lead_preset": "Sytrus_Lead_FatSaw.fst",
        "main_lead_label": "Main Lead (Fat Saw)",
        "fx_profile": {
            "cutoff_curve": "exponential_late",
            "reverb_base": 0.45,
            "reverb_break": 0.65,
            "reverb_drop": 0.42,
            "reverse_bars_before_drop": 2,
        },
        "trial_overrides": {
            "motif_terminal_variation": True,
            "second_drop_octave_lift": True,
        },
    },
    "piano_anthem": {
        "id": "piano_anthem",
        "name": "Piano Anthem (Piano Intro -> Saw Handoff)",
        "description": "ブレイク/ビルドで感情的なピアノモチーフを提示し、ドロップでFat Sawリードへ引き継ぐ王道アンセム型。",
        "confirmed_manifest_rules": [
            "reference_tracks[Dutch Force - Deadline, Binary Finary - 1998]",
            "reference_derived_rules_v3",
            "harmony_rules",
            "fx_rules",
        ],
        "trial_manifest_candidates": [
            "trial_candidates_2026_12_24_web.breakdown_32bar_three_phase",
            "trial_candidates_2026_12_24_web.lead_piano_332_rhythm_terminal_variation",
        ],
        "arrangement_plan_candidates": ["progressive_anthem_120", "double_drop_144"],
        "chord_progression_candidates": ["emotional_vi_iii_vii_iv", "classic_vi_iv_i_v"],
        "rhythm_pattern_candidates": ["offbeat_open_ride", "classic_16th_drive"],
        "lead_motif_candidates": ["call_response_space", "arch_phrase_gap"],
        "piano_motif_mode": "broken_arp",
        "arp_pattern_mode": "fifth_accent",
        "arp_density": 0.85,
        "arp_cutoff_base": 152,
        "lead_duration_scale": 0.90,
        "lead_gate_density": 0.78,
        "lead_role_profile": "piano_to_supersaw_handoff",
        "main_lead_preset": "Sytrus_Lead_FatSaw.fst",
        "main_lead_label": "Main Lead (Fat Saw)",
        "fx_profile": {
            "cutoff_curve": "smooth_build_rise",
            "reverb_base": 0.50,
            "reverb_break": 0.72,
            "reverb_drop": 0.45,
            "reverse_bars_before_drop": 2,
        },
        "trial_overrides": {
            "piano_332_accent": True,
            "breakdown_lift_handoff": True,
        },
    },
    "deadline_style": {
        "id": "deadline_style",
        "name": "Deadline Style (Sparse High Motif & Clean Gate)",
        "description": "高域メロ音数を抑え、16分ゲートと2音dyadの意識でリズムを綺麗に刻むDeadline型。",
        "confirmed_manifest_rules": [
            "deadline_technique",
            "reference_tracks[Dutch Force - Deadline]",
            "filter_rules",
            "lead_rules",
        ],
        "trial_manifest_candidates": [
            "trial_candidates_2026_12_18.peak_note_rarity_position_length",
            "trial_candidates_2026_12_24_c.four_note_motif_anchor_climb_peak_resolution",
        ],
        "arrangement_plan_candidates": ["classic_extended_128", "radio_punch_112"],
        "chord_progression_candidates": ["driving_i_iv_vi_v", "euphoric_i_vii_vi_vii"],
        "rhythm_pattern_candidates": ["classic_16th_drive", "syncopated_tribal_perc"],
        "lead_motif_candidates": ["syncopated_stab_hook", "arch_phrase_gap"],
        "piano_motif_mode": "spread",
        "arp_pattern_mode": "octave_jump",
        "arp_density": 0.80,
        "arp_cutoff_base": 148,
        "lead_duration_scale": 0.75,
        "lead_gate_density": 0.72,
        "lead_role_profile": "deadline_16th_gate_sparse_peak",
        "main_lead_preset": "Sytrus_Lead_Trance.fst",
        "main_lead_label": "Main Lead (Trance Lead)",
        "fx_profile": {
            "cutoff_curve": "tight_gate_snap",
            "reverb_base": 0.40,
            "reverb_break": 0.60,
            "reverb_drop": 0.38,
            "reverse_bars_before_drop": 2,
        },
        "trial_overrides": {
            "peak_note_rarity": True,
            "pad_sustain_8beat": True,
        },
    },
    "progressive_build": {
        "id": "progressive_build",
        "name": "Progressive Build (Extended Form & Layered Addition)",
        "description": "長尺展開と段階的レイヤー追加で緊張を溜めるプログレッシブ型。",
        "confirmed_manifest_rules": [
            "arrangement_rules",
            "arrangement_pacing",
            "reference_tracks[Rank 1 - Airwave, Gouryella - Gouryella]",
            "reference_derived_rules_v3",
        ],
        "trial_manifest_candidates": [
            "trial_candidates_2026_12_24_c.pad_rootless_inversion_section_progressions",
            "trial_candidates_2026_12_21.arp_octave_layer",
        ],
        "arrangement_plan_candidates": ["progressive_anthem_120", "double_drop_144"],
        "chord_progression_candidates": ["euphoric_i_vii_vi_vii", "emotional_vi_iii_vii_iv"],
        "rhythm_pattern_candidates": ["syncopated_tribal_perc", "offbeat_open_ride"],
        "lead_motif_candidates": ["ascending_climb", "call_response_space"],
        "piano_motif_mode": "voicing_lift",
        "arp_pattern_mode": "fifth_accent",
        "arp_density": 0.92,
        "arp_cutoff_base": 156,
        "lead_duration_scale": 0.95,
        "lead_gate_density": 0.82,
        "lead_role_profile": "patient_layer_addition",
        "main_lead_preset": "Sytrus_Lead_Hypersaw.fst",
        "main_lead_label": "Main Lead (Hypersaw)",
        "fx_profile": {
            "cutoff_curve": "patient_long_sweep",
            "reverb_base": 0.48,
            "reverb_break": 0.70,
            "reverb_drop": 0.44,
            "reverse_bars_before_drop": 2,
        },
        "trial_overrides": {
            "arp_octave_layer_drop2": True,
            "pad_rootless_open": True,
        },
    },
    "sparse_anthem": {
        "id": "sparse_anthem",
        "name": "Sparse Anthem (Breathing Groove -> Climax 16th)",
        "description": "疎なグルーヴと休符の余白から、Drop2の16分クライマックスへ解放する対比型。",
        "confirmed_manifest_rules": [
            "reference_derived_rules_v3",
            "rhythm_rules",
            "reference_tracks[Veracocha - Carte Blanche, Rank 1 - Airwave]",
            "outro_rules",
        ],
        "trial_manifest_candidates": [
            "trial_candidates_2026_12_19_c.arp_3note_polymeter",
            "trial_candidates_2026_12_24_web.lead_piano_332_rhythm_terminal_variation",
        ],
        "arrangement_plan_candidates": ["radio_punch_112", "classic_extended_128"],
        "chord_progression_candidates": ["emotional_vi_iii_vii_iv", "driving_i_iv_vi_v"],
        "rhythm_pattern_candidates": ["sparse_anthem_groove", "syncopated_tribal_perc"],
        "lead_motif_candidates": ["call_response_space", "syncopated_stab_hook"],
        "piano_motif_mode": "spread",
        "arp_pattern_mode": "syncopated",
        "arp_density": 0.74,
        "arp_cutoff_base": 150,
        "lead_duration_scale": 0.80,
        "lead_gate_density": 0.74,
        "lead_role_profile": "sparse_groove_to_climax",
        "main_lead_preset": "Sytrus_Pluck_Classic.fst",
        "main_lead_label": "Main Lead (Classic Pluck)",
        "fx_profile": {
            "cutoff_curve": "exponential_late",
            "reverb_base": 0.46,
            "reverb_break": 0.68,
            "reverb_drop": 0.40,
            "reverse_bars_before_drop": 2,
        },
        "trial_overrides": {
            "arp_3note_polymeter": True,
            "sparse_intro_climax_drop2": True,
        },
    },
}


def resolve_manifest_rule_keys(
    archetype: dict[str, Any],
    manifest_data: dict[str, Any] | None,
) -> dict[str, list[str]]:
    """Verify and return confirmed vs trial manifest rule keys against loaded manifest_data."""
    confirmed = list(archetype.get("confirmed_manifest_rules", []))
    trials = list(archetype.get("trial_manifest_candidates", []))
    if not manifest_data:
        return {"confirmed": confirmed, "trial": trials}

    verified_confirmed: list[str] = []
    for key in confirmed:
        base_key = key.split("[", 1)[0].split(".", 1)[0]
        if base_key in manifest_data:
            verified_confirmed.append(key)

    verified_trials: list[str] = []
    for key in trials:
        parts = key.split(".")
        if len(parts) == 2 and parts[0] in manifest_data:
            section = manifest_data.get(parts[0])
            if isinstance(section, dict) and parts[1] in section:
                verified_trials.append(key)
        elif parts[0] in manifest_data:
            verified_trials.append(key)

    return {
        "confirmed": verified_confirmed or confirmed,
        "trial": verified_trials or trials,
    }


def select_arrangement_archetype(
    spec: dict[str, Any],
    seed: int,
    exclude_archetypes: set[str] | list[str] | None = None,
    prev_archetype: str | None = None,
) -> tuple[dict[str, Any], str]:
    """Select an arrangement archetype via seed, avoiding consecutive/batch duplicates."""
    explicit_id = str(spec.get("arrangement_archetype_id", "")).strip()
    if explicit_id and explicit_id in ARRANGEMENT_ARCHETYPES:
        arch = copy.deepcopy(ARRANGEMENT_ARCHETYPES[explicit_id])
        return arch, f"explicit spec arrangement_archetype_id={explicit_id}"

    all_ids = list(ARRANGEMENT_ARCHETYPES.keys())
    excluded = set(exclude_archetypes or ())
    if prev_archetype:
        excluded.add(prev_archetype)

    pool = [aid for aid in all_ids if aid not in excluded]
    if not pool and prev_archetype:
        pool = [aid for aid in all_ids if aid != prev_archetype]
    if not pool:
        pool = all_ids

    rng = random.Random(seed ^ 0x6F7E8D9C)
    chosen_id = rng.choice(pool)
    arch = copy.deepcopy(ARRANGEMENT_ARCHETYPES[chosen_id])
    avoid_note = f", avoided={sorted(excluded)}" if excluded else ""
    return arch, f"seed-selected (seed={seed}{avoid_note}) -> {chosen_id}"
