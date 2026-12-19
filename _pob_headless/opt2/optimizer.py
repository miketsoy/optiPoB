"""Multi-objective passive tree optimizer (weighted-sum sweep + drop/refill exchange).

Constraint-aware version (v2): every evaluated allocated set goes through the
AttributeSolver in pool.EvalPool (Str/Dex/Int requirements met, leftover in
Strength).  Infeasible partial states get a large penalty in the guidance value;
only FEASIBLE full states are recorded in the archive.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import faulthandler

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from treecore import Tree, ROOT, load_seed_states
from pool import EvalPool, DEFAULT_BUILD, EvalResult
from freeze import FreezePolicy
from archive_util import result_to_record, result_from_record, load_archive_file, save_archive_file, front_of
from optimizer_constraints import (
    OptimizerConstraints, ConstraintsError, load_constraints, constraints_path,
    repair_state, try_reload_constraints,
)

OUT = os.path.join(ROOT, "_pob_headless", "opt2", "out")

# Guidance value = objective - INFEAS_WEIGHT * penalty for infeasible states.
# 1 unit of penalty = 1 attribute point short (or 1 unreserved point short).
# 100 makes any feasible state beat any infeasible one.
INFEAS_WEIGHT = 100.0
# EHP-range guidance penalty: normalised E0-units per EHP outside [ehp_min, ehp_max].
# A state 1% of E0 outside the range loses ~1.0 of guidance score (score range is 0..1).
EHP_VIOLATION_WEIGHT = 100.0


class Optimizer:
    def __init__(self, tree: Tree, pool: EvalPool, screen: dict, lam: float,
                 max_depth: int = 10, topk: int = 500, trial_max_cost: int = 6,
                 goal_nodes: int | None = None, constraints: OptimizerConstraints | None = None):
        self.t = tree
        self.pool = pool
        self.lam = lam
        self.max_depth = max_depth
        self.topk = topk
        self.trial_max_cost = trial_max_cost
        # includes free ClassStart; goal_nodes override enables other passive budgets
        # (e.g. level 80 -> 103 passives -> goal_nodes 104).
        self.goal_nodes = len(tree.base) if goal_nodes is None else int(goal_nodes)
        self.freeze = FreezePolicy()
        self.archive: dict[frozenset, EvalResult] = {}
        self.recorded = set()
        self.best_state = None
        self.best_score = -1e18
        self.deadline = None   # optional effort.Deadline; loops stop between iterations
        self.keystone_quota = 0  # >0: candidates targeting a Keystone bypass the topk cut
        # static standalone prior per node from screening (baseline deltas)
        self.prior = [0.0] * (max(tree.nodes) + 1)
        for k, v in screen["singles"].items():
            i = int(k)
            self.prior[i] = lam * v[0] / tree.F0 + (1 - lam) * v[1] / tree.E0
        # User constraints shared with the in-PoB panel.  Empty = old behaviour.
        self.constraints = constraints or OptimizerConstraints()
        self.mandatory = self.constraints.mandatory_nodes

    # ---------- scalar objective ----------
    def score(self, F, E):
        return self.lam * F / self.t.F0 + (1 - self.lam) * E / self.t.E0

    def value(self, r: EvalResult):
        v = self.score(r.F, r.E)
        if not r.feasible:
            v -= INFEAS_WEIGHT * (r.penalty if r.penalty > 0 else 1.0)
        if self.constraints.ehp_min is not None or self.constraints.ehp_max is not None:
            v -= EHP_VIOLATION_WEIGHT * self.constraints.ehp_violation(r.E) / self.t.E0
        return v

    # ---------- user constraints ----------
    def constraint_ok(self, state, r: EvalResult) -> bool:
        return self.constraints.ehp_ok(r.E) and self.constraints.state_ok(state)

    def removal_candidates(self, state, max_cost):
        """Safe removal moves that never touch a mandatory node."""
        rc = self.t.removal_candidates(state, max_cost)
        if self.mandatory:
            rc = {R: causes for R, causes in rc.items() if R.isdisjoint(self.mandatory)}
        return rc

    def _mandatory_candidates(self, state, cands, missing):
        """Keep candidates that add a missing mandatory node and still fit the budget."""
        out = []
        for c in cands:
            child = state | c["set"]
            if not (c["set"] & missing):
                continue
            if len(missing - child) > self.goal_nodes - len(child):
                continue
            out.append(c)
        return out

    def deeper_candidates_for_fill(self, state, free):
        """Longer BFS candidates, used only when a mandatory node is farther than max_depth."""
        return self.t.add_candidates(state, free, max_cost=free)

    def repair_seed(self, seed):
        """Return a goal-size connected seed that includes all mandatory nodes."""
        seed = frozenset(seed)
        goal = self.goal_nodes
        if self.mandatory and not self.mandatory <= seed:
            seed = repair_state(self.t, seed, self.mandatory, goal)
        if len(seed) < goal:
            seed = self.greedy_fill_many([seed])[0][0]
        if len(seed) > goal:
            raise ConstraintsError(f"seed has {len(seed)} nodes, goal is {goal}")
        return seed

    # ---------- archive ----------
    def record(self, res):
        for st, r in res.items():
            if len(st) == self.goal_nodes and r.feasible and self.constraint_ok(st, r):
                ok, _ = self.freeze.check(st, self.t, self.mandatory & self.t.socket_ids)
                if ok and st not in self.archive:
                    self.archive[st] = r
                if st not in self.recorded:
                    self.recorded.add(st)

    def load_archive(self, path):
        if not os.path.exists(path):
            return
        arc = load_archive_file(path)
        for st, r in arc.items():
            if len(st) == self.goal_nodes and r.feasible:
                if st not in self.archive:
                    self.archive[st] = r
                self.pool.adopt(st, r)

    def save_archive(self, path, front_only=False):
        if front_only:
            items = [result_to_record(st, self.archive[st]) for _F, _E, st in self.pareto_archive()]
        else:
            items = [result_to_record(st, r) for st, r in self.archive.items()]
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f)
        os.replace(tmp, path)

    def pareto_archive(self):
        """Non-dominated subset of the archive, sorted by F ascending."""
        return front_of(self.archive)

    # ---------- candidate generation hook (overridden by MacroOptimizer) ----------
    def candidates_for_fill(self, st, free):
        """Default: plain BFS shortest paths (depth <= max_depth, cost <= free)."""
        cands = self.t.add_candidates(st, min(self.max_depth, free), max_cost=free)
        if not cands:
            cands = self.t.add_candidates(st, free, max_cost=free)
        return cands

    def select_topk(self, cands):
        """Take the topk best-ranked candidates; optional Keystone quota (plan 2.3)."""
        if self.keystone_quota > 0:
            ks = [c for c in cands
                  if any(x in self.t.keystone_ids for x in c.get("targets", ()))]
            ks = ks[:self.keystone_quota]
            ks_sets = {c["set"] for c in ks}
            rest = [c for c in cands if c["set"] not in ks_sets]
            return ks + rest[:max(0, self.topk - len(ks))]
        return cands[:self.topk]

    # ---------- greedy fill of one or several partial states in parallel ----------
    def greedy_fill_many(self, trials, log_prefix=""):
        t = self.t
        states = list(trials)
        n = len(states)
        goal = self.goal_nodes
        rounds = 0
        evals_before = self.pool.stats.evals
        hits_before = self.pool.stats.cache_hits
        while True:
            todo = [i for i in range(n) if len(states[i]) < goal]
            if not todo:
                break
            rounds += 1
            child_info = {}
            cand_maps = {}
            for i in todo:
                st = states[i]
                free = goal - len(st)
                cands = self.candidates_for_fill(st, free)
                missing = self.mandatory - st
                if missing:
                    cands = self._mandatory_candidates(st, cands, missing)
                    if not cands:
                        # The nearest mandatory node may be farther than max_depth.
                        cands = self._mandatory_candidates(st, self.deeper_candidates_for_fill(st, free), missing)
                    if not cands:
                        names = ", ".join(f"{n} ({t.name(n)})" for n in sorted(missing))
                        raise ConstraintsError(f"mandatory nodes cannot be reached within the point budget: {names}")
                if not cands:
                    raise RuntimeError("no candidate to fill")
                if len(cands) > self.topk:
                    for c in cands:
                        c["prior"] = sum(self.prior[x] for x in c["set"]) / c["cost"]
                    cands.sort(key=lambda c: (-c["prior"], c["target"]))
                    cands = self.select_topk(cands)
                cm = {}
                for c in cands:
                    child = st | c["set"]
                    cm[child] = (c["cost"], c["target"])
                    if child not in child_info:
                        child_info[child] = child
                cand_maps[i] = cm
            print(f"     fill-round {rounds} todo={len(todo)} children={len(child_info)}", flush=True)
            res = self.pool.evaluate(child_info.keys())
            print(f"     fill-round {rounds} evaluated {len(res)}", flush=True)
            self.record(res)
            for i in todo:
                st = states[i]
                r0 = res.get(st)
                if r0 is None:
                    r0 = self.pool.evaluate([st])[st]
                    self.record({st: r0})
                base_s = self.value(r0)
                best = None
                for child, (cost, target) in cand_maps[i].items():
                    r = res[child]
                    gain = self.value(r) - base_s
                    ratio = gain / cost
                    key = (ratio, gain, -target)
                    if best is None or key > best[0]:
                        best = (key, child, cost, target, gain)
                if best is None:
                    raise RuntimeError("no candidate to fill")
                states[i] = best[1]
        finals = []
        for st in states:
            r = self.pool.evaluate([st])[st]
            self.record({st: r})
            finals.append((st, self.value(r)))
        self.last_fill_stats = (rounds, self.pool.stats.evals - evals_before, self.pool.stats.cache_hits - hits_before)
        return finals

    # ---------- one lambda: drop/refill local exchange ----------
    def optimize(self, seed, max_iters=8, top_removals=8, max_kick=12, verbose=True):
        t = self.t
        seed = self.repair_seed(seed)
        res = self.pool.evaluate([seed])
        self.record(res)
        cur = seed
        cur_s = self.value(res[seed])
        assert len(cur) == self.goal_nodes and t.is_connected(cur), "bad seed"
        assert res[seed].feasible, f"seed infeasible: {res[seed].reasons}"
        history = []
        for it in range(1, max_iters + 1):
            if self.deadline is not None and self.deadline.expired():
                if verbose: print("  deadline reached", flush=True)
                break
            rc = self.removal_candidates(cur, max_kick)
            if not rc:
                if verbose: print("  no removal candidates", flush=True)
                break
            rem_states = [cur - R for R in rc]
            rvals = self.pool.evaluate(rem_states)
            self.record(rvals)
            ranked = []
            for R, causes in rc.items():
                rs = cur - R
                loss = cur_s - self.value(rvals[rs])
                ranked.append((loss / len(R), loss, len(R), R, causes))
            ranked.sort(key=lambda x: (x[0], x[1], len(x[3])))
            cheap = [x for x in ranked if x[2] <= self.trial_max_cost]
            if not cheap: cheap = ranked
            chosen = cheap[:top_removals]
            trials = [cur - x[3] for x in chosen]
            if verbose:
                print(f"  iter {it}: state_score={cur_s:.6f} removal_cands={len(rc)} cheap={len(cheap)} trials={len(trials)}", flush=True)
                for per, loss, cost, R, causes in chosen[:5]:
                    label = ",".join(t.name(v) if k == "node" else f"wheel:{v}" for k, v in causes[:2])
                    print(f"     trial cost={cost:2d} loss/point={per:9.5f} loss={loss:9.3f} [{label}]", flush=True)
            finals = self.greedy_fill_many(trials)
            if verbose:
                print(f"     greedy_fill: rounds={self.last_fill_stats[0]} evals={self.last_fill_stats[1]} cache_hits={self.last_fill_stats[2]} finals={len(finals)}", flush=True)
            best = max(finals, key=lambda x: x[1])
            best_ok = False
            if best[1] > cur_s + 1e-9:
                rb = self.pool.evaluate([best[0]])[best[0]]
                best_ok = self.constraint_ok(best[0], rb)
            if best_ok:
                history.append((it, best[1], len(trials)))
                cur, cur_s = best
                if verbose:
                    print(f"  ACCEPT iter {it}: -> score={cur_s:.6f} used={t.count(cur)}", flush=True)
                continue
            else:
                if verbose: print(f"  stop: best final {best[1]:.6f} <= current {cur_s:.6f}", flush=True)
                break
        return cur, cur_s, history

    def pick_front_for_archive(self):
        return self.pareto_archive()


def load_screen(path=None):
    """Surrogate prior.  Prefer the constrained re-scan (plan §2.3); fall back to
    the old all-Strength screen.json when it is absent."""
    if path:
        return json.load(open(path, encoding="utf-8"))
    p = os.path.join(OUT, "screen_constrained.json")
    if not os.path.exists(p):
        p = os.path.join(OUT, "screen.json")
    return json.load(open(p, encoding="utf-8"))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--lambdas", default="0.02,0.06,0.12,0.2,0.3,0.4,0.5,0.6,0.7,0.8,0.9,0.97")
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--topk", type=int, default=500)
    ap.add_argument("--max-depth", type=int, default=10)
    ap.add_argument("--trial-max-cost", type=int, default=6)
    ap.add_argument("--max-iters", type=int, default=8)
    ap.add_argument("--top-removals", type=int, default=8)
    ap.add_argument("--max-kick", type=int, default=12)
    ap.add_argument("--tag", default="run1")
    ap.add_argument("--archive-in", default="")
    ap.add_argument("--seed-extra", default="")
    ap.add_argument("--seed-mode", default="best", choices=["best", "dps", "ehp", "all"])
    ap.add_argument("--only-lambda", type=float, default=None)
    ap.add_argument("--seed-json", default="", help="optional JSON file: {name: [node ids]}")
    args = ap.parse_args(argv)
    os.makedirs(OUT, exist_ok=True)
    t = Tree()
    screen = load_screen()
    constraints = load_constraints(constraints_path(), t)
    seeds = load_seed_states(t)
    extra_path = os.path.join(OUT, "seeds.json")
    if os.path.exists(extra_path):
        for name, ids in json.load(open(extra_path, encoding="utf-8")).items():
            seeds[name] = frozenset(ids)
    if args.seed_json and os.path.exists(args.seed_json):
        for name, ids in json.load(open(args.seed_json, encoding="utf-8")).items():
            seeds[name] = frozenset(ids)
    lams = [float(args.only_lambda)] if args.only_lambda is not None else [float(x) for x in args.lambdas.split(",")]
    archive_path = os.path.join(OUT, f"archive_{args.tag}.json")
    log_path = os.path.join(OUT, f"opt_{args.tag}.log")
    logf = open(log_path, "a", encoding="utf-8")

    def log(msg):
        print(msg, flush=True)
        logf.write(msg + "\n"); logf.flush()

    t0 = time.time()
    log(f"=== optimizer(constrained) tag={args.tag} lambdas={lams} workers={args.workers} topk={args.topk} max_iters={args.max_iters} top_removals={args.top_removals} max_kick={args.max_kick} trial_max_cost={args.trial_max_cost}")
    log(f"constraints: {constraints.describe()} ({constraints.path})")
    faulthandler.dump_traceback_later(120, repeat=True)
    pool = EvalPool(set(t.base), build_path=DEFAULT_BUILD, workers=args.workers, mode="split", attr_ids=t.attr_ids)
    log(f"pool ready {pool.startup_s:.1f}s {pool.pool[0].ready_line}")
    all_arch = {}
    if args.archive_in and os.path.exists(args.archive_in):
        all_arch = load_archive_file(args.archive_in)
        for st, r in all_arch.items():
            pool.adopt(st, r)
        log(f"merged archive-in: {len(all_arch)} feasible states")
    # Evaluate seeds
    seed_eval = pool.evaluate(list(seeds.values()))
    for k, v in seeds.items():
        rr = seed_eval[v]
        log(f"seed {k}: F={rr.F:.1f} E={rr.E:.1f} feasible={rr.feasible} Str/Dex/Int={rr.meta.str_:.0f}/{rr.meta.dex:.0f}/{rr.meta.int_:.0f} req={rr.meta.req_str:.0f}/{rr.meta.req_dex:.0f}/{rr.meta.req_int:.0f} reasons={rr.reasons[:2]}")

    results = []
    for lam in lams:
        opt = Optimizer(t, pool, screen, lam, max_depth=args.max_depth, topk=args.topk, trial_max_cost=args.trial_max_cost,
                        constraints=constraints)
        # warm archive: reuse archive-in + the current global front as archive entries
        for st, r in all_arch.items():
            if constraints.result_ok(st, r):
                opt.archive[st] = r
        seed_candidates = [(k, v) for k, v in seeds.items()
                           if seed_eval[v].feasible and constraints.ehp_ok(seed_eval[v].E)]
        if args.seed_mode == "dps": seed_candidates = [("dps_75_25", seeds["dps_75_25"])] if seed_eval[seeds["dps_75_25"]].feasible else []
        elif args.seed_mode == "ehp": seed_candidates = [("ehp_40_60", seeds["ehp_40_60"])] if seed_eval[seeds["ehp_40_60"]].feasible else []
        if args.seed_mode == "best" and opt.archive:
            best_st = max(opt.archive, key=lambda s: opt.value(opt.archive[s]))
            seed_candidates.append(("archive_best", best_st))
        elif args.seed_mode == "all":
            seed_candidates = seed_candidates[:1]
        if not seed_candidates:
            log(f"lambda={lam}: no feasible seed, skipped")
            continue
        seed_name, seed = max(seed_candidates, key=lambda kv: opt.value(pool.evaluate([kv[1]])[kv[1]]))
        log(f"\n=== lambda={lam} seed={seed_name} seed_score={opt.value(pool.evaluate([seed])[seed]):.6f}")
        ts = time.time()
        cur, cur_s, hist = opt.optimize(seed, max_iters=args.max_iters, top_removals=args.top_removals,
                                        max_kick=args.max_kick, verbose=True)
        dt = time.time() - ts
        for st, r in opt.archive.items():
            all_arch[st] = r
        front = opt.pareto_archive()
        rc = pool.evaluate([cur])[cur]
        log(f"=== lambda={lam} DONE in {dt:.1f}s score={cur_s:.6f} F={rc.F:.3f} E={rc.E:.3f} feasible={rc.feasible} iters={len(hist)} archive={len(opt.archive)} front={len(front)}")
        save_archive_file(archive_path, all_arch)
        results.append({"lambda": lam, "seed": seed_name, "score": cur_s, "F": rc.F, "E": rc.E,
                        "seconds": dt, "iters": len(hist)})
        log("  global archive: " + str(len(all_arch)) + " " + pool.stats.summary())
        logf.flush()
    log(f"\n=== ALL DONE wall={time.time()-t0:.1f}s {pool.stats.summary()}")
    front = front_of(all_arch)
    log(f"GLOBAL pareto front points: {len(front)}")
    for k, (F, E, s) in enumerate(front):
        log(f"  FRONT {k}: F={F:.3f} E={E:.3f} F/F0={F/t.F0:.4f} E/E0={E/t.E0:.4f}")
    with open(os.path.join(OUT, f"summary_{args.tag}.json"), "w", encoding="utf-8") as f:
        json.dump({"results": results, "wall_s": time.time() - t0, "stats": pool.stats.summary(),
                   "front_size": len(front), "archive_size": len(all_arch)}, f, indent=1)
    pool.close()
    logf.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
