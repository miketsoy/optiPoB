"""FreezePolicy (isolated module): what the optimizer must never change.

From baseline.json (snapshot of the user's original build at level 70):
  * ClassStart / ascendancy nodes allocated in the baseline: frozen;
  * jewel sockets with an inserted jewel (spec.jewels[id] > 0): frozen and must
    stay connected to ClassStart;
  * all other (empty) jewel sockets: must never become allocated;
  * nodes with allocMode != 0 (weapon-set nodes): frozen.
"""
from __future__ import annotations

import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BASELINE_PATH = os.path.join(ROOT, "_pob_headless", "opt2", "out", "baseline.json")


class FreezePolicy:
    def __init__(self, baseline_path: str = BASELINE_PATH):
        with open(baseline_path, encoding="utf-8") as f:
            b = json.load(f)
        fz = b["freeze"]
        self.class_start = frozenset(fz["classStart"])
        self.ascendancy = frozenset(fz["ascendancy"])
        self.filled_jewel_sockets = frozenset(int(j["id"]) for j in fz.get("jewelFilled", []))
        self.all_jewel_sockets = frozenset(fz.get("jewelSockets", []))
        self.empty_jewel_sockets = self.all_jewel_sockets - self.filled_jewel_sockets
        self.weapon_set_nodes = frozenset(fz.get("weaponSetNodes", []))
        self.frozen_ids = frozenset(fz.get("frozenIds", []))
        self.baseline_unreachable = tuple(fz.get("frozenUnreachable", []))

    def check(self, state, tree=None, allowed_sockets=()):
        """Returns (ok, reasons). state = allocated node ids."""
        s = set(state)
        reasons = []
        missing = self.frozen_ids - s
        if missing:
            reasons.append(f"frozen nodes removed: {sorted(missing)[:10]}")
        # Empty jewel sockets stay frozen unless the user explicitly made one a
        # mandatory node.  Mandatory means mandatory: the search may allocate it.
        bad_sockets = (self.empty_jewel_sockets - frozenset(allowed_sockets)) & s
        if bad_sockets:
            reasons.append(f"empty jewel sockets allocated: {sorted(bad_sockets)[:10]}")
        if tree is not None:
            for nid in self.frozen_ids & s:
                if (tree.nodes[nid].get("allocMode") or 0) != 0:
                    reasons.append(f"weapon-set node in plain set: {nid}")
            # connectivity of frozen nodes to ClassStart within the allocated set
            start = next(iter(self.class_start))
            reach = tree.reachable(s)
            lost = [nid for nid in self.frozen_ids if nid in s and nid not in reach]
            if lost:
                reasons.append(f"frozen nodes disconnected from ClassStart: {lost[:10]}")
        return (not reasons, reasons)
