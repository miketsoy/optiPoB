from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from optimizer_ui.data import (
    DEFAULT_BASELINE,
    DEFAULT_DATASET,
    DatasetError,
    baseline_for_dataset,
    choose_initial_point,
    format_number,
    load_baseline,
    load_feed,
    load_points,
    percent_delta,
    state_key_for,
)


class FrontDataTests(unittest.TestCase):
    def test_loads_the_real_saved_front(self) -> None:
        points = load_points(DEFAULT_DATASET)
        self.assertEqual(len(points), 84)
        self.assertEqual([point.idx for point in points], sorted(point.idx for point in points))
        self.assertEqual(len({point.idx for point in points}), len(points))
        self.assertTrue(all(point.ehp > 0 and point.dps > 0 for point in points))

    def test_loads_real_baseline(self) -> None:
        baseline = load_baseline(DEFAULT_BASELINE)
        self.assertIsNotNone(baseline)
        assert baseline is not None
        self.assertTrue(baseline.complete)
        self.assertAlmostEqual(baseline.ehp or 0, 4774.5878287561, places=6)
        self.assertEqual(baseline.points_used, 118)

    def test_baseline_discovery_for_demo_data(self) -> None:
        baseline = baseline_for_dataset(DEFAULT_DATASET)
        self.assertIsNotNone(baseline)
        assert baseline is not None
        self.assertTrue(baseline.complete)

    def test_initial_point_prefers_utopia_knee(self) -> None:
        points = load_points(DEFAULT_DATASET)
        initial = choose_initial_point(points)
        self.assertTrue(initial.knee_utopia)
        self.assertEqual(initial.idx, 7)

    def test_deltas_and_formatting(self) -> None:
        self.assertAlmostEqual(percent_delta(110.0, 100.0) or 0, 10.0)
        self.assertIsNone(percent_delta(110.0, 0.0))
        self.assertIsNone(percent_delta(110.0, None))
        self.assertEqual(format_number(None), "—")
        self.assertEqual(format_number(123456.7).replace("\u2009", " "), "123 457")

    def test_legacy_points_receive_unique_stable_keys(self) -> None:
        points = load_points(DEFAULT_DATASET)
        self.assertTrue(all(point.state_key.startswith("state:") for point in points))
        self.assertEqual(len({point.state_key for point in points}), len(points))
        self.assertTrue(all(len(point.nodes) == 94 or len(point.nodes) == 95 for point in points))
        self.assertEqual(state_key_for([2, 1], [(9, 2), (1, 3)]), state_key_for((1, 2), [(1, 3), (9, 2)]))

    def test_feed_envelope_carries_status_baseline_and_generation(self) -> None:
        payload = {
            "schema": "optimizer-feed/v1",
            "status": "running",
            "generation": 42,
            "summary": {"front_size": 1, "archive_size": 7, "hv": 2.5},
            "baseline": {"F0": 100.0, "E0": 200.0},
            "points": [
                {
                    "idx": 0, "state_key": "state:abc", "F": 110.0, "E": 220.0,
                    "nodes": [5, 4], "choices": [[4, 2], [5, 3]],
                }
            ],
        }
        with patch.object(Path, "read_text", return_value=json.dumps(payload)):
            feed = load_feed(Path("virtual-feed.json"))
        self.assertEqual(feed.status, "running")
        self.assertEqual(feed.generation, "42")
        self.assertEqual(feed.summary["archive_size"], 7)
        self.assertIsNotNone(feed.baseline)
        assert feed.baseline is not None
        self.assertEqual(feed.baseline.dps, 100.0)
        self.assertEqual(feed.baseline.ehp, 200.0)
        self.assertEqual(feed.points[0].state_key, "state:abc")
        self.assertEqual(feed.points[0].nodes, (4, 5))
        self.assertEqual(feed.points[0].choices, ((4, 2), (5, 3)))

    def test_bad_json_has_a_clear_error(self) -> None:
        path = Path("virtual-front.json")
        with patch.object(Path, "read_text", return_value="{"):
            with self.assertRaises(DatasetError):
                load_points(path)
        with patch.object(Path, "read_text", return_value="[]"):
            with self.assertRaises(DatasetError):
                load_points(path)

    def test_missing_metric_is_rejected(self) -> None:
        path = Path("virtual-front.json")
        with patch.object(Path, "read_text", return_value=json.dumps([{"idx": 1, "F": 10}])):
            with self.assertRaises(DatasetError):
                load_points(path)

    def test_duplicate_idx_is_rejected(self) -> None:
        path = Path("virtual-front.json")
        payload = json.dumps([{"idx": 1, "F": 10, "E": 20}, {"idx": 1, "F": 11, "E": 21}])
        with patch.object(Path, "read_text", return_value=payload):
            with self.assertRaises(DatasetError):
                load_points(path)


if __name__ == "__main__":
    unittest.main()
