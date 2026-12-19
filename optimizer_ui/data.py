"""Read optimizer front data without depending on Qt."""

from __future__ import annotations

import json
import math
import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping


WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATASET = WORKSPACE_ROOT / "pareto_front.json"
DEFAULT_BASELINE = WORKSPACE_ROOT / "_pob_headless" / "opt2" / "out" / "baseline.json"


class DatasetError(ValueError):
    """Raised when a front JSON file does not have the expected structure."""


@dataclass(frozen=True, slots=True)
class Baseline:
    ehp: float | None
    dps: float | None
    points_used: int | None = None

    @property
    def complete(self) -> bool:
        return self.ehp is not None and self.dps is not None


@dataclass(frozen=True, slots=True)
class FrontPoint:
    idx: int
    title: str
    dps: float
    ehp: float
    strength: float
    dexterity: float
    intelligence: float
    req_strength: float | None
    req_dexterity: float | None
    req_intelligence: float | None
    nodes_count: int
    knee_chord: bool
    knee_utopia: bool
    baseline_dominator: bool
    state_key: str
    nodes: tuple[int, ...] = ()
    choices: tuple[tuple[int, int], ...] = ()

    @property
    def flags(self) -> tuple[str, ...]:
        flags: list[str] = []
        if self.knee_utopia:
            flags.append("Knee · утопия")
        if self.knee_chord:
            flags.append("Knee · хорда")
        if self.baseline_dominator:
            flags.append("Доминирует baseline")
        return tuple(flags)


@dataclass(frozen=True, slots=True)
class FrontFeed:
    """A parsed front snapshot, either the legacy array or a live-feed envelope."""

    points: tuple[FrontPoint, ...]
    status: str = "snapshot"
    generation: str | None = None
    summary: Mapping[str, Any] = field(default_factory=dict)
    baseline: Baseline | None = None


