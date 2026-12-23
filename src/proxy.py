"""Asynchronous local reverse proxy for supported AI providers."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any

from aiohttp import ClientSession, ClientTimeout, web

from src.database import UsageDatabase, UsageRecord
from src.pricing import (
    PricingEngine,
    TokenCounter,
    TokenUsage,
    extract_text,
    extract_usage,
)

LOGGER = logging.getLogger(__name__)

PROVIDER_HOSTS = {
    "openai": "https://api.openai.com",
    "anthropic": "https://api.anthropic.com",
    "gemini": "https://generativelanguage.googleapis.com",
    "openrouter": "https://openrouter.ai",
}
HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
    "host",
    "content-length",
    "accept-encoding",
}


@dataclass
class StreamUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    model: str = ""
    saw_usage: bool = False

    def update(self, payload: Any) -> None:
        if not isinstance(payload, dict):
            return
        if payload.get("model"):
            self.model = str(payload["model"])

        usage_data = payload.get("usage")
        if isinstance(usage_data, dict):
            input_value = usage_data.get("prompt_tokens", usage_data.get("input_tokens"))
            output_value = usage_data.get(
                "completion_tokens", usage_data.get("output_tokens")
            )
            if isinstance(input_value, int) and not isinstance(input_value, bool) and input_value >= 0:
                self.input_tokens = input_value
                self.saw_usage = True
            if isinstance(output_value, int) and not isinstance(output_value, bool) and output_value >= 0:
                self.output_tokens = output_value
                self.saw_usage = True

        usage_metadata = payload.get("usageMetadata")
        if isinstance(usage_metadata, dict):
            input_value = usage_metadata.get("promptTokenCount")
            output_value = usage_metadata.get("candidatesTokenCount")
            if isinstance(input_value, int) and not isinstance(input_value, bool) and input_value >= 0:
                self.input_tokens = input_value
                self.saw_usage = True
            if isinstance(output_value, int) and not isinstance(output_value, bool) and output_value >= 0:
                self.output_tokens = output_value
                self.saw_usage = True

        event = payload.get("type")
        if event == "message_start":
            message = payload.get("message", {})
            self.model = str(message.get("model") or self.model)
            usage_data = message.get("usage", {})
            value = usage_data.get("input_tokens")
            if isinstance(value, int) and value >= 0:
                self.input_tokens = value
                self.saw_usage = True
        elif event in ("message_delta", "content_block_delta"):
            usage_data = payload.get("usage", {})
            value = usage_data.get("output_tokens")
            if isinstance(value, int) and value >= 0:
                self.output_tokens = value
                self.saw_usage = True

    def feed(self, data: bytes) -> None:
        for line in data.splitlines():
            if not line.startswith(b"data:"):
                continue
            content = line[5:].strip()
            if not content or content == b"[DONE]":
                continue
            try:
                self.update(json.loads(content))
            except (json.JSONDecodeError, UnicodeDecodeError):
                LOGGER.debug("Ignoring unparseable SSE data frame")


class ProxyEngine:
    def __init__(
        self,
        database: UsageDatabase,
        pricing: PricingEngine,
        host: str = "127.0.0.1",
        port: int = 8787,
    ) -> None:
        self.database = database
        self.pricing = pricing
        self.host = host
        self.port = port
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._runner: web.AppRunner | None = None
        self._session: ClientSession | None = None
        self._ready = threading.Event()
        self._startup_error: BaseException | None = None
        self._token_counter = TokenCounter()

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.is_running:
            return
        self._ready.clear()
        self._startup_error = None
        self._thread = threading.Thread(
            target=self._thread_main, name="ai-usage-pulse-proxy", daemon=True
        )
        self._thread.start()
        if not self._ready.wait(timeout=15):
            raise TimeoutError("Timed out while starting the local proxy")
        if self._startup_error is not None:
            raise RuntimeError("Could not start local proxy") from self._startup_error

    def stop(self) -> None:
        if not self.is_running:
            return
        assert self._loop is not None
        future = asyncio.run_coroutine_threadsafe(self._shutdown(), self._loop)
        future.result(timeout=15)
        self._loop.call_soon_threadsafe(self._loop.stop)
        assert self._thread is not None
        self._thread.join(timeout=15)
        if self._thread.is_alive():
            raise TimeoutError("Timed out while stopping the local proxy")
        self._thread = None
        self._loop = None

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._startup())
        except BaseException as error:
            self._startup_error = error
            self._ready.set()
            loop.run_until_complete(self._shutdown())
            loop.close()
            return
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            loop.run_until_complete(self._shutdown())
            loop.close()

    async def _startup(self) -> None:
        timeout = ClientTimeout(total=None, sock_connect=30)
        self._session = ClientSession(timeout=timeout, auto_decompress=False)
        app = web.Application(client_max_size=32 * 1024 * 1024)
        app.router.add_route("*", "/{tail:.*}", self._handle)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, self.host, self.port)
        await site.start()

    async def _shutdown(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
        if self._session is not None:
            await self._session.close()
            self._session = None

    def _upstream_url(self, request: web.Request) -> str | None:
        path = request.path.lstrip("/")
        provider, separator, remainder = path.partition("/")
        host = PROVIDER_HOSTS.get(provider)
        if not host or not separator:
            return None
        return f"{host}/{remainder}" + (
            f"?{request.query_string}" if request.query_string else ""
        )

    @staticmethod
    def _filtered_headers(headers: Any) -> dict[str, str]:
        connection_tokens = {
            token.strip().lower()
            for token in headers.get("Connection", "").split(",")
            if token.strip()
        }
        excluded = HOP_BY_HOP_HEADERS | connection_tokens
        return {key: value for key, value in headers.items() if key.lower() not in excluded}

    async def _handle(self, request: web.Request) -> web.StreamResponse:
        upstream_url = self._upstream_url(request)
        if upstream_url is None:
            return web.json_response(
                {
                    "error": "Use /openai, /anthropic, /gemini, or /openrouter "
                    "as the first path segment."
                },
                status=404,
            )

        started = time.perf_counter()
        request_body = await request.read()
        request_json: Any = None
        if request_body:
            try:
                request_json = json.loads(request_body)
            except (json.JSONDecodeError, UnicodeDecodeError):
                pass
        stream_usage = StreamUsage()
        response_text: list[str] = []
        provider = request.path.lstrip("/").split("/", 1)[0]

        if self._session is None:
            return web.json_response({"error": "Proxy upstream session is unavailable"}, status=503)
        try:
            async with self._session.request(
                request.method,
                upstream_url,
                headers={
                    **self._filtered_headers(request.headers),
                    "Accept-Encoding": "identity",
                },
                data=request_body or None,
                allow_redirects=False,
            ) as upstream:
                headers = self._filtered_headers(upstream.headers)
                is_sse = "text/event-stream" in upstream.headers.get("Content-Type", "")
                if is_sse:
                    response = web.StreamResponse(
                        status=upstream.status, reason=upstream.reason, headers=headers
                    )
                    await response.prepare(request)
                    buffer = b""
                    async for chunk in upstream.content.iter_chunked(16 * 1024):
                        await response.write(chunk)
                        buffer += chunk
                        while b"\n" in buffer:
                            line, buffer = buffer.split(b"\n", 1)
                            stream_usage.feed(line + b"\n")
                            self._collect_stream_text(line, response_text)
                    if buffer:
                        stream_usage.feed(buffer)
                        self._collect_stream_text(buffer, response_text)
                    await response.write_eof()
                    result = stream_usage
                else:
                    body = await upstream.read()
                    response = web.Response(
                        status=upstream.status,
                        reason=upstream.reason,
                        headers=headers,
                        body=body,
                    )
                    try:
                        result = extract_usage(json.loads(body))
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        result = None
                    if result is None:
                        result = StreamUsage()
                    response_text.append(extract_text(json.loads(body)) if self._is_json(body) else "")

                self._record_usage(
                    provider,
                    request_json,
                    result,
                    response_text,
                    (time.perf_counter() - started) * 1000,
                )
                return response
        except (ConnectionError, TimeoutError) as error:
            LOGGER.exception("Unable to connect to AI provider %s", provider)
            return web.json_response({"error": str(error)}, status=502)
        except Exception:
            LOGGER.exception("Proxy request failed for provider %s", provider)
            return web.json_response({"error": "Proxy request failed"}, status=502)

    @staticmethod
    def _is_json(body: bytes) -> bool:
        try:
            json.loads(body)
            return True
        except (json.JSONDecodeError, UnicodeDecodeError):
            return False

    @staticmethod
    def _collect_stream_text(line: bytes, output: list[str]) -> None:
        if not line.startswith(b"data:"):
            return
        content = line[5:].strip()
        if not content or content == b"[DONE]":
            return
        try:
            payload = json.loads(content)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return
        output.append(extract_text(payload))

    def _record_usage(
        self,
        provider: str,
        request_payload: Any,
        result: TokenUsage | StreamUsage | None,
        response_text: list[str],
        latency_ms: float,
    ) -> None:
        has_usage = isinstance(result, TokenUsage) or (
            isinstance(result, StreamUsage) and result.saw_usage
        )
        model = ""
        input_tokens = output_tokens = 0
        if isinstance(result, TokenUsage):
            input_tokens = result.input_tokens
            output_tokens = result.output_tokens
            model = result.model
        elif isinstance(result, StreamUsage):
            input_tokens = result.input_tokens or 0
            output_tokens = result.output_tokens or 0
            model = result.model
        if not model and isinstance(request_payload, dict):
            model = str(request_payload.get("model") or "")

        if not has_usage:
            input_tokens = self._token_counter.count(extract_text(request_payload), model)
            output_tokens = self._token_counter.count("\n".join(response_text), model)
        if not model:
            model = "unknown"
        cost = self.pricing.estimate(model, input_tokens, output_tokens)
        try:
            self.database.record(
                UsageRecord(
                    provider=provider,
                    model=model,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    cost_usd=cost.usd,
                    cost_idr=cost.idr,
                    latency_ms=latency_ms,
                )
            )
        except Exception:
            LOGGER.exception("Unable to persist usage record for %s", provider)


class ProxyController:
    """Small synchronous facade used by the tray application."""

    def __init__(
        self, database: UsageDatabase, pricing: PricingEngine, port: int = 8787
    ) -> None:
        self.engine = ProxyEngine(database, pricing, port=port)

    @property
    def is_running(self) -> bool:
        return self.engine.is_running

    def start(self) -> None:
        self.engine.start()

    def stop(self) -> None:
        self.engine.stop()
