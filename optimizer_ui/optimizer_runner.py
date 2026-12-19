"""Item-set-scoped optimizer runner launched by the in-PoB optimizer panel.

One process = one item set.  It reads the request JSON written by
Modules/OptimizerBridge.lua (the full build snapshot with the selected item set
active), re-evaluates a compact warm-start set with that snapshot, runs a short
constraint-aware drop/refill search, and publishes only to the selected item
set's own live_front.json.  It never touches PoB's state or other sets' files.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import subprocess
import sys
import time
import traceback
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OPT2 = ROOT / "_pob_headless" / "opt2"
OUT = OPT2 / "out"
RUNS_DIR = OUT / "item_sets"
RUN_SCHEMA = "optimizer-run-state/v1"
REQUEST_SCHEMA = "optimizer-run-request/v1"
DEFAULT_SEED_ARCHIVES = (
    "epslns3_man_s12645.pkl",
    "epslns2_man_s12645.pkl",
    "archive_macro2.pkl",
)
# Sweep both extremes first so a constrained run can move into an EHP range
# even when every inherited seed is on the other side of it.
DEFAULT_LAMBDAS = (0.05, 0.95, 0.20, 0.80, 0.35, 0.65, 0.50)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def atomic_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)


def write_state(run_dir: Path, status: str, phase: str = "", **extra) -> None:
    payload = {"schema": RUN_SCHEMA, "status": status, "phase": phase,
               "pid": os.getpid(), "updatedAt": _now()}
    payload.update(extra)
    atomic_json(run_dir / "run_state.json", payload)


def console_python() -> str:
    """pythonw cannot be used as the worker interpreter (needs working pipes)."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        cand = exe.with_name("python.exe")
        if cand.exists():
            return str(cand)
    return str(exe)


def derive_allstr_xml(xml: str, attr_ids: list[int], item_set_id: int) -> str:
    """Make the active spec use all attribute nodes as Strength for the solver.

    The worker assumes Strength is the baseline choice and then switches the
    minimum number of nodes to Dex/Int.  Item-set membership and every other
    build input stay exactly as captured from PoB.
    """
    # The snapshot normally already has this set active; make the request
    # self-contained for direct CLI/test invocations too.
    xml = re.sub(r'(<Items\b[^>]*\bactiveItemSet=")[^"]*(")', lambda m: m.group(1) + str(item_set_id) + m.group(2), xml, count=1)
    override = '<AttributeOverride dexNodes="" intNodes="" strNodes="' + ",".join(map(str, attr_ids)) + '" />'
    xml, count = re.subn(r'<AttributeOverride[^>]*/>', override, xml)
    if count == 0:
        raise ValueError("snapshot has no AttributeOverride in its specs")
    return xml


def active_spec_nodes(xml: str) -> frozenset:
    root = ET.fromstring(xml)
    tree = root.find("Tree")
    specs = tree.findall("Spec") if tree is not None else []
    if not specs:
        raise ValueError("snapshot has no Tree/Spec")
    try:
        index = int(tree.attrib.get("activeSpec", "1"))
    except ValueError:
        index = 1
    spec = specs[max(0, min(index - 1, len(specs) - 1))]
    return frozenset(int(x) for x in spec.attrib.get("nodes", "").split(",") if x)


def parse_baseline_probe(output: str) -> dict:
    for line in output.splitlines():
        marker = "OPT_BASELINE_JSON "
        if marker in line:
            return json.loads(line.split(marker, 1)[1])
    raise RuntimeError("baseline probe printed no OPT_BASELINE_JSON line")


def probe_baseline(python: str, build_path: Path, timeout: float = 120.0) -> dict:
    cmd = [python, str(ROOT / "_pob_headless" / "run_pob.py"),
           str(ROOT / "_pob_headless" / "HeadlessWrapper.lua"),
           str(ROOT / "optimizer_ui" / "baseline_probe.lua"), str(build_path)]
    kwargs = {"cwd": str(ROOT), "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT,
              "text": True, "encoding": "utf-8", "errors": "replace", "timeout": timeout}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(cmd, **kwargs)
    if proc.returncode != 0:
        raise RuntimeError(f"baseline probe failed ({proc.returncode}): {proc.stdout[-1200:]}")
    return parse_baseline_probe(proc.stdout)


def _source_archive_path(name: str | None = None) -> Path | None:
    names = (name,) if name else DEFAULT_SEED_ARCHIVES
    for item in names:
        p = Path(item)
        if not p.is_absolute():
            p = OUT / item
        if p.is_file():
            return p
    return None


