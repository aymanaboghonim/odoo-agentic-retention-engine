"""Pieces that the operator CLI and the worker share to propose and execute ERP runs (#220)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from engine.execution import ExecutionError


class LazyProvider:
    """Builds the model client only when a call is made, so fallback needs no API key."""

    def __init__(self, factory: Callable[[], Any]) -> None:
        self._factory = factory
        self._client: Any = None

    def _get(self) -> Any:
        if self._client is None:
            self._client = self._factory()
        return self._client

    def count_tokens(self, payload: Mapping[str, object]) -> int:
        return int(self._get().count_tokens(payload))

    def generate(self, payload: Mapping[str, object], output_limit: int) -> Any:
        return self._get().generate(payload, output_limit)


class LazyRetriever:
    """Loads the embedding model only when retrieval runs (never in fallback)."""

    def __init__(self, factory: Callable[[], Any]) -> None:
        self._factory = factory
        self._retriever: Any = None

    def load(self) -> Any:
        if self._retriever is None:
            self._retriever = self._factory()
        return self._retriever

    def search(self, query: str, language: str) -> Any:
        return self.load().search(query, language)


class NoSyntheticDispatch:
    def send(self, *args: object, **kwargs: object) -> str:
        raise ExecutionError("the synthetic dispatcher is not used for ERP runs")
