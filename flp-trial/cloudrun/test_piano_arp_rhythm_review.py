"""Tests for 0145 FLP review fixes: piano no-repeat, arp redesign, lead timbre consistency, and rhythm-mode differentiation."""
from __future__ import annotations

import pathlib
import sys

CLOUDRUN_DIR = pathlib.Path(__file__).resolve().parent
if str(CLOUDRUN_DIR) not in sys.path:
    sys.path.insert(0, str(CLOUDRUN_DIR))

from blueprint import _build_drum_notes
from main import (
    MANIFEST_PATH,
    compute_arp_metrics,
    compute_drum_role_stats,
    compute_lead_role_metrics,
    compute_piano_summary,
    load_manifest_with_trace,
    run_generator,
)
from review import build_report_md
from validator import validate_flp, validate_midi


def test_piano_no_mechanical_repeat_and_arp_redesign(tmp_path: pathlib.Path) -> None:
    manifest_data, manifest_trace = load_manifest_with_trace(MANIFEST_PATH)
    for idx in range(1, 4):
        flp_path, report_meta, json_path = run_generator(
            take_idx=idx,
            seed=2026122910 + idx,
            manifest_data=manifest_data,
            manifest_trace=manifest_trace,
            work_dir=tmp_path,
            stem_override=f"test_0145_{idx:02d}",
        )
        assert flp_path.is_file()
        assert json_path.is_file()

        import json
        proj = json.loads(json_path.read_text(encoding="utf-8"))

        # 1. Piano: max consecutive same pitch <= 4
        p_sum = compute_piano_summary(proj)
        assert p_sum["consecutive_pass"], f"Piano consecutive repeat failed: {p_sum}"
        assert p_sum["max_consecutive_top_pitch"] <= 4

        # 2. Arp: named style, non-uniform duration, section density (drop > break)
        arp_m = compute_arp_metrics(proj)
        assert arp_m["arp_pattern_name"] not in ("", "unknown")
        assert arp_m["dur_non_uniform"], f"Arp dur is uniform: {arp_m}"
        assert arp_m["dur_unique_count"] >= 2
        sec_d = arp_m["section_density"]
        if "drop" in sec_d and "break" in sec_d and sec_d["break"]["notes"] > 0:
            assert sec_d["drop"]["notes_per_bar"] >= sec_d["break"]["notes_per_bar"]

        # 3. Lead timbre consistency: never Classic Pluck on main_lead, no 8-note ch_lead3
        lrm = compute_lead_role_metrics(proj)
        c1 = lrm["channels"]["ch_lead1"]
        c3 = lrm["channels"]["ch_lead3"]
        assert "pluck" not in str(c1["preset"]).lower()
        assert c1["note_count"] > 0
        assert c3["note_count"] == 0 or c3["note_count"] >= 16

        # Report contains all required metrics
        flp_val = validate_flp(flp_path)
        assert flp_val["valid"], f"FLP invalid: {flp_val['errors']}"
        md = build_report_md(flp_path.stem, proj, flp_val, "blueprint_v1", report_meta)
        assert "ピアノ同一音高最大連続回数" in md
        assert "Arp型名・現行パラメータ" in md
        assert "Kick 現行パラメータ" in md
        assert "Arpセクション別密度" in md
        assert "ドラム役割別音数" in md
        assert "ドロップ区間 Lead vs Piano 音域・音量バランス" in md
        assert "ピアノ空間処理設定" in md
        assert "ドロップ直前フィルイン型" in md
        assert "攻め度" in md
        assert "preset=" in md

        # MIDI validation also passes
        mid_path = flp_path.with_suffix(".mid")
        if mid_path.is_file():
            m_val = validate_midi(mid_path)
            assert m_val["valid"], f"MIDI invalid: {m_val['fail_reasons']}"
            assert m_val["piano_consecutive"]["pass"]
            assert m_val["arp_dur_diversity"]["pass"]


