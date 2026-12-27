"""Unit tests for tools/audio_inspect (programmatic fixtures only)."""

from __future__ import annotations

import json
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = REPO_ROOT / "tools" / "audio_inspect"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from analyze_flp import analyze_flp  # noqa: E402
from analyze_fst import analyze_fst, diff_fst  # noqa: E402
from analyze_midi import analyze_midi  # noqa: E402
from analyze_wav import analyze_wav  # noqa: E402
from check_env import check_environment  # noqa: E402
from scan_vst_inventory import scan_vst_inventory  # noqa: E402

NOTE_STRUCT = struct.Struct("<IHHIHHBBBBBBBB")
PLAYLIST_ITEM_STRUCT = struct.Struct("<IHHIHH2sH4sIII52s")


def _encode_varint(value: int) -> bytes:
    out = bytearray()
    while True:
        b = value & 0x7F
        value >>= 7
        if value:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _pack_flp(events: list[tuple[int, bytes]], ppq: int = 96, fmt: int = 0, ch_count: int = 3) -> bytes:
    header = struct.pack("<4sIHHH", b"FLhd", 6, fmt, ch_count, ppq)
    body = bytearray()
    for eid, val in events:
        body.append(eid)
        if eid < 192:
            body.extend(val)
        else:
            body.extend(_encode_varint(len(val)))
            body.extend(val)
    return header + b"FLdt" + struct.pack("<I", len(body)) + bytes(body)


def _write_synthetic_wav(path: Path, sr: int = 44100, dur_sec: float = 8.5) -> None:
    n = int(sr * dur_sec)
    t = np.arange(n, dtype=np.float64) / sr
    rng = np.random.default_rng(42)

    # First half quiet break, second half louder drop with sub + mid
    env = np.where(t < 4.2, 0.12, 0.75)
    left = env * (0.6 * np.sin(2 * np.pi * 55.0 * t) + 0.3 * np.sin(2 * np.pi * 880.0 * t))
    right = env * (0.6 * np.sin(2 * np.pi * 55.0 * t) + 0.25 * np.sin(2 * np.pi * 880.0 * t + 0.4))
    noise = 0.01 * rng.standard_normal(n)
    stereo = np.clip(np.column_stack([left + noise, right + noise]), -1.0, 1.0)
    pcm = (stereo * 32767.0).astype("<i2")

    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


