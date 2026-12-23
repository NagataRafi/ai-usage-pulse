import json
import sqlite3
import time
from datetime import datetime, timezone

from cli import load_dashboard, render_dashboard
from rich.console import Console
from src.database import UsageDatabase, UsageRecord
from src.pricing import PricingEngine
from src.watcher import SessionWatcher, extract_session_turns


def _request(request_id, prompt, response):
    return {
        "requestId": request_id,
        "message": {"text": prompt},
        "response": [{"kind": "markdownContent", "value": response}],
    }


def test_session_parser_handles_generic_agent_message_history():
    turns = extract_session_turns(
        {
            "metadata": {"modelId": "Claude Opus 4"},
            "messages": [
                {"role": "user", "content": [{"text": "question"}]},
                {"role": "assistant", "content": [{"text": "answer"}]},
            ],
        }
    )

    assert len(turns) == 1
    assert (turns[0].prompt, turns[0].response, turns[0].model) == (
        "question",
        "answer",
        "claude-opus",
    )


def test_watcher_baselines_history_and_deduplicates_new_turns(tmp_path):
    sessions = tmp_path / "workspaceStorage" / "workspace" / "chatSessions"
    sessions.mkdir(parents=True)
    session_file = sessions / "session.json"
    session_file.write_text(
        json.dumps(
            {
                "model": "claude-sonnet-4",
                "requests": [_request("old", "old prompt", "old answer")],
            }
        ),
        encoding="utf-8",
    )
    database = UsageDatabase(tmp_path / "usage.db")
    watcher = SessionWatcher(
        database,
        PricingEngine("config/pricing.json"),
        roots=[tmp_path],
        state_path=tmp_path / "watcher_state.json",
        settle_seconds=0,
    )

    watcher.scan_once(baseline=True)
    assert database.recent_activity() == []

    session_file.write_text(
        json.dumps(
            {
                "model": "claude-sonnet-4",
                "requests": [
                    _request("old", "old prompt", "old answer"),
                    _request("new", "new prompt", "new answer"),
                ],
            }
        ),
        encoding="utf-8",
    )
    watcher.scan_once(force=True)
    watcher.scan_once(force=True)
    watcher.scan_once()

    activities = database.recent_activity()
    assert len(activities) == 1
    assert activities[0].provider == "vscode-copilot"
    assert activities[0].model == "claude-sonnet"
    assert activities[0].input_tokens > 0
    assert activities[0].output_tokens > 0
    state_text = (tmp_path / "watcher_state.json").read_text(encoding="utf-8")
    assert "new prompt" not in state_text
    assert len(database.recent_activity()) == 1


def test_watcher_reads_json_sessions_from_state_vscdb(tmp_path):
    workspace = tmp_path / "workspaceStorage" / "workspace"
    workspace.mkdir(parents=True)
    state_db = workspace / "state.vscdb"
    old_payload = json.dumps({"requests": [_request("old", "old", "answer")]})
    with sqlite3.connect(state_db) as connection:
        connection.execute("CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value BLOB)")
        connection.execute(
            "INSERT INTO ItemTable(key, value) VALUES (?, ?)",
            ("chatSessionData", old_payload),
        )

    database = UsageDatabase(tmp_path / "usage.db")
    watcher = SessionWatcher(
        database,
        PricingEngine("config/pricing.json"),
        roots=[tmp_path],
        state_path=tmp_path / "watcher_state.json",
        settle_seconds=0,
        poll_seconds=0.1,
    )
    watcher.start()
    try:
        deadline = time.monotonic() + 5
        while not watcher.is_ready and time.monotonic() < deadline:
            time.sleep(0.01)
        assert watcher.is_ready
        assert database.recent_activity() == []

        new_payload = json.dumps(
            {"model": "gpt-4o", "requests": [_request("new", "new prompt", "new answer")]}
        )
        with sqlite3.connect(state_db) as connection:
            connection.execute(
                "UPDATE ItemTable SET value = ? WHERE key = ?",
                (new_payload, "chatSessionData"),
            )
        deadline = time.monotonic() + 5
        activities = database.recent_activity()
        while not activities and time.monotonic() < deadline:
            time.sleep(0.05)
            activities = database.recent_activity()

        assert len(activities) == 1
        assert activities[0].provider == "vscode-copilot"
        assert activities[0].model == "gpt-4o"
    finally:
        watcher.stop()


