"""Corridor surface geometry builder service for CorridorRoad v1."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Callable

from ...models.source.surface_transition_model import SurfaceTransitionModel, SurfaceTransitionRange
from ...models.result.applied_section import (
    AppliedSection,
    AppliedSectionFrame,
    AppliedSectionPoint,
    AppliedSectionSubassemblyLink,
    AppliedSectionSubassemblyPoint,
    AppliedSectionSubassemblyShape,
)
from ...models.result.applied_section_set import AppliedSectionSet, AppliedSectionStationRow
from ...models.result.corridor_model import CorridorModel
from ...models.result.tin_surface import TINProvenanceRow, TINQualityRow, TINSurface, TINTriangle, TINVertex
from ..evaluation.tin_sampling_service import TinSamplingService


SUPPLEMENTAL_SAMPLING_MAX_SPACING = 5.0
SUPPLEMENTAL_DAYLIGHT_WIDTH_DELTA_THRESHOLD = 1.5
SUPPLEMENTAL_SLOPE_DELTA_THRESHOLD = 0.05
SUPPLEMENTAL_FRAME_Z_DELTA_THRESHOLD = 0.5
SUPPLEMENTAL_FRAME_TANGENT_DELTA_THRESHOLD_DEG = 3.0
SUPPLEMENTAL_FRAME_CHORD_DEVIATION_THRESHOLD = 0.25
SUPPLEMENTAL_FRAME_MAX_SAMPLES_PER_SPAN = 512

SupplementalFrameResolver = Callable[[float, object, object, float], AppliedSectionFrame | None]


@dataclass(frozen=True)
class _SectionPointLite:
    point_id: str
    x: float
    y: float
    z: float
    lateral_offset: float
    point_role: str = ""
    compatibility_ref: str = ""
    subassembly_ref: str = ""


@dataclass(frozen=True)
class CorridorDesignSurfaceGeometryRequest:
    """Input bundle for a minimal corridor surface ribbon."""

    project_id: str
    corridor: CorridorModel
    applied_section_set: AppliedSectionSet
    surface_id: str
    fallback_half_width: float = 6.0
    existing_ground_surface: TINSurface | None = None
    supplemental_sampling_enabled: bool = False
    supplemental_sampling_max_spacing: float = SUPPLEMENTAL_SAMPLING_MAX_SPACING
    supplemental_sampling_tangent_delta_deg: float = SUPPLEMENTAL_FRAME_TANGENT_DELTA_THRESHOLD_DEG
    supplemental_sampling_chord_deviation: float = SUPPLEMENTAL_FRAME_CHORD_DEVIATION_THRESHOLD
    supplemental_frame_resolver: SupplementalFrameResolver | None = None
    surface_transition_model: SurfaceTransitionModel | None = None


class CorridorSurfaceGeometryService:
    """Build first-slice corridor surface geometry from evaluated station frames."""

    def build_design_surface(self, request: CorridorDesignSurfaceGeometryRequest) -> TINSurface:
        """Build a simple design-surface ribbon from applied-section frames."""

        return self._build_surface_ribbon(
            request,
            surface_kind="design_surface",
            label_prefix="Design Surface",
            z_offset_resolver=lambda _section: 0.0,
            triangle_kind="corridor_design_strip",
            point_role="fg_surface",
        )

    def build_subgrade_surface(self, request: CorridorDesignSurfaceGeometryRequest) -> TINSurface:
        """Build a simple subgrade-surface ribbon below the design surface."""

        return self._build_surface_ribbon(
            request,
            surface_kind="subgrade_surface",
            label_prefix="Subgrade Surface",
            z_offset_resolver=lambda section: -max(float(getattr(section, "subgrade_depth", 0.0) or 0.0), 0.0),
            triangle_kind="corridor_subgrade_strip",
            point_role="subgrade_surface",
        )

    def build_drainage_surface(self, request: CorridorDesignSurfaceGeometryRequest) -> TINSurface:
        """Build first-slice ditch/drainage grading strips from AppliedSection point rows."""

        return _build_drainage_surface_from_point_groups(
            request,
        )

    def build_daylight_surface(self, request: CorridorDesignSurfaceGeometryRequest) -> TINSurface:
        """Build first-slice slope-face strips from design edges and side-slope policy."""

        source_groups = _alignment_section_groups(_section_rows(request.applied_section_set))
        if len(source_groups) > 1:
            return _build_grouped_daylight_surfaces(self, request, source_groups=source_groups)
        sections = _section_rows_for_request(request, surface_kind="daylight_surface")
        frame_rows = [getattr(section, "frame", None) for section in sections if getattr(section, "frame", None) is not None]
        if len(frame_rows) < 2:
            raise ValueError("At least two applied-section frames are required to build a corridor slope-face surface.")
        fallback_half_width = max(float(request.fallback_half_width or 0.0), 0.1)
        point_surface = _build_daylight_surface_from_side_slope_points(
            request,
            sections=sections,
            fallback_half_width=fallback_half_width,
        )
        if point_surface is not None:
            return point_surface
        edge_rows = _daylight_inner_edge_rows_for_sections(sections, fallback_half_width=fallback_half_width)
        daylight_rows = _daylight_rows_for_sections(sections)
        sampling_service = TinSamplingService()
        vertices: list[TINVertex] = []
        triangles: list[TINTriangle] = []
        eg_hit_count = 0
        eg_miss_count = 0
        eg_intersection_count = 0
        eg_outer_edge_sample_count = 0
        fallback_count = 0
        no_existing_ground_count = 0
        no_eg_hit_count = 0

        for index, frame in enumerate(frame_rows):
            angle_rad = math.radians(float(getattr(frame, "tangent_direction_deg", 0.0) or 0.0))
            nx = -math.sin(angle_rad)
            ny = math.cos(angle_rad)
            x = float(getattr(frame, "x", 0.0) or 0.0)
            y = float(getattr(frame, "y", 0.0) or 0.0)
            left_edge, right_edge = edge_rows[index]
            left_daylight_width, right_daylight_width, left_slope, right_slope = daylight_rows[index]
            if left_daylight_width > 0.0:
                inner_x = x + nx * left_edge[0]
                inner_y = y + ny * left_edge[0]
                inner_z = left_edge[1]
                outer = _resolve_slope_face_outer_point(
                    sampling_service=sampling_service,
                    surface=request.existing_ground_surface,
                    edge_x=inner_x,
                    edge_y=inner_y,
                    edge_z=inner_z,
                    normal_x=nx,
                    normal_y=ny,
                    max_width=left_daylight_width,
                    slope=left_slope,
                )
                eg_hit_count += 1 if outer.sampled else 0
                eg_miss_count += 0 if outer.sampled or request.existing_ground_surface is None else 1
                eg_intersection_count += 1 if outer.intersected else 0
                eg_outer_edge_sample_count += 1 if outer.status == "sampled_outer_edge" else 0
                fallback_count += 1 if not outer.sampled else 0
                no_existing_ground_count += 1 if outer.status == "fallback:no_existing_ground_tin" else 0
                no_eg_hit_count += 1 if outer.status == "fallback:no_eg_hit_in_search_width" else 0
                vertices.extend(
                    [
                        TINVertex(f"v{index}:left:inner", inner_x, inner_y, inner_z),
                        TINVertex(
                            f"v{index}:left:outer",
                            outer.x,
                            outer.y,
                            outer.z,
                            source_point_ref=f"{request.applied_section_set.applied_section_set_id}:frame:{index + 1}:left:slope_face_outer",
                            notes=outer.status,
                        ),
                    ]
                )
            if right_daylight_width > 0.0:
                inner_x = x + nx * right_edge[0]
                inner_y = y + ny * right_edge[0]
                inner_z = right_edge[1]
                outer = _resolve_slope_face_outer_point(
                    sampling_service=sampling_service,
                    surface=request.existing_ground_surface,
                    edge_x=inner_x,
                    edge_y=inner_y,
                    edge_z=inner_z,
                    normal_x=-nx,
                    normal_y=-ny,
                    max_width=right_daylight_width,
                    slope=right_slope,
                )
                eg_hit_count += 1 if outer.sampled else 0
                eg_miss_count += 0 if outer.sampled or request.existing_ground_surface is None else 1
                eg_intersection_count += 1 if outer.intersected else 0
                eg_outer_edge_sample_count += 1 if outer.status == "sampled_outer_edge" else 0
                fallback_count += 1 if not outer.sampled else 0
                no_existing_ground_count += 1 if outer.status == "fallback:no_existing_ground_tin" else 0
                no_eg_hit_count += 1 if outer.status == "fallback:no_eg_hit_in_search_width" else 0
                vertices.extend(
                    [
                        TINVertex(f"v{index}:right:inner", inner_x, inner_y, inner_z),
                        TINVertex(
                            f"v{index}:right:outer",
                            outer.x,
                            outer.y,
                            outer.z,
                            source_point_ref=f"{request.applied_section_set.applied_section_set_id}:frame:{index + 1}:right:slope_face_outer",
                            notes=outer.status,
                        ),
                    ]
                )

        for index in range(len(frame_rows) - 1):
            if daylight_rows[index][0] > 0.0 and daylight_rows[index + 1][0] > 0.0:
                li0 = f"v{index}:left:inner"
                lo0 = f"v{index}:left:outer"
                li1 = f"v{index + 1}:left:inner"
                lo1 = f"v{index + 1}:left:outer"
                _append_side_slope_strip_triangles(
                    triangles,
                    triangle_id_prefix=f"span:{index}:left",
                    side_label="left",
                    p00=li0,
                    p01=lo0,
                    p10=li1,
                    p11=lo1,
                    triangle_kind="corridor_daylight_strip",
                )
            if daylight_rows[index][1] > 0.0 and daylight_rows[index + 1][1] > 0.0:
                ri0 = f"v{index}:right:inner"
                ro0 = f"v{index}:right:outer"
                ri1 = f"v{index + 1}:right:inner"
                ro1 = f"v{index + 1}:right:outer"
                _append_side_slope_strip_triangles(
                    triangles,
                    triangle_id_prefix=f"span:{index}:right",
                    side_label="right",
                    p00=ri0,
                    p01=ro0,
                    p10=ri1,
                    p11=ro1,
                    triangle_kind="corridor_daylight_strip",
                )

        if not vertices or not triangles:
            raise ValueError("No slope-face strips were generated from applied-section side-slope data.")

        z_values = [vertex.z for vertex in vertices]
        left_values = [row[0] for row in daylight_rows]
        right_values = [row[1] for row in daylight_rows]
        return TINSurface(
            schema_version=1,
            project_id=request.project_id,
            surface_id=request.surface_id,
            surface_kind="daylight_surface",
            label=f"Slope Face Surface - {request.corridor.corridor_id}",
            source_refs=_surface_request_source_refs(request),
            vertex_rows=vertices,
            triangle_rows=triangles,
            boundary_refs=[f"{request.surface_id}:daylight-boundary"],
            quality_rows=[
                TINQualityRow(f"{request.surface_id}:station_count", "station_count", len(sections), "count"),
                TINQualityRow(f"{request.surface_id}:left_daylight_width_max", "left_daylight_width_max", max(left_values), "m"),
                TINQualityRow(f"{request.surface_id}:right_daylight_width_max", "right_daylight_width_max", max(right_values), "m"),
                TINQualityRow(f"{request.surface_id}:eg_tie_in_hit_count", "eg_tie_in_hit_count", eg_hit_count, "count"),
                TINQualityRow(f"{request.surface_id}:eg_tie_in_miss_count", "eg_tie_in_miss_count", eg_miss_count, "count"),
                TINQualityRow(f"{request.surface_id}:eg_intersection_count", "eg_intersection_count", eg_intersection_count, "count"),
                TINQualityRow(f"{request.surface_id}:eg_outer_edge_sample_count", "eg_outer_edge_sample_count", eg_outer_edge_sample_count, "count"),
                TINQualityRow(f"{request.surface_id}:slope_face_fallback_count", "slope_face_fallback_count", fallback_count, "count"),
                TINQualityRow(f"{request.surface_id}:slope_face_no_existing_ground_count", "slope_face_no_existing_ground_count", no_existing_ground_count, "count"),
                TINQualityRow(f"{request.surface_id}:slope_face_no_eg_hit_count", "slope_face_no_eg_hit_count", no_eg_hit_count, "count"),
                TINQualityRow(f"{request.surface_id}:z_min", "z_min", min(z_values), "m"),
                TINQualityRow(f"{request.surface_id}:z_max", "z_max", max(z_values), "m"),
            ],
            provenance_rows=[
                TINProvenanceRow(
                    provenance_id=f"{request.surface_id}:provenance:applied-sections",
                    source_kind="applied_section_side_slope",
                    source_ref=str(getattr(request.applied_section_set, "applied_section_set_id", "") or ""),
                    notes=_daylight_provenance_notes(request.existing_ground_surface, eg_hit_count, eg_miss_count, eg_intersection_count),
                )
            ],
        )

    def _build_surface_ribbon(
        self,
        request: CorridorDesignSurfaceGeometryRequest,
        *,
        surface_kind: str,
        label_prefix: str,
        z_offset_resolver,
        triangle_kind: str,
        point_role: str = "",
        allow_width_fallback: bool = True,
    ) -> TINSurface:
        """Build a two-edge ribbon from applied-section frames."""

        source_groups = _alignment_section_groups(_section_rows(request.applied_section_set))
        if len(source_groups) > 1:
            return _build_grouped_surface_ribbons(
                self,
                request,
                source_groups=source_groups,
                surface_kind=surface_kind,
                label_prefix=label_prefix,
                z_offset_resolver=z_offset_resolver,
                triangle_kind=triangle_kind,
                point_role=point_role,
                allow_width_fallback=allow_width_fallback,
            )
        sections = _section_rows_for_request(request, surface_kind=surface_kind)
        frame_rows = [getattr(section, "frame", None) for section in sections if getattr(section, "frame", None) is not None]
        if len(frame_rows) < 2:
            raise ValueError("At least two applied-section frames are required to build a corridor surface.")

        fallback_half_width = max(float(request.fallback_half_width or 0.0), 0.1)
        point_grid = _section_point_grid(sections, point_role=point_role)
        if point_grid:
            return _build_surface_from_point_grid(
                request,
                sections=sections,
                point_grid=point_grid,
                surface_kind=surface_kind,
                label_prefix=label_prefix,
                triangle_kind=triangle_kind,
            )
        if not allow_width_fallback:
            raise ValueError(f"No {surface_kind} section point rows are available.")

        vertices: list[TINVertex] = []
        triangles: list[TINTriangle] = []
        width_rows = _surface_width_rows_for_sections(sections, fallback_half_width=fallback_half_width)
        for index, frame in enumerate(frame_rows):
            section = sections[index]
            angle_rad = math.radians(float(getattr(frame, "tangent_direction_deg", 0.0) or 0.0))
            nx = -math.sin(angle_rad)
            ny = math.cos(angle_rad)
            x = float(getattr(frame, "x", 0.0) or 0.0)
            y = float(getattr(frame, "y", 0.0) or 0.0)
            z = float(getattr(frame, "z", 0.0) or 0.0) + float(z_offset_resolver(section) or 0.0)
            left_width, right_width = width_rows[index]
            left_id = f"v{index}:left"
            right_id = f"v{index}:right"
            vertices.append(
                TINVertex(
                    vertex_id=left_id,
                    x=x + nx * left_width,
                    y=y + ny * left_width,
                    z=z,
                    source_point_ref=f"{request.applied_section_set.applied_section_set_id}:frame:{index + 1}:left",
                )
            )
            vertices.append(
                TINVertex(
                    vertex_id=right_id,
                    x=x - nx * right_width,
                    y=y - ny * right_width,
                    z=z,
                    source_point_ref=f"{request.applied_section_set.applied_section_set_id}:frame:{index + 1}:right",
                )
            )

        for index in range(len(frame_rows) - 1):
            left0 = f"v{index}:left"
            right0 = f"v{index}:right"
            left1 = f"v{index + 1}:left"
            right1 = f"v{index + 1}:right"
            triangles.append(TINTriangle(f"span:{index}:a", left0, right0, right1, triangle_kind=triangle_kind))
            triangles.append(TINTriangle(f"span:{index}:b", left0, right1, left1, triangle_kind=triangle_kind))

        z_values = [vertex.z for vertex in vertices]
        left_values = [left for left, _right in width_rows]
        right_values = [right for _left, right in width_rows]
        return TINSurface(
            schema_version=1,
            project_id=request.project_id,
            surface_id=request.surface_id,
            surface_kind=surface_kind,
            label=f"{label_prefix} - {request.corridor.corridor_id}",
            source_refs=[
                str(getattr(request.corridor, "corridor_id", "") or ""),
                str(getattr(request.applied_section_set, "applied_section_set_id", "") or ""),
            ],
            vertex_rows=vertices,
            triangle_rows=triangles,
            boundary_refs=[f"{request.surface_id}:ribbon-boundary"],
            quality_rows=[
                TINQualityRow(f"{request.surface_id}:station_count", "station_count", len(frame_rows), "count"),
                TINQualityRow(f"{request.surface_id}:left_width_min", "left_width_min", min(left_values), "m"),
                TINQualityRow(f"{request.surface_id}:left_width_max", "left_width_max", max(left_values), "m"),
                TINQualityRow(f"{request.surface_id}:right_width_min", "right_width_min", min(right_values), "m"),
                TINQualityRow(f"{request.surface_id}:right_width_max", "right_width_max", max(right_values), "m"),
                TINQualityRow(f"{request.surface_id}:z_min", "z_min", min(z_values), "m"),
                TINQualityRow(f"{request.surface_id}:z_max", "z_max", max(z_values), "m"),
            ],
            provenance_rows=[
                TINProvenanceRow(
                    provenance_id=f"{request.surface_id}:provenance:applied-sections",
                    source_kind="applied_section_frames",
                    source_ref=str(getattr(request.applied_section_set, "applied_section_set_id", "") or ""),
                    notes=f"First-slice corridor {surface_kind} ribbon built from evaluated applied-section frames.",
                )
            ],
        )


def _build_grouped_daylight_surfaces(
    service: CorridorSurfaceGeometryService,
    request: CorridorDesignSurfaceGeometryRequest,
    *,
    source_groups: list[list[object]],
) -> TINSurface:
    """Build separate slope-face surfaces for each Alignment and merge them."""

    vertices: list[TINVertex] = []
    triangles: list[TINTriangle] = []
    quality_rows: list[TINQualityRow] = []
    provenance_rows: list[TINProvenanceRow] = []
    built_group_count = 0
    clipping_runs = _alignment_group_footprint_runs(source_groups)
    clipped_triangle_count = 0
    for group_index, group_sections in enumerate(source_groups, start=1):
        if len(group_sections) < 2:
            continue
        group_set = _applied_section_set_for_sections(request.applied_section_set, group_sections)
        group_request = replace(
            request,
            applied_section_set=group_set,
            surface_id=f"{request.surface_id}:alignment:{group_index}",
        )
        try:
            group_surface = service.build_daylight_surface(group_request)
        except Exception:
            continue
        prefix = f"a{group_index}:"
        filtered_triangles, removed_count = _filter_daylight_triangles_inside_other_alignment_footprints(
            group_surface.vertex_rows,
            group_surface.triangle_rows,
            other_runs=[
                run
                for run_index, run in enumerate(clipping_runs, start=1)
                if run_index != group_index
            ],
        )
        clipped_triangle_count += removed_count
        vertices.extend(_prefixed_tin_vertices(group_surface.vertex_rows, prefix))
        triangles.extend(_prefixed_tin_triangles(filtered_triangles, prefix))
        quality_rows.extend(list(getattr(group_surface, "quality_rows", []) or []))
        provenance_rows.extend(list(getattr(group_surface, "provenance_rows", []) or []))
        built_group_count += 1
    if built_group_count <= 0 or not vertices or not triangles:
        raise ValueError("At least two applied-section frames are required to build a corridor slope-face surface.")
    z_values = [float(vertex.z) for vertex in vertices]
    quality_rows.append(TINQualityRow(f"{request.surface_id}:alignment_group_count", "alignment_group_count", built_group_count, "count"))
    quality_rows.append(TINQualityRow(f"{request.surface_id}:intersection_footprint_clipped_triangle_count", "intersection_footprint_clipped_triangle_count", clipped_triangle_count, "count"))
    quality_rows.append(TINQualityRow(f"{request.surface_id}:z_min", "z_min", min(z_values), "m"))
    quality_rows.append(TINQualityRow(f"{request.surface_id}:z_max", "z_max", max(z_values), "m"))
    provenance_rows.append(
        TINProvenanceRow(
            provenance_id=f"{request.surface_id}:provenance:multi-alignment",
            source_kind="applied_section_alignment_groups",
            source_ref=str(getattr(request.applied_section_set, "applied_section_set_id", "") or ""),
            notes=f"Built {built_group_count} separate daylight surface group(s) from alignment-scoped Applied Sections; clipped {clipped_triangle_count} triangle(s) inside other alignment footprints.",
        )
    )
    return TINSurface(
        schema_version=1,
        project_id=request.project_id,
        surface_id=request.surface_id,
        surface_kind="daylight_surface",
        label=f"Slope Face Surface - {request.corridor.corridor_id}",
        source_refs=_surface_request_source_refs(request),
        vertex_rows=vertices,
        triangle_rows=triangles,
        boundary_refs=[f"{request.surface_id}:daylight-boundary"],
        quality_rows=quality_rows,
        provenance_rows=provenance_rows,
    )


def _build_grouped_surface_ribbons(
    service: CorridorSurfaceGeometryService,
    request: CorridorDesignSurfaceGeometryRequest,
    *,
    source_groups: list[list[object]],
    surface_kind: str,
    label_prefix: str,
    z_offset_resolver,
    triangle_kind: str,
    point_role: str = "",
    allow_width_fallback: bool = True,
) -> TINSurface:
    """Build separate ribbons for each Alignment and merge them into one TIN."""

    vertices: list[TINVertex] = []
    triangles: list[TINTriangle] = []
    quality_rows: list[TINQualityRow] = []
    provenance_rows: list[TINProvenanceRow] = []
    built_group_count = 0
    for group_index, group_sections in enumerate(source_groups, start=1):
        if len(group_sections) < 2:
            continue
        group_set = _applied_section_set_for_sections(request.applied_section_set, group_sections)
        group_request = replace(
            request,
            applied_section_set=group_set,
            surface_id=f"{request.surface_id}:alignment:{group_index}",
        )
        try:
            group_surface = service._build_surface_ribbon(
                group_request,
                surface_kind=surface_kind,
                label_prefix=label_prefix,
                z_offset_resolver=z_offset_resolver,
                triangle_kind=triangle_kind,
                point_role=point_role,
                allow_width_fallback=allow_width_fallback,
            )
        except Exception:
            continue
        prefix = f"a{group_index}:"
        vertices.extend(_prefixed_tin_vertices(group_surface.vertex_rows, prefix))
        triangles.extend(_prefixed_tin_triangles(group_surface.triangle_rows, prefix))
        quality_rows.extend(list(getattr(group_surface, "quality_rows", []) or []))
        provenance_rows.extend(list(getattr(group_surface, "provenance_rows", []) or []))
        built_group_count += 1
    if built_group_count <= 0 or not vertices or not triangles:
        raise ValueError("At least two applied-section frames are required to build a corridor surface.")
    z_values = [float(vertex.z) for vertex in vertices]
    quality_rows.append(TINQualityRow(f"{request.surface_id}:alignment_group_count", "alignment_group_count", built_group_count, "count"))
    quality_rows.append(TINQualityRow(f"{request.surface_id}:z_min", "z_min", min(z_values), "m"))
    quality_rows.append(TINQualityRow(f"{request.surface_id}:z_max", "z_max", max(z_values), "m"))
    provenance_rows.append(
        TINProvenanceRow(
            provenance_id=f"{request.surface_id}:provenance:multi-alignment",
            source_kind="applied_section_alignment_groups",
            source_ref=str(getattr(request.applied_section_set, "applied_section_set_id", "") or ""),
            notes=f"Built {built_group_count} separate {surface_kind} ribbon group(s) from alignment-scoped Applied Sections.",
        )
    )
    return TINSurface(
        schema_version=1,
        project_id=request.project_id,
        surface_id=request.surface_id,
        surface_kind=surface_kind,
        label=f"{label_prefix} - {request.corridor.corridor_id}",
        source_refs=_surface_request_source_refs(request),
        vertex_rows=vertices,
        triangle_rows=triangles,
        boundary_refs=[f"{request.surface_id}:multi-alignment-boundary"],
        quality_rows=quality_rows,
        provenance_rows=provenance_rows,
    )


def _build_surface_from_point_grid(
    request: CorridorDesignSurfaceGeometryRequest,
    *,
    sections: list[object],
    point_grid: list[list[object]],
    surface_kind: str,
    label_prefix: str,
    triangle_kind: str,
) -> TINSurface:
    vertices: list[TINVertex] = []
    triangles: list[TINTriangle] = []
    source_summary = _point_grid_source_summary(point_grid)
    for section_index, points in enumerate(point_grid):
        section = sections[section_index]
        for point_index, point in enumerate(points):
            vertices.append(
                TINVertex(
                    vertex_id=f"v{section_index}:p{point_index}",
                    x=float(getattr(point, "x", 0.0) or 0.0),
                    y=float(getattr(point, "y", 0.0) or 0.0),
                    z=float(getattr(point, "z", 0.0) or 0.0),
                    source_point_ref=f"{getattr(section, 'applied_section_id', '')}:{getattr(point, 'point_id', '')}",
                    notes=_point_source_notes(point),
                )
            )
    coordinates = {vertex.vertex_id: (vertex.x, vertex.y, vertex.z) for vertex in vertices}
    for section_index in range(len(point_grid) - 1):
        for point_index in range(len(point_grid[section_index]) - 1):
            p00 = f"v{section_index}:p{point_index}"
            p01 = f"v{section_index}:p{point_index + 1}"
            p10 = f"v{section_index + 1}:p{point_index}"
            p11 = f"v{section_index + 1}:p{point_index + 1}"
            for triangle in (
                TINTriangle(f"span:{section_index}:p{point_index}:a", p00, p01, p11, triangle_kind=triangle_kind),
                TINTriangle(f"span:{section_index}:p{point_index}:b", p00, p11, p10, triangle_kind=triangle_kind),
            ):
                if not _triangle_has_coincident_vertices(triangle, coordinates):
                    triangles.append(_upward_triangle(triangle, coordinates))

    z_values = [vertex.z for vertex in vertices]
    left_values = [max(float(getattr(point, "lateral_offset", 0.0) or 0.0) for point in points) for points in point_grid]
    right_values = [abs(min(float(getattr(point, "lateral_offset", 0.0) or 0.0) for point in points)) for points in point_grid]
    return TINSurface(
        schema_version=1,
        project_id=request.project_id,
        surface_id=request.surface_id,
        surface_kind=surface_kind,
        label=f"{label_prefix} - {request.corridor.corridor_id}",
        source_refs=_surface_request_source_refs(request, extra_refs=source_summary["drainage_refs"]),
        vertex_rows=vertices,
        triangle_rows=triangles,
        boundary_refs=[f"{request.surface_id}:section-point-boundary"],
        quality_rows=[
            TINQualityRow(f"{request.surface_id}:station_count", "station_count", len(point_grid), "count"),
            TINQualityRow(f"{request.surface_id}:section_point_count", "section_point_count", len(point_grid[0]), "count"),
            TINQualityRow(f"{request.surface_id}:left_width_min", "left_width_min", min(left_values), "m"),
            TINQualityRow(f"{request.surface_id}:left_width_max", "left_width_max", max(left_values), "m"),
            TINQualityRow(f"{request.surface_id}:right_width_min", "right_width_min", min(right_values), "m"),
            TINQualityRow(f"{request.surface_id}:right_width_max", "right_width_max", max(right_values), "m"),
            TINQualityRow(f"{request.surface_id}:z_min", "z_min", min(z_values), "m"),
            TINQualityRow(f"{request.surface_id}:z_max", "z_max", max(z_values), "m"),
            TINQualityRow(f"{request.surface_id}:subassembly_ref_count", "subassembly_ref_count", len(source_summary["subassembly_refs"]), "count"),
            TINQualityRow(f"{request.surface_id}:compatibility_ref_count", "compatibility_ref_count", len(source_summary["compatibility_refs"]), "count"),
            TINQualityRow(f"{request.surface_id}:drainage_ref_count", "drainage_ref_count", len(source_summary["drainage_refs"]), "count"),
            TINQualityRow(
                f"{request.surface_id}:drainage_source_missing_point_count",
                "drainage_source_missing_point_count",
                source_summary["drainage_source_missing_point_count"],
                "count",
            ),
        ],
        provenance_rows=[
            TINProvenanceRow(
                provenance_id=f"{request.surface_id}:provenance:applied-section-points",
                source_kind="applied_section_points",
                source_ref=str(getattr(request.applied_section_set, "applied_section_set_id", "") or ""),
                notes=_point_grid_provenance_notes(surface_kind, source_summary),
            )
        ],
    )


def _triangle_has_coincident_vertices(triangle: TINTriangle, coordinates: dict[str, tuple[float, float, float]]) -> bool:
    """Whether two of a strip triangle's corners are the same point.

    Adjacent subassemblies each emit their shared boundary point (a lane's end and the shoulder's
    start), so a section row holds that point twice, and the strip between the two copies has no
    width: both of its triangles have zero area. FreeCAD merges the copies into one mesh point,
    and the zero-area triangles then share edges with up to five others, a non-manifold mesh that
    it reports as defective when a saved document opens. The copies are computed identically, so
    exact equality finds them; a strip that narrows to zero at one station keeps its one real
    triangle.
    """

    first, second, third = (coordinates[triangle.v1], coordinates[triangle.v2], coordinates[triangle.v3])
    return first == second or second == third or first == third


def _upward_triangle(triangle: TINTriangle, coordinates: dict[str, tuple[float, float, float]]) -> TINTriangle:
    """Return the strip triangle wound counterclockwise in plan, so its normal points up.

    Section point rows are ordered by the subassemblies that emit them, not by side, so the fixed
    corner order of a strip cell can face down. Daylight strips and the intersection kernel
    already wind counterclockwise; this keeps every corridor surface on that convention, which
    exporters and normal-based analysis expect. A triangle with no plan area (a vertical face such
    as a curb) has no up side and keeps its order.
    """

    x1, y1 = coordinates[triangle.v1][:2]
    x2, y2 = coordinates[triangle.v2][:2]
    x3, y3 = coordinates[triangle.v3][:2]
    signed_double_area = (x2 - x1) * (y3 - y1) - (y2 - y1) * (x3 - x1)
    if signed_double_area < 0.0:
        return replace(triangle, v2=triangle.v3, v3=triangle.v2)
    return triangle


def _build_drainage_surface_from_point_groups(request: CorridorDesignSurfaceGeometryRequest) -> TINSurface:
    """Build drainage strips without bridging separate left/right ditch features."""

    sections = _section_rows_for_request(request, surface_kind="drainage_surface")
    if len([section for section in sections if getattr(section, "frame", None) is not None]) < 2:
        raise ValueError("At least two applied-section frames are required to build a corridor drainage surface.")
    grouped_rows = _drainage_point_group_grids(sections)
    if not grouped_rows:
        raise ValueError("No drainage_surface section point rows are available.")

    vertices: list[TINVertex] = []
    triangles: list[TINTriangle] = []
    source_summary = _point_grid_source_summary(
        [point for group in grouped_rows.values() for point in group]
    )
    for group_id, point_grid in sorted(grouped_rows.items()):
        safe_group_id = _safe_tin_id(group_id)
        for section_index, points in enumerate(point_grid):
            for point_index, point in enumerate(points):
                vertices.append(
                    TINVertex(
                        vertex_id=f"{safe_group_id}:v{section_index}:p{point_index}",
                        x=float(getattr(point, "x", 0.0) or 0.0),
                        y=float(getattr(point, "y", 0.0) or 0.0),
                        z=float(getattr(point, "z", 0.0) or 0.0),
                        source_point_ref=f"{getattr(sections[section_index], 'applied_section_id', '')}:{getattr(point, 'point_id', '')}",
                        notes=_point_source_notes(point),
                    )
                )
        for section_index in range(len(point_grid) - 1):
            point_count = min(len(point_grid[section_index]), len(point_grid[section_index + 1]))
            for point_index in range(point_count - 1):
                p00 = f"{safe_group_id}:v{section_index}:p{point_index}"
                p01 = f"{safe_group_id}:v{section_index}:p{point_index + 1}"
                p10 = f"{safe_group_id}:v{section_index + 1}:p{point_index}"
                p11 = f"{safe_group_id}:v{section_index + 1}:p{point_index + 1}"
                triangles.append(TINTriangle(f"{safe_group_id}:span:{section_index}:p{point_index}:a", p00, p01, p11, triangle_kind="corridor_drainage_strip"))
                triangles.append(TINTriangle(f"{safe_group_id}:span:{section_index}:p{point_index}:b", p00, p11, p10, triangle_kind="corridor_drainage_strip"))

    coordinates = {vertex.vertex_id: (vertex.x, vertex.y, vertex.z) for vertex in vertices}
    triangles = [_upward_triangle(triangle, coordinates) for triangle in triangles]
    if not vertices or not triangles:
        raise ValueError("No drainage strips were generated from AppliedSection ditch_surface rows.")
    z_values = [vertex.z for vertex in vertices]
    offset_values = [
        float(getattr(point, "lateral_offset", 0.0) or 0.0)
        for point_grid in grouped_rows.values()
        for points in point_grid
        for point in points
    ]
    return TINSurface(
        schema_version=1,
        project_id=request.project_id,
        surface_id=request.surface_id,
        surface_kind="drainage_surface",
        label=f"Drainage Surface - {request.corridor.corridor_id}",
        source_refs=_unique_text_rows(
            [
                str(getattr(request.corridor, "corridor_id", "") or ""),
                str(getattr(request.applied_section_set, "applied_section_set_id", "") or ""),
            ]
            + source_summary["drainage_refs"]
        ),
        vertex_rows=vertices,
        triangle_rows=triangles,
        boundary_refs=[f"{request.surface_id}:drainage-strip-boundary"],
        quality_rows=[
            TINQualityRow(f"{request.surface_id}:station_count", "station_count", len(sections), "count"),
            TINQualityRow(f"{request.surface_id}:strip_group_count", "strip_group_count", len(grouped_rows), "count"),
            TINQualityRow(f"{request.surface_id}:section_point_count", "section_point_count", len(vertices), "count"),
            TINQualityRow(f"{request.surface_id}:left_offset_max", "left_offset_max", max(offset_values), "m"),
            TINQualityRow(f"{request.surface_id}:right_offset_min", "right_offset_min", min(offset_values), "m"),
            TINQualityRow(f"{request.surface_id}:z_min", "z_min", min(z_values), "m"),
            TINQualityRow(f"{request.surface_id}:z_max", "z_max", max(z_values), "m"),
            TINQualityRow(f"{request.surface_id}:subassembly_ref_count", "subassembly_ref_count", len(source_summary["subassembly_refs"]), "count"),
            TINQualityRow(f"{request.surface_id}:compatibility_ref_count", "compatibility_ref_count", len(source_summary["compatibility_refs"]), "count"),
            TINQualityRow(f"{request.surface_id}:drainage_ref_count", "drainage_ref_count", len(source_summary["drainage_refs"]), "count"),
        ],
        provenance_rows=[
            TINProvenanceRow(
                provenance_id=f"{request.surface_id}:provenance:applied-section-drainage-points",
                source_kind="applied_section_drainage_points",
                source_ref=str(getattr(request.applied_section_set, "applied_section_set_id", "") or ""),
                notes="Corridor drainage surface built from grouped ditch_surface point rows; separate ditch groups are not bridged. "
                + _point_grid_provenance_notes("drainage_surface", source_summary),
            )
        ],
    )


def _drainage_point_group_grids(sections: list[object]) -> dict[str, list[list[object]]]:
    grouped: dict[str, list[list[object]]] = {}
    section_rows = list(sections or [])
    for group_id in _drainage_point_group_ids(section_rows):
        grids: list[list[list[object]]] = []
        grid: list[list[object]] = []
        reference_count: int | None = None
        for section in section_rows:
            rows = [
                point
                for point in _section_points_for_surface_role(section, point_role="ditch_surface")
                if _drainage_point_group_id(point) == group_id
            ]
            rows.sort(key=lambda point: float(getattr(point, "lateral_offset", 0.0) or 0.0))
            if len(rows) < 2:
                if len(grid) >= 2:
                    grids.append(grid)
                grid = []
                reference_count = None
                continue
            if reference_count is None:
                reference_count = len(rows)
            elif len(rows) != reference_count:
                if len(rows) > reference_count:
                    reference_count = len(rows)
                    grid = [_resample_drainage_point_row(row, reference_count) for row in grid]
                else:
                    rows = _resample_drainage_point_row(rows, reference_count)
            grid.append(rows)
        if len(grid) >= 2:
            grids.append(grid)
        for index, rows in enumerate(grids, start=1):
            key = group_id if len(grids) == 1 else f"{group_id}:segment:{index}"
            grouped[key] = rows
    if grouped:
        return grouped
    fallback_grid = _section_point_grid(section_rows, point_role="ditch_surface")
    return {"drainage:all": fallback_grid} if fallback_grid else {}


def _resample_drainage_point_row(rows: list[object], target_count: int) -> list[object]:
    """Return a ditch/drainage section row with a stable point count for strip meshing."""

    source = sorted(
        list(rows or []),
        key=lambda point: float(getattr(point, "lateral_offset", 0.0) or 0.0),
    )
    target = int(target_count or 0)
    if target <= 0 or not source:
        return []
    if len(source) == target:
        return source
    if len(source) == 1:
        return [source[0] for _index in range(target)]
    start_offset = float(getattr(source[0], "lateral_offset", 0.0) or 0.0)
    end_offset = float(getattr(source[-1], "lateral_offset", 0.0) or 0.0)
    if target == 1 or abs(end_offset - start_offset) <= 1.0e-9:
        return [source[0]]
    output: list[object] = []
    for index in range(target):
        ratio = float(index) / float(max(target - 1, 1))
        target_offset = start_offset + (end_offset - start_offset) * ratio
        output.append(_interpolated_drainage_point(source, target_offset, index=index + 1))
    return output


def _interpolated_drainage_point(rows: list[object], target_offset: float, *, index: int) -> _SectionPointLite:
    first = rows[0]
    previous = first
    for point in rows[1:]:
        previous_offset = float(getattr(previous, "lateral_offset", 0.0) or 0.0)
        point_offset = float(getattr(point, "lateral_offset", 0.0) or 0.0)
        if target_offset <= point_offset or point is rows[-1]:
            span = point_offset - previous_offset
            ratio = 0.0 if abs(span) <= 1.0e-9 else (float(target_offset) - previous_offset) / span
            ratio = max(0.0, min(1.0, ratio))
            point_id = (
                f"{str(getattr(previous, 'point_id', '') or 'ditch')}:"
                f"drainage_interp:{index}"
            )
            return _SectionPointLite(
                point_id=point_id,
                x=_lerp(float(getattr(previous, "x", 0.0) or 0.0), float(getattr(point, "x", 0.0) or 0.0), ratio),
                y=_lerp(float(getattr(previous, "y", 0.0) or 0.0), float(getattr(point, "y", 0.0) or 0.0), ratio),
                z=_lerp(float(getattr(previous, "z", 0.0) or 0.0), float(getattr(point, "z", 0.0) or 0.0), ratio),
                lateral_offset=float(target_offset),
                point_role=str(getattr(previous, "point_role", "") or getattr(point, "point_role", "") or "ditch_surface"),
                compatibility_ref=str(getattr(previous, "compatibility_ref", "") or getattr(point, "compatibility_ref", "") or ""),
                subassembly_ref=str(getattr(previous, "subassembly_ref", "") or getattr(point, "subassembly_ref", "") or ""),
            )
        previous = point
    return _SectionPointLite(
        point_id=f"{str(getattr(rows[-1], 'point_id', '') or 'ditch')}:drainage_interp:{index}",
        x=float(getattr(rows[-1], "x", 0.0) or 0.0),
        y=float(getattr(rows[-1], "y", 0.0) or 0.0),
        z=float(getattr(rows[-1], "z", 0.0) or 0.0),
        lateral_offset=float(target_offset),
        point_role=str(getattr(rows[-1], "point_role", "") or "ditch_surface"),
        compatibility_ref=str(getattr(rows[-1], "compatibility_ref", "") or ""),
        subassembly_ref=str(getattr(rows[-1], "subassembly_ref", "") or ""),
    )


def _drainage_point_group_ids(sections: list[object]) -> list[str]:
    ids: list[str] = []
    seen: set[str] = set()
    for section in list(sections or []):
        for point in _section_points_for_surface_role(section, point_role="ditch_surface"):
            group_id = _drainage_point_group_id(point)
            if group_id and group_id not in seen:
                seen.add(group_id)
                ids.append(group_id)
    return ids


def _drainage_point_group_id(point) -> str:
    side = str(getattr(point, "side", "") or "").strip().lower()
    if side in {"left", "right"}:
        return f"drainage:{side}"
    for value in (
        str(getattr(point, "subassembly_ref", "") or ""),
        _point_compatibility_ref(point),
        str(getattr(point, "drainage_ref", "") or ""),
        str(getattr(point, "point_id", "") or ""),
    ):
        text = value.lower()
        if "left" in text or ":l" in text or "-l" in text:
            return "drainage:left"
        if "right" in text or ":r" in text or "-r" in text:
            return "drainage:right"
    offset = float(getattr(point, "lateral_offset", 0.0) or 0.0)
    if offset > 1.0e-9:
        return "drainage:left"
    if offset < -1.0e-9:
        return "drainage:right"
    return "drainage:center"


def _safe_tin_id(value: str) -> str:
    text = str(value or "group").strip()
    safe = "".join(ch if ch.isalnum() else "_" for ch in text)
    return safe.strip("_") or "group"


def _point_grid_source_summary(point_grid: list[list[object]]) -> dict[str, object]:
    compatibility_refs: list[str] = []
    subassembly_refs: list[str] = []
    drainage_refs: list[str] = []
    sides: list[str] = []
    missing_drainage_ref_count = 0
    ditch_point_count = 0
    for points in list(point_grid or []):
        for point in list(points or []):
            role = str(getattr(point, "point_role", "") or "")
            compatibility_ref = _point_compatibility_ref(point)
            subassembly_ref = _point_subassembly_ref(point)
            drainage_ref = str(getattr(point, "drainage_ref", "") or "").strip()
            side = str(getattr(point, "side", "") or "").strip()
            if compatibility_ref:
                compatibility_refs.append(compatibility_ref)
            if subassembly_ref:
                subassembly_refs.append(subassembly_ref)
            if drainage_ref:
                drainage_refs.append(drainage_ref)
            if side:
                sides.append(side)
            if role == "ditch_surface":
                ditch_point_count += 1
                if not drainage_ref:
                    missing_drainage_ref_count += 1
    return {
        "compatibility_refs": _unique_text_rows(compatibility_refs),
        "subassembly_refs": _unique_text_rows(subassembly_refs),
        "drainage_refs": _unique_text_rows(drainage_refs),
        "sides": _unique_text_rows(sides),
        "drainage_source_missing_point_count": missing_drainage_ref_count,
        "ditch_point_count": ditch_point_count,
    }


def _point_grid_provenance_notes(surface_kind: str, source_summary: dict[str, object]) -> str:
    notes = f"Corridor {surface_kind} TIN built from evaluated AppliedSection point rows."
    drainage_refs = list(source_summary.get("drainage_refs", []) or [])
    compatibility_refs = list(source_summary.get("compatibility_refs", []) or [])
    subassembly_refs = list(source_summary.get("subassembly_refs", []) or [])
    sides = list(source_summary.get("sides", []) or [])
    missing_count = int(source_summary.get("drainage_source_missing_point_count", 0) or 0)
    if drainage_refs:
        notes += f" drainage_refs={','.join(drainage_refs)}."
    if subassembly_refs:
        notes += f" subassembly_refs={','.join(subassembly_refs)}."
    if compatibility_refs:
        notes += f" compatibility_refs={','.join(compatibility_refs)}."
    if sides:
        notes += f" sides={','.join(sides)}."
    if missing_count:
        notes += f" missing_drainage_refs={missing_count}."
    return notes


def _point_source_notes(point) -> str:
    rows = []
    role = str(getattr(point, "point_role", "") or "").strip()
    compatibility_ref = _point_compatibility_ref(point)
    subassembly_ref = _point_subassembly_ref(point)
    side = str(getattr(point, "side", "") or "").strip()
    drainage_ref = str(getattr(point, "drainage_ref", "") or "").strip()
    if role:
        rows.append(f"role={role}")
    if subassembly_ref:
        rows.append(f"subassembly_ref={subassembly_ref}")
    if compatibility_ref:
        rows.append(f"compatibility_ref={compatibility_ref}")
    if side:
        rows.append(f"side={side}")
    if drainage_ref:
        rows.append(f"drainage_ref={drainage_ref}")
    return ";".join(rows)


def _side_slope_grid_source_summary(side_grids: dict[str, list[list[_SectionPointLite]]]) -> dict[str, object]:
    compatibility_refs: list[str] = []
    subassembly_refs: list[str] = []
    roles: list[str] = []
    for grid in list(side_grids.values()):
        for row in list(grid or []):
            for point in list(row or []):
                compatibility_ref = _point_compatibility_ref(point)
                subassembly_ref = _point_subassembly_ref(point)
                role = str(getattr(point, "point_role", "") or "").strip()
                if compatibility_ref:
                    compatibility_refs.append(compatibility_ref)
                if subassembly_ref:
                    subassembly_refs.append(subassembly_ref)
                if role:
                    roles.append(role)
    return {
        "compatibility_refs": _unique_text_rows(compatibility_refs),
        "subassembly_refs": _unique_text_rows(subassembly_refs),
        "roles": _unique_text_rows(roles),
    }


def _side_slope_grid_provenance_notes(source_summary: dict[str, object]) -> str:
    rows: list[str] = []
    subassembly_refs = list(source_summary.get("subassembly_refs", []) or [])
    compatibility_refs = list(source_summary.get("compatibility_refs", []) or [])
    roles = list(source_summary.get("roles", []) or [])
    if subassembly_refs:
        rows.append(f"subassembly_refs={','.join(subassembly_refs)}.")
    if roles:
        rows.append(f"roles={','.join(roles)}.")
    if compatibility_refs:
        rows.append(f"compatibility_refs={','.join(compatibility_refs)}.")
    return " ".join(rows)


def _section_point_lite_notes(point: _SectionPointLite) -> str:
    rows: list[str] = []
    role = str(getattr(point, "point_role", "") or "").strip()
    compatibility_ref = _point_compatibility_ref(point)
    subassembly_ref = _point_subassembly_ref(point)
    if role:
        rows.append(f"role={role}")
    if subassembly_ref:
        rows.append(f"subassembly_ref={subassembly_ref}")
    if compatibility_ref:
        rows.append(f"compatibility_ref={compatibility_ref}")
    return ";".join(rows)


def _point_subassembly_ref(point) -> str:
    return str(getattr(point, "subassembly_ref", "") or "").strip()


def _point_compatibility_ref(point) -> str:
    subassembly_ref = _point_subassembly_ref(point)
    if subassembly_ref:
        return ""
    return str(getattr(point, "compatibility_ref", "") or "").strip()


def _interpolated_subassembly_ref(first_point, second_point) -> str:
    return _interpolated_point_context(first_point, second_point, "subassembly_ref")


def _interpolated_compatibility_ref(first_point, second_point) -> str:
    subassembly_ref = _interpolated_subassembly_ref(first_point, second_point)
    if subassembly_ref:
        return ""
    return _interpolated_point_context(first_point, second_point, "compatibility_ref")


def _surface_request_source_refs(
    request: CorridorDesignSurfaceGeometryRequest,
    *,
    extra_refs: list[str] | tuple[str, ...] | None = None,
) -> list[str]:
    return _unique_text_rows(
        [
            str(getattr(request.corridor, "corridor_id", "") or ""),
            str(getattr(request.applied_section_set, "applied_section_set_id", "") or ""),
            *list(getattr(request.applied_section_set, "source_refs", []) or []),
            *list(extra_refs or []),
        ]
    )


def _unique_text_rows(values) -> list[str]:
    output: list[str] = []
    seen: set[str] = set()
    for value in list(values or []):
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        output.append(text)
    return output


def _build_daylight_surface_from_side_slope_points(
    request: CorridorDesignSurfaceGeometryRequest,
    *,
    sections: list[object],
    fallback_half_width: float,
) -> TINSurface | None:
    side_grids = _side_slope_point_grids(
        sections,
        fallback_half_width=fallback_half_width,
        existing_ground_surface=request.existing_ground_surface,
    )
    if not side_grids:
        return None
    vertices: list[TINVertex] = []
    triangles: list[TINTriangle] = []
    bench_breakline_count = 0
    side_slope_point_count = 0
    daylight_marker_count = 0
    linked_slope_face_point_count = 0
    tie_quality = []
    for side_label, grid in side_grids.items():
        tie_quality.extend(_tie_clipped_daylight_runs(request, sections, side_label, grid))
        if len(grid) < 2:
            continue
        for section_index, points in enumerate(grid):
            for point_index, point in enumerate(points):
                role = str(getattr(point, "point_role", "") or "")
                bench_breakline_count += 1 if role == "bench_surface" else 0
                side_slope_point_count += 1 if role == "side_slope_surface" else 0
                daylight_marker_count += 1 if role == "daylight_marker" else 0
                linked_slope_face_point_count += 1 if str(getattr(point, "subassembly_ref", "") or "").strip() else 0
        for section_index in range(len(grid) - 1):
            mesh_rows = list(_harmonized_side_slope_pair_rows(grid[section_index], grid[section_index + 1]))
            if len(mesh_rows[0]) < 2 or len(mesh_rows[1]) < 2:
                continue
            for row_index, points in enumerate(mesh_rows):
                for point_index, point in enumerate(points):
                    vertices.append(
                        TINVertex(
                            vertex_id=f"v{section_index}:{side_label}:r{row_index}:p{point_index}",
                            x=float(point.x),
                            y=float(point.y),
                            z=float(point.z),
                            source_point_ref=_span_source_point_ref(sections, section_index, row_index, len(mesh_rows), point),
                            notes=_section_point_lite_notes(point),
                        )
                    )
            for row_index in range(len(mesh_rows) - 1):
                point_count = min(len(mesh_rows[row_index]), len(mesh_rows[row_index + 1]))
                for point_index in range(point_count - 1):
                    p00 = f"v{section_index}:{side_label}:r{row_index}:p{point_index}"
                    p01 = f"v{section_index}:{side_label}:r{row_index}:p{point_index + 1}"
                    p10 = f"v{section_index}:{side_label}:r{row_index + 1}:p{point_index}"
                    p11 = f"v{section_index}:{side_label}:r{row_index + 1}:p{point_index + 1}"
                    if _same_section_point_xy(mesh_rows[row_index][point_index], mesh_rows[row_index][point_index + 1]) and (
                        _same_section_point_xy(mesh_rows[row_index + 1][point_index], mesh_rows[row_index + 1][point_index + 1])
                    ):
                        continue
                    first_new_triangle = len(triangles)
                    _append_side_slope_strip_triangles(
                        triangles,
                        triangle_id_prefix=f"span:{section_index}:{side_label}:r{row_index}:p{point_index}",
                        side_label=side_label,
                        p00=p00,
                        p01=p01,
                        p10=p10,
                        p11=p11,
                        triangle_kind="corridor_daylight_bench_strip",
                    )
                    # Where overlap clipping gathered a row into a point, or the cap lies on the
                    # neighbouring section line, part of the quad has no area in plan or folds back.
                    corners = {
                        p00: mesh_rows[row_index][point_index],
                        p01: mesh_rows[row_index][point_index + 1],
                        p10: mesh_rows[row_index + 1][point_index],
                        p11: mesh_rows[row_index + 1][point_index + 1],
                    }
                    triangles[first_new_triangle:] = [
                        triangle
                        for triangle in triangles[first_new_triangle:]
                        if _strip_triangle_faces_up(corners[triangle.v1], corners[triangle.v2], corners[triangle.v3])
                    ]
    if not vertices or not triangles:
        return None
    source_summary = _side_slope_grid_source_summary(side_grids)
    z_values = [vertex.z for vertex in vertices]
    offset_values = [
        abs(float(point.lateral_offset))
        for grid in side_grids.values()
        for points in grid
        for point in points
    ]
    return TINSurface(
        schema_version=1,
        project_id=request.project_id,
        surface_id=request.surface_id,
        surface_kind="daylight_surface",
        label=f"Slope Face Surface - {request.corridor.corridor_id}",
        source_refs=[
            str(getattr(request.corridor, "corridor_id", "") or ""),
            str(getattr(request.applied_section_set, "applied_section_set_id", "") or ""),
        ]
        + source_summary["subassembly_refs"],
        vertex_rows=vertices,
        triangle_rows=triangles,
        boundary_refs=[f"{request.surface_id}:bench-daylight-boundary"],
        quality_rows=[
            *tie_quality,
            TINQualityRow(f"{request.surface_id}:station_count", "station_count", len(sections), "count"),
            TINQualityRow(f"{request.surface_id}:section_point_count", "section_point_count", len(vertices), "count"),
            TINQualityRow(f"{request.surface_id}:side_slope_point_count", "side_slope_point_count", side_slope_point_count, "count"),
            TINQualityRow(f"{request.surface_id}:bench_breakline_count", "bench_breakline_count", bench_breakline_count, "count"),
            TINQualityRow(f"{request.surface_id}:daylight_marker_count", "daylight_marker_count", daylight_marker_count, "count"),
            TINQualityRow(
                f"{request.surface_id}:linked_slope_face_point_count",
                "linked_slope_face_point_count",
                linked_slope_face_point_count,
                "count",
                notes="Evaluated Subassembly slope_face_surface link points consumed by Build Parametric.",
            ),
            TINQualityRow(f"{request.surface_id}:subassembly_ref_count", "subassembly_ref_count", len(source_summary["subassembly_refs"]), "count"),
            TINQualityRow(f"{request.surface_id}:offset_abs_max", "offset_abs_max", max(offset_values), "m"),
            TINQualityRow(f"{request.surface_id}:z_min", "z_min", min(z_values), "m"),
            TINQualityRow(f"{request.surface_id}:z_max", "z_max", max(z_values), "m"),
        ],
        provenance_rows=[
            TINProvenanceRow(
                provenance_id=f"{request.surface_id}:provenance:applied-section-bench-points",
                source_kind="applied_section_side_slope_points",
                source_ref=str(getattr(request.applied_section_set, "applied_section_set_id", "") or ""),
                notes="Corridor slope-face surface built from evaluated side_slope_surface, bench_surface, and daylight_marker breaklines. "
                + _side_slope_grid_provenance_notes(source_summary),
            )
        ],
    )


_FOLDED_STRIP = "folded or degenerate slope strip"


def _tie_clipped_daylight_runs(request, sections, side, grid) -> list[TINQualityRow]:
    """Fan surface strips between verified terrain hits without moving Applied Sections."""
    terrain = request.existing_ground_surface
    original_ids = {s.applied_section_id for s in request.applied_section_set.sections}
    # Supplemental rows interpolate the clipped marker too. Include them in the
    # same run rather than mistaking one for an independent ground hit.
    originals = [i for i, s in enumerate(sections) if s.applied_section_id in original_ids]
    clipped = {
        i for i in originals if any(
            d.kind == "applied_section_overlap_clip" and f"side={side}" in d.notes.split(";")
            for d in sections[i].diagnostic_rows
        )
    }
    if not clipped:
        return []
    sampler = TinSamplingService()
    quality = []
    cursor = 0
    previous_end = 0
    while cursor < len(originals):
        if originals[cursor] not in clipped:
            cursor += 1
            continue
        start = cursor
        while cursor < len(originals) and originals[cursor] in clipped:
            cursor += 1
        first, last = originals[start], originals[cursor - 1]
        reason = ""
        extent_note = ""
        if terrain is None:
            reason = "no existing ground TIN"
        elif not start or cursor == len(originals):
            reason = "missing bracketing section"
        else:
            left, right = start - 1, cursor
            lo, hi = originals[left], originals[right]
            reason = _try_daylight_fan(grid, sections, lo, hi, side, terrain, sampler)
            # Inside a tight arc the two ground hits can be in reverse order.
            # Try the nearest wider pair, staying within one slope reach of
            # each original anchor and never consuming another run's anchor.
            reach_lo = abs(grid[lo][-1].lateral_offset - grid[lo][0].lateral_offset)
            reach_hi = abs(grid[hi][-1].lateral_offset - grid[hi][0].lateral_offset)
            while reason == _FOLDED_STRIP and left > previous_end and right + 1 < len(originals):
                left -= 1
                right += 1
                outer_lo, outer_hi = originals[left], originals[right]
                if outer_lo in clipped or outer_hi in clipped:
                    break
                if (sections[lo].station - sections[outer_lo].station > reach_lo
                        or sections[outer_hi].station - sections[hi].station > reach_hi):
                    break
                reason = _try_daylight_fan(
                    grid, sections, outer_lo, outer_hi, side, terrain, sampler, inner=(lo, hi),
                )
                if not reason:
                    extent_note = f"; widened anchors STA {sections[outer_lo].station:g} to {sections[outer_hi].station:g}"
            previous_end = right if not reason else cursor
        kind = "daylight_clip_fallback" if reason else "daylight_clip_tie"
        quality.append(TINQualityRow(
            f"{request.surface_id}:{kind}:{side}:{first}", kind, cursor - start, "count",
            notes=f"{side} STA {sections[first].station:g} to {sections[last].station:g}: "
            + (f"retained clipped rows; check {reason}" if reason else f"tied to terrain {terrain.surface_id}{extent_note}"),
        ))
    return quality


def _try_daylight_fan(grid, sections, lo, hi, side, terrain, sampler, *, inner=None) -> str:
    first, last = grid[lo], grid[hi]
    span = sections[hi].station - sections[lo].station
    scope = {(s.alignment_id, s.region_id, s.template_id, s.assembly_id) for s in sections[lo:hi + 1]}
    if len(scope) != 1 or any(sections[i].station <= sections[i - 1].station for i in range(lo + 1, hi + 1)):
        return "station order or region boundary"
    if any(s.active_intersection_id for s in sections[lo:hi + 1]):
        return "intersection ownership"
    if [p.point_role for p in first] != [p.point_role for p in last] or first[-1].point_role != "daylight_marker":
        return "incompatible slope or bench breaklines"
    # Use the same vertical residual as the existing TIN intersection solver.
    tolerance = 1.0e-6
    for end in (first[-1], last[-1]):
        delta = _side_slope_point_terrain_delta(end, surface=terrain, sampling_service=sampler)
        if delta is None or abs(delta) > tolerance:
            return "adjacent daylight markers against the TIN"

    candidate = [first]
    sign = 1 if side == "left" else -1
    for i in range(lo + 1, hi):
        edge = grid[i][0]
        ratio = (sections[i].station - sections[lo].station) / span
        # Rotate the local slope chain toward the neighbouring daylight chord.
        # Do not stretch the benches or flatten the last slope to fit the chord.
        dx = _lerp(first[-1].x, last[-1].x, ratio) - edge.x
        dy = _lerp(first[-1].y, last[-1].y, ratio) - edge.y
        reach = math.hypot(dx, dy)
        nx, ny = _outward_normal_for_side(sections[i].frame, side_label=side)
        if dx * nx + dy * ny <= 0:
            return "inward or collapsed daylight span"
        ux, uy = dx / reach, dy / reach
        row = [edge]
        # Rotate neighbouring intact profiles without replacing their own
        # bench widths or grades with values from the wider anchors.
        source_a, source_b, weight = first, last, ratio
        if inner is not None:
            start, end = inner
            if not start < i < end:
                source_a = source_b = grid[i]
                if [p.point_role for p in source_a] != [p.point_role for p in first]:
                    return "incompatible slope or bench breaklines"
            else:
                source_a, source_b = grid[start], grid[end]
                weight = (sections[i].station - sections[start].station) / (sections[end].station - sections[start].station)
        for a, b in zip(source_a[1:], source_b[1:]):
            width = sign * _lerp(a.lateral_offset - source_a[0].lateral_offset, b.lateral_offset - source_b[0].lateral_offset, weight)
            rise = _lerp(a.z - source_a[0].z, b.z - source_b[0].z, weight)
            point = a if a is b else _interpolate_between_side_slope_points(a, b, weight, role=a.point_role)
            row.append(replace(point, x=edge.x + ux * width, y=edge.y + uy * width,
                               z=edge.z + rise, lateral_offset=edge.lateral_offset + sign * width))
        # The marker can duplicate the final slope vertex. Solve the last
        # segment once and keep both roles coincident at the verified hit.
        end = len(row) - 1
        if end > 1 and _same_section_point_xy(row[end], row[end - 1]):
            end -= 1
        base = row[end - 1]
        run = sign * (row[end].lateral_offset - base.lateral_offset)
        if run <= 0:
            return "zero final slope width"
        # A reconstructed bench must not already cross the terrain before
        # the closing segment. Missing TIN coverage is not a confirmed tie.
        deltas = [_side_slope_point_terrain_delta(p, surface=terrain, sampling_service=sampler) for p in row[:end]]
        if any(d is None or abs(d) <= tolerance or d * deltas[0] <= 0 for d in deltas):
            return "terrain coverage or an earlier bench crossing"
        slope = (row[end].z - base.z) / run
        hit = _find_slope_face_tin_intersection(
            sampling_service=sampler, surface=terrain, edge_x=base.x, edge_y=base.y, edge_z=base.z,
            normal_x=ux, normal_y=uy, slope=slope,
            max_width=max(run, reach - sign * (base.lateral_offset - edge.lateral_offset)),
        )
        if hit is None:
            return "terrain coverage or final slope reach"
        x, y, z = hit
        for j in range(end, len(row)):
            row[j] = replace(row[j], x=x, y=y, z=z, lateral_offset=edge.lateral_offset + sign * math.hypot(x - edge.x, y - edge.y))
        residual = _side_slope_point_terrain_delta(row[-1], surface=terrain, sampling_service=sampler)
        if residual is None or abs(residual) > tolerance:
            return "terrain intersection residual"
        candidate.append(row)
    candidate.append(last)
    # Both triangles must survive the strip builder. Commit the run atomically.
    for a, b in zip(candidate, candidate[1:]):
        for p, q, r, s in zip(a, a[1:], b, b[1:]):
            if _same_section_point_xy(p, q) and _same_section_point_xy(r, s):
                continue
            faces = ((p, s, q), (p, r, s)) if side == "left" else ((p, q, s), (p, s, r))
            if not all(_strip_triangle_faces_up(*face) for face in faces):
                return _FOLDED_STRIP
    grid[lo + 1:hi] = candidate[1:-1]
    return ""


def _append_side_slope_strip_triangles(
    triangles: list[TINTriangle],
    *,
    triangle_id_prefix: str,
    side_label: str,
    p00: str,
    p01: str,
    p10: str,
    p11: str,
    triangle_kind: str,
) -> None:
    if str(side_label or "").strip().lower() == "left":
        triangles.append(TINTriangle(f"{triangle_id_prefix}:a", p00, p11, p01, triangle_kind=triangle_kind))
        triangles.append(TINTriangle(f"{triangle_id_prefix}:b", p00, p10, p11, triangle_kind=triangle_kind))
        return
    triangles.append(TINTriangle(f"{triangle_id_prefix}:a", p00, p01, p11, triangle_kind=triangle_kind))
    triangles.append(TINTriangle(f"{triangle_id_prefix}:b", p00, p11, p10, triangle_kind=triangle_kind))


def _strip_triangle_faces_up(
    first: _SectionPointLite,
    second: _SectionPointLite,
    third: _SectionPointLite,
    minimum_plan_area: float = 1.0e-9,
) -> bool:
    """Strip triangles wind counterclockwise in plan; 1e-9 m2 is rounding noise of a collinear cap."""

    doubled_area = (float(second.x) - float(first.x)) * (float(third.y) - float(first.y)) - (
        float(second.y) - float(first.y)
    ) * (float(third.x) - float(first.x))
    return 0.5 * doubled_area > minimum_plan_area


def _same_section_point_xy(first: _SectionPointLite, second: _SectionPointLite, tolerance: float = 1.0e-8) -> bool:
    return _distance_xy(first.x, first.y, second.x, second.y) <= tolerance


def _harmonized_side_slope_pair_rows(
    first: list[_SectionPointLite],
    second: list[_SectionPointLite],
) -> tuple[list[_SectionPointLite], list[_SectionPointLite]]:
    """Return pair rows with matching point counts while preserving both polylines."""

    first = list(first or [])
    second = list(second or [])
    if len(first) >= 2 and len(first) == len(second):
        return first, second
    params = _merged_side_slope_polyline_params(first, second)
    if len(params) < 2:
        return first, second
    first_row = [_interpolate_side_slope_point_at_param(first, param) for param in params]
    second_row = [_interpolate_side_slope_point_at_param(second, param) for param in params]
    if len(first_row) >= 2 and len(first_row) == len(second_row):
        return first_row, second_row
    return first, second


def _merged_side_slope_polyline_params(*rows: list[_SectionPointLite], tolerance: float = 1.0e-9) -> list[float]:
    params = [0.0, 1.0]
    for row in rows:
        params.extend(_side_slope_polyline_params(row))
    output: list[float] = []
    for value in sorted(max(0.0, min(1.0, float(param))) for param in params):
        if not output or abs(value - output[-1]) > tolerance:
            output.append(value)
    return output


def _side_slope_polyline_params(row: list[_SectionPointLite]) -> list[float]:
    points = list(row or [])
    if len(points) < 2:
        return []
    distances = [0.0]
    total = 0.0
    for index in range(1, len(points)):
        total += _distance_3d(points[index - 1], points[index])
        distances.append(total)
    if total <= 1.0e-12:
        denom = max(1, len(points) - 1)
        return [float(index) / float(denom) for index in range(len(points))]
    return [float(distance) / float(total) for distance in distances]


def _interpolate_side_slope_point_at_param(row: list[_SectionPointLite], param: float) -> _SectionPointLite:
    points = list(row or [])
    if not points:
        return _SectionPointLite("", 0.0, 0.0, 0.0, 0.0, "")
    if len(points) == 1:
        return points[0]
    params = _side_slope_polyline_params(points)
    if len(params) != len(points):
        return points[-1]
    target = max(0.0, min(1.0, float(param)))
    if target <= params[0] + 1.0e-9:
        return points[0]
    if target >= params[-1] - 1.0e-9:
        return points[-1]
    last_segment = max(0, len(points) - 2)
    segment = 0
    while segment < last_segment and target > params[segment + 1] + 1.0e-12:
        segment += 1
    start = points[segment]
    end = points[segment + 1]
    start_param = params[segment]
    end_param = params[segment + 1]
    span = max(float(end_param) - float(start_param), 1.0e-12)
    ratio = (target - float(start_param)) / span
    role = _interpolated_side_slope_role(start, end, ratio)
    return _SectionPointLite(
        point_id=f"{start.point_id}->{end.point_id}@{target:.6g}",
        x=_lerp(start.x, end.x, ratio),
        y=_lerp(start.y, end.y, ratio),
        z=_lerp(start.z, end.z, ratio),
        lateral_offset=_lerp(start.lateral_offset, end.lateral_offset, ratio),
        point_role=role,
        compatibility_ref=_interpolated_compatibility_ref(start, end),
        subassembly_ref=_interpolated_subassembly_ref(start, end),
    )


def _interpolated_side_slope_role(start: _SectionPointLite, end: _SectionPointLite, ratio: float) -> str:
    if float(ratio) >= 1.0 - 1.0e-9:
        return str(getattr(end, "point_role", "") or "")
    start_role = str(getattr(start, "point_role", "") or "")
    end_role = str(getattr(end, "point_role", "") or "")
    if start_role == "bench_surface" or end_role == "bench_surface":
        return "bench_surface"
    if start_role == "terminal_edge":
        return end_role if end_role != "daylight_marker" else "side_slope_surface"
    if end_role == "daylight_marker":
        return start_role if start_role else "side_slope_surface"
    return start_role or end_role


def _distance_3d(first: _SectionPointLite, second: _SectionPointLite) -> float:
    return math.sqrt(
        (float(second.x) - float(first.x)) ** 2
        + (float(second.y) - float(first.y)) ** 2
        + (float(second.z) - float(first.z)) ** 2
    )


def _side_slope_point_grids(
    sections: list[object],
    *,
    fallback_half_width: float,
    existing_ground_surface: TINSurface | None = None,
) -> dict[str, list[list[_SectionPointLite]]]:
    grids: dict[str, list[list[_SectionPointLite]]] = {}
    for side_label in ("left", "right"):
        grid: list[list[_SectionPointLite]] = []
        section_rows = list(sections or [])
        for section in section_rows:
            rows = _side_slope_points_for_section(
                section,
                side_label=side_label,
                fallback_half_width=fallback_half_width,
            )
            if len(rows) < 2:
                grid = []
                break
            # AppliedSection daylight markers are evaluated source-truth for Build Corridor.
            # Terrain tie-in here is only a fallback for rows that do not yet carry one.
            if not _row_has_daylight_marker(rows):
                rows = _terrain_adjusted_side_slope_points_for_section(
                    section,
                    rows,
                    side_label=side_label,
                    existing_ground_surface=existing_ground_surface,
                )
            grid.append(rows)
        if len(grid) >= 2:
            grids[side_label] = grid
    return grids


def _row_has_daylight_marker(row: list[_SectionPointLite]) -> bool:
    return any(str(getattr(point, "point_role", "") or "") == "daylight_marker" for point in list(row or []))


def _span_source_point_ref(
    sections: list[object],
    section_index: int,
    row_index: int,
    row_count: int,
    point: _SectionPointLite,
) -> str:
    if row_index <= 0:
        section = sections[section_index] if section_index < len(sections) else None
    elif row_index >= max(0, int(row_count) - 1):
        section = sections[section_index + 1] if section_index + 1 < len(sections) else None
    else:
        section = None
    section_id = str(getattr(section, "applied_section_id", "") or "") if section is not None else ""
    if section_id:
        return f"{section_id}:{point.point_id}"
    return str(getattr(point, "point_id", "") or "")


def _side_slope_points_for_section(
    section,
    *,
    side_label: str,
    fallback_half_width: float,
) -> list[_SectionPointLite]:
    edge_offset, edge_z = _section_terminal_edge(section, side_label=side_label, fallback_half_width=fallback_half_width)
    frame = getattr(section, "frame", None)
    edge_x, edge_y, edge_z = _xy_at_offset(frame, edge_offset, edge_z)
    direction = 1.0 if side_label == "left" else -1.0
    rows = [
        _SectionPointLite(
            point_id=f"{side_label}:terminal-edge",
            x=edge_x,
            y=edge_y,
            z=edge_z,
            lateral_offset=edge_offset,
            point_role="terminal_edge",
        )
    ]
    for point in _section_points_for_slope_face_role(section):
        role = str(getattr(point, "point_role", "") or "")
        if role not in {"side_slope_surface", "bench_surface", "daylight_marker"}:
            continue
        offset = float(getattr(point, "lateral_offset", 0.0) or 0.0)
        if side_label == "left" and offset < edge_offset - 1.0e-9:
            continue
        if side_label == "right" and offset > edge_offset + 1.0e-9:
            continue
        rows.append(
            _SectionPointLite(
                point_id=str(getattr(point, "point_id", "") or role),
                x=float(getattr(point, "x", 0.0) or 0.0),
                y=float(getattr(point, "y", 0.0) or 0.0),
                z=float(getattr(point, "z", 0.0) or 0.0),
                lateral_offset=offset,
                point_role=role,
                compatibility_ref=_point_compatibility_ref(point),
                subassembly_ref=_point_subassembly_ref(point),
            )
        )
    rows.sort(key=lambda point: (float(point.lateral_offset) - edge_offset) * direction)
    output: list[_SectionPointLite] = []
    for point in rows:
        if output:
            previous = output[-1]
            if (
                abs(float(point.lateral_offset) - float(previous.lateral_offset)) <= 1.0e-9
                and abs(float(point.z) - float(previous.z)) <= 1.0e-9
                and "daylight_marker"
                not in {
                    str(getattr(point, "point_role", "") or ""),
                    str(getattr(previous, "point_role", "") or ""),
                }
            ):
                continue
        output.append(point)
    return output


def _terrain_adjusted_side_slope_points_for_section(
    section,
    rows: list[_SectionPointLite],
    *,
    side_label: str,
    existing_ground_surface: TINSurface | None,
) -> list[_SectionPointLite]:
    if existing_ground_surface is None or len(rows) < 1:
        return rows
    terminal = rows[0]
    daylight_width, slope = _section_daylight_policy_for_side(section, side_label=side_label)
    if daylight_width <= 1.0e-9 or abs(float(slope or 0.0)) <= 1.0e-12:
        return rows
    frame = getattr(section, "frame", None)
    has_bench_breakline = any(
        str(getattr(point, "point_role", "") or "") == "bench_surface"
        for point in list(rows[1:] or [])
    )
    sampling_service = TinSamplingService()
    if has_bench_breakline:
        piecewise_rows = _terrain_adjusted_piecewise_side_slope_points(
            rows,
            surface=existing_ground_surface,
            sampling_service=sampling_service,
        )
        if piecewise_rows is not None:
            return piecewise_rows
    normal_x, normal_y = _outward_normal_for_side(frame, side_label=side_label)
    outer = _resolve_slope_face_outer_point(
        sampling_service=sampling_service,
        surface=existing_ground_surface,
        edge_x=float(terminal.x),
        edge_y=float(terminal.y),
        edge_z=float(terminal.z),
        normal_x=normal_x,
        normal_y=normal_y,
        max_width=daylight_width,
        slope=slope,
    )
    outer_offset = float(terminal.lateral_offset) + (1.0 if side_label == "left" else -1.0) * _distance_xy(
        terminal.x,
        terminal.y,
        outer.x,
        outer.y,
    )
    slope_sign = _slope_sign_from_points(terminal.z, outer.z)
    adjusted: list[_SectionPointLite] = [terminal]
    for point in list(rows[1:] or []):
        if str(getattr(point, "point_role", "") or "") == "daylight_marker":
            continue
        if not _point_between_offsets(
            float(point.lateral_offset),
            float(terminal.lateral_offset),
            outer_offset,
        ):
            continue
        point = _terrain_oriented_side_slope_point(
            point,
            terminal=terminal,
            slope_sign=slope_sign,
            preserve_wrong_direction=has_bench_breakline,
        )
        if point is None:
            continue
        adjusted.append(point)
    if (
        abs(float(adjusted[-1].lateral_offset) - outer_offset) > 1.0e-6
        or abs(float(adjusted[-1].z) - float(outer.z)) > 1.0e-6
    ):
        adjusted.append(
            _SectionPointLite(
                point_id=f"{side_label}:terrain-daylight",
                x=float(outer.x),
                y=float(outer.y),
                z=float(outer.z),
                lateral_offset=outer_offset,
                point_role="daylight_marker",
            )
        )
    return adjusted


def _terrain_adjusted_piecewise_side_slope_points(
    rows: list[_SectionPointLite],
    *,
    surface: TINSurface,
    sampling_service: TinSamplingService,
) -> list[_SectionPointLite] | None:
    if len(rows) < 2:
        return None
    terminal = rows[0]
    slope_sign = _terrain_slope_sign_at_point(
        terminal,
        surface=surface,
        sampling_service=sampling_service,
    )
    if slope_sign == 0:
        return rows
    oriented = [terminal]
    for point in list(rows[1:] or []):
        oriented_point = _terrain_oriented_side_slope_point(
            point,
            terminal=terminal,
            slope_sign=slope_sign,
            preserve_wrong_direction=True,
        )
        if oriented_point is not None:
            oriented.append(oriented_point)
    oriented = _unique_side_slope_points(oriented)
    if len(oriented) < 2:
        return None
    intersection = _find_piecewise_side_slope_terrain_intersection(
        oriented,
        surface=surface,
        sampling_service=sampling_service,
    )
    if intersection is None:
        return oriented
    segment_index, point = intersection
    return oriented[: segment_index + 1] + [point]


def _terrain_slope_sign_at_point(
    point: _SectionPointLite,
    *,
    surface: TINSurface,
    sampling_service: TinSamplingService,
    tolerance: float = 1.0e-6,
) -> int:
    sample = sampling_service.sample_xy(surface=surface, x=float(point.x), y=float(point.y))
    if not bool(getattr(sample, "found", False)) or getattr(sample, "z", None) is None:
        return 0
    delta = float(sample.z) - float(point.z)
    if delta > tolerance:
        return 1
    if delta < -tolerance:
        return -1
    return 0


def _unique_side_slope_points(rows: list[_SectionPointLite]) -> list[_SectionPointLite]:
    output: list[_SectionPointLite] = []
    for point in list(rows or []):
        if output:
            previous = output[-1]
            if (
                abs(float(point.lateral_offset) - float(previous.lateral_offset)) <= 1.0e-9
                and abs(float(point.z) - float(previous.z)) <= 1.0e-9
                and "daylight_marker"
                not in {
                    str(getattr(point, "point_role", "") or ""),
                    str(getattr(previous, "point_role", "") or ""),
                }
            ):
                continue
        output.append(point)
    return output


def _find_piecewise_side_slope_terrain_intersection(
    rows: list[_SectionPointLite],
    *,
    surface: TINSurface,
    sampling_service: TinSamplingService,
    tolerance: float = 1.0e-6,
) -> tuple[int, _SectionPointLite] | None:
    if len(rows) < 2:
        return None
    previous_delta = _side_slope_point_terrain_delta(rows[0], surface=surface, sampling_service=sampling_service)
    for index in range(len(rows) - 1):
        start = rows[index]
        end = rows[index + 1]
        end_delta = _side_slope_point_terrain_delta(end, surface=surface, sampling_service=sampling_service)
        if previous_delta is None:
            previous_delta = end_delta
            continue
        if end_delta is None:
            continue
        if abs(end_delta) <= tolerance and index > 0:
            return index + 1, _as_daylight_marker(end)
        if previous_delta * end_delta < 0.0:
            intersection = _bisect_piecewise_side_slope_intersection(
                start,
                end,
                surface=surface,
                sampling_service=sampling_service,
                tolerance=tolerance,
            )
            if intersection is not None:
                return index, intersection
        previous_delta = end_delta
    return None


def _side_slope_point_terrain_delta(
    point: _SectionPointLite,
    *,
    surface: TINSurface,
    sampling_service: TinSamplingService,
) -> float | None:
    sample = sampling_service.sample_xy(surface=surface, x=float(point.x), y=float(point.y))
    if not bool(getattr(sample, "found", False)) or getattr(sample, "z", None) is None:
        return None
    return float(point.z) - float(sample.z)


def _bisect_piecewise_side_slope_intersection(
    start: _SectionPointLite,
    end: _SectionPointLite,
    *,
    surface: TINSurface,
    sampling_service: TinSamplingService,
    tolerance: float,
    iterations: int = 32,
) -> _SectionPointLite | None:
    low = 0.0
    high = 1.0
    low_point = _interpolate_between_side_slope_points(start, end, low, role=start.point_role)
    low_delta = _side_slope_point_terrain_delta(low_point, surface=surface, sampling_service=sampling_service)
    if low_delta is None:
        return None
    for _index in range(max(1, int(iterations))):
        mid = (low + high) * 0.5
        mid_point = _interpolate_between_side_slope_points(start, end, mid, role="daylight_marker")
        mid_delta = _side_slope_point_terrain_delta(mid_point, surface=surface, sampling_service=sampling_service)
        if mid_delta is None:
            return None
        if abs(mid_delta) <= tolerance or abs(high - low) <= tolerance:
            return _as_daylight_marker(mid_point)
        if low_delta * mid_delta <= 0.0:
            high = mid
        else:
            low = mid
            low_delta = mid_delta
    return _as_daylight_marker(
        _interpolate_between_side_slope_points(start, end, (low + high) * 0.5, role="daylight_marker")
    )


def _interpolate_between_side_slope_points(
    start: _SectionPointLite,
    end: _SectionPointLite,
    ratio: float,
    *,
    role: str,
) -> _SectionPointLite:
    t = min(max(float(ratio), 0.0), 1.0)
    return _SectionPointLite(
        point_id=f"{start.point_id}->{end.point_id}@{t:.6g}",
        x=float(start.x) + (float(end.x) - float(start.x)) * t,
        y=float(start.y) + (float(end.y) - float(start.y)) * t,
        z=float(start.z) + (float(end.z) - float(start.z)) * t,
        lateral_offset=float(start.lateral_offset) + (float(end.lateral_offset) - float(start.lateral_offset)) * t,
        point_role=role,
        compatibility_ref=_interpolated_compatibility_ref(start, end),
        subassembly_ref=_interpolated_subassembly_ref(start, end),
    )


def _as_daylight_marker(point: _SectionPointLite) -> _SectionPointLite:
    return _SectionPointLite(
        point_id=point.point_id if str(point.point_role or "") == "daylight_marker" else f"{point.point_id}:daylight",
        x=point.x,
        y=point.y,
        z=point.z,
        lateral_offset=point.lateral_offset,
        point_role="daylight_marker",
        compatibility_ref=_point_compatibility_ref(point),
        subassembly_ref=_point_subassembly_ref(point),
    )


def _terrain_oriented_side_slope_point(
    point: _SectionPointLite,
    *,
    terminal: _SectionPointLite,
    slope_sign: int,
    preserve_wrong_direction: bool,
) -> _SectionPointLite | None:
    """Preserve bench breaklines while matching the terrain cut/fill direction."""

    if slope_sign == 0:
        return point
    terminal_z = float(terminal.z)
    point_z = float(point.z)
    wrong_fill_or_cut_direction = (
        (slope_sign > 0 and point_z < terminal_z - 1.0e-6)
        or (slope_sign < 0 and point_z > terminal_z + 1.0e-6)
    )
    if not wrong_fill_or_cut_direction:
        return point
    if not preserve_wrong_direction:
        return None
    oriented_z = terminal_z + float(slope_sign) * abs(point_z - terminal_z)
    return _SectionPointLite(
        point_id=point.point_id,
        x=point.x,
        y=point.y,
        z=oriented_z,
        lateral_offset=point.lateral_offset,
        point_role=point.point_role,
        compatibility_ref=_point_compatibility_ref(point),
        subassembly_ref=_point_subassembly_ref(point),
    )


def _section_daylight_policy_for_side(section, *, side_label: str) -> tuple[float, float]:
    if side_label == "left":
        return (
            max(float(getattr(section, "daylight_left_width", 0.0) or 0.0), 0.0),
            float(getattr(section, "daylight_left_slope", 0.0) or 0.0),
        )
    return (
        max(float(getattr(section, "daylight_right_width", 0.0) or 0.0), 0.0),
        float(getattr(section, "daylight_right_slope", 0.0) or 0.0),
    )


def _outward_normal_for_side(frame, *, side_label: str) -> tuple[float, float]:
    angle_rad = math.radians(float(getattr(frame, "tangent_direction_deg", 0.0) or 0.0))
    nx = -math.sin(angle_rad)
    ny = math.cos(angle_rad)
    if side_label == "right":
        return -nx, -ny
    return nx, ny


def _distance_xy(x0: float, y0: float, x1: float, y1: float) -> float:
    return math.hypot(float(x1) - float(x0), float(y1) - float(y0))


def _slope_sign_from_points(start_z: float, end_z: float, *, tolerance: float = 1.0e-6) -> int:
    delta = float(end_z) - float(start_z)
    if delta > tolerance:
        return 1
    if delta < -tolerance:
        return -1
    return 0


def _point_between_offsets(value: float, start: float, end: float, *, tolerance: float = 1.0e-6) -> bool:
    low = min(float(start), float(end)) - tolerance
    high = max(float(start), float(end)) + tolerance
    return low <= float(value) <= high


def _section_terminal_edge(section, *, side_label: str, fallback_half_width: float) -> tuple[float, float]:
    left_width, right_width = _surface_width_rows_for_section(section, fallback_half_width=fallback_half_width)
    frame = getattr(section, "frame", None)
    frame_z = float(getattr(frame, "z", 0.0) or 0.0)
    edge = (left_width, frame_z) if side_label == "left" else (-right_width, frame_z)
    for point in list(getattr(section, "point_rows", []) or []):
        role = str(getattr(point, "point_role", "") or "")
        if role not in {"fg_surface", "ditch_surface"}:
            continue
        offset = float(getattr(point, "lateral_offset", 0.0) or 0.0)
        z = float(getattr(point, "z", frame_z) or frame_z)
        if side_label == "left":
            if offset > edge[0] or (abs(offset - edge[0]) <= 1.0e-9 and z > edge[1]):
                edge = (offset, z)
        elif offset < edge[0] or (abs(offset - edge[0]) <= 1.0e-9 and z > edge[1]):
            edge = (offset, z)
    return edge


def _xy_at_offset(frame, offset: float, z: float) -> tuple[float, float, float]:
    angle_rad = math.radians(float(getattr(frame, "tangent_direction_deg", 0.0) or 0.0))
    normal_x = -math.sin(angle_rad)
    normal_y = math.cos(angle_rad)
    base_x = float(getattr(frame, "x", 0.0) or 0.0)
    base_y = float(getattr(frame, "y", 0.0) or 0.0)
    return base_x + normal_x * float(offset), base_y + normal_y * float(offset), float(z)


def _section_rows_for_request(request: CorridorDesignSurfaceGeometryRequest, *, surface_kind: str = "") -> list[object]:
    sections = _section_rows(request.applied_section_set)
    sections = _transition_augmented_sections(
        sections,
        surface_transition_model=getattr(request, "surface_transition_model", None),
        surface_kind=surface_kind,
    )
    if not bool(getattr(request, "supplemental_sampling_enabled", False)):
        return sections
    return supplemental_sampled_sections(
        sections,
        max_spacing=float(getattr(request, "supplemental_sampling_max_spacing", SUPPLEMENTAL_SAMPLING_MAX_SPACING) or SUPPLEMENTAL_SAMPLING_MAX_SPACING),
        tangent_delta_threshold_deg=float(
            getattr(request, "supplemental_sampling_tangent_delta_deg", SUPPLEMENTAL_FRAME_TANGENT_DELTA_THRESHOLD_DEG)
            or SUPPLEMENTAL_FRAME_TANGENT_DELTA_THRESHOLD_DEG
        ),
        chord_deviation_threshold=float(
            getattr(request, "supplemental_sampling_chord_deviation", SUPPLEMENTAL_FRAME_CHORD_DEVIATION_THRESHOLD)
            or SUPPLEMENTAL_FRAME_CHORD_DEVIATION_THRESHOLD
        ),
        frame_resolver=getattr(request, "supplemental_frame_resolver", None),
    )


def transition_augmented_applied_section_set(
    applied_section_set: AppliedSectionSet,
    *,
    surface_transition_model: SurfaceTransitionModel | None,
    surface_kind: str,
) -> AppliedSectionSet:
    """Return an AppliedSectionSet with deterministic transition rows inserted."""

    source_sections = _section_rows(applied_section_set)
    sections = _transition_augmented_sections(
        source_sections,
        surface_transition_model=surface_transition_model,
        surface_kind=surface_kind,
    )
    station_rows = [
        AppliedSectionStationRow(
            station_row_id=f"{getattr(section, 'applied_section_id', f'section:{index + 1}')}:station",
            station=_section_station(section),
            applied_section_id=str(getattr(section, "applied_section_id", "") or f"section:{index + 1}"),
            kind="transition_sample" if _is_transition_generated_section(section) else "regular_sample",
        )
        for index, section in enumerate(sections)
    ]
    return AppliedSectionSet(
        schema_version=int(getattr(applied_section_set, "schema_version", 1) or 1),
        project_id=str(getattr(applied_section_set, "project_id", "") or ""),
        applied_section_set_id=str(getattr(applied_section_set, "applied_section_set_id", "") or ""),
        corridor_id=str(getattr(applied_section_set, "corridor_id", "") or ""),
        alignment_id=str(getattr(applied_section_set, "alignment_id", "") or ""),
        label=str(getattr(applied_section_set, "label", "") or ""),
        station_rows=station_rows,
        sections=sections,
    )


def _transition_augmented_sections(
    sections: list[object],
    *,
    surface_transition_model: SurfaceTransitionModel | None,
    surface_kind: str,
) -> list[object]:
    if len(sections) < 2 or surface_transition_model is None:
        return sections
    output: list[object] = []
    for index in range(len(sections) - 1):
        first = sections[index]
        second = sections[index + 1]
        output.append(first)
        transition = _matching_transition_for_section_span(
            surface_transition_model,
            first,
            second,
            surface_kind=surface_kind,
        )
        if transition is None:
            continue
        for sample_index, station in enumerate(_transition_sample_stations(first, second, transition), start=1):
            ratio = _station_ratio(first, second, station)
            output.append(
                _interpolate_transition_applied_section(
                    first,
                    second,
                    ratio,
                    transition=transition,
                    surface_kind=surface_kind,
                    sequence_index=sample_index,
                )
            )
    output.append(sections[-1])
    return sorted(output, key=lambda section: (_section_station(section), str(getattr(section, "applied_section_id", "") or "")))


def _matching_transition_for_section_span(
    surface_transition_model: SurfaceTransitionModel,
    first,
    second,
    *,
    surface_kind: str,
) -> SurfaceTransitionRange | None:
    first_region = str(getattr(first, "region_id", "") or "(unassigned)")
    second_region = str(getattr(second, "region_id", "") or "(unassigned)")
    span_start = min(_section_station(first), _section_station(second))
    span_end = max(_section_station(first), _section_station(second))
    candidates: list[SurfaceTransitionRange] = []
    for row in list(getattr(surface_transition_model, "transition_ranges", []) or []):
        if not bool(getattr(row, "enabled", True)):
            continue
        if str(getattr(row, "approval_status", "") or "") == "disabled":
            continue
        if surface_kind and surface_kind not in list(getattr(row, "target_surface_kinds", []) or []):
            continue
        row_from = str(getattr(row, "from_region_ref", "") or "")
        row_to = str(getattr(row, "to_region_ref", "") or "")
        if (row_from, row_to) != (first_region, second_region) and (row_from, row_to) != (second_region, first_region):
            continue
        row_start, row_end = _transition_station_range(row)
        if max(span_start, row_start) >= min(span_end, row_end):
            continue
        candidates.append(row)
    return candidates[0] if candidates else None


def _transition_sample_stations(first, second, transition: SurfaceTransitionRange) -> list[float]:
    span_start = min(_section_station(first), _section_station(second))
    span_end = max(_section_station(first), _section_station(second))
    transition_start, transition_end = _transition_station_range(transition)
    start = max(span_start, transition_start)
    end = min(span_end, transition_end)
    if start >= end:
        return []
    interval = max(float(getattr(transition, "sample_interval", 0.0) or 0.0), 0.1)
    stations: list[float] = []
    value = start
    while value < end - 1.0e-9:
        if span_start + 1.0e-9 < value < span_end - 1.0e-9:
            stations.append(round(value, 9))
        value += interval
    return stations


def _transition_station_range(transition: SurfaceTransitionRange) -> tuple[float, float]:
    start = float(getattr(transition, "station_start", 0.0) or 0.0)
    end = float(getattr(transition, "station_end", 0.0) or 0.0)
    return (start, end) if start <= end else (end, start)


def _station_ratio(first, second, station: float) -> float:
    first_station = _section_station(first)
    second_station = _section_station(second)
    delta = second_station - first_station
    if abs(delta) <= 1.0e-9:
        return 0.0
    return (float(station) - first_station) / delta


def _interpolate_transition_applied_section(
    first,
    second,
    ratio: float,
    *,
    transition: SurfaceTransitionRange,
    surface_kind: str,
    sequence_index: int,
) -> AppliedSection:
    section = _interpolate_applied_section(first, second, ratio, sequence_index=sequence_index)
    transition_id = str(getattr(transition, "transition_id", "") or "transition")
    transition_mode = str(getattr(transition, "transition_mode", "") or "interpolate_matching_roles")
    point_rows = list(getattr(section, "point_rows", []) or [])
    diagnostics = _transition_generated_diagnostics(
        first,
        second,
        transition=transition,
        surface_kind=surface_kind,
        transition_mode=transition_mode,
    )
    if transition_mode == "interpolate_width":
        point_rows = [
            point
            for point in point_rows
            if str(getattr(point, "point_role", "") or "") not in {"fg_surface", "subgrade_surface", "ditch_surface"}
        ]
    return AppliedSection(
        schema_version=int(getattr(section, "schema_version", 1) or 1),
        project_id=str(getattr(section, "project_id", "") or ""),
        applied_section_id=f"{transition_id}:generated:{surface_kind}:{sequence_index}",
        corridor_id=str(getattr(section, "corridor_id", "") or ""),
        alignment_id=str(getattr(section, "alignment_id", "") or ""),
        profile_id=str(getattr(section, "profile_id", "") or ""),
        assembly_id=str(getattr(section, "assembly_id", "") or ""),
        station=float(getattr(section, "station", 0.0) or 0.0),
        template_id=str(getattr(section, "template_id", "") or ""),
        region_id=str(getattr(section, "region_id", "") or ""),
        frame=_transition_generated_frame(getattr(section, "frame", None), transition_id=transition_id, transition_mode=transition_mode),
        surface_left_width=float(getattr(section, "surface_left_width", 0.0) or 0.0),
        surface_right_width=float(getattr(section, "surface_right_width", 0.0) or 0.0),
        subgrade_depth=float(getattr(section, "subgrade_depth", 0.0) or 0.0),
        daylight_left_width=float(getattr(section, "daylight_left_width", 0.0) or 0.0),
        daylight_right_width=float(getattr(section, "daylight_right_width", 0.0) or 0.0),
        daylight_left_slope=float(getattr(section, "daylight_left_slope", 0.0) or 0.0),
        daylight_right_slope=float(getattr(section, "daylight_right_slope", 0.0) or 0.0),
        point_rows=point_rows,
        subassembly_rows=list(getattr(section, "subassembly_rows", []) or []),
        quantity_rows=[],
        active_intersection_id=str(getattr(section, "active_intersection_id", "") or ""),
        active_intersection_control_area_id=str(getattr(section, "active_intersection_control_area_id", "") or ""),
        active_intersection_leg_id=str(getattr(section, "active_intersection_leg_id", "") or ""),
        active_intersection_leg_role=str(getattr(section, "active_intersection_leg_role", "") or ""),
        active_intersection_control_region_refs=list(getattr(section, "active_intersection_control_region_refs", []) or []),
        active_intersection_grading_policy_ref=str(getattr(section, "active_intersection_grading_policy_ref", "") or ""),
        intersection_diagnostic_rows=list(getattr(section, "intersection_diagnostic_rows", []) or []),
        active_structure_ids=list(getattr(section, "active_structure_ids", []) or []),
        structure_diagnostic_rows=list(getattr(section, "structure_diagnostic_rows", []) or [])
        + [f"info|surface_transition_generated|{transition_id}|{transition_mode}"]
        + diagnostics,
    )


def _transition_generated_diagnostics(
    first,
    second,
    *,
    transition: SurfaceTransitionRange,
    surface_kind: str,
    transition_mode: str,
) -> list[str]:
    transition_id = str(getattr(transition, "transition_id", "") or "transition")
    if str(transition_mode or "") == "interpolate_width":
        return []
    diagnostics: list[str] = []
    for role in _transition_surface_roles(surface_kind):
        first_count = _transition_role_count(first, role)
        second_count = _transition_role_count(second, role)
        if first_count == second_count:
            continue
        if first_count <= 0 and second_count <= 0:
            continue
        diagnostics.append(
            "warning|surface_transition_role_skipped|"
            f"{transition_id}|{role} point count mismatch: {first_count} -> {second_count}"
        )
    if str(surface_kind or "") == "daylight_surface":
        for side_label in ("left", "right"):
            first_count = len(_side_slope_source_row_for_interpolation(first, side_label=side_label))
            second_count = len(_side_slope_source_row_for_interpolation(second, side_label=side_label))
            if first_count == second_count or (first_count <= 0 and second_count <= 0):
                continue
            diagnostics.append(
                "warning|surface_transition_role_skipped|"
                f"{transition_id}|{side_label} side-slope point count mismatch: {first_count} -> {second_count}"
            )
    return diagnostics


def _transition_surface_roles(surface_kind: str) -> tuple[str, ...]:
    kind = str(surface_kind or "")
    if kind == "design_surface":
        return ("fg_surface",)
    if kind == "subgrade_surface":
        return ("subgrade_surface",)
    if kind == "drainage_surface":
        return ("ditch_surface",)
    if kind == "daylight_surface":
        return ("side_slope_surface", "bench_surface", "daylight_marker")
    return ("fg_surface", "subgrade_surface", "ditch_surface")


def _transition_role_count(section, role: str) -> int:
    return sum(
        1
        for point in list(getattr(section, "point_rows", []) or [])
        if str(getattr(point, "point_role", "") or "") == str(role or "")
    )


def _transition_generated_frame(frame, *, transition_id: str, transition_mode: str) -> AppliedSectionFrame | None:
    if frame is None:
        return None
    return AppliedSectionFrame(
        station=float(getattr(frame, "station", 0.0) or 0.0),
        x=float(getattr(frame, "x", 0.0) or 0.0),
        y=float(getattr(frame, "y", 0.0) or 0.0),
        z=float(getattr(frame, "z", 0.0) or 0.0),
        tangent_direction_deg=float(getattr(frame, "tangent_direction_deg", 0.0) or 0.0),
        profile_grade=float(getattr(frame, "profile_grade", 0.0) or 0.0),
        alignment_status=str(getattr(frame, "alignment_status", "") or ""),
        profile_status=str(getattr(frame, "profile_status", "") or ""),
        active_alignment_element_id=str(getattr(frame, "active_alignment_element_id", "") or ""),
        active_profile_segment_start_id=str(getattr(frame, "active_profile_segment_start_id", "") or ""),
        active_profile_segment_end_id=str(getattr(frame, "active_profile_segment_end_id", "") or ""),
        active_vertical_curve_id=str(getattr(frame, "active_vertical_curve_id", "") or ""),
        notes=f"surface_transition_generated:{transition_id}:{transition_mode}",
    )


def _is_transition_generated_section(section) -> bool:
    frame = getattr(section, "frame", None)
    return "surface_transition_generated:" in str(getattr(frame, "notes", "") or "")


def supplemental_sampled_sections(
    sections: list[object],
    *,
    max_spacing: float,
    tangent_delta_threshold_deg: float = SUPPLEMENTAL_FRAME_TANGENT_DELTA_THRESHOLD_DEG,
    chord_deviation_threshold: float = SUPPLEMENTAL_FRAME_CHORD_DEVIATION_THRESHOLD,
    frame_resolver: SupplementalFrameResolver | None = None,
) -> list[object]:
    """Return result-only sections augmented with deterministic supplemental samples.

    The returned rows are derived evaluation results. Callers must not persist them as
    user-authored source stations.
    """

    if len(sections) < 2:
        return sections
    spacing = max(float(max_spacing or 0.0), 0.1)
    output: list[object] = []
    for index in range(len(sections) - 1):
        first = sections[index]
        second = sections[index + 1]
        output.append(first)
        ratios = _supplemental_sample_ratios(
            first,
            second,
            max_spacing=spacing,
            tangent_delta_threshold_deg=tangent_delta_threshold_deg,
            chord_deviation_threshold=chord_deviation_threshold,
            frame_resolver=frame_resolver,
        )
        for sequence_index, ratio in enumerate(ratios, start=1):
            output.append(
                _interpolate_applied_section(
                    first,
                    second,
                    ratio,
                    sequence_index=sequence_index,
                    frame_resolver=frame_resolver,
                )
            )
    output.append(sections[-1])
    return output


def supplemental_sampling_summary(
    sections: list[object],
    *,
    max_spacing: float,
    tangent_delta_threshold_deg: float = SUPPLEMENTAL_FRAME_TANGENT_DELTA_THRESHOLD_DEG,
    chord_deviation_threshold: float = SUPPLEMENTAL_FRAME_CHORD_DEVIATION_THRESHOLD,
    frame_resolver: SupplementalFrameResolver | None = None,
) -> dict[str, object]:
    """Return output-only supplemental frame diagnostics for Guided Review."""

    source_sections = list(sections or [])
    sampled_sections = supplemental_sampled_sections(
        source_sections,
        max_spacing=max_spacing,
        tangent_delta_threshold_deg=tangent_delta_threshold_deg,
        chord_deviation_threshold=chord_deviation_threshold,
        frame_resolver=frame_resolver,
    )
    supplemental_sections = [
        section
        for section in sampled_sections
        if "supplemental:" in str(getattr(section, "applied_section_id", "") or "")
    ]
    source_mode_counts: dict[str, int] = {}
    fallback_count = 0
    for section in supplemental_sections:
        notes = str(getattr(getattr(section, "frame", None), "notes", "") or "")
        source_mode = (
            "centerline3d_source_geometry"
            if "source=centerline3d_source_geometry" in notes
            else "centerline3d_result"
            if "source=centerline3d_result" in notes
            else "applied_section_frame"
        )
        source_mode_counts[source_mode] = source_mode_counts.get(source_mode, 0) + 1
        if source_mode == "applied_section_frame":
            fallback_count += 1
    max_tangent_delta = 0.0
    max_chord_deviation = 0.0
    for index in range(len(sampled_sections) - 1):
        first = sampled_sections[index]
        second = sampled_sections[index + 1]
        first_frame = getattr(first, "frame", None)
        second_frame = getattr(second, "frame", None)
        if first_frame is not None and second_frame is not None:
            max_tangent_delta = max(
                max_tangent_delta,
                abs(
                    _angle_delta_degrees(
                        float(getattr(first_frame, "tangent_direction_deg", 0.0) or 0.0),
                        float(getattr(second_frame, "tangent_direction_deg", 0.0) or 0.0),
                    )
                ),
            )
        max_chord_deviation = max(
            max_chord_deviation,
            _source_frame_chord_deviation(first, second, frame_resolver=frame_resolver),
        )
    return {
        "enabled": True,
        "max_spacing": max(float(max_spacing or 0.0), 0.1),
        "tangent_delta_threshold_deg": max(float(tangent_delta_threshold_deg or 0.0), 0.01),
        "chord_deviation_threshold": max(float(chord_deviation_threshold or 0.0), 0.001),
        "source_station_count": len(source_sections),
        "supplemental_frame_count": len(supplemental_sections),
        "total_frame_count": len(sampled_sections),
        "source_mode_counts": source_mode_counts,
        "fallback_count": fallback_count,
        "max_tangent_delta_deg": max_tangent_delta,
        "max_chord_deviation": max_chord_deviation,
        "density_limited": any(
            len(
                _supplemental_sample_ratios(
                    first,
                    second,
                    max_spacing=max_spacing,
                    tangent_delta_threshold_deg=tangent_delta_threshold_deg,
                    chord_deviation_threshold=chord_deviation_threshold,
                    frame_resolver=frame_resolver,
                )
            )
            >= SUPPLEMENTAL_FRAME_MAX_SAMPLES_PER_SPAN
            for first, second in zip(source_sections, source_sections[1:])
        ),
    }


def _supplemental_sample_ratios(
    first,
    second,
    *,
    max_spacing: float,
    tangent_delta_threshold_deg: float = SUPPLEMENTAL_FRAME_TANGENT_DELTA_THRESHOLD_DEG,
    chord_deviation_threshold: float = SUPPLEMENTAL_FRAME_CHORD_DEVIATION_THRESHOLD,
    frame_resolver: SupplementalFrameResolver | None = None,
) -> list[float]:
    spacing = max(float(max_spacing or 0.0), 0.1)
    ratios: set[float] = set()
    if _span_exceeds_supplemental_curve_threshold(
        first,
        second,
        tangent_delta_threshold_deg=tangent_delta_threshold_deg,
        chord_deviation_threshold=chord_deviation_threshold,
        frame_resolver=frame_resolver,
    ):
        span_length = abs(_section_station_delta(first, second))
        if span_length > spacing + 1.0e-6:
            sample_count = min(
                max(0, int(math.ceil(span_length / spacing)) - 1),
                SUPPLEMENTAL_FRAME_MAX_SAMPLES_PER_SPAN,
            )
            for index in range(1, sample_count + 1):
                ratios.add(round(float(index) / float(sample_count + 1), 12))
    stack: list[tuple[float, float]] = [(0.0, 1.0)]
    guard = 0
    while stack and guard < SUPPLEMENTAL_FRAME_MAX_SAMPLES_PER_SPAN:
        guard += 1
        start_ratio, end_ratio = stack.pop()
        if not _span_interval_needs_supplemental_sampling(
            first,
            second,
            start_ratio,
            end_ratio,
            max_spacing=spacing,
            tangent_delta_threshold_deg=tangent_delta_threshold_deg,
            chord_deviation_threshold=chord_deviation_threshold,
            frame_resolver=frame_resolver,
        ):
            continue
        mid_ratio = (float(start_ratio) + float(end_ratio)) * 0.5
        if mid_ratio <= 1.0e-9 or mid_ratio >= 1.0 - 1.0e-9:
            continue
        key = round(mid_ratio, 12)
        if key in ratios:
            continue
        ratios.add(key)
        if len(ratios) >= SUPPLEMENTAL_FRAME_MAX_SAMPLES_PER_SPAN:
            break
        stack.append((mid_ratio, float(end_ratio)))
        stack.append((float(start_ratio), mid_ratio))
    return sorted(ratios)


def _span_exceeds_supplemental_curve_threshold(
    first,
    second,
    *,
    tangent_delta_threshold_deg: float = SUPPLEMENTAL_FRAME_TANGENT_DELTA_THRESHOLD_DEG,
    chord_deviation_threshold: float = SUPPLEMENTAL_FRAME_CHORD_DEVIATION_THRESHOLD,
    frame_resolver: SupplementalFrameResolver | None = None,
) -> bool:
    first_frame = _supplemental_frame_at_ratio(first, second, 0.0, frame_resolver=frame_resolver)
    second_frame = _supplemental_frame_at_ratio(first, second, 1.0, frame_resolver=frame_resolver)
    if first_frame is None or second_frame is None:
        return False
    tangent_delta = abs(
        _angle_delta_degrees(
            float(getattr(first_frame, "tangent_direction_deg", 0.0) or 0.0),
            float(getattr(second_frame, "tangent_direction_deg", 0.0) or 0.0),
        )
    )
    chord_deviation = _source_frame_interval_chord_deviation(
        first,
        second,
        0.0,
        1.0,
        start_frame=first_frame,
        end_frame=second_frame,
        frame_resolver=frame_resolver,
    )
    return _supplemental_interval_exceeds_curve_threshold(
        tangent_delta,
        chord_deviation,
        tangent_delta_threshold_deg=tangent_delta_threshold_deg,
        chord_deviation_threshold=chord_deviation_threshold,
    )


def _span_interval_needs_supplemental_sampling(
    first,
    second,
    start_ratio: float,
    end_ratio: float,
    *,
    max_spacing: float,
    tangent_delta_threshold_deg: float = SUPPLEMENTAL_FRAME_TANGENT_DELTA_THRESHOLD_DEG,
    chord_deviation_threshold: float = SUPPLEMENTAL_FRAME_CHORD_DEVIATION_THRESHOLD,
    frame_resolver: SupplementalFrameResolver | None = None,
) -> bool:
    start_ratio = min(max(float(start_ratio), 0.0), 1.0)
    end_ratio = min(max(float(end_ratio), 0.0), 1.0)
    if end_ratio - start_ratio <= 1.0e-9:
        return False
    first_station = _section_station(first)
    second_station = _section_station(second)
    start_station = _lerp(first_station, second_station, start_ratio)
    end_station = _lerp(first_station, second_station, end_ratio)
    start_frame = _supplemental_frame_at_ratio(first, second, start_ratio, frame_resolver=frame_resolver)
    end_frame = _supplemental_frame_at_ratio(first, second, end_ratio, frame_resolver=frame_resolver)
    if start_frame is None or end_frame is None:
        return False
    tangent_delta = abs(
        _angle_delta_degrees(
            float(getattr(start_frame, "tangent_direction_deg", 0.0) or 0.0),
            float(getattr(end_frame, "tangent_direction_deg", 0.0) or 0.0),
        )
    )
    chord_deviation = _source_frame_interval_chord_deviation(
        first,
        second,
        start_ratio,
        end_ratio,
        start_frame=start_frame,
        end_frame=end_frame,
        frame_resolver=frame_resolver,
    )
    if (
        abs(end_station - start_station) > float(max_spacing) + 1.0e-6
        and _supplemental_interval_exceeds_curve_threshold(
            tangent_delta,
            chord_deviation,
            tangent_delta_threshold_deg=tangent_delta_threshold_deg,
            chord_deviation_threshold=chord_deviation_threshold,
        )
    ):
        return True
    if tangent_delta > max(float(tangent_delta_threshold_deg or 0.0), 0.01):
        return True
    if chord_deviation > max(float(chord_deviation_threshold or 0.0), 0.001):
        return True
    return False


def _supplemental_interval_exceeds_curve_threshold(
    tangent_delta: float,
    chord_deviation: float,
    *,
    tangent_delta_threshold_deg: float = SUPPLEMENTAL_FRAME_TANGENT_DELTA_THRESHOLD_DEG,
    chord_deviation_threshold: float = SUPPLEMENTAL_FRAME_CHORD_DEVIATION_THRESHOLD,
) -> bool:
    return (
        abs(float(tangent_delta or 0.0)) > max(float(tangent_delta_threshold_deg or 0.0), 0.01)
        or abs(float(chord_deviation or 0.0)) > max(float(chord_deviation_threshold or 0.0), 0.001)
    )


def _section_station_delta(first, second) -> float:
    return abs(_section_station(second) - _section_station(first))


def _section_station(section) -> float:
    frame = getattr(section, "frame", None)
    try:
        return float(getattr(frame, "station", getattr(section, "station", 0.0)) or 0.0)
    except Exception:
        try:
            return float(getattr(section, "station", 0.0) or 0.0)
        except Exception:
            return 0.0


def _source_frame_chord_deviation(first, second, *, frame_resolver: SupplementalFrameResolver | None = None) -> float:
    if frame_resolver is None:
        return 0.0
    first_frame = getattr(first, "frame", None)
    second_frame = getattr(second, "frame", None)
    if first_frame is None or second_frame is None:
        return 0.0
    station = _lerp(getattr(first_frame, "station", getattr(first, "station", 0.0)), getattr(second_frame, "station", getattr(second, "station", 0.0)), 0.5)
    source_frame = _resolve_supplemental_frame(frame_resolver, station, first, second, 0.5)
    if source_frame is None:
        return 0.0
    chord_x = _lerp(getattr(first_frame, "x", 0.0), getattr(second_frame, "x", 0.0), 0.5)
    chord_y = _lerp(getattr(first_frame, "y", 0.0), getattr(second_frame, "y", 0.0), 0.5)
    chord_z = _lerp(getattr(first_frame, "z", 0.0), getattr(second_frame, "z", 0.0), 0.5)
    return math.sqrt(
        (float(getattr(source_frame, "x", 0.0) or 0.0) - chord_x) ** 2
        + (float(getattr(source_frame, "y", 0.0) or 0.0) - chord_y) ** 2
        + (float(getattr(source_frame, "z", 0.0) or 0.0) - chord_z) ** 2
    )


def _source_frame_interval_chord_deviation(
    first,
    second,
    start_ratio: float,
    end_ratio: float,
    *,
    start_frame,
    end_frame,
    frame_resolver: SupplementalFrameResolver | None = None,
) -> float:
    if frame_resolver is None:
        return 0.0
    mid_ratio = (float(start_ratio) + float(end_ratio)) * 0.5
    mid_frame = _supplemental_frame_at_ratio(first, second, mid_ratio, frame_resolver=frame_resolver)
    if mid_frame is None:
        return 0.0
    chord_x = _lerp(getattr(start_frame, "x", 0.0), getattr(end_frame, "x", 0.0), 0.5)
    chord_y = _lerp(getattr(start_frame, "y", 0.0), getattr(end_frame, "y", 0.0), 0.5)
    chord_z = _lerp(getattr(start_frame, "z", 0.0), getattr(end_frame, "z", 0.0), 0.5)
    return math.sqrt(
        (float(getattr(mid_frame, "x", 0.0) or 0.0) - chord_x) ** 2
        + (float(getattr(mid_frame, "y", 0.0) or 0.0) - chord_y) ** 2
        + (float(getattr(mid_frame, "z", 0.0) or 0.0) - chord_z) ** 2
    )


def _supplemental_frame_at_ratio(
    first,
    second,
    ratio: float,
    *,
    frame_resolver: SupplementalFrameResolver | None = None,
) -> AppliedSectionFrame | None:
    t = min(max(float(ratio), 0.0), 1.0)
    first_frame = getattr(first, "frame", None)
    second_frame = getattr(second, "frame", None)
    if first_frame is None or second_frame is None:
        return None
    station = _lerp(getattr(first_frame, "station", getattr(first, "station", 0.0)), getattr(second_frame, "station", getattr(second, "station", 0.0)), t)
    resolved = _resolve_supplemental_frame(frame_resolver, station, first, second, t)
    if resolved is not None:
        return resolved
    return _interpolate_applied_section_frame(first_frame, second_frame, t)


def _interpolate_applied_section(
    first,
    second,
    ratio: float,
    *,
    sequence_index: int,
    frame_resolver: SupplementalFrameResolver | None = None,
) -> AppliedSection:
    t = min(max(float(ratio), 0.0), 1.0)
    first_frame = getattr(first, "frame", None)
    second_frame = getattr(second, "frame", None)
    station = _lerp(getattr(first_frame, "station", getattr(first, "station", 0.0)), getattr(second_frame, "station", getattr(second, "station", 0.0)), t)
    frame = _resolve_supplemental_frame(frame_resolver, station, first, second, t)
    if frame is None:
        frame = _interpolate_applied_section_frame(first_frame, second_frame, t)
    first_id = str(getattr(first, "applied_section_id", "") or "section")
    second_id = str(getattr(second, "applied_section_id", "") or "section")
    subassembly_point_rows, subassembly_link_rows, subassembly_shape_rows = _interpolate_subassembly_result_rows(
        first,
        second,
        t,
        frame=frame,
    )
    return AppliedSection(
        schema_version=int(getattr(first, "schema_version", getattr(second, "schema_version", 1)) or 1),
        project_id=str(getattr(first, "project_id", getattr(second, "project_id", "")) or ""),
        applied_section_id=f"{first_id}->{second_id}:supplemental:{sequence_index}",
        corridor_id=str(getattr(first, "corridor_id", getattr(second, "corridor_id", "")) or ""),
        alignment_id=str(getattr(first, "alignment_id", getattr(second, "alignment_id", "")) or ""),
        profile_id=str(getattr(first, "profile_id", getattr(second, "profile_id", "")) or ""),
        assembly_id=str(getattr(first, "assembly_id", getattr(second, "assembly_id", "")) or ""),
        station=float(getattr(frame, "station", 0.0) or 0.0),
        template_id=str(getattr(first, "template_id", getattr(second, "template_id", "")) or ""),
        region_id=str(getattr(first, "region_id", getattr(second, "region_id", "")) or ""),
        frame=frame,
        surface_left_width=_lerp(getattr(first, "surface_left_width", 0.0), getattr(second, "surface_left_width", 0.0), t),
        surface_right_width=_lerp(getattr(first, "surface_right_width", 0.0), getattr(second, "surface_right_width", 0.0), t),
        subgrade_depth=_lerp(getattr(first, "subgrade_depth", 0.0), getattr(second, "subgrade_depth", 0.0), t),
        daylight_left_width=_lerp(getattr(first, "daylight_left_width", 0.0), getattr(second, "daylight_left_width", 0.0), t),
        daylight_right_width=_lerp(getattr(first, "daylight_right_width", 0.0), getattr(second, "daylight_right_width", 0.0), t),
        daylight_left_slope=_lerp(getattr(first, "daylight_left_slope", 0.0), getattr(second, "daylight_left_slope", 0.0), t),
        daylight_right_slope=_lerp(getattr(first, "daylight_right_slope", 0.0), getattr(second, "daylight_right_slope", 0.0), t),
        point_rows=_interpolate_applied_section_points(first, second, t, frame=frame),
        subassembly_rows=list(getattr(first, "subassembly_rows", []) or []),
        subassembly_point_rows=subassembly_point_rows,
        subassembly_link_rows=subassembly_link_rows,
        subassembly_shape_rows=subassembly_shape_rows,
        quantity_rows=[],
        active_structure_ids=list(getattr(first, "active_structure_ids", []) or []),
        structure_diagnostic_rows=list(getattr(first, "structure_diagnostic_rows", []) or []),
    )


def _interpolate_subassembly_result_rows(first, second, ratio: float, *, frame=None):
    point_rows, point_ref_map = _interpolate_subassembly_point_rows(first, second, ratio, frame=frame)
    if not point_rows:
        return [], [], []
    link_rows = _interpolate_subassembly_link_rows(first, second, ratio, point_ref_map=point_ref_map)
    shape_rows = _interpolate_subassembly_shape_rows(first, second, ratio, point_ref_map=point_ref_map)
    return point_rows, link_rows, shape_rows


def _interpolate_subassembly_point_rows(first, second, ratio: float, *, frame=None) -> tuple[list[AppliedSectionSubassemblyPoint], dict[str, str]]:
    first_points = sorted(
        list(getattr(first, "subassembly_point_rows", []) or []),
        key=_subassembly_point_interpolation_key,
    )
    second_points = sorted(
        list(getattr(second, "subassembly_point_rows", []) or []),
        key=_subassembly_point_interpolation_key,
    )
    if not first_points or len(first_points) != len(second_points):
        return [], {}
    t = min(max(float(ratio), 0.0), 1.0)
    output: list[AppliedSectionSubassemblyPoint] = []
    point_ref_map: dict[str, str] = {}
    for index, first_point in enumerate(first_points):
        second_point = second_points[index]
        if _subassembly_point_interpolation_key(first_point)[:3] != _subassembly_point_interpolation_key(second_point)[:3]:
            return [], {}
        offset = _lerp(getattr(first_point, "lateral_offset", 0.0), getattr(second_point, "lateral_offset", 0.0), t)
        z = _interpolated_point_z_from_frame(first, second, first_point, second_point, t, frame=frame)
        x, y, z = _interpolated_point_xyz_from_frame(frame, offset=offset, z=z, first_point=first_point, second_point=second_point, ratio=t)
        point_id = f"supplemental:subassembly:{index + 1}:{getattr(first_point, 'point_id', '')}->{getattr(second_point, 'point_id', '')}@{t:.6g}"
        output.append(
            AppliedSectionSubassemblyPoint(
                point_id=point_id,
                subassembly_ref=str(getattr(first_point, "subassembly_ref", "") or getattr(second_point, "subassembly_ref", "") or ""),
                point_code=str(getattr(first_point, "point_code", "") or getattr(second_point, "point_code", "") or ""),
                x=x,
                y=y,
                z=z,
                lateral_offset=offset,
                side=_interpolated_point_context(first_point, second_point, "side"),
                target_ref=_interpolated_point_context(first_point, second_point, "target_ref"),
                diagnostics=list(getattr(first_point, "diagnostics", []) or []) + list(getattr(second_point, "diagnostics", []) or []),
            )
        )
        for source_id in (
            str(getattr(first_point, "point_id", "") or "").strip(),
            str(getattr(second_point, "point_id", "") or "").strip(),
        ):
            if source_id:
                point_ref_map[source_id] = point_id
    return output, point_ref_map


def _subassembly_point_interpolation_key(point) -> tuple[str, str, str, float, str]:
    return (
        str(getattr(point, "subassembly_ref", "") or "").strip(),
        str(getattr(point, "point_code", "") or "").strip(),
        str(getattr(point, "side", "") or "").strip(),
        round(float(getattr(point, "lateral_offset", 0.0) or 0.0), 6),
        str(getattr(point, "point_id", "") or "").strip(),
    )


def _interpolate_subassembly_link_rows(first, second, ratio: float, *, point_ref_map: dict[str, str]) -> list[AppliedSectionSubassemblyLink]:
    first_links = sorted(list(getattr(first, "subassembly_link_rows", []) or []), key=_subassembly_link_interpolation_key)
    second_links = sorted(list(getattr(second, "subassembly_link_rows", []) or []), key=_subassembly_link_interpolation_key)
    if not first_links or len(first_links) != len(second_links):
        return []
    t = min(max(float(ratio), 0.0), 1.0)
    output: list[AppliedSectionSubassemblyLink] = []
    for index, first_link in enumerate(first_links):
        second_link = second_links[index]
        if _subassembly_link_interpolation_key(first_link)[:3] != _subassembly_link_interpolation_key(second_link)[:3]:
            return []
        start_ref = point_ref_map.get(str(getattr(first_link, "start_point_ref", "") or "").strip()) or point_ref_map.get(str(getattr(second_link, "start_point_ref", "") or "").strip())
        end_ref = point_ref_map.get(str(getattr(first_link, "end_point_ref", "") or "").strip()) or point_ref_map.get(str(getattr(second_link, "end_point_ref", "") or "").strip())
        if not start_ref or not end_ref:
            continue
        output.append(
            AppliedSectionSubassemblyLink(
                link_id=f"supplemental:subassembly-link:{index + 1}:{getattr(first_link, 'link_id', '')}->{getattr(second_link, 'link_id', '')}@{t:.6g}",
                subassembly_ref=str(getattr(first_link, "subassembly_ref", "") or getattr(second_link, "subassembly_ref", "") or ""),
                start_point_ref=start_ref,
                end_point_ref=end_ref,
                link_code=str(getattr(first_link, "link_code", "") or getattr(second_link, "link_code", "") or ""),
                surface_role=str(getattr(first_link, "surface_role", "") or getattr(second_link, "surface_role", "") or ""),
                material=str(getattr(first_link, "material", "") or getattr(second_link, "material", "") or ""),
                diagnostics=list(getattr(first_link, "diagnostics", []) or []) + list(getattr(second_link, "diagnostics", []) or []),
            )
        )
    return output


def _subassembly_link_interpolation_key(link) -> tuple[str, str, str, str]:
    return (
        str(getattr(link, "subassembly_ref", "") or "").strip(),
        str(getattr(link, "link_code", "") or "").strip(),
        str(getattr(link, "surface_role", "") or "").strip(),
        str(getattr(link, "link_id", "") or "").strip(),
    )


def _interpolate_subassembly_shape_rows(first, second, ratio: float, *, point_ref_map: dict[str, str]) -> list[AppliedSectionSubassemblyShape]:
    first_shapes = sorted(list(getattr(first, "subassembly_shape_rows", []) or []), key=_subassembly_shape_interpolation_key)
    second_shapes = sorted(list(getattr(second, "subassembly_shape_rows", []) or []), key=_subassembly_shape_interpolation_key)
    if not first_shapes or len(first_shapes) != len(second_shapes):
        return []
    t = min(max(float(ratio), 0.0), 1.0)
    output: list[AppliedSectionSubassemblyShape] = []
    for index, first_shape in enumerate(first_shapes):
        second_shape = second_shapes[index]
        if _subassembly_shape_interpolation_key(first_shape)[:3] != _subassembly_shape_interpolation_key(second_shape)[:3]:
            return []
        point_refs: list[str] = []
        for first_ref, second_ref in zip(list(getattr(first_shape, "point_refs", []) or []), list(getattr(second_shape, "point_refs", []) or [])):
            mapped = point_ref_map.get(str(first_ref or "").strip()) or point_ref_map.get(str(second_ref or "").strip())
            if mapped:
                point_refs.append(mapped)
        if not point_refs:
            continue
        output.append(
            AppliedSectionSubassemblyShape(
                shape_id=f"supplemental:subassembly-shape:{index + 1}:{getattr(first_shape, 'shape_id', '')}->{getattr(second_shape, 'shape_id', '')}@{t:.6g}",
                subassembly_ref=str(getattr(first_shape, "subassembly_ref", "") or getattr(second_shape, "subassembly_ref", "") or ""),
                point_refs=point_refs,
                shape_code=str(getattr(first_shape, "shape_code", "") or getattr(second_shape, "shape_code", "") or ""),
                material=str(getattr(first_shape, "material", "") or getattr(second_shape, "material", "") or ""),
                thickness=_lerp(getattr(first_shape, "thickness", 0.0), getattr(second_shape, "thickness", 0.0), t),
                solid_family=str(getattr(first_shape, "solid_family", "") or getattr(second_shape, "solid_family", "") or ""),
                diagnostics=list(getattr(first_shape, "diagnostics", []) or []) + list(getattr(second_shape, "diagnostics", []) or []),
            )
        )
    return output


def _subassembly_shape_interpolation_key(shape) -> tuple[str, str, str, str]:
    return (
        str(getattr(shape, "subassembly_ref", "") or "").strip(),
        str(getattr(shape, "shape_code", "") or "").strip(),
        str(getattr(shape, "solid_family", "") or "").strip(),
        str(getattr(shape, "shape_id", "") or "").strip(),
    )


def _resolve_supplemental_frame(
    frame_resolver: SupplementalFrameResolver | None,
    station: float,
    first,
    second,
    ratio: float,
) -> AppliedSectionFrame | None:
    if frame_resolver is None:
        return None
    try:
        frame = frame_resolver(float(station), first, second, float(ratio))
    except Exception:
        return None
    if frame is None:
        return None
    notes = str(getattr(frame, "notes", "") or "").strip()
    if "supplemental_sampling" not in notes:
        notes = f"{notes};supplemental_sampling_source_resolved" if notes else "supplemental_sampling_source_resolved"
    try:
        return replace(frame, station=float(station), notes=notes)
    except Exception:
        return AppliedSectionFrame(
            station=float(station),
            x=float(getattr(frame, "x", 0.0) or 0.0),
            y=float(getattr(frame, "y", 0.0) or 0.0),
            z=float(getattr(frame, "z", 0.0) or 0.0),
            tangent_direction_deg=float(getattr(frame, "tangent_direction_deg", 0.0) or 0.0),
            profile_grade=float(getattr(frame, "profile_grade", 0.0) or 0.0),
            alignment_status=str(getattr(frame, "alignment_status", "") or ""),
            profile_status=str(getattr(frame, "profile_status", "") or ""),
            active_alignment_element_id=str(getattr(frame, "active_alignment_element_id", "") or ""),
            active_profile_segment_start_id=str(getattr(frame, "active_profile_segment_start_id", "") or ""),
            active_profile_segment_end_id=str(getattr(frame, "active_profile_segment_end_id", "") or ""),
            active_vertical_curve_id=str(getattr(frame, "active_vertical_curve_id", "") or ""),
            notes=notes,
        )


def _interpolate_applied_section_frame(first, second, ratio: float) -> AppliedSectionFrame:
    t = min(max(float(ratio), 0.0), 1.0)
    return AppliedSectionFrame(
        station=_lerp(getattr(first, "station", 0.0), getattr(second, "station", 0.0), t),
        x=_lerp(getattr(first, "x", 0.0), getattr(second, "x", 0.0), t),
        y=_lerp(getattr(first, "y", 0.0), getattr(second, "y", 0.0), t),
        z=_lerp(getattr(first, "z", 0.0), getattr(second, "z", 0.0), t),
        tangent_direction_deg=_interpolate_angle_degrees(
            float(getattr(first, "tangent_direction_deg", 0.0) or 0.0),
            float(getattr(second, "tangent_direction_deg", 0.0) or 0.0),
            t,
        ),
        profile_grade=_lerp(getattr(first, "profile_grade", 0.0), getattr(second, "profile_grade", 0.0), t),
        alignment_status=str(getattr(first, "alignment_status", "") or getattr(second, "alignment_status", "") or ""),
        profile_status=str(getattr(first, "profile_status", "") or getattr(second, "profile_status", "") or ""),
        active_alignment_element_id=str(getattr(first, "active_alignment_element_id", "") or ""),
        active_profile_segment_start_id=str(getattr(first, "active_profile_segment_start_id", "") or ""),
        active_profile_segment_end_id=str(getattr(second, "active_profile_segment_end_id", "") or ""),
        active_vertical_curve_id=str(getattr(first, "active_vertical_curve_id", "") or getattr(second, "active_vertical_curve_id", "") or ""),
        notes="supplemental_sampling",
    )


def _interpolate_applied_section_points(first, second, ratio: float, *, frame=None) -> list[AppliedSectionPoint]:
    first_points = list(getattr(first, "point_rows", []) or [])
    second_points = list(getattr(second, "point_rows", []) or [])
    t = min(max(float(ratio), 0.0), 1.0)
    if len(first_points) != len(second_points):
        return _interpolate_stable_applied_section_points(first, second, t, frame=frame)
    output: list[AppliedSectionPoint] = []
    for index, first_point in enumerate(first_points):
        second_point = second_points[index]
        first_role = str(getattr(first_point, "point_role", "") or "")
        second_role = str(getattr(second_point, "point_role", "") or "")
        if first_role != second_role:
            return _interpolate_stable_applied_section_points(first, second, t, frame=frame)
        offset = _lerp(getattr(first_point, "lateral_offset", 0.0), getattr(second_point, "lateral_offset", 0.0), t)
        z = _interpolated_point_z_from_frame(first, second, first_point, second_point, t, frame=frame)
        x, y, z = _interpolated_point_xyz_from_frame(frame, offset=offset, z=z, first_point=first_point, second_point=second_point, ratio=t)
        output.append(
            AppliedSectionPoint(
                point_id=f"{getattr(first_point, 'point_id', '')}->{getattr(second_point, 'point_id', '')}@{t:.6g}",
                x=x,
                y=y,
                z=z,
                point_role=first_role,
                lateral_offset=offset,
                subassembly_ref=_interpolated_subassembly_ref(first_point, second_point),
                side=_interpolated_point_context(first_point, second_point, "side"),
                drainage_ref=_interpolated_point_context(first_point, second_point, "drainage_ref"),
            )
        )
    return output


def _interpolate_stable_applied_section_points(first, second, ratio: float, *, frame=None) -> list[AppliedSectionPoint]:
    output: list[AppliedSectionPoint] = []
    t = min(max(float(ratio), 0.0), 1.0)
    for role in ("fg_surface", "subgrade_surface", "ditch_surface"):
        output.extend(_interpolate_matching_role_points(first, second, role=role, ratio=t, frame=frame))
    output.extend(_interpolate_side_slope_applied_section_points(first, second, t, frame=frame))
    return output


def _interpolate_matching_role_points(first, second, *, role: str, ratio: float, frame=None) -> list[AppliedSectionPoint]:
    first_rows = _role_points_for_interpolation(first, role=role)
    second_rows = _role_points_for_interpolation(second, role=role)
    if not first_rows or not second_rows or len(first_rows) != len(second_rows):
        return []
    t = min(max(float(ratio), 0.0), 1.0)
    output: list[AppliedSectionPoint] = []
    for index, first_point in enumerate(first_rows):
        second_point = second_rows[index]
        offset = _lerp(getattr(first_point, "lateral_offset", 0.0), getattr(second_point, "lateral_offset", 0.0), t)
        z = _interpolated_point_z_from_frame(first, second, first_point, second_point, t, frame=frame)
        x, y, z = _interpolated_point_xyz_from_frame(frame, offset=offset, z=z, first_point=first_point, second_point=second_point, ratio=t)
        output.append(
            AppliedSectionPoint(
                point_id=f"supplemental:{role}:{index}:{getattr(first_point, 'point_id', '')}->{getattr(second_point, 'point_id', '')}@{t:.6g}",
                x=x,
                y=y,
                z=z,
                point_role=role,
                lateral_offset=offset,
                subassembly_ref=_interpolated_subassembly_ref(first_point, second_point),
                side=_interpolated_point_context(first_point, second_point, "side"),
                drainage_ref=_interpolated_point_context(first_point, second_point, "drainage_ref"),
            )
        )
    return output


def _interpolated_point_context(first_point, second_point, attr: str) -> str:
    first_value = str(getattr(first_point, attr, "") or "").strip()
    second_value = str(getattr(second_point, attr, "") or "").strip()
    if first_value == second_value:
        return first_value
    if first_value and not second_value:
        return first_value
    if second_value and not first_value:
        return second_value
    return ""


def _role_points_for_interpolation(section, *, role: str) -> list[object]:
    rows = [
        point
        for point in list(getattr(section, "point_rows", []) or [])
        if str(getattr(point, "point_role", "") or "") == role
    ]
    rows.sort(key=lambda point: float(getattr(point, "lateral_offset", 0.0) or 0.0))
    return rows


def _interpolate_side_slope_applied_section_points(first, second, ratio: float, *, frame=None) -> list[AppliedSectionPoint]:
    output: list[AppliedSectionPoint] = []
    t = min(max(float(ratio), 0.0), 1.0)
    for side_label in ("left", "right"):
        first_row = _side_slope_source_row_for_interpolation(first, side_label=side_label)
        second_row = _side_slope_source_row_for_interpolation(second, side_label=side_label)
        if not first_row or not second_row:
            continue
        if len(first_row) == 1 and len(second_row) == 1:
            harmonized_first, harmonized_second = first_row, second_row
        else:
            harmonized_first, harmonized_second = _harmonized_side_slope_pair_rows(first_row, second_row)
        point_count = min(len(harmonized_first), len(harmonized_second))
        for index in range(point_count):
            first_point = harmonized_first[index]
            second_point = harmonized_second[index]
            role = _interpolated_applied_side_slope_role(first_point, second_point)
            offset = _lerp(first_point.lateral_offset, second_point.lateral_offset, t)
            z = _interpolated_point_z_from_frame(first, second, first_point, second_point, t, frame=frame)
            x, y, z = _interpolated_point_xyz_from_frame(frame, offset=offset, z=z, first_point=first_point, second_point=second_point, ratio=t)
            output.append(
                AppliedSectionPoint(
                    point_id=f"supplemental:{side_label}:{index}:{first_point.point_id}->{second_point.point_id}@{t:.6g}",
                    x=x,
                    y=y,
                    z=z,
                    point_role=role,
                    lateral_offset=offset,
                    subassembly_ref=_interpolated_subassembly_ref(first_point, second_point),
                )
            )
    return output


def _side_slope_source_row_for_interpolation(section, *, side_label: str) -> list[_SectionPointLite]:
    rows: list[_SectionPointLite] = []
    side = str(side_label or "").strip().lower()
    for point in _section_points_for_slope_face_role(section):
        role = str(getattr(point, "point_role", "") or "")
        if role not in {"side_slope_surface", "bench_surface", "daylight_marker"}:
            continue
        point_id = str(getattr(point, "point_id", "") or "").lower()
        offset = float(getattr(point, "lateral_offset", 0.0) or 0.0)
        id_matches_side = f":{side}" in point_id or point_id.startswith(f"{side}:") or point_id.endswith(f":{side}")
        offset_matches_side = (side == "left" and offset >= -1.0e-9) or (side == "right" and offset <= 1.0e-9)
        if not id_matches_side and not offset_matches_side:
            continue
        rows.append(
            _SectionPointLite(
                point_id=str(getattr(point, "point_id", "") or role),
                x=float(getattr(point, "x", 0.0) or 0.0),
                y=float(getattr(point, "y", 0.0) or 0.0),
                z=float(getattr(point, "z", 0.0) or 0.0),
                lateral_offset=offset,
                point_role=role,
                compatibility_ref=_point_compatibility_ref(point),
                subassembly_ref=_point_subassembly_ref(point),
            )
        )
    if side == "left":
        rows.sort(key=lambda point: float(point.lateral_offset))
    else:
        rows.sort(key=lambda point: -float(point.lateral_offset))
    return _unique_side_slope_points(rows)


def _interpolated_point_z_from_frame(first, second, first_point, second_point, ratio: float, *, frame=None) -> float:
    first_frame = getattr(first, "frame", None)
    second_frame = getattr(second, "frame", None)
    if frame is None or first_frame is None or second_frame is None:
        return _lerp(getattr(first_point, "z", 0.0), getattr(second_point, "z", 0.0), ratio)
    first_dz = float(getattr(first_point, "z", 0.0) or 0.0) - float(getattr(first_frame, "z", 0.0) or 0.0)
    second_dz = float(getattr(second_point, "z", 0.0) or 0.0) - float(getattr(second_frame, "z", 0.0) or 0.0)
    return float(getattr(frame, "z", 0.0) or 0.0) + _lerp(first_dz, second_dz, ratio)


def _interpolated_point_xyz_from_frame(frame, *, offset: float, z: float, first_point, second_point, ratio: float) -> tuple[float, float, float]:
    if frame is None:
        return (
            _lerp(getattr(first_point, "x", 0.0), getattr(second_point, "x", 0.0), ratio),
            _lerp(getattr(first_point, "y", 0.0), getattr(second_point, "y", 0.0), ratio),
            float(z),
        )
    return _xy_at_offset(frame, offset, z)


def _interpolated_applied_side_slope_role(first: _SectionPointLite, second: _SectionPointLite) -> str:
    first_role = str(getattr(first, "point_role", "") or "")
    second_role = str(getattr(second, "point_role", "") or "")
    if first_role == second_role:
        return first_role
    if "daylight_marker" in {first_role, second_role}:
        return "daylight_marker"
    if "bench_surface" in {first_role, second_role}:
        return "bench_surface"
    return "side_slope_surface"


def _lerp(first, second, ratio: float) -> float:
    return float(first or 0.0) + (float(second or 0.0) - float(first or 0.0)) * float(ratio)


def _interpolate_angle_degrees(first: float, second: float, ratio: float) -> float:
    delta = (float(second) - float(first) + 180.0) % 360.0 - 180.0
    return float(first) + delta * float(ratio)


def _angle_delta_degrees(first: float, second: float) -> float:
    return (float(second) - float(first) + 180.0) % 360.0 - 180.0


def _section_rows(applied_section_set: AppliedSectionSet) -> list[object]:
    sections = list(getattr(applied_section_set, "sections", []) or [])
    section_by_id = {str(getattr(section, "applied_section_id", "") or ""): section for section in sections}
    output = []
    for row in list(getattr(applied_section_set, "station_rows", []) or []):
        section = section_by_id.get(str(getattr(row, "applied_section_id", "") or ""))
        if section is not None and getattr(section, "frame", None) is not None:
            output.append(section)
    return output


def _alignment_section_groups(sections: list[object]) -> list[list[object]]:
    groups: list[list[object]] = []
    group_by_alignment: dict[str, list[object]] = {}
    for section in list(sections or []):
        alignment_id = str(getattr(section, "alignment_id", "") or "").strip()
        if not alignment_id:
            alignment_id = "__unassigned__"
        if alignment_id not in group_by_alignment:
            group_by_alignment[alignment_id] = []
            groups.append(group_by_alignment[alignment_id])
        group_by_alignment[alignment_id].append(section)
    return [group for group in groups if group]


def _alignment_group_footprint_runs(source_groups: list[list[object]]) -> list[list[tuple[float, float, float]]]:
    runs: list[list[tuple[float, float, float]]] = []
    for group_sections in list(source_groups or []):
        rows: list[tuple[float, float, float]] = []
        for section in list(group_sections or []):
            frame = getattr(section, "frame", None)
            if frame is None:
                continue
            left_width = max(float(getattr(section, "surface_left_width", 0.0) or 0.0), 0.0)
            right_width = max(float(getattr(section, "surface_right_width", 0.0) or 0.0), 0.0)
            rows.append(
                (
                    float(getattr(frame, "x", 0.0) or 0.0),
                    float(getattr(frame, "y", 0.0) or 0.0),
                    max(left_width, right_width, 0.1) + 0.25,
                )
            )
        runs.append(rows)
    return runs


def _filter_daylight_triangles_inside_other_alignment_footprints(
    vertices: list[TINVertex],
    triangles: list[TINTriangle],
    *,
    other_runs: list[list[tuple[float, float, float]]],
) -> tuple[list[TINTriangle], int]:
    if not other_runs:
        return list(triangles or []), 0
    vertex_by_id = {str(getattr(vertex, "vertex_id", "") or ""): vertex for vertex in list(vertices or [])}
    output: list[TINTriangle] = []
    removed_count = 0
    for triangle in list(triangles or []):
        tri_vertices = [
            vertex_by_id.get(str(getattr(triangle, "v1", "") or "")),
            vertex_by_id.get(str(getattr(triangle, "v2", "") or "")),
            vertex_by_id.get(str(getattr(triangle, "v3", "") or "")),
        ]
        if any(vertex is None for vertex in tri_vertices):
            output.append(triangle)
            continue
        cx = sum(float(getattr(vertex, "x", 0.0) or 0.0) for vertex in tri_vertices if vertex is not None) / 3.0
        cy = sum(float(getattr(vertex, "y", 0.0) or 0.0) for vertex in tri_vertices if vertex is not None) / 3.0
        if _point_inside_any_alignment_footprint(cx, cy, other_runs):
            removed_count += 1
            continue
        output.append(triangle)
    return output, removed_count


def _point_inside_any_alignment_footprint(x: float, y: float, runs: list[list[tuple[float, float, float]]]) -> bool:
    for run in list(runs or []):
        for index in range(max(0, len(run) - 1)):
            x1, y1, w1 = run[index]
            x2, y2, w2 = run[index + 1]
            distance, ratio = _point_segment_distance_with_ratio(float(x), float(y), x1, y1, x2, y2)
            if ratio < -1.0e-9 or ratio > 1.0 + 1.0e-9:
                continue
            half_width = _lerp(w1, w2, min(max(ratio, 0.0), 1.0))
            if distance <= half_width:
                return True
    return False


def _point_segment_distance_with_ratio(
    px: float,
    py: float,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
) -> tuple[float, float]:
    dx = float(x2) - float(x1)
    dy = float(y2) - float(y1)
    length_sq = dx * dx + dy * dy
    if length_sq <= 1.0e-18:
        return math.hypot(float(px) - float(x1), float(py) - float(y1)), 0.0
    ratio = ((float(px) - float(x1)) * dx + (float(py) - float(y1)) * dy) / length_sq
    clamped = min(max(ratio, 0.0), 1.0)
    closest_x = float(x1) + dx * clamped
    closest_y = float(y1) + dy * clamped
    return math.hypot(float(px) - closest_x, float(py) - closest_y), ratio


def _applied_section_set_for_sections(applied_section_set: AppliedSectionSet, sections: list[object]) -> AppliedSectionSet:
    section_rows = list(sections or [])
    station_rows = [
        AppliedSectionStationRow(
            station_row_id=f"{getattr(section, 'applied_section_id', f'section:{index + 1}')}:station",
            station=_section_station(section),
            applied_section_id=str(getattr(section, "applied_section_id", "") or f"section:{index + 1}"),
            kind="regular_sample",
        )
        for index, section in enumerate(section_rows)
    ]
    alignment_ids = [str(getattr(section, "alignment_id", "") or "") for section in section_rows if str(getattr(section, "alignment_id", "") or "")]
    alignment_id = alignment_ids[0] if alignment_ids else str(getattr(applied_section_set, "alignment_id", "") or "")
    return AppliedSectionSet(
        schema_version=int(getattr(applied_section_set, "schema_version", 1) or 1),
        project_id=str(getattr(applied_section_set, "project_id", "") or ""),
        applied_section_set_id=str(getattr(applied_section_set, "applied_section_set_id", "") or ""),
        corridor_id=str(getattr(applied_section_set, "corridor_id", "") or ""),
        alignment_id=alignment_id,
        label=str(getattr(applied_section_set, "label", "") or ""),
        station_rows=station_rows,
        sections=section_rows,
        source_refs=list(getattr(applied_section_set, "source_refs", []) or []),
    )


def _prefixed_tin_vertices(vertices: list[TINVertex], prefix: str) -> list[TINVertex]:
    return [
        replace(vertex, vertex_id=f"{prefix}{str(getattr(vertex, 'vertex_id', '') or '')}")
        for vertex in list(vertices or [])
    ]


def _prefixed_tin_triangles(triangles: list[TINTriangle], prefix: str) -> list[TINTriangle]:
    return [
        replace(
            triangle,
            triangle_id=f"{prefix}{str(getattr(triangle, 'triangle_id', '') or '')}",
            v1=f"{prefix}{str(getattr(triangle, 'v1', '') or '')}",
            v2=f"{prefix}{str(getattr(triangle, 'v2', '') or '')}",
            v3=f"{prefix}{str(getattr(triangle, 'v3', '') or '')}",
        )
        for triangle in list(triangles or [])
    ]


def _section_point_grid(sections: list[object], *, point_role: str) -> list[list[object]]:
    if not point_role:
        return []
    grid: list[list[object]] = []
    reference_offsets: list[float] | None = None
    for section in list(sections or []):
        rows = _section_points_for_surface_role(section, point_role=point_role)
        rows.sort(key=lambda point: float(getattr(point, "lateral_offset", 0.0) or 0.0))
        if len(rows) < 2:
            return []
        offsets = [round(float(getattr(point, "lateral_offset", 0.0) or 0.0), 6) for point in rows]
        if reference_offsets is None:
            reference_offsets = offsets
        elif offsets != reference_offsets:
            return []
        grid.append(rows)
    return grid if len(grid) >= 2 else []


def _section_points_for_surface_role(section, *, point_role: str) -> list[object]:
    """Return point rows for a surface role, preferring Subassembly link ownership."""

    role = str(point_role or "").strip()
    if not role:
        return []
    surface_role = _surface_role_for_point_role(role)
    if surface_role:
        linked_subassembly_rows = _subassembly_points_for_surface_role(section, surface_role=surface_role)
        if len(linked_subassembly_rows) >= 2:
            return linked_subassembly_rows
    legacy_rows = [
        point
        for point in list(getattr(section, "point_rows", []) or [])
        if str(getattr(point, "point_role", "") or "") == role
    ]
    if not surface_role:
        return legacy_rows
    linked_point_ids = _subassembly_link_point_ids_for_surface_role(section, surface_role=surface_role)
    if not linked_point_ids:
        return legacy_rows
    linked_rows = [
        point
        for point in legacy_rows
        if str(getattr(point, "point_id", "") or "").strip() in linked_point_ids
    ]
    return linked_rows if len(linked_rows) >= 2 else legacy_rows


def _section_points_for_slope_face_role(section) -> list[object]:
    roles = {"side_slope_surface", "bench_surface", "daylight_marker"}
    return [
        point
        for point in list(getattr(section, "point_rows", []) or [])
        if str(getattr(point, "point_role", "") or "") in roles
    ]


def _subassembly_points_for_surface_role(section, *, surface_role: str) -> list[_SectionPointLite]:
    role = str(surface_role or "").strip()
    if not role:
        return []
    linked_point_ids = _subassembly_link_point_ids_for_surface_role(section, surface_role=role)
    if not linked_point_ids:
        return []
    rows: list[_SectionPointLite] = []
    for point in list(getattr(section, "subassembly_point_rows", []) or []):
        point_id = str(getattr(point, "point_id", "") or "").strip()
        if point_id not in linked_point_ids:
            continue
        rows.append(
            _SectionPointLite(
                point_id=point_id,
                x=float(getattr(point, "x", 0.0) or 0.0),
                y=float(getattr(point, "y", 0.0) or 0.0),
                z=float(getattr(point, "z", 0.0) or 0.0),
                lateral_offset=float(getattr(point, "lateral_offset", 0.0) or 0.0),
                point_role=_subassembly_surface_point_role(point, surface_role=role),
                compatibility_ref="",
                subassembly_ref=_point_subassembly_ref(point),
            )
        )
    rows.sort(key=lambda point: float(getattr(point, "lateral_offset", 0.0) or 0.0))
    return rows


def _subassembly_surface_point_role(point, *, surface_role: str) -> str:
    point_code = str(getattr(point, "point_code", "") or "").strip()
    role = str(surface_role or "").strip()
    if role != "slope_face_surface":
        return point_code
    code_text = point_code.lower()
    if "bench" in code_text:
        return "bench_surface"
    if "daylight" in code_text:
        return "daylight_marker"
    return "side_slope_surface"


def _subassembly_link_point_ids_for_surface_role(section, *, surface_role: str) -> set[str]:
    role = str(surface_role or "").strip()
    if not role:
        return set()
    point_ids: set[str] = set()
    for link in list(getattr(section, "subassembly_link_rows", []) or []):
        if str(getattr(link, "surface_role", "") or "").strip() != role:
            continue
        for attr in ("start_point_ref", "end_point_ref"):
            point_id = str(getattr(link, attr, "") or "").strip()
            if point_id:
                point_ids.add(point_id)
    return point_ids


def _surface_role_for_point_role(point_role: str) -> str:
    role = str(point_role or "").strip()
    if role == "fg_surface":
        return "design_surface"
    if role == "subgrade_surface":
        return "subgrade_surface"
    if role == "ditch_surface":
        return "drainage_surface"
    if role in {"side_slope_surface", "bench_surface", "daylight_marker"}:
        return "slope_face_surface"
    return ""


def _surface_width_rows_for_sections(sections: list[object], *, fallback_half_width: float) -> list[tuple[float, float]]:
    widths: list[tuple[float, float]] = []
    for section in list(sections or []):
        left_width = float(getattr(section, "surface_left_width", 0.0) or 0.0)
        right_width = float(getattr(section, "surface_right_width", 0.0) or 0.0)
        if left_width <= 0.0 and right_width <= 0.0:
            left_width = fallback_half_width
            right_width = fallback_half_width
        else:
            if left_width <= 0.0:
                left_width = right_width
            if right_width <= 0.0:
                right_width = left_width
        widths.append((max(left_width, 0.1), max(right_width, 0.1)))
    return widths


def _daylight_inner_edge_rows_for_sections(
    sections: list[object],
    *,
    fallback_half_width: float,
) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """Return left/right slope-face start offsets and elevations.

    The slope face starts at the outermost built section edge. Ditch/drainage
    points are separate from FG, but they are still part of the Assembly
    terminal geometry and must move the slope-face start outward.
    """

    rows: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for section in list(sections or []):
        frame = getattr(section, "frame", None)
        frame_z = float(getattr(frame, "z", 0.0) or 0.0)
        left_width, right_width = _surface_width_rows_for_section(
            section,
            fallback_half_width=fallback_half_width,
        )
        left_edge = (left_width, frame_z)
        right_edge = (-right_width, frame_z)
        for point in list(getattr(section, "point_rows", []) or []):
            role = str(getattr(point, "point_role", "") or "")
            if role not in {"fg_surface", "ditch_surface"}:
                continue
            offset = float(getattr(point, "lateral_offset", 0.0) or 0.0)
            z = float(getattr(point, "z", frame_z) or frame_z)
            if offset > left_edge[0] or (abs(offset - left_edge[0]) <= 1.0e-9 and z > left_edge[1]):
                left_edge = (offset, z)
            if offset < right_edge[0] or (abs(offset - right_edge[0]) <= 1.0e-9 and z > right_edge[1]):
                right_edge = (offset, z)
        rows.append((left_edge, right_edge))
    return rows


def _surface_width_rows_for_section(section, *, fallback_half_width: float) -> tuple[float, float]:
    left_width = float(getattr(section, "surface_left_width", 0.0) or 0.0)
    right_width = float(getattr(section, "surface_right_width", 0.0) or 0.0)
    if left_width <= 0.0 and right_width <= 0.0:
        left_width = fallback_half_width
        right_width = fallback_half_width
    else:
        if left_width <= 0.0:
            left_width = right_width
        if right_width <= 0.0:
            right_width = left_width
    return max(left_width, 0.1), max(right_width, 0.1)


def _daylight_rows_for_sections(sections: list[object]) -> list[tuple[float, float, float, float]]:
    rows: list[tuple[float, float, float, float]] = []
    for section in list(sections or []):
        rows.append(
            (
                max(float(getattr(section, "daylight_left_width", 0.0) or 0.0), 0.0),
                max(float(getattr(section, "daylight_right_width", 0.0) or 0.0), 0.0),
                float(getattr(section, "daylight_left_slope", 0.0) or 0.0),
                float(getattr(section, "daylight_right_slope", 0.0) or 0.0),
            )
        )
    return rows


@dataclass(frozen=True)
class _SlopeFaceOuterPoint:
    x: float
    y: float
    z: float
    sampled: bool = False
    intersected: bool = False
    status: str = "fallback"


def _resolve_slope_face_outer_point(
    *,
    sampling_service: TinSamplingService,
    surface: TINSurface | None,
    edge_x: float,
    edge_y: float,
    edge_z: float,
    normal_x: float,
    normal_y: float,
    max_width: float,
    slope: float,
) -> _SlopeFaceOuterPoint:
    max_width = max(float(max_width or 0.0), 0.0)
    slope = _terrain_oriented_slope(
        sampling_service=sampling_service,
        surface=surface,
        edge_x=edge_x,
        edge_y=edge_y,
        edge_z=edge_z,
        slope=slope,
    )
    fallback_x = float(edge_x) + float(normal_x) * max_width
    fallback_y = float(edge_y) + float(normal_y) * max_width
    fallback_z = float(edge_z) + float(slope) * max_width
    if surface is None:
        return _SlopeFaceOuterPoint(fallback_x, fallback_y, fallback_z, status="fallback:no_existing_ground_tin")

    intersection = _find_slope_face_tin_intersection(
        sampling_service=sampling_service,
        surface=surface,
        edge_x=float(edge_x),
        edge_y=float(edge_y),
        edge_z=float(edge_z),
        normal_x=float(normal_x),
        normal_y=float(normal_y),
        max_width=max_width,
        slope=float(slope),
    )
    if intersection is not None:
        return _SlopeFaceOuterPoint(*intersection, sampled=True, intersected=True, status="intersection")

    sample = sampling_service.sample_xy(surface=surface, x=fallback_x, y=fallback_y)
    if bool(getattr(sample, "found", False)) and getattr(sample, "z", None) is not None:
        return _SlopeFaceOuterPoint(fallback_x, fallback_y, float(sample.z), sampled=True, status="sampled_outer_edge")
    return _SlopeFaceOuterPoint(fallback_x, fallback_y, fallback_z, status="fallback:no_eg_hit_in_search_width")


def _terrain_oriented_slope(
    *,
    sampling_service: TinSamplingService,
    surface: TINSurface | None,
    edge_x: float,
    edge_y: float,
    edge_z: float,
    slope: float,
    tolerance: float = 1.0e-6,
) -> float:
    slope_value = float(slope or 0.0)
    if surface is None or abs(slope_value) <= 1.0e-12:
        return slope_value
    sample = sampling_service.sample_xy(surface=surface, x=float(edge_x), y=float(edge_y))
    if not bool(getattr(sample, "found", False)) or getattr(sample, "z", None) is None:
        return slope_value
    delta = float(sample.z) - float(edge_z)
    if delta > tolerance:
        return abs(slope_value)
    if delta < -tolerance:
        return -abs(slope_value)
    return slope_value


def _find_slope_face_tin_intersection(
    *,
    sampling_service: TinSamplingService,
    surface: TINSurface,
    edge_x: float,
    edge_y: float,
    edge_z: float,
    normal_x: float,
    normal_y: float,
    max_width: float,
    slope: float,
    steps: int = 24,
    tolerance: float = 1.0e-6,
) -> tuple[float, float, float] | None:
    if max_width <= tolerance:
        return None

    previous_distance: float | None = None
    previous_delta: float | None = None
    for step in range(0, max(2, int(steps)) + 1):
        distance = max_width * float(step) / float(max(2, int(steps)))
        delta = _slope_face_delta(
            sampling_service=sampling_service,
            surface=surface,
            edge_x=edge_x,
            edge_y=edge_y,
            edge_z=edge_z,
            normal_x=normal_x,
            normal_y=normal_y,
            distance=distance,
            slope=slope,
        )
        if delta is None:
            continue
        if abs(delta) <= tolerance and distance > tolerance:
            return _slope_face_point(edge_x, edge_y, edge_z, normal_x, normal_y, distance, slope)
        if previous_delta is not None and previous_distance is not None and previous_delta * delta < 0.0:
            return _bisect_slope_face_intersection(
                sampling_service=sampling_service,
                surface=surface,
                edge_x=edge_x,
                edge_y=edge_y,
                edge_z=edge_z,
                normal_x=normal_x,
                normal_y=normal_y,
                slope=slope,
                low=previous_distance,
                high=distance,
                tolerance=tolerance,
            )
        previous_distance = distance
        previous_delta = delta
    return None


def _bisect_slope_face_intersection(
    *,
    sampling_service: TinSamplingService,
    surface: TINSurface,
    edge_x: float,
    edge_y: float,
    edge_z: float,
    normal_x: float,
    normal_y: float,
    slope: float,
    low: float,
    high: float,
    tolerance: float,
    iterations: int = 32,
) -> tuple[float, float, float] | None:
    low_delta = _slope_face_delta(
        sampling_service=sampling_service,
        surface=surface,
        edge_x=edge_x,
        edge_y=edge_y,
        edge_z=edge_z,
        normal_x=normal_x,
        normal_y=normal_y,
        distance=low,
        slope=slope,
    )
    if low_delta is None:
        return None
    for _index in range(max(1, int(iterations))):
        mid = (float(low) + float(high)) * 0.5
        mid_delta = _slope_face_delta(
            sampling_service=sampling_service,
            surface=surface,
            edge_x=edge_x,
            edge_y=edge_y,
            edge_z=edge_z,
            normal_x=normal_x,
            normal_y=normal_y,
            distance=mid,
            slope=slope,
        )
        if mid_delta is None:
            return None
        if abs(mid_delta) <= tolerance or abs(float(high) - float(low)) <= tolerance:
            return _slope_face_point(edge_x, edge_y, edge_z, normal_x, normal_y, mid, slope)
        if low_delta * mid_delta <= 0.0:
            high = mid
        else:
            low = mid
            low_delta = mid_delta
    return _slope_face_point(edge_x, edge_y, edge_z, normal_x, normal_y, (float(low) + float(high)) * 0.5, slope)


def _slope_face_delta(
    *,
    sampling_service: TinSamplingService,
    surface: TINSurface,
    edge_x: float,
    edge_y: float,
    edge_z: float,
    normal_x: float,
    normal_y: float,
    distance: float,
    slope: float,
) -> float | None:
    x, y, z = _slope_face_point(edge_x, edge_y, edge_z, normal_x, normal_y, distance, slope)
    sample = sampling_service.sample_xy(surface=surface, x=x, y=y)
    if not bool(getattr(sample, "found", False)) or getattr(sample, "z", None) is None:
        return None
    return float(z) - float(sample.z)


def _slope_face_point(
    edge_x: float,
    edge_y: float,
    edge_z: float,
    normal_x: float,
    normal_y: float,
    distance: float,
    slope: float,
) -> tuple[float, float, float]:
    distance = float(distance)
    return (
        float(edge_x) + float(normal_x) * distance,
        float(edge_y) + float(normal_y) * distance,
        float(edge_z) + float(slope) * distance,
    )


def _daylight_provenance_notes(surface: TINSurface | None, hit_count: int, miss_count: int, intersection_count: int) -> str:
    if surface is None:
        return "First-slice corridor slope-face surface built from applied-section side-slope policy without an existing-ground TIN tie-in."
    return (
        "First-slice corridor slope-face surface built from applied-section side-slope policy "
        "and sampled existing-ground TIN tie-in. "
        f"EG intersections: {int(intersection_count)}, hits: {int(hit_count)}, misses: {int(miss_count)}."
    )