def collect_seed_states(tree, goal_nodes: int, mandatory: frozenset,
                        previous_archive: dict | None, source_archive: dict | None):
    """Compact warm start: old front + previous set archive + current tree.

    All worlds are expressed as allocated node sets; old objective values are
    ignored and the seeds are re-evaluated for the current item set.
    """
    from archive_util import front_of
    from optimizer_constraints import repair_state
    seed_states = set()
    seen = set()

    def add(st):
        st = frozenset(st)
        if st in seen or len(st) != goal_nodes:
            return
        seen.add(st)
        if mandatory and not mandatory <= st:
            try:
                st = repair_state(tree, st, mandatory, goal_nodes)
            except Exception:
                return
        if len(st) == goal_nodes and tree.is_connected(st):
            seed_states.add(st)

    add(tree.base)
    if previous_archive:
        # The archive produced by earlier runs for this item set is already
        # the most relevant population; keep the best 300 by the old score.
        def prev_key(item):
            _st, _r = item
            return float(_r.F) + float(_r.E)
        for _st, _r in sorted(previous_archive.items(), key=prev_key, reverse=True)[:300]:
            add(_st)
    if source_archive:
        # The global front is broad in EHP and remains a good structural seed
        # even after equipment changes; old F/E values are deliberately ignored.
        for _F, _E, st in front_of(source_archive):
            add(st)
    return seed_states


