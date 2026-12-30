"""Local embedding models: where the files live, how they are fetched, and how they run."""

from __future__ import annotations

import hashlib
import logging
import os
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from backend.config import settings

logger = logging.getLogger(__name__)

IDLE_UNLOAD_SECONDS = 600.0


@dataclass(frozen=True)
class ModelFile:
    name: str
    url: str
    sha256: str
    size: int


@dataclass(frozen=True)
class LocalModel:
    id: str
    label: str
    license: str
    source: str
    dim: int
    max_tokens: int
    files: tuple[ModelFile, ...]
    graph: str
    output: str
    pooling: str  # "none" when the graph already returns one vector per text, else "mean"
    query_prefix: str = ""
    document_prefix: str = ""
    #: Multimodal graphs declare image/audio inputs; text-only calls feed them empty arrays.
    empty_inputs: dict[str, int] = field(default_factory=dict)

    @property
    def size_bytes(self) -> int:
        return sum(f.size for f in self.files)


_GEMMA = (
    "https://huggingface.co/onnx-community/embeddinggemma-2-ONNX/resolve/"
    "daa72c51243991dfcaf9f9137d2c573d8f7790c0"
)
_BEKKO = (
    "https://huggingface.co/hotchpotch/bekko-embedding-v1-a8m/resolve/"
    "c721113d59a1d91b447450324f51c4b3332c924a"
)

#: Revisions and checksums are pinned: a changed upstream file is refused, never loaded.
MODELS: dict[str, LocalModel] = {
    "embeddinggemma-2": LocalModel(
        id="embeddinggemma-2",
        label="EmbeddingGemma 2 (4-bit)",
        license="Apache-2.0",
        source="https://huggingface.co/google/embeddinggemma-2",
        dim=768,
        max_tokens=1024,
        graph="model_q4.onnx",
        output="sentence_embedding",
        pooling="none",
        query_prefix="task: search result | query: ",
        document_prefix="title: none | text: ",
        empty_inputs={"image_features": 512, "video_features": 512, "audio_features": 512},
        files=(
            ModelFile(
                "model_q4.onnx",
                f"{_GEMMA}/onnx/model_q4.onnx",
                "f9eeba97acddf139b8ee2ddf04bc30dceafa88de93fadf74d7644e0d61a477a9",
                490742,
            ),
            ModelFile(
                "model_q4.onnx_data",
                f"{_GEMMA}/onnx/model_q4.onnx_data",
                "c3975f2d1ab7a1878ae31a7d7a9b7804a827aff3800b60dfceafce21cac3df49",
                174028800,
            ),
            ModelFile(
                "tokenizer.json",
                f"{_GEMMA}/tokenizer.json",
                "4d777ef5bdc1aa36227abdfb77c3e49e7b9c892d16e1b6bda41c393504828be4",
                32170510,
            ),
        ),
    ),
    "bekko-a8m": LocalModel(
        id="bekko-a8m",
        label="Bekko a8m",
        license="MIT",
        source="https://huggingface.co/hotchpotch/bekko-embedding-v1-a8m",
        dim=384,
        max_tokens=1024,
        graph="model.onnx",
        output="last_hidden_state",
        pooling="mean",
        files=(
            ModelFile(
                "model.onnx",
                f"{_BEKKO}/onnx/model.onnx",
                "96d8cc6199e96357b21b2fb12f6d7ffd2d4abc7b182fe94b5468fbd6dc819af7",
                130099079,
            ),
            ModelFile(
                "tokenizer.json",
                f"{_BEKKO}/tokenizer.json",
                "8bd47075711f75a143d1b78e01a41cc65c1c591b00d3cfeffc23db07adce1392",
                34363442,
            ),
        ),
    ),
}
DEFAULT_MODEL = "embeddinggemma-2"


class ModelUnavailable(RuntimeError):
    """The model files are missing, damaged, or cannot be loaded on this computer."""


def _model_roots() -> list[Path]:
    roots: list[Path] = []
    if os.environ.get("FOLIA_MODEL_DIR"):
        roots.append(Path(os.environ["FOLIA_MODEL_DIR"]))
    if getattr(sys, "frozen", False):  # shipped next to the packaged sidecar
        roots.append(Path(sys.executable).resolve().parent / "models")
    roots.append(settings.data_dir / "models")
    return roots


def model_dir(model_id: str) -> Path | None:
    """The first folder holding a complete copy of the model (checked by file size)."""
    spec = MODELS.get(model_id)
    if spec is None:
        return None
    for root in _model_roots():
        folder = root / spec.id
        try:
            if all((folder / f.name).stat().st_size == f.size for f in spec.files):
                return folder
        except OSError:
            continue
    return None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


