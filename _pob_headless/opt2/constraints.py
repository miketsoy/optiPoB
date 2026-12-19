"""Constraints, baseline thresholds and the AttributeSolver (pure python).

Attribute nodes in the PoE2 tree give +5 to the chosen attribute
(Strength/Dexterity/Intelligence); all 305 attribute nodes were verified to have
exactly these three options with +5 each.  For an allocated set S with k
attribute nodes, evaluating S with EVERY attribute node on Strength gives the
totals (StrAll, Dex0, Int0); the non-attribute contribution is
Str0 = StrAll - 5*k, and any assignment (nS,nD,nI) yields
Str0+5*nS, Dex0+5*nD, Int0+5*nI.

AttributeSolver: satisfy ReqStr/ReqDex/ReqInt with the minimum number of
switched nodes (Str is the default because it gives Life/EHP), then put every
remaining attribute node into Strength.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
import json
import os
from typing import Iterable

ATTR_STEP = 5.0
ATTR_STR, ATTR_DEX, ATTR_INT = 1, 2, 3
ATTR_NAME = {1: "Strength", 2: "Dexterity", 3: "Intelligence"}
ATTR_TAG = {1: "Str", 2: "Dex", 3: "Int"}

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BASELINE_PATH = os.path.join(ROOT, "_pob_headless", "opt2", "out", "baseline.json")


@dataclass(frozen=True)
class AttrMeta:
    str_: float
    dex: float
    int_: float
    req_str: float
    req_dex: float
    req_int: float
    spirit: float
    mana: float
    life: float

    @staticmethod
    def from_fields(s, d, i, rs, rd, ri, sp, ma, li):
        return AttrMeta(float(s), float(d), float(i), float(rs), float(rd), float(ri), float(sp), float(ma), float(li))


@dataclass(frozen=True)
class Thresholds:
    spirit: float = -59.0
    mana: float = 0.0
    life: float = 0.0

    @classmethod
    def from_baseline(cls, path: str = BASELINE_PATH) -> "Thresholds":
        with open(path, encoding="utf-8") as f:
            b = json.load(f)
        t = b["thresholds"]
        return cls(float(t["SpiritUnreserved"]), float(t["ManaUnreserved"]), float(t["LifeUnreserved"]))


@dataclass(frozen=True)
class Plan:
    n_str: int
    n_dex: int
    n_int: int
    feasible: bool
    penalty: float          # total shortfall in attribute points (0 if feasible)
    pred_str: float
    pred_dex: float
    pred_int: float


def plan_attributes(k: int, str_all: float, dex0: float, int0: float,
                    req_str: float, req_dex: float, req_int: float) -> Plan:
    """AttributeSolver: minimal switches to satisfy requirements, rest to Str."""
    import math
    k = int(k)
    str0 = str_all - ATTR_STEP * k
    need_d = max(0, int(math.ceil((req_dex - dex0) / ATTR_STEP - 1e-9)))
    need_i = max(0, int(math.ceil((req_int - int0) / ATTR_STEP - 1e-9)))
    need_s = max(0, int(math.ceil((req_str - str0) / ATTR_STEP - 1e-9)))
    need_d = min(need_d, k)
    need_i = min(need_i, k)
    need_s = min(need_s, k)
    if need_d + need_i + need_s <= k:
        n_d, n_i = need_d, need_i
        n_s = k - n_d - n_i
        feasible = True
    else:
        # infeasible partial state: fill what we can, Dex/Int requirements first
        n_d = min(need_d, k)
        n_i = min(need_i, k - n_d)
        n_s = k - n_d - n_i
        feasible = False
    ps = str0 + ATTR_STEP * n_s
    pd = dex0 + ATTR_STEP * n_d
    pi = int0 + ATTR_STEP * n_i
    pen = max(0.0, req_str - ps) + max(0.0, req_dex - pd) + max(0.0, req_int - pi)
    if feasible:
        pen = 0.0
    return Plan(n_s, n_d, n_i, feasible, pen, ps, pd, pi)


def choices_from_plan(plan: Plan, attr_ids_sorted: Iterable[int]) -> tuple:
    """Deterministic node->attribute choice: sorted ids, first n_dex -> Dex, next n_int -> Int."""
    ids = list(attr_ids_sorted)
    k = len(ids)
    assert plan.n_str + plan.n_dex + plan.n_int == k
    out = []
    for nid in ids[:plan.n_dex]:
        out.append((int(nid), ATTR_DEX))
    for nid in ids[plan.n_dex:plan.n_dex + plan.n_int]:
        out.append((int(nid), ATTR_INT))
    return tuple(sorted(out))


def check_constraints(m: AttrMeta, thr: Thresholds, eps: float = 1e-6):
    """Hard constraints from OPTIMIZER_PLAN.md 0.2. Returns (feasible, penalty, reasons)."""
    reasons = []
    pen = 0.0
    for name, val, req in (("Str", m.str_, m.req_str), ("Dex", m.dex, m.req_dex), ("Int", m.int_, m.req_int)):
        if val + eps < req:
            d = req - val
            pen += d
            reasons.append(f"{name} {val:.0f} < Req{name} {req:.0f} (deficit {d:.0f})")
    for name, val, floor in (("SpiritUnreserved", m.spirit, thr.spirit),
                             ("ManaUnreserved", m.mana, thr.mana), ("LifeUnreserved", m.life, thr.life)):
        if val + eps < floor:
            d = floor - val
            pen += d
            reasons.append(f"{name} {val:.2f} < baseline floor {floor:.2f} (deficit {d:.2f})")
    return (len(reasons) == 0, pen, tuple(reasons))
