"""Graph core for the PoE2 passive tree optimizer.

Pure-python operations on canonical allocated sets (frozensets of node ids,
always including the free ClassStart node). No PoB state is mutated here.
"""
from __future__ import annotations

import json
import os
import xml.etree.ElementTree as ET
from collections import deque, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GRAPH_PATH = os.path.join(ROOT, "_pob_headless", "opt2", "graph.json")


class Tree:
    def __init__(self, graph_path: str = GRAPH_PATH) -> None:
        G = json.load(open(graph_path, encoding="utf-8"))
        self.G = G
        self.nodes = {n["id"]: n for n in G["nodes"]}
        # Jewel sockets are ordinary allocated passive nodes.  They are only
        # allocated when the search needs them (normally when the user makes a
        # socket mandatory); with no gain they never pay for their point cost.
        self.attr_ids = frozenset(i for i, n in self.nodes.items() if n.get("attribute"))
        self.socket_ids = frozenset(i for i, n in self.nodes.items() if n.get("isSocket"))
        self.keystone_ids = frozenset(i for i, n in self.nodes.items() if n.get("keystone"))
        self.passable = {i for i, n in self.nodes.items()
                         if not n["ascendancy"] and n["type"] not in ("ClassStart", "AscendClassStart", "OnlyImage", "Mastery")
                         and not n["multipleChoice"] and not n["unlockConstraint"] and not n["variantRequirement"] and not n["freeAllocate"]
                         and (n.get("allocMode") or 0) == 0}
        # undirected adjacency restricted to non-ascendancy nodes (symmetrized)
        adj = defaultdict(set)
        for i, n in self.nodes.items():
            if n["ascendancy"]: continue
            for j in n["neighbors"]:
                if j in self.nodes and not self.nodes[j]["ascendancy"]:
                    adj[i].add(j); adj[j].add(i)
        self.adj = {i: frozenset(adj.get(i, ())) for i in self.nodes}
        self.base = frozenset(G["baseAlloc"])
        self.start = next(i for i in self.base if self.nodes[i]["type"] == "ClassStart")
        self.F0 = G["meta"]["F0"]; self.E0 = G["meta"]["E0"]
        try:
            import json as _json
            _bp = os.path.join(ROOT, "_pob_headless", "opt2", "out", "baseline.json")
            self.budget = int(_json.load(open(_bp, encoding="utf-8")).get("budget", 93)) if os.path.exists(_bp) else 93
        except Exception:
            self.budget = 93
        self.goal_size = sum(1 for i in self.base if i != self.start)
        self.wheels = self._wheel_groups()

    def _wheel_groups(self):
        """Groups containing at least one cycle among passable nodes."""
        by_gid = defaultdict(list)
        for i, n in self.nodes.items(): by_gid[n["group"]].append(i)
        out = []
        for gid, ids in by_gid.items():
            gs = set(ids) & self.passable
            if not gs: continue
            m = sum(1 for u in gs for v in self.adj[u] if v in gs) // 2
            seen = set(); comps = 0
            for u in gs:
                if u in seen: continue
                comps += 1; st = [u]; seen.add(u)
                while st:
                    x = st.pop()
                    for y in self.adj[x]:
                        if y in gs and y not in seen: seen.add(y); st.append(y)
            if m - len(gs) + comps > 0: out.append(gid)
        return frozenset(out)

    # ---------- generic graph helpers ----------
    def reachable(self, state) -> set:
        if self.start not in state: return set()
        seen = {self.start}; st = [self.start]
        adj = self.adj; state = set(state) if not isinstance(state, (set, frozenset)) else state
        while st:
            u = st.pop()
            for v in adj[u]:
                if v in state and v not in seen: seen.add(v); st.append(v)
        return seen

    def is_connected(self, state) -> bool:
        return len(self.reachable(state)) == len(state)

    # ---------- adding: breadth-first paths from the current allocated set ----------
    def add_candidates(self, state, max_depth: int, max_cost: int | None = None):
        """Return list of candidate dicts {set,target,cost,targets}.

        BFS with all allocated nodes as sources: entering an unallocated passable
        node costs 1. Candidate = the BFS path to a target, as a set. This is the
        same shortest-path semantics as PoB pathDist (validated: 0 mismatches).
        """
        if max_cost is None: max_cost = max_depth
        state = state if isinstance(state, (set, frozenset)) else set(state)
        max_depth = min(max_depth, max_cost)
        dist = {}; parent = {}
        dq = deque()
        # multi-source: boundary free nodes get dist 1
        for a in state:
            for v in self.adj[a]:
                if v in state or v not in self.passable: continue
                if v not in dist:
                    dist[v] = 1; parent[v] = a; dq.append(v)
        while dq:
            u = dq.popleft(); du = dist[u]
            if du >= max_depth: continue
            for v in self.adj[u]:
                if v in state or v not in self.passable or v in dist: continue
                dist[v] = du + 1; parent[v] = u; dq.append(v)
        out = []; by_set = {}
        for v, d in dist.items():
            if d > max_depth: continue
            path = []; x = v
            while x not in state:
                path.append(x); x = parent[x]
            s = frozenset(path)
            if s in by_set:
                by_set[s]["targets"].append(v); continue
            rec = {"set": s, "target": v, "cost": d, "targets": [v]}
            by_set[s] = rec; out.append(rec)
        return out

    # ---------- removing: dead-end branches (articulation / depends groups) ----------
    def depends_map(self, state):
        """PoB-compatible node.depends: for every allocated passive v, the set of
        nodes that become disconnected from the ClassStart when v is removed."""
        state = frozenset(state)
        out = {}
        for v in state:
            if v == self.start: continue
            rest = state - {v}
            reach = self.reachable(rest)
            out[v] = frozenset(state - reach)  # includes v itself
        return out

    def removal_candidates(self, state, max_cost: int):
        """Safe removal moves preserving connectivity to the start.

        Includes every depends(v) and whole-wheel unions of depends over a wheel
        group. Returns {frozenset: causes} for costs <= max_cost."""
        state = frozenset(state)
        dm = self.depends_map(state)
        out: dict = {}
        for v, dep in dm.items():
            if len(dep) <= max_cost:
                out.setdefault(dep, []).append(("node", v))
        # whole wheel / cluster: union of depends for all allocated nodes of a wheel group
        by_gid = defaultdict(list)
        for v in state: by_gid[self.nodes[v]["group"]].append(v)
        for gid, vs in by_gid.items():
            if gid not in self.wheels or len(vs) < 2: continue
            R = frozenset().union(*(dm[v] for v in vs))
            if 1 < len(R) <= max_cost:
                out.setdefault(R, []).append(("wheel", gid))
        return {k: v for k, v in out.items() if self.is_connected(state - k)}

    # ---------- misc ----------
    def name(self, i): return self.nodes[i]["name"] or f"#{i}"
    def count(self, state): return sum(1 for i in state if i != self.start)


def first_spec_nodes(path: str) -> frozenset:
    t = ET.parse(path); r = t.getroot()
    for el in r.iter("Spec"):
        ids = el.attrib.get("nodes")
        if ids: return frozenset(int(x) for x in ids.split(",") if x)
    return frozenset()


def load_seed_states(tree: Tree):
    seeds = {}
    seeds["dps_75_25"] = first_spec_nodes(os.path.join(ROOT, "duelist_70_optimized.xml"))
    seeds["ehp_40_60"] = first_spec_nodes(os.path.join(ROOT, "duelist_70_ehp60_optimized.xml"))
    return seeds
