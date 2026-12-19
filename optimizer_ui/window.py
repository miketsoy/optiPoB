"""PySide6 window for exploring Pareto-front candidates."""

from __future__ import annotations

from html import escape
from pathlib import Path
from typing import Any, Iterable

import pyqtgraph as pg
from PySide6.QtCore import QEvent, QObject, QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QKeySequence, QPen, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from .data import (
    Baseline,
    DatasetError,
    FrontFeed,
    FrontPoint,
    baseline_for_dataset,
    choose_initial_point,
    format_number,
    load_feed,
    percent_delta,
)
from .theme import COLORS


PLOT_BACKGROUND = "#0e1520"


class MetricCard(QFrame):
    """A compact metric block in the details sidebar."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("metricCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 10)
        layout.setSpacing(1)

        title_label = QLabel(title)
        title_label.setObjectName("metricTitle")
        self.value_label = QLabel("—")
        self.value_label.setObjectName("metricValue")
        self.delta_label = QLabel("")
        self.delta_label.setObjectName("nodeInfo")

        layout.addWidget(title_label)
        layout.addWidget(self.value_label)
        layout.addWidget(self.delta_label)

    def set_value(self, value: float, delta: float | None) -> None:
        self.value_label.setText(format_number(value))
        if delta is None:
            self.delta_label.setText("baseline не задан")
            self.delta_label.setStyleSheet("color: #92a2b8;")
            return
        arrow = "▲" if delta > 0 else "▼" if delta < 0 else "■"
        color = COLORS["positive"] if delta > 0 else COLORS["negative"] if delta < 0 else COLORS["muted"]
        self.delta_label.setText(f"{arrow} {abs(delta):.1f}% к baseline")
        self.delta_label.setStyleSheet(f"color: {color}; font-weight: 600;")


class OptimizerWindow(QMainWindow):
    """The independent optimizer workspace.

    The window knows only about front points and a baseline. The handoff signal is
    the seam where a PoB bridge can later be connected without changing this UI.
    """

    handoff_requested = Signal(object)

    def __init__(
        self,
        points: Iterable[FrontPoint],
        baseline: Baseline | None = None,
        *,
        source_label: str | None = None,
        parent: QWidget | None = None,
        keep_pob_focused: bool = False,
    ) -> None:
        super().__init__(parent)
        # PoB pauses its OnFrame loop while its window is inactive, and the bridge
        # is served from OnFrame. A no-activate tool window keeps PoB active (and
        # rendering) while the user clicks points here. Keyboard shortcuts need
        # window activation, so they are unavailable in this mode.
        self._keep_pob_focused = keep_pob_focused
        if keep_pob_focused:
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            self.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus, True)
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        point_list = list(points)
        if not point_list:
            raise ValueError("Нельзя создать окно без точек фронта")

        self._points: list[FrontPoint] = []
        self._by_idx: dict[int, FrontPoint] = {}
        self._order: list[int] = []
        self._position: dict[int, int] = {}
        self._baseline: Baseline | None = baseline
        self._source_label = source_label or "демо-данные"
        self._dataset_path: Path | None = None
        self.selected_idx: int | None = None
        self._selection_marker: pg.ScatterPlotItem | None = None
        self._feed_status: str | None = None
        self._bridge_client: Any | None = None
        self._snapshot_id: str | None = None
        self._last_preview_point: str | None = None
        self._last_auto_preview_key: str | None = None
        self._preview_stale = False
        self._snapshot_retry_pending = False
        self._snapshot_retries = 0

        self.setWindowTitle("PoE2 Tree Optimizer — UI prototype")
        self.setMinimumSize(1050, 680)
        self.resize(1360, 850)

        self._build_layout()
        self._handoff_btn.clicked.connect(self._request_handoff)
        self._prev_btn.clicked.connect(self.previous_point)
        self._next_btn.clicked.connect(self.next_point)
        self._open_btn.clicked.connect(self._choose_file)
        self._reset_view_btn.clicked.connect(self._reset_view)

        self._previous_shortcut = QShortcut(QKeySequence("Left"), self)
        self._next_shortcut = QShortcut(QKeySequence("Right"), self)
        self._previous_shortcut.activated.connect(self.previous_point)
        self._next_shortcut.activated.connect(self.next_point)

        self.set_points(point_list, baseline, source_label=self._source_label)

    # ------------------------------------------------------------------ layout

    def _build_layout(self) -> None:
        central = QWidget(self)
        central.setObjectName("centralRoot")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_header())

        content = QWidget(central)
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(18, 16, 18, 14)
        content_layout.setSpacing(12)

        splitter = QSplitter(Qt.Orientation.Horizontal, content)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self._build_plot_card())
        splitter.addWidget(self._build_side_panel())
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 0)
        splitter.setSizes([920, 360])
        content_layout.addWidget(splitter, 1)
        root.addWidget(content, 1)

        status = QStatusBar(self)
        self._nav_status = QLabel("Выберите точку на графике")
        status.addWidget(self._nav_status, 1)
        self.setStatusBar(status)

    def _build_header(self) -> QWidget:
        header = QFrame()
        header.setObjectName("headerBar")
        layout = QHBoxLayout(header)
        layout.setContentsMargins(22, 14, 22, 14)
        layout.setSpacing(14)

        title_column = QVBoxLayout()
        title_column.setSpacing(2)
        title = QLabel("PoE2 Tree Optimizer")
        title.setObjectName("appTitle")
        self._subtitle = QLabel("")
        self._subtitle.setObjectName("appSubtitle")
        title_column.addWidget(title)
        title_column.addWidget(self._subtitle)
        layout.addLayout(title_column)
        layout.addStretch(1)

        self._open_btn = QPushButton("Открыть JSON…")
        self._open_btn.setToolTip("Загрузить другой массив точек фронта")
        layout.addWidget(self._open_btn)

        self._connection_badge = QLabel("ДЕМО · PoB не подключён")
        self._connection_badge.setObjectName("demoBadge")
        layout.addWidget(self._connection_badge)
        self._resync_btn = QPushButton("Обновить снимок PoB")
        self._resync_btn.setToolTip("Заново снять входы билда в PoB (после правок предметов/конфига/дерева)")
        self._resync_btn.hide()
        self._resync_btn.clicked.connect(self._resync_snapshot)
        layout.addWidget(self._resync_btn)
        return header

    def _build_plot_card(self) -> QWidget:
        card = QFrame()
        card.setObjectName("plotCard")
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(9)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self._legend_label = QLabel("")
        self._legend_label.setObjectName("legendLabel")
        self._legend_label.setTextFormat(Qt.TextFormat.RichText)
        self._legend_label.setWordWrap(True)
        toolbar.addWidget(self._legend_label, 1)

        self._reset_view_btn = QPushButton("Сбросить вид")
        self._reset_view_btn.setToolTip("Вернуть масштаб и положение графика")
        toolbar.addWidget(self._reset_view_btn)
        self._prev_btn = QPushButton("← Пред.")
        self._prev_btn.setToolTip("Предыдущая точка фронта (←)")
        self._next_btn = QPushButton("След. →")
        self._next_btn.setToolTip("Следующая точка фронта (→)")
        toolbar.addWidget(self._prev_btn)
        toolbar.addWidget(self._next_btn)
        layout.addLayout(toolbar)

        self._plot = pg.PlotWidget(background=PLOT_BACKGROUND)
        self._plot.setMinimumHeight(430)
        self._plot.setMenuEnabled(False)
        self._plot.hideButtons()
        self._plot.showGrid(x=True, y=True, alpha=0.16)
        plot_item = self._plot.getPlotItem()
        plot_item.setLabel("bottom", "Total EHP", color=COLORS["muted"])
        plot_item.setLabel("left", "Full DPS", color=COLORS["muted"])
        for axis_name in ("bottom", "left"):
            axis = plot_item.getAxis(axis_name)
            axis.setPen(pg.mkPen(COLORS["card_border"], width=1))
            axis.setTextPen(pg.mkPen(COLORS["muted"]))
        plot_item.getViewBox().setBorder(pg.mkPen(COLORS["card_border"]))
        layout.addWidget(self._plot, 1)

        self._hover_label = QLabel("Наведите курсор на точку, чтобы увидеть её метрики")
        self._hover_label.setObjectName("hoverLabel")
        self._hover_label.setTextFormat(Qt.TextFormat.RichText)
        self._hover_label.setWordWrap(True)
        self._hover_label.setMinimumHeight(22)
        layout.addWidget(self._hover_label)

        self._plot.scene().sigMouseMoved.connect(self._on_mouse_moved)
        self._plot.viewport().installEventFilter(self)
        return card

    def _build_side_panel(self) -> QWidget:
        card = QFrame()
        card.setObjectName("sideCard")
        card.setMinimumWidth(332)
        card.setMaximumWidth(390)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(9)

        section = QLabel("ВЫБРАННАЯ ТОЧКА")
        section.setObjectName("sectionLabel")
        layout.addWidget(section)

        self._index_label = QLabel("")
        self._index_label.setObjectName("pointIndex")
        layout.addWidget(self._index_label)

        self._title_label = QLabel("")
        self._title_label.setObjectName("pointTitle")
        self._title_label.setWordWrap(True)
        layout.addWidget(self._title_label)

        self._flags_label = QLabel("")
        self._flags_label.setObjectName("flagsLabel")
        self._flags_label.setWordWrap(True)
        layout.addWidget(self._flags_label)

        self._dps_card = MetricCard("FULL DPS")
        self._ehp_card = MetricCard("TOTAL EHP")
        layout.addWidget(self._dps_card)
        layout.addWidget(self._ehp_card)

        attrs_title = QLabel("АТРИБУТЫ")
        attrs_title.setObjectName("sectionLabel")
        layout.addSpacing(3)
        layout.addWidget(attrs_title)
        self._attrs_label = QLabel("")
        self._attrs_label.setObjectName("attrsLabel")
        self._attrs_label.setTextFormat(Qt.TextFormat.RichText)
        self._attrs_label.setWordWrap(True)
        layout.addWidget(self._attrs_label)

        self._requirements_label = QLabel("")
        self._requirements_label.setObjectName("nodeInfo")
        self._requirements_label.setTextFormat(Qt.TextFormat.RichText)
        self._requirements_label.setWordWrap(True)
        layout.addWidget(self._requirements_label)

        self._nodes_label = QLabel("")
        self._nodes_label.setObjectName("nodeInfo")
        layout.addWidget(self._nodes_label)
        layout.addStretch(1)

        self._handoff_btn = QPushButton("Вернуть дерево в PoB")
        self._handoff_btn.setObjectName("primaryButton")
        self._handoff_btn.setEnabled(False)
        self._handoff_btn.setToolTip("Вызвать передачу выбранного кандидата в PoB")
        layout.addWidget(self._handoff_btn)

        self._commit_btn = QPushButton("Сохранить в PoB как новое дерево")
        self._commit_btn.setEnabled(False)
        self._commit_btn.setToolTip("Добавить выбранное дерево отдельным Spec и отметить билд изменённым (Ctrl+S — сохранить)")
        self._commit_btn.clicked.connect(self._commit_selected)
        layout.addWidget(self._commit_btn)

        self._handoff_hint = QLabel("Кнопка вызывает интерфейсный сигнал. Мост PoB пока не подключён, поэтому билд не изменится.")
        self._handoff_hint.setObjectName("mutedLabel")
        self._handoff_hint.setWordWrap(True)
        layout.addWidget(self._handoff_hint)

        self._banner = QLabel("")
        self._banner.setObjectName("bannerLabel")
        self._banner.setWordWrap(True)
        self._banner.hide()
        layout.addWidget(self._banner)
        return card

    # -------------------------------------------------------------------- data

    def set_points(
        self,
        points: Iterable[FrontPoint],
        baseline: Baseline | None = None,
        *,
        source_label: str | None = None,
        dataset_path: Path | None = None,
        feed_status: str | None = None,
        preserve_selection: bool = False,
    ) -> None:
        point_list = list(points)
        if not point_list:
            raise ValueError("Нельзя показать пустой набор точек фронта")

        keep_key: str | None = None
        if preserve_selection and self.selected_idx is not None:
            selected = self._by_idx.get(self.selected_idx)
            if selected is not None:
                keep_key = selected.state_key

        self._points = sorted(point_list, key=lambda item: item.idx)
        self._by_idx = {point.idx: point for point in self._points}
        self._order = [point.idx for point in self._points]
        self._position = {idx: position for position, idx in enumerate(self._order)}
        self._baseline = baseline
        self._source_label = source_label or "демо-данные"
        self._dataset_path = dataset_path
        self._feed_status = feed_status
        self.selected_idx = None

        subtitle_parts = ["Локальный прототип интерфейса", self._source_label, f"{len(self._points)} точек фронта"]
        if feed_status and feed_status != "snapshot":
            subtitle_parts.append(feed_status)
        self._subtitle.setText(" · ".join(subtitle_parts))
        self._hover_label.setText("Наведите курсор на точку, чтобы увидеть её метрики")
        self._banner.hide()
        self._draw_plot()
        self._update_legend()

        initial = choose_initial_point(self._points)
        if keep_key is not None:
            initial = next((point for point in self._points if point.state_key == keep_key), initial)
        self.select_point(initial.idx)

    def apply_feed(
        self,
        feed: FrontFeed,
        baseline: Baseline | None = None,
        *,
        source_label: str | None = None,
        dataset_path: Path | None = None,
    ) -> None:
        """Apply a live snapshot while keeping the selected tree state if possible."""

        effective_baseline = baseline
        if feed.baseline is not None and feed.baseline.complete:
            effective_baseline = feed.baseline
        if effective_baseline is None:
            effective_baseline = self._baseline
        self.set_points(
            feed.points,
            effective_baseline,
            source_label=source_label or self._source_label,
            dataset_path=dataset_path or self._dataset_path,
            feed_status=feed.status,
            preserve_selection=True,
        )

    def _point_color(self, point: FrontPoint) -> QColor:
        if point.knee_utopia:
            return QColor(COLORS["pink"])
        if point.knee_chord:
            return QColor(COLORS["warn"])
        return QColor(COLORS["accent"])

    def _scatter_spots(self) -> list[dict[str, Any]]:
        spots: list[dict[str, Any]] = []
        for point in self._points:
            is_knee = point.knee_utopia or point.knee_chord
            pen = pg.mkPen(COLORS["positive"] if point.baseline_dominator else COLORS["bg"], width=2)
            spots.append(
                {
                    "pos": (point.ehp, point.dps),
                    "data": point.idx,
                    "size": 14 if is_knee else 10,
                    "symbol": "star" if is_knee else "o",
                    "brush": pg.mkBrush(self._point_color(point)),
                    "pen": pen,
                }
            )
        return spots

    def _draw_plot(self) -> None:
        self._plot.clear()
        self._scatter = pg.ScatterPlotItem(spots=self._scatter_spots())
        self._scatter.setZValue(10)
        self._scatter.sigClicked.connect(self._on_scatter_clicked)
        self._plot.addItem(self._scatter)

        baseline = self._baseline
        if baseline is not None and baseline.complete:
            line_pen = pg.mkPen("#afbed2", width=1, style=Qt.PenStyle.DashLine)
            self._plot.addItem(pg.InfiniteLine(pos=baseline.ehp, angle=90, pen=line_pen, movable=False))
            self._plot.addItem(pg.InfiniteLine(pos=baseline.dps, angle=0, pen=line_pen, movable=False))
            baseline_marker = pg.ScatterPlotItem(
                x=[baseline.ehp],
                y=[baseline.dps],
                symbol="x",
                size=18,
                pen=pg.mkPen("#f4f8ff", width=2),
                brush=pg.mkBrush("#f4f8ff"),
            )
            baseline_marker.setZValue(11)
            self._plot.addItem(baseline_marker)

        self._selection_marker = pg.ScatterPlotItem(
            symbol="o",
            size=25,
            pen=pg.mkPen("#f8fbff", width=2),
            brush=pg.mkBrush(0, 0, 0, 0),
        )
        # Keep the selection ring below the scatter layer: a large topmost ring
        # would otherwise swallow clicks aimed at tightly clustered neighbours.
        self._selection_marker.setZValue(5)
        self._selection_marker.setVisible(False)
        self._plot.addItem(self._selection_marker)
        self._plot.autoRange(padding=0.08)

    def _update_legend(self) -> None:
        baseline = self._baseline
        baseline_html = "baseline не задан"
        if baseline is not None and baseline.complete:
            baseline_html = (
                f"<span style='color:#f4f8ff'>× baseline:</span> "
                f"{format_number(baseline.dps)} DPS · {format_number(baseline.ehp)} EHP"
            )
        self._legend_label.setText(
            "<span style='color:#4ea8ff'>●</span> точки фронта&nbsp;&nbsp; "
            "<span style='color:#ffbf69'>★</span> knee&nbsp;&nbsp; "
            "<span style='color:#f4f8ff'>" + baseline_html + "</span>"
        )

    # ---------------------------------------------------------------- selection

    def select_point(self, idx: int) -> None:
        """Select a point by its optimizer idx and refresh all linked views."""

        point = self._by_idx.get(idx)
        if point is None:
            raise KeyError(idx)
        changed = self.selected_idx != idx
        self.selected_idx = idx

        if self._selection_marker is not None:
            self._selection_marker.setData(x=[point.ehp], y=[point.dps])
            self._selection_marker.setVisible(True)

        position = self._position[idx] + 1
        self._index_label.setText(f"ТОЧКА {position} / {len(self._points)}  ·  ID {idx}")
        self._title_label.setText(point.title)
        self._flags_label.setText(" · ".join(point.flags) if point.flags else "Обычная точка фронта")
        self._flags_label.setStyleSheet(
            f"color: {COLORS['warn'] if point.flags else COLORS['muted']};"
        )

        dps_delta = percent_delta(point.dps, self._baseline.dps if self._baseline else None)
        ehp_delta = percent_delta(point.ehp, self._baseline.ehp if self._baseline else None)
        self._dps_card.set_value(point.dps, dps_delta)
        self._ehp_card.set_value(point.ehp, ehp_delta)

        self._attrs_label.setText(
            "&nbsp;&nbsp; ".join(
                f"<span style='color:#92a2b8'>{label}</span>&nbsp;<b>{format_number(value)}</b>"
                for label, value in (
                    ("Сила", point.strength),
                    ("Ловкость", point.dexterity),
                    ("Интеллект", point.intelligence),
                )
            )
        )
        requirements = (
            (point.strength, point.req_strength),
            (point.dexterity, point.req_dexterity),
            (point.intelligence, point.req_intelligence),
        )
        if all(required is not None for _, required in requirements):
            ok = all(value + 1e-9 >= required for value, required in requirements if required is not None)
            color = COLORS["positive"] if ok else COLORS["negative"]
            self._requirements_label.setText(
                "Требования к атрибутам: "
                f"<span style='color:{color}; font-weight:600'>{'выполнены' if ok else 'не выполнены'}</span>"
                f"&nbsp; (нужно {format_number(point.req_strength)} / "
                f"{format_number(point.req_dexterity)} / {format_number(point.req_intelligence)})"
            )
        else:
            self._requirements_label.setText("Требования к атрибутам: нет данных")
        self._nodes_label.setText(f"Узлов в наборе: {point.nodes_count}")

        self._prev_btn.setEnabled(len(self._points) > 1)
        self._next_btn.setEnabled(len(self._points) > 1)
        self._handoff_btn.setEnabled(True)
        self._commit_btn.setEnabled(self._bridge_client is not None)
        self._nav_status.setText(
            f"Точка {position} из {len(self._points)} · idx {idx} · "
            f"{format_number(point.dps)} DPS / {format_number(point.ehp)} EHP"
        )
        if changed:
            self._banner.hide()
        if changed or point.state_key != self._last_auto_preview_key:
            self._auto_preview()

    def _step(self, amount: int) -> None:
        if not self._order:
            return
        if self.selected_idx is None:
            self.select_point(self._order[0])
            return
        position = (self._position[self.selected_idx] + amount) % len(self._order)
        self.select_point(self._order[position])

    def previous_point(self) -> None:
        self._step(-1)

    def next_point(self) -> None:
        self._step(1)

    def _reset_view(self) -> None:
        self._plot.autoRange(padding=0.08)

    # --------------------------------------------------------------- interaction

    def _on_scatter_clicked(self, *args: Any) -> None:
        # pyqtgraph 0.14 emits (scatter, points, event). ``points`` is a NumPy
        # array of every spot under the cursor, not a Python list. Nearby Pareto
        # points can share the same few pixels, so use the one nearest the click.
        if len(args) < 2 or args[1] is None or len(args[1]) == 0:
            return
        spots = args[1]
        chosen = spots[0]
        event = args[2] if len(args) > 2 else None
        click_pos = event.pos() if event is not None and hasattr(event, "pos") else None
        if click_pos is not None:
            chosen = min(
                spots,
                key=lambda spot: (spot.pos().x() - click_pos.x()) ** 2
                + (spot.pos().y() - click_pos.y()) ** 2,
            )
        data = chosen.data()
        if data is not None:
            self.select_point(int(data))

    def _on_mouse_moved(self, scene_pos: QPointF) -> None:
        view_box = self._plot.plotItem.vb
        if not view_box.sceneBoundingRect().contains(scene_pos):
            return
        nearest: FrontPoint | None = None
        best_distance = 14.0 ** 2
        for point in self._points:
            point_scene_pos = view_box.mapViewToScene(QPointF(point.ehp, point.dps))
            distance = (point_scene_pos.x() - scene_pos.x()) ** 2 + (point_scene_pos.y() - scene_pos.y()) ** 2
            if distance < best_distance:
                best_distance = distance
                nearest = point
        if nearest is None:
            self._hover_label.setText("Наведите курсор на точку, чтобы увидеть её метрики")
            return
        self._hover_label.setText(
            f"<span style='color:#f4f8ff'><b>{escape(nearest.title)}</b></span>"
            f"&nbsp;&nbsp; <span style='color:#4ea8ff'>Full DPS</span> <b>{format_number(nearest.dps)}</b>"
            f"&nbsp;&nbsp; <span style='color:#4ea8ff'>Total EHP</span> <b>{format_number(nearest.ehp)}</b>"
        )

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # type: ignore[name-defined]
        if watched is self._plot.viewport() and event.type() == QEvent.Type.Leave:
            self._hover_label.setText("Наведите курсор на точку, чтобы увидеть её метрики")
        return super().eventFilter(watched, event)

    def _request_handoff(self) -> None:
        if self.selected_idx is None:
            return
        point = self._by_idx[self.selected_idx]
        idx = self.selected_idx
        if self._bridge_client is None:
            self._set_banner(f"Кандидат ID {idx} выбран для передачи. Это демо: мост PoB не подключён, билд не изменён.")
        else:
            # The button is an explicit retry: ignore the state_key dedup and send again.
            self._preview_point(point)
        self.handoff_requested.emit(point)

    def _auto_preview(self) -> None:
        """Preview the newly selected tree without an extra button press."""
        if self._bridge_client is None or self.selected_idx is None:
            return
        point = self._by_idx[self.selected_idx]
        if point.state_key == self._last_auto_preview_key:
            return
        if self._preview_stale:
            # Do not hammer PoB with the same stale snapshot; wait for resync/reconnect.
            return
        if self._snapshot_id is None:
            self._set_banner("Снимок PoB ещё не получен — нажмите «Обновить снимок PoB», затем выберите точку ещё раз.")
            return
        self._last_auto_preview_key = point.state_key
        self._preview_point(point)

    def _preview_point(self, point: FrontPoint) -> bool:
        """Send PREVIEW_TREE for one point; returns True when PoB accepted it."""
        try:
            result = self._bridge_client.preview_tree(point, snapshot_id=self._snapshot_id)
        except Exception as exc:  # BridgeError from bridge.py (kept loose for fake clients in tests)
            if getattr(exc, "code", "") == "STALE_SNAPSHOT":
                self._preview_stale = True
            self._set_banner(self._describe_bridge_error(exc))
            return False
        self._preview_stale = False
        self._last_preview_point = point.state_key
        self._last_auto_preview_key = point.state_key
        title = str(result.get("activeSpecTitle") or point.title)
        self._set_banner(
            f"Предпросмотр в PoB: {title} · узлов {result.get('pointsUsed', 0)}. "
            "Исходное дерево не изменено; «Сохранить в PoB» добавит это дерево отдельным Spec."
        )
        return True

    def _set_banner(self, text: str) -> None:
        self._banner.setText(text)
        self._banner.show()

    @staticmethod
    def _describe_bridge_error(exc: Exception) -> str:
        code = getattr(exc, "code", "")
        message = getattr(exc, "message", str(exc))
        if code == "STALE_SNAPSHOT":
            return "PoB: билд изменился после снимка. Нажмите «Обновить снимок PoB» и повторите."
        if code == "UNSUPPORTED":
            return f"PoB: дерево не поддерживается мостом — {message}"
        if code == "CONNECTION":
            return f"PoB: связь потеряна — {message}"
        return f"PoB отклонил запрос [{code or 'ERROR'}]: {message}"

    # ------------------------------------------------------------------- bridge

    def set_bridge_client(self, client: Any | None) -> None:
        """Attach/detach a live bridge client and refresh connection UI."""
        self._bridge_client = client
        self._snapshot_id = None
        self._last_preview_point = None
        self._last_auto_preview_key = None
        self._preview_stale = False
        self._snapshot_retries = 0
        self._snapshot_retry_pending = False
        if client is None:
            self._connection_badge.setText("ДЕМО · PoB не подключён")
            self._resync_btn.hide()
            self._commit_btn.setEnabled(False)
            self._handoff_hint.setText("Мост PoB не подключён. Запустите PoB с установленным Modules/OptimizerBridge.lua.")
            return
        self._resync_btn.show()
        self._commit_btn.setEnabled(self.selected_idx is not None)
        self._handoff_hint.setText("Предпросмотр запускается автоматически при выборе точки. «Вернуть дерево в PoB» — повторить его вручную. Исходное дерево не меняется; сохранение — отдельной кнопкой.")
        self._refresh_snapshot()

    def _refresh_snapshot(self) -> bool:
        client = self._bridge_client
        if client is None:
            return False
        # GET_BUILD returns the whole build XML. PoB serves it across render
        # frames, and a background PoB renders slowly, so be patient here.
        try:
            result = client.get_build(timeout=8.0)
        except Exception as exc:
            self._snapshot_id = None
            self._snapshot_retries += 1
            if getattr(exc, "code", "") == "CONNECTION" and self._snapshot_retries <= 20:
                self._connection_badge.setText("PoB: жду снимок…")
                self._set_banner("PoB отвечает медленно (окно в фоне) — повторяю снимок…")
                if not self._snapshot_retry_pending:
                    self._snapshot_retry_pending = True
                    QTimer.singleShot(2000, self, self._retry_snapshot)
            else:
                self._connection_badge.setText("PoB: ошибка снимка")
                self._set_banner(self._describe_bridge_error(exc))
            return False
        self._snapshot_retries = 0
        self._snapshot_id = str(result.get("snapshotId") or "") or None
        build_name = result.get("buildName") or "билд"
        self._connection_badge.setText(f"PoB: подключён · {build_name}")
        self._set_banner(f"Снимок PoB получен: {build_name}, дерево №{result.get('activeSpecIndex', '?')}.")
        return True

    def _retry_snapshot(self) -> None:
        self._snapshot_retry_pending = False
        if self._bridge_client is not None:
            self._refresh_snapshot()

    def _resync_snapshot(self) -> None:
        self._snapshot_retries = 0
        if self._refresh_snapshot():
            self._last_preview_point = None
            self._last_auto_preview_key = None
            self._preview_stale = False

    @staticmethod
    def _spec_payload(point: FrontPoint) -> dict[str, Any]:
        return {
            "title": point.title,
            "nodes": list(point.nodes),
            "choices": [list(pair) for pair in point.choices],
            "stateKey": point.state_key,
        }

    def _commit_selected(self) -> None:
        if self.selected_idx is None or self._bridge_client is None:
            return
        point = self._by_idx[self.selected_idx]
        try:
            result = self._bridge_client.commit_specs(
                [self._spec_payload(point)], select_index=1, snapshot_id=self._snapshot_id
            )
        except Exception as exc:
            self._set_banner(self._describe_bridge_error(exc))
            return
        self._last_preview_point = None
        self._refresh_snapshot()
        self._set_banner(
            f"Дерево «{point.title}» добавлено в PoB как Spec №{result.get('activeSpecIndex', '?')}. "
            "Билд помечен изменённым — сохраните его в PoB (Ctrl+S)."
        )

    def closeEvent(self, event: Any) -> None:  # noqa: N802 (Qt naming)
        client = self._bridge_client
        if client is not None and self._last_preview_point is not None:
            try:
                client.restore_baseline()
            except Exception:
                pass
        self._last_preview_point = None
        super().closeEvent(event)
    # ------------------------------------------------------------ loading files

    def _choose_file(self) -> None:
        start_dir = self._dataset_path.parent if self._dataset_path else Path.cwd()
        path_text, _ = QFileDialog.getOpenFileName(
            self,
            "Открыть точки фронта",
            str(start_dir),
            "JSON с точками фронта (*.json);;Все файлы (*.*)",
        )
        if not path_text:
            return
        path = Path(path_text)
        try:
            feed = load_feed(path)
        except DatasetError as exc:
            QMessageBox.warning(self, "Не удалось загрузить точки", str(exc))
            return
        baseline = baseline_for_dataset(path) or feed.baseline
        self.set_points(feed.points, baseline, source_label=path.name, dataset_path=path, feed_status=feed.status)

    def load_path(self, path: str | Path, baseline: Baseline | None = None) -> None:
        """Programmatic dataset loading, also used by smoke tests."""

        path = Path(path)
        feed = load_feed(path)
        if baseline is None:
            baseline = baseline_for_dataset(path) or feed.baseline
        self.set_points(feed.points, baseline, source_label=path.name, dataset_path=path, feed_status=feed.status)


def create_application(argv: list[str] | None = None) -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(argv or [])
    assert isinstance(app, QApplication)
    app.setApplicationName("PoE2 Tree Optimizer UI")
    app.setOrganizationName("PoE2 Optimizer")
    app.setStyle("Fusion")
    app.setStyleSheet("")
    from .theme import STYLE_SHEET

    app.setStyleSheet(STYLE_SHEET)
    return app
