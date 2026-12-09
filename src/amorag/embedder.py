"""Embedder-клиент: Ollama + nomic-embed-text."""
import os
import threading
from typing import List

# Модульный импорт: параллельные вызовы не должны одновременно стартовать импорт ollama
# (тот же класс гонки, что и в store.py).
import ollama

from .netutil import client_kwargs


class OllamaEmbedder:
    """Лёгкая обвятка над Ollama embed API."""

    def __init__(self, model: str = "nomic-embed-text", base_url: str = "", dim: int = 768):
        self.model = model
        # в контейнере Ollama доступна по имени сервиса — URL задаётся через env
        self.base_url = (base_url or os.environ.get("OLLAMA_URL") or "http://127.0.0.1:11434").rstrip("/")
        self.dim = dim
        self._client = None
        self._client_lock = threading.Lock()

    def _get_client(self):
        if self._client is None:
            with self._client_lock:
                if self._client is None:
                    self._client = ollama.Client(
                        host=self.base_url, **client_kwargs(self.base_url)
                    )
        return self._client

    def embed(self, text: str) -> List[float]:
        r = self._get_client().embed(model=self.model, input=text)
        embeddings = r.get("embeddings") or []
        if not embeddings:
            raise ValueError(f"Ollama embed() returned no embeddings for model {self.model!r}")
        return list(embeddings[0])

    def embed_batch(self, texts: List[str]) -> List[List[float]]:
        if not texts:
            return []
        r = self._get_client().embed(model=self.model, input=texts)
        embeddings = r.get("embeddings") or []
        if len(embeddings) != len(texts):
            raise ValueError(f"Ollama embed() returned {len(embeddings)} embeddings for {len(texts)} texts")
        return [list(e) for e in embeddings]
