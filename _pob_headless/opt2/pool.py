"""Parallel PoB evaluator pool + global evaluation cache (attribute-aware, v2).

Each evaluation is a pure function of the allocated passive set AND the
attribute choices (which attribute each allocated isAttribute node takes).
Workers are separate python+lua51 processes (PoB Lua is not thread-safe), driven
over stdin/stdout with a strict request->response handshake.  Results are cached
by a 128-bit Zobrist hash over allocated ids XOR attribute-choice salts, so the
attribute choices are part of the cache key.

evaluate(states) takes allocated sets (frozenset of ids) and runs the
AttributeSolver automatically:
  1. meta pass (EHP-only calc) with every attribute node on Strength gives
     Str/Dex/Int and Req* -> Python plans the minimal set of Dex/Int switches;
  2. full pass evaluates the resulting assignment -> (FullDPS, TotalEHP, attrs)
     and Constraints.check builds feasible/penalty/reasons.
"""
from __future__ import annotations

import io
import os
import queue
import random
import subprocess
import sys
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from constraints import (  # noqa: E402
    ATTR_DEX, ATTR_INT, ATTR_STR, ATTR_STEP, AttrMeta, Thresholds,
    plan_attributes, choices_from_plan, check_constraints,
)

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HEADLESS = os.path.join(ROOT, "_pob_headless")
RUN_POB = os.path.join(HEADLESS, "run_pob.py")
WRAPPER = os.path.join(HEADLESS, "HeadlessWrapper.lua")
WORKER = os.path.join(HEADLESS, "opt2", "worker_eval.lua")
DEFAULT_BUILD = os.path.join(ROOT, "duelist_70_optimized_allstr.xml")
FULL_TAG = 0xA5A5A5A5A5A5A5A5A5A5A5A5A5A5A5A5


class WorkerError(RuntimeError):
    pass


@dataclass
class EvalResult:
    F: float
    E: float
    meta: AttrMeta
    feasible: bool
    penalty: float
    reasons: tuple
    choices: tuple          # ((node_id, attr_idx), ...) only non-Strength choices
    plan_feasible: bool = True

    def __iter__(self):
        yield self.F
        yield self.E

    def __getitem__(self, i):
        return (self.F, self.E)[i]

    def __len__(self):
        return 2


def _parse_nums(tokens):
    def f(x):
        return None if x == "-" else float(x)
    F, E = f(tokens[0]), f(tokens[1])
    nums = [float(x) for x in tokens[2:11]]
    return F, E, AttrMeta.from_fields(*nums)


class Worker:
    """One persistent evaluator process with a background IO thread."""

    def __init__(self, wid: int, build_path: str, mode: str = "split") -> None:
        self.wid = wid
        self.mode = mode
        cmd = [sys.executable, RUN_POB, WRAPPER, WORKER, build_path, mode]
        popen_kwargs = {}
        if os.name == "nt":
            # The in-PoB runner is a pythonw process.  Without this flag every
            # worker python.exe gets its own visible console window.
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(
            cmd, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, bufsize=0, **popen_kwargs,
        )
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.stdin = io.TextIOWrapper(self.proc.stdin, encoding="utf-8", newline="\n", write_through=True)
        self.stdout = io.TextIOWrapper(self.proc.stdout, encoding="utf-8", errors="replace", newline="\n")
        self.log: list[str] = []
        self.jobs: "queue.Queue[tuple | None]" = queue.Queue()
        self.thread: threading.Thread | None = None
        self.startup()

    def startup(self, timeout_s: float = 240.0) -> None:
        t0 = time.time()
        while True:
            if time.time() - t0 > timeout_s:
                raise WorkerError(f"worker {self.wid}: startup timeout")
            line = self.stdout.readline()
            if not line:
                raise WorkerError(f"worker {self.wid}: died during startup; log={self.log[-10:]}")
            if line.startswith("READY "):
                self.ready_line = line.strip()
                break
            self.log.append(line.rstrip())
        self.thread = threading.Thread(target=self._loop, name=f"pob-worker-{self.wid}", daemon=True)
        self.thread.start()

    def _loop(self) -> None:
        while True:
            job = self.jobs.get()
            if job is None:
                return
            reqs, fut = job
            try:
                fut.set_result(self._run(reqs))
            except BaseException as exc:  # noqa: BLE001 - propagate to caller
                try:
                    fut.set_exception(exc)
                except Exception:
                    pass
                return

    def _run(self, reqs):
        """reqs: list of (mode, adds, rems, attrs) strings. Returns list of (F,E,nums)."""
        out = []
        for i, (mode, adds, rems, attrs) in enumerate(reqs, 1):
            self.stdin.write(f"E {i} {mode} {adds} {rems} {attrs}\n")
            while True:
                line = self.stdout.readline()
                if not line:
                    raise WorkerError(f"worker {self.wid}: EOF while waiting for results")
                if line.startswith("R "):
                    parts = line.split()
                    out.append(_parse_nums(parts[2:14]))
                    break
                if line.startswith("X "):
                    raise WorkerError(f"worker {self.wid}: eval error: {line.strip()}")
                self.log.append(line.rstrip())
        return out

    def stop(self) -> None:
        try:
            if self.proc.poll() is None:
                self.jobs.put(None)
                if self.thread is not None:
                    self.thread.join(timeout=2)
        finally:
            try:
                self.proc.kill()
            except Exception:  # noqa: BLE001
                pass