class ModelDownloader:
    """One download at a time, with progress the UI can poll."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.model_id = ""
        self.done_bytes = 0
        self.total_bytes = 0
        self.running = False
        self.error = ""

    def state(self) -> dict[str, Any]:
        return {
            "model": self.model_id,
            "running": self.running,
            "done_bytes": self.done_bytes,
            "total_bytes": self.total_bytes,
            "error": self.error,
        }

    def download(
        self, model_id: str, on_done: Callable[[], None] | None = None, root: Path | None = None
    ) -> None:
        spec = MODELS[model_id]
        with self._lock:
            if self.running:
                return
            self.running, self.error, self.model_id = True, "", model_id
            self.done_bytes, self.total_bytes = 0, spec.size_bytes
        folder = (root or settings.data_dir / "models") / spec.id
        try:
            folder.mkdir(parents=True, exist_ok=True)
            with httpx.Client(follow_redirects=True, timeout=60.0) as client:
                for item in spec.files:
                    self._fetch(client, item, folder / item.name)
            if on_done:
                on_done()
        except Exception as exc:
            logger.warning("Model download failed for %s: %s", model_id, exc)
            self.error = str(exc) or type(exc).__name__
        finally:
            self.running = False

    def _fetch(self, client: httpx.Client, item: ModelFile, target: Path) -> None:
        if target.is_file() and target.stat().st_size == item.size and _sha256(target) == item.sha256:
            self.done_bytes += item.size
            return
        partial = target.with_name(target.name + ".part")
        digest = hashlib.sha256()
        with client.stream("GET", item.url) as resp:
            resp.raise_for_status()
            with partial.open("wb") as fh:
                for block in resp.iter_bytes(1 << 20):
                    fh.write(block)
                    digest.update(block)
                    self.done_bytes += len(block)
        if digest.hexdigest() != item.sha256:
            partial.unlink(missing_ok=True)
            raise ModelUnavailable(f"{item.name} did not match its expected checksum.")
        partial.replace(target)


downloader = ModelDownloader()


class LocalEmbedder:
    """Runs one ONNX embedding model on the CPU; loaded on first use, released when idle."""

    def __init__(self, spec: LocalModel, folder: Path) -> None:
        self.spec = spec
        self.folder = folder
        self._lock = threading.Lock()
        self._session: Any = None
        self._tokenizer: Any = None
        self._last_used = 0.0

    def _load(self) -> None:
        if self._session is not None:
            return
        try:
            import onnxruntime as ort
            from tokenizers import Tokenizer

            options = ort.SessionOptions()
            # Leave room for the interface: half the logical cores, never more than eight.
            options.intra_op_num_threads = max(1, min(8, (os.cpu_count() or 2) // 2))
            options.log_severity_level = 3
            providers = os.environ.get("FOLIA_ONNX_PROVIDERS", "CPUExecutionProvider").split(",")
            session = ort.InferenceSession(
                str(self.folder / self.spec.graph), options, providers=providers
            )
            tokenizer = Tokenizer.from_file(str(self.folder / "tokenizer.json"))
        except Exception as exc:
            raise ModelUnavailable(f"{self.spec.label} could not be loaded: {exc}") from exc
        self._session, self._tokenizer = session, tokenizer

    def release_if_idle(self) -> None:
        with self._lock:
            if self._session is not None and time.monotonic() - self._last_used > IDLE_UNLOAD_SECONDS:
                self._session = self._tokenizer = None

    def embed(self, texts: list[str], *, query: bool = False) -> np.ndarray:
        """Unit-length vectors, one row per text."""
        prefix = self.spec.query_prefix if query else self.spec.document_prefix
        with self._lock:
            self._load()
            rows = [self._embed_one(prefix + text) for text in texts]
            self._last_used = time.monotonic()
        return np.stack(rows) if rows else np.zeros((0, self.spec.dim), dtype=np.float32)

    def _embed_one(self, text: str) -> np.ndarray:
        # One text per call: on CPU, padding a batch costs more than batching saves.
        tokens = self._tokenizer.encode(text).ids
        if len(tokens) > self.spec.max_tokens:  # keep the closing token the model expects
            tokens = [*tokens[: self.spec.max_tokens - 1], tokens[-1]]
        ids = np.asarray([tokens], dtype=np.int64)
        feeds: dict[str, np.ndarray] = {"input_ids": ids, "attention_mask": np.ones_like(ids)}
        for name, width in self.spec.empty_inputs.items():
            feeds[name] = np.zeros((0, width), dtype=np.float32)
        out = self._session.run([self.spec.output], feeds)[0]
        vec = out[0] if self.spec.pooling == "none" else out[0].mean(axis=0)
        vec = vec.astype(np.float32)
        norm = float(np.linalg.norm(vec))
        return vec / norm if norm > 1e-8 else vec


_embedders: dict[str, LocalEmbedder] = {}
_embedders_lock = threading.Lock()


def get_embedder(model_id: str) -> LocalEmbedder:
    folder = model_dir(model_id)
    if folder is None:
        raise ModelUnavailable(f"The search model '{model_id}' is not installed.")
    with _embedders_lock:
        current = _embedders.get(model_id)
        if current is None or current.folder != folder:
            current = _embedders[model_id] = LocalEmbedder(MODELS[model_id], folder)
        return current


def release_idle_models() -> None:
    for embedder in list(_embedders.values()):
        embedder.release_if_idle()
