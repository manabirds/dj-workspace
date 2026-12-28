"""Arrangement archetypes derived from Manifest rules and reference tracks."""
from __future__ import annotations

import copy
import random
import re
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
            "reverb_base": 0.36,
            "reverb_break": 0.48,
            "reverb_drop": 0.32,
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
            "reverb_base": 0.38,
            "reverb_break": 0.50,
            "reverb_drop": 0.34,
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
            "reverb_base": 0.34,
            "reverb_break": 0.46,
            "reverb_drop": 0.30,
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
            "reverb_base": 0.38,
            "reverb_break": 0.48,
            "reverb_drop": 0.33,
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
            "reverb_base": 0.36,
            "reverb_break": 0.48,
            "reverb_drop": 0.32,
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


# Per-archetype track concepts: (scene, emotion, reference_method) -> title, slug, design_directives
ARCHETYPE_CONCEPTS: dict[str, list[dict[str, Any]]] = {
    "classic_uplifting": [
        {
            "id": "solar_horizon",
            "title": "Solar Horizon",
            "slug": "solar_horizon",
            "archetype_id": "classic_uplifting",
            "scene": "夜明け前の成層圏を駆け上がる光の帯",
            "emotion": "視界が一気に開ける高揚感と開放",
            "reference_method": "System F / Gouryella流のRolling 16th Arp推進力と3-3-2ゲート終端変化",
            "design_directives": {
                "preferred_keys": ["Am", "Em"],
                "preferred_bpm": 138,
                "arrangement_plan_id": "classic_extended_128",
                "chord_progression_id": "classic_vi_iv_i_v",
                "rhythm_pattern_mode": "classic_16th_drive",
                "lead_motif_style": "arch_phrase_gap",
                "arp_cutoff_offset": 2,
                "design_rationale": "王道vi-IV-I-V進行とarch_phrase_gapで高揚の頂点を作り、16thドライブで推進力を維持",
            },
        },
        {
            "id": "crimson_slipstream",
            "title": "Crimson Slipstream",
            "slug": "crimson_slipstream",
            "archetype_id": "classic_uplifting",
            "scene": "夕暮れの高速道路を光の尾を引いて疾走する夜景",
            "emotion": "焦燥を振り切る疾走感とスリル",
            "reference_method": "Gouryella流のオクターブ跳躍Arpとオフビートオープンハイハットの推進作法",
            "design_directives": {
                "preferred_keys": ["Fm", "Dm"],
                "preferred_bpm": 140,
                "arrangement_plan_id": "double_drop_144",
                "chord_progression_id": "euphoric_i_vii_vi_vii",
                "rhythm_pattern_mode": "offbeat_open_ride",
                "lead_motif_style": "ascending_climb",
                "arp_cutoff_offset": 4,
                "design_rationale": "140BPM・double_drop_144と上昇型モチーフ(ascending_climb)で疾走感を強調",
            },
        },
        {
            "id": "celestial_meridian",
            "title": "Celestial Meridian",
            "slug": "celestial_meridian",
            "archetype_id": "classic_uplifting",
            "scene": "雲海の上の天体子午線を渡る静かな閃光",
            "emotion": "凛とした透明感と静かな決意",
            "reference_method": "System F流の明るい長調的解決を含む進行と抜けの良いFat Sawリード作法",
            "design_directives": {
                "preferred_keys": ["Gm", "Am"],
                "preferred_bpm": 138,
                "arrangement_plan_id": "classic_extended_128",
                "chord_progression_id": "euphoric_i_vii_vi_vii",
                "rhythm_pattern_mode": "classic_16th_drive",
                "lead_motif_style": "arch_phrase_gap",
                "arp_cutoff_offset": -2,
                "design_rationale": "Gm/Am帯でi-VII-VI-VIIの浮遊感を活かし、Arpカットオフを抑えてリードの抜けを優先",
            },
        },
        {
            "id": "cobalt_overdrive",
            "title": "Cobalt Overdrive",
            "slug": "cobalt_overdrive",
            "archetype_id": "classic_uplifting",
            "scene": "深海の青から一気に水面の光へ突き抜ける上昇",
            "emotion": "圧力の解放とピークタイムの爆発力",
            "reference_method": "90年代ジャーマントランス流のタイトな16分ローリングベースと第2ドロップのオクターブリフト",
            "design_directives": {
                "preferred_keys": ["Dm", "Fm"],
                "preferred_bpm": 140,
                "arrangement_plan_id": "double_drop_144",
                "chord_progression_id": "classic_vi_iv_i_v",
                "rhythm_pattern_mode": "offbeat_open_ride",
                "lead_motif_style": "ascending_climb",
                "arp_cutoff_offset": 3,
                "design_rationale": "Dm/Fmの厚みとdouble_drop_144で第2ドロップのオクターブリフトを最大化",
            },
        },
    ],
    "piano_anthem": [
        {
            "id": "glass_cathedral",
            "title": "Glass Cathedral",
            "slug": "glass_cathedral",
            "archetype_id": "piano_anthem",
            "scene": "ステンドグラス越しに朝日が差し込む無人の大聖堂",
            "emotion": "祈りのような切なさと荘厳な解放",
            "reference_method": "Binary Finary / Dutch Force流の3段ブレイクピアノ提示からFat Sawへの受け渡し作法",
            "design_directives": {
                "preferred_keys": ["Am", "Dm"],
                "preferred_bpm": 138,
                "arrangement_plan_id": "progressive_anthem_120",
                "chord_progression_id": "emotional_vi_iii_vii_iv",
                "rhythm_pattern_mode": "offbeat_open_ride",
                "lead_motif_style": "call_response_space",
                "arp_cutoff_offset": -2,
                "design_rationale": "vi-III-VII-IVの哀愁進行とcall_response_spaceでピアノとリードの対話を際立たせる",
            },
        },
        {
            "id": "velvet_afterglow",
            "title": "Velvet Afterglow",
            "slug": "velvet_afterglow",
            "archetype_id": "piano_anthem",
            "scene": "祭りの後の静かな海岸線に残る残響と余韻",
            "emotion": "ノスタルジーと温かい充足感",
            "reference_method": "3-3-2リズムのピアノ終端変化と滑らかなビルドアップ・カットオフ上昇作法",
            "design_directives": {
                "preferred_keys": ["Fm", "Gm"],
                "preferred_bpm": 138,
                "arrangement_plan_id": "double_drop_144",
                "chord_progression_id": "classic_vi_iv_i_v",
                "rhythm_pattern_mode": "classic_16th_drive",
                "lead_motif_style": "arch_phrase_gap",
                "arp_cutoff_offset": 0,
                "design_rationale": "Fm/Gmの温かい響きにclassic_vi_iv_i_vを合わせ、余韻のあるアーチ型フレーズを構築",
            },
        },
        {
            "id": "ivory_constellation",
            "title": "Ivory Constellation",
            "slug": "ivory_constellation",
            "archetype_id": "piano_anthem",
            "scene": "冬晴れの夜空に星座をなぞるピアノの打鍵",
            "emotion": "澄み切った感傷と希望への跳躍",
            "reference_method": "高域の余白を保ったピアノアルペジオとドロップ頭でのFat Saw一斉解放作法",
            "design_directives": {
                "preferred_keys": ["Am", "Gm"],
                "preferred_bpm": 140,
                "arrangement_plan_id": "progressive_anthem_120",
                "chord_progression_id": "emotional_vi_iii_vii_iv",
                "rhythm_pattern_mode": "offbeat_open_ride",
                "lead_motif_style": "arch_phrase_gap",
                "arp_cutoff_offset": 2,
                "design_rationale": "140BPMの推進力に乗せた哀愁進行とarch_phrase_gapでブレイクからドロップへの落差を強調",
            },
        },
        {
            "id": "amber_requiem",
            "title": "Amber Requiem",
            "slug": "amber_requiem",
            "archetype_id": "piano_anthem",
            "scene": "琥珀色の街灯が灯る雨上がりの石畳",
            "emotion": "深い追憶から前を向く静かな力強さ",
            "reference_method": "ブレイク3段階展開と5度アクセントArpによる感情の積み上げ作法",
            "design_directives": {
                "preferred_keys": ["Dm", "Fm"],
                "preferred_bpm": 138,
                "arrangement_plan_id": "double_drop_144",
                "chord_progression_id": "classic_vi_iv_i_v",
                "rhythm_pattern_mode": "offbeat_open_ride",
                "lead_motif_style": "call_response_space",
                "arp_cutoff_offset": -3,
                "design_rationale": "Dm/Fmの落ち着いた帯域でピアノとSub Leadの掛け合いを重視したアンセム構成",
            },
        },
    ],
    "deadline_style": [
        {
            "id": "neon_telemetry",
            "title": "Neon Telemetry",
            "slug": "neon_telemetry",
            "archetype_id": "deadline_style",
            "scene": "深夜の管制室に点滅する幾何学的なネオン信号",
            "emotion": "研ぎ澄まされた集中とストイックな快感",
            "reference_method": "Dutch Force - Deadline流の疎な高域ピーク音配置とタイトな16分ゲート作法",
            "design_directives": {
                "preferred_keys": ["Dm", "Am"],
                "preferred_bpm": 140,
                "arrangement_plan_id": "classic_extended_128",
                "chord_progression_id": "driving_i_iv_vi_v",
                "rhythm_pattern_mode": "classic_16th_drive",
                "lead_motif_style": "syncopated_stab_hook",
                "arp_cutoff_offset": -4,
                "design_rationale": "driving_i_iv_vi_vとsyncopated_stab_hookでキレのある16分ゲートと高域ピークの希少性を両立",
            },
        },
        {
            "id": "razor_meridian",
            "title": "Razor Meridian",
            "slug": "razor_meridian",
            "archetype_id": "deadline_style",
            "scene": "鋭利なレーザーが交差する無音地帯の境界線",
            "emotion": "緊張感と精密機械のような推進力",
            "reference_method": "4音モチーフのアンカー上昇と8拍サステインPadによる対比作法",
            "design_directives": {
                "preferred_keys": ["Gm", "Fm"],
                "preferred_bpm": 138,
                "arrangement_plan_id": "radio_punch_112",
                "chord_progression_id": "euphoric_i_vii_vi_vii",
                "rhythm_pattern_mode": "syncopated_tribal_perc",
                "lead_motif_style": "syncopated_stab_hook",
                "arp_cutoff_offset": -2,
                "design_rationale": "radio_punch_112の凝縮構成にシンコペーション打楽器とスタブフックを配置し緊張感を維持",
            },
        },
        {
            "id": "chrome_pulse",
            "title": "Chrome Pulse",
            "slug": "chrome_pulse",
            "archetype_id": "deadline_style",
            "scene": "金属質のトンネルを一定の鼓動で抜ける都市列車",
            "emotion": "クールな高揚と揺るぎないビートへの没入",
            "reference_method": "Deadline流の2音dyad意識とタイトなフィルタースナップ作法",
            "design_directives": {
                "preferred_keys": ["Am", "Fm"],
                "preferred_bpm": 140,
                "arrangement_plan_id": "classic_extended_128",
                "chord_progression_id": "driving_i_iv_vi_v",
                "rhythm_pattern_mode": "classic_16th_drive",
                "lead_motif_style": "arch_phrase_gap",
                "arp_cutoff_offset": 0,
                "design_rationale": "140BPMの16thドライブ上で音数を絞ったarch_phrase_gapが鋭く鳴る設計",
            },
        },
        {
            "id": "obsidian_vector",
            "title": "Obsidian Vector",
            "slug": "obsidian_vector",
            "archetype_id": "deadline_style",
            "scene": "黒曜石の空間を一本の光線ベクトルが貫く瞬間",
            "emotion": "暗闇を切り裂く鋭さとカタルシス",
            "reference_method": "低域のタイトなドライブ感と高域リードの余白を残す配置作法",
            "design_directives": {
                "preferred_keys": ["Fm", "Dm"],
                "preferred_bpm": 138,
                "arrangement_plan_id": "radio_punch_112",
                "chord_progression_id": "euphoric_i_vii_vi_vii",
                "rhythm_pattern_mode": "syncopated_tribal_perc",
                "lead_motif_style": "arch_phrase_gap",
                "arp_cutoff_offset": -3,
                "design_rationale": "Fm/Dmの深いトーンでArpカットオフを抑え、シンコペーション打楽器とリードの対比を強調",
            },
        },
    ],
    "progressive_build": [
        {
            "id": "tidal_monolith",
            "title": "Tidal Monolith",
            "slug": "tidal_monolith",
            "archetype_id": "progressive_build",
            "scene": "満ち潮の海にそびえる巨大なモノリスとゆっくり迫る霧",
            "emotion": "じわじわと高まる期待と壮大なスケール感",
            "reference_method": "Rank 1 - Airwave流の長尺レイヤー追加とRootless転回Padの展開作法",
            "design_directives": {
                "preferred_keys": ["Am", "Gm"],
                "preferred_bpm": 138,
                "arrangement_plan_id": "progressive_anthem_120",
                "chord_progression_id": "euphoric_i_vii_vi_vii",
                "rhythm_pattern_mode": "offbeat_open_ride",
                "lead_motif_style": "ascending_climb",
                "arp_cutoff_offset": 0,
                "design_rationale": "progressive_anthem_120の長尺展開にRootless Padと段階的上昇モチーフを組み合わせ",
            },
        },
        {
            "id": "stratosphere_drift",
            "title": "Stratosphere Drift",
            "slug": "stratosphere_drift",
            "archetype_id": "progressive_build",
            "scene": "成層圏の気流に乗って無重力で滑空する長距離飛行",
            "emotion": "浮遊感と時間の感覚が溶ける没入感",
            "reference_method": "Gouryella / Airwave流の忍耐強いフィルタースウィープとDrop2オクターブArp層作法",
            "design_directives": {
                "preferred_keys": ["Fm", "Am"],
                "preferred_bpm": 138,
                "arrangement_plan_id": "double_drop_144",
                "chord_progression_id": "emotional_vi_iii_vii_iv",
                "rhythm_pattern_mode": "syncopated_tribal_perc",
                "lead_motif_style": "call_response_space",
                "arp_cutoff_offset": 2,
                "design_rationale": "double_drop_144の長尺構成で16小節ごとのレイヤー変化と対話型モチーフをじっくり展開",
            },
        },
        {
            "id": "glacial_current",
            "title": "Glacial Current",
            "slug": "glacial_current",
            "archetype_id": "progressive_build",
            "scene": "氷河の下を流れる深く青い海流のうねり",
            "emotion": "静謐な緊張から巨大な解放へ向かううねり",
            "reference_method": "転回形Padのセクション遷移とHypersawリードの持続的クライマックス作法",
            "design_directives": {
                "preferred_keys": ["Dm", "Gm"],
                "preferred_bpm": 140,
                "arrangement_plan_id": "progressive_anthem_120",
                "chord_progression_id": "emotional_vi_iii_vii_iv",
                "rhythm_pattern_mode": "offbeat_open_ride",
                "lead_motif_style": "ascending_climb",
                "arp_cutoff_offset": -1,
                "design_rationale": "140BPMで海流のようなオフビート推進力を保ちつつ、上昇モチーフで段階的に頂点へ誘導",
            },
        },
        {
            "id": "horizon_architect",
            "title": "Horizon Architect",
            "slug": "horizon_architect",
            "archetype_id": "progressive_build",
            "scene": "夜明けの地平線に光の構造物が組み上がっていく風景",
            "emotion": "構築美と知的で壮大な高揚",
            "reference_method": "5度アクセントArpと段階的パーカッション加算による長尺ビルド作法",
            "design_directives": {
                "preferred_keys": ["Am", "Dm"],
                "preferred_bpm": 138,
                "arrangement_plan_id": "double_drop_144",
                "chord_progression_id": "euphoric_i_vii_vi_vii",
                "rhythm_pattern_mode": "syncopated_tribal_perc",
                "lead_motif_style": "call_response_space",
                "arp_cutoff_offset": 3,
                "design_rationale": "144小節構造でトライバルパーカッションと5度Arpを段階的に重ねる構築的アレンジ",
            },
        },
    ],
    "sparse_anthem": [
        {
            "id": "lunar_echo",
            "title": "Lunar Echo",
            "slug": "lunar_echo",
            "archetype_id": "sparse_anthem",
            "scene": "月明かりの砂漠に響く静かな残響と突然の流星群",
            "emotion": "余白の美しさとDrop2での劇的な解放",
            "reference_method": "Veracocha - Carte Blanche流の疎なグルーヴと3音ポリメトリックArp作法",
            "design_directives": {
                "preferred_keys": ["Am", "Fm"],
                "preferred_bpm": 138,
                "arrangement_plan_id": "classic_extended_128",
                "chord_progression_id": "emotional_vi_iii_vii_iv",
                "rhythm_pattern_mode": "sparse_anthem_groove",
                "lead_motif_style": "call_response_space",
                "arp_cutoff_offset": -2,
                "design_rationale": "sparse_anthem_grooveの余白とcall_response_spaceの呼吸感からDrop2で一気に解放",
            },
        },
        {
            "id": "mirage_corridor",
            "title": "Mirage Corridor",
            "slug": "mirage_corridor",
            "archetype_id": "sparse_anthem",
            "scene": "蜃気楼の回廊を吹き抜ける乾いた風と光の粒",
            "emotion": "神秘的な浮遊感とリズムの跳ね",
            "reference_method": "休符を活かしたプラックリードとDrop2での16分クライマックス対比作法",
            "design_directives": {
                "preferred_keys": ["Dm", "Gm"],
                "preferred_bpm": 140,
                "arrangement_plan_id": "radio_punch_112",
                "chord_progression_id": "driving_i_iv_vi_v",
                "rhythm_pattern_mode": "syncopated_tribal_perc",
                "lead_motif_style": "syncopated_stab_hook",
                "arp_cutoff_offset": 1,
                "design_rationale": "140BPMのcompact構成にシンコペーション打楽器とプラックの跳ねを合わせた対比設計",
            },
        },
        {
            "id": "zephyr_cataclysm",
            "title": "Zephyr Cataclysm",
            "slug": "zephyr_cataclysm",
            "archetype_id": "sparse_anthem",
            "scene": "静かな西風が一瞬で嵐の祝祭へと変わる転換点",
            "emotion": "静寂と爆発のコントラストが生むカタルシス",
            "reference_method": "Carte Blanche / Airwave流の3-3-2終端変化と疎密コントラスト作法",
            "design_directives": {
                "preferred_keys": ["Gm", "Am"],
                "preferred_bpm": 138,
                "arrangement_plan_id": "classic_extended_128",
                "chord_progression_id": "driving_i_iv_vi_v",
                "rhythm_pattern_mode": "sparse_anthem_groove",
                "lead_motif_style": "syncopated_stab_hook",
                "arp_cutoff_offset": 0,
                "design_rationale": "sparse_anthem_grooveの静かな導入からdriving進行のDrop2クライマックスへ劇的に転換",
            },
        },
        {
            "id": "prism_silence",
            "title": "Prism Silence",
            "slug": "prism_silence",
            "archetype_id": "sparse_anthem",
            "scene": "無音の空間でプリズムが虹色に光を分光する瞬間",
            "emotion": "繊細な静けさと透き通った歓喜",
            "reference_method": "3音ポリメトリックArpと休符の多いコール＆レスポンス作法",
            "design_directives": {
                "preferred_keys": ["Fm", "Dm"],
                "preferred_bpm": 138,
                "arrangement_plan_id": "radio_punch_112",
                "chord_progression_id": "emotional_vi_iii_vii_iv",
                "rhythm_pattern_mode": "sparse_anthem_groove",
                "lead_motif_style": "call_response_space",
                "arp_cutoff_offset": -3,
                "design_rationale": "Fm/Dmの深い空間に哀愁進行とcall_response_spaceを置き、音の隙間を際立たせる",
            },
        },
    ],
}

