"""P2: Large Neighborhood Search (Ruin & Recreate) on the constrained evaluator.

v2 (session 3): larger ruin windows (--effort), seed restarts from evenly spaced
front representatives (--seed-mode reps), a p-list for the randomised ruin choice,
deadline / HV-stall early stop and hypervolume from archive_util.

Ruin: remove 1-3 disjoint depends-groups (each a full attached subtree) so that
the total removed points are within [min_ruin_pts, max_ruin_pts].  Candidate
groups come from Tree.removal_candidates(reduced_state, remaining_budget) so
they are disjoint by construction.  Selection alternates between
  * greedy: worst loss/point groups (evaluated exactly via the constrained pool)
  * randomized: probability proportional to (loss/point)^-p.
Recreate: greedy_fill_many (constrained AttributeSolver evaluations) back to 93
points.  Accept only a strict improvement of the scalar objective.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from treecore import Tree, ROOT
from pool import EvalPool, DEFAULT_BUILD
from optimizer import Optimizer, OUT, load_screen
from effort import add_effort_args, effort_from_args
from archive_util import (load_archive, save_archive, result_to_record,
                          front_of, hypervolume, front_metrics)
from live_feed import FeedWriter
from macro_candidates import MacroFillMixin
from optimizer_constraints import (
    load_constraints, constraints_path, ehp_filter_archive, try_reload_constraints,
)


class LNSOptimizer(Optimizer):
    def __init__(self, tree, pool, screen, lam, max_depth=10, topk=400, trial_max_cost=6,
                 max_ruin_pts=12, min_ruin_pts=6, max_groups=3, seed=12345, p=1.0, p_list=None,
                 goal_nodes=None, constraints=None):
        super().__init__(tree, pool, screen, lam, max_depth=max_depth, topk=topk, trial_max_cost=trial_max_cost,
                         goal_nodes=goal_nodes, constraints=constraints)
        self.max_ruin_pts = max_ruin_pts
        self.min_ruin_pts = min_ruin_pts
        self.max_groups = max_groups
        self.rng = random.Random(seed)
        self.p_list = list(p_list) if p_list else [float(p)]
        self.p = float(p)

    def choose_ruin(self, state, mode="random", verbose=False):
        t = self.t
        total = frozenset()
        cur = state
        for gi in range(self.max_groups):
            remaining = self.max_ruin_pts - len(total)
            if remaining < 1:
                break
            rc = self.removal_candidates(cur, remaining)
            if not rc:
                break
            rvals = self.pool.evaluate([cur - R for R in rc])
            self.record(rvals)
            vbase = self.value(self.pool.evaluate([cur])[cur])
            entries = []
            for R, causes in rc.items():
                loss = vbase - self.value(rvals[cur - R])
                entries.append((R, causes, max(loss, 0.0), len(R)))
            entries.sort(key=lambda e: e[2] / max(e[3], 1))
            if mode == "greedy":
                R = entries[0][0]
            else:
                weights = [(max(e[2], 1e-4) / e[3]) ** (-self.p) for e in entries]
                R = self.rng.choices([e[0] for e in entries], weights=weights, k=1)[0]
            total |= R
            cur = cur - R
            if len(total) >= self.max_ruin_pts:
                break
            if gi + 1 < self.max_groups and len(total) >= self.min_ruin_pts and self.rng.random() < 0.35:
                break
        return total

    def accept_step(self, r, val, cur_val):
        """Acceptance rule (plain LNS: strict scalar improvement, feasible)."""
        return val > cur_val + 1e-9 and r.feasible

    def run_lns(self, seed, iters=8, verbose=True):
        t = self.t
        seed = self.repair_seed(seed)
        res = self.pool.evaluate([seed])
        self.record(res)
        cur = seed
        cur_val = self.value(res[seed])
        assert res[seed].feasible, "LNS seed must be feasible"
        accepted = 0
        history = []
        for it in range(1, iters + 1):
            if self.deadline is not None and self.deadline.expired():
                if verbose: print("  LNS deadline reached", flush=True)
                break
            mode = "greedy" if it % 2 == 1 else "random"
            self.p = self.p_list[(it - 1) % len(self.p_list)]
            ruin = frozenset()
            # enforce the planned ruin-size window [min_ruin_pts, max_ruin_pts]:
            # retry with fresh (randomised) draws if the greedy chain ended too small.
            for attempt in range(8):
                cand = self.choose_ruin(cur, mode=mode if attempt == 0 else "random")
                if len(cand) >= self.min_ruin_pts:
                    ruin = cand
                    break
            if not ruin:
                if verbose: print(f"  LNS it {it}: no ruin candidate in size window", flush=True)
                continue
            if len(ruin) > self.max_ruin_pts:
                continue
            partial = cur - ruin
            finals = self.greedy_fill_many([partial])
            st, val = finals[0]
            if len(st) != self.goal_nodes:
                if verbose: print(f"  LNS it {it}: fill stopped short ({len(st)}/{self.goal_nodes})", flush=True)
                break
            r = self.pool.evaluate([st])[st]
            ok = self.accept_step(r, val, cur_val) and self.constraint_ok(st, r)
            if verbose:
                print(f"  LNS it {it} [{mode} p={self.p}] ruin={len(ruin)} -> F={r.F:.2f} E={r.E:.2f} val={val:.6f} cur={cur_val:.6f} {'ACCEPT' if ok else 'reject'}", flush=True)
            if ok:
                cur, cur_val = st, val
                accepted += 1
                history.append({"it": it, "mode": mode, "p": self.p, "ruin": len(ruin), "F": r.F, "E": r.E})
        return cur, cur_val, accepted, history


class LNSMacroOptimizer(MacroFillMixin, LNSOptimizer):
    """LNS v2 with MacroCandidates + Value-Aware Dijkstra in the recreate step."""

    def __init__(self, *args, eps=0.05, keystone_quota=20, **kw):
        super().__init__(*args, **kw)
        self.init_macro(eps, keystone_quota)


class EpsLNSOptimizer(LNSMacroOptimizer):
    """LNS-macro under an epsilon-constraint: maximise F s.t. E >= target.

    Used by gap_split.py --algo epslns.  Guidance value is the same augmented
    epsilon score as EpsOptimizer (F normalized, penalty for E shortfall), but
    the neighbourhood is the full macro-LNS ruin/recreate one.  A step is
    accepted only if the state is feasible, reaches the E target and improves F.
    """

    def __init__(self, *args, target=0.0, eps_penalty=50.0, accept_mode="improve",
                 lahc_len=5, sa_t0=0.01, sa_cool=0.9, accept_seed=777, **kw):
        super().__init__(*args, **kw)
        self.target = float(target)
        self.eps_penalty = float(eps_penalty)
        self.accept_mode = str(accept_mode)
        self.lahc_len = int(lahc_len)
        self.sa_t0 = float(sa_t0)
        self.sa_cool = float(sa_cool)
        self._accept_rng = random.Random(int(accept_seed))
        self._accept_calls = 0
        self._lahc_hist = None

    def score(self, F, E):
        return F / self.t.F0 - self.eps_penalty * max(0.0, self.target - E) / self.t.E0

    def accept_step(self, r, val, cur_val):
        """Acceptance within the epsilon-constraint (E >= target, feasible).


        accept_mode: 'improve' = strict F improvement (original); 'lahc' = late
        acceptance hill climbing (Burke & Bykov 2017); 'sa' = simulated annealing.
        LAHC/SA accept some non-improving states to diversify the LNS trajectory.

        """
        if not (r.feasible and r.E >= self.target - 1e-6 and self.constraints.ehp_ok(r.E)):
            self._accept_calls += 1
            return False
        i = self._accept_calls
        self._accept_calls += 1
        if val > cur_val + 1e-9:
            ok = True
        elif self.accept_mode == "lahc":
            L = max(1, self.lahc_len)
            if self._lahc_hist is None:
                self._lahc_hist = [cur_val] * L
            ok = val >= self._lahc_hist[i % L] - 1e-12
            self._lahc_hist[i % L] = (val if ok else cur_val)
            return ok
        elif self.accept_mode == "sa":
            t = self.sa_t0 * (self.sa_cool ** i)
            ok = t > 1e-12 and self._accept_rng.random() < math.exp(-(cur_val - val) / t)
        else:
            ok = False
        return ok


def pick_rep_indices(n, n_seeds):
    if n_seeds <= 1:
        return [(n - 1) // 2]
    if n_seeds >= n:
        return list(range(n))
    return sorted(set(round(i * (n - 1) / (n_seeds - 1)) for i in range(n_seeds)))


def main(argv=None):
    ap = argparse.ArgumentParser()
    add_effort_args(ap)
    ap.add_argument("--archive-in", default=os.path.join(ROOT, "_archive", "optimizer_out", "archive_cons_eps1.json"))
    ap.add_argument("--out", default=os.path.join(OUT, "archive_lns1.json"))
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--lambdas", default="0.97,0.8,0.6,0.45,0.3,0.15,0.03")
    ap.add_argument("--iters", type=int, default=None, help="default: effort.lns_iters")
    ap.add_argument("--topk", type=int, default=400)
    ap.add_argument("--max-ruin-pts", type=int, default=None, help="default: effort.lns_max_ruin_pts")
    ap.add_argument("--min-ruin-pts", type=int, default=6)
    ap.add_argument("--max-groups", type=int, default=3)
    ap.add_argument("--top-removals", type=int, default=8)
    ap.add_argument("--max-kick", type=int, default=12)
    ap.add_argument("--trial-max-cost", type=int, default=6)
    ap.add_argument("--max-depth", type=int, default=10)
    ap.add_argument("--tag", default="lns1")
    ap.add_argument("--seed", type=int, default=12345)
    ap.add_argument("--p-list", default="1.0,0.5,1.5")
    ap.add_argument("--seed-mode", default="best", choices=["best", "reps", "both"])
    ap.add_argument("--n-seeds", type=int, default=8)
    ap.add_argument("--patience", type=int, default=3, help="stop after N consecutive seeds with HV gain < hv_stall_tol")
    ap.add_argument("--macro", action="store_true", help="use MacroCandidates + Value-Aware Dijkstra in greedy_fill_many")
    ap.add_argument("--macro-eps", type=float, default=0.05)
    ap.add_argument("--keystone-quota", type=int, default=20)
    ap.add_argument("--save-mode", choices=["seed", "end"], default="seed",
                    help="seed: save after each seed (old behaviour); end: save only once at the end")
    ap.add_argument("--budget", type=int, default=0,
                    help="passive point budget override (e.g. 93/103/113 = levels 70/80/90); 0 = len(tree.base)-1")
    ap.add_argument("--feed-out", default="", help="optional path for incremental optimizer-feed JSON used by the UI")
    args = ap.parse_args(argv)
    goal_nodes = args.budget + 1 if args.budget else None
    cfg, dl = effort_from_args(args)
    iters = args.iters if args.iters is not None else cfg.lns_iters
    max_ruin = args.max_ruin_pts if args.max_ruin_pts is not None else cfg.lns_max_ruin_pts
    p_list = [float(x) for x in args.p_list.split(",") if x.strip()]
    t = Tree()
    screen = load_screen()
    cpath = constraints_path()
    constraints = load_constraints(cpath, t)
    all_arch = load_archive(args.archive_in)
    print("loaded archive", len(all_arch), "from", args.archive_in, flush=True)
    active_arch = ehp_filter_archive(all_arch, constraints)
    print(f"constraints: {constraints.describe()} ({cpath}); states in EHP range: {len(active_arch)}", flush=True)
    before_front = front_of(active_arch)
    hv_before = hypervolume(before_front, t.F0, t.E0)
    print(f"BEFORE front={len(before_front)} HV={hv_before:.6f} effort={cfg.label} iters={iters} max_ruin_pts={max_ruin} min={args.min_ruin_pts} seed_mode={args.seed_mode} p_list={p_list}", flush=True)
    lams = [float(x) for x in args.lambdas.split(",")]

    # Build the list of (label, lam, seed) runs
    jobs = []
    if not active_arch:
        print("no archive state satisfies the EHP range; nothing to do", flush=True)
        return 0
    if args.seed_mode in ("best", "both"):
        for lam in lams:
            seed = max(active_arch, key=lambda s: lam * active_arch[s].F / t.F0 + (1 - lam) * active_arch[s].E / t.E0)
            jobs.append((f"lam{lam}", lam, seed))
    if args.seed_mode in ("reps", "both"):
        fr = front_of(active_arch)
        ks = pick_rep_indices(len(fr), args.n_seeds)
        for j, k in enumerate(ks):
            lam = lams[j % len(lams)]
            jobs.append((f"front{k}", lam, fr[k][2]))

    log = open(os.path.join(OUT, f"lns_{args.tag}.log"), "a", encoding="utf-8")

    def say(msg):
        print(msg, flush=True); log.write(msg + "\n"); log.flush()

    t0 = time.time()
    feed = None
    if args.feed_out:
        feed = FeedWriter(args.feed_out, t.F0, t.E0, context={
            "budget_points": getattr(t, "budget", None), "workers": args.workers,
            "algorithm": "lns_macro" if args.macro else "lns", "source": os.path.basename(args.archive_in),
        }, constraints=constraints)
        feed.publish(all_arch, status="running", phase="loaded", force=True)
    with EvalPool(set(t.base), build_path=DEFAULT_BUILD, workers=args.workers, attr_ids=t.attr_ids) as pool:
        for st, r in all_arch.items():
            pool.adopt(st, r)
        print("pool ready", round(pool.startup_s, 1), pool.pool[0].ready_line, flush=True)
        hv_cur = hv_before
        no_gain_streak = 0
        stopped = None
        run_i = 0
        for label, lam, seed in jobs:
            if dl.expired():
                stopped = "time-limit"; break
            run_i += 1
            constraints, cerr = try_reload_constraints(cpath, t, constraints)
            if cerr:
                say(f"constraints: invalid file ignored, keeping previous: {cerr}")
            else:
                say(f"constraints: {constraints.describe()}")
            if feed:
                feed.constraints = constraints
            opt_cls = LNSMacroOptimizer if args.macro else LNSOptimizer
            extra = {"eps": args.macro_eps, "keystone_quota": args.keystone_quota} if args.macro else {}
            opt = opt_cls(t, pool, screen, lam, max_depth=args.max_depth, topk=args.topk,
                          trial_max_cost=args.trial_max_cost, max_ruin_pts=max_ruin,
                          min_ruin_pts=args.min_ruin_pts, max_groups=args.max_groups,
                          seed=args.seed + int(lam * 1000) + run_i * 7919, p_list=p_list,
                          goal_nodes=goal_nodes, constraints=constraints, **extra)
            opt.deadline = dl
            opt.archive = dict(all_arch)
            sr = all_arch[seed]
            say(f"\n=== LNS[{run_i}/{len(jobs)}] {label} lam={lam} seed F={sr.F:.2f} E={sr.E:.2f} val={opt.value(sr):.6f}")
            ts = time.time()
            cur, cur_val, acc, hist = opt.run_lns(seed, iters=iters)
            say(f"=== LNS {label} DONE {time.time()-ts:.1f}s accepted={acc} final_val={cur_val:.6f} iters_hist={hist}")
            new_count = 0
            for st, r in opt.archive.items():
                if st not in all_arch:
                    all_arch[st] = r; new_count += 1
            fr_after = front_of(ehp_filter_archive(all_arch, constraints))
            hv_after = hypervolume(fr_after, t.F0, t.E0)
            gain = hv_after - hv_cur
            say(f"  new states recorded: {new_count}; archive={len(all_arch)} front={len(fr_after)} HV={hv_after:.6f} gain={gain:+.6f}; pool: {pool.stats.summary()}")
            hv_cur = hv_after
            if feed:
                feed.publish(all_arch, status="running", phase=f"{label}: +{new_count} states, {len(fr_after)} points", force=True)
            if args.save_mode == "seed":
                save_archive(args.out, all_arch)
            if gain < cfg.hv_stall_tol:
                no_gain_streak += 1
            else:
                no_gain_streak = 0
            if no_gain_streak >= args.patience:
                stopped = f"hv-stall: {no_gain_streak} seeds with gain < {cfg.hv_stall_tol}"; break
        front_after = front_of(ehp_filter_archive(all_arch, constraints))
        hv_after = hypervolume(front_after, t.F0, t.E0)
        fm = front_metrics(front_after, t.F0, t.E0)
        say(f"\nAFTER front={len(front_after)} HV={hv_after:.6f} dHV=+{hv_after-hv_before:.6f} wall={dl.elapsed():.1f}s stopped={stopped}")
        save_archive(args.out, all_arch)
        if feed:
            feed.publish(all_arch, status="finished", phase=stopped or "complete", force=True)
        json.dump({"hv_before": hv_before, "hv_after": hv_after, "front_before": len(before_front),
                   "front_after": len(front_after), "wall_s": dl.elapsed(),
                   "lambdas": lams, "iters": iters, "max_ruin_pts": max_ruin,
                   "min_ruin_pts": args.min_ruin_pts, "max_groups": args.max_groups,
                   "seed_mode": args.seed_mode, "n_seeds": args.n_seeds, "p_list": p_list,
                   "macro": bool(args.macro), "macro_eps": args.macro_eps, "keystone_quota": args.keystone_quota,
                   "constraints": constraints.describe(),
                   "effort": cfg.as_dict(), "stopped": stopped,
                   "knee": fm["knee"], "knee_utopia": fm["knee_utopia"],
                   "stats": pool.stats.summary()},
                  open(os.path.join(OUT, f"lns_{args.tag}_summary.json"), "w", encoding="utf-8"), indent=1)
        log.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
