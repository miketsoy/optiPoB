import sys, os, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from treecore import Tree, load_seed_states
t = Tree()
print("passable", len(t.passable), "wheels", len(t.wheels), "base", len(t.base), "goal_size", t.goal_size, "connected", t.is_connected(t.base))
dm = t.depends_map(t.base)
accepted = 0; mism = 0
for v in t.base:
    if v == t.start: continue
    dep = frozenset(t.nodes[v].get("depends") or [v])
    if dep == dm[v]: accepted += 1
    else:
        mism += 1
        if mism <= 5: print("DEPENDS MISMATCH", v, t.name(v), "pob", len(dep), "ours", len(dm[v]), "diff", len(dep ^ dm[v]))
print("depends matches", accepted, "mismatch", mism)
c = t.add_candidates(t.base, 10)
# treecore.Tree.passable now also excludes the 66 empty jewel sockets (FreezePolicy).
# The stored graph.json pathDist was dumped before that, so a handful of shortest
# paths that went through a forbidden socket are 1 point longer now - list them
# explicitly and treat only unexplained mismatches as errors.
stored_expected = sum(1 for n in t.nodes.values() if not n["alloc"] and n["id"] in t.passable and 1 <= n["pathDist"] <= 10)
print("add cands depth<=10:", len(c), "expected from stored pathDist:", stored_expected)
bad = 0
via_socket = 0
for rec in c:
    n = t.nodes[rec["target"]]
    if rec["cost"] != n["pathDist"]:
        path_has_socket = any(i in t.socket_ids for i in (n.get("path") or []))
        if path_has_socket and n["pathDist"] == rec["cost"] - 1:
            via_socket += 1
            print("   path via forbidden socket -> old dist", n["pathDist"], "new", rec["cost"], ":", t.name(rec["target"]), rec["target"])
        else:
            bad += 1
print("add candidates cost != pathDist (via socket, explained / unexplained):", via_socket, "/", bad)
for k in (8, 12, 16):
    t0=time.time(); rc = t.removal_candidates(t.base, k); dt=time.time()-t0
    wheel = sum(1 for cs in rc.values() if any(kind=="wheel" for kind,_ in cs))
    print(f"removal candidates max_cost={k}: {len(rc)} (wheel unions {wheel}) t={dt:.3f}s")
seeds = load_seed_states(t)
for nm, s in seeds.items(): print(nm, len(s), "count", t.count(s), "connected", t.is_connected(s), "in_passable", (s - {t.start}) <= t.passable)