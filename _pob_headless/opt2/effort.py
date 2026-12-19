"""Effort presets and a single wall-clock deadline (plan §2.11 / §5.2 table).

  --effort quick|standard|deep  (or a numeric factor; quick=0.3, standard=1, deep=2.5)
  --time-limit-sec N            (0 / omitted = no wall-clock limit)

The preset scales: lns_iters, lns_max_ruin_pts, gap_split_rounds, gaps_per_round,
topk (exact evaluations per greedy round), eps_max_iters, and hv_stall_tol.
"""
from __future__ import annotations

import argparse
import time
from dataclasses import dataclass, asdict

EFFORT_ALIASES = {"quick": 0.3, "standard": 1.0, "deep": 2.5}


@dataclass(frozen=True)
class EffortConfig:
    label: str
    factor: float
    lns_iters: int
    lns_max_ruin_pts: int
    gap_split_rounds: int
    gaps_per_round: int
    topk: int
    eps_max_iters: int
    hv_stall_tol: float = 1e-4

    def as_dict(self):
        return asdict(self)


_PRESETS = {
    "quick": EffortConfig("quick", 0.3, lns_iters=4, lns_max_ruin_pts=12, gap_split_rounds=1,
                          gaps_per_round=1, topk=200, eps_max_iters=8),
    "standard": EffortConfig("standard", 1.0, lns_iters=12, lns_max_ruin_pts=18, gap_split_rounds=3,
                             gaps_per_round=2, topk=400, eps_max_iters=12),
    "deep": EffortConfig("deep", 2.5, lns_iters=30, lns_max_ruin_pts=26, gap_split_rounds=8,
                         gaps_per_round=3, topk=600, eps_max_iters=20),
}


def resolve_effort(name: str) -> EffortConfig:
    key = str(name).strip().lower()
    if key in _PRESETS:
        return _PRESETS[key]
    factor = float(key)
    if factor <= 0.5:
        return _PRESETS["quick"]
    if factor <= 1.6:
        return _PRESETS["standard"]
    return _PRESETS["deep"]


def add_effort_args(ap: argparse.ArgumentParser):
    ap.add_argument("--effort", default="standard",
                    help="quick | standard | deep | numeric factor (quick=0.3, standard=1.0, deep=2.5)")
    ap.add_argument("--time-limit-sec", type=float, default=0.0,
                    help="wall-clock limit for the whole run; 0 = no limit")
    return ap


class Deadline:
    def __init__(self, seconds: float | None = None, start: float | None = None):
        self.seconds = float(seconds) if seconds else None
        self.start = time.time() if start is None else start

    def elapsed(self) -> float:
        return time.time() - self.start

    def remaining(self):
        if self.seconds is None:
            return None
        return max(0.0, self.seconds - self.elapsed())

    def expired(self) -> bool:
        return self.seconds is not None and self.elapsed() >= self.seconds

    def check(self, reserve_s: float = 0.0):
        if self.seconds is None:
            return False
        return self.elapsed() + reserve_s >= self.seconds


def effort_from_args(args, start=None):
    cfg = resolve_effort(getattr(args, "effort", "standard"))
    tl = getattr(args, "time_limit_sec", 0.0)
    dl = Deadline(tl if tl and tl > 0 else None, start=start)
    return cfg, dl
