from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import shutil
import time
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

import httpx

logger = logging.getLogger(__name__)

ProfileName = Literal["fast", "balanced", "frontier"]
ReasoningLevel = Literal["none", "low", "medium", "high"]

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_PROFILE_MODELS = {"fast": "claude-haiku-5-5", "frontier": "claude-opus-5-6"}
# Claude 5.x thinks adaptively by default and thinking counts against max_tokens.
ANTHROPIC_MAX_TOKENS = 16000
# Whole HTML documents (Studio labs) do not fit the default budget; these calls are streamed.
ANTHROPIC_LONG_MAX_TOKENS = 32000
_LONG_TIMEOUT = 300.0
_STREAM_TIMEOUT = httpx.Timeout(120.0, connect=15.0)
# Longer prompts go to CLI adapters on stdin: Windows limits a command line (8k via .cmd shims).
_CLI_ARG_LIMIT = 6000
# Shorter shared context cannot reach Anthropic's minimum cacheable prefix.
CACHE_MIN_CHARS = 3800
# These models reject thinking {"type": "disabled"}; the lowest effort is the closest setting.
_ALWAYS_THINKS_RE = re.compile(r"(sonnet|opus)-5-[56]|fable|mythos")
# USD per million (input, output) tokens. Specific versions first, then the family.
_PRICES: dict[str, tuple[tuple[str, float, float], ...]] = {
    "anthropic": (
        ("haiku-5-5", 0.10, 0.50),
        ("sonnet-5", 2.0, 10.0),
        ("opus-5-5", 4.0, 20.0),
        ("opus-5-6", 4.0, 20.0),
        ("opus-5", 5.0, 25.0),
        ("opus-4", 5.0, 25.0),
        ("haiku", 1.0, 5.0),
        ("sonnet", 3.0, 15.0),
        ("opus", 15.0, 75.0),
    ),
    "openai": (
        ("gpt-4o-mini", 0.15, 0.60),
        ("gpt-4o", 2.50, 10.0),
        ("gpt-4.1-nano", 0.10, 0.40),
        ("gpt-4.1-mini", 0.40, 1.60),
        ("gpt-4.1", 2.0, 8.0),
        ("o4-mini", 1.10, 4.40),
        ("o3-mini", 1.10, 4.40),
        ("o3", 2.0, 8.0),
    ),
    "gemini": (
        ("flash-lite", 0.10, 0.40),
        ("flash", 0.30, 2.50),
        ("pro", 1.25, 10.0),
    ),
}
_DEFAULT_PRICES = {"anthropic": (3.0, 15.0), "openai": (2.50, 10.0), "gemini": (0.30, 2.50)}
# Price of a cache write and a cache read, relative to uncached input.
_CACHE_RATES = {"anthropic": (1.25, 0.10), "openai": (1.0, 0.50), "gemini": (1.0, 0.25)}
_RATE_LIMIT_PREFIXES = {"anthropic": "anthropic-ratelimit-", "openai": "x-ratelimit-"}
# (normalised field, response header)
_RATE_LIMIT_FIELDS: dict[str, tuple[tuple[str, str], ...]] = {
    "anthropic": tuple(
        (f"{kind}_{part}", f"anthropic-ratelimit-{kind.replace('_', '-')}-{part}")
        for kind in ("requests", "input_tokens", "output_tokens", "tokens")
        for part in ("limit", "remaining", "reset")
    ),
    "openai": tuple(
        (f"{kind}_{part}", f"x-ratelimit-{part}-{kind}")
        for kind in ("requests", "tokens")
        for part in ("limit", "remaining", "reset")
    ),
}
# Subscription windows such as anthropic-ratelimit-unified-5h-utilization.
_UNIFIED_WINDOW_RE = re.compile(
    r"^anthropic-ratelimit-unified-([a-z0-9_]+)-(utilization|reset|status)$"
)
_SECRET_RE = re.compile(r"\b(sk-|AIza)[A-Za-z0-9_\-*]{6,}")
_ANTHROPIC_MODELS_CACHE: dict[str, tuple[float, list[str]]] = {}
_ANTHROPIC_MODELS_TTL = 600.0


async def _resolve_anthropic_fallback_model(api_key: str, failed_model: str) -> str | None:
    """Finds an available Anthropic model from `/v1/models` when the configured default returns 404."""
    key = (api_key or "").strip()
    if not key:
        return None
    cache_key = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    now = time.monotonic()
    cached = _ANTHROPIC_MODELS_CACHE.get(cache_key)
    ids: list[str]
    if cached and cached[0] > now:
        ids = cached[1]
    else:
        try:
            items = await _get_items(
                "https://api.anthropic.com/v1/models",
                "data",
                headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
                params={"limit": 1000},
            )
            ids = [str(m["id"]) for m in items if isinstance(m.get("id"), str) and m["id"].strip()]
        except Exception:
            return None
        if not ids:
            return None
        _ANTHROPIC_MODELS_CACHE[cache_key] = (now + _ANTHROPIC_MODELS_TTL, ids)

    candidates = [mid for mid in ids if mid != failed_model]
    if not candidates:
        return None
    lower_failed = (failed_model or "").lower()
    for tier in ("haiku", "sonnet", "opus"):
        if tier in lower_failed:
            hit = next((mid for mid in candidates if tier in mid.lower()), None)
            if hit:
                return hit
    return next((mid for mid in candidates if "sonnet" in mid.lower()), candidates[0])


class LLMError(RuntimeError):
    """A provider failure whose message is safe to show to the user (no URLs or keys)."""

    status: int = 0


class BudgetExceededError(LLMError):
    """Raised when an agent or autonomous run exceeds its configured spend cap or scope."""

    status: int = 402


