"""Clipped section lines stay on their own slope and leave no folded Daylight facets."""

import math
from dataclasses import replace

import pytest

from freecad.Corridor_Road.v1.models.result.applied_section import (
    AppliedSection,
    AppliedSectionFrame,
    AppliedSectionPoint,
)
from freecad.Corridor_Road.v1.models.result.applied_section_set import AppliedSectionSet, AppliedSectionStationRow
from freecad.Corridor_Road.v1.models.result.tin_surface import TINSurface, TINTriangle, TINVertex
from freecad.Corridor_Road.v1.models.result.corridor_model import CorridorModel
from freecad.Corridor_Road.v1.services.builders.applied_section_service import (
    _clip_overlapping_applied_sections,
    _nearest_crossing_sections,
)
from freecad.Corridor_Road.v1.services.builders.corridor_surface_geometry_service import (
    CorridorDesignSurfaceGeometryRequest,
    CorridorSurfaceGeometryService,
    _build_daylight_surface_from_side_slope_points,
)

# Road edge at 4 m and elevation 10, a 1:2 slope, a bench, a second slope and the daylight point.
SLOPE_CHAIN = [
    (8.0, 8.0, "side_slope_surface"),
    (9.0, 8.0, "bench_surface"),
    (13.0, 6.0, "side_slope_surface"),
    (13.0, 6.0, "daylight_marker"),
]


def _section(index: int, x: float, y: float, heading_deg: float, *, station=None) -> AppliedSection:
    if station is None:
        station = index * 2.0
    angle = math.radians(heading_deg)
    normal_x, normal_y = -math.sin(angle), math.cos(angle)
    points = []
    for sign, side in ((1.0, "left"), (-1.0, "right")):
        points.append(
            AppliedSectionPoint(
                f"fg:{side}", x + normal_x * sign * 4.0, y + normal_y * sign * 4.0, 10.0, "fg_surface", sign * 4.0, side=side
            )
        )
        for row, (offset, z, role) in enumerate(SLOPE_CHAIN):
            points.append(
                AppliedSectionPoint(
                    f"slope:{side}:{row}",
                    x + normal_x * sign * offset,
                    y + normal_y * sign * offset,
                    z,
                    role,
                    sign * offset,
                    "slope",
                    side,
                )
            )
    return AppliedSection(
        schema_version=1,
        project_id="project:test",
        applied_section_id=f"section:{index}",
        corridor_id="corridor:test",
        alignment_id="alignment:test",
        profile_id="profile:test",
        assembly_id="assembly:test",
        station=station,
        frame=AppliedSectionFrame(station, x, y, 10.0, tangent_direction_deg=heading_deg),
        surface_left_width=4.0,
        surface_right_width=4.0,
        daylight_left_width=9.0,
        daylight_right_width=9.0,
        point_rows=points,
    )


def _kinked_sections(turn_deg: float) -> list[AppliedSection]:
    sections = []
    x = y = 0.0
    for index, heading in enumerate([0.0, 0.0, 0.0, turn_deg, turn_deg, turn_deg]):
        sections.append(_section(index, x, y, heading))
        x += 2.0 * math.cos(math.radians(heading))
        y += 2.0 * math.sin(math.radians(heading))
    return sections


def _side_rows(section: AppliedSection, side: str) -> list[AppliedSectionPoint]:
    return sorted((p for p in section.point_rows if p.side == side), key=lambda p: abs(p.lateral_offset))


@pytest.mark.parametrize(("turn_deg", "side"), [(25.0, "left"), (-25.0, "right")])
def test_clipped_points_take_the_elevation_of_their_slope_at_the_cap(turn_deg, side) -> None:
    clipped, _rows = _clip_overlapping_applied_sections(_kinked_sections(turn_deg), [])

    gathered = [p for p in _side_rows(clipped[3], side) if p.point_role != "fg_surface"]
    cap = abs(gathered[0].lateral_offset)
    assert 4.0 < cap < 8.0
    assert all(abs(p.lateral_offset) == pytest.approx(cap) for p in gathered)
    assert all(p.z == pytest.approx(10.0 - (cap - 4.0) * 0.5) for p in gathered)


