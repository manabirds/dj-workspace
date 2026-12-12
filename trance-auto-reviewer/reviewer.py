import argparse
import hashlib
import json
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path

import librosa
import numpy as np
import pyloudnorm as pyln
import soundfile as sf
from google import genai
from google.genai import types

try:
    import pyflp

    HAS_PYFLP = True
except ImportError:
    HAS_PYFLP = False

# ==========================================
# 設定・パス定義
# ==========================================
BASE_DIR = Path(__file__).resolve().parent
GUIDE_PATH = BASE_DIR / "classic_trance_production_guide.md"
WORKSPACE_DIR = BASE_DIR / "workspace"
DIST_DIR = BASE_DIR.parent / "dist"
FLP_PROJECTS_DIR = BASE_DIR.parent / "flp-builder" / "projects"
STEMS_DIR = WORKSPACE_DIR / "stems"
REPORTS_DIR = BASE_DIR / "reports"
STATE_PATH = BASE_DIR / ".reviewer_state.json"

GEMINI_MODEL = "gemini-3.8-flash"
FALLBACK_MODELS = [
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.8-pro",
]

FREQ_BANDS = {
    "ultra_low_20_35Hz": (20, 35),
    "sub_bass_35_100Hz": (35, 100),
    "mid_bass_100_250Hz": (100, 250),
    "mud_box_250_500Hz": (250, 500),
    "core_mid_500_2000Hz": (500, 2000),
    "presence_2000_6000Hz": (2000, 6000),
    "air_high_6000_16000Hz": (6000, 16000),
}


# ==========================================
# 1. 状態管理（スケジューラー重複実行防止）
# ==========================================
def load_state() -> dict:
    if STATE_PATH.exists():
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    return {"processed_files": {}, "processed_stems": {}}


