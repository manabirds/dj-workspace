# audio_inspect

Read-only CLI inspection tools for WAV audio, FL Studio `.flp` projects, and `.fst` preset binaries.

## Commands

```bash
# WAV analysis (levels, band balance, stereo/mono compatibility, 4s dynamics)
python tools/audio_inspect/analyze_wav.py path/to/track.wav [--json]

# FLP analysis (header, tempo, channels, structure, per-channel note stats & warnings)
python tools/audio_inspect/analyze_flp.py path/to/project.flp [--json]

# FST preset inspection & binary diff
python tools/audio_inspect/analyze_fst.py path/to/preset.fst [--json]
python tools/audio_inspect/analyze_fst.py preset_a.fst --diff preset_b.fst [--json]
```
