"""FLP binary validator for Cloud Run FLP pipeline."""
from __future__ import annotations

import pathlib
import struct
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "flp-builder" / "scripts"))

from build_flp import NOTE_STRUCT, parse_flp_events  # noqa: E402
from build_midi import pitch_to_midi  # noqa: E402
from sample_guard import audit_and_remediate_flp_bytes, load_samples_manifest  # noqa: E402


def validate_flp(flp_path: pathlib.Path, samples_manifest: dict | None = None) -> dict:
    """Validate an FLP binary file for structural integrity and required events."""
    raw = flp_path.read_bytes()
    result = {
        "file": flp_path.name,
        "size_bytes": len(raw),
        "valid": False,
        "errors": [],
        "warnings": [],
        "stats": {},
    }

    if len(raw) < 22 or raw[:4] != b"FLhd":
        result["errors"].append("Missing or invalid FLhd header")
        return result

    try:
        header_14, ppq, events = parse_flp_events(raw)
        _, _, _, ch_count, _ = struct.unpack("<4sIHHH", header_14)
    except Exception as exc:
        result["errors"].append(f"FLP binary parse error (Invalid data risk): {exc}")
        return result

    eids = [eid for eid, _ in events]
    pat_count = eids.count(65)
    note_events = [val for eid, val in events if eid == 224]
    total_notes = sum(len(v) // 24 for v in note_events)
    playlist_events = [val for eid, val in events if eid == 233]
    total_clips = sum(len(v) // 88 for v in playlist_events)
    max_tick = 0
    for v in playlist_events:
        for off in range(0, len(v) - 87, 88):
            pos_ticks, _, _, length_ticks = struct.unpack_from("<IHHI", v, off)
            max_tick = max(max_tick, pos_ticks + length_ticks)
    playlist_total_bars = round(max_tick / (4.0 * ppq), 2) if ppq > 0 else 0.0

    loop_vals = [v[0] for eid, v in events if eid == 9 and len(v) >= 1]
    loop_active = loop_vals[-1] if loop_vals else None
    song_mode = loop_active == 1

    tempo_entries = [
        {"idx": idx, "bpm": struct.unpack("<I", v)[0] / 1000.0}
        for idx, (eid, v) in enumerate(events)
        if eid == 156 and len(v) >= 4
    ]
    tempos = [e["bpm"] for e in tempo_entries]
    tempo_indices = [e["idx"] for e in tempo_entries]
    flp_bpm = tempos[-1] if tempos else 0.0
    tempo_consistent = len(tempos) == 1
    expected_duration_sec = (
        round((max_tick / ppq) * (60.0 / flp_bpm), 2)
        if (ppq > 0 and flp_bpm > 0 and max_tick > 0)
        else 0.0
    )
    channel_names = [
        v.decode("utf-16-le", errors="ignore").rstrip("\x00")
        for eid, v in events
        if eid == 203
    ]

    # Parse Automation Clip channels (ChanType=5, EID 234) directly from FLP binary
    automation_clip_details: list[dict] = []
    cur_ch_name = ""
    cur_ch_type = None
    in_channels_section = True
    for eid, val in events:
        if eid in (65, 99, 236):
            in_channels_section = False
        if in_channels_section:
            if eid == 64:
                cur_ch_name = ""
                cur_ch_type = None
            elif eid == 21 and len(val) >= 1:
                cur_ch_type = val[0]
            elif eid == 203:
                cur_ch_name = val.decode("utf-16-le", errors="ignore").rstrip("\x00")
            elif eid == 234 and len(val) >= 21:
                num_pts = struct.unpack_from("<I", val, 17)[0]
                pts_vals: list[float] = []
                for p_i in range(num_pts):
                    off = 21 + p_i * 24
                    if off + 16 <= len(val):
                        _, p_val = struct.unpack_from("<dd", val, off)
                        pts_vals.append(round(p_val, 4))
                automation_clip_details.append({
                    "name": cur_ch_name,
                    "chan_type": cur_ch_type,
                    "points_count": num_pts,
                    "min_value": min(pts_vals) if pts_vals else None,
                    "max_value": max(pts_vals) if pts_vals else None,
                })

    # Parse Mixer Insert FX plugins (after EID_MIXER_PARAMS=236)
    mixer_fx_by_insert: dict[int, list[str]] = {}
    cur_insert = -1
    pending_fx_name = ""
    for eid, val in events:
        if eid == 236:
            cur_insert += 1
            pending_fx_name = ""
        elif cur_insert >= 0:
            if eid == 98:
                pending_fx_name = ""
            elif eid == 201:
                try:
                    pending_fx_name = val.decode("utf-16-le", errors="ignore").rstrip("\x00")
                except Exception:
                    pending_fx_name = val.decode("ascii", errors="ignore").rstrip("\x00")
            elif eid == 212 and len(val) >= 8 and pending_fx_name:
                target_ins = struct.unpack_from("<I", val, 0)[0]
                mixer_fx_by_insert.setdefault(int(target_ins), []).append(pending_fx_name)
                pending_fx_name = ""

    manifest = samples_manifest if samples_manifest is not None else load_samples_manifest()
    _, sample_audit = audit_and_remediate_flp_bytes(
        raw,
        flp_label=flp_path.name,
        samples_manifest=manifest,
        replace_missing=False,
    )

    result["stats"] = {
        "ppq": ppq,
        "bpm": flp_bpm,
        "tempos": tempos,
        "tempo_indices": tempo_indices,
        "tempo_entries": tempo_entries,
        "tempo_consistent": tempo_consistent,
        "channels": ch_count,
        "channel_names": channel_names,
        "patterns": pat_count,
        "notes": total_notes,
        "playlist_clips": total_clips,
        "playlist_total_bars": playlist_total_bars,
        "expected_duration_sec": expected_duration_sec,
        "loop_active": loop_active,
        "song_mode": song_mode,
        "total_events": len(events),
        "automation_clips": len(automation_clip_details),
        "automation_clip_details": automation_clip_details,
        "mixer_fx_by_insert": mixer_fx_by_insert,
        "samples_total": sample_audit["total_samples"],
        "samples_missing": sample_audit["missing_count"],
        "sample_check_pass": sample_audit["missing_count"] == 0,
        "sample_refs": [
            {
                "channel": s.get("channel_name", ""),
                "path": s.get("raw_path", ""),
                "ok": s.get("ok", False),
                "reason": s.get("reason", ""),
            }
            for s in sample_audit.get("checked", [])
        ],
    }

    if ch_count < 4:
        result["errors"].append(f"Too few channels: {ch_count}")
    if pat_count < 4:
        result["errors"].append(f"Too few patterns: {pat_count}")
    if total_notes < 32:
        result["errors"].append(f"Too few notes: {total_notes}")
    if total_clips < 4:
        result["errors"].append(f"Too few playlist clips (event 233): {total_clips}")
    if not song_mode:
        result["errors"].append(
            f"FLP is in Pattern mode (EID 9 / LoopActive={loop_active}); Song mode (1) is required."
        )
    if total_clips > 0 and playlist_total_bars < 32.0:
        result["errors"].append(
            f"Playlist arrangement too short: {playlist_total_bars:.1f} bars (expected >= 32.0)"
        )
    if sample_audit["missing_count"] > 0:
        missing_paths = [m["raw_path"] for m in sample_audit["missing"]]
        result["errors"].append(
            f"Missing sample references ({sample_audit['missing_count']}): {missing_paths}"
        )

    result["valid"] = len(result["errors"]) == 0
    return result


def compute_structure_signature(proj: dict, flp_stats: dict | None = None) -> dict:
    """Extract structural & role signature from a project JSON (and optional FLP stats)."""
    patterns = proj.get("patterns", [])
    pat_map = {p.get("id"): p for p in patterns}
    arr_clips = proj.get("arrangement", {}).get("pattern_clips", [])
    audio_clips = proj.get("arrangement", {}).get("audio_clips", [])
    auto_clips = proj.get("automation_clips", [])

    expanded_clips = sum(max(1, int(cl.get("repeat", 1))) for cl in arr_clips) + len(audio_clips) + len(auto_clips)
    total_bars = 0
    channel_active_bars: dict[str, int] = {}
    for ch in proj.get("channels", []):
        cid = str(ch.get("id", ""))
        if cid:
            channel_active_bars[cid] = 0

    for cl in arr_clips:
        pid = cl.get("pattern_id")
        pat = pat_map.get(pid)
        if not pat:
            continue
        pat_bars = int(pat.get("length_bars", 4))
        rep = max(1, int(cl.get("repeat", 1)))
        start_bar = int(cl.get("start_bar", 1))
        end_bar = start_bar + pat_bars * rep - 1
        if end_bar > total_bars:
            total_bars = end_bar
        for tr in pat.get("tracks", []):
            cid = str(tr.get("channel_id", ""))
            if cid and tr.get("notes"):
                channel_active_bars[cid] = channel_active_bars.get(cid, 0) + pat_bars * rep

    kick_n = snare_n = hat_n = perc_n = 0
    for pat in patterns:
        for tr in pat.get("tracks", []):
            cid = str(tr.get("channel_id", ""))
            if cid == "ch_kick_dsp":
                kick_n += len(tr.get("notes", []))
            elif cid == "ch_drums":
                for n in tr.get("notes", []):
                    p = str(n.get("pitch", ""))
                    if p in ("C2", "B1"):
                        kick_n += 1
                    elif p in ("D2", "D#2", "E2"):
                        snare_n += 1
                    elif p in ("F#2", "G#2", "A#2"):
                        hat_n += 1
                    else:
                        perc_n += 1

    meta = proj.get("meta", {})
    plan = meta.get("arrangement_plan", {})
    section_lengths = [
        {"name": s.get("name"), "bars": int(s.get("bars", 0))}
        for s in plan.get("sections", [])
        if isinstance(s, dict)
    ]

    return {
        "patterns_count": int(flp_stats.get("patterns")) if (flp_stats and "patterns" in flp_stats) else len(patterns),
        "json_patterns_count": len(patterns),
        "clips_count": int(flp_stats.get("playlist_clips")) if (flp_stats and "playlist_clips" in flp_stats) else expanded_clips,
        "json_clips_count": expanded_clips,
        "total_bars": total_bars,
        "section_lengths": section_lengths,
        "channel_active_bars": channel_active_bars,
        "drum_roles": {
            "kick": kick_n,
            "snare_clap": snare_n,
            "hat": hat_n,
            "other_perc": perc_n,
        },
        "arrangement_archetype_id": meta.get("arrangement_archetype_id", "unknown"),
        "arrangement_plan_id": plan.get("id", "unknown"),
        "chord_progression_id": meta.get("chord_progression_id", "unknown"),
        "rhythm_pattern_mode": meta.get("rhythm_pattern_mode", "unknown"),
        "lead_motif_style": meta.get("lead_motif_style", "unknown"),
        "is_blueprint_mode": bool(meta.get("is_blueprint_mode", False)),
        "motif": (meta.get("blueprint") or {}).get("motif"),
    }


def compare_structure_diversity(current_sig: dict, reference_sigs: list[dict]) -> dict:
    """Compare current track's structural signature against previous track(s)/batch(es).

    Returns numeric deltas and flags exact structural matches as a warning/failure signal.
    """
    if not reference_sigs:
        return {
            "has_reference": False,
            "status": "BASELINE",
            "identical_to_previous": False,
            "identical_to_any": False,
            "warnings": [],
            "deltas": {},
        }

    prev = reference_sigs[-1]
    pat_delta = int(current_sig.get("patterns_count", 0)) - int(prev.get("patterns_count", 0))
    clip_delta = int(current_sig.get("clips_count", 0)) - int(prev.get("clips_count", 0))
    bars_delta = int(current_sig.get("total_bars", 0)) - int(prev.get("total_bars", 0))

    cur_ch = current_sig.get("channel_active_bars", {})
    prev_ch = prev.get("channel_active_bars", {})
    all_cids = sorted(set(cur_ch.keys()) | set(prev_ch.keys()))
    ch_deltas = {
        cid: int(cur_ch.get(cid, 0)) - int(prev_ch.get(cid, 0))
        for cid in all_cids
        if int(cur_ch.get(cid, 0)) != int(prev_ch.get(cid, 0))
    }

    cur_drm = current_sig.get("drum_roles", {})
    prev_drm = prev.get("drum_roles", {})
    drum_deltas = {
        role: int(cur_drm.get(role, 0)) - int(prev_drm.get(role, 0))
        for role in ("kick", "snare_clap", "hat", "other_perc")
    }

    sec_changed = current_sig.get("section_lengths") != prev.get("section_lengths")

    def _combo_tuple(sig: dict) -> tuple[str, str, str, str]:
        return (
            str(sig.get("arrangement_plan_id", "unknown")),
            str(sig.get("chord_progression_id", "unknown")),
            str(sig.get("rhythm_pattern_mode", "unknown")),
            str(sig.get("lead_motif_style", "unknown")),
        )

    def _is_identical(a: dict, b: dict) -> bool:
        return (
            a.get("patterns_count") == b.get("patterns_count")
            and a.get("clips_count") == b.get("clips_count")
            and a.get("total_bars") == b.get("total_bars")
            and a.get("section_lengths") == b.get("section_lengths")
            and a.get("channel_active_bars") == b.get("channel_active_bars")
            and a.get("drum_roles") == b.get("drum_roles")
        )

    cur_combo = _combo_tuple(current_sig)
    prev_combo = _combo_tuple(prev)
    combo_identical_prev = cur_combo == prev_combo
    combo_identical_any = any(cur_combo == _combo_tuple(ref) for ref in reference_sigs)

    struct_identical_prev = _is_identical(current_sig, prev)
    struct_identical_any = any(_is_identical(current_sig, ref) for ref in reference_sigs)
    identical_prev = struct_identical_prev or combo_identical_prev
    identical_any = struct_identical_any or combo_identical_any

    combo_desc = (
        f"(plan={cur_combo[0]}, chord={cur_combo[1]}, "
        f"rhythm={cur_combo[2]}, motif={cur_combo[3]})"
    )
    warnings: list[str] = []
    if struct_identical_prev:
        warnings.append(
            f"構成完全一致警告: patterns数・clips数・セクション長・チャンネル別active小節数・役割別ドラム音数が前曲と完全一致しています {combo_desc}。"
        )
    elif struct_identical_any:
        warnings.append(
            f"構成反復警告: 過去曲と完全一致する構成が検出されました {combo_desc}。"
        )
    if combo_identical_prev:
        warnings.append(
            f"組み合わせ完全一致警告: 直近曲と (構成プラン/コード進行/リズム型/モチーフ型) が完全一致しています {combo_desc}。"
        )
    elif combo_identical_any:
        warnings.append(
            f"組み合わせ反復警告: 過去曲と (構成プラン/コード進行/リズム型/モチーフ型) が完全一致しています {combo_desc}。"
        )

    if struct_identical_prev or struct_identical_any:
        status = "WARN (IDENTICAL_STRUCTURE)"
    elif combo_identical_prev or combo_identical_any:
        status = "WARN (IDENTICAL_COMBO)"
    else:
        status = "PASS (DIVERSE)"
    return {
        "has_reference": True,
        "status": status,
        "identical_to_previous": identical_prev,
        "identical_to_any": identical_any,
        "structure_identical": struct_identical_prev or struct_identical_any,
        "combo_identical": combo_identical_prev or combo_identical_any,
        "current_combo": {
            "arrangement_archetype_id": current_sig.get("arrangement_archetype_id", "unknown"),
            "arrangement_plan_id": cur_combo[0],
            "chord_progression_id": cur_combo[1],
            "rhythm_pattern_mode": cur_combo[2],
            "lead_motif_style": cur_combo[3],
        },
        "warnings": warnings,
        "reference_plan_id": prev.get("arrangement_plan_id", "unknown"),
        "deltas": {
            "patterns_delta": pat_delta,
            "clips_delta": clip_delta,
            "total_bars_delta": bars_delta,
            "section_lengths_changed": sec_changed,
            "channel_active_bars_delta": ch_deltas,
            "drum_roles_delta": drum_deltas,
        },
    }


def validate_blueprint_vs_flp(blueprint: dict, flp_path: pathlib.Path) -> dict:
    """Verify that the actual FLP binary matches the Blueprint's section bars and motif pitch sequence."""
    raw = flp_path.read_bytes()
    _, ppq, events = parse_flp_events(raw)

    playlist_events = [val for eid, val in events if eid == 233]
    max_tick = 0
    for v in playlist_events:
        for off in range(0, len(v) - 87, 88):
            pos_ticks, _, _, length_ticks = struct.unpack_from("<IHHI", v, off)
            max_tick = max(max_tick, pos_ticks + length_ticks)
    flp_total_bars = round(max_tick / (4.0 * ppq), 2) if ppq > 0 else 0.0

    bp_sections = blueprint.get("sections", [])
    bp_total_bars = sum(int(s.get("bars", 0)) for s in bp_sections)
    section_bars_match = bp_total_bars > 0 and abs(flp_total_bars - bp_total_bars) <= 0.1

    # Extract all MIDI pitches from EID 224 note events in the FLP binary
    flp_midis: list[int] = []
    for eid, val in events:
        if eid == 224:
            for off in range(0, len(val) - (NOTE_STRUCT.size - 1), NOTE_STRUCT.size):
                unpacked = NOTE_STRUCT.unpack_from(val, off)
                flp_midis.append(int(unpacked[4]))

    flp_midi_set = set(flp_midis)
    motif_pitches = list((blueprint.get("motif") or {}).get("pitches", []))
    expected_midis = [pitch_to_midi(str(p)) for p in motif_pitches]
    matched_count = sum(1 for m in expected_midis if m in flp_midi_set)
    motif_match_pct = round((matched_count / len(expected_midis)) * 100.0, 1) if expected_midis else 0.0

    # Also check contiguous or subsequence presence of the motif pitch sequence in FLP notes
    subseq_found = False
    if expected_midis and flp_midis:
        idx_e = 0
        for m in flp_midis:
            if m == expected_midis[idx_e]:
                idx_e += 1
                if idx_e == len(expected_midis):
                    subseq_found = True
                    break

    motif_match = bool(expected_midis) and matched_count == len(expected_midis) and subseq_found
    return {
        "pass": bool(section_bars_match and motif_match),
        "section_bars_blueprint": bp_total_bars,
        "section_bars_flp": flp_total_bars,
        "section_bars_match": section_bars_match,
        "motif_pitches_expected": motif_pitches,
        "motif_matched_count": matched_count,
        "motif_total_count": len(expected_midis),
        "motif_match_pct": motif_match_pct,
        "motif_sequence_present": subseq_found,
        "motif_match": motif_match,
    }