def save_state(state: dict) -> None:
    STATE_PATH.write_text(
        json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def get_file_signature(filepath: Path) -> str:
    stat = filepath.stat()
    raw = f"{filepath.name}_{stat.st_size}_{stat.st_mtime}"
    return hashlib.md5(raw.encode()).hexdigest()


def get_dir_signature(dirpath: Path) -> str:
    parts = []
    for p in sorted(dirpath.glob("*.wav")):
        stat = p.stat()
        parts.append(f"{p.name}_{stat.st_size}_{stat.st_mtime}")
    return hashlib.md5("|".join(parts).encode()).hexdigest()


def is_file_ready(filepath: Path, wait_sec: float = 2.0) -> bool:
    """FL Studioの書き出しが完了しているか（ファイルサイズが安定しているか）確認"""
    try:
        size1 = filepath.stat().st_size
        if wait_sec > 0:
            time.sleep(wait_sec)
        size2 = filepath.stat().st_size
        return size1 == size2 and size1 > 0
    except OSError:
        return False


# ==========================================
# 2. WAV 音響・周波数・位相・ダイナミクス推移解析
# ==========================================
def _safe_lufs(meter: pyln.Meter, audio: np.ndarray) -> float | None:
    """無音や極短チャンクでも例外を出さずにLUFSを算出する"""
    if len(audio) < int(meter.rate * 0.4):
        return None
    if np.max(np.abs(audio)) < 1e-7:
        return -70.0
    try:
        val = float(meter.integrated_loudness(audio))
        if np.isinf(val) or np.isnan(val):
            return -70.0
        return round(val, 2)
    except Exception:
        return None


def _compute_band_energies(mono: np.ndarray, sr: int) -> dict[str, float]:
    if len(mono) < 64:
        return {name: -100.0 for name in FREQ_BANDS}
    n_fft = min(4096, 2 ** int(np.floor(np.log2(len(mono)))))
    n_fft = max(n_fft, 256)
    S = np.abs(librosa.stft(mono, n_fft=n_fft))
    freqs = librosa.fft_frequencies(sr=sr, n_fft=n_fft)
    power = S**2

    bands: dict[str, float] = {}
    for name, (low_hz, high_hz) in FREQ_BANDS.items():
        idx = np.where((freqs >= low_hz) & (freqs < high_hz))[0]
        if len(idx) == 0:
            bands[name] = -100.0
        else:
            bands[name] = round(
                float(10 * np.log10(np.mean(power[idx, :]) + 1e-12)), 2
            )
    return bands


def _phase_correlation(left: np.ndarray, right: np.ndarray) -> float:
    if np.std(left) > 1e-9 and np.std(right) > 1e-9:
        val = float(np.corrcoef(left, right)[0, 1])
        return 1.0 if np.isnan(val) else round(val, 3)
    return 1.0


def _format_mmss(seconds: float) -> str:
    total = int(round(seconds))
    return f"{total // 60:02d}:{total % 60:02d}"


def analyze_dynamics_timeline(
    data: np.ndarray,
    sr: int,
    meter: pyln.Meter,
    segment_sec: float = 15.0,
) -> tuple[list[dict], dict]:
    """時間帯別のLUFS・クレストファクター・帯域バランス推移を解析する"""
    total_samples = len(data)
    duration_sec = total_samples / sr
    if duration_sec <= 0:
        return [], {}

    # 短い音源でも最低2〜4区間は取れるように調整
    effective_seg = segment_sec
    if duration_sec < segment_sec * 2:
        effective_seg = max(2.0, duration_sec / 4.0)

    seg_samples = max(int(effective_seg * sr), int(sr * 0.5))
    timeline: list[dict] = []

    for start in range(0, total_samples, seg_samples):
        end = min(start + seg_samples, total_samples)
        if end - start < int(sr * 0.5):
            continue
        chunk = data[start:end]
        left = chunk[:, 0]
        right = chunk[:, 1] if chunk.shape[1] > 1 else left
        mono = np.mean(chunk, axis=1)

        peak_db = round(float(20 * np.log10(np.max(np.abs(chunk)) + 1e-12)), 2)
        rms_db = round(float(20 * np.log10(np.sqrt(np.mean(mono**2)) + 1e-12)), 2)
        crest = round(peak_db - rms_db, 2)
        lufs = _safe_lufs(meter, chunk)
        bands = _compute_band_energies(mono, sr)

        timeline.append(
            {
                "time_range": f"{_format_mmss(start / sr)}-{_format_mmss(end / sr)}",
                "start_sec": round(start / sr, 1),
                "end_sec": round(end / sr, 1),
                "short_term_lufs": lufs,
                "rms_dbfs": rms_db,
                "peak_dbfs": peak_db,
                "crest_factor_db": crest,
                "stereo_phase_correlation": _phase_correlation(left, right),
                "low_20_100Hz_db": round(
                    (bands["ultra_low_20_35Hz"] + bands["sub_bass_35_100Hz"]) / 2, 2
                ),
                "mid_250_2000Hz_db": round(
                    (bands["mud_box_250_500Hz"] + bands["core_mid_500_2000Hz"]) / 2, 2
                ),
                "high_2000_16000Hz_db": round(
                    (bands["presence_2000_6000Hz"] + bands["air_high_6000_16000Hz"])
                    / 2,
                    2,
                ),
            }
        )

    valid_lufs = [t for t in timeline if t["short_term_lufs"] is not None]
    summary: dict = {}
    if valid_lufs:
        loudest = max(valid_lufs, key=lambda x: x["short_term_lufs"])
        quietest = min(valid_lufs, key=lambda x: x["short_term_lufs"])
        crests = [t["crest_factor_db"] for t in timeline]
        summary = {
            "segment_count": len(timeline),
            "segment_sec": round(effective_seg, 1),
            "lufs_dynamic_spread_db": round(
                loudest["short_term_lufs"] - quietest["short_term_lufs"], 2
            ),
            "loudest_segment": {
                "time_range": loudest["time_range"],
                "lufs": loudest["short_term_lufs"],
                "crest_factor_db": loudest["crest_factor_db"],
            },
            "quietest_segment": {
                "time_range": quietest["time_range"],
                "lufs": quietest["short_term_lufs"],
                "crest_factor_db": quietest["crest_factor_db"],
            },
            "min_crest_factor_db": min(crests),
            "max_crest_factor_db": max(crests),
        }

    return timeline, summary


def analyze_wav(
    wav_path: Path, segment_sec: float = 15.0, include_timeline: bool = True
) -> dict:
    data, sr = sf.read(str(wav_path), always_2d=True)
    left = data[:, 0]
    right = data[:, 1] if data.shape[1] > 1 else left
    mono = np.mean(data, axis=1)

    meter = pyln.Meter(sr)
    lufs = _safe_lufs(meter, data)
    peak_db = float(20 * np.log10(np.max(np.abs(data)) + 1e-12))
    rms_db = float(20 * np.log10(np.sqrt(np.mean(mono**2)) + 1e-12))
    crest_factor = round(peak_db - rms_db, 2)
    phase_correlation = _phase_correlation(left, right)
    bands = _compute_band_energies(mono, sr)

    try:
        tempo, _ = librosa.beat.beat_track(y=mono, sr=sr)
        estimated_bpm = round(float(np.atleast_1d(tempo)[0]), 1)
    except Exception:
        estimated_bpm = 0.0

    result = {
        "file_name": wav_path.name,
        "duration_sec": round(len(mono) / sr, 1),
        "sample_rate": sr,
        "estimated_bpm": estimated_bpm,
        "integrated_lufs": lufs,
        "rms_dbfs": round(rms_db, 2),
        "sample_peak_dbfs": round(peak_db, 2),
        "crest_factor_db": crest_factor,
        "stereo_phase_correlation": phase_correlation,
        "frequency_bands_relative_db": bands,
    }

    if include_timeline:
        timeline, summary = analyze_dynamics_timeline(
            data, sr, meter, segment_sec=segment_sec
        )
        result["dynamics_summary"] = summary
        result["dynamics_timeline"] = timeline

    return result


# ==========================================
# 2b. 複数ステム一括比較解析
# ==========================================
def analyze_stems_directory(stem_dir: Path, segment_sec: float = 15.0) -> dict:
    wav_files = sorted(stem_dir.glob("*.wav"))
    if not wav_files:
        raise FileNotFoundError(f"ステムWAVが見つかりません: {stem_dir}")

    stems: dict[str, dict] = {}
    for wav_path in wav_files:
        stems[wav_path.stem] = analyze_wav(
            wav_path, segment_sec=segment_sec, include_timeline=False
        )

    # 基準ステムの決定（kick を優先、なければ最も音圧が高いステム）
    ref_name = next(
        (name for name in stems if "kick" in name.lower()),
        max(
            stems.keys(),
            key=lambda k: stems[k]["rms_dbfs"],
        ),
    )
    ref_metrics = stems[ref_name]
    ref_lufs = ref_metrics["integrated_lufs"]

    relative_levels: dict[str, dict] = {}
    for name, m in stems.items():
        lufs_diff = (
            round(m["integrated_lufs"] - ref_lufs, 2)
            if (m["integrated_lufs"] is not None and ref_lufs is not None)
            else None
        )
        relative_levels[name] = {
            "integrated_lufs": m["integrated_lufs"],
            "lufs_diff_vs_ref_db": lufs_diff,
            "rms_diff_vs_ref_db": round(m["rms_dbfs"] - ref_metrics["rms_dbfs"], 2),
            "sample_peak_dbfs": m["sample_peak_dbfs"],
            "stereo_phase_correlation": m["stereo_phase_correlation"],
        }

    # 周波数帯域ごとの競合・マスキングリスク分析
    masking_analysis: dict[str, dict] = {}
    for band_name in FREQ_BANDS:
        ranked = sorted(
            (
                (name, m["frequency_bands_relative_db"][band_name])
                for name, m in stems.items()
            ),
            key=lambda x: x[1],
            reverse=True,
        )
        top1_name, top1_db = ranked[0]
        if len(ranked) > 1:
            top2_name, top2_db = ranked[1]
            gap = round(top1_db - top2_db, 2)
            if top1_db <= -70.0:
                status = "negligible_energy"
            elif gap < 3.0:
                status = "high_masking_risk"
            elif gap < 6.0:
                status = "moderate_overlap"
            else:
                status = "well_separated"
            masking_analysis[band_name] = {
                "dominant_stem": top1_name,
                "dominant_db": top1_db,
                "runner_up_stem": top2_name,
                "runner_up_db": top2_db,
                "separation_gap_db": gap,
                "status": status,
            }
        else:
            masking_analysis[band_name] = {
                "dominant_stem": top1_name,
                "dominant_db": top1_db,
                "status": "single_stem",
            }

    return {
        "project_name": stem_dir.name,
        "stem_count": len(stems),
        "reference_stem": ref_name,
        "relative_levels_vs_reference": relative_levels,
        "band_masking_analysis": masking_analysis,
        "stems_detail": stems,
    }


# ==========================================
# 3. FLP プロジェクト構造解析
# ==========================================
def parse_flp(flp_path: Path) -> dict:
    if not HAS_PYFLP:
        return {"status": "pyflp_not_installed"}
    try:
        project = pyflp.parse(str(flp_path))
        channels = [
            {"name": ch.name, "type": type(ch).__name__}
            for ch in project.channels
            if getattr(ch, "name", None)
        ]
        inserts = [
            {
                "index": ins.index,
                "name": ins.name,
                "volume": getattr(ins, "volume", None),
                "pan": getattr(ins, "pan", None),
                "stereo_separation": getattr(ins, "stereo_separation", None),
            }
            for ins in project.mixer
            if getattr(ins, "name", None)
        ]
        return {
            "flp_file": flp_path.name,
            "tempo": getattr(project, "tempo", None),
            "channel_count": len(channels),
            "channels_sample": channels[:30],
            "named_mixer_inserts": inserts,
        }
    except Exception as e:
        return {"status": "parse_warning", "flp_file": flp_path.name, "detail": str(e)}


def find_matching_flp(target_path: Path) -> dict | None:
    same_name_flp = target_path.with_suffix(".flp")
    if same_name_flp.exists():
        return parse_flp(same_name_flp)

    # 同じディレクトリ内の最新 .flp → workspace/ → dist/ の順に探索
    search_dirs = [target_path.parent, WORKSPACE_DIR, DIST_DIR]
    candidates: list[Path] = []
    for d in search_dirs:
        if d.exists():
            candidates.extend(d.glob("*.flp"))
    if not candidates:
        return None
    latest = max(candidates, key=lambda p: p.stat().st_mtime)
    return parse_flp(latest)


# ==========================================
# 3b. flp-builder 設計JSON 深度解析（配線・不協和音・低域濁り・音価）
# ==========================================
_NOTE_BASE = {
    "C": 0, "C#": 1, "DB": 1, "D": 2, "D#": 3, "EB": 3,
    "E": 4, "F": 5, "F#": 6, "GB": 6, "G": 7, "G#": 8,
    "AB": 8, "A": 9, "A#": 10, "BB": 10, "B": 11,
}
_NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def _pitch_to_midi(pitch_str: str) -> int | None:
    if not isinstance(pitch_str, str) or len(pitch_str) < 2:
        return None
    p = pitch_str.strip().upper()
    if p[-1].isdigit():
        # 例: F#1, C-1
        idx = len(p) - 1
        while idx > 0 and (p[idx - 1].isdigit() or p[idx - 1] == "-"):
            idx -= 1
        name_part = p[:idx]
        try:
            octave = int(p[idx:])
        except ValueError:
            return None
        if name_part not in _NOTE_BASE:
            return None
        return (octave + 1) * 12 + _NOTE_BASE[name_part]
    return None


def _midi_to_name(midi: int) -> str:
    return f"{_NOTE_NAMES[midi % 12]}{(midi // 12) - 1}"


def _key_pitch_classes(key_str: str | None) -> set[int] | None:
    if not key_str:
        return None
    k = key_str.strip()
    is_minor = k.lower().endswith("m") and not k.lower().endswith("maj")
    root_name = k[:-1].upper() if is_minor else k.replace("maj", "").strip().upper()
    if root_name not in _NOTE_BASE:
        return None
    root = _NOTE_BASE[root_name]
    intervals = [0, 2, 3, 5, 7, 8, 10] if is_minor else [0, 2, 4, 5, 7, 9, 11]
    return {(root + iv) % 12 for iv in intervals}


def analyze_project_json(json_path: Path) -> dict:
    """flp-builder のプロジェクトJSONから配線問題・不協和音・低域濁り・音価を解析する"""
    data = json.loads(json_path.read_text(encoding="utf-8"))
    meta = data.get("meta", {})
    channels = data.get("channels", [])
    patterns = {p["id"]: p for p in data.get("patterns", []) if "id" in p}
    arrangement = data.get("arrangement", {})
    sections = arrangement.get("sections", [])
    clips = arrangement.get("pattern_clips", [])

    ch_map = {c["id"]: c for c in channels if "id" in c}

    # --- 1. Mixer Insert 重複・FX 危険パターン監査 ---
    insert_groups: dict[int, list[str]] = {}
    fx_warnings: list[dict] = []
    for ch in channels:
        ins = ch.get("mixer_insert")
        name = ch.get("name", ch.get("id", "unknown"))
        role = ch.get("role", "")
        fx = ch.get("fx", [])
        if ins is not None:
            insert_groups.setdefault(ins, []).append(f"{name} ({ch.get('plugin', '')})")

        if ("bass" in role.lower() or "sub" in name.lower()) and any(
            bad in f for f in fx for bad in ("Flanger", "Chorus", "Phaser", "Reeverb")
        ):
            fx_warnings.append(
                {
                    "channel": name,
                    "mixer_insert": ins,
                    "issue": "低域・サブ系チャンネルに空間/モジュレーション系FXが挿さっており、位相崩壊・モノラル互換性低下のリスクがあります。",
                    "fx": fx,
                }
            )
        if "Fruity Reeverb 2" in fx and fx[-1] == "Fruity Reeverb 2":
            fx_warnings.append(
                {
                    "channel": name,
                    "mixer_insert": ins,
                    "issue": "Fruity Reeverb 2 がインサート直挿しで、後段に EQ（200-300Hzローカット/ハイカット）がありません。",
                    "fx": fx,
                }
            )
        if "Gross Beat" in fx and "bass" in role.lower():
            fx_warnings.append(
                {
                    "channel": name,
                    "mixer_insert": ins,
                    "issue": "Bass系に Gross Beat が使用されています（クラシックスタイル・ノーサイドチェイン原則との整合性およびアタックのクリックノイズに注意）。",
                    "fx": fx,
                }
            )

    insert_conflicts = [
        {"mixer_insert": ins, "channels": chs}
        for ins, chs in sorted(insert_groups.items())
        if len(chs) > 1
    ]

    # --- 2. タイムライン展開 & 不協和音 / 低域濁り / スケール外音解析 ---
    # 16分音符グリッド (0.25 beat) ごとに発音イベントを集計
    grid_events: dict[int, list[tuple[str, str, int, float, float]]] = {}
    bass_kick_overlaps = 0
    bass_total_notes = 0
    out_of_scale_samples: list[dict] = []
    scale_pcs = _key_pitch_classes(meta.get("key"))

    for clip in clips:
        pat = patterns.get(clip.get("pattern_id"))
        if not pat:
            continue
        pat_len_bars = pat.get("length_bars", 1)
        start_bar = clip.get("start_bar", 1)
        repeat = clip.get("repeat", 1)

        for r in range(repeat):
            clip_start_beat = (start_bar - 1 + r * pat_len_bars) * 4.0
            for tr in pat.get("tracks", []):
                ch_id = tr.get("channel_id", "")
                ch_info = ch_map.get(ch_id, {})
                role = ch_info.get("role", "")
                ch_name = ch_info.get("name", ch_id)
                if role in ("drums", "drum", "fx", "sfx", "percussion") or "kick" in ch_name.lower() or "drum" in ch_name.lower():
                    continue

                for n in tr.get("notes", []):
                    midi = _pitch_to_midi(n.get("pitch", ""))
                    if midi is None:
                        continue
                    sb = clip_start_beat + float(n.get("start_beat", 0.0))
                    dur = max(0.125, float(n.get("duration_beat", 0.25)))

                    if role.lower() == "bass":
                        bass_total_notes += 1
                        if (float(n.get("start_beat", 0.0)) % 1.0) < 0.05:
                            bass_kick_overlaps += 1

                    if scale_pcs is not None and (midi % 12) not in scale_pcs:
                        if len(out_of_scale_samples) < 30:
                            bar_num = int(sb // 4) + 1
                            out_of_scale_samples.append(
                                {
                                    "bar": bar_num,
                                    "channel": ch_name,
                                    "pitch": n.get("pitch"),
                                }
                            )

                    start_step = int(round(sb * 4))
                    end_step = max(start_step + 1, int(round((sb + dur) * 4)))
                    for step in range(start_step, end_step):
                        grid_events.setdefault(step, []).append(
                            (ch_id, ch_name, midi, sb, dur)
                        )

    semitone_clashes: list[dict] = []
    low_end_mud: list[dict] = []
    seen_clash_keys: set[tuple] = set()
    seen_mud_keys: set[tuple] = set()

    for step, evs in sorted(grid_events.items()):
        if len(evs) < 2:
            continue
        bar_num = (step // 16) + 1
        beat_in_bar = ((step % 16) / 4.0) + 1.0

        # 低域濁りチェック（MIDI <= 52 = E3以下 で異なるピッチが2音以上同時発音）
        low_evs = [e for e in evs if e[2] <= 52]
        low_pitches = sorted({e[2] for e in low_evs})
        if len(low_pitches) >= 2:
            # オクターブ違いだけ（mod 12 が同じ）は許容し、それ以外を濁り候補とする
            if len({p % 12 for p in low_pitches}) >= 2:
                mud_key = (bar_num, tuple(low_pitches))
                if mud_key not in seen_mud_keys and len(low_end_mud) < 25:
                    seen_mud_keys.add(mud_key)
                    low_end_mud.append(
                        {
                            "bar": bar_num,
                            "beat": beat_in_bar,
                            "pitches": [_midi_to_name(p) for p in low_pitches],
                            "channels": sorted({e[1] for e in low_evs}),
                        }
                    )

        # 半音ぶつかり（短2度/長7度/短9度）チェック（別チャンネル間を優先表示）
        for i in range(len(evs)):
            for j in range(i + 1, len(evs)):
                c1, n1, m1, _, _ = evs[i]
                c2, n2, m2, _, _ = evs[j]
                diff_mod = abs(m1 - m2) % 12
                if diff_mod in (1, 11) and c1 != c2:
                    pair_key = (bar_num, tuple(sorted([n1, n2])), tuple(sorted([m1 % 12, m2 % 12])))
                    if pair_key not in seen_clash_keys and len(semitone_clashes) < 30:
                        seen_clash_keys.add(pair_key)
                        semitone_clashes.append(
                            {
                                "bar": bar_num,
                                "beat": beat_in_bar,
                                "pair": f"{n1} ({_midi_to_name(m1)}) vs {n2} ({_midi_to_name(m2)})",
                            }
                        )

    return {
        "design_file": json_path.name,
        "meta": meta,
        "sections": sections,
        "mixer_audit": {
            "insert_conflicts": insert_conflicts,
            "fx_warnings": fx_warnings,
        },
        "harmony_and_midi_audit": {
            "total_bass_notes": bass_total_notes,
            "bass_on_kick_beat_count": bass_kick_overlaps,
            "semitone_clash_count": len(semitone_clashes),
            "semitone_clashes_sample": semitone_clashes[:15],
            "low_end_mud_count": len(low_end_mud),
            "low_end_mud_sample": low_end_mud[:15],
            "out_of_scale_count": len(out_of_scale_samples),
            "out_of_scale_sample": out_of_scale_samples[:15],
        },
    }


def find_matching_design_json(target_path: Path) -> dict | None:
    """flp-builder/projects/ 内の同名設計JSONがあれば詳細解析して返す"""
    if not FLP_PROJECTS_DIR.exists():
        return None
    json_path = FLP_PROJECTS_DIR / f"{target_path.stem}.json"
    if not json_path.exists():
        return None
    try:
        return analyze_project_json(json_path)
    except Exception as e:
        return {"design_file": json_path.name, "parse_error": str(e)}


# ==========================================
# 4. Gemini API 添削レポート生成
# ==========================================
def _generate_with_fallback(
    client: genai.Client,
    model_name: str,
    contents: list,
    guide_text: str,
) -> str:
    """503/429/404 時にフォールバックモデルへ自動切替して生成する"""
    candidates = [model_name] + [m for m in FALLBACK_MODELS if m != model_name]
    last_err: Exception | None = None
    for idx, candidate in enumerate(candidates):
        try:
            response = client.models.generate_content(
                model=candidate,
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=guide_text,
                    temperature=0.3,
                ),
            )
            if idx > 0:
                print(f"[INFO] フォールバックモデル '{candidate}' で生成成功しました。")
            return response.text
        except Exception as e:
            last_err = e
            msg = str(e)
            if any(code in msg for code in ("503", "429", "404", "UNAVAILABLE", "RESOURCE_EXHAUSTED")):
                print(f"[WARN] モデル '{candidate}' で一時エラー ({msg[:120]}...)。次を試行します。")
                time.sleep(2.0)
                continue
            raise
    raise last_err  # type: ignore[misc]


def generate_review_report(
    wav_path: Path,
    wav_metrics: dict,
    flp_metrics: dict | None,
    guide_text: str,
    model_name: str = GEMINI_MODEL,
) -> str:
    client = genai.Client()

    print(f"[{datetime.now().strftime('%H:%M:%S')}] Uploading {wav_path.name}...")
    audio_file = client.files.upload(file=str(wav_path))

    prompt = (
        "提出された音声ファイルと、Pythonで抽出した音響解析データ（時間帯別ダイナミクス推移含む）・"
        "FLP構造データを照合し、システム指示の制作・ミキシング基準に従って実践的な添削レポートを"
        "Markdown形式で作成してください。\n\n"
        "【音響解析データ（時間帯別ダイナミクス推移含む）】\n"
        f"{json.dumps(wav_metrics, indent=2, ensure_ascii=False)}\n\n"
        "【FLPプロジェクト解析データ】\n"
        f"{json.dumps(flp_metrics or {'status': 'no_matching_flp_found'}, indent=2, ensure_ascii=False)}\n\n"
        "【出力構成】\n"
        "1. 総合評価＆目標基準とのギャップ（LUFS / クレストファクター / モノラル互換性）\n"
        "2. 時間帯別ダイナミクス推移評価（ブレイクダウンの抑揚 / ビルドアップの抜け / ドロップの潰れ有無）\n"
        "3. キック＆ベースの低域診断（30Hz以下カット / 50-65Hzの芯 / SubとMidの分離・位相）\n"
        "4. 250Hz〜500Hzの箱鳴り・濁りチェック\n"
        "5. メインリード＆パッドの空間・M/Sバランス・フィルターワーク評価\n"
        "6. FL Studio ミキサー上で今すぐ実行すべき具体的修正アクション（優先度順・Hz/dB数値付き）"
    )

    try:
        return _generate_with_fallback(
            client, model_name, [audio_file, prompt], guide_text
        )
    finally:
        client.files.delete(name=audio_file.name)


def find_matching_notes_md(target_path: Path) -> str | None:
    """同じディレクトリ内の *改善点.md を読み込む"""
    candidates = sorted(
        target_path.parent.glob(f"{target_path.stem}*改善点*.md"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        fallback = target_path.parent / "改善点.md"
        if fallback.exists():
            candidates = [fallback]
    if not candidates:
        return None
    return candidates[0].read_text(encoding="utf-8")


def generate_project_review_report(
    flp_path: Path,
    flp_metrics: dict,
    design_audit: dict | None,
    notes_md: str | None,
    guide_text: str,
    model_name: str = GEMINI_MODEL,
) -> str:
    """WAV未書き出し時の .flp + 設計JSON + 改善点.md に基づく設計・MIDI・ミキサー添削レポート"""
    client = genai.Client()

    prompt = (
        "提出されたプロジェクトファイル（.flp）・設計JSONの音楽理論/配線監査データ・制作メモ（改善点.md）を照合し、"
        "システム指示の制作・ミキシング基準およびプラグイン固有の癖を踏まえて、実践的な添削レポートをMarkdown形式で作成してください。\n\n"
        f"【対象プロジェクト】{flp_path.name}\n\n"
        "【設計JSON 配線・MIDI・不協和音監査データ】\n"
        f"{json.dumps(design_audit or {'status': 'no_design_json_found'}, indent=2, ensure_ascii=False)}\n\n"
        "【FLP構造解析データ】\n"
        f"{json.dumps(flp_metrics, indent=2, ensure_ascii=False)}\n\n"
        "【制作者メモ（改善点.md）】\n"
        f"{notes_md or 'なし'}\n\n"
        "【出力構成】\n"
        "1. 楽曲レベルの総合判断（今の構成・メロディ・展開で完成を目指すべきか、それともコード/メロ/アルペジオ/パッド等から見直すべきか明確に判定）\n"
        "2. 音楽理論・MIDI・不協和音診断（半音衝突・低域濁り・スケール外音・ベースとキックの被り）\n"
        "3. Mixer配線・プラグイン固有の癖診断（Insert重複、`Sylenth1` / `Sytrus` / `3x Osc` / `FLEX` / `Reeverb 2` / `Gross Beat` / `Flanger` 等の具体的問題と修正）\n"
        "4. 展開・アレンジメント評価（Intro / Breakdown / Build-up / Drop の引き算・トランジション・単調さ回避）\n"
        "5. 今すぐ実行すべき具体的修正アクション（優先度順・flp-builder JSON / FL Studio ミキサー双方の数値・設定指示付き）"
    )

    return _generate_with_fallback(client, model_name, [prompt], guide_text)


def generate_stems_report(
    stems_analysis: dict,
    flp_metrics: dict | None,
    guide_text: str,
    model_name: str = GEMINI_MODEL,
) -> str:
    client = genai.Client()

    prompt = (
        "複数ステムの一括音響解析・帯域競合（マスキング）比較データとFLP構造データを照合し、"
        "システム指示の制作・ミキシング基準に従ってステム間のバランス＆棲み分け添削レポートを"
        "Markdown形式で作成してください。\n\n"
        "【複数ステム比較・マスキング解析データ】\n"
        f"{json.dumps(stems_analysis, indent=2, ensure_ascii=False)}\n\n"
        "【FLPプロジェクト解析データ】\n"
        f"{json.dumps(flp_metrics or {'status': 'no_matching_flp_found'}, indent=2, ensure_ascii=False)}\n\n"
        "【出力構成】\n"
        "1. ステム間の全体レベルバランス評価（Kick基準のdB差・各パートの位置づけ）\n"
        "2. 帯域別マスキングリスク診断（`high_masking_risk` / `moderate_overlap` 帯域の原因と分離策）\n"
        "3. 低域（Kick vs Sub Bass vs Mid Bass）の位相・帯域棲み分け評価\n"
        "4. 中高域（Lead vs Pluck vs Pad）のM/S・空間分離評価\n"
        "5. FL Studio ミキサー上でのステム別EQ・フェーダー修正アクション（Hz/dB数値付き）"
    )

    return _generate_with_fallback(client, model_name, [prompt], guide_text)


# ==========================================
# 5. Git 自動コミット連携（AGENTS.md準拠）
# ==========================================
def git_auto_commit(report_paths: list[Path], push: bool = False) -> None:
    if not report_paths:
        return

    try:
        repo_root = subprocess.check_output(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=str(BASE_DIR),
            text=True,
            stderr=subprocess.PIPE,
        ).strip()
    except subprocess.CalledProcessError as e:
        print(f"[WARN] Gitリポジトリが見つからないため自動コミットをスキップ: {e.stderr}")
        return

    # 絶対に .wav / .flp / .reviewer_state.json を入れないため reports/*.md のみ明示指定
    md_paths = [str(p.resolve()) for p in report_paths if p.suffix.lower() == ".md"]
    if not md_paths:
        return

    try:
        subprocess.run(
            ["git", "add", "--", *md_paths],
            cwd=repo_root,
            check=True,
            capture_output=True,
            text=True,
        )
        diff_check = subprocess.run(
            ["git", "diff", "--cached", "--quiet"],
            cwd=repo_root,
        )
        if diff_check.returncode == 0:
            print("[INFO] コミット対象の変更はありません。")
            return

        names = ", ".join(p.name for p in report_paths[:3])
        if len(report_paths) > 3:
            names += f" (+{len(report_paths) - 3} more)"
        msg = f"[gemini] docs(review): add review report ({names})"

        subprocess.run(
            ["git", "commit", "-m", msg],
            cwd=repo_root,
            check=True,
            capture_output=True,
            text=True,
        )
        print(f"[GIT] コミット完了: {msg}")

        if push:
            subprocess.run(
                ["git", "push"],
                cwd=repo_root,
                check=True,
                capture_output=True,
                text=True,
            )
            print("[GIT] リモートへ push 完了")
    except subprocess.CalledProcessError as e:
        print(f"[WARN] Git自動コミット/プッシュ中にエラーが発生しました: {e.stderr or e}")


# ==========================================
# 6. メイン処理
# ==========================================
def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Classic & Uplifting TRANCE Auto-Reviewer"
    )
    parser.add_argument(
        "--model",
        type=str,
        default=GEMINI_MODEL,
        help=f"使用するGeminiモデル名（デフォルト: {GEMINI_MODEL}）",
    )
    parser.add_argument(
        "--watch-dir",
        type=Path,
        action="append",
        default=None,
        help="監視対象ディレクトリ（複数指定可。未指定時は workspace/ と ../dist/ を監視）",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="レポート出力先ディレクトリ（未指定時は reports/）",
    )
    parser.add_argument(
        "--include-flp",
        action="store_true",
        help="WAVが未書き出しの .flp プロジェクト（設計JSON・改善点.md含む）も添削対象にする",
    )
    parser.add_argument(
        "--file",
        type=Path,
        default=None,
        help="特定のWAVファイルのみ解析する",
    )
    parser.add_argument(
        "--stems",
        type=Path,
        default=None,
        help="複数ステム比較を行うディレクトリパス",
    )
    parser.add_argument(
        "--segment-sec",
        type=float,
        default=15.0,
        help="時間帯別ダイナミクス推移の分割秒数（デフォルト: 15.0）",
    )
    parser.add_argument(
        "--analyze-only",
        action="store_true",
        help="Gemini APIを呼ばずローカル解析（JSON出力）のみ実行する",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help=".reviewer_state.json のキャッシュを無視して再解析する",
    )
    parser.add_argument(
        "--git-commit",
        action="store_true",
        help="生成されたMarkdownレポートを [gemini] プレフィックス付きで自動コミットする",
    )
    parser.add_argument(
        "--git-push",
        action="store_true",
        help="--git-commit 後に git push も実行する",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    out_dir = args.output_dir or REPORTS_DIR
    WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    if not GUIDE_PATH.exists():
        raise FileNotFoundError(f"ガイドラインが見つかりません: {GUIDE_PATH}")

    if not args.analyze_only and not os.environ.get("GEMINI_API_KEY"):
        raise EnvironmentError(
            "環境変数 GEMINI_API_KEY が設定されていません（ローカル解析のみ試す場合は --analyze-only を指定してください）。"
        )

    guide_text = GUIDE_PATH.read_text(encoding="utf-8")
    state = load_state()
    state.setdefault("processed_files", {})
    state.setdefault("processed_stems", {})

    created_reports: list[Path] = []
    timestamp = datetime.now().strftime("%Y%m%d_%H%M")

    # --- A. 複数ステム比較モード ---
    stem_targets: list[Path] = []
    if args.stems:
        stem_targets = [args.stems]
    elif STEMS_DIR.exists() and not args.file:
        stem_targets = sorted(d for d in STEMS_DIR.iterdir() if d.is_dir())

    for stem_dir in stem_targets:
        sig = get_dir_signature(stem_dir)
        if not args.force and state["processed_stems"].get(stem_dir.name) == sig:
            continue

        print(f"ステム比較解析開始: {stem_dir}")
        stems_analysis = analyze_stems_directory(
            stem_dir, segment_sec=args.segment_sec
        )
        flp_metrics = find_matching_flp(WORKSPACE_DIR / f"{stem_dir.name}.wav")

        if args.analyze_only:
            out_json = out_dir / f"{timestamp}_{stem_dir.name}_stems_metrics.json"
            out_json.write_text(
                json.dumps(
                    {"stems_analysis": stems_analysis, "flp_metrics": flp_metrics},
                    indent=2,
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            print(f"[ANALYZE-ONLY] ステム解析JSON出力: {out_json}")
        else:
            report_md = generate_stems_report(
                stems_analysis, flp_metrics, guide_text, model_name=args.model
            )
            report_path = out_dir / f"{timestamp}_{stem_dir.name}_stems_review.md"
            report_path.write_text(report_md, encoding="utf-8")
            print(f"ステム添削レポート出力完了: {report_path}")
            created_reports.append(report_path)
            state["processed_stems"][stem_dir.name] = sig
            save_state(state)

    # --- B. 単体ミックスダウンWAV解析モード ---
    watch_dirs = args.watch_dir or [d for d in (WORKSPACE_DIR, DIST_DIR) if d.exists()]
    flp_targets: list[Path] = []
    if args.file:
        if args.file.exists() and args.file.suffix.lower() == ".flp":
            wav_files = []
            flp_targets = [args.file]
        else:
            wav_files = [args.file] if args.file.exists() else []
    elif args.stems:
        wav_files = []
    else:
        wav_files = []
        for wd in watch_dirs:
            wav_files.extend(sorted(wd.glob("*.wav")))
        if args.include_flp:
            wav_stems = {w.stem for w in wav_files}
            for wd in watch_dirs:
                for fp in sorted(wd.glob("*.flp"), key=lambda p: p.stat().st_mtime, reverse=True):
                    if fp.stem not in wav_stems:
                        flp_targets.append(fp)

    if not wav_files and not stem_targets and not flp_targets:
        dirs_str = ", ".join(str(d) for d in watch_dirs)
        print(f"対象ファイルなし: {dirs_str} に .wav を配置してください。")
        return

    for wav_path in wav_files:
        state_key = f"{wav_path.parent.name}/{wav_path.name}"
        sig = get_file_signature(wav_path)
        if not args.force and state["processed_files"].get(state_key) == sig:
            continue

        print(f"新規/更新WAV検知: {wav_path}")
        if not is_file_ready(wav_path, wait_sec=0.5 if args.analyze_only else 2.0):
            print(f"書き込み中のためスキップします: {wav_path.name}")
            continue

        wav_metrics = analyze_wav(wav_path, segment_sec=args.segment_sec)
        flp_metrics = find_matching_flp(wav_path)
        design_info = find_matching_design_json(wav_path)
        if design_info and isinstance(flp_metrics, dict):
            flp_metrics["flp_builder_design"] = design_info

        if args.analyze_only:
            out_json = out_dir / f"{timestamp}_{wav_path.stem}_metrics.json"
            out_json.write_text(
                json.dumps(
                    {"wav_metrics": wav_metrics, "flp_metrics": flp_metrics},
                    indent=2,
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            print(f"[ANALYZE-ONLY] 解析JSON出力: {out_json}")
        else:
            report_md = generate_review_report(
                wav_path, wav_metrics, flp_metrics, guide_text, model_name=args.model
            )
            report_path = out_dir / f"{timestamp}_{wav_path.stem}_review.md"
            report_path.write_text(report_md, encoding="utf-8")
            print(f"添削レポート出力完了: {report_path}")
            created_reports.append(report_path)
            state["processed_files"][state_key] = sig
            save_state(state)

    # --- C. WAV未書き出しプロジェクト（.flp + 設計JSON + 改善点.md）解析モード ---
    for flp_path in flp_targets:
        state_key = f"{flp_path.parent.name}/{flp_path.name}"
        sig = get_file_signature(flp_path)
        if not args.force and state["processed_files"].get(state_key) == sig:
            continue

        print(f"プロジェクト解析開始: {flp_path}")
        flp_metrics = parse_flp(flp_path)
        design_audit = find_matching_design_json(flp_path)
        notes_md = find_matching_notes_md(flp_path)

        if args.analyze_only:
            out_json = out_dir / f"{timestamp}_{flp_path.stem}_project_metrics.json"
            out_json.write_text(
                json.dumps(
                    {"flp_metrics": flp_metrics, "design_audit": design_audit},
                    indent=2,
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            print(f"[ANALYZE-ONLY] プロジェクト解析JSON出力: {out_json}")
        else:
            report_md = generate_project_review_report(
                flp_path, flp_metrics, design_audit, notes_md, guide_text, model_name=args.model
            )
            report_path = out_dir / f"{timestamp}_{flp_path.stem}_review.md"
            report_path.write_text(report_md, encoding="utf-8")
            print(f"プロジェクト添削レポート出力完了: {report_path}")
            created_reports.append(report_path)
            state["processed_files"][state_key] = sig
            save_state(state)

    if args.git_commit and created_reports:
        git_auto_commit(created_reports, push=args.git_push)


if __name__ == "__main__":
    main()
