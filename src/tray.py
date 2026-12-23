"""Windows system tray user interface."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

import pystray
from PIL import Image, ImageDraw

from src.database import UsageDatabase
from src.proxy import ProxyController
from src.watcher import SessionWatcher

LOGGER = logging.getLogger(__name__)


def _make_icon() -> Image.Image:
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((5, 5, 59, 59), radius=14, fill=(27, 41, 56, 255))
    draw.line((14, 35, 23, 35, 28, 21, 37, 44, 42, 31, 51, 31), fill=(53, 220, 159, 255), width=5)
    return image


class TrayApplication:
    def __init__(
        self,
        proxy: ProxyController,
        database: UsageDatabase,
        data_dir: str | Path = "data",
        watcher: SessionWatcher | None = None,
    ) -> None:
        self.proxy = proxy
        self.database = database
        self.watcher = watcher
        self.data_dir = Path(data_dir).resolve()
        self.icon = pystray.Icon(
            "ai-usage-pulse",
            _make_icon(),
            "AI Usage Pulse",
            menu=pystray.Menu(
                pystray.MenuItem(lambda _: self._proxy_status(), None, enabled=False),
                pystray.MenuItem(lambda _: self._watcher_status(), None, enabled=False),
                pystray.MenuItem(lambda _: self._today_status(), None, enabled=False),
                pystray.MenuItem(lambda _: self._month_status(), None, enabled=False),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(self._toggle_text, self._toggle_proxy),
                pystray.MenuItem("Reset Statistik Hari Ini", self._reset_today),
                pystray.MenuItem("Buka Folder Data", self._open_data),
                pystray.MenuItem("Keluar", self._quit),
            ),
        )

    def _proxy_status(self) -> str:
        return f"Proxy: {'Aktif di port 8787' if self.proxy.is_running else 'Berhenti'}"

    def _today_status(self) -> str:
        summary = self.database.today_summary()
        return (
            f"Hari ini: {summary.input_tokens + summary.output_tokens:,} token | "
            f"${summary.cost_usd:.4f} / Rp{summary.cost_idr:,.0f}"
        )

    def _watcher_status(self) -> str:
        active = self.watcher is not None and self.watcher.is_running
        return f"Watcher VS Code: {'Aktif' if active else 'Berhenti'}"

    def _month_status(self) -> str:
        summary = self.database.month_summary()
        return f"Bulan ini: {summary.input_tokens + summary.output_tokens:,} token"

    def _toggle_text(self, _: pystray.MenuItem) -> str:
        return "Stop Proxy" if self.proxy.is_running else "Start Proxy"

    def _toggle_proxy(self, _: pystray.MenuItem) -> None:
        try:
            if self.proxy.is_running:
                self.proxy.stop()
            else:
                self.proxy.start()
        except Exception:
            LOGGER.exception("Unable to toggle proxy")
        self.icon.update_menu()

    def _reset_today(self, _: pystray.MenuItem) -> None:
        try:
            self.database.reset_today()
        except Exception:
            LOGGER.exception("Unable to reset today's statistics")
        self.icon.update_menu()

    def _open_data(self, _: pystray.MenuItem) -> None:
        try:
            if sys.platform == "win32":
                os.startfile(str(self.data_dir))
            else:
                import subprocess

                subprocess.Popen(["xdg-open", str(self.data_dir)])
        except OSError:
            LOGGER.exception("Unable to open data directory")

    def _quit(self, _: pystray.MenuItem) -> None:
        self.icon.stop()

    def run(self) -> None:
        self.icon.run()