@pytest.mark.parametrize("turn_deg", [25.0, -25.0])
def test_section_is_clipped_against_an_earlier_section_it_still_crosses(turn_deg) -> None:
    side = "left" if turn_deg > 0.0 else "right"

    clipped, _rows = _clip_overlapping_applied_sections(_kinked_sections(turn_deg), [])

    assert any(row.kind == "applied_section_overlap_clip" for row in clipped[4].diagnostic_rows)
    outer = _side_rows(clipped[4], side)[-1]
    assert 9.0 < abs(outer.lateral_offset) < 13.0
    assert outer.z == pytest.approx(8.0 - (abs(outer.lateral_offset) - 9.0) * 0.5)


@pytest.mark.parametrize("turn_deg", [25.0, -25.0])
def test_daylight_strip_over_clipped_sections_has_no_folded_facets(turn_deg) -> None:
    clipped, _rows = _clip_overlapping_applied_sections(_kinked_sections(turn_deg), [])
    request = CorridorDesignSurfaceGeometryRequest(
        project_id="project:test",
        corridor=CorridorModel(schema_version=1, project_id="project:test", corridor_id="corridor:test"),
        applied_section_set=AppliedSectionSet(
            schema_version=1,
            project_id="project:test",
            applied_section_set_id="set:test",
            corridor_id="corridor:test",
            alignment_id="alignment:test",
            sections=clipped,
        ),
        surface_id="surface:test",
    )

    surface = _build_daylight_surface_from_side_slope_points(request, sections=clipped, fallback_half_width=4.0)

    vertices = {row.vertex_id: row for row in surface.vertex_rows}
    assert surface.triangle_rows
    for triangle in surface.triangle_rows:
        a, b, c = vertices[triangle.v1], vertices[triangle.v2], vertices[triangle.v3]
        plan_area = 0.5 * ((b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x))
        assert plan_area > 1.0e-9


def test_a_straight_road_is_not_clipped() -> None:
    sections = [_section(index, index * 2.0, 0.0, 0.0) for index in range(4)]

    clipped, _rows = _clip_overlapping_applied_sections(sections, [])

    assert clipped == sections


def test_search_stops_at_another_leg_of_a_hairpin() -> None:
    first_leg = _section(0, 0.0, 0.0, 0.0)
    other_leg = _section(1, 2.0, 3.0, 120.0)

    assert _nearest_crossing_sections([first_leg], other_leg) == []


def _ground(z):
    return TINSurface(
        schema_version=1, project_id="project:test", surface_id="eg",
        vertex_rows=[TINVertex(str(i), x, y, z) for i, (x, y) in enumerate(
            [(-30, -30), (30, -30), (30, 30), (-30, 30)]
        )],
        triangle_rows=[TINTriangle("a", "0", "1", "2"), TINTriangle("b", "0", "2", "3")],
    )


def _daylight(sections, terrain, supplemental=False):
    return CorridorSurfaceGeometryService().build_daylight_surface(CorridorDesignSurfaceGeometryRequest(
        project_id="project:test", surface_id="daylight",
        corridor=CorridorModel(schema_version=1, project_id="project:test", corridor_id="corridor:test"),
        applied_section_set=AppliedSectionSet(
            schema_version=1, project_id="project:test", applied_section_set_id="set:test", sections=sections,
            station_rows=[AppliedSectionStationRow(str(i), s.station, s.applied_section_id) for i, s in enumerate(sections)],
        ),
        existing_ground_surface=terrain, supplemental_sampling_enabled=supplemental, supplemental_sampling_max_spacing=1.0,
    ))


