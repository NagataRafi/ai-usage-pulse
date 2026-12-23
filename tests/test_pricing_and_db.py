import asyncio
import socket
from datetime import date, datetime, timezone

import pytest
from aiohttp import ClientSession, web

from src.database import UsageDatabase, UsageRecord
from src.pricing import PricingEngine, TokenUsage, extract_usage
from src.proxy import PROVIDER_HOSTS, ProxyEngine, StreamUsage


def test_pricing_uses_longest_model_prefix_and_idr(tmp_path):
    config = tmp_path / "pricing.json"
    config.write_text(
        """{
          "usd_to_idr": 15000,
          "models": {
            "gpt-4o": {"input_per_million": 2.5, "output_per_million": 10},
            "gpt-4o-mini": {"input_per_million": 0.15, "output_per_million": 0.6}
          }
        }""",
        encoding="utf-8",
    )
    pricing = PricingEngine(config)

    cost = pricing.estimate("gpt-4o-mini-2025-01-01", 1_000_000, 500_000)

    assert cost.usd == pytest.approx(0.45)
    assert cost.idr == pytest.approx(6750)


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (
            {"model": "gpt-4o", "usage": {"prompt_tokens": 12, "completion_tokens": 4}},
            TokenUsage(12, 4, "gpt-4o"),
        ),
        (
            {"model": "claude", "usage": {"input_tokens": 12, "output_tokens": 4}},
            TokenUsage(12, 4, "claude"),
        ),
        (
            {"model": "gemini", "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 4}},
            TokenUsage(12, 4, "gemini"),
        ),
    ],
)
def test_extract_usage_supports_provider_payloads(payload, expected):
    assert extract_usage(payload) == expected


def test_stream_usage_reads_sse_frames_and_anthropic_usage():
    usage = StreamUsage()
    usage.feed(
        b'data: {"type":"message_start","message":{"model":"claude-3-5-sonnet",'
        b'"usage":{"input_tokens":17}}}\n'
        b'data: {"type":"message_delta","usage":{"output_tokens":9}}\n'
    )

    assert usage.saw_usage
    assert usage.input_tokens == 17
    assert usage.output_tokens == 9
    assert usage.model == "claude-3-5-sonnet"


def test_database_persists_summaries_and_resets_only_today(tmp_path):
    database = UsageDatabase(tmp_path / "usage.db")
    database.record(
        UsageRecord(
            provider="openai",
            model="gpt-4o",
            input_tokens=10,
            output_tokens=5,
            cost_usd=0.01,
            cost_idr=160,
            latency_ms=42,
            timestamp=datetime(2026, 5, 1, 12, tzinfo=timezone.utc),
        )
    )
    database.record(
        UsageRecord(
            provider="openai",
            model="gpt-4o",
            input_tokens=2,
            output_tokens=3,
            cost_usd=0.02,
            cost_idr=320,
            latency_ms=30,
            timestamp=datetime(2026, 5, 2, 12, tzinfo=timezone.utc),
        )
    )

    assert database.today_summary(date(2026, 5, 2)).input_tokens == 2
    month = database.month_summary(date(2026, 5, 2))
    assert (month.input_tokens, month.output_tokens, month.requests) == (12, 8, 2)
    assert database.reset_today(date(2026, 5, 2)) == 1
    remaining = database.month_summary(date(2026, 5, 2))
    assert (remaining.input_tokens, remaining.output_tokens, remaining.requests) == (10, 5, 1)


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_proxy_forwards_json_and_sse_and_records_usage(tmp_path, monkeypatch):
    async def exercise_proxy():
        async def upstream_handler(request):
            body = await request.json()
            if body.get("stream"):
                response = web.StreamResponse(
                    headers={"Content-Type": "text/event-stream"}
                )
                await response.prepare(request)
                await response.write(b'data: {"model":"gpt-4o","usage":')
                await response.write(
                    b'{"prompt_tokens":7,"completion_tokens":3}}\n\n'
                )
                await response.write(b"data: [DONE]\n\n")
                return response
            return web.json_response(
                {
                    "model": "gpt-4o",
                    "usage": {"prompt_tokens": 11, "completion_tokens": 5},
                    "choices": [{"message": {"content": "hello"}}],
                }
            )

        upstream_app = web.Application()
        upstream_app.router.add_post("/v1/chat/completions", upstream_handler)
        runner = web.AppRunner(upstream_app)
        await runner.setup()
        upstream_site = web.TCPSite(runner, "127.0.0.1", 0)
        await upstream_site.start()
        upstream_port = upstream_site._server.sockets[0].getsockname()[1]
        monkeypatch.setitem(
            PROVIDER_HOSTS, "openai", f"http://127.0.0.1:{upstream_port}"
        )

        database = UsageDatabase(tmp_path / "proxy.db")
        engine = ProxyEngine(
            database, PricingEngine("config/pricing.json"), port=_free_port()
        )
        engine.start()
        try:
            async with ClientSession() as client:
                json_response = await client.post(
                    f"http://127.0.0.1:{engine.port}/openai/v1/chat/completions",
                    json={"model": "gpt-4o"},
                )
                json_payload = await json_response.json()
                assert json_response.status == 200
                assert json_payload["usage"]["prompt_tokens"] == 11

                stream_response = await client.post(
                    f"http://127.0.0.1:{engine.port}/openai/v1/chat/completions",
                    json={"model": "gpt-4o", "stream": True},
                )
                stream_body = await stream_response.text()
                assert stream_response.status == 200
                assert "data: [DONE]" in stream_body

            summary = database.today_summary()
            assert (summary.input_tokens, summary.output_tokens, summary.requests) == (
                18,
                8,
                2,
            )
        finally:
            engine.stop()
            await runner.cleanup()

    asyncio.run(exercise_proxy())
