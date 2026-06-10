from __future__ import annotations

import asyncio
from typing import Any

import httpx


class LLMError(Exception):
    pass


# Base delay for exponential backoff between retries. Client errors other
# than 429 are never retried — a 401 will not fix itself.
RETRY_BASE_DELAY_SECONDS = 0.25


def _is_retryable(exc: Exception) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return status == 429 or status >= 500
    return True


class LLMClient:
    """OpenAI-compatible chat completion client.

    Works with OpenAI, Together, Groq, Ollama (via OpenAI shim), and any
    provider that exposes POST /chat/completions.
    """

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://api.openai.com/v1",
        model: str = "gpt-4o-mini",
        timeout: float = 30.0,
        max_retries: int = 2,
    ) -> None:
        if not api_key:
            raise ValueError("api_key is required")
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._timeout = timeout
        self._max_retries = max_retries
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            },
            timeout=timeout,
        )

    @property
    def model(self) -> str:
        return self._model

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.7,
        max_tokens: int = 500,
        response_format: dict[str, str] | None = None,
    ) -> str:
        body: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if response_format is not None:
            body["response_format"] = response_format

        last_exc: Exception | None = None
        for attempt in range(self._max_retries + 1):
            try:
                resp = await self._client.post("/chat/completions", json=body)
                resp.raise_for_status()
                data = resp.json()
                return data["choices"][0]["message"]["content"]
            except (httpx.HTTPError, KeyError, IndexError) as exc:
                last_exc = exc
                if not _is_retryable(exc):
                    break
                if attempt < self._max_retries:
                    await asyncio.sleep(RETRY_BASE_DELAY_SECONDS * (2**attempt))
                    continue
        raise LLMError(f"LLM request failed after {self._max_retries + 1} attempts: {last_exc}")

    async def embeddings(
        self,
        texts: list[str],
        *,
        model: str | None = None,
    ) -> list[list[float]]:
        if not texts:
            return []
        body: dict[str, Any] = {
            "model": model or self._model,
            "input": texts,
        }
        last_exc: Exception | None = None
        for attempt in range(self._max_retries + 1):
            try:
                resp = await self._client.post("/embeddings", json=body)
                resp.raise_for_status()
                data = resp.json()
                return [item["embedding"] for item in data["data"]]
            except (httpx.HTTPError, KeyError, IndexError, TypeError) as exc:
                last_exc = exc
                if not _is_retryable(exc):
                    break
                if attempt < self._max_retries:
                    await asyncio.sleep(RETRY_BASE_DELAY_SECONDS * (2**attempt))
                    continue
        raise LLMError(f"LLM embeddings failed after {self._max_retries + 1} attempts: {last_exc}")

    async def close(self) -> None:
        await self._client.aclose()


class StubLLM(LLMClient):
    """In-memory LLM for tests. Skips parent init so no API key is needed.

    Pass a list of scripted responses; each chat() call consumes the next one.
    If the list is exhausted, returns an empty string.
    """

    def __init__(
        self,
        scripted: list[str] | None = None,
        scripted_embeddings: list[list[list[float]]] | None = None,
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self.embedding_calls: list[dict[str, Any]] = []
        self.scripted: list[str] = list(scripted or [])
        self.scripted_embeddings: list[list[list[float]]] = list(scripted_embeddings or [])
        self._i = 0
        self._e_i = 0

    async def chat(self, messages, **kwargs) -> str:
        self.calls.append({"messages": list(messages), "kwargs": dict(kwargs)})
        if self._i < len(self.scripted):
            r = self.scripted[self._i]
            self._i += 1
            return r
        return ""

    async def embeddings(self, texts, *, model=None) -> list[list[float]]:
        self.embedding_calls.append({"texts": list(texts), "model": model})
        if self._e_i < len(self.scripted_embeddings):
            r = self.scripted_embeddings[self._e_i]
            self._e_i += 1
            return r
        return [[0.0] * 1536 for _ in texts]

    async def close(self) -> None:
        return None
