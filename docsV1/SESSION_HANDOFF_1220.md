# FreeCAD 26.3 development handoff

2026-12-20 · Parametric Road 1.1.3 · Windows Portable

Read [the November handoff](SESSION_HANDOFF_1123.md) for the release history and open engineering work. This update covers local development and validation. The package compatibility floor remains FreeCAD 1.0.3. No changes were made to source models, evaluation, persistence, commands, geometry, output contracts or CI.

## 1. Checkout

The local checkout tracks [ganada_1220](https://github.com/ganadara135/CorridorRoad/tree/ganada_1220), created from `ganada_1123` at `333174e85a971102288762f0df18d71d0cf8d43f`. This environment update is limited to development tooling and documentation.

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

## 3. Validation

```powershell
. .\scripts\freecad_environment.ps1
$env:FREECAD_BIN = Resolve-FreeCADBin
$env:QT_QPA_PLATFORM = 'offscreen'
& "C:\FreeCAD\26.3\bin\python.exe" scripts/run_pytest_with_qt.py tests/architecture tests/contracts -q -rs -p no:cacheprovider
.\tests\regression\run_short_term_smokes.ps1
.\tests\regression\run_practical_scope_smokes.ps1
.\tests\regression\run_loft_retirement_gate_smokes.ps1
Remove-Item Env:QT_QPA_PLATFORM
```

| Check | Result |
| --- | --- |
| Environment | Passed, including a native Windows Qt widget |
| Architecture | 9 passed |
| Contracts, all modules | 1,210 passed, 11 pre-existing Watertight Solid skips |
| Short term | 5 passed, including save, reopen, rebuild and unit policies |
| Practical scope | 2 passed, covering T, cross and single-lane roundabout cases |
| Loft retirement gate | 2 passed, including the repeated tree check |

The workflow smoke preserved 352 design, 352 subgrade and 492 daylight facets. FreeCADCmd warned that it could not write user.cfg and system.cfg in this session. Preference persistence remains unverified. See section 5 for the separate GUI run.

## 4. Existing FreeCAD 1.1 documents

Two local fixtures from `C:\Temp` were copied to a separate scratch directory. Both reported schema 4 and program version 1.1R20260928. The original files matched their untouched input copies by SHA-256 after testing.

| Fixture | Objects | Meshes | Compared Json/Id strings | Rebuilt stages |
| --- | ---: | ---: | ---: | --- |
| General road 1014 | 93 | 10 | 107 | Stations, 3D Centerline, Applied Sections, Build Parametric |
| Drainage Save check | 92 | 10 | 98 | Drainage |

For each input, open the copy, recompute, save under a new name, close, reopen and recompute. Compare object names, types, proxy class names, face counts, selected string values and mesh point/facet counts. These checks matched across the 26.3 round trip. No missing or invalid document objects were observed. Rebuild Downstream then completed in memory on each reopened copy.

**Open mesh issue.** FreeCAD reported mesh defects and neighborhood repairs on load. The following four meshes in each file returned true from `Mesh.hasNonManifolds()` on first load, after reopening and after Rebuild Downstream.

- `V1CorridorDesignSurfacePreview`
- `V1CorridorRegionSurface_region_1`
- `V1CorridorRegionSurface_region_1_drainage`
- `V1CorridorDrainageSurfacePreview`

Reproduce in the FreeCAD console with a copy open.

```python
print([o.Name for o in App.ActiveDocument.Objects if o.isDerivedFrom("Mesh::Feature") and o.Mesh.hasNonManifolds()])
```

The checks establish document restoration and selected data stability. They do not establish geometric equivalence to the 1.1 runtime or the cause of the mesh defects. Compare the same inputs in the old runtime before attributing them to 26.3. Inspect the design/drainage shared boundary and verify the surfaces before production export. Keep original files separate.

## 5. Windows GUI verification on a new road

FreeCAD.exe 26.3.0 ran twice with the Windows Qt platform. Each run started with a new document, using the build portion of `tests/regression/smoke_v1_workflow.py` without saving or opening FCStd files. The legacy issues in section 4 are outside the current work scope.

- Parametric Road activated with all 24 workflow commands registered, 10 submenus and 22 visible toolbar actions.
- Project Setup, Plan/Profile, Cross Section, Drainage Review and Earthwork Balance opened and closed through the GUI. Next was exercised in Cross Section and Earthwork Balance. After each close, the 83 object names and 95 selected JSON/ID string values were unchanged.
- Plan/Profile warned about one profile station beyond the alignment. Drainage reported three warnings and zero errors. Earthwork displayed 22 windows.
- Cross Section rendered a drawing with overlapping labels and reported a blocked result. Diagnostic rows at 0, 20 and 80 m reported missing left and right definitions for `sidewalk-basic` and `ditch-trapezoid`. Check how the full-set road preset resolves these definitions before treating the sample as valid. No version-specific cause was established.
- No Python traceback appeared. The restricted session could not write the default preferences or their backups. No full editor save or preference persistence test was performed.
