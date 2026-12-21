"""Screen-space contracts for the read-only cross section preview."""

from itertools import combinations
from types import SimpleNamespace

from qt_app_support import ensure_qapp
from freecad.Corridor_Road.v1.models.output.cross_section_drawing import (
    CrossSectionDrawingDimensionRow,
    CrossSectionDrawingGeometryRow,
    CrossSectionDrawingLabelRow,
)
from freecad.Corridor_Road.v1.ui.viewers.cross_section_viewer import (
    _SectionGeometryPreviewWidget,
    plan_cross_section_text_layout,
)


def test_exhausted_label_lanes_do_not_stack_text_in_the_last_lane():
    candidates = [
        dict(order=i, text=str(i), x=0, y=0, width=50, height=12, priority=i)
        for i in reversed(range(10))
    ]
    rows = plan_cross_section_text_layout(candidates, bounds=(0, 0, 60, 12))
    assert [row["text"] for row in rows] == ["0"]
    assert not plan_cross_section_text_layout(candidates, bounds=(0, 0, 40, 12))


def test_section_annotations_and_dimension_cells_stay_separate_on_resize_and_zoom():
    ensure_qapp()
    spans = [
        CrossSectionDrawingDimensionRow(
            str(i), "subassembly_width", i, i + 1, -50, f"lane {i}", 1, role="subassembly:lane",
        )
        for i in range(-10, 10)
    ]
    labels = [
        CrossSectionDrawingLabelRow(d.row_id, d.label, d.start_offset + 0.5, 0, d.role, "1.000 m")
        for d in spans
    ]
    labels.extend(CrossSectionDrawingLabelRow(str(i), f"FG {i}", i, 0, "finished_grade") for i in range(-4, 5))
    payload = SimpleNamespace(
        station_label="STA 20.000",
        geometry_rows=[CrossSectionDrawingGeometryRow("fg", "fg", [-10, 10], [0, 0])],
        label_rows=labels, dimension_rows=spans,
    )
    view = _SectionGeometryPreviewWidget([], drawing_payload=payload)
    try:
        for width in (280, 508, 860):
            view.resize(width, 520)
            view.grab()
            view.resize(width, view.minimumHeight())
            plot = view._plot_rect()
            cells = list(view._dimension_cells())
            assert [dim for _, dim in cells] == spans
            assert all(view.rect().contains(box) and box.top() > plot.bottom() for box, _ in cells)
            assert not any(a.intersects(b) for (a, _), (b, _) in combinations(cells, 2))
            auto = view._auto_view_bounds(view._drawable_rows())
            assert auto[2] > -50
            for factor in (1, 0.25):
                bounds = view._zoom_bounds(auto, plot.center(), plot, factor)
                rows = view._label_layout(plot, bounds)
                assert rows
                assert all(row["text"].startswith("FG") for row in rows)
                assert all(row["y"] + row["height"] < plot.top() for row in rows)
                assert all(plot.left() <= row["anchor"].x() <= plot.right() + 1 for row in rows)
                for a, b in combinations(rows, 2):
                    assert (
                        a["x"] + a["width"] <= b["x"] or b["x"] + b["width"] <= a["x"]
                        or a["y"] + a["height"] <= b["y"] or b["y"] + b["height"] <= a["y"]
                    )
    finally:
        view.close()
