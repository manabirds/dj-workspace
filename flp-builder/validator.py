"""Project JSON Validator with original vs. remix (kids/dj) profile support.

Design rules (confirmed 2026-12-16):
- Remix branch supports 'kids' and 'dj' profiles, prioritizing motif contour preservation
  over strict original-track gate/structure penalties.
- 7th+ interval (provisional Definition B: pitch_midi >= base_root_midi + 10) is recorded
  in `metrics` only — NEVER used as a pass/fail gate or auto-discard trigger.
"""

from __future__ import annotations

import math
import re
from typing import Any

NOTE_TO_SEMITONE = {
    "C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3,
    "E": 4, "F": 5, "F#": 6, "Gb": 6, "G": 7, "G#": 8,
    "Ab": 8, "A": 9, "A#": 10, "Bb": 10, "B": 11,
}
PITCH_RE = re.compile(r"^([A-Ga-g][#b]?)(-?\d+)$")


def pitch_str_to_midi(pitch: str) -> int:
    m = PITCH_RE.match(pitch.strip())
    if not m:
        raise ValueError(f"Invalid pitch string: {pitch!r}")
    note, octv = m.group(1), int(m.group(2))
    note_norm = note[0].upper() + note[1:]
    return (octv + 1) * 12 + NOTE_TO_SEMITONE[note_norm]


def _extract_contour_directions(pitches: list[int]) -> list[int]:
    """Return sign of pitch intervals (+1 up, -1 down, 0 repeat)."""
    dirs: list[int] = []
    for a, b in zip(pitches, pitches[1:]):
        diff = b - a
        dirs.append(1 if diff > 0 else (-1 if diff < 0 else 0))
    return dirs


def compute_motif_contour_similarity(
    ref_pitches: list[int], cand_pitches: list[int]
) -> float | None:
    """Compute directional contour agreement [0.0, 1.0] over overlapping prefix."""
    ref_dir = _extract_contour_directions(ref_pitches)
    cand_dir = _extract_contour_directions(cand_pitches)
    n = min(len(ref_dir), len(cand_dir))
    if n == 0:
        return None
    matches = sum(1 for i in range(n) if ref_dir[i] == cand_dir[i])
    return round(matches / n, 4)



# --- Production profile / sidechain guard (2026-12-17, user-approved) ---
CLASSIC_PROFILES = {"classic_trance", "original", "classic"}
OTHER_FRAME_PROFILES = {"anime_remix", "modern_trance", "remix"}
_SIDECHAIN_MARKERS = ("sidechain", "side-chain", "ducking", "fruity limiter (sidechain)")

def _iter_strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _iter_strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _iter_strings(v)

def check_production_profile(project):
    """Warn if sidechain elements leak into a classic_trance project."""
    meta = project.get("meta", {}) if isinstance(project, dict) else {}
    profile = str(meta.get("production_profile") or meta.get("mode") or "classic_trance").lower()
    warnings = []
    if profile in CLASSIC_PROFILES:
        targets = []
        for ch in project.get("channels", []):
            targets.append(ch.get("fx"))
        targets.append(project.get("mixer_fx"))
        targets.append(meta.get("element_tags"))
        for s in _iter_strings(targets):
            low = s.lower()
            if any(m in low for m in _SIDECHAIN_MARKERS):
                warnings.append(
                    f"production_profile={profile}: sidechain element '{s}' must not be used in classic Trance; "
                    "move it to anime_remix/modern_trance (remix_and_modern_fx_manifest.json)."
                )
    elif profile not in OTHER_FRAME_PROFILES:
        warnings.append(f"Unknown production_profile '{profile}'; expected classic_trance/anime_remix/modern_trance.")
    return {"production_profile": profile, "warnings": warnings}

