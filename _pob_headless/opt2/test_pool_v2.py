import sys, os, time
sys.path.insert(0, os.path.join(os.getcwd(), "_pob_headless", "opt2"))
from treecore import Tree
from pool import EvalPool, DEFAULT_BUILD
from freeze import FreezePolicy
t = Tree()
print("passable", len(t.passable), "attr_ids", len(t.attr_ids), "sockets", len(t.socket_ids))
fp = FreezePolicy()
print("freeze", fp.check(t.base, t))
pool = EvalPool(set(t.base), build_path=DEFAULT_BUILD, workers=8, attr_ids=t.attr_ids)
print("startup", round(pool.startup_s,2), pool.pool[0].ready_line)
t0=time.time()
res = pool.evaluate([t.base])
r = res[t.base]
print("BASE -> F=%.4f E=%.4f Str=%.0f Dex=%.0f Int=%.0f req=%s/%s/%s feasible=%s penalty=%s reasons=%s choices=%s" % (r.F, r.E, r.meta.str_, r.meta.dex, r.meta.int_, r.meta.req_str, r.meta.req_dex, r.meta.req_int, r.feasible, r.penalty, r.reasons, len(r.choices)))
print("choices:", r.choices)
t0=time.time()
res2 = pool.evaluate([t.base])
print("cache hit", res2[t.base] is r, "dt", round(time.time()-t0,3))
# evaluate a partial state (remove a branch) to test infeasible handling
rc = t.removal_candidates(t.base, 4)
k0 = sorted(rc.keys(), key=len)[0]
s2 = t.base - k0
res3 = pool.evaluate([s2])
r3=res3[s2]
print("partial removed", len(k0), "-> F=%.2f E=%.2f feasible=%s pen=%.1f reasons=%s" % (r3.F, r3.E, r3.feasible, r3.penalty, r3.reasons[:3]))
print(pool.stats.summary())
pool.close()
