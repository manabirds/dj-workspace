# audio_inspect

Read-only CLI inspection tools for WAV audio, FL Studio `.flp` projects, `.fst` presets, `.mid` files, and local VST2/VST3 inventories.
All inspection CLIs support `--compact` to emit a single-line JSON summary under 1 KB for low-token LLM consumption.

## Setup

```bash
python tools/audio_inspect/check_env.py --compact
python -m pip install -r tools/audio_inspect/requirements-inspect.txt
```

## Commands

```bash
# Environment & backend check (pyloudnorm, scipy, soundfile, mido, ffmpeg, ffprobe, sox)
python tools/audio_inspect/check_env.py [--compact] [--strict]

# WAV analysis (ITU-R BS.1770 LUFS via pyloudnorm when available, band balance, stereo/mono, 4s dynamics)
python tools/audio_inspect/analyze_wav.py path/to/track.wav [--json | --compact]

# FLP analysis (header, tempo, channels, structure, per-channel note stats & warnings)
python tools/audio_inspect/analyze_flp.py path/to/project.flp [--json | --compact]

# FST preset inspection & binary diff
python tools/audio_inspect/analyze_fst.py path/to/preset.fst [--json | --compact]
python tools/audio_inspect/analyze_fst.py preset_a.fst --diff preset_b.fst [--json | --compact]

# MIDI inspection (tempo, note count, velocity/duration stats & warnings)
python tools/audio_inspect/analyze_midi.py path/to/clip.mid [--json | --compact]

# Local Windows VST2/VST3 scanner (read-only; vst_inventory.json is gitignored)
python tools/audio_inspect/scan_vst_inventory.py [--output tools/audio_inspect/vst_inventory.json] [--json | --compact]
```
