import asyncio
import json
import os

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

import httpx
import pytest

from pedro.app.agent.llm import LLMClient, LLMError, StubLLM


def test_llm_client_requires_api_key() -> None:
    with pytest.raises(ValueError):
        LLMClient(api_key="")


def test_stub_llm_returns_scripted_in_order() -> None:
    async def run() -> None:
        stub = StubLLM(scripted=["a", "b", "c"])
        r1 = await stub.chat([{"role": "user", "content": "x"}])
        r2 = await stub.chat([{"role": "user", "content": "y"}])
        r3 = await stub.chat([{"role": "user", "content": "z"}])
        r4 = await stub.chat([{"role": "user", "content": "q"}])
        assert r1 == "a"
        assert r2 == "b"
        assert r3 == "c"
        assert r4 == ""
        assert len(stub.calls) == 4

    asyncio.run(run())


def test_stub_llm_records_messages_and_kwargs() -> None:
    async def run() -> None:
        stub = StubLLM(scripted=["ok"])
        await stub.chat(
            [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}],
            temperature=0.2,
            max_tokens=100,
            response_format={"type": "json_object"},
        )
        assert len(stub.calls) == 1
        call = stub.calls[0]
        assert call["kwargs"]["temperature"] == 0.2
        assert call["kwargs"]["max_tokens"] == 100
        assert call["kwargs"]["response_format"] == {"type": "json_object"}
        assert call["messages"][0]["role"] == "system"
        assert call["messages"][1]["content"] == "u"

    asyncio.run(run())


def test_llm_client_sends_correct_request() -> None:
    async def run() -> None:
        captured: dict = {}

        async def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["method"] = request.method
            captured["body"] = json.loads(request.content)
            captured["headers"] = dict(request.headers)
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"role": "assistant", "content": "hello back"}}
                    ]
                },
            )

        transport = httpx.MockTransport(handler)
        client = httpx.AsyncClient(
            base_url="https://api.example.com/v1",
            headers={"Authorization": "Bearer test"},
            transport=transport,
        )

        from pedro.app.agent.llm import LLMClient

        real = LLMClient.__new__(LLMClient)
        real._api_key = "test"
        real._base_url = "https://api.example.com/v1"
        real._model = "test-model"
        real._timeout = 5.0
        real._max_retries = 0
        real._client = client

        result = await real.chat(
            [{"role": "user", "content": "hi"}],
            temperature=0.5,
            max_tokens=50,
        )

        assert result == "hello back"
        assert captured["method"] == "POST"
        assert captured["url"].endswith("/chat/completions")
        assert captured["body"]["model"] == "test-model"
        assert captured["body"]["messages"] == [{"role": "user", "content": "hi"}]
        assert captured["body"]["temperature"] == 0.5
        assert captured["body"]["max_tokens"] == 50
        assert captured["headers"]["authorization"] == "Bearer test"

        await client.aclose()

    asyncio.run(run())


def test_llm_client_retries_on_http_error_then_succeeds() -> None:
    async def run() -> None:
        attempts = {"n": 0}

        async def handler(request: httpx.Request) -> httpx.Response:
            attempts["n"] += 1
            if attempts["n"] < 2:
                return httpx.Response(500, text="boom")
            return httpx.Response(
                200,
                json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]},
            )

        transport = httpx.MockTransport(handler)
        client = httpx.AsyncClient(
            base_url="https://api.example.com/v1",
            headers={"Authorization": "Bearer test"},
            transport=transport,
        )

        real = LLMClient.__new__(LLMClient)
        real._api_key = "test"
        real._base_url = "https://api.example.com/v1"
        real._model = "m"
        real._timeout = 5.0
        real._max_retries = 2
        real._client = client

        result = await real.chat([{"role": "user", "content": "x"}])
        assert result == "ok"
        assert attempts["n"] == 2

        await client.aclose()

    asyncio.run(run())


def test_llm_client_raises_after_max_retries() -> None:
    async def run() -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, text="nope")

        transport = httpx.MockTransport(handler)
        client = httpx.AsyncClient(
            base_url="https://api.example.com/v1",
            headers={"Authorization": "Bearer test"},
            transport=transport,
        )

        real = LLMClient.__new__(LLMClient)
        real._api_key = "test"
        real._base_url = "https://api.example.com/v1"
        real._model = "m"
        real._timeout = 5.0
        real._max_retries = 1
        real._client = client

        with pytest.raises(LLMError):
            await real.chat([{"role": "user", "content": "x"}])

        await client.aclose()

    asyncio.run(run())
