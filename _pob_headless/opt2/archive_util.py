"""Helpers to (de)serialise constrained archive records (EvalResult <-> JSON)."""
from __future__ import annotations

import json
import math
import os
import pickle

from constraints import AttrMeta
from pool import EvalResult


def result_to_record(st, r: EvalResult):
    return {
        "nodes": sorted(st), "F": r.F, "E": r.E,
        "Str": r.meta.str_, "Dex": r.meta.dex, "Int": r.meta.int_,
        "ReqStr": r.meta.req_str, "ReqDex": r.meta.req_dex, "ReqInt": r.meta.req_int,
        "SpiritUnreserved": r.meta.spirit, "ManaUnreserved": r.meta.mana, "LifeUnreserved": r.meta.life,
        "choices": [[int(i), int(c)] for i, c in r.choices],
    }


def result_from_record(rec) -> EvalResult:
    meta = AttrMeta.from_fields(rec["Str"], rec["Dex"], rec["Int"],
                                rec.get("ReqStr", 0.0), rec.get("ReqDex", 0.0), rec.get("ReqInt", 0.0),
                                rec.get("SpiritUnreserved", 0.0), rec.get("ManaUnreserved", 0.0),
                                rec.get("LifeUnreserved", 0.0))
    return EvalResult(F=float(rec["F"]), E=float(rec["E"]), meta=meta, feasible=True,
                      penalty=0.0, reasons=(), choices=tuple((int(i), int(c)) for i, c in rec.get("choices", [])))


def load_archive_file(path):
    out = {}
    with open(path, encoding="utf-8") as f:
        for rec in json.load(f):
            st = frozenset(rec["nodes"])
            out[st] = result_from_record(rec)
    return out


def save_archive_file(path, archive):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump([result_to_record(s, r) for s, r in archive.items()], f)
    os.replace(tmp, path)


def load_archive_pickle(path):
    with open(path, "rb") as f:
        return pickle.load(f)


def save_archive_pickle(path, archive):
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        pickle.dump(archive, f, protocol=5)
    os.replace(tmp, path)


def load_archive(path):
    """Load by extension: .pkl/.pickle (fast pickle) or JSON (default)."""
    if str(path).lower().endswith((".pkl", ".pickle")):
        return load_archive_pickle(path)
    return load_archive_file(path)


def save_archive(path, archive):
    """Save by extension: .pkl/.pickle (fast pickle, ~10x faster dump) or JSON."""
    if str(path).lower().endswith((".pkl", ".pickle")):
        save_archive_pickle(path, archive)
    else:
        save_archive_file(path, archive)


def front_of(archive):
    """Non-dominated subset, sorted by F ascending. archive maps state -> EvalResult or (F,E)."""
    def fe(r):
        if isinstance(r, (tuple, list)):
            return r[0], r[1]
        return r.F, r.E
    pts = sorted(((fe(r)[0], fe(r)[1], st) for st, r in archive.items()), key=lambda x: (-x[0], -x[1]))
    front = []
    be = -1e18
    for F, E, st in pts:
        if E > be + 1e-9:
            front.append((F, E, st))
            be = E
    front.sort(key=lambda x: x[0])
    return front


# ---------------------------------------------------------------------------
# Hypervolume (single module used by lns_opt / gap_split / final_stats / tests)
# ---------------------------------------------------------------------------
def nondominated_xy(points):
    """Pareto-maximal (both axes maximised) subset of 2D points, sorted by x asc."""
    pts = sorted({(float(x), float(y)) for x, y in points})
    nd = []
    best_y = -math.inf
    for x, y in reversed(pts):
        if y > best_y + 1e-15:
            nd.append((x, y))
            best_y = y
    nd.reverse()
    return nd


def hypervolume_xy(points):
    """Area of the union of [0,x] x [0,y] rectangles (origin is the reference point)."""
    pts = nondominated_xy(points)
    h = 0.0
    px = 0.0
    for x, y in pts:
        h += (x - px) * y
        px = x
    return h


def hypervolume(front, F0, E0):
    """Normalised hypervolume. front = iterable of (F, E, ...) tuples/records."""
    return hypervolume_xy([(p[0] / F0, p[1] / E0) for p in front])


def front_metrics(front, F0, E0):
    """HV + knee/utopia/baseline-dominator indices on a sorted Pareto front.

    front items: (F, E, ...) sorted by F ascending.  Returns a dict.
    """
    pts = list(front)
    n = len(pts)
    xs = [p[0] / F0 for p in pts]
    ys = [p[1] / E0 for p in pts]
    out = {"n": n, "hv": hypervolume_xy(zip(xs, ys)), "knee": 0, "knee_utopia": 0, "baseline_dominators": []}
    if n == 0:
        return out
    if n >= 2:
        x0, y0 = xs[0], ys[0]
        x1, y1 = xs[-1], ys[-1]
        dx, dy = x1 - x0, y1 - y0
        den = math.hypot(dx, dy)
        if den > 0:
            d = [(dy * (x - x0) - dx * (y - y0)) / den for x, y in zip(xs, ys)]
            out["knee"] = max(range(n), key=lambda i: d[i])
    ux, uy = max(xs), max(ys)
    out["knee_utopia"] = min(range(n), key=lambda i: math.hypot(ux - xs[i], uy - ys[i]))
    out["baseline_dominators"] = [i for i, (F, E, *_) in enumerate(pts) if F > F0 and E > E0]
    return out
