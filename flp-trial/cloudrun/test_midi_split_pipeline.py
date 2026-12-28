"""Tests for role-separated MIDI generation, MIDI-stage validation, and MIDI-to-FLP conversion."""
from __future__ import annotations

import copy
import json
import pathlib
import sys

CLOUDRUN_DIR = pathlib.Path(__file__).resolve().parent
ROOT = CLOUDRUN_DIR.parents[1]
sys.path.insert(0, str(CLOUDRUN_DIR))
sys.path.insert(0, str(ROOT / "flp-builder" / "scripts"))

from build_midi import parse_midi_bytes, pitch_to_midi, project_to_midi_bytes  # noqa: E402
from main import (  # noqa: E402
    MANIFEST_PATH,
    PRESETS_DIR,
    TEMPLATE_FLP,
    load_manifest_with_trace,
    midi_to_pitch,
    run_generator,
)
from midi_to_flp import convert_midi_to_flp  # noqa: E402
from review import build_report_md  # noqa: E402
from validator import validate_flp, validate_midi, validate_midi_vs_flp  # noqa: E402


def test_role_separated_midi_and_zero_diff_flp(tmp_path: pathlib.Path) -> None:
    manifest_data, manifest_trace = load_manifest_with_trace(MANIFEST_PATH)
    flp_path, report_meta, json_path = run_generator(
        take_idx=1,
        seed=2026122901,
        manifest_data=manifest_data,
        manifest_trace=manifest_trace,
        work_dir=tmp_path,
        stem_override="test_midi_split_t01",
    )
    midi_path = tmp_path / "test_midi_split_t01.mid"
    assert midi_path.is_file()
    assert flp_path.is_file()
    assert not report_meta["flp_skipped"]

    parsed = parse_midi_bytes(midi_path.read_bytes())
    track_names = {t["name"] for t in parsed["tracks"]}
    for expected_role in ("main_lead", "sub_lead", "pad", "piano", "arp", "mid_bass", "sub_bass", "kick", "drums"):
        assert expected_role in track_names, f"Missing MIDI role track: {expected_role}"
    assert parsed["bpm"] > 0
    assert parsed["time_signature"] == [4, 4]
    assert parsed["key_signature"]["key"]

    mval = report_meta["midi_validation"]
    assert mval["valid"], f"MIDI validation failed: {mval['fail_reasons']}"
    assert mval["chords_7th"]["pass"]
    assert mval["piano_consecutive"]["pass"]
    assert mval["register_separation"]["pass"]
    assert mval["single_accent"]["pass"]

    diff = report_meta["midi_flp_diff"]
    assert diff["pass"], f"MIDI vs FLP diff not zero: {diff}"
    assert diff["total_diff"] == 0
    for rname, rinfo in diff["roles"].items():
        assert rinfo["pitch_diff"] == 0, f"{rname} pitch_diff != 0"
        assert rinfo["start_diff"] == 0, f"{rname} start_diff != 0"
        assert rinfo["duration_diff"] == 0, f"{rname} duration_diff != 0"

    flp_val = validate_flp(flp_path)
    assert flp_val["valid"], f"FLP validation failed: {flp_val['errors']}"


