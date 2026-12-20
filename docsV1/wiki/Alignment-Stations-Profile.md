# Alignment, Stations, and Profile

Alignment, Stations, and Profile define the corridor control line and finished-grade vertical intent.

## Alignment

Alignment owns horizontal source intent.

Use it to define or edit the horizontal path used by downstream stationing, profile, and corridor evaluation.

## Stations

Stations create the station grid used by section application and review.

Station checks help identify:

- stations outside alignment range
- stations not covered by station rows
- boundary tolerance issues

## Profile

Profile owns finished-grade vertical intent.

Profile supports:

- PVI station/elevation rows
- Preset Data that samples example profile shapes onto the current station rows
- CSV-style input paths where available
- Auto Interpolate Elevations for filling missing elevation rows between known start/end values
- station check review

## Review

Use Plan/Profile Connection Review to check whether Alignment, Stations, and Profile agree before building heavier downstream results.

## Station limits in the 1.1.4 candidate

Correct stations outside the Alignment or extend the Alignment, then rebuild the 3D Centerline and Applied Sections. Within the Alignment, a station beyond the Profile retains its plan position and uses the nearest control elevation with zero grade. Extend the Profile to replace that warning with a designed grade.