def run_request(req: dict, *, workers: int | None = None, time_limit: float | None = None,
                seed_archive: str | None = None, lambdas: tuple[float, ...] = DEFAULT_LAMBDAS) -> dict:
    """Run the compact recalculation; returns the final run-state payload."""
    started_wall = time.time()
    item_set_id = int(req.get("itemSetId"))
    run_dir = Path(req.get("runDir") or (RUNS_DIR / f"set_{item_set_id}"))
    run_dir.mkdir(parents=True, exist_ok=True)
    feed_path = run_dir / "live_front.json"
    xml = req["xml"]
    original_path = run_dir / "build_original.xml"
    original_path.write_text(xml, encoding="utf-8")
    workers = int(workers or req.get("workers") or 12)
    time_limit = float(time_limit if time_limit is not None else req.get("timeLimitSec", 22.0))
    effort_name = str(req.get("effort") or "quick")
    title = str(req.get("itemSetTitle") or "")
    build_name = str(req.get("buildName") or "")
    python = console_python()
    # Worker.__init__ uses sys.executable at runtime.
    if python != sys.executable:
        sys.executable = python

    sys.path.insert(0, str(OPT2))
    from archive_util import front_of, front_metrics, load_archive, save_archive
    from constraints import Thresholds
    from effort import Deadline, resolve_effort
    from live_feed import FeedWriter
    from optimizer import Optimizer, load_screen
    from optimizer_constraints import (
        ConstraintsError, OptimizerConstraints, constraints_path, ehp_filter_archive, load_constraints,
    )
    from pool import EvalPool
    from treecore import Tree

    write_state(run_dir, "starting", "reading snapshot", itemSetId=item_set_id, itemSetTitle=title,
                buildName=build_name, startedAt=_now())
    print(f"=== optimizer run item set {item_set_id} ({title}) {_now()} ===", flush=True)

    # The request carries the constraints path so tests/temp environments work.
    cpath = req.get("constraintsPath") or constraints_path()
    tree = Tree()
    constraints = load_constraints(cpath, tree)
    print("constraints:", constraints.describe(), "path:", cpath, flush=True)

    baseline = probe_baseline(python, original_path)
    actual_id = int(baseline.get("activeItemSetId") or 0)
    if actual_id and actual_id != item_set_id:
        print(f"WARNING: probe activeItemSetId={actual_id}, request={item_set_id}", flush=True)
    title = str(req.get("itemSetTitle") or baseline.get("title") or title)
    F0 = float(baseline.get("F") or 0.0)
    E0 = float(baseline.get("E") or 0.0)
    if not (F0 > 0): F0 = 1.0
    if not (E0 > 0): E0 = 1.0
    thr = Thresholds(
        spirit=min(0.0, float(baseline.get("SpiritUnreserved") or 0.0)),
        mana=min(0.0, float(baseline.get("ManaUnreserved") or 0.0)),
        life=min(0.0, float(baseline.get("LifeUnreserved") or 0.0)),
    )
    print(f"baseline: F={F0:.4f} E={E0:.4f} title={title!r} thresholds={thr}", flush=True)

    # Replace the graph-defined seed with the tree actually loaded in PoB.
    base = active_spec_nodes(xml)
    unknown = sorted(n for n in base if n not in tree.nodes)
    if unknown:
        raise ValueError(f"snapshot tree has nodes unknown to optimizer graph: {unknown[:8]}")
    goal_nodes = len(base)
    tree.base = base
    tree.budget = goal_nodes - 1
    tree.goal_size = sum(1 for i in base if i != tree.start)
    tree.F0, tree.E0 = F0, E0

    allstr_path = run_dir / "build_allstr.xml"
    allstr_path.write_text(derive_allstr_xml(xml, sorted(tree.attr_ids), item_set_id), encoding="utf-8")

    # Previous archive for this exact item set (optional warm continuation).
    prev_path = run_dir / "archive.pkl"
    previous_archive = None
    if prev_path.exists():
        try:
            previous_archive = load_archive(str(prev_path))
            print("previous archive:", len(previous_archive), flush=True)
        except Exception as exc:
            print("previous archive unreadable, ignored:", exc, flush=True)
    src_path = _source_archive_path(seed_archive)
    source_archive = None
    if src_path:
        try:
            source_archive = load_archive(str(src_path))
            print("source archive:", src_path.name, len(source_archive), flush=True)
        except Exception as exc:
            print("source archive unreadable, ignored:", exc, flush=True)
    seed_states = collect_seed_states(tree, goal_nodes, constraints.mandatory_nodes,
                                      previous_archive, source_archive)
    if not seed_states:
        raise RuntimeError("no usable seed states for this tree")
    print("seed states:", len(seed_states), flush=True)

    cfg = resolve_effort(effort_name)
    item_meta = {"id": item_set_id, "title": title, "buildName": build_name}
    context = {
        "algorithm": "item_set_quick_recalc", "budget_points": goal_nodes - 1,
        "workers": workers, "effort": cfg.label, "source": "item-set-local",
        "constraints": constraints.describe(), "itemSet": item_meta,
        "baseline_actual": baseline,
    }
    feed = FeedWriter(feed_path, F0, E0, context=context, constraints=constraints, item_set=item_meta)
    # Publish an empty "running" feed first: the panel can immediately replace
    # the old finished badge with the live status for this item set.
    feed.publish({}, status="running", phase="starting workers", force=True)
    write_state(run_dir, "running", "starting workers", itemSetId=item_set_id, itemSetTitle=title,
                buildName=build_name, startedAt=_now(), baseline={"F0": F0, "E0": E0},
                snapshotId=req.get("snapshotId"), workers=workers, effort=cfg.label)

    archive: dict = {}
    summary_tail = {}
    pool = None
    try:
        pool = EvalPool(set(tree.base), build_path=str(allstr_path), workers=workers,
                        attr_ids=tree.attr_ids, thresholds=thr)
        print("pool ready:", round(pool.startup_s, 2), "s", flush=True)
        t_eval = time.time()
        seed_results = pool.evaluate(sorted(seed_states, key=lambda s: len(s)))
        seed_wall = time.time() - t_eval
        archive = {st: r for st, r in seed_results.items() if bool(getattr(r, "feasible", False))}
        print(f"seed evaluation: {len(archive)} feasible / {len(seed_results)} in {seed_wall:.1f}s", flush=True)
        feed.publish(archive, status="running", phase="warm-start evaluated", force=True)
        active_front = front_of(filter_archive_safe(archive, constraints))
        write_state(run_dir, "running", "optimizing", itemSetId=item_set_id, itemSetTitle=title,
                    buildName=build_name, startedAt=_now(), baseline={"F0": F0, "E0": E0},
                    snapshotId=req.get("snapshotId"), workers=workers, effort=cfg.label,
                    archiveSize=len(archive), frontSize=len(active_front))

        # Search time starts after worker startup so the user gets the same
        # improvement budget regardless of machine speed.
        deadline = Deadline(time_limit)
        screen = load_screen()
        history = []
        for lam in lambdas:
            if deadline.expired():
                break
            # An optimization step is not interruptible inside greedy_fill; do
            # not start another step when too little of the budget is left.
            remaining = deadline.remaining()
            if history and remaining is not None and remaining < 2.5:
                print(f"deadline reserve reached (remaining {remaining:.1f}s); stopping sweep", flush=True)
                break
            opt = Optimizer(tree, pool, screen, lam, max_depth=10, topk=cfg.topk,
                            trial_max_cost=6, goal_nodes=goal_nodes, constraints=constraints)
            opt.archive = archive
            opt.deadline = deadline
            eligible = {st: r for st, r in archive.items() if constraints.result_ok(st, r)}
            if eligible:
                seed = max(eligible, key=lambda st: lam * eligible[st].F / F0 + (1 - lam) * eligible[st].E / E0)
            elif archive:
                seed = max(archive, key=lambda st: opt.value(archive[st]))
            else:
                break
            started_lam = time.time()
            try:
                seed_repaired = opt.repair_seed(seed)
                if seed_repaired != seed:
                    rr = pool.evaluate([seed_repaired])[seed_repaired]
                    if rr.feasible: archive[seed_repaired] = rr
                    opt.record({seed_repaired: rr})
                    seed = seed_repaired
                cur, cur_score, changes = opt.optimize(seed, max_iters=4, top_removals=6, max_kick=12, verbose=False)
            except ConstraintsError as exc:
                print(f"lambda {lam}: no feasible seed: {exc}", flush=True)
                continue
            dt = time.time() - started_lam
            if cur in pool.solved:
                rc = pool.solved[cur]
                print(f"lambda {lam:.2f}: F={rc.F:.2f} E={rc.E:.2f} changes={len(changes)} {dt:.1f}s archive={len(archive)}", flush=True)
            fr = front_of(filter_archive_safe(archive, constraints))
            feed.publish(archive, status="running", phase=f"lambda {lam:.2f}: {len(fr)} valid points", force=True)
            history.append({"lambda": lam, "changes": len(changes), "wall_s": round(dt, 2),
                            "archive": len(archive), "valid_front": len(fr)})
            try:
                save_archive(str(prev_path), archive)
            except Exception as exc:
                print("archive save failed:", exc, flush=True)
        summary_tail = {"history": history, "elapsedSearchSec": deadline.elapsed()}
    finally:
        if pool is not None:
            try: pool.close()
            except Exception: pass

    valid_archive = filter_archive_safe(archive, constraints)
    front = front_of(valid_archive)
    feed.publish(archive, status="finished", phase="complete", force=True)
    try:
        save_archive(str(prev_path), archive)
    except Exception as exc:
        print("final archive save failed:", exc, flush=True)
    final_state = write_state(run_dir, "finished", "complete", itemSetId=item_set_id, itemSetTitle=title,
                              buildName=build_name, startedAt=_now(), baseline={"F0": F0, "E0": E0},
                              snapshotId=req.get("snapshotId"), workers=workers, effort=cfg.label,
                              archiveSize=len(archive), frontSize=len(front),
                              wallSec=round(time.time() - started_wall, 2), **summary_tail)
    print(f"DONE front={len(front)} archive={len(archive)} wall={time.time()-started_wall:.1f}s", flush=True)
    return final_state