def validate_project(
    project: dict[str, Any],
    profile: str = "original",
    remix_target: str | None = None,
    reference_motif_pitches: list[str] | None = None,
) -> dict[str, Any]:
    """Validate a project JSON and compute metrics.

    Args:
        project: Parsed project JSON dict.
        profile: 'original' or 'remix'.
        remix_target: 'kids' or 'dj' when profile == 'remix'.
        reference_motif_pitches: Optional pitch list for motif contour preservation check.
    """
    errors: list[str] = []
    warnings: list[str] = []
    _profile_check = check_production_profile(project)
    warnings.extend(_profile_check["warnings"])

    meta = project.get("meta", {})
    bpm = float(meta.get("bpm", 0))
    total_bars = int(meta.get("total_bars", 0))
    channels = project.get("channels", [])
    patterns = project.get("patterns", [])
    arrangement = project.get("arrangement", {})

    # Basic structural integrity (always checked)
    if bpm <= 0:
        errors.append("meta.bpm must be > 0")
    if total_bars <= 0:
        errors.append("meta.total_bars must be > 0")
    if not channels:
        errors.append("channels must be non-empty")

    ch_map = {c.get("id"): c for c in channels if c.get("id")}
    lead_channels = {
        cid: c for cid, c in ch_map.items()
        if "lead" in cid.lower() or "lead" in str(c.get("name", "")).lower()
    }

    # Collect lead notes & Definition B metrics (pitch >= base_root + 10 semitones)
    lead_notes_total = 0
    def_b_ge_10_count = 0
    lead_midi_sequence: list[int] = []

    for pat in patterns:
        pat_bars = int(pat.get("length_bars", 4))
        pat_beats = pat_bars * 4.0
        for trk in pat.get("tracks", []):
            cid = trk.get("channel_id", "")
            ch_info = ch_map.get(cid, {})
            base_root_str = ch_info.get("base_root")
            base_root_midi = pitch_str_to_midi(base_root_str) if base_root_str else None
            is_lead = cid in lead_channels

            for n in trk.get("notes", []):
                sb = float(n.get("start_beat", 0.0))
                db = float(n.get("duration_beat", 0.0))
                if sb < 0 or sb + db > pat_beats + 1e-6:
                    errors.append(
                        f"Note out of pattern bounds in {pat.get('id')}/{cid}: "
                        f"start={sb}, dur={db}, pat_beats={pat_beats}"
                    )
                if is_lead:
                    midi_val = pitch_str_to_midi(n["pitch"])
                    lead_notes_total += 1
                    lead_midi_sequence.append(midi_val)
                    if base_root_midi is not None and midi_val >= base_root_midi + 10:
                        def_b_ge_10_count += 1

    # Playlist clip bounds check
    for clip in arrangement.get("pattern_clips", []):
        sbar = int(clip.get("start_bar", 1))
        rep = int(clip.get("repeat", 1))
        pat = next((p for p in patterns if p.get("id") == clip.get("pattern_id")), None)
        p_bars = int(pat.get("length_bars", 4)) if pat else 4
        end_bar = sbar + rep * p_bars - 1
        if total_bars > 0 and end_bar > total_bars:
            errors.append(f"Clip {clip.get('pattern_id')} exceeds total_bars ({end_bar} > {total_bars})")

    # Profile-specific checks
    contour_similarity: float | None = None
    if profile == "remix":
        if remix_target not in ("kids", "dj", None):
            warnings.append(f"Unknown remix_target '{remix_target}'; expected 'kids' or 'dj'.")
        if reference_motif_pitches and lead_midi_sequence:
            ref_midis = [pitch_str_to_midi(p) for p in reference_motif_pitches]
            contour_similarity = compute_motif_contour_similarity(ref_midis, lead_midi_sequence)
            if contour_similarity is not None and contour_similarity < 0.50:
                warnings.append(
                    f"Motif contour similarity is low ({contour_similarity:.2f}); "
                    "remix profile prioritizes preserving core motif contour."
                )
        # Note: kids/dj remix profiles allow flexible BPM/structure without failing original-trance gates
        if remix_target == "dj" and not (124 <= bpm <= 145):
            warnings.append(f"DJ remix BPM {bpm} is outside typical 124-145 DJ range (metric/advisory only).")
    else:
        # Original Trance profile advisory checks
        if not (136 <= bpm <= 140):
            warnings.append(f"Original Trance BPM {bpm} outside manifest default [136, 140].")

    def_b_ratio = round(def_b_ge_10_count / lead_notes_total, 4) if lead_notes_total > 0 else 0.0

    return {
        "valid": len(errors) == 0,
        "profile": profile,
        "remix_target": remix_target,
        "errors": errors,
        "warnings": warnings,
        "metrics": {
            "lead_notes_total": lead_notes_total,
            "definition_b_ge_10_count": def_b_ge_10_count,
            "definition_b_ge_10_ratio": def_b_ratio,
            "definition_b_note": "Metrics only (provisional Definition B: pitch >= base_root + 10 semitones); never used for pass/fail or auto-discard.",
            "motif_contour_similarity": contour_similarity,
        },
    }
