"""Configurable token pricing and provider usage parsing."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Cost:
    usd: float
    idr: float


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int
    output_tokens: int
    model: str


def _non_negative_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if result >= 0 else None


def extract_usage(payload: Any) -> TokenUsage | None:
    """Extract usage from common OpenAI, Anthropic, and Gemini response shapes."""
    if not isinstance(payload, dict):
        return None

    model = str(payload.get("model") or "")
    usage = payload.get("usage")
    if isinstance(usage, dict):
        input_tokens = _non_negative_int(
            usage.get("prompt_tokens", usage.get("input_tokens"))
        )
        output_tokens = _non_negative_int(
            usage.get("completion_tokens", usage.get("output_tokens"))
        )
        if input_tokens is not None or output_tokens is not None:
            return TokenUsage(input_tokens or 0, output_tokens or 0, model)

    usage = payload.get("usageMetadata")
    if isinstance(usage, dict):
        input_tokens = _non_negative_int(usage.get("promptTokenCount"))
        output_tokens = _non_negative_int(usage.get("candidatesTokenCount"))
        if input_tokens is not None or output_tokens is not None:
            return TokenUsage(input_tokens or 0, output_tokens or 0, model)
    return None


def extract_text(value: Any) -> str:
    """Collect text fields from common request and response payloads."""
    parts: list[str] = []

    def visit(item: Any) -> None:
        if isinstance(item, str):
            parts.append(item)
        elif isinstance(item, list):
            for child in item:
                visit(child)
        elif isinstance(item, dict):
            for key in (
                "content",
                "text",
                "parts",
                "messages",
                "prompt",
                "output",
                "delta",
                "candidates",
                "candidate",
                "message",
                "choices",
            ):
                if key in item:
                    visit(item[key])

    visit(value)
    return "\n".join(parts)


class PricingEngine:
    def __init__(self, config_path: str | Path = "config/pricing.json") -> None:
        self.config_path = Path(config_path)
        with self.config_path.open("r", encoding="utf-8") as config_file:
            config = json.load(config_file)
        self.usd_to_idr = float(config["usd_to_idr"])
        self.models: dict[str, dict[str, float]] = {
            name.lower(): {
                "input_per_million": float(rate["input_per_million"]),
                "output_per_million": float(rate["output_per_million"]),
            }
            for name, rate in config["models"].items()
        }
        if self.usd_to_idr <= 0:
            raise ValueError("usd_to_idr must be greater than zero")

    def estimate(self, model: str, input_tokens: int, output_tokens: int) -> Cost:
        if input_tokens < 0 or output_tokens < 0:
            raise ValueError("Token counts cannot be negative")

        normalized_model = model.lower()
        matching_names = [
            name
            for name in self.models
            if normalized_model == name
            or normalized_model.startswith(name)
            or normalized_model.endswith(f"/{name}")
        ]
        rates = self.models[max(matching_names, key=len)] if matching_names else None
        usd = 0.0
        if rates:
            usd = (
                input_tokens * rates["input_per_million"]
                + output_tokens * rates["output_per_million"]
            ) / 1_000_000
        return Cost(usd=usd, idr=usd * self.usd_to_idr)


class TokenCounter:
    """Use tiktoken only when response usage is not present."""

    def __init__(self) -> None:
        self._encodings: dict[str, Any] = {}

    def count(self, text: str, model: str = "") -> int:
        if not text:
            return 0
        import tiktoken

        try:
            encoding = tiktoken.encoding_for_model(model) if model else None
        except KeyError:
            encoding = None
        if encoding is None:
            encoding = self._encodings.get("cl100k_base")
            if encoding is None:
                encoding = tiktoken.get_encoding("cl100k_base")
                self._encodings["cl100k_base"] = encoding
        return len(encoding.encode(text))
