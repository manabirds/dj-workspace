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
    ch_ok = len(channels) == int(stats.get("channels", 0))
    kc = rm.get("key_check", {})
    key_ok = bool(kc.get("pass", True))
    snare_ok = rm.get("break_single_snare_count", 0) == 0
    piano_ok = not bool(rm.get("piano_summary", {}).get("in_outro", False))
    div_check = rm.get("diversity_check", {})
    div_identical = bool(div_check.get("identical_to_previous") or div_check.get("identical_to_any"))
    if not bpm_ok or not ch_ok or not key_ok or not snare_ok or not piano_ok:
        status = "FAIL (meta/FLP不一致または品質基準違反)"
    elif div_identical:
        status = "WARN / FAIL (構成完全一致: 前曲と同一構成を検出)"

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

    lines = [
        f"# 検証レポート: {track_name}",
        "",
        f"- **生成日時**: {now}",
        f"- **実行ID (Execution ID)**: `{rm.get('execution_id', 'unknown')}` (batch_id=`{rm.get('batch_id', 'unknown')}`)",
        f"- **対象FLP**: `{rm.get('flp_filename', f'{track_name}.flp')}`",
        f"- **生成方式**: {source_mode}",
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
        f"- **Channels JSON/FLP実体**: JSON={len(channels)} / FLP={stats.get('channels', 0)} ({'PASS' if ch_ok else 'FAIL'})",
        f"- **サンプル素材実在検証**: {sample_str}",
        f"- **Manifest基準**: {manifest_ok_str}",
        f"- **ドラム役割別音数**: kick={rm.get('drum_roles', {}).get('kick', 'n/a')} ({rm.get('drum_roles', {}).get('kick_channel', 'n/a')}, vel={rm.get('drum_roles', {}).get('kick_vel', 'n/a')}), snare_clap={rm.get('drum_roles', {}).get('snare_clap', 'n/a')}, hat={rm.get('drum_roles', {}).get('hat', 'n/a')}, other_perc={rm.get('drum_roles', {}).get('other_perc', 'n/a')}",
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
    lines.extend([
        "",
        "## リード役割分離 & 配置検証",
        f"- **Main Lead 音色選択**: `{rm.get('main_lead_timbre', 'n/a')}` (`{rm.get('main_lead_preset', 'n/a')}`)",
        f"- **音色選択理由**: {rm.get('main_lead_timbre_reason', 'n/a')}",
        f"- **リード+Arp 同時発音最大**: {lrm.get('max_simultaneous_voices', 'n/a')} voices / 同時velocity合計最大: {lrm.get('max_simultaneous_vel_sum', 'n/a')}",
        f"- **ピアノ出現区間**: {piano_sum.get('section_str', 'n/a')} (Outro混入={piano_sum.get('in_outro', 'n/a')})",
        f"- **ブレイク時単発スネア検出**: {snare_cnt}件 ({'PASS' if snare_cnt == 0 else 'FAIL'})",
        f"- **Kick 音色変更**: {rm.get('kick_change_summary', 'n/a')}",
    ])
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

    lines.extend([
        "",
        "## 構成分岐 & 多様性判定",
        f"- **構成プラン**: `{plan_id}` (total={arr_plan.get('total_bars', 'n/a')} bars, drops={arr_plan.get('drop_count', 'n/a')}, reason={rm.get('arrangement_plan_reason', meta.get('arrangement_plan_reason', 'n/a'))})",
        f"- **セクション順序・小節数**: {sec_summary}",
        f"- **区間割り当て**: piano={arr_plan.get('piano_sections', 'n/a')}, pad={arr_plan.get('pad_sections', 'n/a')}, lead={arr_plan.get('lead_sections', 'n/a')}",
        f"- **コード進行**: `{rm.get('chord_progression_id', meta.get('chord_progression_id', 'n/a'))}` ({rm.get('chord_progression_label', meta.get('chord_progression_label', 'n/a'))}) — {rm.get('chord_progression_reason', meta.get('chord_progression_reason', 'n/a'))}",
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

    lines.append("")
    return "\n".join(lines)
