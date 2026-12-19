"""Tests for the Python side of the PoB optimizer bridge (fake JSONL server)."""

from __future__ import annotations

import json
import os
import socket
import threading
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtTest import QTest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QApplication

from optimizer_ui import bridge
from optimizer_ui.bridge import BridgeClient, BridgeEndpoint, BridgeError, BridgePoller
from optimizer_ui.data import load_feed
from optimizer_ui.window import OptimizerWindow, create_application

TOKEN = "test-token-123"

class FakeBridge:
    """Minimal loopback JSONL server imitating Modules/OptimizerBridge.lua framing."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.replies: dict[str, dict] = {}
        self.overrides: dict[str, dict] = {}
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.sock.settimeout(0.1)
        self.port = self.sock.getsockname()[1]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(2.0)
                data = b""
                while b"\n" not in data:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                if not data.strip():
                    continue
                request = json.loads(data.split(b"\n", 1)[0])
                self.requests.append(request)
                reply = self._reply(request)
                conn.sendall((json.dumps(reply) + "\n").encode("utf-8"))

    def _reply(self, request: dict) -> dict:
        request_id = request.get("id")
        if request.get("token") != TOKEN:
            return {"ok": False, "error": "UNAUTHORIZED", "id": request_id}
        cmd = request.get("cmd")
        if cmd in self.overrides:
            return {"id": request_id, **self.overrides[cmd]}
        if cmd == "STATUS":
            return {"ok": True, "id": request_id, "buildName": "test_build", "activeSpecIndex": 1, "previewActive": False}
        if cmd == "GET_BUILD":
            return {"ok": True, "id": request_id, "buildName": "test_build", "activeSpecIndex": 1, "snapshotId": "snap-1", "xml": "<PathOfBuilding2/>"}
        if cmd == "PREVIEW_TREE":
            return {"ok": True, "id": request_id, "previewActive": True, "pointsUsed": len(request.get("nodes", [])), "activeSpecTitle": request.get("title", "")}
        if cmd == "COMMIT_SPECS":
            return {"ok": True, "id": request_id, "activeSpecIndex": 4, "committedSpecIndexes": [4]}
        if cmd == "RESTORE_BASELINE":
            return {"ok": True, "id": request_id, "previewActive": False}
        return {"ok": False, "error": "UNKNOWN_COMMAND", "id": request_id}

    def stop(self) -> None:
        self._stop.set()
        try:
            self.sock.close()
        except OSError:
            pass
        self._thread.join(timeout=2.0)


class BridgeClientTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = FakeBridge()
        self.client = BridgeClient(BridgeEndpoint(self.server.port, TOKEN, Path("x")))

    def tearDown(self) -> None:
        self.server.stop()

    def test_status_and_request_id(self) -> None:
        status = self.client.status()
        self.assertEqual(status["buildName"], "test_build")
        self.client.status()
        self.assertEqual([r["id"] for r in self.server.requests], [1, 2])
        self.assertEqual(self.server.requests[0]["token"], TOKEN)

    def test_preview_payload_carries_nodes_choices_and_snapshot(self) -> None:
        point = load_feed().points[0]
        self.client.preview_tree(point, snapshot_id="snap-1")
        req = self.server.requests[-1]
        self.assertEqual(req["cmd"], "PREVIEW_TREE")
        self.assertEqual(req["nodes"], list(point.nodes))
        self.assertEqual(req["choices"], [list(c) for c in point.choices])
        self.assertEqual(req["snapshotId"], "snap-1")
        self.assertEqual(req["stateKey"], point.state_key)
        self.assertTrue(req["title"])

    def test_commit_payload(self) -> None:
        spec = {"title": "A", "nodes": [1, 2], "choices": [[2, 3]], "stateKey": "state:x"}
        result = self.client.commit_specs([spec], select_index=1, snapshot_id="snap-1")
        self.assertEqual(result["activeSpecIndex"], 4)
        req = self.server.requests[-1]
        self.assertEqual(req["specs"], [spec])
        self.assertEqual(req["selectIndex"], 1)
        self.assertEqual(req["snapshotId"], "snap-1")

    def test_error_response_raises_bridge_error(self) -> None:
        self.server.overrides["PREVIEW_TREE"] = {"ok": False, "error": "STALE_SNAPSHOT", "message": "stale"}
        with self.assertRaises(BridgeError) as ctx:
            self.client.preview_tree(load_feed().points[0], snapshot_id="snap-1")
        self.assertEqual(ctx.exception.code, "STALE_SNAPSHOT")

    def test_wrong_token_is_reported(self) -> None:
        bad = BridgeClient(BridgeEndpoint(self.server.port, "bad", Path("x")))
        with self.assertRaises(BridgeError) as ctx:
            bad.status()
        self.assertEqual(ctx.exception.code, "UNAUTHORIZED")

    def test_dead_port_is_connection_error(self) -> None:
        self.server.stop()
        with self.assertRaises(BridgeError) as ctx:
            self.client.status(timeout=0.5)
        self.assertEqual(ctx.exception.code, "CONNECTION")


class DiscoveryTests(unittest.TestCase):
    def test_endpoint_roundtrip_and_bad_files(self) -> None:
        contents = {
            "pob_optimizer_bridge_49090_abc.json": json.dumps({"schema": "pob-optimizer-bridge/v1", "port": 49090, "token": "tok", "buildName": "b"}),
            "pob_optimizer_bridge_bad.json": "{not json",
            "pob_optimizer_bridge_other.json": json.dumps({"schema": "other", "port": 1, "token": "t"}),
            "pob_optimizer_bridge_badport.json": json.dumps({"schema": "pob-optimizer-bridge/v1", "port": 70000, "token": "t"}),
        }
        root = Path("virtual_tmp")
        paths = [root / name for name in contents]
        with mock.patch.object(bridge, "discovery_paths", return_value=paths), mock.patch.object(
            Path, "read_text", lambda self, *a, **k: contents[self.name]
        ):
            endpoints = bridge.discover_endpoints()
        self.assertEqual(len(endpoints), 1)
        self.assertEqual((endpoints[0].port, endpoints[0].token, endpoints[0].build_name), (49090, "tok", "b"))


class WindowBridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = create_application(["test"])

    def setUp(self) -> None:
        self.server = FakeBridge()
        self.window = OptimizerWindow(load_feed().points)
        self.client = BridgeClient(BridgeEndpoint(self.server.port, TOKEN, Path("x")))

    def tearDown(self) -> None:
        self.window.close()
        self.window.deleteLater()
        self.server.stop()
        QApplication.processEvents()

    def test_slow_snapshot_is_retried_and_not_shown_as_disconnected(self) -> None:
        real = self.client
        class FlakyClient:
            def __init__(self) -> None:
                self.calls = 0
            def get_build(self, timeout=None):
                self.calls += 1
                if self.calls == 1:
                    raise BridgeError("CONNECTION", "timed out")
                return real.get_build(timeout=timeout)
            def __getattr__(self, name):
                return getattr(real, name)
        flaky = FlakyClient()
        self.window.set_bridge_client(flaky)
        self.assertIn("жду снимок", self.window._connection_badge.text())
        self.assertIsNone(self.window._snapshot_id)
        QTest.qWait(2400)
        self.assertEqual(self.window._snapshot_id, "snap-1")
        self.assertIn("подключён", self.window._connection_badge.text())
        self.assertEqual(flaky.calls, 2)
    def test_connect_fetches_snapshot_and_enables_commit(self) -> None:
        self.window.set_bridge_client(self.client)
        self.assertEqual(self.server.requests[-1]["cmd"], "GET_BUILD")
        self.assertEqual(self.window._snapshot_id, "snap-1")
        self.assertIn("подключён", self.window._connection_badge.text())
        self.assertTrue(self.window._resync_btn.isVisibleTo(self.window))
        self.assertTrue(self.window._commit_btn.isEnabled())

    def test_handoff_previews_and_commit_saves(self) -> None:
        self.window.set_bridge_client(self.client)
        received = []
        self.window.handoff_requested.connect(received.append)
        self.window._handoff_btn.click()
        self.assertEqual(len(received), 1)
        self.assertEqual(self.server.requests[-1]["cmd"], "PREVIEW_TREE")
        self.assertEqual(self.server.requests[-1]["snapshotId"], "snap-1")
        self.assertIn("Предпросмотр", self.window._banner.text())
        self.assertTrue(self.window._banner.isVisibleTo(self.window))
        self.window._commit_btn.click()
        commits = [r for r in self.server.requests if r["cmd"] == "COMMIT_SPECS"]
        self.assertEqual(len(commits), 1)
        self.assertIn("Spec №4", self.window._banner.text())
        self.assertEqual(commits[0]["snapshotId"], "snap-1")
        self.assertEqual(self.server.requests[-1]["cmd"], "GET_BUILD")

    def test_stale_snapshot_is_explained_and_resync_recovers(self) -> None:
        self.window.set_bridge_client(self.client)
        self.server.overrides["PREVIEW_TREE"] = {"ok": False, "error": "STALE_SNAPSHOT", "message": "stale"}
        self.window._handoff_btn.click()
        self.assertIn("Обновить снимок", self.window._banner.text())
        del self.server.overrides["PREVIEW_TREE"]
        self.window._resync_btn.click()
        self.assertEqual(self.server.requests[-1]["cmd"], "GET_BUILD")
        self.window._handoff_btn.click()
        self.assertIn("Предпросмотр", self.window._banner.text())

    def test_unsupported_tree_error_is_shown(self) -> None:
        self.window.set_bridge_client(self.client)
        self.server.overrides["PREVIEW_TREE"] = {"ok": False, "error": "UNSUPPORTED", "message": "UNSUPPORTED_MASTERY"}
        self.window._handoff_btn.click()
        self.assertIn("не поддерживается", self.window._banner.text())

    def test_disconnect_returns_to_demo_badge(self) -> None:
        self.window.set_bridge_client(self.client)
        self.window.set_bridge_client(None)
        self.assertIn("ДЕМО", self.window._connection_badge.text())
        self.assertFalse(self.window._commit_btn.isEnabled())

    def test_close_restores_baseline_when_preview_was_shown(self) -> None:
        self.window.set_bridge_client(self.client)
        self.window._handoff_btn.click()
        self.assertIn("PREVIEW_TREE", [r["cmd"] for r in self.server.requests])
        self.window.close()
        self.assertEqual(self.server.requests[-1]["cmd"], "RESTORE_BASELINE")

    # -------------------------------------------------- automatic preview selection

    def _preview_requests(self) -> list[dict]:
        return [r for r in self.server.requests if r.get("cmd") == "PREVIEW_TREE"]

    def test_select_point_autopreviews_once_per_state_key(self) -> None:
        self.window.set_bridge_client(self.client)
        self.assertEqual(self._preview_requests(), [], "connecting alone must not preview")
        self.window.select_point(48)
        previews = self._preview_requests()
        self.assertEqual(len(previews), 1)
        self.assertEqual(previews[0]["snapshotId"], "snap-1")
        self.assertEqual(previews[0]["stateKey"], self.window._by_idx[48].state_key)
        self.assertEqual(previews[0]["nodes"], list(self.window._by_idx[48].nodes))
        self.assertIn("Предпросмотр", self.window._banner.text())
        self.assertTrue(self.window._banner.isVisibleTo(self.window))
        # Re-selecting the same point (e.g. a redraw) must not resend PREVIEW_TREE.
        self.window.select_point(48)
        self.assertEqual(len(self._preview_requests()), 1)
        # Prev/Next walk through select_point and therefore preview too.
        self.window.next_point()
        self.assertEqual(len(self._preview_requests()), 2)
        self.assertEqual(self._preview_requests()[-1]["stateKey"], self.window._by_idx[self.window.selected_idx].state_key)
        self.window.previous_point()
        self.assertEqual(len(self._preview_requests()), 3)
        self.assertIn("Предпросмотр", self.window._banner.text())

    def test_scatter_click_autopreviews(self) -> None:
        self.window.set_bridge_client(self.client)
        self.assertEqual(self._preview_requests(), [])
        self.window.resize(1200, 760)
        self.window.show()
        QApplication.processEvents()
        target = self.window._by_idx[48]
        scene_pos = self.window._plot.plotItem.vb.mapViewToScene(QPointF(target.ehp, target.dps))
        QTest.mouseClick(
            self.window._plot.viewport(), Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier, self.window._plot.mapFromScene(scene_pos),
        )
        QApplication.processEvents()
        self.assertEqual(self.window.selected_idx, 48)
        previews = self._preview_requests()
        self.assertEqual(len(previews), 1)
        self.assertEqual(previews[0]["stateKey"], target.state_key)
        self.assertIn("Предпросмотр", self.window._banner.text())

    def test_live_redraw_with_same_state_does_not_preview_again(self) -> None:
        self.window.set_bridge_client(self.client)
        self.window.select_point(48)
        self.assertEqual(len(self._preview_requests()), 1)
        self.window.apply_feed(load_feed(), load_feed().baseline)
        self.assertEqual(self.window._by_idx[self.window.selected_idx].state_key, self.window._by_idx[48].state_key)
        self.assertEqual(len(self._preview_requests()), 1)
        # A changed selection in the live feed is a new state and previews normally.
        self.window.select_point(49)
        self.assertEqual(len(self._preview_requests()), 2)
        self.window.apply_feed(load_feed(), load_feed().baseline)
        self.assertEqual(len(self._preview_requests()), 2)

    def test_no_auto_preview_without_bridge(self) -> None:
        self.window.select_point(48)
        self.window.next_point()
        self.assertEqual(self._preview_requests(), [])
        self.assertNotIn("Предпросмотр", self.window._banner.text())
        self.window.set_bridge_client(self.client)
        # The snapshot request is the only bridge traffic so far.
        self.assertEqual([r["cmd"] for r in self.server.requests], ["GET_BUILD"])

    def test_stale_snapshot_blocks_further_auto_previews_until_resync(self) -> None:
        self.window.set_bridge_client(self.client)
        self.server.overrides["PREVIEW_TREE"] = {"ok": False, "error": "STALE_SNAPSHOT", "message": "stale"}
        self.window.select_point(48)
        self.assertEqual(len(self._preview_requests()), 1)
        self.assertIn("Обновить снимок", self.window._banner.text())
        # Any further selection changes stay local until the snapshot is resynced.
        self.window.select_point(49)
        self.window.next_point()
        self.window.previous_point()
        self.assertEqual(len(self._preview_requests()), 1)
        del self.server.overrides["PREVIEW_TREE"]
        self.window._resync_btn.click()
        self.assertEqual(self.server.requests[-1]["cmd"], "GET_BUILD")
        self.assertEqual(len(self._preview_requests()), 1, "resync itself does not spam a preview")
        self.window.select_point(49)
        self.assertEqual(len(self._preview_requests()), 2)
        self.assertIn("Предпросмотр", self.window._banner.text())

    def test_reconnect_clears_stale_block(self) -> None:
        self.window.set_bridge_client(self.client)
        self.server.overrides["PREVIEW_TREE"] = {"ok": False, "error": "STALE_SNAPSHOT", "message": "stale"}
        self.window.select_point(48)
        self.assertEqual(len(self._preview_requests()), 1)
        del self.server.overrides["PREVIEW_TREE"]
        self.window.set_bridge_client(None)
        self.window.set_bridge_client(self.client)
        self.window.select_point(48)
        self.assertEqual(len(self._preview_requests()), 2)
        self.assertIn("Предпросмотр", self.window._banner.text())

    def test_explicit_button_retries_after_apply_failed(self) -> None:
        self.window.set_bridge_client(self.client)
        self.server.overrides["PREVIEW_TREE"] = {"ok": False, "error": "APPLY_FAILED", "message": "UNSUPPORTED_NODE"}
        self.window.select_point(48)
        self.assertEqual(len(self._preview_requests()), 1)
        self.assertIn("отклонил запрос", self.window._banner.text())
        # Same point again is deduplicated; it must not hammer PoB with a failing request.
        self.window.select_point(48)
        self.assertEqual(len(self._preview_requests()), 1)
        del self.server.overrides["PREVIEW_TREE"]
        self.window._handoff_btn.click()
        self.assertEqual(len(self._preview_requests()), 2)
        self.assertIn("Предпросмотр", self.window._banner.text())
        self.assertEqual([r["cmd"] for r in self.server.requests if r["cmd"] == "COMMIT_SPECS"], [])

class PollerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = create_application(["test"])

    def test_poller_connects_and_detects_disconnect(self) -> None:
        server = FakeBridge()
        endpoint = BridgeEndpoint(server.port, TOKEN, Path("virtual.json"))
        events: list[tuple] = []
        poller = BridgePoller(interval_ms=50, timeout=0.5)
        poller.connected.connect(lambda client, status: events.append(("up", status.get("buildName"))))
        poller.disconnected.connect(lambda reason: events.append(("down", reason)))
        with mock.patch.object(bridge, "discover_endpoints", return_value=[endpoint]):
            poller.poll()
            poller.poll()
            self.assertEqual(events, [("up", "test_build")])
        with mock.patch.object(bridge, "discover_endpoints", return_value=[]):
            poller.poll()
            poller.poll()
            # A single missed poll is tolerated (PoB may be busy rendering).
            self.assertEqual(events, [("up", "test_build")])
            self.assertIsNotNone(poller.client)
            poller.poll()
        self.assertEqual(events[-1][0], "down")
        self.assertIsNone(poller.client)
        poller.stop()
        server.stop()


if __name__ == "__main__":
    unittest.main()
