"""Adaptive Gap Splitting (plan §2.10).

Takes the current Pareto front, ranks the gaps between neighbouring front points by
normalised Manhattan gap (dF/F0 + dE/E0), and for the widest not-yet-tried gaps
solves a new epsilon-constraint subproblem with the EHP target in the middle of the
gap (max FullDPS s.t. TotalEHP >= T).  Warm start: best-F archive state with E >= T.

Stop conditions: --rounds (default from --effort), --time-limit-sec, or an HV gain
per round below effort.hv_stall_tol (1e-4).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from treecore import Tree, ROOT
from pool import EvalPool, DEFAULT_BUILD
from optimizer import OUT, load_screen
from epsilon_opt import EpsOptimizer
from lns_opt import EpsLNSOptimizer
from effort import add_effort_args, effort_from_args
from archive_util import load_archive, save_archive, front_of, hypervolume, front_metrics
from live_feed import FeedWriter
from optimizer_constraints import (
    load_constraints, constraints_path, ehp_filter_archive, try_reload_constraints,
)


def gap_list(front, F0, E0, metric="manhattan"):
    """Gaps between adjacent front points.

    metric='manhattan': old score dF/F0 + dE/E0.
    metric='hv': the HV-loss rectangle dF/F0 * dE/E0 (area of the empty box).
    """
    out = []
    for i in range(1, len(front)):
        Fa, Ea, sa = front[i - 1]
        Fb, Eb, sb = front[i]
        dF = (Fb - Fa) / F0
        dE = (Ea - Eb) / E0
        man = dF + dE
        area = dF * dE
        sc = area if metric == "hv" else man
        out.append({"score": sc, "manhattan": man, "area": area, "a": i - 1, "b": i,
                    "dF": dF, "dE": dE, "F_a": Fa, "E_a": Ea, "F_b": Fb, "E_b": Eb})
    out.sort(key=lambda g: -g["score"])
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    add_effort_args(ap)
    ap.add_argument("--archive-in", default=os.path.join(ROOT, "_archive", "optimizer_out", "archive_lns2.json"))
    ap.add_argument("--tag", default="gap1")
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--topk", type=int, default=0, help="0 = from effort profile")
    ap.add_argument("--max-depth", type=int, default=10)
    ap.add_argument("--rounds", type=int, default=0, help="0 = from effort profile")
    ap.add_argument("--gaps-per-round", type=int, default=0, help="0 = from effort profile")
    ap.add_argument("--max-iters", type=int, default=0, help="0 = from effort profile")
    ap.add_argument("--top-removals", type=int, default=8)
    ap.add_argument("--max-kick", type=int, default=12)
    ap.add_argument("--trial-max-cost", type=int, default=6)
    ap.add_argument("--target-frac", type=float, default=0.5)
    ap.add_argument("--no-adopt", action="store_true")
    ap.add_argument("--out", default="", help="output archive path (default out/archive_<tag>.json; .pkl for fast pickle)")
    ap.add_argument("--save-mode", choices=["target", "round", "end"], default="target",
                    help="how often to persist the archive (target: old behaviour; round; end: only at the end)")
    ap.add_argument("--hv-stall-tol", type=float, default=None,
                    help="override effort.hv_stall_tol (0 disables early stopping)")
    ap.add_argument("--budget", type=int, default=0,
                    help="passive point budget override (e.g. 93/103/113 = levels 70/80/90); 0 = default")
    ap.add_argument("--gap-score", choices=["manhattan", "hv"], default="manhattan",
                    help="hv: rank gaps by empty HV rectangle area dF/F0*dE/E0")
    ap.add_argument("--algo", choices=["eps", "epslns"], default="eps",
                    help="eps = old EpsOptimizer (1-swap); epslns = macro-LNS under E>=T")
    ap.add_argument("--lns-iters", type=int, default=0, help="0 = from effort profile")
    ap.add_argument("--lns-max-ruin-pts", type=int, default=None, help="default: from effort profile")
    ap.add_argument("--lns-min-ruin", type=int, default=6)
    ap.add_argument("--lns-max-groups", type=int, default=3)
    ap.add_argument("--lns-p-list", default="1.0,0.5,1.5")
    ap.add_argument("--macro-eps", type=float, default=0.05)
    ap.add_argument("--keystone-quota", type=int, default=20)
    ap.add_argument("--eps-penalty", type=float, default=50.0)
    ap.add_argument("--lns-seed", type=int, default=None, help="base RNG seed for --algo epslns (default 12345)")
    ap.add_argument("--accept", choices=["improve", "lahc", "sa"], default="improve",
                    help="epslns acceptance rule (improve = strict F improvement)")
    ap.add_argument("--lahc-len", type=int, default=5)
    ap.add_argument("--sa-t0", type=float, default=0.01)
    ap.add_argument("--sa-cool", type=float, default=0.9)
    ap.add_argument("--feed-out", default="", help="optional path for incremental optimizer-feed JSON used by the UI")
    args = ap.parse_args(argv)
    goal_nodes = args.budget + 1 if args.budget else None
    cfg, dl = effort_from_args(args)
    stall_tol = cfg.hv_stall_tol if args.hv_stall_tol is None else args.hv_stall_tol
    topk = args.topk or cfg.topk
    rounds = args.rounds or cfg.gap_split_rounds
    gaps_per_round = args.gaps_per_round or cfg.gaps_per_round
    max_iters = args.max_iters or cfg.eps_max_iters
    t = Tree()
    cpath = constraints_path()
    constraints = load_constraints(cpath, t)
    archive = load_archive(args.archive_in)
    print(f"loaded {len(archive)} archive states from {args.archive_in}", flush=True)
    print(f"constraints: {constraints.describe()} ({cpath})", flush=True)
    active = ehp_filter_archive(archive, constraints)
    front = front_of(active)
    hv_start = hypervolume(front, t.F0, t.E0)
    print(f"BEFORE front={len(front)} HV={hv_start:.6f} effort={cfg.label} topk={topk} rounds={rounds} gaps/round={gaps_per_round} eps_iters={max_iters} limit={args.time_limit_sec}s", flush=True)
    logf = open(os.path.join(OUT, f"gap_{args.tag}.log"), "a", encoding="utf-8")

    def say(msg):
        print(msg, flush=True)
        logf.write(msg + "\n"); logf.flush()

    out_arc = args.out or os.path.join(OUT, f"archive_{args.tag}.json")
    screen = load_screen()
    tried = set()
    total_new = 0
    hist = []
    t0 = time.time()
    feed = None
    if args.feed_out:
        feed = FeedWriter(args.feed_out, t.F0, t.E0, context={
            "budget_points": getattr(t, "budget", None), "workers": args.workers,
            "algorithm": "gap_split/" + args.algo, "source": os.path.basename(args.archive_in),
        }, constraints=constraints)
        feed.publish(archive, status="running", phase="loaded", force=True)
    with EvalPool(set(t.base), build_path=DEFAULT_BUILD, workers=args.workers, attr_ids=t.attr_ids) as pool:
        if not args.no_adopt:
            for st, r in archive.items():
                pool.adopt(st, r)
        say(f"pool ready {pool.startup_s:.1f}s; screen={len(screen['singles'])} singles")
        stopped = None
        for rnd in range(1, rounds + 1):
            if dl.expired():
                stopped = "time-limit"; break
            new_c, cerr = try_reload_constraints(cpath, t, constraints)
            if cerr:
                say(f"constraints: invalid file ignored, keeping previous: {cerr}")
            elif new_c != constraints:
                constraints = new_c
                tried.clear()
                if feed:
                    feed.constraints = constraints
                say(f"constraints changed: {constraints.describe()}")
            fr = front_of(ehp_filter_archive(archive, constraints))
            hv_before = hypervolume(fr, t.F0, t.E0)
            gs = gap_list(fr, t.F0, t.E0, metric=args.gap_score)
            chosen = []
            for g in gs:
                T = round((g["E_a"] * (1 - args.target_frac) + g["E_b"] * args.target_frac), 1)
                if T in tried or T <= 0 or g["score"] < 1e-6:
                    continue
                # skip gaps that are already effectively closed
                chosen.append((g, T))
                if len(chosen) >= gaps_per_round:
                    break
            if not chosen:
                stopped = "no-untried-gaps"; break
            say(f"\n--- ROUND {rnd}: front={len(fr)} HV={hv_before:.6f}; gaps: " + ", ".join(f"[{g['a']}->{g['b']} score={g['score']:.4f} T={T}]" for g, T in chosen))
            new_this_round = 0
            for g, T in chosen:
                if dl.expired():
                    stopped = "time-limit"; break
                tried.add(T)
                feas = [(r.F, r.E, st) for st, r in archive.items()
                        if r.feasible and r.E >= T - 1e-6 and constraints.ehp_ok(r.E)]
                if not feas:
                    say(f"  T={T}: no feasible archive state with E>=T; skipped"); continue
                Fs, Es, seed = max(feas, key=lambda x: x[0])
                say(f"  T={T}: seed F={Fs:.2f} E={Es:.2f} (gap {g['a']}->{g['b']} {g['F_a']:.1f}/{g['E_a']:.1f} -> {g['F_b']:.1f}/{g['E_b']:.1f})")
                ts = time.time()
                if args.algo == "epslns":
                    lns_iters = args.lns_iters or cfg.lns_iters
                    lns_max_ruin = args.lns_max_ruin_pts if args.lns_max_ruin_pts is not None else cfg.lns_max_ruin_pts
                    opt = EpsLNSOptimizer(t, pool, screen, 0.5, target=T, eps_penalty=args.eps_penalty,
                                          max_depth=args.max_depth, topk=topk, trial_max_cost=args.trial_max_cost,
                                          max_ruin_pts=lns_max_ruin, min_ruin_pts=args.lns_min_ruin,
                                          max_groups=args.lns_max_groups,
                                          seed=(args.lns_seed if args.lns_seed is not None else 12345) + int(T),
                                          p_list=[float(x) for x in args.lns_p_list.split(",")],
                                          goal_nodes=goal_nodes, eps=args.macro_eps,
                                          keystone_quota=args.keystone_quota,
                                          accept_mode=args.accept, lahc_len=args.lahc_len,
                                          sa_t0=args.sa_t0, sa_cool=args.sa_cool,
                                          constraints=constraints)
                    opt.archive = archive
                    opt.deadline = dl
                    cur, cur_val, acc, _hh = opt.run_lns(seed, iters=lns_iters)
                    rr = pool.evaluate([cur])[cur]
                    curF, curE = rr.F, rr.E
                else:
                    opt = EpsOptimizer(t, pool, screen, T, max_depth=args.max_depth, topk=topk, trial_max_cost=args.trial_max_cost,
                                       goal_nodes=goal_nodes, constraints=constraints)
                    opt.archive = archive
                    opt.deadline = dl
                    cur, curF, curE, acc = opt.optimize_eps(seed, max_iters=max_iters, top_removals=args.top_removals,
                                                            max_kick=args.max_kick, verbose=False)
                dt = time.time() - ts
                fr2 = front_of(ehp_filter_archive(archive, constraints))
                hv_now = hypervolume(fr2, t.F0, t.E0)
                say(f"  T={T} DONE {dt:.1f}s accepts={acc} final F={curF:.2f} E={curE:.2f} front={len(fr2)} HV={hv_now:.6f} (+{hv_now-hv_before:.6f}) archive={len(archive)}")
                hist.append({"round": rnd, "T": T, "gap": [g["a"], g["b"]], "accepts": acc, "F": curF, "E": curE,
                             "dt": dt, "front": len(fr2), "HV": hv_now, "archive": len(archive)})
                if feed:
                    feed.publish(archive, status="running", phase=f"round {rnd}, target {T:.0f}: {len(fr2)} points", force=True)
                if args.save_mode == "target":
                    save_archive(out_arc, archive)
            fr3 = front_of(ehp_filter_archive(archive, constraints)); hv_after = hypervolume(fr3, t.F0, t.E0)
            gain = hv_after - hv_before
            say(f"--- ROUND {rnd} DONE: front={len(fr3)} HV={hv_after:.6f} gain={gain:+.6f} archive={len(archive)} elapsed={dl.elapsed():.0f}s")
            if args.save_mode in ("target", "round"):
                save_archive(out_arc, archive)
            if gain < stall_tol:
                stopped = f"hv-stall ({gain:.6f} < {stall_tol})"; break
        fm = front_metrics(front_of(ehp_filter_archive(archive, constraints)), t.F0, t.E0)
        if feed:
            feed.publish(archive, status="finished", phase=stopped or "complete", force=True)
        say(f"\nGAP ALL DONE stopped={stopped} wall={dl.elapsed():.1f}s front={fm['n']} HV={fm['hv']:.6f} dHV={fm['hv']-hv_start:+.6f}")
        summary = {"archive_in": args.archive_in, "tag": args.tag, "effort": cfg.as_dict(), "hv_before": hv_start,
                   "hv_after": fm["hv"], "front_before": len(front), "front_after": fm["n"],
                   "dHV": fm["hv"] - hv_start, "pair_evals": pool.stats.evals, "stats": pool.stats.summary(),
                   "wall_s": dl.elapsed(), "stopped": stopped, "history": hist, "tried_targets": sorted(tried),
                   "constraints": constraints.describe(),
                   "hv_stall_tol": stall_tol}
        with open(os.path.join(OUT, f"gap_{args.tag}_summary.json"), "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=1)
        save_archive(out_arc, archive)
    logf.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
