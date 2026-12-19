"""Publish a compact, atomically replaced front snapshot for the optimizer UI.

The optimizer archive stays the source of truth. This module only projects its
current non-dominated subset into JSON; it never changes search behaviour unless
the CLI caller explicitly opts in with ``--feed-out``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from archive_util import front_metrics, front_of  # noqa: E402
from optimizer_constraints import OptimizerConstraints, filter_archive  # noqa: E402


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BASELINE = Path(__file__).resolve().parent / "out" / "baseline.json"


def state_key_for(state, choices) -> str:
    """Must match optimizer_ui.data.state_key_for (the UI's handoff identity)."""

    canonical = json.dumps(
        {
            "nodes": sorted(int(node) for node in state),
            "choices": sorted([int(node), int(choice)] for node, choice in choices),
        },
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return "state:" + hashlib.sha1(canonical.encode("ascii")).hexdigest()[:20]


def build_feed(
    archive,
    F0: float,
    E0: float,
    *,
    status: str = "running",
    phase: str | None = None,
    generation: int | None = None,
    elapsed_s: float | None = None,
    context: dict | None = None,
    constraints: OptimizerConstraints | None = None,
    item_set: dict | None = None,
) -> dict:
    """Project an in-memory archive into the versioned front-feed payload.

    With active user constraints (EHP range / mandatory nodes) only archive
    states satisfying them are published, so the panel's scatter mirrors what
    the constrained search may actually accept.
    """
    if constraints is not None and constraints.active():
        archive = filter_archive(archive, constraints)

    front = front_of(archive)
    metrics = front_metrics(front, F0, E0)
    knee = int(metrics["knee"])
    knee_utopia = int(metrics["knee_utopia"])
    baseline_dominators = set(metrics["baseline_dominators"])
    rows = []
    for idx, (F, E, state) in enumerate(front):
        result = archive[state]
        meta = result.meta
        choices = tuple((int(node), int(choice)) for node, choice in getattr(result, "choices", ()))
        labels: list[str] = []
        if idx == knee:
            labels.append("Knee")
        if idx == knee_utopia:
            labels.append("KneeUtopia")
        if idx == 0:
            labels.append("maxEHP")
        if idx == len(front) - 1:
            labels.append("maxDPS")
        if idx in baseline_dominators:
            labels.append("BaselineDominator")
        label = (" " + " ".join(labels)) if labels else ""
        title = f"Pareto {idx:02d}{label} DPS {F:.0f} EHP {E:.0f}"
        rows.append(
            {
                "idx": idx,
                "state_key": state_key_for(state, choices),
                "title": title,
                "F": round(float(F), 4),
                "E": round(float(E), 4),
                "F_norm": round(float(F) / F0, 6),
                "E_norm": round(float(E) / E0, 6),
                "Str": meta.str_,
                "Dex": meta.dex,
                "Int": meta.int_,
                "ReqStr": meta.req_str,
                "ReqDex": meta.req_dex,
                "ReqInt": meta.req_int,
                "SpiritUnreserved": meta.spirit,
                "ManaUnreserved": meta.mana,
                "LifeUnreserved": meta.life,
                "nAttr": len(choices),
                "knee_chord": idx == knee,
                "knee_utopia": idx == knee_utopia,
                "baseline_dominator": idx in baseline_dominators,
                "feasible": bool(getattr(result, "feasible", True)),
                "nodes": sorted(int(node) for node in state),
                "choices": [[int(node), int(choice)] for node, choice in choices],
            }
        )

    payload = {
        "schema": "optimizer-feed/v1",
        "status": status,
        "phase": phase,
        "generation": int(generation if generation is not None else time.time_ns()),
        "updatedAt": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "elapsed_s": elapsed_s,
        "baseline": {"F0": float(F0), "E0": float(E0)},
        "context": dict(context or {}),
        "summary": {
            "front_size": len(front),
            "archive_size": len(archive),
            "hv": metrics["hv"],
            "knee_idx": knee,
            "knee_utopia_idx": knee_utopia,
        },
        "points": rows,
    }
    # Item-set-scoped fronts carry their owner explicitly.  Older unscoped
    # feeds keep the original shape (the UI treats absence as legacy).
    if item_set is not None:
        payload["itemSet"] = dict(item_set)
    if constraints is not None:
        payload["constraints"] = constraints.to_dict()
    return payload


class FeedWriter:
    """Throttled atomic writer used by long-running optimizer entrypoints."""

    def __init__(
        self,
        path: str | os.PathLike,
        F0: float,
        E0: float,
        *,
        context: dict | None = None,
        min_interval_s: float = 0.0,
        constraints: OptimizerConstraints | None = None,
        item_set: dict | None = None,
    ) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.F0 = float(F0)
        self.E0 = float(E0)
        self.context = dict(context or {})
        self.min_interval_s = float(min_interval_s)
        self.constraints = constraints
        self.item_set = dict(item_set) if item_set is not None else None
        self._started = time.monotonic()
        self._last_publish: float | None = None
        self.generation = 0

    def publish(self, archive, *, status: str = "running", phase: str | None = None, force: bool = False) -> bool:
        now = time.monotonic()
        if not force and self._last_publish is not None and now - self._last_publish < self.min_interval_s:
            return False
        self.generation += 1
        payload = build_feed(
            archive,
            self.F0,
            self.E0,
            status=status,
            phase=phase,
            generation=self.generation,
            elapsed_s=now - self._started,
            context=self.context,
            constraints=self.constraints,
            item_set=self.item_set,
        )
        temp_path = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
        temp_path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        os.replace(temp_path, self.path)
        self._last_publish = now
        return True


def _main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Project an optimizer archive into a compact live front JSON.")
    parser.add_argument("--archive", required=True, help="Archive .pkl/.pickle or .json")
    parser.add_argument("--out", required=True, help="Destination optimizer-feed JSON")
    parser.add_argument("--baseline", default=str(DEFAULT_BASELINE), help="baseline.json with F0/E0")
    parser.add_argument("--status", default="finished")
    args = parser.parse_args(argv)

    from archive_util import load_archive

    baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
    archive = load_archive(args.archive)
    writer = FeedWriter(args.out, float(baseline["F0"]), float(baseline["E0"]))
    writer.publish(archive, status=args.status, phase="exported", force=True)
    print(f"wrote {writer.path} from {len(archive)} archive states", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
