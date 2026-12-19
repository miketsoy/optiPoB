"""Headless PoB integration checks for the in-PoB optimizer panel (Lua)."""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
HEADLESS = ROOT / "_pob_headless"
RUN_POB = HEADLESS / "run_pob.py"
WRAPPER = HEADLESS / "HeadlessWrapper.lua"
TESTS = Path(__file__).resolve().parent


class PobPanelHeadlessTests(unittest.TestCase):
    def _run_lua(self, name: str, marker: str) -> None:
        if sys.platform != "win32":
            self.skipTest("PoB headless runner uses the Windows lua51.dll")
        result = subprocess.run(
            [sys.executable, str(RUN_POB), str(WRAPPER), str(TESTS / name)],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=240,
        )
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])
        self.assertIn(marker, result.stdout, result.stdout[-4000:])

    def test_optimizer_panel_click_stale_resync_commit_close(self) -> None:
        self._run_lua("pob_panel_check.lua", "ALL PANEL CHECKS PASSED")

    def test_treetab_input_routing_delivers_mouse_to_panel(self) -> None:
        self._run_lua("pob_panel_routing_check.lua", "ALL PANEL ROUTING CHECKS PASSED")

    def test_reset_baseline_restores_active_preview_first(self) -> None:
        self._run_lua("pob_bridge_reset_check.lua", "ALL BRIDGE RESET CHECKS PASSED")

    def test_item_set_bridge_switches_sets_and_writes_scoped_request(self) -> None:
        self._run_lua("pob_itemset_bridge_check.lua", "ALL ITEMSET BRIDGE CHECKS PASSED")

    def test_item_set_panel_checkboxes_compare_and_launch_recalc(self) -> None:
        self._run_lua("pob_itemsets_panel_check.lua", "ALL ITEMSET PANEL CHECKS PASSED")


if __name__ == "__main__":
    unittest.main()