def _api_error(provider: str, status: int, body: bytes) -> LLMError:
    text = body.decode("utf-8", errors="replace")
    try:
        error = json.loads(text).get("error")
        text = error.get("message", text) if isinstance(error, dict) else str(error or text)
    except (ValueError, AttributeError):
        pass
    failure = LLMError(f"{provider} API error {status}: {_SECRET_RE.sub('[redacted]', text)[:300]}")
    failure.status = status
    return failure


def _header_count(value: str) -> int | str:
    try:
        return int(value)
    except ValueError:
        return value


def _header_float(value: str | None) -> float | None:
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def parse_rate_limit_headers(provider: str, headers: Mapping[str, str]) -> dict[str, Any] | None:
    """
    Normalised quota information from a response, or None when the headers carry none.

    Only ``*ratelimit*`` headers are ever read or kept, so credentials and cookies cannot leak.
    """
    prefix = _RATE_LIMIT_PREFIXES.get(provider)
    if not prefix:
        return None
    raw = {
        key: str(value)
        for key, value in ((str(k).lower(), v) for k, v in headers.items())
        if key.startswith(prefix)
    }
    if not raw:
        return None

    result: dict[str, Any] = {}
    for field, header in _RATE_LIMIT_FIELDS[provider]:
        if (value := raw.get(header)) is not None:
            result[field] = value if field.endswith("_reset") else _header_count(value)

    if provider == "anthropic":
        windows: dict[str, dict[str, str]] = {}
        for key, value in raw.items():
            if match := _UNIFIED_WINDOW_RE.match(key):
                windows.setdefault(match[1], {})[match[2]] = value
        if windows:
            result["windows"] = [
                {
                    "name": name,
                    "utilization": _header_float(values.get("utilization")),
                    "reset": values.get("reset", ""),
                    "status": values.get("status", ""),
                }
                for name, values in windows.items()
            ]

    result["raw_headers"] = raw
    return result


async def _stream_lines(
    provider: str,
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
    on_headers: Callable[[Mapping[str, str]], None] | None = None,
) -> AsyncIterator[str]:
    """Yields response lines of a streaming POST, normalising transport and HTTP errors."""
    try:
        async with httpx.AsyncClient(timeout=_STREAM_TIMEOUT) as client:
            async with client.stream("POST", url, headers=headers or {}, json=payload) as resp:
                if on_headers:
                    on_headers(resp.headers)
                if resp.status_code >= 400:
                    raise _api_error(provider, resp.status_code, await resp.aread())
                async for line in resp.aiter_lines():
                    if line.strip():
                        yield line
    except httpx.HTTPError as exc:
        raise LLMError(f"{provider} request failed ({type(exc).__name__})") from exc


def _sse_data(line: str) -> str | None:
    return line[5:].strip() if line.startswith("data:") else None


def _json_event(provider: str, raw: str) -> dict[str, Any]:
    try:
        event = json.loads(raw)
    except ValueError as exc:
        raise LLMError(f"{provider} sent a malformed stream event") from exc
    return event if isinstance(event, dict) else {}


