"""MacroCandidates + Value-Aware Dijkstra (OPTIMIZER_PLAN §2.3).

Value-aware Dijkstra from the allocated state: every unallocated passable node v has
transition weight w(v) = 1 - eps * clip(surrogate(v), 0, 1), where surrogate(v) is the
per-lambda normalised single-node prior from screen_constrained.json.  Among equal
length paths this prefers the road through useful nodes.

Candidate generators (candidates are SETS added to the current state; cost = len(set)):
  * path              - value-aware shortest path set to every reachable node;
  * wheel_arc         - value-aware path (road + one arc) to an unallocated Notable of
                        a wheel group (identical to the path candidate above);
  * wheel_alt_arc     - road + the alternative arc to the Notable (the other way round
                        the wheel): internal nodes of the first arc are blocked, BFS
                        from the entry node to the Notable inside the unallocated wheel;
  * wheel_ring        - road + the whole unallocated connected wheel component;
  * ray_bundle        - for branching nodes h of a non-wheel multi-Notable group (h whose
                        removal leaves >= 2 branches containing a Notable):
                        road to h + h + the k best rays, k = 1..3;
  * keystones are kept by a separate quota in MacroOptimizer.select_top_candidates
    (they bypass the linear topk filter).

MacroOptimizer subclasses Optimizer and only changes candidate generation for
greedy_fill_many: raw candidates = plain BFS paths + macros, then one shared
prior-density topk cut (with the keystone quota).
"""
from __future__ import annotations

import heapq
import os
import sys
from collections import defaultdict, deque

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from optimizer import Optimizer  # noqa: E402


def _clip01(x):
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    return x


def value_dijkstra(tree, state, prior, max_cost, eps=0.05):
    """Multi-source Dijkstra from state with weight 1 - eps*clip01(prior[v]).

    Returns (dist, parent).  Exploration stops when the popped distance exceeds
    max_cost (a path of <= max_cost nodes has distance <= max_cost); callers still
    check len(path_set) <= max_cost (weights < 1 can admit slightly longer walks).
    """
    state = state if isinstance(state, frozenset) else frozenset(state)
    dist = {}
    parent = {}
    pq = []
    for a in state:
        for v in tree.adj[a]:
            if v in state or v not in tree.passable:
                continue
            w = 1.0 - eps * _clip01(prior[v])
            if w < dist.get(v, 1e18):
                dist[v] = w
                parent[v] = a
                heapq.heappush(pq, (w, v))
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist.get(u, 1e18) + 1e-12:
            continue
        if d > max_cost + 1e-12:
            break
        for v in tree.adj[u]:
            if v in state or v not in tree.passable:
                continue
            nd = d + 1.0 - eps * _clip01(prior[v])
            if nd < dist.get(v, 1e18) - 1e-12:
                dist[v] = nd
                parent[v] = u
                heapq.heappush(pq, (nd, v))
    return dist, parent


def path_set(parent, state, v):
    """Set of unallocated nodes on the parent chain from v back to the state."""
    out = []
    x = v
    while x not in state:
        out.append(x)
        x = parent[x]
    return frozenset(out)


def _bfs_path(nodes, start, goal, adj):
    """Shortest path (list, start..goal) inside the node set, or None."""
    if start == goal:
        return [start]
    if start not in nodes or goal not in nodes:
        return None
    par = {start: None}
    dq = deque([start])
    while dq:
        u = dq.popleft()
        if u == goal:
            break
        for v in adj[u]:
            if v in nodes and v not in par:
                par[v] = u
                dq.append(v)
    if goal not in par:
        return None
    out = []
    x = goal
    while x is not None:
        out.append(x)
        x = par[x]
    out.reverse()
    return out


def _bfs_tree(nodes, start, adj):
    """BFS parent map inside the node set from start (par[start] = None)."""
    par = {start: None}
    dq = deque([start])
    while dq:
        u = dq.popleft()
        for v in adj[u]:
            if v in nodes and v not in par:
                par[v] = u
                dq.append(v)
    return par


def _components(nodes, adj):
    seen = set()
    comps = []
    for s in nodes:
        if s in seen:
            continue
        seen.add(s)
        comp = {s}
        st = [s]
        while st:
            u = st.pop()
            for v in adj[u]:
                if v in nodes and v not in seen:
                    seen.add(v)
                    comp.add(v)
                    st.append(v)
        comps.append(comp)
    return comps


