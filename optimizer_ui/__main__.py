"""Launch the standalone optimizer interface prototype."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .data import DEFAULT_DATASET, DatasetError, baseline_for_dataset, load_baseline, load_feed
from .bridge import BridgePoller
from .window import OptimizerWindow, create_application
from .watch import FrontFileWatcher


DEFAULT_LIVE_FEED = Path(__file__).resolve().parent.parent / "_pob_headless" / "opt2" / "out" / "live_front.json"


def default_data_path() -> Path:
    """Prefer the live feed (has nodes/choices) over the legacy demo array."""
    return DEFAULT_LIVE_FEED if DEFAULT_LIVE_FEED.is_file() else DEFAULT_DATASET


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Standalone PySide6 + pyqtgraph prototype for the PoE2 tree optimizer.")
    parser.add_argument("--data", type=Path, default=None, help="Pareto front JSON or live optimizer-feed JSON (default: live_front.json if present, else pareto_front.json)")
    parser.add_argument("--baseline", type=Path, default=None, help="Optional baseline.json for reference lines and deltas")
    parser.add_argument("--watch", action="store_true", help="Reload the feed file automatically when the optimizer replaces it")
    parser.add_argument("--watch-interval-ms", type=int, default=500, help="File polling interval in milliseconds (default 500)")
    parser.add_argument("--no-bridge", action="store_true", help="Do not look for a running PoB optimizer bridge")
    parser.add_argument("--keep-pob-focused", action="store_true", help="Do not activate this window (PoB keeps rendering and serving the bridge)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    data_path = args.data or default_data_path()
    try:
        initial_feed = load_feed(data_path)
    except DatasetError as exc:
        print(f"Ошибка данных: {exc}", file=sys.stderr)
        return 2

    try:
        if args.baseline is not None:
            baseline = load_baseline(args.baseline)
        else:
            baseline = baseline_for_dataset(data_path) or initial_feed.baseline
    except DatasetError as exc:
        print(f"Ошибка baseline: {exc}", file=sys.stderr)
        return 2

    app = create_application(sys.argv[:1])
    window = OptimizerWindow(initial_feed.points, baseline, source_label=data_path.name, keep_pob_focused=args.keep_pob_focused)
    window.apply_feed(initial_feed, baseline, source_label=data_path.name, dataset_path=data_path)
    if args.watch:
        watcher = FrontFileWatcher(data_path, args.watch_interval_ms, parent=window)
        watcher.feed_changed.connect(
            lambda feed: window.apply_feed(feed, baseline, source_label=data_path.name, dataset_path=data_path)
        )
        watcher.error.connect(lambda message: window.statusBar().showMessage(message, 5000))
        window._feed_watcher = watcher
        watcher.start()
    window.show()
    if not args.no_bridge:
        poller = BridgePoller(window)
        poller.connected.connect(lambda client, status: window.set_bridge_client(client))
        poller.disconnected.connect(lambda reason: window.set_bridge_client(None))
        window._bridge_poller = poller
        poller.start()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
