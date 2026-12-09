"""amorag: общая память для ИИ-агентов — локальное векторное хранилище с поиском по смыслу."""
from .store import QdrantStore
from .embedder import OllamaEmbedder

__version__ = "0.10.0"

__all__ = ["QdrantStore", "OllamaEmbedder", "__version__"]
