"""Live probe for a running PoB GUI with Modules/OptimizerBridge.lua (test copy!).

Run: python -m optimizer_ui.tests.pob_bridge_probe [dataset.json]
Requires POB_OPTIMIZER_DISCOVERY_DIRS if the bridge fell back to its script directory.
"""
from __future__ import annotations

import json
import re
import sys
import time

from optimizer_ui import bridge
from optimizer_ui.data import load_feed


def wait_status(client, predicate, timeout=15.0):
    """STATUS is answered synchronously in OnFrame; the recalculation finishes on a later frame."""
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = client.status()
        if predicate(last):
            return last
        time.sleep(0.1)
    raise AssertionError(f"STATUS condition not reached: {last}")


def main() -> int:
    endpoints = bridge.discover_endpoints()
    assert endpoints, "no bridge discovery file found"
    client = bridge.BridgeClient(endpoints[0], default_timeout=5.0)
    st0 = client.status()
    print("STATUS", {k: st0.get(k) for k in ("buildName", "activeSpecIndex", "activeSpecTitle", "previewActive", "outputRevision", "totalEHP", "fullDPS")})
    assert st0.get("baselineSpecIndex") in (None, st0["activeSpecIndex"])
    built = client.get_build()
    assert built["ok"] and "<PathOfBuilding2" in built["xml"]
    snap = built["snapshotId"]
    base_xml = built["xml"]
    specs = re.findall(r"<Spec ", base_xml)
    print("GET_BUILD snapshot", snap[:16], "specs", len(specs), "xml len", len(base_xml))
    spec_count = len(specs)
    assert spec_count >= 1
    base_rev = st0["outputRevision"]

    point = load_feed().points[0]
    print("point", point.idx, point.title, "nodes", point.nodes_count, "choices", len(point.choices))
    preview = client.preview_tree(point, snapshot_id=snap)
    print("PREVIEW", {k: preview.get(k) for k in ("previewActive", "pointsUsed", "activeSpecIndex", "baselineSpecIndex", "totalEHP", "fullDPS", "outputRevision")})
    assert preview["previewActive"] and preview["pointsUsed"] == point.nodes_count
    assert preview["activeSpecIndex"] == st0["activeSpecIndex"]
    settled = wait_status(client, lambda s: s.get("outputRevision", 0) > base_rev and s.get("previewActive"))
    print("preview settled ->", {k: settled.get(k) for k in ("outputRevision", "totalEHP", "fullDPS")}, "feed F/E", point.dps, point.ehp)
    assert abs(settled["fullDPS"] - point.dps) < 0.5, "preview DPS does not match the optimizer point"
    restored_rev = settled["outputRevision"]
    # The saved build must still contain only the untouched baseline spec.
    again = client.get_build()
    assert re.findall(r"<Spec ", again["xml"]) == specs, "preview leaked into SaveDB"
    assert again["snapshotId"] == snap, "preview changed snapshotId"
    print("preview stats ->", round(again.get("fullDPS", 0), 1), round(again.get("totalEHP", 0), 1), "(feed expects", point.dps, point.ehp, ")")

    # A second preview (e.g. arrow to the next point) must keep the same baseline.
    point2 = load_feed().points[1]
    preview2 = client.preview_tree(point2, snapshot_id=snap)
    assert preview2["previewActive"] and preview2["baselineSpecIndex"] == st0["activeSpecIndex"]
    print("PREVIEW #2", preview2["pointsUsed"], "nodes")

    restored = client.restore_baseline()
    print("RESTORE", {k: restored.get(k) for k in ("previewActive", "activeSpecIndex", "totalEHP", "fullDPS")})
    assert restored["previewActive"] is False and restored["activeSpecIndex"] == st0["activeSpecIndex"]
    back = wait_status(client, lambda s: s.get("outputRevision", 0) > restored_rev and not s.get("previewActive"))
    assert abs(back["fullDPS"] - st0["fullDPS"]) < 1e-6, f"DPS not restored to baseline: {back['fullDPS']} vs {st0['fullDPS']}"
    assert abs(back["totalEHP"] - st0["totalEHP"]) < 1e-6, "EHP not restored to baseline"
    print("restored baseline stats match")

    # Unsupported payload is rejected before touching the spec list.
    try:
        client.request("RESTORE_BASELINE")
        client.request("PREVIEW_TREE", title="bad", nodes=list(point2.nodes), choices=[list(c) for c in point2.choices], masteryEffects={"1": 1}, snapshotId=snap)
        raise AssertionError("unsupported mastery payload was accepted")
    except bridge.BridgeError as exc:
        print("unsupported rejected ->", exc.code, exc.message)
        assert "UNSUPPORTED_MASTERY" in exc.message
    try:
        client.request("PREVIEW_TREE", title="bad", nodes=[999999999], choices=[], snapshotId=snap)
        raise AssertionError("unknown node was accepted")
    except bridge.BridgeError as exc:
        print("unknown node rejected ->", exc.code, exc.message)
        assert "UNKNOWN_NODE" in exc.message

    # COMMIT_SPECS: adds one ordinary Spec, selects it, removes the preview.
    client.preview_tree(point, snapshot_id=snap)
    payload = {"title": point.title, "nodes": list(point.nodes), "choices": [list(c) for c in point.choices], "stateKey": point.state_key}
    committed = client.commit_specs([payload], select_index=1, snapshot_id=snap)
    print("COMMIT", {k: committed.get(k) for k in ("activeSpecIndex", "committedSpecIndexes", "specCount", "previewActive", "activeSpecTitle")})
    assert committed["previewActive"] is False
    assert committed["specCount"] == spec_count + 1, (committed.get("specCount"), spec_count)
    new_index = committed["activeSpecIndex"]
    assert new_index == spec_count + 1
    final = client.get_build()
    final_specs = re.findall(r"<Spec ", final["xml"])
    assert len(final_specs) == spec_count + 1, len(final_specs)
    assert f'activeSpec="{new_index}"' in final["xml"], "new spec is not the active one in saved XML"
    assert final["snapshotId"] != snap
    print("GET_BUILD after commit: specs", len(final_specs), "snapshot", final["snapshotId"][:16], "active", final["activeSpecIndex"], "title", final["activeSpecTitle"])
    settled = wait_status(client, lambda s: s.get("activeSpecIndex") == new_index and not s.get("previewActive"))
    print("post-commit status ->", settled.get("activeSpecTitle"), settled.get("fullDPS"), settled.get("totalEHP"))

    # Old snapshot id must be refused now.
    try:
        client.commit_specs([payload], select_index=1, snapshot_id=snap)
        raise AssertionError("stale snapshot was accepted")
    except bridge.BridgeError as exc:
        print("stale commit rejected ->", exc.code, exc.message)
        assert exc.code == "STALE_SNAPSHOT"
    print("LIVE PROBE OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

