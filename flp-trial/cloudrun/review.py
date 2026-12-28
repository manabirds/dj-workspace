"""Generate verification report Markdown for generated FLP tracks."""
from __future__ import annotations

import datetime
from typing import Any


def build_report_md(
    track_name: str,
    project_json: dict[str, Any],
    validation: dict[str, Any],
    source_mode: str,
    report_meta: dict[str, Any] | None = None,
) -> str:
    """Create a concise Markdown verification report."""
    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).strftime("%Y-%m-%d %H:%M:%S JST")
    meta = project_json.get("meta", {})
    channels = project_json.get("channels", [])
    patterns = project_json.get("patterns", [])
    arrangement = project_json.get("arrangement", [])
    stats = validation.get("stats", {})
    rm = report_meta or {}

    status = "PASS (Invalid data 無し)" if validation.get("valid") else "FAIL"
    manifest_sha = rm.get("manifest_sha256", rm.get("manifest_sha256_12", "unknown"))
    manifest_source = rm.get("manifest_source", "bundled_fallback")
    manifest_version = rm.get("manifest_version", "unknown")
    manifest_commit = rm.get("manifest_commit", "unknown")
    manifest_fallback_reason = rm.get("manifest_fallback_reason", "none")
    manifest_trace_str = (
        f"v{manifest_version} "
        f"(source={manifest_source}, "
        f"sha256={manifest_sha}, "
        f"match={rm.get('manifest_match', 'UNSPECIFIED')}, "
        f"commit={manifest_commit}, "
        f"fallback_reason={manifest_fallback_reason})"
    )
    dedup_str = rm.get("dedup_status", "UNKNOWN")
    if rm.get("dedup_reason"):
        dedup_str += f" ({rm['dedup_reason']})"

    diff = rm.get("note_diff", {})
    diff_str = f"pitch={diff.get('pitch', 'n/a')}, start={diff.get('start', 'n/a')}, duration={diff.get('duration', 'n/a')}"
    seed_raw = rm.get("seed_raw", rm.get("seed", "unknown"))
    seed_int32 = rm.get("seed_int32", (int(seed_raw) & 0x7FFFFFFF) if str(seed_raw).isdigit() else "unknown")

    meta_bpm = float(meta.get("bpm", 0))
    flp_bpm = float(stats.get("bpm", 0))
    tempos = stats.get("tempos", [flp_bpm])
    tempo_indices = stats.get("tempo_indices", [])
    tempo_consistent = bool(stats.get("tempo_consistent", False))
    bpm_ok = tempo_consistent and len(tempos) == 1 and abs(meta_bpm - flp_bpm) < 0.1
    audio_clips = project_json.get("arrangement", {}).get("audio_clips", [])
    automation_clips = project_json.get("automation_clips", [])
    expected_total_channels = len(channels) + len(audio_clips) + len(automation_clips)
    actual_ch = int(stats.get("channels", 0))
    ch_ok = actual_ch >= len(channels) and expected_total_channels >= len(channels)
    kc = rm.get("key_check", {})
    key_ok = bool(kc.get("pass", True))
    snare_ok = rm.get("break_single_snare_count", 0) == 0
    piano_ok = not bool(rm.get("piano_summary", {}).get("in_outro", False))
    piano_ov = rm.get("piano_overlap", {})
    piano_ov_ok = bool(piano_ov.get("pass", True)) if piano_ov else True
    lead_cr = rm.get("lead_call_response", {})
    lead_cr_ok = bool(lead_cr.get("sub_pass", True)) if lead_cr else True
    drop_tr = rm.get("drop_transition", {})
    drop_tr_ok = bool(drop_tr.get("pass", True)) if drop_tr else True
    div_check = rm.get("diversity_check", {})
    div_identical = bool(div_check.get("identical_to_previous") or div_check.get("identical_to_any"))
    is_bp_mode = bool(rm.get("is_blueprint_mode", meta.get("is_blueprint_mode", False)))
    bp_match = rm.get("blueprint_flp_match", {})
    bp_match_ok = bool(bp_match.get("pass", True)) if (is_bp_mode and bp_match) else True
    midi_val = rm.get("midi_validation", {})
    midi_val_ok = bool(midi_val.get("valid", True)) if midi_val else True
    midi_flp_diff = rm.get("midi_flp_diff", {})
    midi_flp_diff_ok = bool(midi_flp_diff.get("pass", True)) if midi_flp_diff else True
    flp_skipped = bool(rm.get("flp_skipped", False))
    playlist_mixed_tracks = stats.get("playlist_mixed_tracks", [])
    playlist_track_ok = len(playlist_mixed_tracks) == 0
    lead_reverb_ok = bool(stats.get("lead_reverb_pass", True))
    piano_sum_pre = rm.get("piano_summary", {})
    piano_consec_ok = bool(piano_sum_pre.get("consecutive_pass", True)) if "consecutive_pass" in piano_sum_pre else True
    arp_m = rm.get("arp_metrics", {})
    arp_dur_ok = bool(arp_m.get("dur_non_uniform", True)) if arp_m else True

    if not midi_val_ok or flp_skipped:
        status = "FAIL (MIDI段階検証FAILのためFLP変換スキップ)"
    elif not midi_flp_diff_ok:
        status = "FAIL (MIDI/FLP音符不一致)"
    elif not playlist_track_ok:
        status = "FAIL (Playlist同一Track音色混在を検出)"
    elif not lead_reverb_ok:
        status = "FAIL (Lead Reverb Mix上限超過)"
    elif not bpm_ok or not ch_ok or not key_ok or not snare_ok or not piano_ok or not piano_ov_ok or not lead_cr_ok or not drop_tr_ok or not bp_match_ok or not piano_consec_ok or not arp_dur_ok:
        status = "FAIL (meta/FLP不一致または品質基準違反)"
    elif div_identical:
        status = "WARN / FAIL (構成または組み合わせ完全一致を検出)"

    key_str = f"key={kc.get('key', meta.get('key', '?'))} (in_scale={kc.get('in_scale_pct', 'n/a')}%, sub_root={kc.get('sub_has_root', 'n/a')}, {'PASS' if key_ok else 'FAIL'})"

    m_metrics = rm.get("manifest_metrics", {})
    manifest_ok_str = (
        f"kick_vel={m_metrics.get('kick_vel_mean', 'n/a')} (127: {'○' if m_metrics.get('kick_ok') else '×'}), "
        f"mid_vel={m_metrics.get('mid_vel_mean', 'n/a')} (94-112: {'○' if m_metrics.get('mid_ok') else '×'}), "
        f"sub_vel={m_metrics.get('sub_vel_mean', 'n/a')} (114: {'○' if m_metrics.get('sub_ok') else '×'}), "
        f"arp_cutoff={m_metrics.get('arp_cutoff_mean', 'n/a')} (140-175: {'○' if m_metrics.get('arp_ok') else '×'})"
    )

    sample_total = int(stats.get("samples_total", 0))
    sample_missing = int(stats.get("samples_missing", 0))
    sample_ok = bool(stats.get("sample_check_pass", sample_missing == 0))
    sample_str = f"参照={sample_total}件 / 欠落={sample_missing}件 ({'PASS' if sample_ok else 'FAIL'})"

    mode_tag = (
        "設計図方式 (blueprint_v1)"
        if is_bp_mode
        else ("非設計図方式 / fallback" if "fallback" in source_mode.lower() else "現行方式 / legacy")
    )
    track_title = str(rm.get("track_title") or meta.get("title") or track_name)
    concept_id = str(rm.get("concept_id") or meta.get("concept_id") or "unknown")
    concept_scene = str(rm.get("concept_scene") or meta.get("concept_scene") or "n/a")
    concept_emotion = str(rm.get("concept_emotion") or meta.get("concept_emotion") or "n/a")
    concept_ref = str(rm.get("concept_reference_method") or meta.get("concept_reference_method") or "n/a")
    concept_rationale = str(rm.get("concept_design_rationale") or meta.get("concept_design_rationale") or "n/a")
    arch_id = str(rm.get("arrangement_archetype_id") or meta.get("arrangement_archetype_id") or "unknown")
    arch_name = str(rm.get("arrangement_archetype_name") or meta.get("arrangement_archetype_name") or "unknown")
    applied_rules = rm.get("manifest_rules_applied") or meta.get("manifest_rules_applied") or {}
    confirmed_rules = applied_rules.get("confirmed", []) if isinstance(applied_rules, dict) else []
    trial_rules = applied_rules.get("trial", []) if isinstance(applied_rules, dict) else []
    applied_rules_str = (
        f"confirmed={confirmed_rules} / trial={trial_rules}"
        if (confirmed_rules or trial_rules)
        else "n/a"
    )

    lines = [
        f"# 検証レポート: {track_name}",
        "",
        f"- **生成日時**: {now}",
        f"- **実行ID (Execution ID)**: `{rm.get('execution_id', 'unknown')}` (batch_id=`{rm.get('batch_id', 'unknown')}`)",
        f"- **曲名 (Track Title)**: **{track_title}**",
        f"- **コンセプト**: `{concept_id}` | 情景: {concept_scene} / 感情: {concept_emotion} / 参照作法: {concept_ref}",
        f"- **コンセプト設計反映**: {concept_rationale}",
        f"- **編曲タイプ (Archetype)**: `{arch_id}` ({arch_name})",
        f"- **適用Manifestルールキー**: {applied_rules_str}",
        f"- **対象FLP**: `{rm.get('flp_filename', f'{track_name}.flp')}`",
        f"- **生成方式**: {source_mode} [{mode_tag}]",
        f"- **fallback_reason**: {rm.get('fallback_reason') or 'none'}",
        f"- **Manifest証跡**: {manifest_trace_str}",
        f"- **manifest_source**: {manifest_source}",
        f"- **manifest_version**: {manifest_version}",
        f"- **manifest_commit**: {manifest_commit}",
        f"- **manifest_sha256**: {manifest_sha}",
        f"- **manifest_fallback_reason**: {manifest_fallback_reason}",
        f"- **Seed**: `raw={seed_raw} / int32={seed_int32}`",
        f"- **FLP MD5**: `{rm.get('flp_md5', 'unknown')}`",
        f"- **Dedup**: {dedup_str}",
        f"- **実差分件数**: {diff_str}",
        f"- **meta/FLP BPM一致**: meta={meta_bpm} / FLP={flp_bpm} (EID156={len(tempos)}件 values={tempos} idx={tempo_indices}, {'PASS' if bpm_ok else 'FAIL'})",
        f"- **meta/FLP Key一致**: {key_str}",
        f"- **Channels JSON/FLP実体**: JSON={len(channels)} (+AudioClip={len(audio_clips)}, +AutoClip={len(automation_clips)}, 計{expected_total_channels}) / FLP={stats.get('channels', 0)} ({'PASS' if ch_ok else 'FAIL'})",
        f"- **サンプル素材実在検証**: {sample_str}",
        f"- **Manifest基準**: {manifest_ok_str}",
        f"- **ドラム役割別音数 (rhythm={rm.get('rhythm_pattern_mode', meta.get('rhythm_pattern_mode', 'n/a'))})**: kick={rm.get('drum_roles', {}).get('kick', 'n/a')} ({rm.get('drum_roles', {}).get('kick_channel', 'n/a')}, vel={rm.get('drum_roles', {}).get('kick_vel', 'n/a')}), snare_clap={rm.get('drum_roles', {}).get('snare_clap', 'n/a')} ({rm.get('drum_roles', {}).get('snare_clap_pct', 'n/a')}%), hat={rm.get('drum_roles', {}).get('hat', 'n/a')} ({rm.get('drum_roles', {}).get('hat_pct', 'n/a')}%), other_perc={rm.get('drum_roles', {}).get('other_perc', 'n/a')} ({rm.get('drum_roles', {}).get('other_perc_pct', 'n/a')}%)",
        f"- **Leadリバーブ設定**: {rm.get('lead_reverb_setting', 'n/a')}",
        f"- **state_store_uri**: `{rm.get('state_store_uri', 'unknown')}`",
        f"- **ステータス**: **{status}**",
        f"- **BPM / Key**: {meta.get('bpm', 138)} / {meta.get('key', 'Am')}",
        f"- **ファイルサイズ**: {validation.get('size_bytes', 0):,} bytes",
    ]
    if rm.get("state_warning"):
        lines.append(f"- **State警告**: {rm['state_warning']}")
    lines.extend([
        "",
        "## FLP バイナリ検証結果",
        f"- **Channels**: {stats.get('channels', 0)} (JSON定義: {len(channels)})",
        f"- **Patterns**: {stats.get('patterns', 0)} (JSON定義: {len(patterns)})",
        f"- **Total Notes (`event 224`)**: {stats.get('notes', 0)}",
        f"- **Playlist Clips (`event 233`)**: {stats.get('playlist_clips', 0)} (Arrangement: {len(arrangement)})",
        f"- **Total Events**: {stats.get('total_events', 0)}",
    ])

    if validation.get("errors"):
        lines.append("")
        lines.append("### Errors")
        for err in validation["errors"]:
            lines.append(f"- {err}")

    if validation.get("warnings"):
        lines.append("")
        lines.append("### Warnings")
        for w in validation["warnings"]:
            lines.append(f"- {w}")

    lrm = rm.get("lead_role_metrics", {})
    lrm_channels = lrm.get("channels", {})
    piano_sum = rm.get("piano_summary", {})
    snare_cnt = rm.get("break_single_snare_count", "n/a")

    c_main = lrm_channels.get("ch_lead1", {})
    c_sub = lrm_channels.get("ch_lead2", {})
    c_acc = lrm_channels.get("ch_lead3", {})
    main_cnt = int(c_main.get("note_count", 0) or 0)
    sub_cnt = int(c_sub.get("note_count", 0) or 0)
    acc_cnt = int(c_acc.get("note_count", 0) or 0)
    main_rng = f"{c_main.get('midi_min', 0)}-{c_main.get('midi_max', 0)}" if main_cnt else "-"
    sub_rng = f"{c_sub.get('midi_min', 0)}-{c_sub.get('midi_max', 0)}" if sub_cnt else "-"
    acc_rng = f"{c_acc.get('midi_min', 0)}-{c_acc.get('midi_max', 0)}" if acc_cnt else "-"
    lead_split_issues: list[str] = []
    if main_cnt == 0:
        lead_split_issues.append("Main Lead 0 notes")
    elif sub_cnt > 0 and int(c_sub.get("midi_max", 0)) < int(c_main.get("midi_min", 0)):
        lead_split_issues.append(f"Sub Lead ({sub_rng}) strictly below Main Lead ({main_rng})")
    if 0 < acc_cnt < 16:
        lead_split_issues.append(f"Lead Accent sparse ({acc_cnt} notes < 16)")
    lead_consistency_ok = len(lead_split_issues) == 0

    arp_sec_dens = arp_m.get("section_density", {}) if arp_m else {}
    arp_sec_str = ", ".join(
        f"{k}={v.get('notes_per_bar', 0)}/bar ({v.get('notes', 0)} notes/{v.get('bars', 0)}b, 16th={v.get('sixteenth_ratio_pct', 0)}%)"
        for k, v in arp_sec_dens.items()
    ) or "n/a"
    lines.extend([
        "",
        "## リード役割分離 & 配置検証",
        f"- **Main Lead 音色選択**: `{rm.get('main_lead_timbre', 'n/a')}` (`{rm.get('main_lead_preset', 'n/a')}`, sustain_synth={bool((rm.get('drop_lead_piano_balance') or {}).get('lead_sustain_synth', 'pluck' not in str(rm.get('main_lead_preset', '')).lower()))})",
        f"- **音色選択理由**: {rm.get('main_lead_timbre_reason', 'n/a')}",
        f"- **リード音域分割なし / フレーズ一貫性**: {'PASS' if lead_consistency_ok else 'FAIL (' + '; '.join(lead_split_issues) + ')'}",
        f"  - `ch_lead1` (**Main Lead / 主旋律・単一チャンネル完結**): {main_cnt} notes, preset=`{c_main.get('preset', '')}`, MIDI `{main_rng}`, role=`{c_main.get('role', 'main_lead')}`",
        f"  - `ch_lead2` (**Sub Lead / 独立カウンター・応答フレーズ**): {sub_cnt} notes, preset=`{c_sub.get('preset', '')}`, MIDI `{sub_rng}`, role=`{c_sub.get('role', 'sub_lead')}`",
        f"  - `ch_lead3` (**Lead Accent / 単発アクセント禁止**): {acc_cnt} notes, preset=`{c_acc.get('preset', '')}`, MIDI `{acc_rng}`, role=`{c_acc.get('role', 'lead_accent')}`",
        f"- **リード+Arp 同時発音最大**: {lrm.get('max_simultaneous_voices', 'n/a')} voices / 同時velocity合計最大: {lrm.get('max_simultaneous_vel_sum', 'n/a')}",
        f"- **ピアノ出現区間**: {piano_sum.get('section_str', 'n/a')} (Outro混入={piano_sum.get('in_outro', 'n/a')})",
        f"- **ピアノ同一音高最大連続回数 (実測/上限<=4)**: {'PASS' if piano_consec_ok else 'FAIL'} (top_pitch={piano_sum.get('max_consecutive_top_pitch', 'n/a')}, any_pitch={piano_sum.get('max_consecutive_any_pitch', 'n/a')})",
        f"- **Arp型名・現行パラメータ (未変更・切り分け用)**: `{arp_m.get('arp_pattern_name', 'n/a')}` (chord_sway={arp_m.get('chord_sway', 'n/a')}, dur={arp_m.get('dur_min', 0)}..{arp_m.get('dur_max', 0)} avg={arp_m.get('dur_avg', 0)}, unique_durs={arp_m.get('dur_unique_count', 0)}, cutoff_base={arp_m.get('cutoff_base', m_metrics.get('arp_cutoff_mean', 'n/a'))}/mean={arp_m.get('cutoff_mean', m_metrics.get('arp_cutoff_mean', 'n/a'))}, {'PASS' if arp_dur_ok else 'FAIL'})",
        f"- **Arpセクション別密度 (実測)**: {arp_sec_str}",
        f"- **ブレイク時単発スネア検出**: {snare_cnt}件 ({'PASS' if snare_cnt == 0 else 'FAIL'})",
        f"- **Kick 現行パラメータ (未変更・切り分け用)**: {rm.get('kick_change_summary', 'n/a')} (notes={rm.get('drum_roles', {}).get('kick', 'n/a')})",
    ])
    dlpb = rm.get("drop_lead_piano_balance") or {}
    if piano_ov or lead_cr or drop_tr or dlpb:
        lines.extend([
            "",
            "## ドロップ演出 & ピアノ分離 & 掛け合い検証",
        ])
        if dlpb:
            lines.append(
                f"- **ドロップ区間 Lead vs Piano 音域・音量バランス**: "
                f"Lead(vol={dlpb.get('lead_mixer_volume', 'n/a')}, range=`{dlpb.get('drop_lead_midi_range', '-')}`, vel_avg={dlpb.get('drop_lead_vel_avg', 0)}, notes={dlpb.get('drop_lead_notes', 0)}) / "
                f"Piano(vol={dlpb.get('piano_mixer_volume', 'n/a')}, ducking={dlpb.get('piano_drop_ducking_db', -6.0)}dB, drop_notes={dlpb.get('drop_piano_notes', 0)}) / "
                f"音量比={dlpb.get('lead_vs_piano_vol_ratio', 'n/a')}x ({'PASS' if dlpb.get('pass') else 'FAIL'})"
            )
        if piano_ov:
            lines.append(
                f"- **Main Piano / Break Piano 同時発音区間**: {piano_ov.get('simultaneous_bars_count', 'n/a')}小節 "
                f"(Main={piano_ov.get('main_lead_bars_count', 0)}b / Break={piano_ov.get('piano_bars_count', 0)}b, "
                f"{'PASS' if piano_ov.get('pass') else 'FAIL'})"
            )
        if lead_cr:
            lines.append(
                f"- **Sub Lead (ch_lead2) と Main Lead (ch_lead1) の重複割合**: "
                f"時間ベース={lead_cr.get('sub_overlap_time_pct', 'n/a')}% / "
                f"ノートベース={lead_cr.get('sub_overlap_note_pct', 'n/a')}% "
                f"({lead_cr.get('sub_overlap_notes', 0)}/{lead_cr.get('sub_lead_notes', 0)} notes, "
                f"< 50%: {'PASS' if lead_cr.get('sub_pass') else 'FAIL'})"
            )
            lines.append(
                f"- **Lead Accent (ch_lead3) と Main Lead の重複割合**: "
                f"時間ベース={lead_cr.get('accent_overlap_time_pct', 'n/a')}% "
                f"({lead_cr.get('accent_overlap_notes', 0)}/{lead_cr.get('accent_notes', 0)} notes)"
            )
        if drop_tr:
            lines.append(
                f"- **ドロップ頭 (bar {drop_tr.get('drop_start_bar', '?')}) vs 直前8小節 (bars {drop_tr.get('pre_bars_range', '?')})**: "
                f"変化要素={drop_tr.get('changed_elements', [])} ({'PASS' if drop_tr.get('pass') else 'FAIL'})"
            )
            lines.append(
                f"  - Main Lead音数: 直前8小節={drop_tr.get('pre_8bar_main_lead_notes', 0)} -> "
                f"ドロップ頭1小節={drop_tr.get('drop_head_main_lead_notes', 0)} (ドロップ前半8小節={drop_tr.get('drop_8bar_main_lead_notes', 0)})"
            )
            lines.append(
                f"  - ドラム音数/小節: 直前8小節平均={drop_tr.get('pre_8bar_drum_avg_per_bar', 0)} -> "
                f"ドロップ頭1小節={drop_tr.get('drop_head_drum_notes', 0)} "
                f"(Kick: {drop_tr.get('pre_8bar_kick_avg_per_bar', 0)} -> {drop_tr.get('drop_head_kick_notes', 0)})"
            )
            lines.append(
                f"  - ビルド終端空白 (bar {int(drop_tr.get('drop_start_bar', 49)) - 1} 後半2拍): "
                f"{drop_tr.get('buildup_tail_2beat_notes', 'n/a')} notes"
            )
    auto_details = stats.get("automation_clip_details", [])
    auto_str = (
        ", ".join(
            f"{a['name']}(pts={a['points_count']}, val={a['min_value']}..{a['max_value']})"
            for a in auto_details
        )
        if auto_details
        else "none"
    )
    rev_max_val = stats.get("lead_reverb_max_value")
    rev_cap = rm.get("lead_reverb_max_limit", stats.get("lead_reverb_cap", 0.50))
    rev_drop_cap = rm.get("lead_reverb_drop_max_limit", 0.35)
    rev_cap_str = (
        f"実測 max={rev_max_val} (設定上限={rev_cap}, ドロップ上限={rev_drop_cap}, {'PASS' if lead_reverb_ok else 'FAIL'})"
        if rev_max_val is not None
        else f"n/a (設定上限={rev_cap}, ドロップ上限={rev_drop_cap})"
    )
    mixer_fx_map = stats.get("mixer_fx_by_insert", {})
    lead_fx_actual = mixer_fx_map.get(1) or mixer_fx_map.get("1") or []
    tfx = rm.get("transition_fx") or meta.get("transition_fx") or {}
    rev_bars = tfx.get("reverse_cymbal_bars", [])
    imp_bars = tfx.get("drop_impact_bars", [])
    dk_bars = tfx.get("drop_kick_bars", [])
    piano_sp = rm.get("piano_spatial") or meta.get("piano_spatial") or {}
    piano_rev_flp_max = stats.get("piano_reverb_max_value")
    piano_rev_cap = rm.get("piano_reverb_max_limit", stats.get("piano_reverb_cap", piano_sp.get("reverb_wet_cap", 0.34)))
    piano_spatial_str = (
        f"Reverb Wet上限={piano_rev_cap} (break={piano_sp.get('reverb_wet_break', 0.32)}, "
        f"実測max={piano_rev_flp_max if piano_rev_flp_max is not None else piano_sp.get('reverb_wet_measured_max', 0.32)}), "
        f"Ping-Pong Delay={piano_sp.get('delay_time', '3/16')} "
        f"(左右パン分散={piano_sp.get('delay_pan_left_pct', -85)}%..+{piano_sp.get('delay_pan_right_pct', 85)}%, "
        f"feedback={piano_sp.get('delay_feedback', 0.28)}, wet={piano_sp.get('delay_wet', 0.22)})"
    )
    fill_style_str = rm.get("fill_style") or meta.get("fill_style") or ((meta.get("blueprint") or {}).get("rhythm") or {}).get("fill_style") or "snare_roll_build"
    lines.extend([
        "",
        "## シンセリード FX・Automation & トランジションFX検証",
        f"- **FLP実体 Automationクリップ数**: {stats.get('automation_clips', 0)}件 ({auto_str})",
        f"- **Lead Reverb Mix Automation 上限検証**: {rev_cap_str}",
        f"- **ピアノ空間処理設定**: {piano_spatial_str}",
        f"- **ドロップ直前フィルイン型 (Buildup終端8小節)**: `{fill_style_str}` (snare roll音価倍化+vel上昇, 終端2拍空白, リバースシンバル接続={rev_bars or 'none'})",
        f"- **Lead (Insert 1) FLP実体 Mixer FX**: {', '.join(lead_fx_actual) if lead_fx_actual else 'none (JSON定義: ' + ', '.join(next((c.get('fx', []) for c in channels if c.get('id') == 'ch_lead1'), [])) + ')'}",
        f"- **リバースシンバル配置小節**: {rev_bars or 'none'} (`FX Reverse Series.wav`)",
        f"- **ドロップ頭インパクト配置小節**: {imp_bars or 'none'} (`SFX Bass Sweep Drop.wav` + `909 Crash.wav`)",
        f"- **ドロップ頭キック重ね (Drop Kick)**: {dk_bars or 'none'} (`C2` @ beat 0.0 + `ch_kick_dsp`)",
        f"- **トランジションFX素材欠落検証**: {sample_str}",
    ])

    pl_track_map = stats.get("playlist_track_map", [])
    ch_name_to_meta = {str(c.get("name", "")): c for c in channels}
    lines.extend([
        "",
        "## Playlist Track 役割・チャンネル対応表 (FLP実体検証)",
        f"- **同一Track音色混在**: {len(playlist_mixed_tracks)}件 ({'PASS' if playlist_track_ok else 'FAIL'})",
    ])
    if pl_track_map:
        lines.extend([
            "",
            "| Playlist Track | Channel Name | Channel ID / Role | Clip Kind | Clips |",
            "| ---: | :--- | :--- | :--- | ---: |",
        ])
        for row in pl_track_map:
            cnames = ", ".join(row.get("channel_names", [])) or "-"
            first_cname = (row.get("channel_names") or [""])[0]
            ch_meta = ch_name_to_meta.get(first_cname, {})
            cid_role = (
                f"`{ch_meta.get('id', '-')}` / {ch_meta.get('role', '-')}"
                if ch_meta
                else ("automation" if "automation" in row.get("clip_kinds", []) else "audio_fx")
            )
            ckinds = ", ".join(row.get("clip_kinds", []))
            lines.append(
                f"| Track {row['playlist_track']} | {cnames} | {cid_role} | {ckinds} | {row['clip_count']} |"
            )

    vst_routing = rm.get("vst_routing") or meta.get("vst_routing") or {}
    if vst_routing:
        inv_avail = bool(vst_routing.get("inventory_available"))
        inv_reason = vst_routing.get("inventory_reason", "unknown")
        v_count = vst_routing.get("verified_count", 0)
        v_names = ", ".join(vst_routing.get("verified_plugins", [])) or "none"
        lines.extend([
            "",
            "## VSTインベントリ & 動的ルーティング検証",
            f"- **VSTインベントリ状態**: available={inv_avail} (reason=`{inv_reason}`, verified={v_count}件: `{v_names}`)",
        ])
        for r_name, r_info in (vst_routing.get("roles") or {}).items():
            sel = r_info.get("selected_plugin", "n/a")
            src = r_info.get("selected_source", "n/a")
            fb = r_info.get("fallback_used", True)
            fb_reason = r_info.get("fallback_reason") or "none"
            lines.append(
                f"- **VSTルーティング (`{r_name}`)**: `{sel}` (source=`{src}`, fallback=`{fb}`, reason=`{fb_reason}`)"
            )
    if lrm_channels:
        lines.extend([
            "",
            "| Channel | Role | Preset | Notes | Notes/Bar | MIDI Range | Dur (min/avg/max) | Dur Dist (<=0.25 / 0.25-1.0 / >1.0) | Max Poly |",
            "| :--- | :--- | :--- | ---: | ---: | :--- | :--- | :--- | ---: |",
        ])
        for cid, info in lrm_channels.items():
            dur_str = f"{info['dur_min']}/{info['dur_avg']}/{info['dur_max']}"
            dist_str = f"{info['dur_le_025']} / {info['dur_025_100']} / {info['dur_gt_100']}"
            rng_str = f"{info['midi_min']}-{info['midi_max']}" if info['note_count'] else "-"
            lines.append(
                f"| `{cid}` ({info['name']}) | {info['role']} | `{info['preset']}` | {info['note_count']} | {info['notes_per_bar']} | {rng_str} | {dur_str} | {dist_str} | {info['max_poly']} |"
            )

    arr_plan = rm.get("arrangement_plan") or meta.get("arrangement_plan") or {}
    plan_id = arr_plan.get("id", "unknown")
    plan_secs = arr_plan.get("sections", [])
    sec_summary = " -> ".join(f"{s.get('name')}({s.get('bars')}b)" for s in plan_secs) if plan_secs else "n/a"
    sig = rm.get("structure_signature", {})
    ch_bars = sig.get("channel_active_bars", {})
    ch_bars_str = ", ".join(f"{k}={v}b" for k, v in ch_bars.items()) if ch_bars else "n/a"

    arch_id = rm.get("arrangement_archetype_id") or meta.get("arrangement_archetype_id") or "unknown"
    arch_name = rm.get("arrangement_archetype_name") or meta.get("arrangement_archetype_name") or "unknown"
    arch_reason = rm.get("arrangement_archetype_reason") or meta.get("arrangement_archetype_reason") or "n/a"
    lead_profile = rm.get("lead_role_profile") or meta.get("lead_role_profile") or "n/a"
    fx_prof = rm.get("fx_profile") or meta.get("fx_profile") or {}
    fx_prof_str = (
        f"cutoff={fx_prof.get('cutoff_curve', 'n/a')}, "
        f"reverb(base/break/drop)={fx_prof.get('reverb_base', 'n/a')}/{fx_prof.get('reverb_break', 'n/a')}/{fx_prof.get('reverb_drop', 'n/a')}"
        if fx_prof else "n/a"
    )
    m_rules = rm.get("manifest_rules_applied") or meta.get("manifest_rules_applied") or {}
    confirmed_rules = m_rules.get("confirmed", [])
    trial_rules = m_rules.get("trial", [])
    trial_overrides = rm.get("trial_overrides_applied") or meta.get("trial_overrides_applied") or []

    lines.extend([
        "",
        "## 構成分岐 & 多様性判定",
        f"- **編曲タイプ (Archetype)**: `{arch_id}` ({arch_name}) — {arch_reason}",
        f"- **リード役割プロファイル**: `{lead_profile}` / **FX・Automation方針**: {fx_prof_str}",
        f"- **適用Manifestルール (合意事項)**: {', '.join(f'`{r}`' for r in confirmed_rules) if confirmed_rules else 'none'}",
        f"- **適用Manifestルール (試験候補)**: {', '.join(f'`{r}`' for r in trial_rules) if trial_rules else 'none'} (適用パラメータ: {', '.join(f'`{t}`' for t in trial_overrides) if trial_overrides else 'none'})",
        f"- **構成プラン**: `{plan_id}` (total={arr_plan.get('total_bars', 'n/a')} bars, drops={arr_plan.get('drop_count', 'n/a')}, reason={rm.get('arrangement_plan_reason', meta.get('arrangement_plan_reason', 'n/a'))})",
        f"- **セクション順序・小節数**: {sec_summary}",
        f"- **区間割り当て**: piano={arr_plan.get('piano_sections', 'n/a')}, pad={arr_plan.get('pad_sections', 'n/a')}, lead={arr_plan.get('lead_sections', 'n/a')}",
        f"- **コード進行**: `{rm.get('chord_progression_id', meta.get('chord_progression_id', 'n/a'))}` ({rm.get('chord_progression_label', meta.get('chord_progression_label', 'n/a'))}) | **攻め度**: `{rm.get('chord_progression_aggression', 'balanced')}` (score={rm.get('chord_progression_aggression_score', 0.5)}, 7th_pos={rm.get('chord_progression_seventh_positions', [0])}) — {rm.get('chord_progression_reason', meta.get('chord_progression_reason', 'n/a'))}",
        f"- **パッドのコード進行 (実コード列)**: `{rm.get('pad_chord_names', meta.get('pad_chord_names', 'n/a'))}`",
        f"- **リズム型**: `{rm.get('rhythm_pattern_mode', meta.get('rhythm_pattern_mode', 'n/a'))}` ({rm.get('rhythm_pattern_label', meta.get('rhythm_pattern_label', 'n/a'))}) — {rm.get('rhythm_pattern_reason', meta.get('rhythm_pattern_reason', 'n/a'))}",
        f"- **リードモチーフ型**: `{rm.get('lead_motif_style', meta.get('lead_motif_style', 'n/a'))}` — {rm.get('lead_motif_reason', meta.get('lead_motif_reason', 'n/a'))}",
        f"- **チャンネル別 active 小節数**: {ch_bars_str}",
        f"- **多様性判定ステータス**: **{div_check.get('status', 'BASELINE')}**",
    ])
    if div_check.get("has_reference"):
        d = div_check.get("deltas", {})
        lines.extend([
            f"- **前曲/前回バッチとの差分**: patterns_delta={d.get('patterns_delta', 0):+d}, clips_delta={d.get('clips_delta', 0):+d}, total_bars_delta={d.get('total_bars_delta', 0):+d}, section_lengths_changed={d.get('section_lengths_changed', False)}",
            f"- **チャンネル別 active 小節差分**: {d.get('channel_active_bars_delta') or '{}'}",
            f"- **ドラム役割別音数差分**: {d.get('drum_roles_delta') or '{}'}",
        ])
        for dw in div_check.get("warnings", []):
            lines.append(f"- **多様性警告**: {dw}")

    bp_data = rm.get("blueprint") or meta.get("blueprint") or {}
    motif_sim = rm.get("motif_similarity", {})
    lines.extend([
        "",
        "## 設計図方式 & モチーフ駆動検証",
        f"- **設計図方式**: {'YES (blueprint_v1 / テンプレートからは音色・ミキサー設定のみ借用)' if is_bp_mode else f'NO ({mode_tag})'}",
    ])
    if is_bp_mode and bp_data:
        bp_motif = bp_data.get("motif", {})
        bp_rules = bp_data.get("manifest_rules_used", [])
        sim_str = (
            f"{motif_sim.get('similarity_pct', 'n/a')}% "
            f"(音程一致={motif_sim.get('interval_match_pct', 'n/a')}%, "
            f"リズム一致={motif_sim.get('rhythm_match_pct', 'n/a')}%)"
            if motif_sim.get("has_reference")
            else "BASELINE (直近比較対象なし)"
        )
        lines.extend([
            f"- **使用Manifestルールキー**: {', '.join(f'`{r}`' for r in bp_rules) if bp_rules else 'none'}",
            f"- **モチーフ音高列**: `{bp_motif.get('pitches', [])}` (contour=`{bp_motif.get('contour', 'n/a')}`, rest_windows=`{bp_motif.get('rest_windows', [])}`)",
            f"- **直近曲とのモチーフ類似度**: {sim_str}",
        ])
        if bp_match:
            lines.extend([
                f"- **設計図 vs FLP実体 (セクション小節数)**: 設計図={bp_match.get('section_bars_blueprint', '?')}b / FLP={bp_match.get('section_bars_flp', '?')}b ({'PASS' if bp_match.get('section_bars_match') else 'FAIL'})",
                f"- **設計図 vs FLP実体 (モチーフ音高列)**: 一致={bp_match.get('motif_matched_count', 0)}/{bp_match.get('motif_total_count', 0)} ({bp_match.get('motif_match_pct', 0)}%, seq={bp_match.get('motif_sequence_present', False)}, {'PASS' if bp_match.get('motif_match') else 'FAIL'})",
            ])
        role_batches = bp_data.get("role_batches") or {}
        if role_batches:
            dep_order = " -> ".join(role_batches.get("dependency_order") or [])
            bf_list = role_batches.get("batch_fallbacks") or []
            bf_str = ", ".join(f"{b['batch']}({b['reason']})" for b in bf_list) if bf_list else "none"
            lines.extend([
                "",
                "## 役割別バッチ生成 & 依存順序検証",
                f"- **バッチ依存順序 (前段上書き禁止)**: `{dep_order}`",
                f"- **バッチ別fallback発生**: {bf_str}",
                "",
                "| Batch | Order | Output Summary | Manifest Rules Used | Fallback |",
                "| :--- | ---: | :--- | :--- | :--- |",
            ])
            batches_map = role_batches.get("batches") or {}
            for bname in (role_batches.get("dependency_order") or list(batches_map.keys())):
                binfo = batches_map.get(bname) or {}
                b_rules = ", ".join(f"`{k}`" for k in (binfo.get("manifest_rules_used") or [])) or "none"
                b_fb = f"YES ({binfo.get('fallback_reason', 'unknown')})" if binfo.get("fallback_used") else "NO"
                lines.append(
                    f"| `{bname}` | {binfo.get('order', '-')} | {binfo.get('summary', 'n/a')} | {b_rules} | {b_fb} |"
                )
    else:
        lines.append("- **注記**: この曲は設計図方式（blueprint_v1）ではなく、従来方式またはfallbackで生成されました。")

    lines.extend([
        "",
        "## チャンネル構成",
        "| ID | Name | Preset | Mixer Insert |",
        "| :--- | :--- | :--- | :--- |",
    ])
    for ch in channels:
        lines.append(
            f"| `{ch.get('id', '')}` | {ch.get('name', '')} | `{ch.get('preset', '')}` | {ch.get('mixer_insert', '-')} |"
        )

    if midi_val:
        reg_sep = midi_val.get("register_separation", {})
        lead_reg = midi_val.get("lead_register_consistency", {})
        sing_acc = midi_val.get("single_accent", {})
        p_con = midi_val.get("piano_consecutive", {})
        c7 = midi_val.get("chords_7th", {})
        sid = midi_val.get("structure_identity", {})
        m_render = rm.get("midi_render", {})
        lines.extend([
            "",
            "## MIDI段階検証結果",
            f"- **MIDIファイル**: `{rm.get('midi_filename', 'n/a')}` (PPQ={midi_val.get('ppq', '?')}, BPM={midi_val.get('bpm', '?')}, TS={midi_val.get('time_signature', '?')}, Key={midi_val.get('key', '?')}, Bars={midi_val.get('total_bars', '?')})",
            f"- **MIDI検証判定**: **{'PASS' if midi_val.get('valid') else 'FAIL'}** (FLP変換スキップ={flp_skipped})",
            f"- **音域分割**: {'PASS' if reg_sep.get('pass') else 'FAIL'} ({'; '.join(reg_sep.get('issues', [])) or 'OK'})",
            f"- **リード音域一貫性 (MIDI)**: {'PASS' if lead_reg.get('pass', True) else 'FAIL'} ({'; '.join(lead_reg.get('issues', [])) or 'OK'})",
            f"- **単発アクセント**: {'PASS' if sing_acc.get('pass') else 'FAIL'} (break_single_snare={sing_acc.get('break_single_snare_count', 0)}, isolated_lead_accent={sing_acc.get('isolated_lead_accent_count', 0)}/{sing_acc.get('lead_accent_total', 0)})",
            f"- **ピアノ同一音高最大連続回数**: {'PASS' if p_con.get('pass') else 'FAIL'} (top_pitch={p_con.get('max_consecutive_top_pitch', 0)}, any_pitch={p_con.get('max_consecutive_any_pitch', 0)})",
            f"- **全コード7th回避**: {'PASS' if c7.get('pass') else 'FAIL'} (7th={c7.get('seventh_chords', 0)}/{c7.get('total_chords', 0)} chords, non_7th={c7.get('non_seventh_chords', 0)})",
            f"- **構成同一性 (MIDI実体)**: {'PASS' if sid.get('pass') else 'FAIL'} (identical={sid.get('identical', False)})",
        ])
        if midi_val.get("fail_reasons"):
            lines.append("- **MIDI検証FAIL理由**:")
            for reason in midi_val["fail_reasons"]:
                lines.append(f"  - {reason}")
        if m_render:
            lines.append(
                f"- **MIDI簡易レンダリング**: status=`{m_render.get('status', 'skipped')}`"
                + (f" (file=`{m_render.get('wav_filename')}`)" if m_render.get("wav_filename") else f" (reason=`{m_render.get('reason', 'n/a')}`)")
            )
        r_stats = midi_val.get("role_stats", {})
        if r_stats:
            lines.extend([
                "",
                "### MIDI役割別音数・音域",
                "| Role | Notes | MIDI Range | Avg Pitch | Active Bars |",
                "| :--- | ---: | :--- | ---: | ---: |",
            ])
            for rname, st in r_stats.items():
                rng = f"{st.get('midi_min', 0)}-{st.get('midi_max', 0)}" if st.get("note_count") else "-"
                lines.append(
                    f"| `{rname}` | {st.get('note_count', 0)} | {rng} | {st.get('midi_avg', 0.0)} | {st.get('active_bars', 0)} |"
                )

    if midi_flp_diff:
        lines.extend([
            "",
            "## MIDI vs FLP 音符一致検証",
            f"- **総合一致判定**: **{'PASS (差分ゼロ)' if midi_flp_diff.get('pass') else 'FAIL'}** "
            f"(pitch_diff={midi_flp_diff.get('total_pitch_diff', 0)}, "
            f"start_diff={midi_flp_diff.get('total_start_diff', 0)}, "
            f"duration_diff={midi_flp_diff.get('total_duration_diff', 0)}, "
            f"total_diff={midi_flp_diff.get('total_diff', 0)})",
            "",
            "| Role | MIDI Notes | FLP Notes | Pitch Diff | Start Diff | Duration Diff | Status |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | :--- |",
        ])
        for rname, rdiff in (midi_flp_diff.get("roles") or {}).items():
            st_lbl = "PASS" if rdiff.get("pass") else "FAIL"
            lines.append(
                f"| `{rname}` | {rdiff.get('midi_notes', 0)} | {rdiff.get('flp_notes', 0)} | "
                f"{rdiff.get('pitch_diff', 0)} | {rdiff.get('start_diff', 0)} | {rdiff.get('duration_diff', 0)} | {st_lbl} |"
            )

    lines.append("")
    return "\n".join(lines)
