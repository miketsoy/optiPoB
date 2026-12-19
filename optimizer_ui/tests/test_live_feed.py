from __future__ import annotations

import json
import os
import sys
import unittest
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from optimizer_ui.data import WORKSPACE_ROOT, load_feed
from optimizer_ui.watch import FrontFileWatcher
from optimizer_ui.window import OptimizerWindow, create_application


OPT2 = WORKSPACE_ROOT / "_pob_headless" / "opt2"
if str(OPT2) not in sys.path:
    sys.path.insert(0, str(OPT2))

from constraints import AttrMeta  # noqa: E402
from live_feed import FeedWriter, state_key_for as publisher_state_key  # noqa: E402
from pool import EvalResult  # noqa: E402


def result(F: float, E: float, *, choices=((1, 2),)) -> EvalResult:
    return EvalResult(
        F=F,
        E=E,
        meta=AttrMeta(str_=100.0, dex=80.0, int_=60.0, req_str=73.0, req_dex=78.0, req_int=62.0,
                      spirit=-59.0, mana=755.0, life=1844.0),
        feasible=True,
        penalty=0.0,
        reasons=(),
        choices=tuple(choices),
    )


class LiveFeedIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = create_application([])

    def setUp(self) -> None:
        self.path = OPT2 / "out" / f"_test_feed_{uuid.uuid4().hex}.json"
        self.addCleanup(lambda: self.path.unlink(missing_ok=True))
        self.archive = {
            frozenset({1, 2, 10}): result(100.0, 300.0),
            frozenset({1, 2, 20}): result(200.0, 200.0),
        }
        self.writer = FeedWriter(self.path, F0=100.0, E0=100.0, context={"test": True})

    def test_publisher_and_ui_share_state_key_contract(self) -> None:
        state = frozenset({1, 2, 10})
        choices = self.archive[state].choices
        self.assertEqual(publisher_state_key(state, choices), publisher_state_key(set(state), list(reversed(choices))))
        self.writer.publish(self.archive, status="running", phase="before", force=True)
        feed = load_feed(self.path)
        self.assertEqual(feed.status, "running")
        self.assertEqual(len(feed.points), 2)
        self.assertIn(publisher_state_key(state, choices), {point.state_key for point in feed.points})
        self.assertTrue(all(point.nodes and point.choices for point in feed.points))
        self.assertIsNotNone(feed.baseline)

    def test_atomic_replace_is_picked_up_and_applied_without_losing_selection(self) -> None:
        self.writer.publish(self.archive, status="running", phase="first", force=True)
        window = OptimizerWindow(load_feed(self.path).points, load_feed(self.path).baseline)
        self.addCleanup(window.close)
        self.window = window
        # Select a specific (not default) state and keep its identity across the update.
        for point in window._points:
            if point.state_key == publisher_state_key(frozenset({1, 2, 20}), result(200, 200).choices):
                window.select_point(point.idx)
                selected_key = point.state_key
                break
        else:
            self.fail("selected state not found in initial feed")

        watcher = FrontFileWatcher(self.path, interval_ms=60000)
        received: list[object] = []
        errors: list[str] = []
        watcher.feed_changed.connect(received.append)
        watcher.feed_changed.connect(lambda feed: window.apply_feed(feed, feed.baseline))
        watcher.error.connect(errors.append)
        self.addCleanup(watcher.stop)
        watcher.start()
        self.app.processEvents()
        self.assertEqual(len(received), 1)

        self.archive[frozenset({1, 2, 30})] = result(300.0, 180.0)
        self.writer.publish(self.archive, status="running", phase="second", force=True)
        watcher.poll_now()
        self.app.processEvents()
        self.assertEqual(errors, [])
        self.assertEqual(len(received), 2)
        latest = received[-1]
        self.assertEqual(len(latest.points), 3)
        self.assertEqual(latest.summary["archive_size"], 3)
        self.assertEqual(window.selected_idx is not None and window._by_idx[window.selected_idx].state_key, selected_key)
        self.assertEqual(len(window._scatter.data), 3)
        # The selected state is still on the front and must keep its identity.
        remaining_keys = {point.state_key for point in latest.points}
        self.assertIn(selected_key, remaining_keys)
        self.assertEqual(window._by_idx[window.selected_idx].state_key, selected_key)

    def test_feed_writer_generation_increments_and_status_finishes(self) -> None:
        self.writer.publish(self.archive, status="running", phase="one", force=True)
        first = json.loads(self.path.read_text(encoding="utf-8"))
        self.writer.publish(self.archive, status="finished", phase="done", force=True)
        second = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(second["generation"], first["generation"] + 1)
        self.assertEqual(second["status"], "finished")
        self.assertEqual(second["schema"], "optimizer-feed/v1")


if __name__ == "__main__":
    unittest.main()
