from __future__ import annotations

import hashlib
import math
import re
from typing import Any

import httpx
import numpy as np

TOKEN_RE = re.compile(r"[a-zA-Z0-9áéíóúüñÁÉÍÓÚÜÑ_]+")


class EmbeddingService:
    """Bilingual local-first embedding service supporting Ollama, OpenAI, and deterministic local hashing."""

    def __init__(self, dim: int = 384) -> None:
        self.dim = dim

    def _hash_embed(self, text: str) -> np.ndarray:
        vec = np.zeros(self.dim, dtype=np.float32)
        lowered = text.lower()
        tokens = TOKEN_RE.findall(lowered)
        if not tokens:
            return vec

        # Word unigrams + bigrams + character 3-grams for cross-lingual/morphological resilience
        features: list[tuple[str, float]] = []
        for tok in tokens:
            features.append((f"w:{tok}", 1.5))
            if len(tok) >= 4:
                for i in range(len(tok) - 2):
                    features.append((f"c:{tok[i : i + 3]}", 0.35))
        for i in range(len(tokens) - 1):
            features.append((f"b:{tokens[i]}_{tokens[i + 1]}", 1.1))

        for feat, weight in features:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "little") % self.dim
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign * weight

        norm = float(np.linalg.norm(vec))
        if norm > 1e-8:
            vec /= norm
        return vec

    def _fit_dim(self, arr: np.ndarray) -> np.ndarray:
        if arr.shape[0] == self.dim:
            norm = float(np.linalg.norm(arr))
            return arr / norm if norm > 1e-8 else arr
        if arr.shape[0] > self.dim:
            out = arr[: self.dim].astype(np.float32)
        else:
            out = np.zeros(self.dim, dtype=np.float32)
            out[: arr.shape[0]] = arr.astype(np.float32)
        norm = float(np.linalg.norm(out))
        return out / norm if norm > 1e-8 else out

    async def embed_text(self, text: str, app_settings: dict[str, Any] | None = None) -> np.ndarray:
        cfg = app_settings or {}
        emb_cfg = cfg.get("embeddings") or {}
        provider = emb_cfg.get("provider", "local_hash")
        providers = cfg.get("providers") or {}

        if provider == "ollama":
            ollama_cfg = providers.get("ollama") or {}
            base_url = (ollama_cfg.get("base_url") or "http://127.0.0.1:11434").rstrip("/")
            model = emb_cfg.get("model") or ollama_cfg.get("embedding_model") or "nomic-embed-text"
            try:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.post(
                        f"{base_url}/api/embeddings",
                        json={"model": model, "prompt": text[:6000]},
                    )
                    if resp.status_code == 200:
                        emb = resp.json().get("embedding")
                        if emb:
                            return self._fit_dim(np.array(emb, dtype=np.float32))
            except Exception:
                pass

        if provider == "openai":
            oa_cfg = providers.get("openai") or {}
            api_key = oa_cfg.get("api_key") or ""
            base_url = (oa_cfg.get("base_url") or "https://api.openai.com/v1").rstrip("/")
            if api_key:
                try:
                    async with httpx.AsyncClient(timeout=10.0) as client:
                        resp = await client.post(
                            f"{base_url}/embeddings",
                            headers={"Authorization": f"Bearer {api_key}"},
                            json={"model": emb_cfg.get("model") or "text-embedding-3-small", "input": text[:6000]},
                        )
                        if resp.status_code == 200:
                            data = resp.json().get("data") or []
                            if data:
                                return self._fit_dim(np.array(data[0]["embedding"], dtype=np.float32))
                except Exception:
                    pass

        return self._hash_embed(text)

    async def embed_batch(self, texts: list[str], app_settings: dict[str, Any] | None = None) -> list[np.ndarray]:
        return [await self.embed_text(t, app_settings) for t in texts]

    @staticmethod
    def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
        denom = float(np.linalg.norm(a) * np.linalg.norm(b))
        if denom < 1e-9:
            return 0.0
        val = float(np.dot(a, b) / denom)
        return 0.0 if math.isnan(val) else val
