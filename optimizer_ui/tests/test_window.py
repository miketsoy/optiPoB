from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest

from optimizer_ui.data import DEFAULT_DATASET, FrontFeed, baseline_for_dataset, load_points
from optimizer_ui.window import OptimizerWindow, create_application
from optimizer_ui.watch import FrontFileWatcher


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = create_application([])
        cls.points = load_points(DEFAULT_DATASET)
        cls.baseline = baseline_for_dataset(DEFAULT_DATASET)

    def setUp(self) -> None:
        self.window = OptimizerWindow(self.points, self.baseline, source_label=DEFAULT_DATASET.name)
        self.addCleanup(self.window.close)

    def test_initial_selection_is_utopia_knee(self) -> None:
        self.assertEqual(self.window.selected_idx, 7)
        self.assertIn("ТОЧКА", self.window._index_label.text())
        self.assertTrue(self.window._handoff_btn.isEnabled())
        self.assertEqual(len(self.window._scatter.data), len(self.points))

    def test_select_updates_details_and_allows_handoff(self) -> None:
        received: list[object] = []
        self.window.handoff_requested.connect(received.append)
        self.window.select_point(48)
        selected = next(point for point in self.points if point.idx == 48)
        self.assertEqual(self.window.selected_idx, 48)
        self.assertEqual(self.window._title_label.text(), selected.title)
        formatted_dps = f"{selected.dps:,.0f}".replace(",", "\u2009")
        formatted_ehp = f"{selected.ehp:,.0f}".replace(",", "\u2009")
        self.assertEqual(self.window._dps_card.value_label.text(), formatted_dps)
        self.assertEqual(self.window._ehp_card.value_label.text(), formatted_ehp)
        self.window._handoff_btn.click()
        self.app.processEvents()
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0].idx, 48)
        self.assertEqual(received[0].state_key, selected.state_key)
        self.assertIn("ID 48", self.window._banner.text())
        self.assertIn("не подключён", self.window._banner.text())

    def test_navigation_wraps_around(self) -> None:
        self.window.select_point(self.window._order[0])
        self.window.previous_point()
        self.assertEqual(self.window.selected_idx, self.window._order[-1])
        self.window.next_point()
        self.assertEqual(self.window.selected_idx, self.window._order[0])

    def test_unknown_point_is_rejected(self) -> None:
        with self.assertRaises(KeyError):
            self.window.select_point(-999)

    def test_live_feed_keeps_selected_state_when_index_moves(self) -> None:
        selected = self.window._by_idx[7]
        moved = [point for point in self.points if point.idx != 7]
        moved.append(selected)
        # Re-number indexes as an updated front would: the selected state now has another idx.
        remapped = [
            type(point)(**{**{field: getattr(point, field) for field in point.__dataclass_fields__}, "idx": idx})
            for idx, point in enumerate(reversed(moved[: len(moved)]))
        ]
        # Put the selected state at a different index while leaving its state_key untouched.
        selected_moved = next(point for point in remapped if point.state_key == selected.state_key)
        self.window.apply_feed(FrontFeed(points=tuple(remapped), status="running", generation="2"))
        self.assertEqual(self.window.selected_idx, selected_moved.idx)
        self.assertEqual(self.window._by_idx[self.window.selected_idx].state_key, selected.state_key)
        self.assertIn("running", self.window._subtitle.text())

    def test_live_feed_falls_back_when_selected_state_left_the_front(self) -> None:
        remaining = tuple(point for point in self.points if point.idx != 7)
        self.window.apply_feed(FrontFeed(points=remaining, status="finished", generation="3"))
        self.assertNotEqual(self.window.selected_idx, 7)
        self.assertEqual(len(self.window._scatter.data), len(remaining))
        self.assertIn("finished", self.window._subtitle.text())

    def test_file_watcher_emits_initial_feed_once(self) -> None:
        watcher = FrontFileWatcher(DEFAULT_DATASET, interval_ms=60000)
        received: list[FrontFeed] = []
        watcher.feed_changed.connect(received.append)
        self.addCleanup(watcher.stop)
        watcher.start()
        self.app.processEvents()
        self.assertEqual(len(received), 1)
        self.assertEqual(len(received[0].points), len(self.points))
        watcher.poll_now()
        self.app.processEvents()
        self.assertEqual(len(received), 1)

    def test_real_mouse_click_selects_a_scatter_point(self) -> None:
        self.window.resize(1200, 760)
        self.window.show()
        self.app.processEvents()
        target = next(point for point in self.points if point.idx == 48)
        view_box = self.window._plot.plotItem.vb
        scene_pos = view_box.mapViewToScene(QPointF(target.ehp, target.dps))
        view_pos = self.window._plot.mapFromScene(scene_pos)
        self.window._on_mouse_moved(scene_pos)
        self.assertIn(target.title, self.window._hover_label.text())
        QTest.mouseClick(
            self.window._plot.viewport(),
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
            view_pos,
        )
        self.app.processEvents()
        self.assertEqual(self.window.selected_idx, 48)

    def test_clicking_a_close_neighbour_of_selected_point_is_not_swallowed(self) -> None:
        self.window.resize(1200, 760)
        self.window.show()
        self.app.processEvents()
        self.window.select_point(48)
        target = next(point for point in self.points if point.idx == 49)
        view_box = self.window._plot.plotItem.vb
        scene_pos = view_box.mapViewToScene(QPointF(target.ehp, target.dps))
        view_pos = self.window._plot.mapFromScene(scene_pos)
        QTest.mouseClick(
            self.window._plot.viewport(),
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
            view_pos,
        )
        self.app.processEvents()
        self.assertEqual(self.window.selected_idx, 49)


if __name__ == "__main__":
    unittest.main()