class TestAudioInspect(unittest.TestCase):
    def test_analyze_wav_synthetic(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wav_path = Path(td) / "synthetic.wav"
            _write_synthetic_wav(wav_path)
            res = analyze_wav(wav_path)

            self.assertEqual(res["basic"]["sample_rate"], 44100)
            self.assertEqual(res["basic"]["bit_depth"], 16)
            self.assertEqual(res["basic"]["channels"], 2)
            self.assertAlmostEqual(res["basic"]["duration_sec"], 8.5, places=1)
            self.assertLess(res["levels"]["peak_dbfs"], 0.0)
            self.assertGreater(res["levels"]["crest_factor_db"], 0.0)
            self.assertEqual(res["levels"]["clip_samples"], 0)
            self.assertTrue(res["stereo"]["is_stereo"])
            self.assertGreater(res["stereo"]["low_end_lt120hz_correlation"], 0.9)
            self.assertFalse(res["stereo"]["phase_warning"])
            self.assertGreater(res["dynamics_4s"]["break_drop_delta_db"], 5.0)
            self.assertIn("sub", res["band_balance_db"])
            self.assertIn("air", res["band_balance_db"])

            proc = subprocess.run(
                [sys.executable, str(TOOLS_DIR / "analyze_wav.py"), str(wav_path), "--json"],
                capture_output=True,
                text=True,
                check=True,
            )
            parsed = json.loads(proc.stdout)
            self.assertEqual(parsed["md5"], res["md5"])

            compact_proc = subprocess.run(
                [sys.executable, str(TOOLS_DIR / "analyze_wav.py"), str(wav_path), "--compact"],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertLess(len(compact_proc.stdout.strip().encode("utf-8")), 1024)
            compact = json.loads(compact_proc.stdout)
            self.assertIn("lufs", compact)
            self.assertIn("sub_corr", compact)

    def test_analyze_flp_mock_and_warnings(self) -> None:
        ppq = 96
        notes_blob = bytearray()
        # 36 notes on channel 0 (ch_arp) with uniform duration=14 ticks and flat velocity=100
        for i in range(36):
            notes_blob.extend(
                NOTE_STRUCT.pack(i * 24, 0, 0, 14, 60 + (i % 7), 0, 120, 0, 64, 0, 64, 100, 128, 128)
            )
        # 36 notes on channel 1 (ch_kick_dsp) with flat velocity=120 (kick should NOT trigger FLAT_VELOCITY)
        for i in range(36):
            notes_blob.extend(
                NOTE_STRUCT.pack(i * 96, 0, 1, 24 + (i % 2), 36, 0, 120, 0, 64, 0, 64, 120, 128, 128)
            )

        clip_bytes = PLAYLIST_ITEM_STRUCT.pack(
            0, 0, 1, 384, 1, 0, b"\x00\x00", 0, b"\x00\x00\x00\x00", 0, 0, 0, b"\x00" * 52
        )

        events: list[tuple[int, bytes]] = [
            (199, b"26.1.7.5654\x00"),
            (156, struct.pack("<I", 138000)),
            # Channel 0: ch_arp with Sytrus plugin
            (64, struct.pack("<H", 0)),
            (21, b"\x02"),
            (22, struct.pack("<b", 2)),
            (203, ("ch_arp\x00").encode("utf-16-le")),
            (201, ("Sytrus\x00").encode("utf-16-le")),
            # Channel 1: ch_kick_dsp with empty preset
            (64, struct.pack("<H", 1)),
            (21, b"\x00"),
            (22, struct.pack("<b", 1)),
            (203, ("ch_kick_dsp\x00").encode("utf-16-le")),
            # Channel 2: Automation clip
            (64, struct.pack("<H", 2)),
            (21, b"\x05"),
            (203, ("auto_cutoff\x00").encode("utf-16-le")),
            (234, b"\x00" * 21),
            # Pattern 1 + notes + playlist
            (65, struct.pack("<H", 1)),
            (224, bytes(notes_blob)),
            (233, clip_bytes),
        ]

        with tempfile.TemporaryDirectory() as td:
            flp_path = Path(td) / "mock.flp"
            flp_path.write_bytes(_pack_flp(events, ppq=ppq, fmt=0, ch_count=3))
            res = analyze_flp(flp_path)

            self.assertEqual(res["header"]["ppq"], 96)
            self.assertEqual(res["tempo"]["bpm"], 138.0)
            self.assertEqual(res["structure"]["pattern_count"], 1)
            self.assertEqual(res["structure"]["playlist_clip_count"], 1)
            self.assertEqual(res["structure"]["automation_channel_count"], 1)

            flags = {(w["flag"], w["channel_name"]) for w in res["warnings"]}
            self.assertIn(("ROBOTIC_UNIFORM_DURATION", "ch_arp"), flags)
            self.assertIn(("FLAT_VELOCITY", "ch_arp"), flags)
            self.assertIn(("EMPTY_PRESET_CHANNEL", "ch_kick_dsp"), flags)
            self.assertNotIn(("FLAT_VELOCITY", "ch_kick_dsp"), flags)

            proc = subprocess.run(
                [sys.executable, str(TOOLS_DIR / "analyze_flp.py"), str(flp_path), "--json"],
                capture_output=True,
                text=True,
                check=True,
            )
            parsed = json.loads(proc.stdout)
            self.assertEqual(parsed["md5"], res["md5"])

            compact_proc = subprocess.run(
                [sys.executable, str(TOOLS_DIR / "analyze_flp.py"), str(flp_path), "--compact"],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertLess(len(compact_proc.stdout.strip().encode("utf-8")), 1024)
            compact = json.loads(compact_proc.stdout)
            self.assertEqual(compact["bpm"], 138.0)
            self.assertIn("ROBOTIC_UNIFORM_DURATION", compact["flags"])

    def test_analyze_fst_and_diff(self) -> None:
        base_events = [
            (199, b"26.1.7.5654\x00"),
            (201, ("Sytrus\x00").encode("utf-16-le")),
            (203, ("Lead_A\x00").encode("utf-16-le")),
            (213, b"\x01\x02\x03\x04\x05\x06\x07\x08"),
        ]
        mod_events = [
            (199, b"26.1.7.5654\x00"),
            (201, ("Sytrus\x00").encode("utf-16-le")),
            (203, ("Lead_B\x00").encode("utf-16-le")),
            (213, b"\x01\x02\xff\xfe\x05\x06\x07\x08"),
        ]

        with tempfile.TemporaryDirectory() as td:
            fst_a = Path(td) / "a.fst"
            fst_b = Path(td) / "b.fst"
            fst_a.write_bytes(_pack_flp(base_events, ppq=96, fmt=0x30, ch_count=1))
            fst_b.write_bytes(_pack_flp(mod_events, ppq=96, fmt=0x30, ch_count=1))

            info = analyze_fst(fst_a)
            self.assertTrue(info["chunks"]["has_flhd_fldt"])
            self.assertEqual(info["meta"]["plugin_name"], "Sytrus")
            self.assertIn("Lead_A", info["strings"]["utf16le"])

            diff = diff_fst(fst_a, fst_b)
            self.assertEqual(diff["size_diff"], 0)
            self.assertLess(diff["byte_similarity"], 1.0)
            self.assertGreaterEqual(diff["total_diff_ranges"], 2)

            proc = subprocess.run(
                [sys.executable, str(TOOLS_DIR / "analyze_fst.py"), str(fst_a), "--diff", str(fst_b), "--json"],
                capture_output=True,
                text=True,
                check=True,
            )
            parsed = json.loads(proc.stdout)
            self.assertEqual(parsed["total_diff_ranges"], diff["total_diff_ranges"])

            compact_proc = subprocess.run(
                [sys.executable, str(TOOLS_DIR / "analyze_fst.py"), str(fst_a), "--compact"],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertLess(len(compact_proc.stdout.strip().encode("utf-8")), 1024)
            compact = json.loads(compact_proc.stdout)
            self.assertEqual(compact["plugin"], "Sytrus")

    def test_scan_vst_inventory_mock_and_compact(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root_vst3 = Path(td) / "VST3"
            root_vst2 = Path(td) / "VstPlugins"
            bundle = root_vst3 / "Serum.vst3" / "Contents" / "x86_64-win"
            bundle.mkdir(parents=True)
            (bundle / "Serum.vst3").write_bytes(b"")
            (root_vst3 / "Vital.vst3").mkdir(parents=True)

            sub_vst2 = root_vst2 / "Vendor"
            sub_vst2.mkdir(parents=True)
            (sub_vst2 / "Sylenth1.dll").write_bytes(b"")
            for i in range(60):
                (sub_vst2 / f"MockSynth_{i:02d}_VeryLongPluginName.dll").write_bytes(b"")

            inv = scan_vst_inventory([root_vst3, root_vst2])
            self.assertEqual(inv["vst3_count"], 2)
            self.assertEqual(inv["vst2_count"], 61)
            self.assertEqual(inv["total"], 63)

            out_json = Path(td) / "vst_inventory.json"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(TOOLS_DIR / "scan_vst_inventory.py"),
                    "--roots",
                    str(root_vst3),
                    str(root_vst2),
                    "--output",
                    str(out_json),
                    "--compact",
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertTrue(out_json.is_file())
            self.assertLess(len(proc.stdout.strip().encode("utf-8")), 1024)
            compact = json.loads(proc.stdout)
            self.assertEqual(compact["total"], 63)
            self.assertTrue(compact["truncated"])

    def test_check_env_and_midi_compact(self) -> None:
        env = check_environment()
        self.assertIn("python_libs", env)
        self.assertIn("external_clis", env)

        proc = subprocess.run(
            [sys.executable, str(TOOLS_DIR / "check_env.py"), "--compact"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertLess(len(proc.stdout.strip().encode("utf-8")), 1024)

        import importlib.util
        if importlib.util.find_spec("mido") is not None:
            import mido
            with tempfile.TemporaryDirectory() as td:
                mid_path = Path(td) / "test.mid"
                mid = mido.MidiFile(ticks_per_beat=480)
                tr = mido.MidiTrack()
                mid.tracks.append(tr)
                tr.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(138), time=0))
                for _ in range(20):
                    tr.append(mido.Message("note_on", note=60, velocity=100, time=0))
                    tr.append(mido.Message("note_off", note=60, velocity=0, time=240))
                mid.save(str(mid_path))

                res = analyze_midi(mid_path)
                self.assertEqual(res["note_count"], 20)
                self.assertIn("FLAT_VELOCITY", res["flags"])
                self.assertIn("ROBOTIC_UNIFORM_DURATION", res["flags"])

                m_proc = subprocess.run(
                    [sys.executable, str(TOOLS_DIR / "analyze_midi.py"), str(mid_path), "--compact"],
                    capture_output=True,
                    text=True,
                    check=True,
                )
                self.assertLess(len(m_proc.stdout.strip().encode("utf-8")), 1024)


if __name__ == "__main__":
    unittest.main()
