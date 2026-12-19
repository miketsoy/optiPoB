"""Unit tests for shared optimizer constraints (EHP range + mandatory nodes).

Covers the JSON contract with Modules/OptimizerPanel.lua, archive filtering, and
the hard constraints inside Optimizer / EpsOptimizer / EpsLNSOptimizer.
"""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
OPT2 = ROOT / "_pob_headless" / "opt2"
if str(OPT2) not in sys.path:
    sys.path.insert(0, str(OPT2))

from constraints import AttrMeta  # noqa: E402
from pool import EvalResult  # noqa: E402
from archive_util import front_of  # noqa: E402
from treecore import Tree  # noqa: E402
from optimizer import Optimizer  # noqa: E402
from epsilon_opt import EpsOptimizer  # noqa: E402
from optimizer_constraints import (  # noqa: E402
    ConstraintsError, OptimizerConstraints, constraints_path, ehp_filter_archive,
    filter_archive, load_constraints, optimizable_component, repair_state, try_reload_constraints,
)


def make_result(F: float, E: float) -> EvalResult:
    meta = AttrMeta(str_=100.0, dex=80.0, int_=60.0, req_str=1.0, req_dex=1.0, req_int=1.0,
                    spirit=0.0, mana=0.0, life=0.0)
    return EvalResult(F=float(F), E=float(E), meta=meta, feasible=True, penalty=0.0,
                      reasons=(), choices=())


class FakePool:
    """Deterministic evaluator (no PoB workers) with the EvalPool interface surface."""

    def __init__(self):
        self.evaluated = []
        self.stats = SimpleNamespace(evals=0, cache_hits=0)

    def evaluate(self, states):
        out = {}
        for s in states:
            fs = frozenset(s)
            self.evaluated.append(fs)
            total = sum(fs)
            # EHP and DPS vary with the state so greedy choices are non-trivial.
            out[fs] = make_result(1000.0 + (total % 53), 1000.0 + 10.0 * (total % 97))
            self.stats.evals += 1
        return out


class OptimizerConstraintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tree = Tree()
        cls.base = cls.tree.base
        cls.goal = len(cls.base) + 2
        # Two optimizable nodes reachable from the base within the two extra points.
        two = next(c for c in cls.tree.add_candidates(cls.base, 2, max_cost=2) if c["cost"] == 2)
        cls.mandatory = frozenset(two["set"])
        assert cls.mandatory.isdisjoint(cls.base)

    def _write(self, folder, payload):
        # Directly under opt2/out: nested temp dirs get a sandbox ACL denial.
        path = os.path.join(folder, f"_test_constraints_{uuid.uuid4().hex}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        return path

    # ---------- JSON contract ----------
    def test_missing_file_means_no_constraints(self):
        with contextlib.nullcontext(str(OPT2 / "out")) as td:
            c = load_constraints(os.path.join(td, "nope.json"), self.tree)
        self.assertFalse(c.active())
        self.assertIsNone(c.ehp_min)
        self.assertIsNone(c.ehp_max)
        self.assertEqual(c.mandatory_nodes, frozenset())

    def test_load_roundtrip_with_tree_validation(self):
        with contextlib.nullcontext(str(OPT2 / "out")) as td:
            node = sorted(self.mandatory)[0]
            path = self._write(td, {"schema": "optimizer-constraints/v1", "ehp_min": 12000.0,
                                    "ehp_max": 21000.0, "mandatory_nodes": [node]})
            c = load_constraints(path, self.tree)
            self.assertEqual(c.ehp_min, 12000.0)
            self.assertEqual(c.ehp_max, 21000.0)
            self.assertEqual(c.mandatory_nodes, frozenset([node]))
            self.assertTrue(c.state_ok(self.base | {node}))
            self.assertFalse(c.state_ok(self.base))
            self.assertTrue(c.ehp_ok(15000.0))
            self.assertFalse(c.ehp_ok(11999.0))
            self.assertFalse(c.ehp_ok(21001.0))

    def test_empty_lua_array_and_missing_fields_are_allowed(self):
        with contextlib.nullcontext(str(OPT2 / "out")) as td:
            path = self._write(td, {"ehp_min": None, "ehp_max": None, "mandatory_nodes": {}})
            c = load_constraints(path, self.tree)
            self.assertFalse(c.active())
            self.assertEqual(c.mandatory_nodes, frozenset())

    def test_invalid_constraints_raise(self):
        with contextlib.nullcontext(str(OPT2 / "out")) as td:
            path = self._write(td, {"ehp_min": 200.0, "ehp_max": 100.0})
            with self.assertRaises(ConstraintsError):
                load_constraints(path, self.tree)
            path = self._write(td, {"mandatory_nodes": [99999999]})
            with self.assertRaises(ConstraintsError):
                load_constraints(path, self.tree)
            path = self._write(td, {"mandatory_nodes": ["abc"]})
            with self.assertRaises(ConstraintsError):
                load_constraints(path, self.tree)
            # non-strict reload keeps going and reports the error instead of raising
            lenient = load_constraints(path, self.tree, strict=False)
            self.assertIsNotNone(lenient.error)
            self.assertFalse(lenient.active())

    def test_try_reload_keeps_previous_on_invalid_file(self):
        previous = OptimizerConstraints(ehp_min=1000.0)
        with contextlib.nullcontext(str(OPT2 / "out")) as td:
            path = self._write(td, {"ehp_min": "bad"})
            c, err = try_reload_constraints(path, self.tree, previous)
            self.assertIs(c, previous)
            self.assertTrue(err)
            os.remove(path)
            c, err = try_reload_constraints(path, self.tree, previous)
            self.assertIsNone(err)
            self.assertFalse(c.active())

    def test_env_override_sets_constraints_path(self):
        old = os.environ.get("POB_OPTIMIZER_CONSTRAINTS")
        try:
            os.environ["POB_OPTIMIZER_CONSTRAINTS"] = os.path.join("tmp", "c.json")
            self.assertTrue(constraints_path().endswith(os.path.join("tmp", "c.json")))
        finally:
            if old is None:
                os.environ.pop("POB_OPTIMIZER_CONSTRAINTS", None)
            else:
                os.environ["POB_OPTIMIZER_CONSTRAINTS"] = old

    # ---------- filtering ----------
    def test_archive_filters(self):
        s1, s2 = frozenset({1}), frozenset({2})
        archive = {s1: make_result(10, 50), s2: make_result(9, 150)}
        c = OptimizerConstraints(ehp_min=100.0)
        self.assertEqual(set(filter_archive(archive, c)), {s2})
        self.assertEqual(set(ehp_filter_archive(archive, c)), {s2})
        both = OptimizerConstraints(mandatory_nodes=frozenset({1}))
        self.assertEqual(set(filter_archive(archive, both)), {s1})
        # mandatory nodes are not applied to the EHP-filtered gap/seed view
        self.assertEqual(set(ehp_filter_archive(archive, both)), {s1, s2})
        self.assertEqual(set(filter_archive(archive, OptimizerConstraints())), {s1, s2})

    # ---------- mandatory nodes ----------
    def test_repair_state_adds_mandatory_nodes(self):
        st = repair_state(self.tree, self.base, self.mandatory, self.goal)
        self.assertTrue(self.mandatory <= st)
        self.assertLessEqual(len(st), self.goal)
        self.assertTrue(self.tree.is_connected(st))

    def test_greedy_fill_always_includes_mandatory_nodes(self):
        pool = FakePool()
        c = OptimizerConstraints(mandatory_nodes=self.mandatory)
        opt = Optimizer(self.tree, pool, {"singles": {}}, 0.5, goal_nodes=self.goal,
                        topk=80, constraints=c)
        finals = opt.greedy_fill_many([self.base])
        st, _ = finals[0]
        self.assertEqual(len(st), self.goal)
        self.assertTrue(self.mandatory <= st)
        self.assertTrue(self.tree.is_connected(st))
        self.assertTrue(any(self.mandatory <= s for s in opt.archive))
        self.assertTrue(all(self.mandatory <= s for s in opt.archive))
        # removal candidates offered to the search never touch mandatory nodes
        rc = opt.removal_candidates(st, 12)
        self.assertTrue(all(R.isdisjoint(self.mandatory) for R in rc))

    def test_repair_seed_produces_goal_state_with_mandatory_nodes(self):
        pool = FakePool()
        c = OptimizerConstraints(mandatory_nodes=self.mandatory)
        opt = Optimizer(self.tree, pool, {"singles": {}}, 0.5, goal_nodes=self.goal,
                        topk=80, constraints=c)
        seeded = opt.repair_seed(self.base)
        self.assertEqual(len(seeded), self.goal)
        self.assertTrue(self.mandatory <= seeded)
        self.assertTrue(self.tree.is_connected(seeded))

    # ---------- EHP range ----------
    def test_value_penalises_ehp_outside_the_range(self):
        pool = FakePool()
        c = OptimizerConstraints(ehp_min=1500.0, ehp_max=1800.0)
        opt = Optimizer(self.tree, pool, {"singles": {}}, 0.5, constraints=c)
        inside = make_result(100.0, 1600.0)
        low = make_result(100.0, 1400.0)
        high = make_result(100.0, 2000.0)
        self.assertGreater(opt.value(inside), opt.value(low))
        self.assertGreater(opt.value(inside), opt.value(high))
        self.assertTrue(opt.constraint_ok(self.base, inside))
        self.assertFalse(opt.constraint_ok(self.base, low))
        self.assertFalse(opt.constraint_ok(self.base, high))

    def test_record_rejects_states_outside_the_ehp_range(self):
        pool = FakePool()
        c = OptimizerConstraints(ehp_min=1500.0, ehp_max=1800.0)
        opt = Optimizer(self.tree, pool, {"singles": {}}, 0.5, goal_nodes=self.goal, constraints=c)
        st = self.base | frozenset(sorted(optimizable_component(self.tree) - self.base)[:2])
        self.assertEqual(len(st), self.goal)
        opt.record({st: make_result(10.0, 200.0)})
        self.assertEqual(opt.archive, {})
        opt.record({st: make_result(10.0, 1600.0)})
        self.assertEqual(len(opt.archive), 1)
        with_mandatory = OptimizerConstraints(mandatory_nodes=self.mandatory)
        opt2 = Optimizer(self.tree, pool, {"singles": {}}, 0.5, goal_nodes=self.goal,
                         constraints=with_mandatory)
        opt2.record({st: make_result(10.0, 1600.0)})
        self.assertEqual(opt2.archive, {})  # st does not necessarily contain both mandatory nodes

    def test_eps_optimizer_accepts_constraints_and_validates_front(self):
        pool = FakePool()
        c = OptimizerConstraints(mandatory_nodes=self.mandatory, ehp_min=0.0, ehp_max=1e9)
        opt = EpsOptimizer(self.tree, pool, {"singles": {}}, 1000.0, goal_nodes=self.goal,
                           constraints=c)
        self.assertIs(opt.constraints, c)
        # Final acceptance list in optimize_eps requires constraint_ok: state without
        # mandatory nodes must fail even if its EHP meets the target.
        r = make_result(10.0, 5000.0)
        self.assertFalse(opt.constraint_ok(self.base, r))
        c2 = OptimizerConstraints(ehp_min=0.0, ehp_max=100.0)
        opt2 = EpsOptimizer(self.tree, pool, {"singles": {}}, 1000.0, goal_nodes=self.goal, constraints=c2)
        self.assertFalse(opt2.constraint_ok(self.base, make_result(10.0, 5000.0)))

    def test_feed_is_filtered_by_active_constraints(self):
        from live_feed import build_feed
        archive = {
            frozenset({1}): make_result(10, 100),
            frozenset({2}): make_result(9, 200),
            frozenset({3}): make_result(8, 150),
        }
        c = OptimizerConstraints(ehp_min=120.0, mandatory_nodes=frozenset({2}))
        feed = build_feed(archive, 100.0, 100.0, constraints=c)
        self.assertEqual([p["nodes"] for p in feed["points"]], [[2]])
        self.assertEqual(feed["summary"]["front_size"], 1)
        # Without constraints the feed keeps the full front (old behaviour).
        plain = build_feed(archive, 100.0, 100.0)
        self.assertEqual(len(plain["points"]), 2)

    def test_ehp_range_filter_keeps_pareto_front_inside_range(self):
        archive = {
            frozenset({1}): make_result(50, 100),
            frozenset({2}): make_result(40, 200),
            frozenset({3}): make_result(60, 300),
        }
        c = OptimizerConstraints(ehp_min=150.0, ehp_max=250.0)
        fr = front_of(ehp_filter_archive(archive, c))
        self.assertEqual([st for _F, _E, st in fr], [frozenset({2})])


class JewelSocketAndRunnerHelperTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tree = Tree()

    def test_jewel_socket_is_passable_and_valid_as_mandatory(self):
        sockets = sorted(self.tree.socket_ids)
        self.assertTrue(sockets, "tree has jewel sockets")
        component = optimizable_component(self.tree)
        reachable = [nid for nid in sockets if nid in component or nid in self.tree.base]
        self.assertTrue(reachable, "at least one jewel socket is reachable from base")
        nid = reachable[0]
        self.assertIn(nid, self.tree.passable)
        path = os.path.join(str(OPT2 / "out"), f"_test_socket_{uuid.uuid4().hex}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"schema": "optimizer-constraints/v1", "mandatory_nodes": [nid]}, f)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        constraints = load_constraints(path, self.tree)
        self.assertIn(nid, constraints.mandatory_nodes)
        self.assertTrue(constraints.state_ok(self.tree.base | {nid}))
        self.assertFalse(constraints.state_ok(self.tree.base))

    def test_mandatory_jewel_socket_is_exempt_from_empty_socket_freeze(self):
        from freeze import FreezePolicy
        nid = next(nid for nid in sorted(self.tree.socket_ids)
                   if nid in optimizable_component(self.tree))
        cands = [c for c in self.tree.add_candidates(self.tree.base, 30) if nid in c["set"]]
        self.assertTrue(cands, "there is a path to the jewel socket")
        state = self.tree.base | min(cands, key=lambda c: c["cost"])["set"]
        policy = FreezePolicy()
        ok, _ = policy.check(state, self.tree)
        self.assertFalse(ok, "ordinary search still forbids empty jewel sockets")
        ok, _ = policy.check(state, self.tree, allowed_sockets={nid})
        self.assertTrue(ok, "explicit mandatory jewel socket is allowed")

    def test_derive_allstr_xml_scopes_item_set_and_sets_attribute_solver_base(self):
        import xml.etree.ElementTree as ET
        from optimizer_ui.optimizer_runner import active_spec_nodes, derive_allstr_xml
        source = (ROOT / "optimizer_ui" / "tests" / "itemsets_build.xml").read_text(encoding="utf-8")
        derived = derive_allstr_xml(source, sorted(self.tree.attr_ids), 2)
        root = ET.fromstring(derived)
        self.assertEqual(root.find("Items").attrib.get("activeItemSet"), "2")
        spec = root.find("Tree").findall("Spec")[0]
        override = spec.find("Overrides").find("AttributeOverride")
        self.assertEqual(override.attrib.get("dexNodes"), "")
        self.assertEqual(override.attrib.get("intNodes"), "")
        self.assertEqual(override.attrib.get("strNodes"), ",".join(map(str, sorted(self.tree.attr_ids))))
        self.assertEqual(active_spec_nodes(source), self.tree.base)
        self.assertEqual(len(active_spec_nodes(source)), 94)

    def test_parse_baseline_probe_reads_json_after_noise(self):
        from optimizer_ui.optimizer_runner import parse_baseline_probe
        data = parse_baseline_probe('noise line\nOPT_BASELINE_JSON {"F": 12.5, "E": 34.0}\nmore')
        self.assertEqual(data, {"F": 12.5, "E": 34.0})

    def test_feed_carries_item_set_and_constraint_metadata(self):
        from live_feed import build_feed
        archive = {frozenset({1}): make_result(10, 100)}
        c = OptimizerConstraints(ehp_min=50.0, mandatory_nodes=frozenset({1}))
        feed = build_feed(archive, 100.0, 100.0, constraints=c,
                          item_set={"id": 2, "title": "Default2"})
        self.assertEqual(feed["itemSet"], {"id": 2, "title": "Default2"})
        self.assertEqual(feed["constraints"]["ehp_min"], 50.0)
        self.assertEqual(feed["constraints"]["mandatory_nodes"], [1])
        plain = build_feed(archive, 100.0, 100.0)
        self.assertNotIn("itemSet", plain)


if __name__ == "__main__":
    unittest.main()
