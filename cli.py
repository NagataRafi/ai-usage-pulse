"""Interactive terminal dashboard for AI Usage Pulse."""

from __future__ import annotations

import argparse
import time
from dataclasses import dataclass
from datetime import date, datetime, time as datetime_time, timedelta
from pathlib import Path

from rich import box
from rich.console import Console, Group, RenderableType
from rich.live import Live
from rich.panel import Panel
from rich.table import Table

from src.database import UsageActivity, UsageDatabase, UsageSummary


@dataclass(frozen=True)
class DashboardData:
    today: UsageSummary
    last_seven_days: UsageSummary
    this_month: UsageSummary
    provider_models: list[dict[str, object]]
    daily: list[tuple[date, UsageSummary]]
    recent: list[UsageActivity]


def _midnight(day: date) -> datetime:
    return datetime.combine(day, datetime_time.min).astimezone()


def load_dashboard(
    database: UsageDatabase, days: int = 7, now: datetime | None = None
) -> DashboardData:
    if days < 1:
        raise ValueError("days must be at least 1")
    current = (now or datetime.now().astimezone()).astimezone()
    today = current.date()
    today_start = _midnight(today)
    seven_day_start = _midnight(today - timedelta(days=6))
    range_start = _midnight(today - timedelta(days=days - 1))
    month_start = _midnight(today.replace(day=1))
    return DashboardData(
        today=database.summary_between(today_start, current),
        last_seven_days=database.summary_between(seven_day_start, current),
        this_month=database.summary_between(month_start, current),
        provider_models=database.provider_model_summary(range_start),
        daily=database.daily_summaries(days, today=today),
        recent=database.recent_activity(10),
    )


def _summary_panel(title: str, summary: UsageSummary) -> Panel:
    tokens = summary.input_tokens + summary.output_tokens
    content = (
        f"[bold]{tokens:,} tokens[/bold]\n"
        f"[green]${summary.cost_usd:,.4f}[/green]  "
        f"[cyan]Rp{summary.cost_idr:,.0f}[/cyan]\n"
        f"{summary.requests:,} requests"
    )
    return Panel(content, title=title, border_style="blue", expand=True)


def render_dashboard(data: DashboardData, days: int) -> RenderableType:
    provider_table = Table(title=f"Provider / Model ({days} hari)", box=box.SIMPLE)
    provider_table.add_column("Provider")
    provider_table.add_column("Model")
    provider_table.add_column("Requests", justify="right")
    provider_table.add_column("Tokens", justify="right")
    provider_table.add_column("Biaya USD", justify="right")
    provider_table.add_column("Biaya IDR", justify="right")
    seen_providers: set[str] = set()
    for row in data.provider_models:
        seen_providers.add(str(row["provider"]))
        provider_table.add_row(
            str(row["provider"]),
            str(row["model"]),
            f"{int(row['requests']):,}",
            f"{int(row['input_tokens']) + int(row['output_tokens']):,}",
            f"${float(row['cost_usd']):,.4f}",
            f"Rp{float(row['cost_idr']):,.0f}",
        )
    for provider in (
        "vscode-copilot",
        "openai",
        "anthropic",
        "gemini",
        "openrouter",
    ):
        if provider not in seen_providers:
            provider_table.add_row(provider, "-", "0", "0", "$0.0000", "Rp0")
    if not seen_providers:
        provider_table.title = f"Provider / Model ({days} hari) - belum ada aktivitas"

    max_tokens = max((summary.input_tokens + summary.output_tokens for _, summary in data.daily), default=0)
    chart = Table(title="Token per Hari", box=box.SIMPLE)
    chart.add_column("Tanggal")
    chart.add_column("Total token", justify="right")
    chart.add_column("Aktivitas")
    for day, summary in data.daily:
        tokens = summary.input_tokens + summary.output_tokens
        width = round(24 * tokens / max_tokens) if max_tokens else 0
        chart.add_row(day.isoformat(), f"{tokens:,}", "[green]" + ("#" * width) + "[/green]")

    activity_table = Table(title="10 Aktivitas Terakhir", box=box.SIMPLE)
    activity_table.add_column("Timestamp")
    activity_table.add_column("Model")
    activity_table.add_column("Tokens I/O", justify="right")
    activity_table.add_column("Biaya USD", justify="right")
    activity_table.add_column("Biaya IDR", justify="right")
    for activity in data.recent:
        activity_table.add_row(
            activity.timestamp.astimezone().strftime("%Y-%m-%d %H:%M"),
            activity.model,
            f"{activity.input_tokens:,}/{activity.output_tokens:,}",
            f"${activity.cost_usd:,.4f}",
            f"Rp{activity.cost_idr:,.0f}",
        )
    if not data.recent:
        activity_table.add_row("-", "Belum ada aktivitas", "0/0", "$0.0000", "Rp0")

    summary_cards = Table.grid(expand=True)
    summary_cards.add_row(
        _summary_panel("Hari Ini", data.today),
        _summary_panel("7 Hari Terakhir", data.last_seven_days),
        _summary_panel("Bulan Ini", data.this_month),
    )
    return Group(
        Panel(
            "[bold cyan]AI Usage Pulse[/bold cyan]  "
            f"[dim]Diperbarui {datetime.now().astimezone().strftime('%H:%M:%S')}[/dim]",
            box=box.ROUNDED,
        ),
        summary_cards,
        provider_table,
        chart,
        activity_table,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="AI Usage Pulse terminal dashboard")
    parser.add_argument(
        "--days", type=int, default=7, help="Jumlah hari untuk rincian provider/grafik (default: 7)"
    )
    parser.add_argument(
        "--watch", action="store_true", help="Refresh otomatis setiap 5 detik"
    )
    args = parser.parse_args()
    if args.days < 1:
        parser.error("--days harus lebih besar dari 0")

    root = Path(__file__).resolve().parent
    database = UsageDatabase(root / "data" / "usage.db")
    console = Console()

    if args.watch:
        with Live(render_dashboard(load_dashboard(database, args.days), args.days), console=console, refresh_per_second=1) as live:
            try:
                while True:
                    time.sleep(5)
                    live.update(render_dashboard(load_dashboard(database, args.days), args.days))
            except KeyboardInterrupt:
                return
    else:
        console.print(render_dashboard(load_dashboard(database, args.days), args.days))


if __name__ == "__main__":
    main()
