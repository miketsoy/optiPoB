"""Loopback JSONL client for Modules/OptimizerBridge.lua (PoB GUI)."""

from __future__ import annotations

import json
import os
import socket
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from PySide6.QtCore import QObject, QTimer, Signal

from .data import WORKSPACE_ROOT, FrontPoint


BRIDGE_SCHEMA = "pob-optimizer-bridge/v1"
DISCOVERY_PREFIX = "pob_optimizer_bridge_"


class BridgeError(RuntimeError):
    """A request reached PoB but was rejected (or the transport failed)."""

    def __init__(self, code: str, message: str, response: dict[str, Any] | None = None) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.response = response or {}


def discovery_dir() -> Path:
    # Shared with PoB's os.getenv('LOCALAPPDATA'); TEMP can be redirected in sandboxes.
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        return Path(tempfile.gettempdir())
    return Path(base) / "PoE2TreeOptimizer"


def discovery_dirs() -> list[Path]:
    dirs = [discovery_dir()]
    # Fallback used by OptimizerBridge.lua when %LOCALAPPDATA% is not writable.
    fallback = WORKSPACE_ROOT / "optimizer_bridge_discovery"
    if fallback not in dirs:
        dirs.append(fallback)
    extra = os.environ.get("POB_OPTIMIZER_DISCOVERY_DIRS")
    if extra:
        for item in extra.split(os.pathsep):
            if item:
                dirs.append(Path(item))
    return dirs


def discovery_paths() -> list[Path]:
    result: list[Path] = []
    for directory in discovery_dirs():
        try:
            result.extend(directory.glob(DISCOVERY_PREFIX + "*.json"))
        except OSError:
            continue
    return sorted(result)


@dataclass(frozen=True)
class BridgeEndpoint:
    port: int
    token: str
    path: Path
    build_name: str = ""

    @classmethod
    def from_file(cls, path: Path) -> "BridgeEndpoint | None":
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(raw, dict) or raw.get("schema") != BRIDGE_SCHEMA:
            return None
        port, token = raw.get("port"), raw.get("token")
        if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
            return None
        if not isinstance(token, str) or not token:
            return None
        return cls(port=port, token=token, path=path, build_name=str(raw.get("buildName") or ""))


def discover_endpoints() -> list[BridgeEndpoint]:
    result: list[BridgeEndpoint] = []
    for path in discovery_paths():
        endpoint = BridgeEndpoint.from_file(path)
        if endpoint is not None:
            result.append(endpoint)
    return result


class BridgeClient:
    """Small blocking client; one request per TCP connection, JSON line framing."""

    def __init__(self, endpoint: BridgeEndpoint, *, default_timeout: float = 2.0) -> None:
        self.endpoint = endpoint
        self.default_timeout = default_timeout
        self._next_id = 0

    @property
    def label(self) -> str:
        return f"127.0.0.1:{self.endpoint.port}"

    def request(self, cmd: str, *, timeout: float | None = None, **fields: Any) -> dict[str, Any]:
        self._next_id += 1
        request_id = self._next_id
        payload = {"cmd": cmd, "token": self.endpoint.token, "id": request_id, **fields}
        data = (json.dumps(payload, ensure_ascii=True, separators=(",", ":")) + "\n").encode("utf-8")
        effective_timeout = self.default_timeout if timeout is None else timeout
        try:
            with socket.create_connection(("127.0.0.1", self.endpoint.port), timeout=effective_timeout) as sock:
                sock.settimeout(effective_timeout)
                sock.sendall(data)
                chunks: list[bytes] = []
                while True:
                    chunk = sock.recv(65536)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    if b"\n" in chunk:
                        break
        except OSError as exc:
            raise BridgeError("CONNECTION", f"PoB bridge недоступен: {exc}") from exc
        raw = b"".join(chunks).split(b"\n", 1)[0]
        if not raw:
            raise BridgeError("CONNECTION", "PoB bridge закрыл соединение без ответа")
        try:
            response = json.loads(raw.decode("utf-8"))
        except ValueError as exc:
            raise BridgeError("BAD_RESPONSE", f"Некорректный JSON от PoB: {exc}") from exc
        if not isinstance(response, dict):
            raise BridgeError("BAD_RESPONSE", "Ответ PoB bridge не является объектом")
        if response.get("id") != request_id:
            raise BridgeError("BAD_RESPONSE", "id ответа не совпадает с запросом")
        if not response.get("ok"):
            raise BridgeError(str(response.get("error") or "ERROR"), str(response.get("message") or response.get("error") or "ошибка PoB"), response)
        return response

    def status(self, **kw: Any) -> dict[str, Any]:
        return self.request("STATUS", **kw)

    def get_build(self, **kw: Any) -> dict[str, Any]:
        return self.request("GET_BUILD", **kw)

    def preview_tree(self, point: FrontPoint, *, snapshot_id: str | None = None, **kw: Any) -> dict[str, Any]:
        fields: dict[str, Any] = {
            "title": point.title,
            "nodes": list(point.nodes),
            "choices": [list(pair) for pair in point.choices],
            "stateKey": point.state_key,
        }
        if snapshot_id:
            fields["snapshotId"] = snapshot_id
        return self.request("PREVIEW_TREE", **fields, **kw)

    def restore_baseline(self, **kw: Any) -> dict[str, Any]:
        return self.request("RESTORE_BASELINE", **kw)

    def commit_specs(self, specs: Iterable[dict[str, Any]], *, select_index: int | None = None, snapshot_id: str | None = None, **kw: Any) -> dict[str, Any]:
        fields: dict[str, Any] = {"specs": list(specs)}
        if select_index is not None:
            fields["selectIndex"] = select_index
        if snapshot_id:
            fields["snapshotId"] = snapshot_id
        return self.request("COMMIT_SPECS", **fields, **kw)


class BridgePoller(QObject):
    """Background STATUS poll: detects disconnects and exposes the first live bridge."""

    connected = Signal(object, object)  # BridgeClient, status
    disconnected = Signal(str)

    def __init__(self, parent: QObject | None = None, *, interval_ms: int = 1500, timeout: float = 1.5, max_failures: int = 3) -> None:
        super().__init__(parent)
        self._interval_ms = interval_ms
        self._timeout = timeout
        self._max_failures = max_failures
        self._failures = 0
        self._client: BridgeClient | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self.poll)

    @property
    def client(self) -> BridgeClient | None:
        return self._client

    def start(self) -> None:
        self._timer.start()
        self.poll()

    def stop(self) -> None:
        self._timer.stop()

    def poll(self) -> None:
        for endpoint in discover_endpoints():
            candidate = BridgeClient(endpoint, default_timeout=self._timeout)
            try:
                status = candidate.status(timeout=self._timeout)
            except BridgeError:
                continue
            self._failures = 0
            if self._client is None or self._client.endpoint != candidate.endpoint:
                self._client = candidate
                self.connected.emit(candidate, status)
            return
        # PoB processes the bridge on its render frames. A background/minimised
        # PoB can answer slower than the poll timeout for a while, so a single
        # missed poll is not a disconnect (otherwise the badge would flap).
        self._failures += 1
        if self._client is not None and self._failures >= self._max_failures:
            self._client = None
            self.disconnected.emit("PoB bridge недоступен")
