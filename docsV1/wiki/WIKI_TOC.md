# Parametric Road V1 Wiki Drafts

Published version: `v1.1.3`. Candidate: `v1.1.4`.

These files are draft source pages for the GitHub Wiki.

Current release links:

- GitHub Release: https://github.com/ganadara135/CorridorRoad/releases/tag/v1.1.3
- Tutorial video: https://youtu.be/_xpqwnXPUU8
- FreeCAD Forum: https://forum.freecad.org/viewtopic.php?t=103783

Current local FreeCAD environment:

- FreeCAD version: `26.3.0`
- Workbench path: `%APPDATA%\FreeCAD\v26-3\Mod\CorridorRoad`
- FreeCADCmd: `C:\FreeCAD\26.3\bin\FreeCADCmd.exe`

Recommended publish order:

1. [Home](./Home.md)
2. [Quick Start](./Quick-Start.md)
3. [Workflow](./Workflow.md)
4. [TIN Terrain](./TIN-Terrain.md)
5. [Alignment Stations Profile](./Alignment-Stations-Profile.md)
6. [Superelevation](./Superelevation.md)
7. [SubAssembly Designer](./SubAssembly-Designer.md)
8. [Assembly Region](./Assembly-Region.md)
9. [Intersections](./Intersections.md)
10. [Applied Sections Build Corridor](./Applied-Sections-Build-Corridor.md)
11. [Review](./Review.md)
12. [Earthwork](./Earthwork.md)
13. [Structures Structure Output](./Structures-Structure-Output.md)
14. [Drainage](./Drainage.md)
15. [Troubleshooting](./Troubleshooting.md)
16. [Developer Guide](./Developer-Guide.md)
17. [Menu Reference](./Menu-Reference.md)

Release rule:

- v1 is the primary workflow.
- Superelevation is the source stage after 3D Centerline and before Assembly.
- SubAssembly Designer owns reusable cross-section behavior; Assembly places those definitions and Applied Sections evaluates them.
- Intersections can create maintained Preset Sources for T Intersection, Cross Intersection, and Roundabout workflows.
- Drainage is an active source stage with a Policy, Ditch Runs, points (inlets, outfalls, culverts) and links (pipes included); its checks are a result stage after Applied Sections, reviewed on the Drainage panel's Review tab.
- Advanced hydraulic analysis and automatic pipe sizing remain future work.
- Watertight Solids remains available for compatibility. Development is paused.
- Generated geometry, preview meshes, markers, and reports are outputs, not source truth.
