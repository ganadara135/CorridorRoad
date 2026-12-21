<<<<<<< HEAD
# Parametric Road 1.1.4 release record

[Parametric Road v1.1.4](https://github.com/ganadara135/CorridorRoad/releases/tag/v1.1.4) was published on 2026-12-21 KST. The tag points to [12175fb](https://github.com/ganadara135/CorridorRoad/commit/12175fbab65d548bdee127b87d64601ecf809f57), the merge of PR #53. The main and tag release checks passed.

## Release notes
=======
# Parametric Road 1.1.4 release preparation

Prepared 2026-12-21 KST. The latest published version remains [1.1.3](https://github.com/ganadara135/CorridorRoad/releases/tag/v1.1.3). The candidate is on `ganada_1220`. The validated code through `8418ed5` is on main.

## Draft release notes
>>>>>>> 838e3d529f5bff6b93165a9d77ee6608b571c545

Parametric Road 1.1.4 improves cross-section readability, restores sidewalk and ditch definitions in Full Set Road, and reconnects clipped slopes on tight bends when the terrain and geometry permit it. Build Sections reports invalid stations and the allowable Alignment range. New sample profiles use the actual road length.

After updating, check Stations and regenerate Applied Sections and Build Parametric. Inspect any `daylight_clip_fallback` rows before exporting. Existing profile controls are unchanged. The package minimum remains FreeCAD 1.0.3 and Python 3.10.

<<<<<<< HEAD
## Verification

- Compilation and lint passed. Architecture passed 9 tests and Contracts passed 1,253. The 11 deferred Watertight Solid cases remain skipped.
- FreeCAD 26.3 Portable on Windows passed the new-road GUI checks. See the [handoff](SESSION_HANDOFF_1220.md).
- The bundled Addon Manager installer ran against local ZIPs generated from the release tags in two isolated profiles. Both a clean installation of 1.1.4 and an update from 1.1.3 matched all 658 release files. After restarting FreeCAD, the installed workbench activated and all 24 commands registered in both profiles.
- Online catalog discovery and download were outside the ZIP checks. Review any drainage warnings and retained slope clips before export.
=======
## Checklist

- [x] Prepare package metadata and changelog for 1.1.4 with the candidate date 2026-12-21.
- [x] Verify compile, lint, 9 Architecture and 1,253 Contracts tests. Eleven Watertight Solid cases remain paused.
- [x] Exercise the new-road workflow on FreeCAD 26.3 Portable, Python 3.13 and Qt 6.11.3. See [the handoff](SESSION_HANDOFF_1220.md).
- [ ] Verify installation and update in Addon Manager, restart FreeCAD and check the workflow commands.
- [ ] Review drainage warnings, remaining slope fallbacks and the final release date. Update both dates if publication moves.
- [ ] Merge candidate metadata to main and confirm release-guard. Tag the approved commit as `v1.1.4` and publish GitHub release notes.
- [ ] After publication, update public version links and the forum announcement.
>>>>>>> 838e3d529f5bff6b93165a9d77ee6608b571c545

To roll back a candidate installation, reinstall the [previous published version](https://github.com/ganadara135/CorridorRoad/releases/tag/v1.1.3). Keep separate copies of project documents.

## Reference links

- [Verified development handoff](SESSION_HANDOFF_1220.md)
- [Tutorial](https://youtu.be/_xpqwnXPUU8)
- [Forum thread](https://forum.freecad.org/viewtopic.php?t=103783)

## Archive of the 1.1.3 release

<details>
<summary>November 2026 release record and original checklist</summary>

# Parametric Road Current Release Preparation

Date: 2026-11-23
Status: `1.1.3` released
Scope: post-`1.0.0` v1 updates

## Development Scope After 1.1.3

- Ramp is removed from the active product and development scope.
- Watertight Solid behavior shipped in 1.0.9 remains a compatibility surface, but further development is paused.
- Watertight work is limited to critical defect repair, data-loss prevention, compatibility maintenance, and test preservation.
- The current development and validation runtime is FreeCAD 1.1.1; package metadata retains FreeCAD 1.0.3 as the compatibility floor.
- Documents made with v0 are no longer supported; the legacy object types, panels and commands are gone.

## Purpose

This document tracks release cleanup for the current v1 work after the initial `1.0.0` release baseline.

Use it to keep documentation, release notes, tutorial links, forum messaging, and validation notes aligned for the `1.1.3` release.

## Release Status

- Release version: `1.1.3`
- Release date: `2026-11-23` (KST; GitHub stores the publish time as 2026-11-22 15:34 UTC)
- Tag: `v1.1.3`, on commit `6c334fe`
- GitHub Release: https://github.com/ganadara135/CorridorRoad/releases/tag/v1.1.3
- Previous release: `1.1.2`, `2026-11-15`, https://github.com/ganadara135/CorridorRoad/releases/tag/v1.1.2
- Tutorial video: https://youtu.be/_xpqwnXPUU8
- Forum thread: https://forum.freecad.org/viewtopic.php?t=103783

Post-release tasks:

- [x] `package.xml` version/date updated to `1.1.3` / `2026-11-23`.
- [x] `CHANGELOG.md` carries the `1.1.3` release section.
- [x] GUI checked by the user on 2026-11-22: stations past the Profile, Overlap clipping, curve sampling.
- [x] GUI checked by the user on 2026-11-23: intersection low points on the Drainage Review tab, the sample Alignment curve.
- [x] Merged to `main`, `v1.1.3` tag pushed and GitHub Release published on 2026-11-23; the release guard passed on the `main` push and the `v1.1.3` tag push.
- [ ] FreeCAD manual smoke QA for the published tag.
- [ ] GitHub Wiki pages updated from the local `docsV1/wiki/` drafts.
- [ ] Forum announcement for `1.1.2` or `1.1.3`, if wanted; the `1.1.0` thread is linked above.

## Current User-Facing Scope

Available or actively represented in the current v1 workflow:

- shared `3D Centerline` stage after Plan/Profile review
- Superelevation source editing after `3D Centerline`, with station sample review and Applied Sections handoff
- Superelevation Auto Calculate for Alignment-criteria-based crossfall rows
- Assembly and continuous Region source editing
- Structures source editing with Native/External geometry source modes
- Structure connection points for drainage-ready ports
- Native inlet, pipe culvert, outlet, and headwall 3D review details
- Drainage Elements, Policies, and Flow Routes
- Drainage editor empty-start behavior with explicit preset loading
- Structure-backed Drainage Flow Network preview
- Drainage Review tables for pipeline candidates, segments, networks, and junctions
- Build Corridor Region Boundary and Surface Transition review
- Intersections starter sources with multi-alignment Region review and automatic 3D Centerline preview generation
- existing Watertight Solids target discovery and package behavior, retained as paused compatibility

## Current Future Work

Keep these listed as future or incremental work:

- advanced hydraulic analysis
- automatic pipe sizing
- full drainage reports
- complete drawing-sheet production
- complete LandXML/DXF/IFC coverage
- terrain-inclusive final boolean composition after independent watertight target validation

## Documentation Cleanup Checklist

- [x] README scope updated from Drainage placeholder wording to current Drainage source/editor workflow.
- [x] Addon overview updated for 3D Centerline, Drainage Flow Routes, Structures connection points, and Watertight Solids.
- [x] Wiki Home updated for current toolbar order and current scope.
- [x] Wiki Quick Start updated with Review Plan/Profile, 3D Centerline, Structures after Regions, Drainage, and Watertight Solids.
- [x] Wiki Troubleshooting updated for Drainage Flow Network, Structure preview, and Watertight Solids.
- [x] Wiki Structures page updated for drainage-ready native Structure previews.
- [x] Wiki Review page updated for 3D Centerline and Drainage Review.
- [x] CHANGELOG `1.1.1` contains the intersection kernel, the v1 Project Setup panel, the fixed roundabout circulation, the retired legacy objects, panels and commands, and the defect fixes.
- [x] CHANGELOG `1.1.2` contains the Drainage rebuild (Policy, Ditch Runs, points, links, pipes, Flow tab, drawing, Review tab, 3D view), the move of culverts and connection points from Structure to Drainage, result freshness and Rebuild Downstream, the General Road document kind, the removal of Ramp and Override, and the defect fixes.
- [x] CHANGELOG `1.1.3` contains the intersection low points on the Review tab, the sample Alignment, Profile-end station, Overlap clipping and curve sampling fixes, and the removed sample CSVs.
- [x] README, ADDON_OVERVIEW and local Wiki drafts now point to the `1.1.3` release.

## Historical Document Notes

The `1.0.0` release planning and validation records still mention Drainage as a placeholder or under-development stage because that was true for the `2026-05-02` release baseline.

Do not rewrite those historical records as current behavior. Current user-facing behavior is tracked in this document, README, Wiki pages, and the latest changelog section.

## Release Validation Checklist

Before tagging the next release:

1. Restart FreeCAD.
2. Activate the Parametric Road workbench.
3. Confirm toolbar order:
   `Project -> TIN -> Alignment -> Stations/Profile/3D Centerline -> Superelevation -> Assembly/Regions/Structures -> Drainage -> Applied Sections -> Build Corridor -> Review -> Outputs -> AI Assist`
4. Open each primary panel.
5. Run a minimal Alignment -> Stations -> Profile -> 3D Centerline path.
6. Optionally apply Superelevation and confirm sample preview.
7. Apply Assembly and Regions.
8. Optionally apply a Structure and preview it.
9. Open Drainage, let it fill the Ditch Runs from the Regions and Assembly, and Apply.
10. Run Applied Sections.
11. Run Build Corridor.
12. Optionally open Watertight Solids as a compatibility-only check; do not expand targets or workflow coverage.
13. Confirm the report view has no unexpected traceback.

## Release Notes Draft

Suggested short release description:

`Parametric Road 1.1.3: It corrects corridor geometry: PI curves stay within 1 cm of the true curve, stations past the Profile keep their plan position, and clipped sections on sharp turns no longer fold the Daylight surface. The Drainage Review tab also lists the intersection low points.`

The `1.1.2` description, for reference:

`Parametric Road 1.1.2: It rebuilds Drainage: the Drainage panel edits a Policy, Ditch Runs, points (inlets, outfalls, culverts) and links (a link with a diameter is a pipe), draws the flowline with them above its tabs, checks the flow, reviews it on a Review tab and shows it in the 3D view. Culverts and connection points moved from Structure to Drainage, results record what they were built from so Rebuild Downstream rebuilds only the stale ones, and Ramp and Override are removed.`

The `1.1.1` description, for reference:

`Parametric Road 1.1.1 builds every intersection (T, Cross and Roundabout) with one parametric kernel from a stored spec, moves Project Setup to a v1 panel, and retires the legacy (v0) object types and panels. Documents made with v0 are no longer supported; documents made with the v1 workflow are unaffected.`

Suggested highlights:

- PI curves stay within 1 cm of the true curve. Saved Alignments change only when Apply is pressed in the panel, and stations after a curve can then move by a few centimetres.
- Stations before or past the Profile keep their true plan position and are reported as fallback frames.
- Clipped sections on sharp turns no longer fold the Daylight surface. Rebuild the Applied Sections of an existing document to apply this.
- The Drainage Review tab lists the low points the intersection kernel reports.
- The sample Alignment's curve is tangent to its straights.

The `1.1.1` highlights, for reference:

- One parametric intersection kernel builds T, Cross and Roundabout from a stored spec and the roads' Applied Sections; the Intersection panel loads, checks and applies the spec.
- Project Setup is a v1 panel with the same fields; Apply no longer recomputes the whole document, and a stored Coordinate Workflow is kept.
- Roundabouts always circulate counter-clockwise (KDS and AASHTO are right-hand traffic).
- The cross section viewer shows intersection rows across the kernel clip span, lists stations by road, and keeps Next/Previous on the current road.
- The Structure Output and Review TIN buttons work again.
- Legacy (v0) object types, panels and hidden commands are gone; documents made with v0 are no longer supported.

## Tag Readiness

For future release work, do not tag the next release until:

- focused tests for Structures, Drainage, 3D Centerline, Build Corridor, and Watertight Solids pass
- manual FreeCAD smoke QA is complete
- [x] `CHANGELOG.md` is converted from `Unreleased` into the intended version/date section
- [x] `package.xml` version/date is updated for the intended tag
- final `git status` contains only intended release changes

Current packaging state:

- `package.xml` declares version `1.1.3` and date `2026-11-23`.
- The release tag is `v1.1.3`.

</details>