class MacroGenerator:
    def __init__(self, tree, eps=0.05):
        self.tree = tree
        self.eps = float(eps)
        by_group = defaultdict(list)
        for i in tree.passable:
            by_group[tree.nodes[i]["group"]].append(i)
        self.wheel_nodes = {int(g): frozenset(by_group[g]) for g in tree.wheels}
        self.ray_groups = {int(g): frozenset(ids) for g, ids in by_group.items()
                           if g not in tree.wheels
                           and sum(1 for i in ids if tree.nodes[i]["notable"]) >= 2}

    def _wheel_candidates(self, state, prior, dist, parent, max_cost, eps, add):
        t = self.tree
        adj = t.adj
        for g, W in self.wheel_nodes.items():
            U = W - state
            if not U:
                continue
            notables = [n for n in U if t.nodes[n]["notable"]]
            if not notables:
                continue
            for n in notables:
                if n not in parent:
                    continue
                chain = []
                x = n
                while x not in state:
                    chain.append(x)
                    x = parent[x]
                P = frozenset(chain)
                A = [x for x in chain if x in U]
                if not A:
                    continue
                entry = A[-1]  # closest wheel node to the state on the path
                road = P - frozenset(A)
                # arc 1 (value-aware path; already in the path candidates)
                if len(P) <= max_cost:
                    add(P, n, "wheel_arc")
                # arc 2: alternative way round the wheel
                blocked = set(A) - {entry, n}
                allowed = U - blocked
                alt = _bfs_path(allowed, entry, n, adj)
                if alt is not None:
                    s = road | frozenset(alt)
                    if len(s) <= max_cost:
                        add(s, n, "wheel_alt_arc")
                # full ring: road + the whole unallocated component of the wheel
                comp = set()
                st = [entry]
                comp.add(entry)
                while st:
                    u = st.pop()
                    for v in adj[u]:
                        if v in U and v not in comp:
                            comp.add(v)
                            st.append(v)
                s = road | frozenset(comp)
                if len(s) <= max_cost:
                    add(s, n, "wheel_ring")

    def _ray_candidates(self, state, prior, dist, parent, max_cost, eps, add):
        t = self.tree
        adj = t.adj
        for g, W in self.ray_groups.items():
            U = W - state
            if not U:
                continue
            for comp in _components(U, adj):
                nots = [n for n in comp if t.nodes[n]["notable"]]
                if len(nots) < 2:
                    continue
                comp_f = frozenset(comp)
                for h in comp:
                    if h not in parent:
                        continue
                    R = path_set(parent, state, h)
                    if len(R) >= max_cost:
                        continue
                    par_h = _bfs_tree(comp_f, h, adj)
                    # branch of a node = child of h on the BFS path to it
                    branches = {}
                    for n in nots:
                        if n == h or n not in par_h:
                            continue
                        x = n
                        while par_h[x] != h:
                            x = par_h[x]
                        branches.setdefault(x, []).append(n)
                    if len(branches) < 2:
                        continue
                    rails = []
                    for b, targets in branches.items():
                        best = None
                        for n in targets:
                            chain = []
                            x = n
                            while x != h:
                                chain.append(x)
                                x = par_h[x]
                            sc = sum(prior[x] for x in chain)
                            key = (sc, len(chain), -n)
                            if best is None or key > best[0]:
                                best = (key, frozenset(chain), n)
                        if best is not None:
                            rails.append(best)
                    rails.sort(key=lambda r: (-r[0][0], r[1], r[2]))
                    for k in range(1, min(3, len(rails)) + 1):
                        s = set(R)
                        for r in rails[:k]:
                            s |= r[1]
                        s = frozenset(s)
                        if len(s) <= max_cost:
                            add(s, h, "ray_bundle")

    def generate(self, state, prior, max_cost, eps=None):
        """Return list of candidate dicts {set,target,targets,cost,kind}."""
        t = self.tree
        eps = self.eps if eps is None else float(eps)
        state = state if isinstance(state, frozenset) else frozenset(state)
        dist, parent = value_dijkstra(t, state, prior, max_cost, eps)
        out = {}

        def add(s, target, kind):
            if not s or len(s) > max_cost:
                return
            rec = out.get(s)
            if rec is None:
                out[s] = {"set": s, "target": target, "targets": [target],
                          "cost": len(s), "kind": kind}
            else:
                if target not in rec["targets"]:
                    rec["targets"].append(target)

        for v in dist:
            s = path_set(parent, state, v)
            if len(s) <= max_cost:
                add(s, v, "path")
        self._wheel_candidates(state, prior, dist, parent, max_cost, eps, add)
        self._ray_candidates(state, prior, dist, parent, max_cost, eps, add)
        return list(out.values())