def state_key_for(nodes: tuple[int, ...] | list[int], choices: tuple[tuple[int, int], ...] | list[tuple[int, int]]) -> str:
    """Stable, position-independent identity for a tree choice."""

    canonical = json.dumps(
        {"nodes": sorted(int(node) for node in nodes), "choices": sorted([int(node), int(choice)] for node, choice in choices)},
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return "state:" + hashlib.sha1(canonical.encode("ascii")).hexdigest()[:20]


def _as_finite_float(value: Any, field: str, idx: int) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise DatasetError(f"Точка #{idx}: поле {field!r} не является числом") from exc
    if not math.isfinite(number):
        raise DatasetError(f"Точка #{idx}: поле {field!r} должно быть конечным числом")
    return number


def _optional_float(record: Mapping[str, Any], field: str, idx: int) -> float | None:
    value = record.get(field)
    if value is None:
        return None
    return _as_finite_float(value, field, idx)


def _parse_point(record: Mapping[str, Any], position: int) -> FrontPoint:
    try:
        idx = int(record["idx"])
    except (KeyError, TypeError, ValueError) as exc:
        raise DatasetError(f"Запись {position}: отсутствует или некорректен idx") from exc
    for field in ("F", "E"):
        if field not in record:
            raise DatasetError(f"Точка #{idx}: отсутствует обязательное поле {field!r}")

    raw_nodes = record.get("nodes", [])
    if not isinstance(raw_nodes, list):
        raise DatasetError(f"Точка #{idx}: поле 'nodes' должно быть списком")
    try:
        nodes = tuple(sorted(int(node) for node in raw_nodes))
    except (TypeError, ValueError) as exc:
        raise DatasetError(f"Точка #{idx}: 'nodes' должен содержать целые идентификаторы") from exc

    raw_choices = record.get("choices", [])
    if not isinstance(raw_choices, list):
        raise DatasetError(f"Точка #{idx}: поле 'choices' должно быть списком")
    try:
        choices = tuple(sorted((int(pair[0]), int(pair[1])) for pair in raw_choices))
    except (TypeError, ValueError, IndexError) as exc:
        raise DatasetError(f"Точка #{idx}: 'choices' должен содержать пары [nodeId, attributeIndex]") from exc

    explicit_key = record.get("state_key") or record.get("key")
    if explicit_key:
        state_key = str(explicit_key)
    elif nodes:
        state_key = state_key_for(nodes, choices)
    else:
        state_key = f"idx:{idx}"

    return FrontPoint(
        idx=idx,
        title=str(record.get("title") or f"Point {idx}"),
        dps=_as_finite_float(record["F"], "F", idx),
        ehp=_as_finite_float(record["E"], "E", idx),
        strength=float(record.get("Str", 0.0) or 0.0),
        dexterity=float(record.get("Dex", 0.0) or 0.0),
        intelligence=float(record.get("Int", 0.0) or 0.0),
        req_strength=_optional_float(record, "ReqStr", idx),
        req_dexterity=_optional_float(record, "ReqDex", idx),
        req_intelligence=_optional_float(record, "ReqInt", idx),
        nodes_count=len(nodes),
        knee_chord=bool(record.get("knee_chord", False)),
        knee_utopia=bool(record.get("knee_utopia", False)),
        baseline_dominator=bool(record.get("baseline_dominator", False)),
        state_key=state_key,
        nodes=nodes,
        choices=choices,
    )


def load_feed(path: str | Path = DEFAULT_DATASET) -> FrontFeed:
    """Load either a legacy point array or a versioned optimizer-feed envelope."""

    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise DatasetError(f"Не удалось прочитать {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise DatasetError(f"{path} не является корректным JSON: {exc}") from exc

    status = "snapshot"
    generation: str | None = None
    summary: Mapping[str, Any] = {}
    feed_baseline: Baseline | None = None
    if isinstance(raw, list):
        records = raw
    elif isinstance(raw, Mapping):
        records = raw.get("points")
        if not isinstance(records, list):
            raise DatasetError("В объекте feed отсутствует массив 'points'")
        status = str(raw.get("status") or "running")
        raw_generation = raw.get("generation")
        generation = str(raw_generation) if raw_generation is not None else None
        raw_summary = raw.get("summary")
        summary = raw_summary if isinstance(raw_summary, Mapping) else {}
        raw_baseline = raw.get("baseline")
        if isinstance(raw_baseline, Mapping):
            ehp = raw_baseline.get("E0")
            dps = raw_baseline.get("F0")
            feed_baseline = Baseline(
                ehp=_as_finite_float(ehp, "E0", -1) if ehp is not None else None,
                dps=_as_finite_float(dps, "F0", -1) if dps is not None else None,
            )
    else:
        raise DatasetError("Ожидался массив точек фронта или объект optimizer-feed")
    if not records:
        raise DatasetError("Файл не содержит ни одной точки фронта")

    points: list[FrontPoint] = []
    seen: set[int] = set()
    seen_keys: set[str] = set()
    for position, record in enumerate(records):
        if not isinstance(record, Mapping):
            raise DatasetError(f"Запись {position}: ожидался JSON-объект")
        point = _parse_point(record, position)
        if point.idx in seen:
            raise DatasetError(f"Повторяющийся idx точки: {point.idx}")
        seen.add(point.idx)
        if point.state_key in seen_keys:
            raise DatasetError(f"Повторяющийся ключ состояния: {point.state_key}")
        seen_keys.add(point.state_key)
        points.append(point)
    points.sort(key=lambda item: item.idx)
    return FrontFeed(
        points=tuple(points),
        status=status,
        generation=generation,
        summary=summary,
        baseline=feed_baseline,
    )


def load_points(path: str | Path = DEFAULT_DATASET) -> list[FrontPoint]:
    """Load front points and return them as a list (legacy API)."""

    return list(load_feed(path).points)


def load_baseline(path: str | Path = DEFAULT_BASELINE) -> Baseline | None:
    """Load the optional baseline used for reference lines and deltas."""

    path = Path(path)
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DatasetError(f"Не удалось прочитать baseline {path}: {exc}") from exc
    if not isinstance(raw, Mapping):
        raise DatasetError("baseline должен быть JSON-объектом")

    def optional(key: str) -> float | None:
        value = raw.get(key)
        if value is None:
            return None
        return _as_finite_float(value, key, -1)

    points_used = raw.get("pointsUsed")
    try:
        points_used_int = int(points_used) if points_used is not None else None
    except (TypeError, ValueError):
        points_used_int = None
    return Baseline(ehp=optional("E0"), dps=optional("F0"), points_used=points_used_int)


def baseline_for_dataset(path: str | Path) -> Baseline | None:
    """Find a baseline beside a dataset, or use the workspace default for its demo file."""

    path = Path(path)
    for candidate in (path.parent / "baseline.json", path.parent / "out" / "baseline.json"):
        if candidate.is_file():
            try:
                return load_baseline(candidate)
            except DatasetError:
                return None
    if path.resolve() == DEFAULT_DATASET.resolve():
        try:
            return load_baseline(DEFAULT_BASELINE)
        except DatasetError:
            return None
    return None


def format_number(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:,.0f}".replace(",", "\u2009")


def percent_delta(value: float, reference: float | None) -> float | None:
    if reference is None or abs(reference) < 1e-12:
        return None
    return (value / reference - 1.0) * 100.0


def choose_initial_point(points: list[FrontPoint]) -> FrontPoint:
    """Prefer the main knee highlight, then the first point as a stable fallback."""

    for predicate in (
        lambda point: point.knee_utopia,
        lambda point: point.knee_chord,
        lambda point: point.baseline_dominator,
    ):
        for point in points:
            if predicate(point):
                return point
    return points[0]
