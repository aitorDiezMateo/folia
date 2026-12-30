"""Keeps the search index complete in the background, without delaying imports or searches."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from backend.db.database import Database
from backend.db.repositories import Repository
from backend.rag.engine import HybridRAGEngine
from backend.rag.local_models import (
    MODELS,
    ModelUnavailable,
    downloader,
    model_dir,
    release_idle_models,
)

logger = logging.getLogger(__name__)

_IDLE_POLL_SECONDS = 5.0
_RETRY_SECONDS = 60.0


class IndexWorker:
    """Rebuilds passages made by older versions, then computes the vectors that are missing."""

    def __init__(self) -> None:
        self.last_error = ""
        self._failed_papers: set[str] = set()

    async def run(self, db: Database) -> None:
        engine = HybridRAGEngine(db, Repository(db))
        while True:
            delay = _IDLE_POLL_SECONDS
            try:
                if await self.step(engine):
                    delay = 0.0
            except asyncio.CancelledError:
                raise
            except ModelUnavailable as exc:
                self.last_error = str(exc)
                # A missing local model is noticed soon after it is installed; services get a rest.
                delay = _IDLE_POLL_SECONDS if self.last_error == "not_installed" else _RETRY_SECONDS
            except Exception as exc:
                logger.exception("Search index update failed")
                self.last_error = str(exc) or type(exc).__name__
                delay = _RETRY_SECONDS
            release_idle_models()
            await asyncio.sleep(delay)

    async def step(self, engine: HybridRAGEngine) -> bool:
        """Does one unit of work; False when the index is complete."""
        for paper_id in engine.outdated_paper_ids():
            if paper_id in self._failed_papers:
                continue
            try:
                await engine.reindex_paper(paper_id)
            except Exception as exc:
                logger.warning("Paper %s could not be reindexed: %s", paper_id, exc)
                self._failed_papers.add(paper_id)
            return True
        worked = await engine.embed_pending(limit=4) > 0
        self.last_error = ""
        return worked


worker = IndexWorker()


def index_status(engine: HybridRAGEngine) -> dict[str, Any]:
    """What the settings page and agents need to know about search quality right now."""
    status = engine.embedder.status(engine.repo.get_all_settings())
    done, total = engine.vector_progress(status.model_key)
    return {
        "provider": status.provider,
        "model_key": status.model_key,
        "ready": status.ready,
        "reason": status.reason,
        "mode": "semantic" if status.ready and done else "fulltext",
        "vectors_done": min(done, total),
        "vectors_total": total,
        "outdated_papers": len(engine.outdated_paper_ids()),
        "last_error": worker.last_error if worker.last_error != status.reason else "",
        "download": downloader.state(),
        "models": [
            {
                "id": m.id,
                "label": m.label,
                "license": m.license,
                "source": m.source,
                "size_bytes": m.size_bytes,
                "installed": model_dir(m.id) is not None,
            }
            for m in MODELS.values()
        ],
    }