# ---------------------------------------------------------------------------
# Optimizer subclass: macro candidates for greedy_fill_many
# ---------------------------------------------------------------------------
class MacroFillMixin:
    """Mixin for Optimizer subclasses: greedy_fill_many also sees MacroCandidates.

    Must be combined with an Optimizer subclass; call init_macro() after
    Optimizer.__init__ (self.t, self.prior, self.max_depth, self.topk exist).
    """

    def init_macro(self, eps=0.05, keystone_quota=20):
        self.macro = MacroGenerator(self.t, eps=eps)
        self.keystone_quota = int(keystone_quota)

    def candidates_for_fill(self, st, free):
        cands = self.t.add_candidates(st, min(self.max_depth, free), max_cost=free)
        if not cands:
            cands = self.t.add_candidates(st, free, max_cost=free)
        macro = self.macro.generate(st, self.prior, free)
        by_set = {c["set"]: c for c in cands}
        for c in macro:
            if c["set"] in by_set:
                old = by_set[c["set"]]
                for tg in c["targets"]:
                    if tg not in old["targets"]:
                        old["targets"].append(tg)
            else:
                by_set[c["set"]] = c
        return list(by_set.values())


class MacroOptimizer(MacroFillMixin, Optimizer):
    """Optimizer whose greedy_fill_many also considers MacroCandidates."""

    def __init__(self, tree, pool, screen, lam, eps=0.05, keystone_quota=20, **kw):
        super().__init__(tree, pool, screen, lam, **kw)
        self.init_macro(eps, keystone_quota)


def main(argv=None):
    import argparse
    import json
    import time
    import random
    from collections import Counter
    from treecore import Tree
    from archive_util import load_archive_file, front_of

    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser()
    ap.add_argument("--archive-in", default=os.path.join(here, "..", "..", "_archive", "optimizer_out", "archive_gap4.json"))
    ap.add_argument("--idx", type=int, default=38)
    ap.add_argument("--lam", type=float, default=0.5)
    ap.add_argument("--eps", type=float, default=0.05)
    ap.add_argument("--max-cost", type=int, default=8)
    ap.add_argument("--remove", type=int, default=0, help="remove this many depends-groups first")
    args = ap.parse_args(argv)
    t = Tree()
    arch = load_archive_file(args.archive_in)
    fr = front_of(arch)
    F, E, st = fr[args.idx]
    print(f"state front[{args.idx}] F={F:.2f} E={E:.2f} nodes={len(st)}")
    if args.remove:
        cur = st
        removed = 0
        for _ in range(args.remove):
            rc = t.removal_candidates(cur, 18)
            if not rc:
                break
            R = max(rc, key=lambda R: len(R))
            cur = cur - R
            removed += len(R)
        st = cur
        print(f"ruined by {removed} nodes -> {len(st)}")
    screen = json.load(open(os.path.join(here, "out", "screen_constrained.json"), encoding="utf-8"))
    prior = [0.0] * (max(t.nodes) + 1)
    for k, v in screen["singles"].items():
        prior[int(k)] = args.lam * v[0] / t.F0 + (1 - args.lam) * v[1] / t.E0
    gen = MacroGenerator(t, eps=args.eps)
    free = len(t.base) - len(st)
    t0 = time.time()
    cands = gen.generate(st, prior, args.max_cost)
    dt = time.time() - t0
    print(f"generated {len(cands)} candidates in {dt*1000:.0f} ms (free={free}, max_cost={args.max_cost})")
    print(Counter(c["kind"] for c in cands))
    ks = sum(1 for c in cands if any(t.nodes[x].get("keystone") for x in c["targets"]))
    print("keystone-target candidates:", ks)
    bycost = Counter(c["cost"] for c in cands)
    print("cost hist:", sorted(bycost.items())[:30])
    top = sorted(cands, key=lambda c: -sum(prior[x] for x in c["set"]) / c["cost"])[:10]
    for c in top:
        print(f"  kind={c['kind']:14s} cost={c['cost']:2d} prior/cost={sum(prior[x] for x in c['set'])/c['cost']:.4f} targets={[t.name(x) for x in c['targets']][:3]}")


if __name__ == "__main__":
    main()
