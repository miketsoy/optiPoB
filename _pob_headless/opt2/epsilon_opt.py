"""Epsilon-constraint refinement: maximize FullDPS subject to TotalEHP >= T
and all Constraints (AttributeSolver assignment is part of each evaluation).

Starts from the best FullDPS feasible archive state with E >= T, then applies
drop/refill local exchanges.  Guidance score additionally penalises infeasible
partial states via Optimizer.value.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from treecore import Tree, ROOT, load_seed_states
from pool import EvalPool, DEFAULT_BUILD
from optimizer import Optimizer, OUT, load_screen
from archive_util import load_archive_file, save_archive_file, front_of
from optimizer_constraints import load_constraints, constraints_path

PENALTY = 50.0  # normalized (E0) units per EHP below target


class EpsOptimizer(Optimizer):
    def __init__(self, tree, pool, screen, target, max_depth=10, topk=400, trial_max_cost=6, goal_nodes=None,
                 constraints=None):
        super().__init__(tree, pool, screen, 0.5, max_depth=max_depth, topk=topk, trial_max_cost=trial_max_cost,
                         goal_nodes=goal_nodes, constraints=constraints)
        self.target = float(target)

    def score(self, F, E):
        return F / self.t.F0 - PENALTY * max(0.0, self.target - E) / self.t.E0

    def optimize_eps(self, seed, max_iters=12, top_removals=8, max_kick=12, verbose=True):
        t = self.t
        seed = self.repair_seed(seed)
        res = self.pool.evaluate([seed]); self.record(res)
        cur = seed
        r0 = res[seed]
        curF, curE = r0.F, r0.E
        if not r0.feasible:
            if verbose: print(f"  seed INFEASIBLE: {r0.reasons[:3]}", flush=True)
            return cur, curF, curE, 0
        if curE < self.target - 1e-6:
            if verbose: print(f"  seed infeasible E={curE:.1f} < T={self.target}", flush=True)
        hist = 0
        for it in range(1, max_iters + 1):
            if self.deadline is not None and self.deadline.expired():
                if verbose: print("  deadline reached", flush=True)
                break
            rc = self.removal_candidates(cur, max_kick)
            if not rc: break
            rvals = self.pool.evaluate([cur - R for R in rc]); self.record(rvals)
            ranked = []
            for R, causes in rc.items():
                F, E = rvals[cur - R].F, rvals[cur - R].E
                lossF = curF - F
                ranked.append((lossF / len(R), lossF, len(R), R, causes))
            ranked.sort(key=lambda x: (x[0], x[1], len(x[3])))
            cheap = [x for x in ranked if x[2] <= self.trial_max_cost]
            if not cheap: cheap = ranked
            chosen = cheap[:top_removals]
            trials = [cur - x[3] for x in chosen]
            if verbose:
                print(f"  iter {it}: F={curF:.3f} E={curE:.3f} T={self.target:.0f} rem={len(rc)} trials={len(trials)}", flush=True)
                for per, loss, cost, R, causes in chosen[:4]:
                    label = ",".join(t.name(v) if k == "node" else f"wheel:{v}" for k, v in causes[:2])
                    print(f"     trial cost={cost:2d} dF/point={per:8.3f} dF={loss:8.2f} [{label}]", flush=True)
            finals = self.greedy_fill_many(trials)
            vals = self.pool.evaluate([st for st, _ in finals]); self.record(vals)
            feas = [(st, vals[st].F, vals[st].E) for st, _s in finals
                    if vals[st].feasible and vals[st].E >= self.target - 1e-6
                    and self.constraint_ok(st, vals[st])]
            if verbose:
                allbest = max(finals, key=lambda x: x[1])
                print(f"     finals={len(finals)} feasible={len(feas)} bestS={allbest[1]:.4f} bestFfeas={(max(feas,key=lambda x:x[1])[1] if feas else float('nan')):.2f}", flush=True)
            if feas:
                best = max(feas, key=lambda x: x[1])
                if best[1] > curF + 1e-6:
                    cur = best[0]; curF, curE = best[1], best[2]; hist += 1
                    if verbose: print(f"  ACCEPT iter {it}: F={curF:.3f} E={curE:.3f}", flush=True)
                    continue
            if verbose: print("  stop: no feasible improvement", flush=True)
            break
        return cur, curF, curE, hist


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--targets", default="6000,7000,8000,9000,10000,11000,12000,13000,14000,15000")
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--topk", type=int, default=400)
    ap.add_argument("--max-iters", type=int, default=12)
    ap.add_argument("--top-removals", type=int, default=8)
    ap.add_argument("--max-kick", type=int, default=12)
    ap.add_argument("--trial-max-cost", type=int, default=6)
    ap.add_argument("--archive-in", default="")
    ap.add_argument("--tag", default="eps1")
    ap.add_argument("--no-save-archive", action="store_true")
    args = ap.parse_args(argv)
    tree = Tree()
    screen = load_screen()
    constraints = load_constraints(constraints_path(), tree)
    inpath = args.archive_in or os.path.join(ROOT, "_archive", "optimizer_out", "archive_constrained_old.json")
    archive = load_archive_file(inpath) if os.path.exists(inpath) else {}
    print(f"loaded constrained archive {len(archive)} from {inpath}", flush=True)
    targets = [float(x) for x in args.targets.split(",")]
    out_arc = os.path.join(OUT, f"archive_{args.tag}.json")
    logf = open(os.path.join(OUT, f"eps_{args.tag}.log"), "a", encoding="utf-8")

    def log(msg):
        print(msg, flush=True); logf.write(msg + "\n"); logf.flush()

    t0 = time.time()
    pool = EvalPool(set(tree.base), build_path=DEFAULT_BUILD, workers=args.workers, mode="split", attr_ids=tree.attr_ids)
    for st, r in archive.items():
        pool.adopt(st, r)
    log(f"pool ready {pool.startup_s:.1f}s; archive={len(archive)} targets={targets}; constraints: {constraints.describe()}")
    new_states = {}
    for T in targets:
        feas = [(r.F, r.E, s) for s, r in archive.items()
                if r.feasible and r.E >= T - 1e-6 and constraints.ehp_ok(r.E)]
        if not feas:
            log(f"T={T}: no feasible state in archive, skipped"); continue
        F0, E0, seed = max(feas, key=lambda x: x[0])
        log(f"\n=== T={T:.0f} seed F={F0:.3f} E={E0:.3f} feasible_pool={len(feas)}")
        opt = EpsOptimizer(tree, pool, screen, T, max_depth=10, topk=args.topk, trial_max_cost=args.trial_max_cost,
                           constraints=constraints)
        ts = time.time()
        cur, curF, curE, hist = opt.optimize_eps(seed, max_iters=args.max_iters, top_removals=args.top_removals,
                                                 max_kick=args.max_kick, verbose=True)
        log(f"=== T={T:.0f} DONE {time.time()-ts:.1f}s F={curF:.3f} E={curE:.3f} accepts={hist} archive={len(opt.archive)}")
        for st, r in opt.archive.items():
            new_states[st] = r
            archive.setdefault(st, r)
        tmp = out_arc + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump([__import__("archive_util").result_to_record(s, r) for s, r in archive.items()], f)
        os.replace(tmp, out_arc)
        log("  " + pool.stats.summary())
    front = front_of(archive)
    log(f"=== EPS ALL DONE wall={time.time()-t0:.1f}s front={len(front)} {pool.stats.summary()}")
    for k, (F, E, s) in enumerate(front):
        log(f"  FRONT {k}: F={F:.3f} E={E:.3f} F/F0={F/tree.F0:.4f} E/E0={E/tree.E0:.4f}")
    with open(os.path.join(OUT, f"front_{args.tag}.json"), "w", encoding="utf-8") as f:
        json.dump([__import__("archive_util").result_to_record(s, archive[s]) for F, E, s in front], f)
    # optionally persist the merged archive under the tag for the next stage
    save_archive_file(os.path.join(OUT, f"archive_{args.tag}.json"), archive)
    pool.close(); logf.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
