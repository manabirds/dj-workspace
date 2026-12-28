"""FLP binary validator for Cloud Run FLP pipeline."""
from __future__ import annotations

import pathlib
import struct
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "flp-builder" / "scripts"))

from build_flp import NOTE_STRUCT, PLAYLIST_ITEM_STRUCT, parse_flp_events  # noqa: E402
from build_midi import (  # noqa: E402
    CHANNEL_TO_ROLE_NAME,
    parse_midi_bytes,
    pitch_to_midi,
    resolve_role_track_name,
)
from sample_guard import audit_and_remediate_flp_bytes, load_samples_manifest  # noqa: E402


def validate_flp(
    flp_path: pathlib.Path,
    samples_manifest: dict | None = None,
    check_playlist_tracks: bool = True,
) -> dict:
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

    # Parse Automation Clip channels (ChanType=5, EID 234) & channel index map directly from FLP binary
    automation_clip_details: list[dict] = []
    ch_idx_to_name: dict[int, str] = {}
    ch_idx_to_type: dict[int, int] = {}
    cur_ch_idx = -1
    cur_ch_name = ""
    cur_ch_type = None
    in_channels_section = True
    for eid, val in events:
        if eid in (65, 99, 236):
            in_channels_section = False
        if in_channels_section:
            if eid == 64:
                cur_ch_idx = struct.unpack_from("<H", val, 0)[0] if len(val) >= 2 else cur_ch_idx + 1
                cur_ch_name = ""
                cur_ch_type = None
            elif eid == 21 and len(val) >= 1:
                cur_ch_type = val[0]
                if cur_ch_idx >= 0:
                    ch_idx_to_type[cur_ch_idx] = int(cur_ch_type)
            elif eid == 203:
                cur_ch_name = val.decode("utf-16-le", errors="ignore").rstrip("\x00")
                if cur_ch_idx >= 0:
                    ch_idx_to_name[cur_ch_idx] = cur_ch_name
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

    # Parse pattern -> used rack channels (EID 65 + EID 224) and Playlist Track -> channels (EID 233)
    pat_used_channels: dict[int, set[int]] = {}
    cur_p_idx: int | None = None
    for eid, val in events:
        if eid == 65 and len(val) >= 2:
            cur_p_idx = struct.unpack_from("<H", val, 0)[0]
        elif eid == 224 and cur_p_idx is not None:
            used_set = pat_used_channels.setdefault(cur_p_idx, set())
            for off in range(0, len(val) - (NOTE_STRUCT.size - 1), NOTE_STRUCT.size):
                rack_ch = int(NOTE_STRUCT.unpack_from(val, off)[2])
                used_set.add(rack_ch)

    playlist_track_acc: dict[int, dict] = {}
    for v in playlist_events:
        for off in range(0, len(v) - (PLAYLIST_ITEM_STRUCT.size - 1), PLAYLIST_ITEM_STRUCT.size):
            _, pat_base, item_idx, _, track_rvidx = struct.unpack_from("<IHHIH", v, off)
            pl_track = 500 - int(track_rvidx)
            entry = playlist_track_acc.setdefault(
                pl_track,
                {"ch_indices": set(), "clip_count": 0, "clip_kinds": set()},
            )
            entry["clip_count"] += 1
            if pat_base == 20480:
                pat_idx = item_idx - 20480
                entry["clip_kinds"].add("pattern")
                entry["ch_indices"].update(pat_used_channels.get(pat_idx, set()))
            else:
                ch_type = ch_idx_to_type.get(item_idx)
                entry["clip_kinds"].add("automation" if ch_type == 5 else "audio")
                entry["ch_indices"].add(int(item_idx))

    playlist_track_map: list[dict] = []
    playlist_mixed_tracks: list[dict] = []
    for pl_track in sorted(playlist_track_acc.keys()):
        acc = playlist_track_acc[pl_track]
        ch_idxs = sorted(acc["ch_indices"])
        ch_names = sorted({ch_idx_to_name.get(ci, f"ch#{ci}") for ci in ch_idxs})
        row = {
            "playlist_track": pl_track,
            "channel_indices": ch_idxs,
            "channel_names": ch_names,
            "clip_count": acc["clip_count"],
            "clip_kinds": sorted(acc["clip_kinds"]),
        }
        playlist_track_map.append(row)
        if len(ch_names) > 1:
            playlist_mixed_tracks.append(row)

    lead_reverb_cap = 0.50
    lead_reverb_clips = [
        a for a in automation_clip_details
        if "lead" in str(a.get("name", "")).lower() and "reverb" in str(a.get("name", "")).lower()
    ]
    if not lead_reverb_clips:
        lead_reverb_clips = [a for a in automation_clip_details if "reverb" in str(a.get("name", "")).lower()]
    lead_reverb_max_val = (
        max(float(a["max_value"]) for a in lead_reverb_clips if a.get("max_value") is not None)
        if any(a.get("max_value") is not None for a in lead_reverb_clips)
        else None
    )
    lead_reverb_pass = (lead_reverb_max_val is None) or (lead_reverb_max_val <= lead_reverb_cap + 1e-6)

    piano_reverb_cap = 0.34
    piano_reverb_clips = [
        a for a in automation_clip_details
        if "piano" in str(a.get("name", "")).lower() and "reverb" in str(a.get("name", "")).lower()
    ]
    piano_reverb_max_val = (
        max(float(a["max_value"]) for a in piano_reverb_clips if a.get("max_value") is not None)
        if any(a.get("max_value") is not None for a in piano_reverb_clips)
        else None
    )
    piano_reverb_pass = (piano_reverb_max_val is None) or (piano_reverb_max_val <= piano_reverb_cap + 1e-6)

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
        "playlist_track_map": playlist_track_map,
        "playlist_mixed_tracks": playlist_mixed_tracks,
        "lead_reverb_max_value": lead_reverb_max_val,
        "lead_reverb_cap": lead_reverb_cap,
        "lead_reverb_pass": lead_reverb_pass,
        "piano_reverb_max_value": piano_reverb_max_val,
        "piano_reverb_cap": piano_reverb_cap,
        "piano_reverb_pass": piano_reverb_pass,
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
    if check_playlist_tracks and playlist_mixed_tracks:
        mixed_desc = ", ".join(
            f"Track {r['playlist_track']}={r['channel_names']}" for r in playlist_mixed_tracks
        )
        result["errors"].append(
            f"Mixed timbres/roles on Playlist Track(s): {mixed_desc}"
        )
    if not lead_reverb_pass:
        result["errors"].append(
            f"Lead Reverb Mix Automation max_value={lead_reverb_max_val} exceeds cap {lead_reverb_cap}"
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
        "concept_id": meta.get("concept_id", "unknown"),
        "track_title": meta.get("title", ""),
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


def validate_midi(
    midi_path: pathlib.Path,
    reference_midi_sigs: list[dict] | None = None,
) -> dict:
    """Validate a role-separated MIDI file directly from its binary contents.

    Checks:
    - Per-role note counts & register (midi_min..midi_max)
    - Register separation (sub_bass vs mid_bass vs main_lead)
    - Single accent anomalies (break single snares, isolated lead_accent hits)
    - Piano max consecutive same pitch
    - All Pad chords are 7th chords (>= 4 pitch classes or 7th interval)
    - Structural identity against reference MIDI signatures
    """
    raw = midi_path.read_bytes()
    parsed = parse_midi_bytes(raw)
    ppq = int(parsed.get("ppq", 480))
    num, den = parsed.get("time_signature", [4, 4])
    beats_per_bar = num * (4.0 / den)
    ticks_per_bar = max(1, int(round(beats_per_bar * ppq)))

    role_tracks: dict[str, list[dict]] = {}
    role_stats: dict[str, dict] = {}
    max_end_tick = 0

    for trk in parsed.get("tracks", []):
        rname = str(trk.get("name", "")).strip()
        notes = list(trk.get("notes", []))
        role_tracks[rname] = notes
        if not notes:
            role_stats[rname] = {
                "note_count": 0,
                "midi_min": 0,
                "midi_max": 0,
                "midi_avg": 0.0,
                "active_bars": 0,
            }
            continue
        pitches = [int(n["pitch"]) for n in notes]
        bars_set = {int(n["start_tick"]) // ticks_per_bar for n in notes}
        for n in notes:
            max_end_tick = max(max_end_tick, int(n["start_tick"]) + int(n["duration_tick"]))
        role_stats[rname] = {
            "note_count": len(notes),
            "midi_min": min(pitches),
            "midi_max": max(pitches),
            "midi_avg": round(sum(pitches) / len(pitches), 1),
            "active_bars": len(bars_set),
        }

    total_bars = (max_end_tick + ticks_per_bar - 1) // ticks_per_bar if max_end_tick > 0 else 0
    fail_reasons: list[str] = []

    # 1. Required roles presence
    for req_role in ("main_lead", "pad", "arp", "mid_bass", "sub_bass", "kick", "drums"):
        if role_stats.get(req_role, {}).get("note_count", 0) == 0:
            fail_reasons.append(f"Missing or empty required MIDI role: {req_role}")

    # 2. Register separation check
    sub_st = role_stats.get("sub_bass", {})
    mid_st = role_stats.get("mid_bass", {})
    lead_st = role_stats.get("main_lead", {})
    reg_checks: list[str] = []
    register_ok = True
    if sub_st.get("note_count", 0) > 0:
        if sub_st["midi_max"] > 55:
            register_ok = False
            reg_checks.append(f"sub_bass max={sub_st['midi_max']} > 55")
    if lead_st.get("note_count", 0) > 0:
        if lead_st["midi_min"] < 55:
            register_ok = False
            reg_checks.append(f"main_lead min={lead_st['midi_min']} < 55")
        if sub_st.get("note_count", 0) > 0 and (lead_st["midi_avg"] - sub_st["midi_avg"]) < 12.0:
            register_ok = False
            reg_checks.append(
                f"main_lead/sub_bass separation={lead_st['midi_avg'] - sub_st['midi_avg']:.1f} < 12"
            )
    if mid_st.get("note_count", 0) > 0 and sub_st.get("note_count", 0) > 0:
        if mid_st["midi_avg"] < sub_st["midi_avg"]:
            register_ok = False
            reg_checks.append(f"mid_bass avg={mid_st['midi_avg']} < sub_bass avg={sub_st['midi_avg']}")
    if not register_ok:
        fail_reasons.append("Register separation failed: " + "; ".join(reg_checks))

    # 3. Single accent check (break single snare + isolated lead_accent)
    kick_bars: set[int] = set()
    for n in role_tracks.get("kick", []):
        kick_bars.add(int(n["start_tick"]) // ticks_per_bar)
    for n in role_tracks.get("drums", []):
        if int(n["pitch"]) in (35, 36):  # B1 / C2 kick
            kick_bars.add(int(n["start_tick"]) // ticks_per_bar)

    snare_by_bar: dict[int, int] = {}
    for n in role_tracks.get("drums", []):
        if int(n["pitch"]) in (38, 39, 40):  # D2, D#2, E2 snare/clap
            b = int(n["start_tick"]) // ticks_per_bar
            snare_by_bar[b] = snare_by_bar.get(b, 0) + 1

    break_single_snare_count = 0
    for b, cnt in sorted(snare_by_bar.items()):
        if b not in kick_bars and 1 <= cnt <= 2:
            if snare_by_bar.get(b - 1, 0) == 0 and snare_by_bar.get(b + 1, 0) == 0:
                break_single_snare_count += 1

    accent_notes = role_tracks.get("lead_accent", [])
    isolated_accent_count = 0
    if accent_notes:
        window_ticks = 4 * ppq
        starts = sorted(int(n["start_tick"]) for n in accent_notes)
        for i, st in enumerate(starts):
            has_prev = i > 0 and (st - starts[i - 1]) <= window_ticks
            has_next = i + 1 < len(starts) and (starts[i + 1] - st) <= window_ticks
            if not has_prev and not has_next:
                isolated_accent_count += 1
    isolated_accent_fail = bool(
        accent_notes and (len(accent_notes) < 16 or isolated_accent_count > len(accent_notes) * 0.5)
    )
    single_accent_ok = break_single_snare_count == 0 and not isolated_accent_fail
    if not single_accent_ok:
        fail_reasons.append(
            f"Single accent failed: break_single_snare={break_single_snare_count}, "
            f"isolated_lead_accent={isolated_accent_count}/{len(accent_notes)}"
        )

    # 3b. Lead register consistency (prohibit splitting Main Lead motif by register into Sub Lead / Lead Accent)
    sub_lead_st = role_stats.get("sub_lead", {})
    lead_reg_issues: list[str] = []
    if lead_st.get("note_count", 0) == 0:
        lead_reg_issues.append("main_lead has 0 notes")
    elif sub_lead_st.get("note_count", 0) > 0:
        if sub_lead_st["midi_max"] < lead_st["midi_min"]:
            lead_reg_issues.append(
                f"sub_lead ({sub_lead_st['midi_min']}-{sub_lead_st['midi_max']}) is strictly below "
                f"main_lead ({lead_st['midi_min']}-{lead_st['midi_max']})"
            )
    if 0 < len(accent_notes) < 16:
        lead_reg_issues.append(f"sparse lead_accent ({len(accent_notes)} notes < 16)")
    lead_reg_ok = len(lead_reg_issues) == 0
    if not lead_reg_ok:
        fail_reasons.append("Lead register consistency failed: " + "; ".join(lead_reg_issues))

    # 4. Piano max consecutive same pitch
    piano_notes = role_tracks.get("piano", [])
    max_consec_top = 0
    max_consec_any = 0
    if piano_notes:
        # Group simultaneous chord/accompaniment hits by start_tick (within 1/16 beat)
        tol = max(1, ppq // 16)
        groups: list[list[int]] = []
        sorted_p = sorted(piano_notes, key=lambda n: (int(n["start_tick"]), int(n["pitch"])))
        cur_t = int(sorted_p[0]["start_tick"])
        cur_g: list[int] = []
        for n in sorted_p:
            if abs(int(n["start_tick"]) - cur_t) <= tol:
                cur_g.append(int(n["pitch"]))
            else:
                groups.append(cur_g)
                cur_t = int(n["start_tick"])
                cur_g = [int(n["pitch"])]
        if cur_g:
            groups.append(cur_g)

        top_pitches = [max(g) for g in groups]
        run = 0
        prev_p = -1
        for p in top_pitches:
            run = (run + 1) if p == prev_p else 1
            prev_p = p
            max_consec_top = max(max_consec_top, run)

        run_any = 0
        prev_any = -1
        for n in sorted_p:
            p = int(n["pitch"])
            run_any = (run_any + 1) if p == prev_any else 1
            prev_any = p
            max_consec_any = max(max_consec_any, run_any)

    piano_consec_ok = max_consec_top <= 4
    if not piano_consec_ok:
        fail_reasons.append(
            f"Piano consecutive same pitch too high: top={max_consec_top} > 4 (any={max_consec_any})"
        )

    # 4b. Arp duration diversity check (dur must not be uniform)
    arp_notes = role_tracks.get("arp", [])
    arp_unique_durs = sorted({round(int(n["duration_tick"]) / max(1, ppq), 3) for n in arp_notes}) if arp_notes else []
    arp_dur_ok = len(arp_notes) < 8 or len(arp_unique_durs) >= 2
    if not arp_dur_ok:
        fail_reasons.append(f"Arp duration is uniform ({arp_unique_durs}) across {len(arp_notes)} notes")

    # 5. All chords 7th check (from pad track)
    pad_notes = role_tracks.get("pad", [])
    total_chords = 0
    seventh_chords = 0
    non_seventh_chords = 0
    if pad_notes:
        tol = max(1, ppq // 8)
        sorted_pad = sorted(pad_notes, key=lambda n: (int(n["start_tick"]), int(n["pitch"])))
        c_groups: list[list[int]] = []
        cur_t = int(sorted_pad[0]["start_tick"])
        cur_c: list[int] = []
        for n in sorted_pad:
            if abs(int(n["start_tick"]) - cur_t) <= tol:
                cur_c.append(int(n["pitch"]))
            else:
                c_groups.append(cur_c)
                cur_t = int(n["start_tick"])
                cur_c = [int(n["pitch"])]
        if cur_c:
            c_groups.append(cur_c)

        for grp in c_groups:
            total_chords += 1
            pcs = {p % 12 for p in grp}
            # A 7th chord has >= 4 distinct pitch classes (root, 3rd, 5th, 7th)
            # or contains a minor/major 7th interval (10 or 11 semitones) from its lowest note.
            lowest_pc = min(grp) % 12
            has_7th_iv = any(((pc - lowest_pc) % 12) in (10, 11) for pc in pcs)
            if len(pcs) >= 4 or (len(pcs) >= 3 and has_7th_iv):
                seventh_chords += 1
            else:
                non_seventh_chords += 1

    # Avoid all-7th chords: 7th should be used at key positions only, not on every chord
    all_chords_7th_detected = total_chords >= 2 and non_seventh_chords == 0
    chords_7th_ok = total_chords > 0 and not all_chords_7th_detected
    if not chords_7th_ok:
        fail_reasons.append(
            f"All chords 7th detected (prohibited): {seventh_chords}/{total_chords} chords are 7th (non_7th={non_seventh_chords})"
        )

    # 6. Structure identity from MIDI
    midi_sig = {
        "total_bars": total_bars,
        "role_note_counts": {r: st["note_count"] for r, st in sorted(role_stats.items())},
        "role_active_bars": {r: st["active_bars"] for r, st in sorted(role_stats.items())},
    }
    structure_identical = False
    if reference_midi_sigs:
        for ref in reference_midi_sigs:
            if (
                ref.get("total_bars") == midi_sig["total_bars"]
                and ref.get("role_note_counts") == midi_sig["role_note_counts"]
                and ref.get("role_active_bars") == midi_sig["role_active_bars"]
            ):
                structure_identical = True
                break
    if structure_identical:
        fail_reasons.append("MIDI structure is identical to a previous track in reference_midi_sigs")

    return {
        "valid": len(fail_reasons) == 0,
        "fail_reasons": fail_reasons,
        "ppq": ppq,
        "bpm": parsed.get("bpm"),
        "time_signature": parsed.get("time_signature"),
        "key": (parsed.get("key_signature") or {}).get("key", "unknown"),
        "total_bars": total_bars,
        "role_stats": role_stats,
        "register_separation": {"pass": register_ok, "issues": reg_checks},
        "lead_register_consistency": {"pass": lead_reg_ok, "issues": lead_reg_issues},
        "single_accent": {
            "pass": single_accent_ok,
            "break_single_snare_count": break_single_snare_count,
            "isolated_lead_accent_count": isolated_accent_count,
            "lead_accent_total": len(accent_notes),
        },
        "piano_consecutive": {
            "pass": piano_consec_ok,
            "max_consecutive_top_pitch": max_consec_top,
            "max_consecutive_any_pitch": max_consec_any,
        },
        "arp_dur_diversity": {
            "pass": arp_dur_ok,
            "unique_durations": arp_unique_durs,
            "note_count": len(arp_notes),
        },
        "chords_7th": {
            "pass": chords_7th_ok,
            "all_chords_7th_detected": all_chords_7th_detected,
            "total_chords": total_chords,
            "seventh_chords": seventh_chords,
            "non_seventh_chords": non_seventh_chords,
        },
        "structure_identity": {
            "pass": not structure_identical,
            "identical": structure_identical,
            "signature": midi_sig,
        },
    }


def _extract_flp_notes_by_role(
    flp_path: pathlib.Path,
    project_json: dict | None = None,
) -> tuple[int, dict[str, list[tuple[int, int, int]]]]:
    """Extract timeline-expanded notes (abs_start_tick, pitch, dur_tick) per role from an FLP binary."""
    raw = flp_path.read_bytes()
    _, flp_ppq, events = parse_flp_events(raw)

    # Map rack channel index -> role name
    ch_name_to_role: dict[str, str] = {}
    if project_json:
        for ch in project_json.get("channels", []):
            cid = str(ch.get("id", ""))
            cname = str(ch.get("name", ""))
            rname = resolve_role_track_name(cid, ch)
            if cname:
                ch_name_to_role[cname] = rname

    rack_to_role: dict[int, str] = {}
    cur_ch_idx: int | None = None
    in_channels = True
    for eid, val in events:
        if eid in (65, 99, 236):
            in_channels = False
        if not in_channels:
            break
        if eid == 64 and len(val) >= 2:
            cur_ch_idx = struct.unpack_from("<H", val, 0)[0]
        elif eid == 203 and cur_ch_idx is not None:
            cname = val.decode("utf-16-le", errors="ignore").rstrip("\x00")
            if cname in ch_name_to_role:
                rack_to_role[cur_ch_idx] = ch_name_to_role[cname]
            else:
                # Fallback by matching known channel name substrings
                lower = cname.lower()
                if "main lead" in lower:
                    rack_to_role[cur_ch_idx] = "main_lead"
                elif "sub lead" in lower:
                    rack_to_role[cur_ch_idx] = "sub_lead"
                elif "accent" in lower:
                    rack_to_role[cur_ch_idx] = "lead_accent"
                elif "pad" in lower:
                    rack_to_role[cur_ch_idx] = "pad"
                elif "piano" in lower:
                    rack_to_role[cur_ch_idx] = "piano"
                elif "arp" in lower:
                    rack_to_role[cur_ch_idx] = "arp"
                elif "mid" in lower and "bass" in lower:
                    rack_to_role[cur_ch_idx] = "mid_bass"
                elif "sub" in lower and "bass" in lower:
                    rack_to_role[cur_ch_idx] = "sub_bass"
                elif "kick" in lower:
                    rack_to_role[cur_ch_idx] = "kick"
                elif "drum" in lower or "909" in lower:
                    rack_to_role[cur_ch_idx] = "drums"

    # Parse pattern notes per pattern_idx
    pat_notes: dict[int, list[tuple[int, int, int, int]]] = {}
    cur_pat_idx: int | None = None
    for eid, val in events:
        if eid == 65 and len(val) >= 2:
            cur_pat_idx = struct.unpack_from("<H", val, 0)[0]
        elif eid == 224 and cur_pat_idx is not None:
            plist = pat_notes.setdefault(cur_pat_idx, [])
            for off in range(0, len(val) - (NOTE_STRUCT.size - 1), NOTE_STRUCT.size):
                unpacked = NOTE_STRUCT.unpack_from(val, off)
                pos_tick = int(unpacked[0])
                rack_ch = int(unpacked[2])
                dur_tick = int(unpacked[3])
                key = int(unpacked[4])
                plist.append((pos_tick, rack_ch, dur_tick, key))

    # Expand playlist clips (EID 233) onto timeline
    notes_by_role: dict[str, list[tuple[int, int, int]]] = {}
    for eid, val in events:
        if eid == 233:
            for off in range(0, len(val) - 87, 88):
                pos_ticks, pat_base, item_idx, _ = struct.unpack_from("<IHHI", val, off)
                if pat_base == 20480:
                    pat_idx = item_idx - 20480
                    for n_pos, rack_ch, dur_tick, key in pat_notes.get(pat_idx, []):
                        rname = rack_to_role.get(rack_ch)
                        if not rname:
                            continue
                        notes_by_role.setdefault(rname, []).append(
                            (pos_ticks + n_pos, key, dur_tick)
                        )

    for rname in notes_by_role:
        notes_by_role[rname].sort()
    return flp_ppq, notes_by_role


def validate_midi_vs_flp(
    midi_path: pathlib.Path,
    flp_path: pathlib.Path,
    project_json: dict | None = None,
) -> dict:
    """Compare notes in a role-separated MIDI file against the generated FLP binary per role."""
    parsed_midi = parse_midi_bytes(midi_path.read_bytes())
    midi_ppq = int(parsed_midi.get("ppq", 480))
    flp_ppq, flp_by_role = _extract_flp_notes_by_role(flp_path, project_json=project_json)

    midi_by_role: dict[str, list[tuple[int, int, int]]] = {}
    for trk in parsed_midi.get("tracks", []):
        rname = str(trk.get("name", "")).strip()
        nlist: list[tuple[int, int, int]] = []
        for n in trk.get("notes", []):
            st = int(round(int(n["start_tick"]) * flp_ppq / midi_ppq))
            dur = max(1, int(round(int(n["duration_tick"]) * flp_ppq / midi_ppq)))
            nlist.append((st, int(n["pitch"]), dur))
        if nlist:
            nlist.sort()
            midi_by_role[rname] = nlist

    all_roles = sorted(set(midi_by_role.keys()) | set(flp_by_role.keys()))
    per_role: dict[str, dict] = {}
    total_pitch_diff = 0
    total_start_diff = 0
    total_duration_diff = 0
    total_diff = 0

    for role in all_roles:
        m_list = list(midi_by_role.get(role, []))
        f_list = list(flp_by_role.get(role, []))

        # Remove exact matches (multiset)
        f_counts: dict[tuple[int, int, int], int] = {}
        for item in f_list:
            f_counts[item] = f_counts.get(item, 0) + 1

        m_rem: list[tuple[int, int, int]] = []
        for item in m_list:
            if f_counts.get(item, 0) > 0:
                f_counts[item] -= 1
            else:
                m_rem.append(item)

        f_rem: list[tuple[int, int, int]] = []
        for item, cnt in f_counts.items():
            f_rem.extend([item] * cnt)
        f_rem.sort()

        pitch_diff = 0
        start_diff = 0
        duration_diff = 0
        paired = min(len(m_rem), len(f_rem))
        for idx in range(paired):
            ms, mp, md = m_rem[idx]
            fs, fp, fd = f_rem[idx]
            if mp != fp:
                pitch_diff += 1
            if ms != fs:
                start_diff += 1
            if md != fd:
                duration_diff += 1
        unpaired = abs(len(m_rem) - len(f_rem))
        pitch_diff += unpaired
        start_diff += unpaired
        duration_diff += unpaired
        role_total_diff = len(m_rem) + len(f_rem)

        total_pitch_diff += pitch_diff
        total_start_diff += start_diff
        total_duration_diff += duration_diff
        total_diff += role_total_diff

        per_role[role] = {
            "midi_notes": len(m_list),
            "flp_notes": len(f_list),
            "pitch_diff": pitch_diff,
            "start_diff": start_diff,
            "duration_diff": duration_diff,
            "total_diff": role_total_diff,
            "pass": role_total_diff == 0,
        }

    return {
        "pass": total_diff == 0 and len(all_roles) > 0,
        "midi_ppq": midi_ppq,
        "flp_ppq": flp_ppq,
        "total_pitch_diff": total_pitch_diff,
        "total_start_diff": total_start_diff,
        "total_duration_diff": total_duration_diff,
        "total_diff": total_diff,
        "roles": per_role,
    }