_CR_SUFFIX_RE = re.compile(r"^(?P<song>.+?)_cr_(?P<rest>.+_t\d{2}(?:_r\d+)?(?:_[a-zA-Z0-9]+)?)$")


def extract_cr_suffix(filename_or_stem: str) -> tuple[str, str]:
    """Split '<song>_cr_<rest>_tNN...' into (song_slug, cr_suffix) for format-agnostic compatibility."""
    stem = filename_or_stem
    for ext in (".flp", ".json", "_report.md", ".mid", ".wav"):
        if stem.endswith(ext):
            stem = stem[: -len(ext)]
            break
    m = _CR_SUFFIX_RE.match(stem)
    if m:
        return m.group("song"), f"_cr_{m.group('rest')}"
    return stem, ""


def select_track_concept(
    archetype_id: str,
    seed: int,
    exclude_concepts: set[str] | list[str] | None = None,
    prev_concept: str | None = None,
    explicit_concept_id: str | None = None,
) -> tuple[dict[str, Any], str]:
    """Select a track concept for the given archetype, avoiding batch/consecutive repeats."""
    candidates = ARCHETYPE_CONCEPTS.get(archetype_id) or ARCHETYPE_CONCEPTS["classic_uplifting"]
    if explicit_concept_id:
        for c in candidates:
            if c["id"] == explicit_concept_id:
                return copy.deepcopy(c), f"explicit concept_id={explicit_concept_id}"
        for pool in ARCHETYPE_CONCEPTS.values():
            for c in pool:
                if c["id"] == explicit_concept_id:
                    return copy.deepcopy(c), f"explicit concept_id={explicit_concept_id}"

    excluded = set(exclude_concepts or ())
    if prev_concept:
        excluded.add(prev_concept)

    pool = [c for c in candidates if c["id"] not in excluded]
    if not pool and prev_concept:
        pool = [c for c in candidates if c["id"] != prev_concept]
    if not pool:
        pool = list(candidates)

    rng = random.Random(seed ^ 0x4C3B2A19)
    chosen = copy.deepcopy(rng.choice(pool))
    avoid_note = f", avoided={sorted(excluded)}" if excluded else ""
    return chosen, f"seed-selected (seed={seed}, archetype={archetype_id}{avoid_note}) -> {chosen['id']}"