@dataclass
class UsageInfo:
    """Token counts. ``input_tokens`` excludes what was written to or read from a cache."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_tokens: int = 0
    cache_read_tokens: int = 0

    @property
    def total(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_creation_tokens
            + self.cache_read_tokens
        )


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    used_fallback: bool = False
    usage: UsageInfo | None = None


def model_pricing(provider: str, model: str) -> tuple[float, float]:
    """USD per million (input, output) tokens. Local and CLI providers are free."""
    if provider not in _PRICES:
        return 0.0, 0.0
    name = (model or "").lower()
    return next(
        ((i, o) for key, i, o in _PRICES[provider] if key in name), _DEFAULT_PRICES[provider]
    )


def estimate_cost_usd(provider: str, model: str, usage: UsageInfo) -> float:
    """List-price estimate. Local and CLI providers are free."""
    if provider not in _PRICES:
        return 0.0
    input_price, output_price = model_pricing(provider, model)
    write_rate, read_rate = _CACHE_RATES[provider]
    billed_input = (
        usage.input_tokens
        + usage.cache_creation_tokens * write_rate
        + usage.cache_read_tokens * read_rate
    )
    return (billed_input * input_price + usage.output_tokens * output_price) / 1_000_000


def _count(value: Any) -> int:
    return value if isinstance(value, int) and value > 0 else 0


def _anthropic_usage(raw: Any, into: UsageInfo) -> UsageInfo:
    """Merges an Anthropic ``usage`` object; stream events carry only some of the fields."""
    if isinstance(raw, dict):
        for field, key in (
            ("input_tokens", "input_tokens"),
            ("output_tokens", "output_tokens"),
            ("cache_creation_tokens", "cache_creation_input_tokens"),
            ("cache_read_tokens", "cache_read_input_tokens"),
        ):
            if value := _count(raw.get(key)):
                setattr(into, field, value)
    return into


def _openai_usage(raw: Any, into: UsageInfo | None = None) -> UsageInfo:
    into = into or UsageInfo()
    if isinstance(raw, dict):
        cached = _count((raw.get("prompt_tokens_details") or {}).get("cached_tokens"))
        into.cache_read_tokens = cached
        into.input_tokens = max(0, _count(raw.get("prompt_tokens")) - cached)
        into.output_tokens = _count(raw.get("completion_tokens"))
    return into


def _gemini_usage(raw: Any) -> UsageInfo:
    if not isinstance(raw, dict):
        return UsageInfo()
    cached = _count(raw.get("cachedContentTokenCount"))
    return UsageInfo(
        input_tokens=max(0, _count(raw.get("promptTokenCount")) - cached),
        output_tokens=_count(raw.get("candidatesTokenCount"))
        + _count(raw.get("thoughtsTokenCount")),
        cache_read_tokens=cached,
    )


def _ollama_usage(data: dict[str, Any], into: UsageInfo | None = None) -> UsageInfo:
    into = into or UsageInfo()
    into.input_tokens = _count(data.get("prompt_eval_count"))
    into.output_tokens = _count(data.get("eval_count"))
    return into


def _with_context(cached_context: str | None, prompt: str) -> str:
    return f"{cached_context}\n\n---\n\n{prompt}" if cached_context else prompt


def _rejects_reasoning(status: int, body: str, payload: dict[str, Any]) -> bool:
    """True for the HTTP 400 of a model that does not know the reasoning controls we sent."""
    return (
        status == 400
        and ("thinking" in body or "output_config" in body)
        and ("thinking" in payload or "output_config" in payload)
    )


def _strip_reasoning(payload: dict[str, Any]) -> None:
    payload.pop("thinking", None)
    payload.pop("output_config", None)


def extract_json_object(raw: str) -> dict[str, Any] | None:
    """Robustly extracts a JSON object from an LLM response (including fenced ```json blocks)."""
    if not raw:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", raw)
    candidate = fenced.group(1) if fenced else raw.strip()
    try:
        parsed = json.loads(candidate)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        # Try finding outer braces
        start = raw.find("{")
        end = raw.rfind("}")
        if start != -1 and end > start:
            try:
                parsed = json.loads(raw[start : end + 1])
                return parsed if isinstance(parsed, dict) else None
            except Exception:
                return None
    return None


class LLMRouter:
    """
    3-Layer AI Provider Router:
      1. Native Layer: OpenAI, Anthropic, Google Gemini, Ollama, LM Studio (OpenAI-compatible)
      2. BYO-CLI Layer (Experimental): Claude Code (`claude -p`), Gemini CLI (`gemini -p`)
      3. Graceful local fallback when no external model is enabled/available
    """

    def __init__(
        self,
        app_settings: dict[str, Any],
        *,
        usage_recorder: Callable[..., Any] | None = None,
        default_paper_id: str = "",
        default_operation: str = "",
        rate_limit_recorder: Callable[[str, str, dict[str, Any]], Any] | None = None,
        actor_type: str = "human",
        actor_name: str = "",
        run_id: str = "",
        budget_guard: Callable[[str], None] | None = None,
    ) -> None:
        self.settings = app_settings or {}
        self.providers = self.settings.get("providers") or {}
        self.routing = self.settings.get("routing") or {}
        self.usage_recorder = usage_recorder
        self.default_paper_id = default_paper_id
        self.default_operation = default_operation
        self.rate_limit_recorder = rate_limit_recorder
        self.actor_type = actor_type
        self.actor_name = actor_name
        self.run_id = run_id
        self.budget_guard = budget_guard

    def _record_rate_limits(self, provider: str, model: str, headers: Mapping[str, str]) -> None:
        """Telemetry only, like ``_record``."""
        if not self.rate_limit_recorder:
            return
        try:
            if parsed := parse_rate_limit_headers(provider, headers):
                self.rate_limit_recorder(provider, model, parsed)
        except Exception:
            logger.warning("Could not record rate limits", exc_info=True)

    def _record(
        self,
        provider: str,
        model: str,
        usage: UsageInfo | None,
        *,
        profile: str,
        operation: str,
        paper_id: str,
    ) -> None:
        """Telemetry only: a failing ledger never breaks an LLM call."""
        if not self.usage_recorder or not usage or usage.total <= 0:
            return
        try:
            kwargs: dict[str, Any] = {
                "paper_id": paper_id or self.default_paper_id,
                "operation": operation or self.default_operation or "other",
                "provider": provider,
                "model": model,
                "profile": profile,
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "cache_creation_tokens": usage.cache_creation_tokens,
                "cache_read_tokens": usage.cache_read_tokens,
                "estimated_cost_usd": estimate_cost_usd(provider, model, usage),
            }
            if self.actor_type != "human" or self.actor_name or self.run_id:
                kwargs["actor_type"] = self.actor_type
                kwargs["actor_name"] = self.actor_name
                kwargs["run_id"] = self.run_id
            self.usage_recorder(**kwargs)
        except Exception:
            logger.warning("Could not record LLM usage", exc_info=True)

    def _pick_provider(self, profile: ProfileName) -> tuple[str | None, str]:
        route = self.routing.get(profile) or {}
        preferred = route.get("provider", "auto")
        preferred_model = route.get("model", "")

        def is_usable(name: str) -> bool:
            cfg = self.providers.get(name) or {}
            if not cfg.get("enabled"):
                return False
            if name in ("openai", "anthropic", "gemini"):
                return bool(cfg.get("api_key"))
            if name in ("ollama", "lmstudio"):
                return bool(cfg.get("base_url"))
            if name in ("cli_claude", "cli_gemini"):
                cmd = cfg.get("command") or ("claude" if name == "cli_claude" else "gemini")
                return shutil.which(cmd) is not None
            return False

        def default_model(name: str) -> str:
            if name == "anthropic" and profile in ANTHROPIC_PROFILE_MODELS:
                return ANTHROPIC_PROFILE_MODELS[profile]
            return (self.providers.get(name) or {}).get("default_model", "")

        if preferred and preferred != "auto" and is_usable(preferred):
            return preferred, preferred_model or default_model(preferred)

        # Auto priority based on profile
        priority = (
            ["ollama", "lmstudio", "gemini", "openai", "anthropic", "cli_gemini", "cli_claude"]
            if profile == "fast"
            else ["anthropic", "openai", "gemini", "ollama", "lmstudio", "cli_claude", "cli_gemini"]
        )
        for name in priority:
            if is_usable(name):
                return name, default_model(name)
        return None, ""

    def has_provider(self, profile: ProfileName = "balanced") -> bool:
        return self._pick_provider(profile)[0] is not None

    def stream_complete(
        self,
        *,
        system: str,
        prompt: str,
        profile: ProfileName = "balanced",
        image_base64: str | None = None,
        temperature: float = 0.2,
        cached_context: str | None = None,
        reasoning: ReasoningLevel = "low",
        operation: str = "",
        paper_id: str = "",
    ) -> tuple[str, str, AsyncIterator[str]] | None:
        """
        Returns ``(provider, model, text_deltas)``, or None when no provider is configured.

        Anthropic, OpenAI, LM Studio and Ollama stream token by token; Gemini and the CLI
        adapters yield one chunk. The iterator raises :class:`LLMError` on failure.
        ``temperature`` is never sent to Anthropic, which rejects it.
        """
        provider, model = self._pick_provider(profile)
        if not provider:
            return None
        if self.budget_guard and provider in ("anthropic", "openai", "gemini"):
            self.budget_guard(provider)
        cfg = self.providers[provider]
        meta = {"profile": profile, "operation": operation, "paper_id": paper_id}
        full_prompt = _with_context(cached_context, prompt)
        if provider == "anthropic":
            model = model or "claude-sonnet-5-6"
            deltas = self._stream_anthropic(
                cfg, model, system, prompt, image_base64,
                cached_context=cached_context, reasoning=reasoning, meta=meta,
            )
        elif provider in ("openai", "lmstudio"):
            model = model or ("gpt-4o-mini" if provider == "openai" else "local-model")
            deltas = self._stream_openai_compat(
                cfg, model, system, full_prompt, image_base64, temperature, provider, meta=meta
            )
        elif provider == "ollama":
            model = model or "llama3.2"
            deltas = self._stream_ollama(
                cfg, model, system, full_prompt, image_base64, temperature, meta=meta
            )
        else:
            if provider == "gemini":
                model = model or "gemini-2.5-flash"
            else:
                model = f"{cfg.get('command') or provider.removeprefix('cli_')}-cli"
            deltas = self._stream_whole(
                provider,
                system=system,
                prompt=full_prompt,
                profile=profile,
                image_base64=image_base64,
                temperature=temperature,
                operation=operation,
                paper_id=paper_id,
            )
        return provider, model, deltas

    async def _stream_whole(self, provider: str, **kwargs: Any) -> AsyncIterator[str]:
        resp = await self.complete(**kwargs)
        if not resp or not resp.text.strip():
            raise LLMError(f"{provider} did not return an answer")
        yield resp.text

    async def _stream_anthropic(
        self,
        cfg: dict[str, Any],
        model: str,
        system: str,
        prompt: str,
        image_base64: str | None,
        max_tokens: int = ANTHROPIC_MAX_TOKENS,
        *,
        cached_context: str | None = None,
        reasoning: ReasoningLevel = "low",
        meta: dict[str, str] | None = None,
        usage: UsageInfo | None = None,
    ) -> AsyncIterator[str]:
        headers, payload = self._anthropic_request(
            cfg, model, system, prompt, image_base64,
            cached_context=cached_context, reasoning=reasoning,
        )
        payload["max_tokens"] = max_tokens
        payload["stream"] = True
        usage = usage if usage is not None else UsageInfo()
        finished = False
        active_model = model
        def on_headers(received: Mapping[str, str]) -> None:
            self._record_rate_limits("anthropic", active_model, received)

        try:
            lines = _stream_lines("anthropic", ANTHROPIC_URL, payload, headers, on_headers)
            try:
                first = await anext(lines, None)
            except LLMError as exc:
                if _rejects_reasoning(exc.status, str(exc), payload):
                    _strip_reasoning(payload)
                    lines = _stream_lines("anthropic", ANTHROPIC_URL, payload, headers, on_headers)
                    first = await anext(lines, None)
                elif exc.status == 404:
                    fallback_model = await _resolve_anthropic_fallback_model(
                        cfg.get("api_key", ""), active_model
                    )
                    if not fallback_model:
                        raise
                    active_model = fallback_model
                    headers, payload = self._anthropic_request(
                        cfg, active_model, system, prompt, image_base64,
                        cached_context=cached_context, reasoning=reasoning,
                    )
                    payload["max_tokens"] = max_tokens
                    payload["stream"] = True
                    lines = _stream_lines("anthropic", ANTHROPIC_URL, payload, headers, on_headers)
                    first = await anext(lines, None)
                else:
                    raise

            async def all_lines() -> AsyncIterator[str]:
                if first is not None:
                    yield first
                    async for rest in lines:
                        yield rest

            async for line in all_lines():
                raw = _sse_data(line)
                if raw is None:
                    continue
                event = _json_event("anthropic", raw)
                kind = event.get("type")
                delta = event.get("delta") or {}
                if kind == "message_start":
                    _anthropic_usage((event.get("message") or {}).get("usage"), usage)
                elif kind == "content_block_delta" and delta.get("type") == "text_delta":
                    yield delta.get("text", "")
                elif kind == "message_delta":
                    _anthropic_usage(event.get("usage"), usage)
                    if delta.get("stop_reason") == "refusal":
                        raise LLMError("The model declined to answer this request.")
                elif kind == "error":
                    error = event.get("error") or {}
                    raise LLMError(f"anthropic stream error: {str(error.get('message', ''))[:300]}")
                elif kind == "message_stop":
                    finished = True
            if not finished:
                raise LLMError("anthropic stream ended before the answer was complete")
        finally:
            # Aborted and partial streams were billed too.
            self._record(
                "anthropic", active_model, usage,
                **(meta or {"profile": "balanced", "operation": "", "paper_id": ""}),
            )

    async def _stream_openai_compat(
        self,
        cfg: dict[str, Any],
        model: str,
        system: str,
        prompt: str,
        image_base64: str | None,
        temperature: float,
        provider_name: str,
        *,
        meta: dict[str, str],
    ) -> AsyncIterator[str]:
        url, headers, payload = self._openai_request(
            cfg, model, system, prompt, image_base64, temperature
        )
        payload["stream"] = True
        if provider_name == "openai":
            payload["stream_options"] = {"include_usage": True}
        usage = UsageInfo()
        finished = False
        try:
            async for line in _stream_lines(
                provider_name,
                url,
                payload,
                headers,
                lambda received: self._record_rate_limits(provider_name, model, received),
            ):
                raw = _sse_data(line)
                if raw is None:
                    continue
                if raw == "[DONE]":
                    finished = True
                    break
                event = _json_event(provider_name, raw)
                if event.get("error"):
                    raise LLMError(f"{provider_name} stream error")
                if event.get("usage"):
                    _openai_usage(event["usage"], usage)
                choice = (event.get("choices") or [{}])[0]
                text = (choice.get("delta") or {}).get("content")
                if text:
                    yield text
                if choice.get("finish_reason"):
                    finished = True
            if not finished:
                raise LLMError(f"{provider_name} stream ended before the answer was complete")
        finally:
            self._record(provider_name, model, usage, **meta)

    async def _stream_ollama(
        self,
        cfg: dict[str, Any],
        model: str,
        system: str,
        prompt: str,
        image_base64: str | None,
        temperature: float,
        *,
        meta: dict[str, str],
    ) -> AsyncIterator[str]:
        url, payload = self._ollama_request(cfg, model, system, prompt, image_base64, temperature)
        payload["stream"] = True
        usage = UsageInfo()
        finished = False
        try:
            async for line in _stream_lines("ollama", url, payload):
                event = _json_event("ollama", line)
                if event.get("error"):
                    raise LLMError(f"ollama stream error: {str(event['error'])[:300]}")
                text = (event.get("message") or {}).get("content")
                if text:
                    yield text
                if event.get("done"):
                    _ollama_usage(event, usage)
                    finished = True
                    break
            if not finished:
                raise LLMError("ollama stream ended before the answer was complete")
        finally:
            self._record("ollama", model, usage, **meta)

    async def complete(
        self,
        *,
        system: str,
        prompt: str,
        profile: ProfileName = "balanced",
        image_base64: str | None = None,
        expect_json: bool = False,
        temperature: float = 0.2,
        long_output: bool = False,
        cached_context: str | None = None,
        reasoning: ReasoningLevel = "low",
        operation: str = "",
        paper_id: str = "",
    ) -> LLMResponse | None:
        """
        ``long_output`` allows a much larger answer and waits longer for it.

        ``cached_context`` is material shared by many calls (the paper): Anthropic caches it,
        other providers receive it ahead of the prompt.
        """
        provider, model = self._pick_provider(profile)
        if not provider:
            return None
        if self.budget_guard and provider in ("anthropic", "openai", "gemini"):
            self.budget_guard(provider)
        extra: dict[str, Any] = {"timeout": _LONG_TIMEOUT} if long_output else {}
        meta = {"profile": profile, "operation": operation, "paper_id": paper_id}
        full_prompt = _with_context(cached_context, prompt)
        response: LLMResponse | None = None

        try:
            if provider == "openai":
                response = await self._call_openai_compat(
                    self.providers["openai"], model or "gpt-4o-mini", system, full_prompt, image_base64, expect_json, temperature, **extra
                )
            elif provider == "lmstudio":
                response = await self._call_openai_compat(
                    self.providers["lmstudio"], model or "local-model", system, full_prompt, image_base64, expect_json, temperature, provider_name="lmstudio", **extra
                )
            elif provider == "anthropic" and long_output:
                model = model or "claude-sonnet-5-6"
                usage = UsageInfo()
                pieces = [
                    piece
                    async for piece in self._stream_anthropic(
                        self.providers["anthropic"], model, system, prompt, image_base64,
                        max_tokens=ANTHROPIC_LONG_MAX_TOKENS,
                        cached_context=cached_context, reasoning=reasoning,
                        meta=meta, usage=usage,
                    )
                ]
                # The stream has already recorded its own usage.
                return LLMResponse(
                    text="".join(pieces), provider="anthropic", model=model, usage=usage
                )
            elif provider == "anthropic":
                response = await self._call_anthropic(
                    self.providers["anthropic"], model or "claude-sonnet-5-6", system, prompt, image_base64,
                    cached_context=cached_context, reasoning=reasoning,
                )
            elif provider == "gemini":
                response = await self._call_gemini(
                    self.providers["gemini"], model or "gemini-2.5-flash", system, full_prompt, image_base64, expect_json, temperature, **extra
                )
            elif provider == "ollama":
                response = await self._call_ollama(
                    self.providers["ollama"], model or "llama3.2", system, full_prompt, image_base64, expect_json, temperature, **extra
                )
            elif provider in ("cli_claude", "cli_gemini"):
                response = await self._call_cli(provider, self.providers[provider], system, full_prompt, **extra)
        except httpx.HTTPStatusError as exc:
            logger.warning(
                "LLM HTTP error (%s/%s): %s %s",
                provider,
                model,
                exc.response.status_code,
                exc.response.text[:300],
            )
            return None
        except Exception as exc:
            logger.warning("LLM call failed (%s/%s): %s", provider, model, exc)
            return None
        if response:
            self._record(response.provider, response.model, response.usage, **meta)
        return response

    @staticmethod
    def _openai_request(
        cfg: dict[str, Any],
        model: str,
        system: str,
        prompt: str,
        image_base64: str | None,
        temperature: float,
    ) -> tuple[str, dict[str, str], dict[str, Any]]:
        base_url = (cfg.get("base_url") or "https://api.openai.com/v1").rstrip("/")
        headers = {"Content-Type": "application/json"}
        if cfg.get("api_key"):
            headers["Authorization"] = f"Bearer {cfg['api_key']}"

        user_content: Any = prompt
        if image_base64:
            data_url = (
                image_base64
                if image_base64.startswith("data:")
                else f"data:image/png;base64,{image_base64}"
            )
            user_content = [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": data_url}},
            ]

        payload: dict[str, Any] = {
            "model": model,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user_content},
            ],
        }
        return f"{base_url}/chat/completions", headers, payload

    async def _call_openai_compat(
        self,
        cfg: dict[str, Any],
        model: str,
        system: str,
        prompt: str,
        image_base64: str | None,
        expect_json: bool,
        temperature: float,
        provider_name: str = "openai",
        timeout: float = 90.0,
    ) -> LLMResponse:
        url, headers, payload = self._openai_request(
            cfg, model, system, prompt, image_base64, temperature
        )
        if expect_json and provider_name == "openai":
            payload["response_format"] = {"type": "json_object"}

        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(url, headers=headers, json=payload)
            # Before the status check: a 429 carries the most relevant limits.
            self._record_rate_limits(provider_name, model, resp.headers)
            resp.raise_for_status()
            data = resp.json()
            text = data["choices"][0]["message"]["content"]
            return LLMResponse(
                text=text, provider=provider_name, model=model,
                usage=_openai_usage(data.get("usage")),
            )

    @staticmethod
    def _anthropic_request(
        cfg: dict[str, Any],
        model: str,
        system: str,
        prompt: str,
        image_base64: str | None,
        *,
        cached_context: str | None = None,
        reasoning: ReasoningLevel = "low",
    ) -> tuple[dict[str, str], dict[str, Any]]:
        headers = {
            "x-api-key": cfg.get("api_key", ""),
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        system_field: Any = system
        if cached_context and len(cached_context) >= CACHE_MIN_CHARS:
            # The shared block goes first so every operation on a paper reuses the same prefix.
            system_field = [
                {"type": "text", "text": cached_context, "cache_control": {"type": "ephemeral"}},
                {"type": "text", "text": system},
            ]
        else:
            prompt = _with_context(cached_context, prompt)
        content: Any = prompt
        if image_base64:
            raw_b64 = image_base64.split(",", 1)[-1]
            content = [
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": "image/png", "data": raw_b64},
                },
                {"type": "text", "text": prompt},
            ]
        # No "temperature": Claude 5.x rejects it with HTTP 400.
        payload = {
            "model": model,
            "max_tokens": ANTHROPIC_MAX_TOKENS,
            "system": system_field,
            "messages": [{"role": "user", "content": content}],
        }
        if reasoning != "none":
            payload["output_config"] = {"effort": reasoning}
        elif _ALWAYS_THINKS_RE.search(model):
            payload["output_config"] = {"effort": "low"}
        else:
            payload["thinking"] = {"type": "disabled"}
        return headers, payload

    async def _call_anthropic(
        self,
        cfg: dict[str, Any],
        model: str,
        system: str,
        prompt: str,
        image_base64: str | None,
        *,
        cached_context: str | None = None,
        reasoning: ReasoningLevel = "low",
    ) -> LLMResponse:
        active_model = model
        headers, payload = self._anthropic_request(
            cfg, active_model, system, prompt, image_base64,
            cached_context=cached_context, reasoning=reasoning,
        )
        async with httpx.AsyncClient(timeout=180.0) as client:
            resp = await client.post(ANTHROPIC_URL, headers=headers, json=payload)
            if _rejects_reasoning(resp.status_code, resp.text, payload):
                _strip_reasoning(payload)
                resp = await client.post(ANTHROPIC_URL, headers=headers, json=payload)
            elif resp.status_code == 404:
                fallback_model = await _resolve_anthropic_fallback_model(
                    cfg.get("api_key", ""), active_model
                )
                if fallback_model:
                    active_model = fallback_model
                    headers, payload = self._anthropic_request(
                        cfg, active_model, system, prompt, image_base64,
                        cached_context=cached_context, reasoning=reasoning,
                    )
                    resp = await client.post(ANTHROPIC_URL, headers=headers, json=payload)
            self._record_rate_limits("anthropic", active_model, resp.headers)
            resp.raise_for_status()
            data = resp.json()
            parts = [b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"]
            return LLMResponse(
                text="\n".join(parts), provider="anthropic", model=active_model,
                usage=_anthropic_usage(data.get("usage"), UsageInfo()),
            )

    async def _call_gemini(
        self,
        cfg: dict[str, Any],
        model: str,
        system: str,
        prompt: str,
        image_base64: str | None,
        expect_json: bool,
        temperature: float,
        timeout: float = 90.0,
    ) -> LLMResponse:
        api_key = cfg.get("api_key", "")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        parts: list[dict[str, Any]] = [{"text": f"{system}\n\n{prompt}"}]
        if image_base64:
            raw_b64 = image_base64.split(",", 1)[-1]
            parts.append({"inline_data": {"mime_type": "image/png", "data": raw_b64}})

        gen_cfg: dict[str, Any] = {"temperature": temperature}
        if expect_json:
            gen_cfg["responseMimeType"] = "application/json"

        payload = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": gen_cfg,
        }
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(url, headers={"x-goog-api-key": api_key}, json=payload)
            resp.raise_for_status()
            data = resp.json()
            cands = data.get("candidates") or []
            text = ""
            if cands:
                p_list = (cands[0].get("content") or {}).get("parts") or []
                text = "\n".join(p.get("text", "") for p in p_list)
            return LLMResponse(
                text=text, provider="gemini", model=model,
                usage=_gemini_usage(data.get("usageMetadata")),
            )

    @staticmethod
    def _ollama_request(
        cfg: dict[str, Any],
        model: str,
        system: str,
        prompt: str,
        image_base64: str | None,
        temperature: float,
    ) -> tuple[str, dict[str, Any]]:
        base_url = (cfg.get("base_url") or "http://127.0.0.1:11434").rstrip("/")
        user_msg: dict[str, Any] = {"role": "user", "content": prompt}
        if image_base64:
            user_msg["images"] = [image_base64.split(",", 1)[-1]]
        options: dict[str, Any] = {"temperature": temperature}
        # Ollama silently drops the start of a prompt that exceeds its small default context.
        size = len(system) + len(prompt)
        if size > 6000:
            options["num_ctx"] = min(32768, size // 3 + 4096)
        payload: dict[str, Any] = {
            "model": model,
            "stream": False,
            "options": options,
            "messages": [{"role": "system", "content": system}, user_msg],
        }
        return f"{base_url}/api/chat", payload

    async def _call_ollama(
        self,
        cfg: dict[str, Any],
        model: str,
        system: str,
        prompt: str,
        image_base64: str | None,
        expect_json: bool,
        temperature: float,
        timeout: float = 120.0,
    ) -> LLMResponse:
        url, payload = self._ollama_request(cfg, model, system, prompt, image_base64, temperature)
        if expect_json:
            payload["format"] = "json"

        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
            text = (data.get("message") or {}).get("content", "")
            return LLMResponse(
                text=text, provider="ollama", model=model, usage=_ollama_usage(data)
            )

    async def _call_cli(
        self, provider: str, cfg: dict[str, Any], system: str, prompt: str, timeout: float = 90.0
    ) -> LLMResponse:
        """Experimental BYO-CLI headless subprocess adapter (never stores credentials)."""
        cmd_name = cfg.get("command") or ("claude" if provider == "cli_claude" else "gemini")
        binary = shutil.which(cmd_name)
        if not binary:
            raise RuntimeError(f"CLI binary '{cmd_name}' not found on PATH")

        full_prompt = f"{system}\n\n{prompt}"
        stdin_data: bytes | None = None
        argument = full_prompt
        if len(full_prompt) > _CLI_ARG_LIMIT:
            stdin_data = full_prompt.encode("utf-8")
            argument = "Follow the instructions provided on standard input."
        proc = await asyncio.create_subprocess_exec(
            binary,
            "-p",
            argument,
            stdin=asyncio.subprocess.PIPE if stdin_data else None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(stdin_data), timeout=timeout)
        if proc.returncode != 0:
            raise RuntimeError(stderr.decode("utf-8", errors="ignore")[:300])
        return LLMResponse(
            text=stdout.decode("utf-8", errors="ignore").strip(),
            provider=provider,
            model=f"{cmd_name}-cli",
        )

    @staticmethod
    async def detect_local_providers(app_settings: dict[str, Any]) -> dict[str, Any]:
        providers = app_settings.get("providers") or {}
        ollama_url = _base_url(providers, "ollama")
        lmstudio_url = _base_url(providers, "lmstudio")

        async def probe(url: str, key: str, field: str) -> tuple[bool, list[str]]:
            try:
                async with httpx.AsyncClient(timeout=2.5) as client:
                    r = await client.get(url)
                    if r.status_code == 200:
                        return True, [m[field] for m in r.json().get(key, []) if m.get(field)]
            except Exception:
                pass
            return False, []

        (ollama_online, ollama_models), (lmstudio_online, lmstudio_models) = await asyncio.gather(
            probe(f"{ollama_url}/api/tags", "models", "name"),
            probe(f"{lmstudio_url}/models", "data", "id"),
        )

        claude_cli_path = shutil.which((providers.get("cli_claude") or {}).get("command") or "claude")
        gemini_cli_path = shutil.which((providers.get("cli_gemini") or {}).get("command") or "gemini")

        return {
            "ollama": {"online": ollama_online, "base_url": ollama_url, "models": ollama_models},
            "lmstudio": {
                "online": lmstudio_online,
                "base_url": lmstudio_url,
                "models": lmstudio_models,
            },
            "cli_claude": {"available": bool(claude_cli_path), "path": claude_cli_path or ""},
            "cli_gemini": {"available": bool(gemini_cli_path), "path": gemini_cli_path or ""},
        }


# ---------- Model catalogs ----------
_CATALOG_TIMEOUT = 8.0
_DEFAULT_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "ollama": "http://127.0.0.1:11434",
    "lmstudio": "http://127.0.0.1:1234/v1",
}
_FALLBACK_MODELS = {
    "anthropic": (
        "claude-sonnet-5-6",
        "claude-opus-5-6",
        "claude-haiku-5-5",
        "claude-sonnet-4-6",
        "claude-opus-4-6",
    ),
    "openai": (
        "gpt-4.1",
        "gpt-4.1-mini",
        "gpt-4.1-nano",
        "gpt-4o",
        "gpt-4o-mini",
        "o3-mini",
        "o4-mini",
    ),
    "gemini": ("gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.5-flash-lite"),
    "cli_claude": ("claude-sonnet-5-6", "claude-opus-5-6", "claude-haiku-5-5"),
    "cli_gemini": ("gemini-2.5-pro", "gemini-2.5-flash"),
}
_FALLBACK_OPENAI_EMBEDDINGS = ("text-embedding-3-small", "text-embedding-3-large")
_OPENAI_CHAT_PREFIXES = ("gpt-", "o1", "o3", "o4", "chatgpt-")
_OPENAI_NON_CHAT = (
    "embedding", "tts", "whisper", "dall-e", "moderation", "audio", "realtime", "transcribe",
    "image", "sora",
)
_LOCAL_EMBEDDING_MARKERS = ("embed", "bge", "mxbai")


def _base_url(providers: dict[str, Any], name: str) -> str:
    return ((providers.get(name) or {}).get("base_url") or _DEFAULT_BASE_URLS[name]).rstrip("/")


def _model_entry(provider: str, model_id: str, label: str = "") -> dict[str, Any]:
    input_price, output_price = model_pricing(provider, model_id)
    return {
        "id": model_id,
        "label": label or model_id,
        "input_per_mtok": float(input_price),
        "output_per_mtok": float(output_price),
        "free": provider in ("ollama", "lmstudio"),
    }


def _catalog(source: str, models: list[dict[str, Any]], error: str = "") -> dict[str, Any]:
    return {"source": source, "error": error, "models": models}


def _fallback_catalog(provider: str, error: str = "") -> dict[str, Any]:
    models = [_model_entry(provider, m) for m in _FALLBACK_MODELS[provider]]
    return _catalog("fallback", models, error)


async def _get_items(url: str, key: str, **kwargs: Any) -> list[dict[str, Any]]:
    async def fetch() -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=_CATALOG_TIMEOUT) as client:
            resp = await client.get(url, **kwargs)
            resp.raise_for_status()
            return [item for item in resp.json()[key] if isinstance(item, dict)]

    # httpx timeouts are per read/write; this bounds the whole request.
    return await asyncio.wait_for(fetch(), _CATALOG_TIMEOUT)


def _safe_error(exc: Exception) -> str:
    """Exception text can contain URLs, so only the kind of failure is reported."""
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    return type(exc).__name__


async def _anthropic_catalog(api_key: str) -> dict[str, Any]:
    if not api_key:
        return _fallback_catalog("anthropic")
    try:
        items = await _get_items(
            "https://api.anthropic.com/v1/models",
            "data",
            headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
            params={"limit": 1000},
        )
        models = [
            _model_entry("anthropic", m["id"], m.get("display_name") or "")
            for m in items
            if m.get("id")
        ]
    except Exception as exc:
        return _fallback_catalog("anthropic", _safe_error(exc))
    if not models:
        return _fallback_catalog("anthropic", "No models returned")
    return _catalog("live", models)


async def _openai_catalog(api_key: str, base_url: str) -> tuple[dict[str, Any], list[str]]:
    embeddings = list(_FALLBACK_OPENAI_EMBEDDINGS)
    if not api_key:
        return _fallback_catalog("openai"), embeddings
    try:
        items = await _get_items(
            f"{base_url}/models", "data", headers={"Authorization": f"Bearer {api_key}"}
        )
        ids = [
            m["id"]
            for m in sorted(
                (m for m in items if m.get("id")),
                key=lambda m: (-_count(m.get("created")), m["id"]),
            )
        ]
        models = [
            _model_entry("openai", i)
            for i in ids
            if i.startswith(_OPENAI_CHAT_PREFIXES) and not any(x in i for x in _OPENAI_NON_CHAT)
        ]
    except Exception as exc:
        return _fallback_catalog("openai", _safe_error(exc)), embeddings
    if not models:
        return _fallback_catalog("openai", "No models returned"), embeddings
    return _catalog("live", models), [i for i in ids if i.startswith("text-embedding-")]


async def _gemini_catalog(api_key: str) -> dict[str, Any]:
    if not api_key:
        return _fallback_catalog("gemini")
    try:
        items = await _get_items(
            "https://generativelanguage.googleapis.com/v1beta/models",
            "models",
            headers={"x-goog-api-key": api_key},
            params={"pageSize": 1000},
        )
        models = [
            _model_entry(
                "gemini", m["name"].removeprefix("models/"), m.get("displayName") or ""
            )
            for m in items
            if m.get("name") and "generateContent" in (m.get("supportedGenerationMethods") or [])
        ]
    except Exception as exc:
        return _fallback_catalog("gemini", _safe_error(exc))
    if not models:
        return _fallback_catalog("gemini", "No models returned")
    return _catalog("live", models)


async def _local_catalog(provider: str, url: str, key: str, field: str) -> dict[str, Any]:
    try:
        items = await _get_items(url, key)
    except Exception as exc:
        return _catalog("offline", [], _safe_error(exc))
    return _catalog("live", [_model_entry(provider, m[field]) for m in items if m.get(field)])


async def fetch_provider_models(app_settings: dict[str, Any]) -> dict[str, Any]:
    """Live model catalogs of every provider; an unreachable one never fails the others."""
    providers = app_settings.get("providers") or {}

    def key(name: str) -> str:
        return str((providers.get(name) or {}).get("api_key") or "")

    anthropic, (openai, openai_embeddings), gemini, ollama, lmstudio = await asyncio.gather(
        _anthropic_catalog(key("anthropic")),
        _openai_catalog(key("openai"), _base_url(providers, "openai")),
        _gemini_catalog(key("gemini")),
        _local_catalog("ollama", f"{_base_url(providers, 'ollama')}/api/tags", "models", "name"),
        _local_catalog("lmstudio", f"{_base_url(providers, 'lmstudio')}/models", "data", "id"),
    )

    def shared(cli: str, api: dict[str, Any]) -> dict[str, Any]:
        """A CLI offers the models of its vendor's API, at no per-token price."""
        if api["source"] != "live":
            return _fallback_catalog(cli)
        return _catalog(
            "live", [_model_entry(cli, m["id"], m["label"]) for m in api["models"]]
        )

    ollama_embeddings = [
        m["id"]
        for m in ollama["models"]
        if any(marker in m["id"].lower() for marker in _LOCAL_EMBEDDING_MARKERS)
    ]
    return {
        "providers": {
            "anthropic": anthropic,
            "openai": openai,
            "gemini": gemini,
            "ollama": ollama,
            "lmstudio": lmstudio,
            "cli_claude": shared("cli_claude", anthropic),
            "cli_gemini": shared("cli_gemini", gemini),
        },
        "embedding_models": {
            "ollama": ollama_embeddings or ["nomic-embed-text"],
            "openai": openai_embeddings,
        },
    }
