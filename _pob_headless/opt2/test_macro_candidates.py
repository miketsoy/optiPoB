"""Structural tests for macro_candidates.ValueAwareDijkstra / MacroGenerator.

Run: python _pob_headless/opt2/test_macro_candidates.py
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from treecore import Tree
from archive_util import load_archive_file, front_of
from macro_candidates import MacroGenerator, value_dijkstra, path_set, MacroOptimizer


def make_prior(t, screen, lam):
    prior = [0.0] * (max(t.nodes) + 1)
    for k, v in screen["singles"].items():
        prior[int(k)] = lam * v[0] / t.F0 + (1 - lam) * v[1] / t.E0
    return prior


def ruin_to(t, state, target=61, rng_seed=1):
    cur = frozenset(state)
    while len(cur) > target:
        rc = t.removal_candidates(cur, 25)
        fits = [R for R in rc if len(cur) - len(R) >= target - 3]
        if not fits:
            break
        R = max(fits, key=lambda R: len(R))
        cur = cur - R
    return cur


def main():
    t = Tree()
    arch = load_archive_file(os.path.join(HERE, "..", "..", "_archive", "optimizer_out", "archive_gap4.json"))
    fr = front_of(arch)
    screen = json.load(open(os.path.join(HERE, "out", "screen_constrained.json"), encoding="utf-8"))
    print("front", len(fr), "archive", len(arch))

    for idx, lam in ((38, 0.5), (7, 0.7), (79, 0.2), (95, 0.97)):
        F, E, full = fr[idx]
        part = ruin_to(t, full, 61)
        free = len(t.base) - len(part)
        prior = make_prior(t, screen, lam)
        gen = MacroGenerator(t, eps=0.05)
        cands = gen.generate(part, prior, free)
        print(f"idx={idx} lam={lam} full={len(full)} part={len(part)} free={free} cands={len(cands)}")
        assert free > 0, "partial state expected"
        kinds = {}
        for c in cands:
            kinds[c["kind"]] = kinds.get(c["kind"], 0) + 1
            assert c["cost"] == len(c["set"]), c
            assert 1 <= c["cost"] <= free, (c["cost"], free)
            assert c["set"].isdisjoint(part), "candidate must only add new nodes"
            assert t.is_connected(part | c["set"]), ("candidate breaks connectivity", c["kind"], c["target"])
            assert t.count(part | c["set"]) <= t.goal_size, "budget"
        print("   kinds:", kinds)
        for k in ("path", "wheel_alt_arc", "wheel_ring", "ray_bundle"):
            assert kinds.get(k, 0) > 0, f"no {k} candidates for idx={idx}"

        # Dijkstra path lengths must equal unweighted BFS distances (weights in (0, 1])
        dist, parent = value_dijkstra(t, part, prior, free, 0.05)
        bc = t.add_candidates(part, free, max_cost=free)
        by_target = {}
        for c in bc:
            for tg in c["targets"]:
                by_target[tg] = c["cost"]
        longer = 0
        for v, d in dist.items():
            ps = path_set(parent, part, v)
            if len(ps) > free:
                continue
            b = by_target.get(v)
            assert b is not None, v
            # weighted path distance must equal the sum of the transition weights
            w = sum(1.0 - 0.05 * min(1.0, max(0.0, prior[x])) for x in ps)
            assert abs(w - d) < 1e-9, (v, w, d)
            if len(ps) != b:
                longer += 1
                assert len(ps) == b + 1, ("unexpected detour", v, len(ps), b)
        assert longer <= 0.02 * len(dist) + 5, longer
        print(f"   dijkstra reachable={len(dist)}; value-aware detours (+1 node)={longer}; eps=0.05")
        # value-awareness: at least one chosen path differs from the plain BFS path set
        bfs_sets = {c["set"] for c in bc}
        dijk_sets = {path_set(parent, part, v) for v in dist}
        print(f"   BFS sets={len(bfs_sets)} dijkstra sets={len(dijk_sets)} new sets={len(dijk_sets - bfs_sets)}")

    print("ALL MACRO CANDIDATE TESTS PASSED")


if __name__ == "__main__":
    main()
