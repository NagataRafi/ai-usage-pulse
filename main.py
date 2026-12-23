"""Start the AI Usage Pulse Windows tray monitor."""

from __future__ import annotations

import logging
from pathlib import Path

from src.database import UsageDatabase
from src.pricing import PricingEngine
from src.proxy import ProxyController
from src.tray import TrayApplication
from src.watcher import SessionWatcher


def main() -> None:
    root = Path(__file__).resolve().parent
    data_dir = root / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(data_dir / "ai-usage-pulse.log", encoding="utf-8")],
    )
    database = UsageDatabase(data_dir / "usage.db")
    pricing = PricingEngine(root / "config" / "pricing.json")
    proxy = ProxyController(database, pricing)
    watcher = SessionWatcher(
        database, pricing, state_path=data_dir / "watcher_state.json"
    )
    tray = TrayApplication(proxy, database, data_dir, watcher)

    try:
        try:
            watcher.start()
        except Exception:
            logging.getLogger(__name__).exception("Unable to start VS Code session watcher")
        tray.run()
    finally:
        try:
            watcher.stop()
        finally:
            proxy.stop()


if __name__ == "__main__":
    main()
