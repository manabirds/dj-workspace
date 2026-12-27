"""WAV audio analysis CLI (pure numpy + standard library wave/struct fallback)."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
import sys
import wave
from pathlib import Path
from typing import Any

import numpy as np

try:
    import pyloudnorm as pyln  # type: ignore
except ImportError:
    pyln = None

FREQ_BANDS: dict[str, tuple[float, float]] = {
    "sub": (20.0, 60.0),
    "kick_body": (60.0, 120.0),
    "low_mid": (120.0, 250.0),
    "mid": (250.0, 2000.0),
    "high_mid": (2000.0, 8000.0),
    "air": (8000.0, 20000.0),
}


def compute_md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_wav_riff_fallback(path: Path) -> tuple[np.ndarray, int, int]:
    """Read PCM or IEEE-float WAV using RIFF chunk parsing (handles 24-bit & float32)."""
    raw = path.read_bytes()
    if len(raw) < 12 or raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise ValueError(f"Not a valid RIFF/WAVE file: {path}")

    pos = 12
    audio_format = None
    channels = 1
    sample_rate = 44100
    bits_per_sample = 16
    data_bytes = b""

    while pos + 8 <= len(raw):
        chunk_id = raw[pos : pos + 4]
        chunk_size = struct.unpack_from("<I", raw, pos + 4)[0]
        pos += 8
        chunk_data = raw[pos : pos + chunk_size]
        pos += chunk_size + (chunk_size & 1)

        if chunk_id == b"fmt " and len(chunk_data) >= 16:
            audio_format, channels, sample_rate, _, _, bits_per_sample = struct.unpack_from(
                "<HHIIHH", chunk_data, 0
            )
            if audio_format == 0xFFFE and len(chunk_data) >= 40:
                sub_format = struct.unpack_from("<H", chunk_data, 24)[0]
                audio_format = sub_format
        elif chunk_id == b"data":
            data_bytes = chunk_data
            break

    if audio_format is None or not data_bytes:
        raise ValueError(f"Missing fmt or data chunk in WAV: {path}")

    if audio_format == 3 and bits_per_sample == 32:
        arr = np.frombuffer(data_bytes, dtype="<f4").astype(np.float64)
    elif audio_format == 3 and bits_per_sample == 64:
        arr = np.frombuffer(data_bytes, dtype="<f8").astype(np.float64)
    elif audio_format == 1 and bits_per_sample == 8:
        arr = (np.frombuffer(data_bytes, dtype=np.uint8).astype(np.float64) - 128.0) / 128.0
    elif audio_format == 1 and bits_per_sample == 16:
        arr = np.frombuffer(data_bytes, dtype="<i2").astype(np.float64) / 32768.0
    elif audio_format == 1 and bits_per_sample == 24:
        n_samples = len(data_bytes) // 3
        b = np.frombuffer(data_bytes[: n_samples * 3], dtype=np.uint8).reshape(n_samples, 3)
        signed = (
            b[:, 0].astype(np.int32)
            | (b[:, 1].astype(np.int32) << 8)
            | (b[:, 2].astype(np.int32) << 16)
        )
        signed = np.where(signed & 0x800000, signed - 0x1000000, signed)
        arr = signed.astype(np.float64) / 8388608.0
    elif audio_format == 1 and bits_per_sample == 32:
        arr = np.frombuffer(data_bytes, dtype="<i4").astype(np.float64) / 2147483648.0
    else:
        raise ValueError(f"Unsupported WAV format={audio_format}, bits={bits_per_sample}")

    n_frames = len(arr) // channels
    arr = arr[: n_frames * channels].reshape(n_frames, channels)
    return arr, sample_rate, bits_per_sample


def load_wav(path: Path) -> tuple[np.ndarray, int, int]:
    """Load WAV as float64 array of shape (frames, channels) in [-1, 1]."""
    try:
        with wave.open(str(path), "rb") as wf:
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            sample_rate = wf.getframerate()
            n_frames = wf.getnframes()
            raw = wf.readframes(n_frames)
        bit_depth = sampwidth * 8
        if sampwidth == 1:
            arr = (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128.0) / 128.0
        elif sampwidth == 2:
            arr = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
        elif sampwidth == 3:
            b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
            signed = (
                b[:, 0].astype(np.int32)
                | (b[:, 1].astype(np.int32) << 8)
                | (b[:, 2].astype(np.int32) << 16)
            )
            signed = np.where(signed & 0x800000, signed - 0x1000000, signed)
            arr = signed.astype(np.float64) / 8388608.0
        elif sampwidth == 4:
            arr = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
        else:
            raise ValueError(f"Unsupported sample width: {sampwidth}")
        n = len(arr) // channels
        return arr[: n * channels].reshape(n, channels), sample_rate, bit_depth
    except (wave.Error, EOFError):
        return _read_wav_riff_fallback(path)


def _db(val: float, floor: float = -120.0) -> float:
    if val <= 1e-12:
        return floor
    return round(float(20.0 * math.log10(val)), 2)


def _k_weighted_lufs_approx(samples: np.ndarray, sr: int) -> float:
    """Estimate integrated LUFS using frequency-domain ITU-R BS.1770 K-weighting."""
    if len(samples) == 0:
        return -70.0
    n = len(samples)
    freqs = np.fft.rfftfreq(n, d=1.0 / sr)
    # Approximate BS.1770 K-weighting magnitude response:
    # Stage 1: High-shelf (+4 dB above ~1500 Hz)
    f_shelf = 1500.0
    shelf_gain = 1.0 + 0.585 * (freqs**2) / (freqs**2 + f_shelf**2)
    # Stage 2: High-pass (RLB filter, cutoff ~38 Hz)
    f_hp = 38.0
    hp_gain = (freqs**2) / (freqs**2 + f_hp**2 + 1e-12)
    k_mag = shelf_gain * hp_gain

    channel_energies = []
    for ch in range(samples.shape[1]):
        spec = np.fft.rfft(samples[:, ch]) * k_mag
        weighted = np.fft.irfft(spec, n=n)
        channel_energies.append(float(np.mean(weighted**2)))

    mean_square = float(np.sum(channel_energies))
    if mean_square <= 1e-12:
        return -70.0
    return round(-0.691 + 10.0 * math.log10(mean_square), 2)


def _compute_band_balance(mono: np.ndarray, sr: int) -> dict[str, float | None]:
    if len(mono) < 64:
        return {k: None for k in FREQ_BANDS}
    n_fft = min(8192, max(256, 2 ** int(math.floor(math.log2(len(mono))))))
    step = max(1, n_fft // 2)
    window = np.hanning(n_fft)
    win_norm = float(np.sum(window**2))

    acc_power = np.zeros(n_fft // 2 + 1, dtype=np.float64)
    frames = 0
    for start in range(0, len(mono) - n_fft + 1, step):
        seg = mono[start : start + n_fft] * window
        spec = np.fft.rfft(seg)
        acc_power += (np.abs(spec) ** 2) / (win_norm * n_fft)
        frames += 1

    if frames == 0:
        seg = np.zeros(n_fft, dtype=np.float64)
        seg[: len(mono)] = mono
        spec = np.fft.rfft(seg * window)
        acc_power = (np.abs(spec) ** 2) / (win_norm * n_fft)
        frames = 1

    psd = acc_power / frames
    # Account for one-sided rfft symmetry (double non-DC, non-Nyquist bins)
    if len(psd) > 2:
        psd[1:-1] *= 2.0
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / sr)
    nyquist = sr / 2.0

    bands: dict[str, float | None] = {}
    for name, (lo, hi) in FREQ_BANDS.items():
        if lo >= nyquist:
            bands[name] = None
            continue
        hi_eff = min(hi, nyquist)
        mask = (freqs >= lo) & (freqs < hi_eff)
        if not np.any(mask):
            bands[name] = -120.0
            continue
        band_rms = math.sqrt(float(np.sum(psd[mask])))
        bands[name] = _db(band_rms)
    return bands


def _pearson_corr(a: np.ndarray, b: np.ndarray) -> float | None:
    if len(a) < 2 or np.std(a) < 1e-12 or np.std(b) < 1e-12:
        return None
    val = float(np.corrcoef(a, b)[0, 1])
    if math.isnan(val) or math.isinf(val):
        return None
    return round(val, 4)


def _compute_stereo_metrics(samples: np.ndarray, sr: int) -> dict[str, Any]:
    if samples.shape[1] < 2:
        return {
            "is_stereo": False,
            "pearson_correlation": None,
            "low_end_lt120hz_correlation": None,
            "phase_warning": False,
        }
    left = samples[:, 0]
    right = samples[:, 1]
    overall = _pearson_corr(left, right)

    n = len(left)
    freqs = np.fft.rfftfreq(n, d=1.0 / sr)
    mask = freqs < 120.0
    spec_l = np.fft.rfft(left)
    spec_r = np.fft.rfft(right)
    spec_l[~mask] = 0.0
    spec_r[~mask] = 0.0
    low_l = np.fft.irfft(spec_l, n=n)
    low_r = np.fft.irfft(spec_r, n=n)
    low_corr = _pearson_corr(low_l, low_r)

    phase_warning = (overall is not None and overall < 0.0) or (
        low_corr is not None and low_corr < 0.5
    )
    return {
        "is_stereo": True,
        "pearson_correlation": overall,
        "low_end_lt120hz_correlation": low_corr,
        "phase_warning": phase_warning,
    }


def _compute_dynamics_4s(mono: np.ndarray, sr: int) -> dict[str, Any]:
    win_len = max(1, int(round(4.0 * sr)))
    if len(mono) == 0:
        return {
            "window_sec": 4.0,
            "window_count": 0,
            "min_rms_db": -120.0,
            "median_rms_db": -120.0,
            "max_rms_db": -120.0,
            "break_drop_delta_db": 0.0,
        }

    rms_dbs: list[float] = []
    for start in range(0, len(mono), win_len):
        chunk = mono[start : start + win_len]
        if len(chunk) < max(1, win_len // 4) and rms_dbs:
            continue
        rms = float(np.sqrt(np.mean(chunk**2)))
        rms_dbs.append(_db(rms))

    if not rms_dbs:
        rms_dbs = [_db(float(np.sqrt(np.mean(mono**2))))]

    arr = np.array(rms_dbs, dtype=np.float64)
    min_db = round(float(np.min(arr)), 2)
    med_db = round(float(np.median(arr)), 2)
    max_db = round(float(np.max(arr)), 2)
    return {
        "window_sec": 4.0,
        "window_count": len(rms_dbs),
        "min_rms_db": min_db,
        "median_rms_db": med_db,
        "max_rms_db": max_db,
        "break_drop_delta_db": round(max_db - min_db, 2),
    }


def _measure_lufs(samples: np.ndarray, sr: int) -> tuple[float, str]:
    """Measure integrated LUFS via pyloudnorm (ITU-R BS.1770) or numpy fallback."""
    if pyln is not None and sr > 0 and len(samples) >= int(0.4 * sr):
        try:
            meter = pyln.Meter(sr)
            data = samples[:, 0] if samples.shape[1] == 1 else samples
            val = float(meter.integrated_loudness(data))
            if not (math.isnan(val) or math.isinf(val)):
                return round(val, 2), "pyloudnorm"
        except Exception:
            pass
    return _k_weighted_lufs_approx(samples, sr), "numpy_approx"


def analyze_wav(wav_path: Path) -> dict[str, Any]:
    """Analyze a WAV file and return structured metrics."""
    samples, sr, bit_depth = load_wav(wav_path)
    n_frames, channels = samples.shape
    duration_sec = round(n_frames / float(sr), 3) if sr > 0 else 0.0
    mono = np.mean(samples, axis=1) if channels > 1 else samples[:, 0]

    peak_lin = float(np.max(np.abs(samples))) if n_frames > 0 else 0.0
    rms_lin = float(np.sqrt(np.mean(samples**2))) if n_frames > 0 else 0.0
    peak_dbfs = _db(peak_lin)
    rms_dbfs = _db(rms_lin)
    crest_factor_db = round(peak_dbfs - rms_dbfs, 2) if n_frames > 0 else 0.0
    dc_offset = round(float(np.mean(mono)), 6) if n_frames > 0 else 0.0
    clip_samples = int(np.sum(np.abs(samples) >= 0.999)) if n_frames > 0 else 0
    lufs_val, lufs_backend = _measure_lufs(samples, sr)

    return {
        "file": wav_path.name,
        "path": str(wav_path),
        "md5": compute_md5(wav_path),
        "basic": {
            "sample_rate": sr,
            "bit_depth": bit_depth,
            "channels": channels,
            "frames": n_frames,
            "duration_sec": duration_sec,
        },
        "levels": {
            "peak_dbfs": peak_dbfs,
            "rms_dbfs": rms_dbfs,
            "crest_factor_db": crest_factor_db,
            "lufs_approx": lufs_val,
            "lufs_integrated": lufs_val,
            "lufs_backend": lufs_backend,
            "dc_offset": dc_offset,
            "clip_samples": clip_samples,
        },
        "band_balance_db": _compute_band_balance(mono, sr),
        "stereo": _compute_stereo_metrics(samples, sr),
        "dynamics_4s": _compute_dynamics_4s(mono, sr),
    }


def format_compact(report: dict[str, Any]) -> dict[str, Any]:
    """Return compact (<1 KB) JSON summary for LLM consumption."""
    lv = report["levels"]
    st = report["stereo"]
    dy = report["dynamics_4s"]
    flags: list[str] = []
    if lv["clip_samples"] > 0:
        flags.append("CLIPPING")
    if st.get("phase_warning"):
        flags.append("PHASE_WARNING")
    if dy.get("window_count", 0) >= 2 and dy.get("break_drop_delta_db", 0.0) < 2.0:
        flags.append("FLAT_DYNAMICS")

    return {
        "file": report["file"],
        "dur": report["basic"]["duration_sec"],
        "lufs": lv["lufs_integrated"],
        "peak": lv["peak_dbfs"],
        "rms": lv["rms_dbfs"],
        "crest": lv["crest_factor_db"],
        "sub_corr": st.get("low_end_lt120hz_correlation"),
        "delta_4s": dy.get("break_drop_delta_db"),
        "clip": lv["clip_samples"],
        "flags": flags,
    }


def format_markdown(report: dict[str, Any]) -> str:
    b = report["basic"]
    lv = report["levels"]
    st = report["stereo"]
    dy = report["dynamics_4s"]
    lines = [
        f"# WAV Analysis: {report['file']}",
        f"- **MD5**: `{report['md5']}`",
        f"- **Format**: {b['sample_rate']} Hz / {b['bit_depth']}-bit / {b['channels']}ch / {b['duration_sec']}s",
        "",
        "## Levels",
        f"- Peak: `{lv['peak_dbfs']} dBFS` | RMS: `{lv['rms_dbfs']} dBFS` | Crest: `{lv['crest_factor_db']} dB`",
        f"- LUFS (approx K-weighted): `{lv['lufs_approx']} LUFS`",
        f"- DC Offset: `{lv['dc_offset']}` | Clip Samples (|x|>=0.999): `{lv['clip_samples']}`",
        "",
        "## Band Balance (RMS dB)",
    ]
    for band, val in report["band_balance_db"].items():
        lines.append(f"- {band}: `{val if val is not None else 'N/A'} dB`")

    lines.append("")
    lines.append("## Stereo / Mono Compatibility")
    if st["is_stereo"]:
        lines.append(
            f"- Overall L/R Correlation: `{st['pearson_correlation']}` | "
            f"Low-end (<120Hz) Correlation: `{st['low_end_lt120hz_correlation']}` | "
            f"Phase Warning: `{st['phase_warning']}`"
        )
    else:
        lines.append("- Mono file (1ch)")

    lines.extend([
        "",
        "## Dynamics (4s Windows)",
        f"- Windows: `{dy['window_count']}` | Min: `{dy['min_rms_db']} dB` | "
        f"Median: `{dy['median_rms_db']} dB` | Max: `{dy['max_rms_db']} dB` | "
        f"Break/Drop Delta: `{dy['break_drop_delta_db']} dB`",
    ])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Analyze a WAV audio file (levels, bands, stereo, dynamics).")
    parser.add_argument("input_wav", type=Path, help="Path to input .wav file")
    parser.add_argument("--json", action="store_true", help="Output machine-readable JSON")
    parser.add_argument("--compact", action="store_true", help="Output compact 1-line JSON (<1 KB)")
    args = parser.parse_args(argv)

    if not args.input_wav.is_file():
        print(f"Error: File not found: {args.input_wav}", file=sys.stderr)
        return 1

    try:
        report = analyze_wav(args.input_wav)
    except Exception as exc:
        print(f"Error analyzing WAV: {exc}", file=sys.stderr)
        return 1

    if args.compact:
        print(json.dumps(format_compact(report), separators=(",", ":"), ensure_ascii=False))
    elif args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(format_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
