"""Watch local VS Code session stores without forwarding prompt contents."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer
from watchdog.observers.api import BaseObserver

from src.database import UsageDatabase, UsageRecord
from src.pricing import PricingEngine, TokenCounter

LOGGER = logging.getLogger(__name__)
TEXT_KEYS = {
    "text",
    "value",
    "content",
    "markdown",
    "message",
    "parts",
    "response",
    "output",
    "answer",
    "result",
    "body",
    "delta",
    "prompt",
}
PROMPT_KEYS = ("message", "prompt", "request", "userMessage", "input")
RESPONSE_KEYS = ("response", "answer", "result", "output", "assistantMessage")
MODEL_KEYS = {"model", "modelid", "modelname", "model_name", "modelfamily"}


@dataclass(frozen=True)
class SessionTurn:
    turn_id: str
    prompt: str
    response: str
    model: str


def _digest(value: bytes | str) -> str:
    if isinstance(value, str):
        value = value.encode("utf-8", errors="replace")
    return hashlib.sha256(value).hexdigest()


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(part for item in value if (part := _text(item)))
    if isinstance(value, dict):
        parts = [
            _text(child)
            for key, child in value.items()
            if key.lower() in TEXT_KEYS
        ]
        return "\n".join(part for part in parts if part)
    return ""


def _model_hint(value: Any) -> str:
    candidates: list[str] = []

    def visit(item: Any, depth: int = 0) -> None:
        if depth > 8:
            return
        if isinstance(item, dict):
            for key, child in item.items():
                if key.lower() in MODEL_KEYS and isinstance(child, str):
                    candidates.append(child)
            for child in item.values():
                if isinstance(child, (dict, list)):
                    visit(child, depth + 1)
        elif isinstance(item, list):
            for child in item:
                visit(child, depth + 1)

    visit(value)
    for candidate in candidates:
        normalized = re.sub(r"[^a-z0-9]+", "-", candidate.lower()).strip("-")
        for alias in (
            "claude-3-5-sonnet",
            "claude-3-7-sonnet",
            "claude-3-5-haiku",
            "claude-sonnet",
            "claude-opus",
            "gemini-2.5-pro",
            "gemini-2.5-flash",
            "gemini-pro",
            "gemini-flash",
            "gpt-4o-mini",
            "gpt-4o",
            "gpt-4.1",
        ):
            alias_normalized = re.sub(r"[^a-z0-9]+", "-", alias.lower()).strip("-")
            if alias_normalized in normalized:
                return alias
        if "claude" in normalized and "sonnet" in normalized:
            return "claude-sonnet"
        if "claude" in normalized and "opus" in normalized:
            return "claude-opus"
        if "claude" in normalized and "haiku" in normalized:
            return "claude-3-5-haiku"
        if "gemini" in normalized and "pro" in normalized:
            return "gemini-pro"
        if "gemini" in normalized and "flash" in normalized:
            return "gemini-flash"
        return candidate.strip() or "unknown"
    return "unknown"


def _find_lists(value: Any, keys: Iterable[str]) -> Iterable[list[Any]]:
    wanted = {key.lower() for key in keys}
    if isinstance(value, dict):
        for key, child in value.items():
            if key.lower() in wanted and isinstance(child, list):
                yield child
            yield from _find_lists(child, wanted)
    elif isinstance(value, list):
        for child in value:
            yield from _find_lists(child, wanted)


def extract_session_turns(payload: Any) -> list[SessionTurn]:
    """Extract complete prompt/response pairs from VS Code chat JSON shapes."""
    if not isinstance(payload, (dict, list)):
        return []
    default_model = _model_hint(payload)
    turns: list[SessionTurn] = []

    request_lists = list(_find_lists(payload, ("requests",)))
    for requests in request_lists:
        for index, request in enumerate(requests):
            if not isinstance(request, dict):
                continue
            prompt = next(
                (_text(request[key]) for key in PROMPT_KEYS if key in request), ""
            )
            response = next(
                (_text(request[key]) for key in RESPONSE_KEYS if key in request), ""
            )
            if prompt.strip() and response.strip():
                turn_id = str(
                    request.get("requestId")
                    or request.get("id")
                    or f"request-{index}-{_digest(prompt)}"
                )
                turns.append(
                    SessionTurn(
                        turn_id,
                        prompt.strip(),
                        response.strip(),
                        _model_hint(request) if _model_hint(request) != "unknown" else default_model,
                    )
                )
        if turns:
            return turns

    message_lists = list(
        _find_lists(payload, ("messages", "history", "transcript", "turns"))
    )
    for messages in message_lists:
        pending_prompt = ""
        for index, message in enumerate(messages):
            if not isinstance(message, dict):
                continue
            role = message.get("role") or message.get("speaker") or message.get("author")
            if isinstance(role, dict):
                role = role.get("role") or role.get("kind") or role.get("name")
            role_name = str(role or "").lower()
            text = _text(message.get("content", message.get("text", message.get("message"))))
            if not text.strip():
                continue
            if role_name in {"user", "human", "requester"}:
                pending_prompt = text.strip()
            elif role_name in {"assistant", "copilot", "agent", "model"} and pending_prompt:
                turn_id = str(message.get("id") or f"message-{index}-{_digest(pending_prompt)}")
                turns.append(
                    SessionTurn(turn_id, pending_prompt, text.strip(), default_model)
                )
                pending_prompt = ""
        if turns:
            return turns
    return turns


class _SessionEventHandler(FileSystemEventHandler):
    def __init__(self, on_change: Callable[[str], None]) -> None:
        self.on_change = on_change

    @staticmethod
    def _is_session_path(path: str) -> bool:
        candidate = Path(path)
        if candidate.suffix.lower() == ".json" and "chatsessions" in {
            part.lower() for part in candidate.parts
        }:
            return True
        name = candidate.name.lower()
        return name == "state.vscdb" or name in {"state.vscdb-wal", "state.vscdb-shm"}

    def on_any_event(self, event: FileSystemEvent) -> None:
        if not event.is_directory and self._is_session_path(event.src_path):
            self.on_change(event.src_path)
        destination = getattr(event, "dest_path", "")
        if destination and self._is_session_path(destination):
            self.on_change(destination)


class SessionWatcher:
    """Incrementally monitor VS Code JSON sessions and state.vscdb databases."""

    def __init__(
        self,
        database: UsageDatabase,
        pricing: PricingEngine,
        roots: Iterable[str | Path] | None = None,
        state_path: str | Path = "data/watcher_state.json",
        settle_seconds: float = 1.5,
        poll_seconds: float = 2.0,
    ) -> None:
        appdata = Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming"))
        self.roots = tuple(
            Path(root)
            for root in (
                roots
                if roots is not None
                else (
                    appdata / "Code" / "User" / "workspaceStorage",
                    appdata / "Code" / "User" / "globalStorage",
                )
            )
        )
        self.database = database
        self.pricing = pricing
        self.state_path = Path(state_path)
        self.settle_seconds = settle_seconds
        self.poll_seconds = poll_seconds
        self.token_counter = TokenCounter()
        self._state: dict[str, Any] = {
            "version": 1,
            "initialized": False,
            "sources": {},
        }
        self._state_lock = threading.RLock()
        self._changed = threading.Event()
        self._dirty_lock = threading.Lock()
        self._dirty_paths: set[str] = set()
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._observer: BaseObserver | None = None
        self._thread: threading.Thread | None = None
        self._load_state()

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def is_ready(self) -> bool:
        return self._ready.is_set()

    @property
    def watched_roots(self) -> tuple[Path, ...]:
        return tuple(root for root in self.roots if root.is_dir())

    def start(self) -> None:
        if self.is_running:
            return
        self._stop.clear()
        self._changed.clear()
        self._ready.clear()
        handler = _SessionEventHandler(self._on_session_event)
        observer = Observer()
        for root in self.watched_roots:
            observer.schedule(handler, str(root), recursive=True)
        observer.start()
        self._observer = observer
        self._thread = threading.Thread(
            target=self._run, name="ai-usage-pulse-session-watcher", daemon=True
        )
        self._thread.start()
        if not self.watched_roots:
            LOGGER.warning("No VS Code session storage directories were found")
        LOGGER.info("VS Code session watcher started for %d roots", len(self.watched_roots))

    def stop(self) -> None:
        self._stop.set()
        self._changed.set()
        if self._observer is not None:
            self._observer.stop()
            self._observer.join(timeout=10)
            self._observer = None
        if self._thread is not None:
            self._thread.join(timeout=30)
            if self._thread.is_alive():
                raise TimeoutError("Timed out while stopping the VS Code session watcher")
            self._thread = None
        self._save_state()

    def _run(self) -> None:
        try:
            self.scan_once(baseline=True)
        except Exception:
            LOGGER.exception("Unable to initialize VS Code session watcher state")
        finally:
            self._ready.set()
        while not self._stop.is_set():
            self._changed.wait(self.poll_seconds)
            self._changed.clear()
            if self._stop.is_set():
                break
            with self._dirty_lock:
                dirty_paths = self._dirty_paths
                self._dirty_paths = set()
            try:
                self.scan_once(force_paths=dirty_paths)
            except Exception:
                LOGGER.exception("VS Code session scan failed")

    def _on_session_event(self, path_text: str) -> None:
        path = Path(path_text)
        if path.name.lower() in {"state.vscdb-wal", "state.vscdb-shm"}:
            path = path.with_name("state.vscdb")
        with self._dirty_lock:
            self._dirty_paths.add(str(path.resolve()).lower())
        self._changed.set()

    def _load_state(self) -> None:
        try:
            loaded = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("sources"), dict):
                self._state = {
                    "version": 1,
                    "initialized": bool(loaded.get("initialized", False)),
                    "sources": loaded["sources"],
                }
        except FileNotFoundError:
            return
        except (OSError, json.JSONDecodeError):
            LOGGER.exception("Unable to read watcher state file %s", self.state_path)

    def _save_state(self) -> None:
        with self._state_lock:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
            temporary.write_text(
                json.dumps(self._state, ensure_ascii=True, separators=(",", ":")),
                encoding="utf-8",
            )
            temporary.replace(self.state_path)

    def _discover_files(self) -> Iterable[Path]:
        for root in self.watched_roots:
            for database_file in root.rglob("state.vscdb"):
                yield database_file
            for session_dir in root.rglob("chatSessions"):
                if session_dir.is_dir():
                    yield from session_dir.glob("*.json")

    @staticmethod
    def _file_signature(path: Path) -> tuple[int, int, int, int]:
        file_stat = path.stat()
        wal_path = path.with_name(path.name + "-wal")
        try:
            wal_stat = wal_path.stat()
            wal_mtime, wal_size = wal_stat.st_mtime_ns, wal_stat.st_size
        except FileNotFoundError:
            wal_mtime, wal_size = 0, 0
        return file_stat.st_mtime_ns, file_stat.st_size, wal_mtime, wal_size

    def scan_once(
        self,
        baseline: bool = False,
        force: bool = False,
        force_paths: set[str] | None = None,
    ) -> None:
        with self._state_lock:
            first_boot = not self._state.get("initialized", False)
            for path in self._discover_files():
                try:
                    signature = self._file_signature(path)
                except OSError:
                    continue
                source_id = str(path.resolve())
                is_known_source = source_id in self._state["sources"]
                source_state = self._state["sources"].setdefault(
                    source_id, {"turns": [], "pending": {}, "signature": None}
                )
                source_is_forced = force or str(path.resolve()).lower() in (
                    force_paths or set()
                )
                if (
                    not baseline
                    and not source_is_forced
                    and source_state.get("signature") == signature
                ):
                    continue
                if path.name.lower() == "state.vscdb":
                    rows = self._read_database(path)
                    if rows is None:
                        continue
                    for key, value in rows:
                        row_source = f"{source_id}#{key}"
                        row_is_known = row_source in self._state["sources"]
                        try:
                            payload = json.loads(value)
                        except json.JSONDecodeError:
                            continue
                        self._process_payload(
                            row_source,
                            payload,
                            baseline=baseline and first_boot and not row_is_known,
                        )
                    source_state["signature"] = signature
                else:
                    try:
                        raw = path.read_bytes()
                        payload = json.loads(raw)
                    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                        LOGGER.debug("Session JSON is temporarily unreadable: %s", path)
                        continue
                    source_state["byte_offset"] = len(raw)
                    source_state["content_hash"] = _digest(raw)
                    self._process_payload(
                        source_id,
                        payload,
                        baseline=baseline and first_boot and not is_known_source,
                    )
                    source_state["signature"] = signature
            for source_id, source_state in list(self._state["sources"].items()):
                if source_state.get("pending"):
                    self._process_pending(source_id, source_state)
            self._state["initialized"] = True
            self._save_state()

    @staticmethod
    def _read_database(path: Path) -> list[tuple[str, str]] | None:
        try:
            with closing(
                sqlite3.connect(
                    path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.5
                )
            ) as connection:
                rows = connection.execute(
                    "SELECT key, value FROM ItemTable"
                ).fetchall()
        except sqlite3.Error:
            LOGGER.debug("VS Code database is busy or unavailable: %s", path, exc_info=True)
            return None
        result = []
        for key, value in rows:
            if isinstance(value, bytes):
                if len(value) > 32 * 1024 * 1024:
                    continue
                value = value.decode("utf-8", errors="ignore")
            if isinstance(value, str) and value.lstrip().startswith(("{", "[")):
                result.append((str(key), value))
        return result

    def _process_payload(
        self, source_id: str, payload: Any, baseline: bool
    ) -> None:
        source_state = self._state["sources"].setdefault(
            source_id, {"turns": [], "pending": {}, "signature": None}
        )
        turns = extract_session_turns(payload)
        completed = set(source_state.get("turns", []))
        current_pending: dict[str, dict[str, Any]] = {}
        now = time.time()
        for turn in turns:
            turn_key = _digest(f"{turn.turn_id}\0{turn.prompt}")
            if baseline:
                completed.add(turn_key)
                continue
            if turn_key in completed:
                continue

            output_hash = _digest(turn.response)
            pending = source_state.get("pending", {}).get(turn_key)
            if not pending or pending.get("output_hash") != output_hash:
                current_pending[turn_key] = {
                    "output_hash": output_hash,
                    "since": now,
                }
                continue
            current_pending[turn_key] = pending
            if now - float(pending["since"]) < self.settle_seconds:
                continue

            input_tokens = self.token_counter.count(turn.prompt, turn.model)
            output_tokens = self.token_counter.count(turn.response, turn.model)
            cost = self.pricing.estimate(turn.model, input_tokens, output_tokens)
            source_key = _digest(f"{source_id}\0{turn_key}")
            inserted = self.database.record_log(
                UsageRecord(
                    provider="vscode-copilot",
                    model=turn.model,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    cost_usd=cost.usd,
                    cost_idr=cost.idr,
                    latency_ms=0,
                ),
                source_key=source_key,
            )
            completed.add(turn_key)
            current_pending.pop(turn_key, None)
            if inserted:
                LOGGER.info("Recorded VS Code Copilot usage for model %s", turn.model)

        source_state["turns"] = list(completed)
        source_state["pending"] = current_pending

    def _process_pending(self, source_id: str, source_state: dict[str, Any]) -> None:
        pending = source_state.get("pending", {})
        if not pending:
            return
        path_text, _, key = source_id.partition("#")
        path = Path(path_text)
        if key:
            rows = self._read_database(path)
            if rows is None:
                return
            for row_key, value in rows:
                if row_key == key:
                    self._process_payload(source_id, json.loads(value), baseline=False)
                    return
            return
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            return
        self._process_payload(source_id, payload, baseline=False)