@pytest.mark.parametrize(("angle", "side"), [(25, "left"), (-25, "right")])
@pytest.mark.parametrize("ground_z", [6.0, 14.0])
def test_clipped_daylight_reaches_ground_without_changing_applied_sections(angle, side, ground_z):
    source = _kinked_sections(angle)
    if ground_z > 10:
        source = [replace(s, point_rows=[replace(p, z=20 - p.z) for p in s.point_rows]) for s in source]
    sections, _ = _clip_overlapping_applied_sections(source, [])
    original = [list(s.point_rows) for s in sections]
    surface = _daylight(sections, _ground(ground_z))
    assert [s.point_rows for s in sections] == original
    vertices = surface.vertex_map()
    used = {ref for t in surface.triangle_rows for ref in (t.v1, t.v2, t.v3)}
    for i in (3, 4):
        row = [p for p in surface.vertex_rows if p.vertex_id.startswith(f"v{i}:{side}:r0:") and p.vertex_id in used]
        assert row[-1].z == pytest.approx(ground_z, abs=1e-6)
        assert row[0].z == 10
        assert len(row) == 4
        for a, b, slope in zip(row, row[1:], (0.5, 0, 0.5)):
            assert abs(b.z - a.z) == pytest.approx(slope * math.hypot(b.x - a.x, b.y - a.y))
    for t in surface.triangle_rows:
        a, b, c = (vertices[k] for k in (t.v1, t.v2, t.v3))
        assert (b.x - a.x) * (c.y - a.y) > (b.y - a.y) * (c.x - a.x)
    assert len(surface.triangle_rows) == 2 * 5 * 3 * 2


def _circular_sections(radius, turn=45):
    sections = [_section(i, (i - 5) * 2, 0, 0) for i in range(6)]
    direction = 1 if turn > 0 else -1
    for step in range(1, 6):
        degrees = turn * step / 5
        angle = math.radians(degrees)
        x, y = direction * radius * math.sin(angle), direction * radius * (1 - math.cos(angle))
        station = 10 + radius * abs(angle)
        sections.append(_section(len(sections), x, y, degrees, station=station))
    for i in range(1, 6):
        sections.append(_section(len(sections), x + 2 * i * math.cos(angle), y + 2 * i * math.sin(angle),
                                 turn, station=station + 2 * i))
    return sections


def test_folded_candidate_keeps_the_entire_clipped_strip():
    # The first anchor is already at the document boundary.
    clipped, _ = _clip_overlapping_applied_sections(_circular_sections(8.0)[5:], [])
    baseline = _daylight(clipped, None)
    result = _daylight(clipped, _ground(6))
    assert any(q.kind == "daylight_clip_fallback" and "folded" in q.notes for q in result.quality_rows)
    assert result.vertex_rows == baseline.vertex_rows
    assert result.triangle_rows == baseline.triangle_rows


@pytest.mark.parametrize("radius,turn", [(8, 45), (10, 60), (12, 90), (8, 90)])
@pytest.mark.parametrize("direction", [1, -1])
@pytest.mark.parametrize("ground", [6, 14])
def test_tight_arc_uses_wider_anchors_without_distorting_benches(radius, turn, direction, ground):
    sections = _circular_sections(radius, turn * direction)
    if ground == 14:
        sections = [replace(s, point_rows=[replace(p, z=20 - p.z) for p in s.point_rows]) for s in sections]
    clipped, _ = _clip_overlapping_applied_sections(sections, [])
    result = _daylight(clipped, _ground(ground))
    assert any(q.kind == "daylight_clip_tie" and "widened anchors" in q.notes for q in result.quality_rows)
    assert len(result.triangle_rows) == 12 * (len(sections) - 1)
    vertices = result.vertex_map()
    side = "left" if direction > 0 else "right"
    for i in range(len(sections) - 1):
        row = [vertices[f"v{i}:{side}:r0:p{j}"] for j in range(4)]
        assert row[-1].z == pytest.approx(ground)
        for a, b, width in zip(row, row[1:], (4, 1, 4)):
            assert math.hypot(a.x - b.x, a.y - b.y) == pytest.approx(width)
    for t in result.triangle_rows:
        a, b, c = (vertices[k] for k in (t.v1, t.v2, t.v3))
        assert (b.x - a.x) * (c.y - a.y) > (b.y - a.y) * (c.x - a.x)


