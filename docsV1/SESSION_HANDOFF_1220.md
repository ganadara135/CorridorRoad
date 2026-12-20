# FreeCAD 26.3 development handoff

Updated 2026-12-21 KST for Parametric Road 1.1.3 on Windows Portable.

## 1. Checkout

Use [ganada_1220](https://github.com/ganadara135/CorridorRoad/tree/ganada_1220). The branch started at `333174e` and the portable setup landed in `4724f02`. The package minimum remains FreeCAD 1.0.3. See [the November handoff](SESSION_HANDOFF_1123.md) for release history. The decisions below supersede its open questions about daylight ties and station limits.

## 2. Runtime and setup

| Component | Verified value |
| --- | --- |
| FreeCAD | 26.3.0, build 20261203, bdfd04f95 |
| Installation | `C:\FreeCAD\26.3\` |
| Workbench | `%APPDATA%\FreeCAD\v26-3\Mod\CorridorRoad\freecad\Corridor_Road` |
| Python | `C:\FreeCAD\26.3\bin\python.exe`, 3.13.18 |
| Qt and PySide6 | 6.11.3 |
| Validation | pytest 8.4.2, flake8 7.2.0 |

Run from the repository root. The packages are already installed locally in the ignored `.dev-py313\Lib\site-packages`. On a fresh checkout install them with the bundled interpreter.

```powershell
& "C:\FreeCAD\26.3\bin\python.exe" -m pip install --prefix .dev-py313 -r requirements-dev.txt
.\scripts\check_freecad_environment.ps1
```

The session used official PyPI wheels with pip's `--no-index --find-links` because the shell could not resolve PyPI. The portable installation and system Python were left unchanged.

- `scripts/freecad_environment.ps1` initializes project imports and the local package path. Explicit paths and `FREECAD_BIN` take priority over the portable default. Check old overrides if another version appears. The portable platform DLLs are in `C:\FreeCAD\26.3\lib\qt6\plugins\platforms`. Without this path, the offscreen Project Setup smoke aborted.
- `scripts/check_freecad_environment.ps1` verifies the workbench location, runtime, Part, Qt widget creation and the version ranges in `requirements-dev.txt`.
- `scripts/run_pytest_with_qt.py` keeps pytest and sys local to main. The earlier runner lost its global pytest binding during FreeCAD/Qt startup.

## 3. Current validation

From the workbench root in PowerShell, run the complete local checks with the bundled Python.

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
try {
    .\scripts\run_local_validation.ps1 -Tier Full
} finally {
    Remove-Item Env:QT_QPA_PLATFORM -ErrorAction SilentlyContinue
}
```

The combined 26.3 run on December 21 collected 1,273 cases. Architecture passed 9 and Contracts passed 1,253. All 11 skips are explicit Watertight Solid deferrals under milestone M8. There were no errors or failures. The GUI checks below ran separately.

The Short-term, Practical Scope and Loft Retirement Gate runners, their standalone scripts and VS Code tasks were retired on December 21. Full now runs compilation, flake8, Architecture and Contracts. ContractsFull runs all contract modules. The Contracts tier alone omits the three slow modules listed in the validation script. Older execution records refer to removed files. The last committed runner versions are available at `4724f02`. The current suite does not provide identical end-to-end coverage of the retired scripts.

## 4. Engineering changes

- Full Set Road now resolves the left and right sidewalk and trapezoidal ditch definitions. Cross Section separates labels and width cells and supports hover details. Check the preview at STA 0, 20 and 80 m and use Next.
- A new sample Profile follows the linked Alignment station limits. It scales the PVI, vertical curve and elevation differences together to preserve grades. Existing user-authored profiles remain unchanged.
- Stations beyond a known Alignment extent block frame placement. A requested range outside the limits returns an error. Invalid extra stations are excluded and reported alongside valid rows. Applied Sections reports the offending values and allowed range even when the stored centerline is stale. Within the Alignment, stations outside the Profile retain the plan frame, nearest elevation and zero grade with a warning.
- Daylight surface generation reconstructs clipped runs between verified existing-ground hits. A folded strip can widen its anchors within one slope reach on each side. Source Applied Sections stay unchanged. Inspect `daylight_clip_tie` and `daylight_clip_fallback` in the surface quality rows. Missing terrain, insufficient anchors, incompatible breaklines, ownership boundaries or unsafe triangles can leave the original clip in place. Review these areas before export.

## 5. Windows GUI checks and limits

FreeCAD 26.3 ran with the Windows Qt platform on a new road with an R120 m alignment and 20 m transitions. The project used terrain, a sample Profile, 20 m Stations, 3D Centerline, Superelevation, Full Set Road, Basic Road regions and Drainage. Build Sections and Build Parametric produced 83 objects and 352 design, 352 subgrade and 466 daylight facets.

- Plan/Profile reported seven successful bridge checks and no warnings or errors after the end station matched 174.925 m. Ground sampling returned 14 of 14 hits.
- Cross Section showed 20 width cells at STA 20. The preview was checked at widths from 280 to 860 pixels. Closing the viewer preserved the object names and 95 selected JSON and ID values.
- In a disposable test document, station inputs of -10.000 and 184.925 m blocked Build Sections and showed the allowed range of 0.000 to 174.925 m. Restoring valid inputs cleared the errors.
- An independent R8 m, 45-degree test mesh tied six clipped rows and had 180 facets. FreeCAD found no non-manifold edges or self-intersections. Contract cases also cover mirrored turns, cut and fill, supplemental rows and 90-degree bends.

Existing FCStd migration is outside this work. The earlier legacy mesh observations remain in the history at `4724f02`. Preference backup writes were restricted during GUI verification. Preference persistence remains unverified. Review the separate drainage warnings before release. No main merge, release, Wiki update or forum announcement is part of this handoff.
