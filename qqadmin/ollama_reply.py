"""Compatibility exports for callers of the former Ollama-only client."""

from ..ai_providers import AIModelError as OllamaReplyError
from ..ai_providers import normalize_api_url
from .ai_model_client import AIModelClient as OllamaReplyClient


def normalize_ollama_url(value: object) -> str:
    return normalize_api_url(value, "ollama")


__all__ = ["OllamaReplyClient", "OllamaReplyError", "normalize_ollama_url"]
