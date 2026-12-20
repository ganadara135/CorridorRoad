import FreeCAD as App

from freecad.Corridor_Road.objects.obj_project import (
    CorridorRoadProject,
    ensure_project_tree,
)
from freecad.Corridor_Road.v1.commands.cmd_review_plan_profile import (
    build_document_plan_profile_preview,
)
from freecad.Corridor_Road.v1.objects.obj_alignment import (
    create_sample_v1_alignment,
)
from freecad.Corridor_Road.v1.objects.obj_profile import (
    build_v1_profile_shape,
    create_sample_v1_profile,
    to_profile_model,
)


def _new_project_doc():
    doc = App.newDocument("CRV1ProfileSourceContract")
    project = doc.addObject("App::FeaturePython", "CorridorRoadProject")
    CorridorRoadProject(project)
    project.Label = "CorridorRoad Project"
    ensure_project_tree(project, include_references=False)
    return doc, project


def test_create_sample_v1_profile_builds_profile_model_contract() -> None:
    doc, project = _new_project_doc()
    try:
        alignment = create_sample_v1_alignment(doc, project=project)
        profile = create_sample_v1_profile(doc, project=project, alignment=alignment)
        model = to_profile_model(profile)

        assert profile.V1ObjectType == "V1Profile"
        assert model is not None
        assert model.profile_id == profile.ProfileId
        assert model.alignment_id == alignment.AlignmentId
        assert len(model.control_rows) == 3
        assert len(model.vertical_curve_rows) == 1
    finally:
        App.closeDocument(doc.Name)


def test_sample_profile_fits_shifted_short_alignment_and_preserves_grades() -> None:
    doc, project = _new_project_doc()
    try:
        alignment = create_sample_v1_alignment(doc, project=project)
        alignment.StationStarts = [10.0, 40.0, 70.0]
        alignment.StationEnds = [40.0, 70.0, 100.0]
        alignment.ElementLengths = [30.0] * 3
        alignment.TotalLength = 90.0
        profile = create_sample_v1_profile(doc, project=project, alignment=alignment)
        assert profile.ControlStations == [10.0, 55.0, 100.0]
        assert profile.ControlElevations == [12.0, 13.5, 12.75]
        assert profile.VerticalCurveStationStarts == [47.5]
        assert profile.VerticalCurveStationEnds == [62.5]
        assert profile.VerticalCurveLengths == [15.0]
        preview = build_document_plan_profile_preview(doc)
        check = next(row for row in preview["bridge_diagnostic_rows"] if row["kind"] == "profile_station_range")
        assert check["status"] == "ok"
    finally:
        App.closeDocument(doc.Name)


def test_v1_profile_builds_3d_display_shape_from_alignment_and_profile() -> None:
    doc, project = _new_project_doc()
    try:
        alignment = create_sample_v1_alignment(doc, project=project)
        profile = create_sample_v1_profile(doc, project=project, alignment=alignment)

        doc.recompute()
        shape = getattr(profile, "Shape", None)

        assert shape is not None
        assert not shape.isNull()
        assert str(getattr(profile, "DisplayStatus", "") or "") == "ok"
        assert int(getattr(profile, "DisplayPointCount", 0) or 0) >= 2
        assert build_v1_profile_shape(profile) is not None
    finally:
        App.closeDocument(doc.Name)


def test_plan_profile_preview_prefers_v1_alignment_and_profile_sources() -> None:
    doc, project = _new_project_doc()
    try:
        alignment = create_sample_v1_alignment(doc, project=project)
        profile = create_sample_v1_profile(doc, project=project, alignment=alignment)

        preview = build_document_plan_profile_preview(doc)

        assert preview is not None
        assert preview["preview_source_kind"] == "document"
        assert preview["alignment_model"].alignment_id == alignment.AlignmentId
        assert preview["profile_model"].profile_id == profile.ProfileId
        assert preview["profile_model"].alignment_id == alignment.AlignmentId
        assert preview["legacy_objects"]["alignment"] == alignment
        assert preview["legacy_objects"]["profile"] == profile
        assert preview["profile_output"].profile_output_id == profile.ProfileId
        assert any(
            row["kind"] == "alignment_profile_link" and row["status"] == "ok"
            for row in preview["bridge_diagnostic_rows"]
        )
    finally:
        App.closeDocument(doc.Name)
