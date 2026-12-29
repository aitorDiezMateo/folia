"""Rate-limit capture, rolling usage windows and live model catalogs. Offline."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.db.database import Database, set_db
from backend.db.repositories import Repository
from backend.llm.providers import LLMRouter, parse_rate_limit_headers

ANTHROPIC = {"providers": {"anthropic": {"enabled": True, "api_key": "test-key"}}}
OPENAI = {"providers": {"openai": {"enabled": True, "api_key": "test-key"}}}
ANTHROPIC_HEADERS = {
    "anthropic-ratelimit-requests-limit": "50",
    "anthropic-ratelimit-requests-remaining": "49",
    "anthropic-ratelimit-requests-reset": "2026-01-01T00:01:00Z",
}
OPENAI_HEADERS = {"x-ratelimit-limit-requests": "500", "x-ratelimit-remaining-tokens": "900"}
SECRETS = {
    "x-api-key": "sk-secret-value",
    "authorization": "Bearer sk-secret-value",
    "set-cookie": "session=sk-secret-value",
}


@pytest.fixture()
def client(tmp_path: Path) -> Iterator[TestClient]:
    set_db(Database(tmp_path / "test_folia.db", embedding_dim=384))
    from backend.main import create_app

    with TestClient(create_app()) as c:
        yield c


@pytest.fixture()
def repo(client: TestClient, tmp_path: Path) -> Repository:
    return Repository(Database(tmp_path / "test_folia.db", embedding_dim=384))


def _mock_http(monkeypatch: pytest.MonkeyPatch, handler: Any) -> list[httpx.Request]:
    requests: list[httpx.Request] = []
    real_client = httpx.AsyncClient

    def recording(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    def factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(recording)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    return requests


def _sse(headers: dict[str, str], *events: Any) -> httpx.Response:
    body = "".join(
        f"data: {e if isinstance(e, str) else json.dumps(e)}\n\n" for e in events
    )
    return httpx.Response(200, content=body.encode(), headers=headers)


# ---------- Header parsing ----------
def test_parses_anthropic_standard_limits_and_drops_auth_headers() -> None:
    headers = {
        "Anthropic-RateLimit-Requests-Limit": "50",
        "anthropic-ratelimit-requests-remaining": "49",
        "anthropic-ratelimit-requests-reset": "2026-01-01T00:01:00Z",
        "anthropic-ratelimit-input-tokens-limit": "30000",
        "anthropic-ratelimit-input-tokens-remaining": "29000",
        "anthropic-ratelimit-output-tokens-remaining": "8000",
        "anthropic-ratelimit-output-tokens-reset": "2026-01-01T00:02:00Z",
        "anthropic-ratelimit-tokens-limit": "38000",
        **SECRETS,
    }
    parsed = parse_rate_limit_headers("anthropic", headers)
    assert parsed
    assert parsed["requests_limit"] == 50 and parsed["requests_remaining"] == 49
    assert parsed["requests_reset"] == "2026-01-01T00:01:00Z"
    assert parsed["input_tokens_limit"] == 30000 and parsed["input_tokens_remaining"] == 29000
    assert parsed["output_tokens_remaining"] == 8000 and parsed["tokens_limit"] == 38000
    assert "output_tokens_limit" not in parsed and "windows" not in parsed
    assert all("ratelimit" in key for key in parsed["raw_headers"])
    assert "secret" not in json.dumps(parsed)


def test_parses_anthropic_unified_windows() -> None:
    parsed = parse_rate_limit_headers(
        "anthropic",
        {
            "anthropic-ratelimit-unified-status": "allowed",
            "anthropic-ratelimit-unified-5h-utilization": "0.42",
            "anthropic-ratelimit-unified-5h-reset": "1767225600",
            "anthropic-ratelimit-unified-5h-status": "allowed",
            "anthropic-ratelimit-unified-7d-utilization": "0.1",
            "anthropic-ratelimit-unified-7d_opus-status": "allowed_warning",
        },
    )
    assert parsed
    assert parsed["windows"] == [
        {"name": "5h", "utilization": 0.42, "reset": "1767225600", "status": "allowed"},
        {"name": "7d", "utilization": 0.1, "reset": "", "status": ""},
        {"name": "7d_opus", "utilization": None, "reset": "", "status": "allowed_warning"},
    ]


def test_parses_openai_limits_and_ignores_the_rest() -> None:
    parsed = parse_rate_limit_headers(
        "openai",
        {
            "x-ratelimit-limit-requests": "500",
            "x-ratelimit-remaining-requests": "499",
            "x-ratelimit-reset-requests": "120ms",
            "x-ratelimit-limit-tokens": "30000",
            "x-ratelimit-remaining-tokens": "29000",
            "x-ratelimit-reset-tokens": "6m0s",
            **SECRETS,
        },
    )
    assert parsed
    assert {k: v for k, v in parsed.items() if k != "raw_headers"} == {
        "requests_limit": 500,
        "requests_remaining": 499,
        "requests_reset": "120ms",
        "tokens_limit": 30000,
        "tokens_remaining": 29000,
        "tokens_reset": "6m0s",
    }
    assert "secret" not in json.dumps(parsed)
    assert parse_rate_limit_headers("openai", SECRETS) is None
    assert parse_rate_limit_headers("anthropic", OPENAI_HEADERS) is None
    assert parse_rate_limit_headers("lmstudio", OPENAI_HEADERS) is None


# ---------- Capture ----------
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("provider", ["anthropic", "openai"])
async def test_router_stores_rate_limits(
    repo: Repository, monkeypatch: pytest.MonkeyPatch, provider: str, stream: bool
) -> None:
    headers = ANTHROPIC_HEADERS if provider == "anthropic" else OPENAI_HEADERS

    def handler(request: httpx.Request) -> httpx.Response:
        if provider == "anthropic":
            if stream:
                return _sse(
                    headers,
                    {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "ok"}},
                    {"type": "message_stop"},
                )
            return httpx.Response(
                200, headers=headers, json={"content": [{"type": "text", "text": "ok"}]}
            )
        if stream:
            return _sse(headers, {"choices": [{"delta": {"content": "ok"}}]}, "[DONE]")
        return httpx.Response(
            200, headers=headers, json={"choices": [{"message": {"content": "ok"}}]}
        )

    _mock_http(monkeypatch, handler)
    router = LLMRouter(
        ANTHROPIC if provider == "anthropic" else OPENAI,
        rate_limit_recorder=repo.upsert_provider_rate_limits,
    )
    if stream:
        result = router.stream_complete(system="s", prompt="p")
        assert result and [d async for d in result[2]] == ["ok"]
    else:
        response = await router.complete(system="s", prompt="p")
        assert response and response.text == "ok"

    snapshot = repo.list_provider_rate_limits()[provider]
    assert snapshot["requests_limit"] == (50 if provider == "anthropic" else 500)
    assert snapshot["model"] and snapshot["updated_at"]


@pytest.mark.parametrize("stream", [False, True])
async def test_limits_of_a_429_are_kept(
    repo: Repository, monkeypatch: pytest.MonkeyPatch, stream: bool
) -> None:
    _mock_http(
        monkeypatch,
        lambda r: httpx.Response(
            429,
            headers={"anthropic-ratelimit-requests-remaining": "0"},
            json={"error": {"message": "slow down"}},
        ),
    )
    router = LLMRouter(ANTHROPIC, rate_limit_recorder=repo.upsert_provider_rate_limits)
    assert await router.complete(system="s", prompt="p", long_output=stream) is None
    assert repo.list_provider_rate_limits()["anthropic"]["requests_remaining"] == 0


async def test_broken_limit_recorder_does_not_break_the_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _mock_http(
        monkeypatch,
        lambda r: httpx.Response(
            200, headers=ANTHROPIC_HEADERS, json={"content": [{"type": "text", "text": "ok"}]}
        ),
    )

    def broken(*args: Any) -> None:
        raise RuntimeError("disk full")

    response = await LLMRouter(ANTHROPIC, rate_limit_recorder=broken).complete(
        system="s", prompt="p"
    )
    assert response and response.text == "ok"


# ---------- Usage windows ----------
def _spend(repo: Repository, provider: str, age: str, cost: float, paper_id: str = "") -> None:
    usage_id = repo.record_llm_usage(
        operation="x",
        provider=provider,
        model="m",
        paper_id=paper_id,
        input_tokens=1,
        output_tokens=2,
        cache_creation_tokens=3,
        cache_read_tokens=4,
        estimated_cost_usd=cost,
    )
    with repo.db.connection() as conn:
        conn.execute(
            "UPDATE llm_usage SET created_at = datetime('now', ?) WHERE id = ?", (age, usage_id)
        )


def test_usage_by_provider_windows_and_budget(client: TestClient, repo: Repository) -> None:
    empty = client.get("/api/usage").json()
    assert empty["by_provider"] == [] and empty["rate_limits"] == {}
    assert empty["month_cost_usd"] == 0.0 and empty["monthly_budget_usd"] == 0.0

    for age, cost in (
        ("-10 minutes", 1.0),
        ("-3 hours", 2.0),
        ("-20 hours", 4.0),
        ("-3 days", 8.0),
        ("-20 days", 16.0),
        ("-40 days", 32.0),
    ):
        _spend(repo, "anthropic", age, cost)
    _spend(repo, "openai", "-20 days", 0.5, paper_id="p1")
    repo.upsert_provider_rate_limits("gemini", "g", {"requests_limit": 1})
    client.patch("/api/settings", json={"monthly_budget_usd": 25})

    summary = client.get("/api/usage", params={"hours": 5}).json()
    assert summary["totals"]["calls"] == 2 and len(summary["recent"]) == 2
    assert summary["month_cost_usd"] == 31.5 and summary["monthly_budget_usd"] == 25.0
    assert summary["rate_limits"]["gemini"]["requests_limit"] == 1

    providers = {p["provider"]: p for p in summary["by_provider"]}
    assert set(providers) == {"anthropic", "openai", "gemini"}
    anthropic = providers["anthropic"]
    assert anthropic["calls"] == 2 and anthropic["estimated_cost_usd"] == 3.0
    assert anthropic["cache_read_tokens"] == 8 and anthropic["rate_limits"] is None
    assert {k: v["calls"] for k, v in anthropic["windows"].items()} == {
        "h1": 1,
        "h5": 2,
        "h24": 3,
        "d7": 4,
        "d30": 5,
    }
    assert anthropic["windows"]["h5"] == {"calls": 2, "tokens": 20, "estimated_cost_usd": 3.0}
    assert providers["openai"]["calls"] == 0 and providers["openai"]["windows"]["d30"]["calls"] == 1
    assert providers["gemini"]["windows"]["d30"]["calls"] == 0
    assert providers["gemini"]["rate_limits"]["model"] == "g"

    assert client.get("/api/usage", params={"days": 7}).json()["totals"]["calls"] == 4
    assert client.get("/api/usage", params={"days": 365}).json()["totals"]["calls"] == 7
    scoped = client.get("/api/usage", params={"paper_id": "p1"}).json()
    assert scoped["totals"]["calls"] == 1 and scoped["month_cost_usd"] == 31.5

    for params in ({"hours": 0}, {"hours": 721}, {"days": 366}):
        assert client.get("/api/usage", params=params).status_code == 422

    client.delete("/api/usage")
    cleared = client.get("/api/usage").json()
    assert [p["provider"] for p in cleared["by_provider"]] == ["gemini"]
    assert "gemini" in cleared["rate_limits"]


# ---------- Model catalogs ----------
def _catalog_handler(request: httpx.Request) -> httpx.Response:
    host, path = request.url.host, request.url.path
    if host == "api.anthropic.com":
        return httpx.Response(
            200, json={"data": [{"id": "claude-sonnet-5-6", "display_name": "Claude Sonnet 5.6"}]}
        )
    if host == "api.openai.com":
        ids = [
            ("gpt-4o", 1),
            ("gpt-4.1", 5),
            ("o3-mini", 3),
            ("gpt-4o-realtime-preview", 9),
            ("gpt-image-1", 9),
            ("whisper-1", 9),
            ("text-embedding-3-small", 2),
            ("davinci-002", 1),
        ]
        return httpx.Response(200, json={"data": [{"id": i, "created": c} for i, c in ids]})
    if host == "generativelanguage.googleapis.com":
        return httpx.Response(
            200,
            json={
                "models": [
                    {
                        "name": "models/gemini-2.5-flash",
                        "displayName": "Gemini 2.5 Flash",
                        "supportedGenerationMethods": ["generateContent"],
                    },
                    {
                        "name": "models/text-embedding-004",
                        "supportedGenerationMethods": ["embedContent"],
                    },
                ]
            },
        )
    if path == "/api/tags":
        return httpx.Response(200, json={"models": [{"name": "llama3.2"}, {"name": "bge-m3"}]})
    if path == "/v1/models" and request.url.port == 1234:
        return httpx.Response(200, json={"data": [{"id": "qwen-local"}]})
    return httpx.Response(404)


def _enable_keys(client: TestClient) -> None:
    client.patch(
        "/api/settings",
        json={
            "providers": {
                name: {"enabled": True, "api_key": f"{name}-test-key"}
                for name in ("anthropic", "openai", "gemini")
            }
        },
    )


def test_live_model_catalogs(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    requests = _mock_http(monkeypatch, _catalog_handler)
    _enable_keys(client)
    body = client.get("/api/providers/models").json()
    providers = body["providers"]
    assert {name: p["source"] for name, p in providers.items()} == dict.fromkeys(
        ("anthropic", "openai", "gemini", "ollama", "lmstudio", "cli_claude", "cli_gemini"), "live"
    )
    assert providers["anthropic"]["models"] == [
        {
            "id": "claude-sonnet-5-6",
            "label": "Claude Sonnet 5.6",
            "input_per_mtok": 2.0,
            "output_per_mtok": 10.0,
            "free": False,
        }
    ]
    assert [m["id"] for m in providers["openai"]["models"]] == ["gpt-4.1", "o3-mini", "gpt-4o"]
    assert [(m["id"], m["label"]) for m in providers["gemini"]["models"]] == [
        ("gemini-2.5-flash", "Gemini 2.5 Flash")
    ]
    assert all(m["free"] for m in providers["ollama"]["models"] + providers["lmstudio"]["models"])
    cli = providers["cli_claude"]["models"][0]
    assert cli["id"] == "claude-sonnet-5-6" and cli["input_per_mtok"] == 0.0 and not cli["free"]
    assert providers["cli_gemini"]["models"][0]["id"] == "gemini-2.5-flash"
    assert body["embedding_models"] == {
        "ollama": ["bge-m3"],
        "openai": ["text-embedding-3-small"],
    }
    assert not any("test-key" in str(r.url) for r in requests)
    assert "test-key" not in json.dumps(body)

    # Cached until refreshed or the settings change.
    count = len(requests)
    assert client.get("/api/providers/models").json() == body and len(requests) == count
    client.get("/api/providers/models", params={"refresh": True})
    assert len(requests) == 2 * count
    client.patch("/api/settings", json={"theme": "dark"})
    client.get("/api/providers/models")
    assert len(requests) == 3 * count


def test_model_cache_expires(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.api import routes

    requests = _mock_http(monkeypatch, _catalog_handler)
    monkeypatch.setattr(routes._ModelsCache, "TTL", 0.0)
    client.get("/api/providers/models")
    count = len(requests)
    client.get("/api/providers/models")
    assert len(requests) == 2 * count


@pytest.mark.parametrize("with_keys", [False, True])
def test_model_catalog_fallbacks(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, with_keys: bool
) -> None:
    def down(request: httpx.Request) -> httpx.Response:
        if request.url.host.endswith(".com"):
            return httpx.Response(401, json={"error": {"message": "bad key"}})
        raise httpx.ConnectError("refused", request=request)

    requests = _mock_http(monkeypatch, down)
    if with_keys:
        _enable_keys(client)
    body = client.get("/api/providers/models").json()
    providers = body["providers"]
    for name in ("anthropic", "openai", "gemini"):
        assert providers[name]["source"] == "fallback" and providers[name]["models"]
        assert providers[name]["error"] == ("HTTP 401" if with_keys else "")
    assert len(requests) == (5 if with_keys else 2)
    for name in ("ollama", "lmstudio"):
        assert providers[name] == {"source": "offline", "error": "ConnectError", "models": []}
    assert [m["id"] for m in providers["cli_claude"]["models"]] == [
        "claude-sonnet-5-6",
        "claude-opus-5-6",
        "claude-haiku-5-5",
    ]
    assert [m["id"] for m in providers["cli_gemini"]["models"]] == [
        "gemini-2.5-pro",
        "gemini-2.5-flash",
    ]
    assert body["embedding_models"]["ollama"] == ["nomic-embed-text"]


def test_detect_includes_lmstudio(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    down = False
    _mock_http(monkeypatch, lambda r: httpx.Response(500) if down else _catalog_handler(r))
    found = client.get("/api/providers/detect").json()
    assert found["lmstudio"] == {
        "online": True,
        "base_url": "http://127.0.0.1:1234/v1",
        "models": ["qwen-local"],
    }
    assert found["ollama"]["online"] and "cli_claude" in found

    down = True
    offline = client.get("/api/providers/detect").json()
    assert offline["lmstudio"]["online"] is False and offline["lmstudio"]["models"] == []
