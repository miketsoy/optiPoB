"""Unit tests for archive_util: hypervolume, front_of, front_metrics (no external test deps)."""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from archive_util import front_of, front_metrics, hypervolume, hypervolume_xy, nondominated_xy


def test_hv_triangle():
    pts = [(0.2, 0.8), (0.5, 0.5), (0.8, 0.2)]
    hv = hypervolume_xy(pts)
    # 0.2*0.8 + (0.5-0.2)*0.5 + (0.8-0.5)*0.2 = 0.16+0.15+0.06 = 0.37
    assert abs(hv - 0.37) < 1e-12, hv
    assert abs(hypervolume([(f * 100, e * 10, None) for f, e in pts], 100, 10) - 0.37) < 1e-12
    assert abs(hypervolume_xy(reversed(pts)) - 0.37) < 1e-12
    assert abs(hypervolume_xy(pts + [(0.3, 0.4), (0.9, 0.1)]) - 0.37 - 0.1 * 0.1) < 1e-12


def test_hv_single_and_empty():
    assert hypervolume_xy([]) == 0.0
    assert abs(hypervolume_xy([(0.25, 0.4)]) - 0.1) < 1e-12
    assert abs(hypervolume_xy([(0.25, 0.4), (0.25, 0.9)]) - 0.225) < 1e-12


def test_nondominated():
    nd = nondominated_xy([(0.2, 0.8), (0.2, 0.5), (0.5, 0.5), (0.8, 0.2), (0.9, 0.1)])
    assert nd == [(0.2, 0.8), (0.5, 0.5), (0.8, 0.2), (0.9, 0.1)], nd


def test_front_of_and_metrics():
    arch = {
        "a": (1.0, 5.0), "b": (2.0, 4.0), "c": (3.0, 3.0), "d": (4.0, 2.0),
        "dominated": (1.7, 3.9), "dominated2": (2.0, 4.0),
    }
    fr = front_of(arch)
    assert [p[0] for p in fr] == [1.0, 2.0, 3.0, 4.0], fr
    m = front_metrics(fr, 1.0, 5.0)
    # normalised: (1,1),(2,.8),(3,.6),(4,.4) -> 1*1 + 1*.8 + 1*.6 + 1*.4 = 2.8
    assert abs(m["hv"] - 2.8) < 1e-12, m
    # all four points are collinear -> every chord distance is ~0 (float noise picks any of them)
    assert m["n"] == 4 and 0 <= m["knee"] < 4 and m["knee_utopia"] == 3, m
    assert m["baseline_dominators"] == [], m
    arch2 = {"x": (1.2, 6.0), "y": (1.0, 5.0), "z": (2.0, 4.0)}
    fr2 = front_of(arch2)
    m2 = front_metrics(fr2, 1.0, 5.0)
    assert m2["baseline_dominators"] == [0], m2


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("PASS", name)
    print("ARCHIVE_UTIL_TESTS PASS")
