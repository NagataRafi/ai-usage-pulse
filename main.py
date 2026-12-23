"""Start the AI Usage Pulse Windows tray monitor."""

from __future__ import annotations

import logging
from pathlib import Path

from src.database import UsageDatabase
from src.pricing import PricingEngine
from src.proxy import ProxyController
from src.tray import TrayApplication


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
    tray = TrayApplication(proxy, database, root / "data")

    try:
        tray.run()
    finally:
        proxy.stop()


if __name__ == "__main__":
    main()