def filter_archive_safe(archive: dict, constraints: OptimizerConstraints) -> dict:
    if constraints is None or not constraints.active():
        return dict(archive)
    return {st: r for st, r in archive.items()
            if bool(getattr(r, "feasible", True)) and constraints.state_ok(st) and constraints.ehp_ok(r.E)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Item-set-scoped optimizer run for the in-PoB panel.")
    ap.add_argument("--request", required=True, help="request JSON written by OptimizerBridge")
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--time-limit-sec", type=float, default=None)
    ap.add_argument("--seed-archive", default=None)
    args = ap.parse_args(argv)
    req_path = Path(args.request)
    try:
        req = json.loads(req_path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"cannot read optimizer request: {exc}", file=sys.stderr)
        return 2
    item_set_id = int(req.get("itemSetId") or 0)
    run_dir = Path(req.get("runDir") or (RUNS_DIR / f"set_{item_set_id}"))
    run_dir.mkdir(parents=True, exist_ok=True)
    log_path = run_dir / "run.log"
    # pythonw has no valid stdout/stderr; send all imported module prints to a file.
    log = open(log_path, "a", encoding="utf-8", buffering=1)
    exit_code = 0
    try:
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            try:
                run_request(req, workers=args.workers, time_limit=args.time_limit_sec,
                            seed_archive=args.seed_archive)
            except Exception as exc:
                traceback.print_exc()
                print(f"RUN FAILED: {exc}", flush=True)
                write_state(run_dir, "error", "failed", itemSetId=item_set_id,
                            itemSetTitle=req.get("itemSetTitle"), error=str(exc),
                            updatedAt=_now(), startedAt=_now())
                exit_code = 1
    finally:
        log.close()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
