"""User constraints for the tree optimizer, shared with the in-PoB panel.

The Lua panel (Modules/OptimizerPanel.lua) writes this JSON file atomically:

    {"schema": "optimizer-constraints/v1",
     "ehp_min": 12000.0, "ehp_max": 21000.0,   # null/absent = unbounded
     "mandatory_nodes": [123, 456],             # sorted PoB passive node ids
     "updated_at": "..."}

Optimizer entry points (gap_split, lns_opt, epsilon_opt, optimizer) load it at
startup; gap_split / lns_opt re-read it between rounds/seeds so a change made
in the panel also applies to an already running search.  When the file is absent
or empty the optimiser behaves exactly as before (no constraints).
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field, replace

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, "_pob_headless", "opt2", "out")
DEFAULT_FILENAME = "optimizer_constraints.json"
SCHEMA = "optimizer-constraints/v1"


class ConstraintsError(ValueError):
    """The constraints file exists but cannot be applied."""


@dataclass(frozen=True)
class OptimizerConstraints:
    ehp_min: float | None = None
    ehp_max: float | None = None
    mandatory_nodes: frozenset = frozenset()
    path: str = field(default="", compare=False)
    error: str | None = field(default=None, compare=False)

    # ---------- predicates ----------
    def ehp_ok(self, ehp: float) -> bool:
        if self.ehp_min is not None and ehp < self.ehp_min - 1e-6:
            return False
        if self.ehp_max is not None and ehp > self.ehp_max + 1e-6:
            return False
        return True

    def state_ok(self, state) -> bool:
        return not self.mandatory_nodes or self.mandatory_nodes <= frozenset(state)

    def result_ok(self, state, result) -> bool:
        return bool(getattr(result, "feasible", True)) and self.state_ok(state) and self.ehp_ok(result.E)

    def ehp_violation(self, ehp: float) -> float:
        """Absolute EHP distance outside [ehp_min, ehp_max] (0 inside)."""
        v = 0.0
        if self.ehp_min is not None and ehp < self.ehp_min:
            v += self.ehp_min - ehp
        if self.ehp_max is not None and ehp > self.ehp_max:
            v += ehp - self.ehp_max
        return v

    def active(self) -> bool:
        return bool(self.mandatory_nodes) or self.ehp_min is not None or self.ehp_max is not None

    def describe(self) -> str:
        if not self.active():
            return "none"
        parts = []
        if self.ehp_min is not None or self.ehp_max is not None:
            lo = "min" if self.ehp_min is None else f"{self.ehp_min:.0f}"
            hi = "max" if self.ehp_max is None else f"{self.ehp_max:.0f}"
            parts.append(f"EHP {lo}..{hi}")
        if self.mandatory_nodes:
            parts.append("mandatory=" + ",".join(str(i) for i in sorted(self.mandatory_nodes)))
        return "; ".join(parts)

    def to_dict(self) -> dict:
        return {
            "schema": SCHEMA,
            "ehp_min": self.ehp_min,
            "ehp_max": self.ehp_max,
            "mandatory_nodes": sorted(int(i) for i in self.mandatory_nodes),
        }


def constraints_path(out_dir: str | None = None) -> str:
    """Path shared with Modules/OptimizerPanel.lua (env override for tests)."""
    env = os.environ.get("POB_OPTIMIZER_CONSTRAINTS")
    if env:
        return os.path.abspath(env)
    return os.path.join(out_dir or OUT, DEFAULT_FILENAME)


def _opt_num(raw, name):
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ConstraintsError(f"{name} must be a number or null")
    v = float(raw)
    if not math.isfinite(v):
        raise ConstraintsError(f"{name} must be finite")
    return v


def _opt_int_list(raw, name):
    if raw is None:
        return []
    if isinstance(raw, dict):
        if not raw:  # Lua dkjson encodes an empty table as {}
            return []
        raise ConstraintsError(f"{name} must be an array of node ids")
    if not isinstance(raw, (list, tuple)):
        raise ConstraintsError(f"{name} must be an array of node ids")
    out = []
    for v in raw:
        if isinstance(v, bool):
            raise ConstraintsError(f"{name} contains a non-integer id")
        try:
            f = float(v)
        except (TypeError, ValueError):
            raise ConstraintsError(f"{name} contains a non-integer id")
        if not math.isfinite(f) or f != int(f):
            raise ConstraintsError(f"{name} contains a non-integer id")
        out.append(int(f))
    return out


def _validate_mandatory(ids, tree) -> None:
    if tree is None or not ids:
        return
    component = optimizable_component(tree)
    bad = []
    for nid in ids:
        if nid not in tree.nodes:
            bad.append(f"{nid} (unknown node)")
        elif nid not in component and nid not in tree.base:
            bad.append(f"{nid} ({tree.name(nid)}) is not reachable/optimizable in the current tree graph")
    if bad:
        raise ConstraintsError("mandatory_nodes: " + "; ".join(bad))


def load_constraints(path: str | None = None, tree=None, *, strict: bool = True) -> OptimizerConstraints:
    """Read the shared constraints file. Missing file = no constraints.

    With strict=True an invalid file raises ConstraintsError; with strict=False
    the returned object carries the message in .error and is inactive.
    """
    path = os.path.abspath(path or constraints_path())
    try:
        with open(path, encoding="utf-8-sig") as f:  # tolerate a BOM (editors, PowerShell)
            raw = json.load(f)
        if not isinstance(raw, dict):
            raise ConstraintsError("the root must be an object")
        ehp_min = _opt_num(raw.get("ehp_min"), "ehp_min")
        ehp_max = _opt_num(raw.get("ehp_max"), "ehp_max")
        if ehp_min is not None and ehp_max is not None and ehp_min > ehp_max:
            raise ConstraintsError("ehp_min is larger than ehp_max")
        mandatory = frozenset(_opt_int_list(raw.get("mandatory_nodes"), "mandatory_nodes"))
        _validate_mandatory(mandatory, tree)
        return OptimizerConstraints(ehp_min=ehp_min, ehp_max=ehp_max,
                                    mandatory_nodes=mandatory, path=path)
    except FileNotFoundError:
        return OptimizerConstraints(path=path)
    except (ConstraintsError, ValueError, TypeError, OSError) as exc:
        if strict:
            raise ConstraintsError(str(exc)) from exc
        return OptimizerConstraints(path=path, error=str(exc))


def try_reload_constraints(path: str | None, tree, previous: OptimizerConstraints):
    """Reload for a running search: invalid file keeps the previous constraints."""
    try:
        return load_constraints(path, tree), None
    except ConstraintsError as exc:
        return previous, str(exc)


def filter_archive(archive: dict, constraints: OptimizerConstraints) -> dict:
    """Subset of an archive that satisfies the user constraints (EHP + mandatory)."""
    if not constraints.active():
        return dict(archive)
    return {st: r for st, r in archive.items() if constraints.result_ok(st, r)}


def ehp_filter_archive(archive: dict, constraints: OptimizerConstraints) -> dict:
    """Subset filtered by the EHP range only (mandatory nodes are verified by Optimizer.record).

    Older archive states predate the mandatory constraint and do not contain those
    nodes; they are still useful as seeds (repair_state adds the missing nodes), so
    gap/seed selection must not drop them just because of the mandatory list.
    """
    if constraints.ehp_min is None and constraints.ehp_max is None:
        return dict(archive)
    return {st: r for st, r in archive.items()
            if bool(getattr(r, "feasible", True)) and constraints.ehp_ok(r.E)}


def with_constraints(constraints: OptimizerConstraints, **changes) -> OptimizerConstraints:
    return replace(constraints, **changes)


# --------------------------------------------------------------------------- graph helpers
def optimizable_component(tree) -> set:
    """Passable nodes reachable from the base allocation (cached on the Tree)."""
    cached = getattr(tree, "_optimizable_component_cache", None)
    if cached is not None:
        return cached
    passable = tree.passable
    seen = {v for v in tree.base if v in passable}
    stack = list(seen)
    while stack:
        u = stack.pop()
        for v in tree.adj[u]:
            if v in passable and v not in seen:
                seen.add(v)
                stack.append(v)
    try:
        tree._optimizable_component_cache = seen
    except Exception:  # noqa: BLE001 - exotic tree stubs may be immutable
        pass
    return seen


def _path_to_any(tree, state, targets):
    """Shortest BFS path (list of new nodes) from state to the nearest target."""
    from collections import deque

    seen = set(state)
    parent = {}
    dq = deque()
    for a in state:
        for v in tree.adj[a]:
            if v in seen or v not in tree.passable:
                continue
            seen.add(v)
            parent[v] = a
            dq.append(v)
    while dq:
        u = dq.popleft()
        if u in targets:
            path = []
            x = u
            while x not in state:
                path.append(x)
                x = parent[x]
            return path
        for v in tree.adj[u]:
            if v in seen or v not in tree.passable:
                continue
            seen.add(v)
            parent[v] = u
            dq.append(v)
    return None


def repair_state(tree, state, mandatory_nodes, goal_size: int):
    """Return a connected state <= goal_size that contains every mandatory node.

    Missing mandatory nodes are connected by shortest passable paths.  If the
    result is larger than goal_size, removable (non-mandatory) depends-groups are
    dropped until it fits.  Raises ConstraintsError when that is impossible.
    """
    st = frozenset(state)
    mandatory = frozenset(int(i) for i in mandatory_nodes)
    missing = mandatory - st
    while missing:
        path = _path_to_any(tree, st, missing)
        if not path:
            names = ", ".join(f"{i} ({tree.name(i)})" for i in sorted(missing))
            raise ConstraintsError("mandatory nodes are unreachable from the state: " + names)
        st = st | frozenset(path)
        missing = mandatory - st
    while len(st) > goal_size:
        excess = len(st) - goal_size
        rc = tree.removal_candidates(st, excess)
        options = [(R, causes) for R, causes in rc.items() if R.isdisjoint(mandatory)]
        if not options:
            raise ConstraintsError(
                f"cannot fit mandatory nodes into {goal_size} points: need {len(st)} points even after removing all optional leaves")
        R = max(options, key=lambda item: len(item[0]))[0]
        st = st - R
    return st