def test_rhythm_modes_produce_distinct_drum_ratios() -> None:
    modes = ("classic_16th_drive", "offbeat_open_ride", "syncopated_tribal_perc", "sparse_anthem_groove")
    signatures: dict[str, tuple[int, int, int]] = {}
    for m in modes:
        _, drum_notes = _build_drum_notes(16, "drop", {"mode": m, "hat_density": 0.85, "fill_style": "snare_roll_build"})
        snare = sum(1 for n in drum_notes if n["pitch"] in ("D2", "D#2", "E2"))
        hat = sum(1 for n in drum_notes if n["pitch"] in ("F#2", "G#2", "A#2"))
        perc = sum(1 for n in drum_notes if n["pitch"] not in ("C2", "B1", "D2", "D#2", "E2", "F#2", "G#2", "A#2"))
        signatures[m] = (snare, hat, perc)

    # All 4 rhythm modes must have distinct (snare, hat, other_perc) note counts
    assert len(set(signatures.values())) == len(modes), f"Rhythm modes collapsed: {signatures}"
    # classic_16th_drive has more hats than sparse_anthem_groove
    assert signatures["classic_16th_drive"][1] > signatures["sparse_anthem_groove"][1]
    # syncopated_tribal_perc has more other_perc than classic_16th_drive
    assert signatures["syncopated_tribal_perc"][2] > signatures["classic_16th_drive"][2]


def test_buildup_8bar_fills_and_pad_non_all_7th(tmp_path: Path) -> None:
    # 1. Verify buildup tail 8-bar fill styles have progressive density + velocity climb + 2-beat silence
    fill_styles = ("snare_roll_build", "tom_cascade", "clap_stutter", "halfbar_snare_drop")
    fill_sigs: dict[str, tuple[int, int]] = {}
    for fs in fill_styles:
        _, drm = _build_drum_notes(16, "buildup", {"mode": "offbeat_open_ride", "hat_density": 0.85, "fill_style": fs})
        # Final bar (bar 15, beats 60..64): beats 62..64 must be silent
        tail_silence = [n for n in drm if 62.0 <= float(n["start_beat"]) < 64.0]
        assert len(tail_silence) == 0, f"{fs} has notes in final 2 beats: {tail_silence}"
        # Velocity must increase from bar 8 (start of 8-bar tail) to bar 15
        bar8_vels = [n["velocity"] for n in drm if 32.0 <= float(n["start_beat"]) < 36.0]
        bar15_vels = [n["velocity"] for n in drm if 60.0 <= float(n["start_beat"]) < 62.0]
        assert max(bar15_vels) > max(bar8_vels), f"{fs} velocity did not rise"
        fill_sigs[fs] = (len(drm), len({n["pitch"] for n in drm}))
    assert len(set(fill_sigs.values())) >= 3, f"Fill styles not distinct: {fill_sigs}"

    # 2. Verify 3 takes: sustain lead, >=2 fill styles, piano spatial, 0 all-7th pad progressions
    seen_fills: set[str] = set()
    for take_idx in (1, 2, 3):
        seed = 9001 + take_idx * 37
        flp_path, report_meta, json_path = run_generator(
            take_idx=take_idx,
            seed=seed,
            manifest_data=None,
            manifest_trace={"manifest_version": "test", "manifest_source": "test"},
            work_dir=tmp_path,
            stem_override=f"verify_0140_t{take_idx:02d}",
        )
        flp_val = validate_flp(flp_path)
        assert flp_val["valid"], f"take {take_idx} FLP invalid: {flp_val['errors']}"
        assert flp_val["stats"]["piano_reverb_pass"], f"take {take_idx} piano reverb exceeded cap"
        assert report_meta["drop_lead_piano_balance"]["pass"], f"take {take_idx} lead/piano balance failed"
        assert report_meta["drop_lead_piano_balance"]["lead_sustain_synth"] is True
        seen_fills.add(str(report_meta["fill_style"]))

        mid_path = flp_path.with_suffix(".mid")
        if mid_path.is_file():
            m_val = validate_midi(mid_path)
            assert m_val["valid"], f"take {take_idx} MIDI invalid: {m_val['fail_reasons']}"
            assert m_val["chords_7th"]["pass"], f"take {take_idx} all chords 7th detected!"

    assert len(seen_fills) >= 2, f"Expected >=2 fill styles across 3 takes, got {seen_fills}"