@dataclass
class EvalStats:
    evals: int = 0
    meta_evals: int = 0
    cache_hits: int = 0
    batches: int = 0
    wall_s: float = 0.0

    def summary(self) -> str:
        return (f"full_evals={self.evals} meta_evals={self.meta_evals} cache_hits={self.cache_hits} "
                f"wall={self.wall_s:.1f}s full_rate={(self.evals/self.wall_s if self.wall_s>0 else 0):.1f}/s")


class EvalPool:
    """Pool of Worker processes; evaluate(allocated_sets) -> dict[frozenset, EvalResult]."""

    def __init__(self, base_set: set, build_path: str = DEFAULT_BUILD, workers: int = 12,
                 mode: str = "split", seed: int = 0xD5EED, attr_ids=None,
                 thresholds: Thresholds | None = None) -> None:
        self.base = frozenset(base_set)
        self.workers = max(1, int(workers))
        self.mode = mode
        rng = random.Random(seed)
        max_id = 100000
        self.zobrist = [rng.getrandbits(128) for _ in range(max_id)]
        self.attr_ids = frozenset(attr_ids or ())
        self.attrz = {}
        for nid in self.attr_ids:
            for idx in (ATTR_DEX, ATTR_INT):
                self.attrz[(int(nid), idx)] = rng.getrandbits(128)
        self.thresholds = thresholds or Thresholds.from_baseline()
        self.cache: dict[int, EvalResult] = {}
        self.solved: dict[frozenset, EvalResult] = {}
        self.meta_cache: dict[frozenset, AttrMeta] = {}
        self.stats = EvalStats()
        self._t0 = time.time()
        t0 = time.time()
        with ThreadPoolExecutor(max_workers=self.workers) as ex:
            self.pool = list(ex.map(lambda i: Worker(i, build_path, mode), range(self.workers)))
        self.startup_s = time.time() - t0

    # ---------- keys ----------
    def hash_set(self, state) -> int:
        h = 0
        z = self.zobrist
        for nid in state:
            h ^= z[nid]
        return h

    def hash_state(self, state, choices=()) -> int:
        h = self.hash_set(state)
        for nid, idx in choices:
            h ^= self.attrz[(int(nid), int(idx))]
        return h

    # ---------- request helpers ----------
    def _req_for(self, S, mode, choices=()):
        add = S - self.base
        rem = self.base - S
        adds = ",".join(map(str, sorted(add))) or "-"
        rems = ",".join(map(str, sorted(rem))) or "-"
        attrs = ",".join(f"{i}:{c}" for i, c in choices) or "-"
        return (mode, adds, rems, attrs)

    def _dispatch(self, reqs):
        n = len(reqs)
        if n == 0:
            return []
        chunks = [list() for _ in range(self.workers)]
        for i, req in enumerate(reqs):
            chunks[i % self.workers].append(i)
        futs = []
        for w, idxs in enumerate(chunks):
            if not idxs:
                continue
            fut: Future = Future()
            self.pool[w].jobs.put(([reqs[i] for i in idxs], fut))
            futs.append((fut, idxs))
        res = [None] * n
        for fut, idxs in futs:
            vals = fut.result()
            for i, v in zip(idxs, vals):
                res[i] = v
        return res

    # ---------- evaluation ----------
    def evaluate(self, states) -> dict[frozenset, EvalResult]:
        """Evaluate allocated sets with automatic AttributeSolver."""
        t0 = time.time()
        states = list(states)
        out: dict[frozenset, EvalResult] = {}
        pending = []
        seen = set()
        for s in states:
            fs = s if isinstance(s, frozenset) else frozenset(s)
            r = self.solved.get(fs)
            if r is not None:
                out[fs] = r
                self.stats.cache_hits += 1
            elif fs not in seen:
                seen.add(fs)
                pending.append(fs)
        if not pending:
            return out
        self._evaluate_pending(pending)
        for s in states:
            fs = s if isinstance(s, frozenset) else frozenset(s)
            r = self.solved.get(fs)
            if r is not None:
                out[fs] = r
        self.stats.wall_s += time.time() - t0
        self.stats.batches += 1
        return out

    def _evaluate_pending(self, pending):
        # stage A: meta for all-Str assignment
        need_meta = [S for S in pending if S not in self.meta_cache]
        if need_meta:
            reqs = [self._req_for(S, "meta") for S in need_meta]
            vals = self._dispatch(reqs)
            for S, (F, E, nums) in zip(need_meta, vals):
                self.meta_cache[S] = nums
            self.stats.meta_evals += len(need_meta)
        # plan attributes
        planned = []
        for S in pending:
            meta_all = self.meta_cache[S]
            k = len(S & self.attr_ids)
            plan = plan_attributes(k, meta_all.str_, meta_all.dex, meta_all.int_,
                                   meta_all.req_str, meta_all.req_dex, meta_all.req_int)
            choices = choices_from_plan(plan, sorted(S & self.attr_ids))
            planned.append((S, choices, plan))
        # stage B: full evaluation of the planned assignment (skip if already cached by hash)
        reqs = []
        keys = []
        for S, choices, plan in planned:
            h = self.hash_state(S, choices) ^ FULL_TAG
            if h in self.cache:
                r = self.cache[h]
                self.solved[S] = r
                self.stats.cache_hits += 1
                continue
            reqs.append(self._req_for(S, "full", choices))
            keys.append((S, choices, plan, h))
        if reqs:
            vals = self._dispatch(reqs)
            self.stats.evals += len(reqs)
            for (S, choices, plan, h), (F, E, meta) in zip(keys, vals):
                feasible, pen, reasons = check_constraints(meta, self.thresholds)
                r = EvalResult(F=float(F), E=float(E), meta=meta, feasible=bool(feasible),
                               penalty=float(pen), reasons=tuple(reasons), choices=choices,
                               plan_feasible=plan.feasible)
                self.cache[h] = r
                self.solved[S] = r

    def adopt(self, S, r: EvalResult):
        """Insert a previously validated result (e.g. loaded from archive) into the caches."""
        fs = S if isinstance(S, frozenset) else frozenset(S)
        self.solved[fs] = r
        self.cache[self.hash_state(fs, r.choices) ^ FULL_TAG] = r

    def evaluate_explicit(self, pairs) -> dict:
        """Evaluate explicit (allocated_set, choices_tuple) pairs without the solver."""
        pairs = list(pairs)
        reqs = []
        meta_all = []
        for S, choices in pairs:
            fs = S if isinstance(S, frozenset) else frozenset(S)
            reqs.append(self._req_for(fs, "full", choices))
        vals = self._dispatch(reqs)
        out = {}
        for (S, choices), (F, E, meta) in zip(pairs, vals):
            fs = S if isinstance(S, frozenset) else frozenset(S)
            feasible, pen, reasons = check_constraints(meta, self.thresholds)
            r = EvalResult(F=float(F), E=float(E), meta=meta, feasible=bool(feasible),
                           penalty=float(pen), reasons=tuple(reasons), choices=tuple(choices))
            out[(fs, tuple(choices))] = r
        self.stats.evals += len(pairs)
        return out

    def close(self) -> None:
        for w in self.pool:
            w.stop()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
