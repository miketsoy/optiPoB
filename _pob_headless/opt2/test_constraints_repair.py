"""Acceptance test: Constraints detects the mixed-attribute deficit of the old
duelist_70_optimized.xml (Int 37 < ReqInt 62) and AttributeSolver fixes it with
the minimum number of switches: 5 Str travel nodes moved to Intelligence
(old allocation counts 15/2/6 -> 10/2/11 => Str130 Dex79 Int62)."""
import json, os, sys
import xml.etree.ElementTree as ET
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from treecore import Tree, ROOT, first_spec_nodes
from pool import EvalPool, DEFAULT_BUILD
from constraints import AttrMeta, Thresholds, check_constraints

t = Tree()
thr = Thresholds.from_baseline()
# actual output of duelist_70_optimized.xml loaded in PoB at lvl70 (probe_mixed.lua):
actual = AttrMeta.from_fields(155, 79, 37, 73, 78, 62, -59, 715, 1784)
feas, pen, reasons = check_constraints(actual, thr)
print("OLD_OPTIMIZED actual: Str155 Dex79 Int37 Req 73/78/62 -> feasible=", feas)
for r in reasons: print("  reason:", r)
assert not feas and any("Int 37" in r for r in reasons)
# initial attribute assignment recorded in the old mixed XML
root = ET.parse(os.path.join(ROOT, "duelist_70_optimized.xml")).getroot()
sp = root.find("Tree").findall("Spec")[0]
ov = sp.find("Overrides/AttributeOverride")
init_counts = {k: len([x for x in ov.attrib[k].split(",") if x]) for k in ("strNodes", "dexNodes", "intNodes")}
print("initial assignment counts:", init_counts)
s = frozenset(int(x) for x in sp.attrib["nodes"].split(",") if x)
k = len(s & t.attr_ids)
print("state size", len(s), "attr nodes", k)
with EvalPool(set(t.base), build_path=DEFAULT_BUILD, workers=8, attr_ids=t.attr_ids) as pool:
    r = pool.evaluate([s])[s]
print("SOLVED: F=%.4f E=%.4f Str=%.0f Dex=%.0f Int=%.0f req=%.0f/%.0f/%.0f feasible=%s" % (
    r.F, r.E, r.meta.str_, r.meta.dex, r.meta.int_, r.meta.req_str, r.meta.req_dex, r.meta.req_int, r.feasible))
nD = sum(1 for _, c in r.choices if c == 2); nI = sum(1 for _, c in r.choices if c == 3); nS = k - nD - nI
print("solver assignment counts: Str=%d Dex=%d Int=%d" % (nS, nD, nI))
print("REASONS:", r.reasons)
res = (r.feasible and nS == 10 and nD == 2 and nI == 11
       and r.meta.dex >= r.meta.req_dex and r.meta.int_ >= r.meta.req_int
       and init_counts["strNodes"] - nS == 5 and nI - init_counts["intNodes"] == 5)
print("CONSTRAINTS_REPAIR_TEST", "PASS" if res else "FAIL")
json.dump({"actual_mixed": actual.__dict__, "reasons": reasons, "initial_counts": init_counts,
           "solved": {"F": r.F, "E": r.E, "Str": r.meta.str_, "Dex": r.meta.dex, "Int": r.meta.int_,
                      "ReqStr": r.meta.req_str, "ReqDex": r.meta.req_dex, "ReqInt": r.meta.req_int,
                      "feasible": r.feasible, "nStr": nS, "nDex": nD, "nInt": nI,
                      "choices": [list(c) for c in r.choices]}},
          open(os.path.join(ROOT, "_pob_headless", "opt2", "out", "test_constraints_repair.json"), "w"), indent=1)
