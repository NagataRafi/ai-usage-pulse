"""SQLite persistence for locally observed API usage."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any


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


@dataclass(frozen=True)
class UsageActivity:
    timestamp: datetime
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    cost_idr: float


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
                """
                CREATE TABLE IF NOT EXISTS logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    input_tokens INTEGER NOT NULL CHECK (input_tokens >= 0),
                    output_tokens INTEGER NOT NULL CHECK (output_tokens >= 0),
                    cost_usd REAL NOT NULL,
                    cost_idr REAL NOT NULL,
                    latency_ms REAL NOT NULL,
                    source_key TEXT UNIQUE
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS logs_timestamp_idx ON logs(timestamp)"
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            migrated = connection.execute(
                "SELECT 1 FROM schema_metadata WHERE key = 'usage_to_logs_v1'"
            ).fetchone()
            if migrated is None:
                connection.execute(
                    """
                    INSERT INTO logs (
                        timestamp, provider, model, input_tokens, output_tokens,
                        cost_usd, cost_idr, latency_ms
                    )
                    SELECT timestamp, provider, model, input_tokens, output_tokens,
                           cost_usd, cost_idr, latency_ms
                    FROM usage
                    """
                )
                connection.execute(
                    "INSERT INTO schema_metadata(key, value) VALUES ('usage_to_logs_v1', 'done')"
                )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS usage_timestamp_idx ON usage(timestamp)"
            )

    def record(self, record: UsageRecord) -> None:
        timestamp = record.timestamp or datetime.now(timezone.utc)
        with self._connect() as connection:
            self._insert(connection, record, timestamp)
            self._insert(connection, record, timestamp, table="logs")

    @staticmethod
    def _insert(
        connection: sqlite3.Connection,
        record: UsageRecord,
        timestamp: datetime,
        table: str = "usage",
        source_key: str | None = None,
    ) -> sqlite3.Cursor:
        if table not in {"usage", "logs"}:
            raise ValueError(f"Unsupported usage table: {table}")
        return connection.execute(
            f"""
            INSERT INTO {table} (
                timestamp, provider, model, input_tokens, output_tokens,
                cost_usd, cost_idr, latency_ms
                {", source_key" if table == "logs" else ""}
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?{", ?" if table == "logs" else ""})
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
                *((source_key,) if table == "logs" else ()),
            ),
        )

    def record_log(self, record: UsageRecord, source_key: str) -> bool:
        """Persist a watcher activity once; source keys make retries idempotent."""
        timestamp = record.timestamp or datetime.now(timezone.utc)
        with self._connect() as connection:
            cursor = self._insert(
                connection, record, timestamp, table="logs", source_key=source_key
            )
        return cursor.rowcount == 1

    def _summary_since(self, start: datetime) -> UsageSummary:
        return self.summary_between(start)

    def summary_between(
        self, start: datetime, end: datetime | None = None
    ) -> UsageSummary:
        conditions = "timestamp >= ?"
        parameters: list[str] = [start.astimezone(timezone.utc).isoformat()]
        if end is not None:
            conditions += " AND timestamp < ?"
            parameters.append(end.astimezone(timezone.utc).isoformat())
        with self._connect() as connection:
            row = connection.execute(
                f"""
                SELECT COALESCE(SUM(input_tokens), 0) AS input_tokens,
                       COALESCE(SUM(output_tokens), 0) AS output_tokens,
                       COALESCE(SUM(cost_usd), 0) AS cost_usd,
                       COALESCE(SUM(cost_idr), 0) AS cost_idr,
                       COUNT(*) AS requests
                FROM logs WHERE {conditions}
                """,
                parameters,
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
            connection.execute(
                "DELETE FROM logs WHERE timestamp >= ? AND timestamp <= ?",
                (
                    local_start.astimezone(timezone.utc).isoformat(),
                    local_end.astimezone(timezone.utc).isoformat(),
                ),
            )
        return cursor.rowcount

    @staticmethod
    def _local_midnight(day: date) -> datetime:
        return datetime.combine(day, time.min).astimezone()

    def provider_model_summary(self, start: datetime) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT provider, model,
                       SUM(input_tokens) AS input_tokens,
                       SUM(output_tokens) AS output_tokens,
                       SUM(cost_usd) AS cost_usd,
                       SUM(cost_idr) AS cost_idr,
                       COUNT(*) AS requests
                FROM logs WHERE timestamp >= ?
                GROUP BY provider, model
                ORDER BY SUM(input_tokens + output_tokens) DESC, provider, model
                """,
                (start.astimezone(timezone.utc).isoformat(),),
            ).fetchall()
        return [dict(row) for row in rows]

    def recent_activity(self, limit: int = 10) -> list[UsageActivity]:
        if limit < 1:
            raise ValueError("limit must be at least 1")
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT timestamp, provider, model, input_tokens, output_tokens,
                       cost_usd, cost_idr
                FROM logs ORDER BY timestamp DESC, id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [
            UsageActivity(
                timestamp=datetime.fromisoformat(row["timestamp"]),
                provider=row["provider"],
                model=row["model"],
                input_tokens=row["input_tokens"],
                output_tokens=row["output_tokens"],
                cost_usd=row["cost_usd"],
                cost_idr=row["cost_idr"],
            )
            for row in rows
        ]

    def daily_summaries(
        self, days: int = 7, today: date | None = None
    ) -> list[tuple[date, UsageSummary]]:
        if days < 1:
            raise ValueError("days must be at least 1")
        current_day = today or datetime.now().astimezone().date()
        summaries = []
        for offset in range(days - 1, -1, -1):
            day = current_day - timedelta(days=offset)
            start = self._local_midnight(day)
            end = self._local_midnight(day + timedelta(days=1))
            summaries.append((day, self.summary_between(start, end)))
        return summaries
