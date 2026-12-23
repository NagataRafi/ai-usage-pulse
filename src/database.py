"""SQLite persistence for locally observed API usage."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path


@dataclass(frozen=True)
class UsageRecord:
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    cost_idr: float
    latency_ms: float
    timestamp: datetime | None = None


@dataclass(frozen=True)
class UsageSummary:
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    cost_idr: float = 0.0
    requests: int = 0


class UsageDatabase:
    """Small connection-per-operation SQLite store."""

    def __init__(self, path: str | Path = "data/usage.db") -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS usage (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    input_tokens INTEGER NOT NULL CHECK (input_tokens >= 0),
                    output_tokens INTEGER NOT NULL CHECK (output_tokens >= 0),
                    cost_usd REAL NOT NULL,
                    cost_idr REAL NOT NULL,
                    latency_ms REAL NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS usage_timestamp_idx ON usage(timestamp)"
            )

    def record(self, record: UsageRecord) -> None:
        timestamp = record.timestamp or datetime.now(timezone.utc)
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO usage (
                    timestamp, provider, model, input_tokens, output_tokens,
                    cost_usd, cost_idr, latency_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    timestamp.astimezone(timezone.utc).isoformat(),
                    record.provider,
                    record.model,
                    record.input_tokens,
                    record.output_tokens,
                    record.cost_usd,
                    record.cost_idr,
                    record.latency_ms,
                ),
            )

    def _summary_since(self, start: datetime) -> UsageSummary:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT COALESCE(SUM(input_tokens), 0) AS input_tokens,
                       COALESCE(SUM(output_tokens), 0) AS output_tokens,
                       COALESCE(SUM(cost_usd), 0) AS cost_usd,
                       COALESCE(SUM(cost_idr), 0) AS cost_idr,
                       COUNT(*) AS requests
                FROM usage WHERE timestamp >= ?
                """,
                (start.astimezone(timezone.utc).isoformat(),),
            ).fetchone()
        return UsageSummary(**dict(row))

    def today_summary(self, today: date | None = None) -> UsageSummary:
        local_today = today or datetime.now().astimezone().date()
        local_start = datetime.combine(local_today, datetime.min.time()).astimezone()
        return self._summary_since(local_start)

    def month_summary(self, today: date | None = None) -> UsageSummary:
        local_today = today or datetime.now().astimezone().date()
        local_start = datetime(local_today.year, local_today.month, 1).astimezone()
        return self._summary_since(local_start)

    def reset_today(self, today: date | None = None) -> int:
        local_today = today or datetime.now().astimezone().date()
        local_start = datetime.combine(local_today, datetime.min.time()).astimezone()
        local_end = datetime.combine(local_today, datetime.max.time()).astimezone()
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM usage WHERE timestamp >= ? AND timestamp <= ?",
                (
                    local_start.astimezone(timezone.utc).isoformat(),
                    local_end.astimezone(timezone.utc).isoformat(),
                ),
            )
        return cursor.rowcount