def test_wider_anchors_stop_at_a_region_boundary():
    sections = _circular_sections(8)
    sections[4] = replace(sections[4], region_id="region:previous")
    clipped, _ = _clip_overlapping_applied_sections(sections, [])
    baseline = _daylight(clipped, None)
    result = _daylight(clipped, _ground(6))
    assert any(q.kind == "daylight_clip_fallback" and "region boundary" in q.notes for q in result.quality_rows)
    assert result.vertex_rows == baseline.vertex_rows
    assert result.triangle_rows == baseline.triangle_rows


@pytest.mark.parametrize("turn", [45, 90])
def test_wider_anchors_include_supplemental_rows(turn):
    clipped, _ = _clip_overlapping_applied_sections(_circular_sections(8, turn), [])
    surface = _daylight(clipped, _ground(6), supplemental=True)
    assert any(q.kind == "daylight_clip_tie" and "widened anchors" in q.notes for q in surface.quality_rows)
    count = next(q.value for q in surface.quality_rows if q.kind == "station_count")
    assert count > len(clipped)
    assert len(surface.triangle_rows) == 12 * (count - 1)


def test_circular_inside_curve_preserves_continuous_bench_strips():
    sections = _circular_sections(10.0)
    clipped, _ = _clip_overlapping_applied_sections(sections, [])
    result = _daylight(clipped, _ground(6))
    assert any(q.kind == "daylight_clip_tie" and q.value == 6 for q in result.quality_rows)
    assert len(result.triangle_rows) == 12 * (len(sections) - 1)
    vertices = result.vertex_map()
    for i in range(1, len(sections) - 1):
        for j in range(4):
            a = vertices[f"v{i - 1}:left:r1:p{j}"]
            b = vertices[f"v{i}:left:r0:p{j}"]
            assert (a.x, a.y, a.z) == (b.x, b.y, b.z)
        assert b.z == pytest.approx(6)


def test_tie_points_are_sampled_on_inclined_ground_with_supplemental_sections():
    sections, _ = _clip_overlapping_applied_sections(_kinked_sections(25), [])
    terrain = _ground(6)
    terrain.vertex_rows = [replace(v, z=v.z + 0.02 * v.x) for v in terrain.vertex_rows]
    sections = [replace(s, point_rows=[replace(p, z=p.z + 0.02 * p.x) for p in s.point_rows]) for s in sections]
    surface = _daylight(sections, terrain, supplemental=True)
    assert any(q.kind == "daylight_clip_tie" for q in surface.quality_rows)
    markers = [v for v in surface.vertex_rows if ":left:" in v.vertex_id and "role=daylight_marker" in v.notes]
    assert markers
    assert all(abs(p.z - (6 + 0.02 * p.x)) <= 1e-6 for p in markers)


@pytest.mark.parametrize("case", ["no_tin", "unverified", "end", "region"])
def test_unverified_tie_keeps_original_geometry_and_reports_fallback(case):
    sections, _ = _clip_overlapping_applied_sections(_kinked_sections(25), [])
    if case == "end":
        sections = sections[:-1]
    if case == "region":
        sections[-1] = replace(sections[-1], region_id="region:next")
    baseline = _daylight(sections, None)
    terrain = None if case == "no_tin" else _ground(5 if case == "unverified" else 6)
    surface = _daylight(sections, terrain)
    assert surface.vertex_rows == baseline.vertex_rows
    assert surface.triangle_rows == baseline.triangle_rows
    assert any(q.kind == "daylight_clip_fallback" and "left STA 6" in q.notes for q in surface.quality_rows)
