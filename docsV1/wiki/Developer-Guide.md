# Developer Guide

Parametric Road v1 development should follow the source -> evaluation -> result -> output -> presentation layering.

## Key Directories

- `freecad/Corridor_Road/init_gui.py`
- `freecad/Corridor_Road/v1/commands/`
- `freecad/Corridor_Road/v1/models/source/`
- `freecad/Corridor_Road/v1/models/result/`
- `freecad/Corridor_Road/v1/models/output/`
- `freecad/Corridor_Road/v1/services/`
- `freecad/Corridor_Road/v1/ui/`
- `docsV1/`

## Ownership Rule

Durable design intent belongs in source models.

Generated geometry, preview objects, report rows, and exchange packages are outputs.

## Preferred Flow

1. Add or update source contracts.
2. Add evaluation services.
3. Store result models.
4. Map results to output packages.
5. Present outputs through task panels or review viewers.

## Tests

Use FreeCAD Python for tests that depend on FreeCAD modules.

Development environment:

- FreeCAD version: `26.3.0`
- Workbench path: clone the repository under the active FreeCAD `Mod` directory
- Set `FREECAD_BIN` to the FreeCAD `bin` directory on each development computer
- Run `scripts/check_freecad_environment.ps1` to validate GUI, command-line, and Python executables

Run from the repository root in PowerShell with the FreeCAD 26.3 Portable runtime.

```powershell
& "C:\FreeCAD\26.3\bin\python.exe" -m pip install --prefix .dev-py313 -r requirements-dev.txt
.\scripts\check_freecad_environment.ps1
.\scripts\run_local_validation.ps1 -Tier Full
```

Full runs compilation, lint, Architecture and Contracts. Verify GUI changes separately in FreeCAD. The former standalone smoke runners were retired.

See the [development handoff](https://github.com/ganadara135/CorridorRoad/blob/main/docsV1/SESSION_HANDOFF_1220.md).