def test_watcher_observes_new_session_files(tmp_path):
    sessions = tmp_path / "workspaceStorage" / "workspace" / "chatSessions"
    sessions.mkdir(parents=True)
    database = UsageDatabase(tmp_path / "usage.db")
    watcher = SessionWatcher(
        database,
        PricingEngine("config/pricing.json"),
        roots=[tmp_path],
        state_path=tmp_path / "watcher_state.json",
        settle_seconds=0,
        poll_seconds=0.1,
    )
    watcher.start()
    try:
        deadline = time.monotonic() + 5
        while not watcher.is_ready and time.monotonic() < deadline:
            time.sleep(0.01)
        assert watcher.is_ready
        (sessions / "new-session.json").write_text(
            json.dumps(
                {
                    "model": "gemini-2.5-pro",
                    "requests": [_request("new", "prompt", "response")],
                }
            ),
            encoding="utf-8",
        )
        deadline = time.monotonic() + 5
        while not database.recent_activity() and time.monotonic() < deadline:
            time.sleep(0.05)

        activities = database.recent_activity()
        assert len(activities) == 1
        assert activities[0].provider == "vscode-copilot"
        assert activities[0].model == "gemini-2.5-pro"
    finally:
        watcher.stop()


def test_cli_aggregates_proxy_and_watcher_records(tmp_path):
    database = UsageDatabase(tmp_path / "usage.db")
    database.record(
        UsageRecord(
            provider="openai",
            model="gpt-4o",
            input_tokens=100,
            output_tokens=50,
            cost_usd=0.001,
            cost_idr=16,
            latency_ms=40,
            timestamp=datetime(2026, 5, 10, 10, tzinfo=timezone.utc),
        )
    )
    database.record_log(
        UsageRecord(
            provider="vscode-copilot",
            model="claude-sonnet",
            input_tokens=200,
            output_tokens=100,
            cost_usd=0.002,
            cost_idr=32,
            latency_ms=0,
            timestamp=datetime(2026, 5, 8, 10, tzinfo=timezone.utc),
        ),
        source_key="watcher-turn-1",
    )
    database.record_log(
        UsageRecord(
            provider="anthropic",
            model="claude-opus",
            input_tokens=500,
            output_tokens=200,
            cost_usd=0.01,
            cost_idr=160,
            latency_ms=50,
            timestamp=datetime(2026, 5, 1, 10, tzinfo=timezone.utc),
        ),
        source_key="older-turn",
    )

    dashboard = load_dashboard(
        database, days=7, now=datetime(2026, 5, 10, 12, tzinfo=timezone.utc)
    )

    assert dashboard.today.input_tokens == 100
    assert dashboard.last_seven_days.input_tokens == 300
    assert dashboard.this_month.input_tokens == 800
    assert len(dashboard.daily) == 7
    assert {row["provider"] for row in dashboard.provider_models} == {
        "openai",
        "vscode-copilot",
    }
    assert len(dashboard.recent) == 3
    console = Console(record=True, width=120)
    console.print(render_dashboard(dashboard, 7))
    output = console.export_text()
    for provider in ("vscode-copilot", "openai", "anthropic", "gemini", "openrouter"):
        assert provider in output


def test_database_migrates_existing_usage_rows_once(tmp_path):
    db_path = tmp_path / "usage.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                input_tokens INTEGER NOT NULL,
                output_tokens INTEGER NOT NULL,
                cost_usd REAL NOT NULL,
                cost_idr REAL NOT NULL,
                latency_ms REAL NOT NULL
            )
            """
        )
        connection.execute(
            "INSERT INTO usage VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                1,
                "2026-05-10T10:00:00+00:00",
                "openai",
                "gpt-4o",
                100,
                50,
                0.001,
                16,
                40,
            ),
        )

    database = UsageDatabase(db_path)
    first = database.summary_between(
        datetime(2026, 5, 10, tzinfo=timezone.utc)
    )
    UsageDatabase(db_path)
    second = database.summary_between(
        datetime(2026, 5, 10, tzinfo=timezone.utc)
    )

    assert (first.input_tokens, first.output_tokens, first.requests) == (100, 50, 1)
    assert second == first