def test_midi_validation_gates_flp_on_non_7th_and_piano_repeat(tmp_path: pathlib.Path) -> None:
    manifest_data, manifest_trace = load_manifest_with_trace(MANIFEST_PATH)
    _, _, json_path = run_generator(
        take_idx=1,
        seed=2026122902,
        manifest_data=manifest_data,
        manifest_trace=manifest_trace,
        work_dir=tmp_path,
        stem_override="test_gate_base",
    )
    proj = json.loads(json_path.read_text(encoding="utf-8"))

    # Case 1: Pad has ALL chords as 7th chords (4 notes each) -> must FAIL MIDI validation
    bad_pad_proj = copy.deepcopy(proj)
    for pat in bad_pad_proj["patterns"]:
        for tr in pat["tracks"]:
            if tr["channel_id"] == "ch_pad":
                by_start: dict[float, list[dict]] = {}
                for n in tr["notes"]:
                    by_start.setdefault(float(n["start_beat"]), []).append(n)
                all_7th: list[dict] = []
                for sb, grp in sorted(by_start.items()):
                    grp_copy = list(grp)
                    if len(grp_copy) == 3:
                        # Force a 7th note (+10 semitones above lowest note)
                        lowest_m = min(pitch_to_midi(n["pitch"]) for n in grp_copy)
                        base_n = grp_copy[0]
                        grp_copy.append({
                            "pitch": midi_to_pitch(lowest_m + 10),
                            "start_beat": sb,
                            "duration_beat": base_n["duration_beat"],
                            "velocity": base_n["velocity"],
                        })
                    all_7th.extend(grp_copy)
                tr["notes"] = all_7th
    bad_pad_mid = tmp_path / "bad_pad.mid"
    bad_pad_mid.write_bytes(project_to_midi_bytes(bad_pad_proj))
    res_pad = validate_midi(bad_pad_mid)
    assert not res_pad["valid"]
    assert not res_pad["chords_7th"]["pass"]
    assert res_pad["chords_7th"]["all_chords_7th_detected"]

    # Case 2: Piano repeats exact same single pitch > 6 times -> must FAIL MIDI validation
    bad_piano_proj = copy.deepcopy(proj)
    for pat in bad_piano_proj["patterns"]:
        for tr in pat["tracks"]:
            if tr["channel_id"] == "ch_piano":
                tr["notes"] = [
                    {"pitch": "A4", "start_beat": float(i), "duration_beat": 0.5, "velocity": 90}
                    for i in range(10)
                ]
                break
    bad_piano_mid = tmp_path / "bad_piano.mid"
    bad_piano_mid.write_bytes(project_to_midi_bytes(bad_piano_proj))
    res_piano = validate_midi(bad_piano_mid)
    assert not res_piano["valid"]
    assert not res_piano["piano_consecutive"]["pass"]
    assert res_piano["piano_consecutive"]["max_consecutive_top_pitch"] >= 10


def test_midi_to_flp_preserves_notes_without_mutation(tmp_path: pathlib.Path) -> None:
    manifest_data, manifest_trace = load_manifest_with_trace(MANIFEST_PATH)
    _, _, json_path = run_generator(
        take_idx=1,
        seed=2026122903,
        manifest_data=manifest_data,
        manifest_trace=manifest_trace,
        work_dir=tmp_path,
        stem_override="test_preserve_src",
    )
    proj = json.loads(json_path.read_text(encoding="utf-8"))
    midi_bytes = project_to_midi_bytes(proj)
    midi_path = tmp_path / "preserve.mid"
    midi_path.write_bytes(midi_bytes)

    flp_bytes, rebuilt_proj = convert_midi_to_flp(
        midi_bytes=midi_bytes,
        blueprint_project=proj,
        template_bytes=TEMPLATE_FLP.read_bytes(),
        presets_dir=PRESETS_DIR,
    )
    flp_path = tmp_path / "preserve.flp"
    flp_path.write_bytes(flp_bytes)

    diff = validate_midi_vs_flp(midi_path, flp_path, project_json=rebuilt_proj)
    assert diff["pass"]
    assert diff["total_diff"] == 0


def test_legacy_pipeline_mode_still_works(tmp_path: pathlib.Path, monkeypatch) -> None:
    monkeypatch.setenv("PIPELINE_MODE", "legacy")
    manifest_data, manifest_trace = load_manifest_with_trace(MANIFEST_PATH)
    flp_path, report_meta, _ = run_generator(
        take_idx=1,
        seed=2026122904,
        manifest_data=manifest_data,
        manifest_trace=manifest_trace,
        work_dir=tmp_path,
        stem_override="test_legacy_t01",
    )
    assert flp_path.is_file()
    assert report_meta["pipeline_mode"] == "legacy"
    assert validate_flp(flp_path)["valid"]
