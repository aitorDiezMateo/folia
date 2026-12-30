from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

import httpx
import numpy as np

from backend.rag.local_models import (
    DEFAULT_MODEL,
    MODELS,
    ModelUnavailable,
    get_embedder,
    model_dir,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EmbeddingStatus:
    provider: str
    #: Stored with every vector, so vectors of two models are never compared.
    model_key: str
    ready: bool
    reason: str = ""


def _unit(vec: np.ndarray) -> np.ndarray:
    vec = np.asarray(vec, dtype=np.float32)
    norm = float(np.linalg.norm(vec))
    return vec / norm if norm > 1e-8 else vec


class EmbeddingService:
    """Turns text into vectors with the configured model.

    There is no substitute when the model is missing: callers get ``ModelUnavailable`` and search
    falls back to full-text matching, which ranks better than vectors without meaning.
    """

    def status(self, app_settings: dict[str, Any] | None = None) -> EmbeddingStatus:
        cfg = app_settings or {}
        emb = cfg.get("embeddings") or {}
        providers = cfg.get("providers") or {}
        provider = str(emb.get("provider") or "local")
        model = str(emb.get("model") or "")
        if provider == "none":
            return EmbeddingStatus("none", "", False, "disabled")
        if provider == "ollama":
            model = model or (providers.get("ollama") or {}).get("embedding_model") or "nomic-embed-text"
            return EmbeddingStatus("ollama", f"ollama:{model}", True)
        if provider == "openai":
            model = model or "text-embedding-3-small"
            has_key = bool((providers.get("openai") or {}).get("api_key"))
            return EmbeddingStatus(
                "openai", f"openai:{model}", has_key, "" if has_key else "missing_api_key"
            )
        model = model if model in MODELS else DEFAULT_MODEL
        ready = model_dir(model) is not None
        return EmbeddingStatus("local", f"local:{model}", ready, "" if ready else "not_installed")

    async def embed_documents(
        self, texts: list[str], app_settings: dict[str, Any] | None = None
    ) -> np.ndarray:
        return await self._embed(texts, app_settings, query=False)

    async def embed_query(self, text: str, app_settings: dict[str, Any] | None = None) -> np.ndarray:
        return (await self._embed([text], app_settings, query=True))[0]

    async def _embed(
        self, texts: list[str], app_settings: dict[str, Any] | None, *, query: bool
    ) -> np.ndarray:
        status = self.status(app_settings)
        if not status.ready:
            raise ModelUnavailable(status.reason)
        model = status.model_key.split(":", 1)[1]
        if status.provider == "local":
            return await asyncio.to_thread(get_embedder(model).embed, texts, query=query)
        providers = (app_settings or {}).get("providers") or {}
        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                if status.provider == "ollama":
                    vectors = await self._ollama(client, providers, model, texts)
                else:
                    vectors = await self._openai(client, providers, model, texts)
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
            raise ModelUnavailable(f"{status.provider}: {exc}") from exc
        if len(vectors) != len(texts):
            raise ModelUnavailable(f"{status.provider} returned {len(vectors)} of {len(texts)} vectors")
        return np.stack([_unit(np.asarray(v)) for v in vectors])

    @staticmethod
    async def _ollama(
        client: httpx.AsyncClient, providers: dict[str, Any], model: str, texts: list[str]
    ) -> list[list[float]]:
        cfg = providers.get("ollama") or {}
        base_url = (cfg.get("base_url") or "http://127.0.0.1:11434").rstrip("/")
        resp = await client.post(f"{base_url}/api/embed", json={"model": model, "input": texts})
        resp.raise_for_status()
        return resp.json()["embeddings"]

    @staticmethod
    async def _openai(
        client: httpx.AsyncClient, providers: dict[str, Any], model: str, texts: list[str]
    ) -> list[list[float]]:
        cfg = providers.get("openai") or {}
        base_url = (cfg.get("base_url") or "https://api.openai.com/v1").rstrip("/")
        resp = await client.post(
            f"{base_url}/embeddings",
            headers={"Authorization": f"Bearer {cfg.get('api_key') or ''}"},
            json={"model": model, "input": texts},
        )
        resp.raise_for_status()
        rows = sorted(resp.json()["data"], key=lambda d: d["index"])
        return [r["embedding"] for r in rows]
