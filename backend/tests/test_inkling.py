"""The Inkling model choice: offered when switched on, never retried on a paid provider, switchable by an admin."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from config import settings
from routers import inkling as router_mod
from services import litellm_client, runtime_flags
from services.auth import get_current_user
from services.reports import llm

@pytest.fixture
def flags(monkeypatch):
    """An in-memory flag store, the LiteLLM endpoint configured, and 'root' as the only admin."""
    state: dict[str, bool | None] = {}
    monkeypatch.setattr(runtime_flags, "stored", lambda key: state.get(key))
    monkeypatch.setattr(runtime_flags, "set_flag", lambda key, value, user: state.__setitem__(key, value))
    monkeypatch.setattr(settings, "litellm_endpoint", "https://proxy.example.invalid")
    monkeypatch.setattr(settings, "litellm_api_key", "k")
    monkeypatch.setattr(settings, "inkling_enabled", True)
    monkeypatch.setattr(router_mod, "is_admin", lambda user: user == "root")
    monkeypatch.setattr(llm, "inkling_reachable", lambda: {"ok": True, "ms": 90, "error": ""})
    return state


def models() -> dict:
    return {m["id"]: m for m in llm.available_models("alice")}


def test_inkling_is_offered_next_to_fast_when_on(flags):
    m = models()["inkling"]
    assert m["available"] is True and m["enabled"] is True and "own GPU" in m["label"]
    assert [x["id"] for x in llm.available_models("alice")][:2] == ["fast", "inkling"]


def test_the_environment_default_and_the_stored_choice(flags, monkeypatch):
    monkeypatch.setattr(settings, "inkling_enabled", False)
    assert models()["inkling"]["available"] is False and models()["inkling"]["enabled"] is False
    flags["inkling"] = True                       # an admin's choice beats the default
    assert models()["inkling"]["available"] is True
    flags["inkling"] = None                       # cleared: the default again
    assert models()["inkling"]["available"] is False


def test_an_unreachable_model_is_greyed_out_with_the_reason(flags, monkeypatch):
    monkeypatch.setattr(llm, "inkling_reachable", lambda: {"ok": False, "ms": None, "error": "ConnectError"})
    m = models()["inkling"]
    assert m["available"] is False and m["enabled"] is True and "ConnectError" in m["note"]


def test_without_a_litellm_endpoint_it_is_not_available(flags, monkeypatch):
    monkeypatch.setattr(settings, "litellm_endpoint", "")
    m = models()["inkling"]
    assert m["available"] is False and m["enabled"] is True and "LiteLLM" in m["note"]


def test_complete_calls_litellm_by_model_id_without_fallback(flags, monkeypatch):
    seen = {}

    def fake(messages, model=None, **kw):
        seen.update(model=model, **kw)
        return "text"

    monkeypatch.setattr(litellm_client, "chat_completion", fake)
    assert llm.complete([{"role": "user", "content": "hi"}], model="inkling", max_tokens=100, json_mode=True) == "text"
    assert seen["model"] == settings.inkling_model and seen["provider"] == "litellm"
    assert seen["fallback"] is False and seen["json_mode"] is True and seen["timeout"] == settings.inkling_timeout


def test_a_call_that_times_out_is_tried_again_then_gives_up(flags, monkeypatch):
    import httpx
    import openai

    monkeypatch.setattr(settings, "inkling_attempts", 3)
    monkeypatch.setattr(settings, "inkling_backoff", 0.0)
    calls = []

    def flaky(messages, model=None, **kw):
        calls.append(kw["timeout"])
        if len(calls) < 3:
            raise openai.APITimeoutError(request=httpx.Request("POST", "https://proxy.example.invalid"))
        return "third time"

    monkeypatch.setattr(litellm_client, "chat_completion", flaky)
    assert llm.complete([{"role": "user", "content": "hi"}], model="inkling", max_tokens=10) == "third time"
    assert calls == [settings.inkling_timeout] * 3

    def dead(messages, model=None, **kw):
        raise openai.APIConnectionError(request=httpx.Request("POST", "https://proxy.example.invalid"))

    monkeypatch.setattr(litellm_client, "chat_completion", dead)
    with pytest.raises(openai.APIConnectionError):
        llm.complete([{"role": "user", "content": "hi"}], model="inkling", max_tokens=10)


def test_a_proxy_500_while_the_gpu_server_restarts_is_waited_out(flags, monkeypatch):
    import httpx
    import openai

    monkeypatch.setattr(settings, "inkling_backoff", 0.0)
    calls = []

    def restarting(messages, model=None, **kw):
        calls.append(1)
        if len(calls) < 3:
            resp = httpx.Response(500, request=httpx.Request("POST", "https://proxy.example.invalid"))
            raise openai.InternalServerError("Cannot connect to host", response=resp, body=None)
        return "back"

    monkeypatch.setattr(litellm_client, "chat_completion", restarting)
    assert llm.complete([{"role": "user", "content": "hi"}], model="inkling", max_tokens=10) == "back"
    assert len(calls) == 3


def test_other_errors_are_not_retried(flags, monkeypatch):
    calls = []

    def bad(messages, model=None, **kw):
        calls.append(1)
        raise ValueError("bad request")

    monkeypatch.setattr(litellm_client, "chat_completion", bad)
    with pytest.raises(ValueError):
        llm.complete([{"role": "user", "content": "hi"}], model="inkling", max_tokens=10)
    assert len(calls) == 1


def test_complete_refuses_when_switched_off(flags, monkeypatch):
    flags["inkling"] = False
    with pytest.raises(RuntimeError, match="switched off"):
        llm.complete([{"role": "user", "content": "hi"}], model="inkling", max_tokens=10)


def test_a_failed_litellm_call_is_retried_on_anthropic_only_when_allowed(monkeypatch):
    monkeypatch.setattr(settings, "litellm_endpoint", "https://proxy.example.invalid")
    monkeypatch.setattr(settings, "litellm_api_key", "k")
    monkeypatch.setattr(settings, "anthropic_api_key", "a")
    monkeypatch.setattr(settings, "ai_fallback", True)

    class Boom:
        class chat:
            class completions:
                @staticmethod
                def create(**kw):
                    raise TimeoutError("busy")

    monkeypatch.setattr(litellm_client, "get_litellm_client", lambda provider=None: Boom)
    monkeypatch.setattr(litellm_client, "_anthropic_completion", lambda *a, **k: "paid answer")
    assert litellm_client.chat_completion([{"role": "user", "content": "x"}], provider="litellm") == "paid answer"
    with pytest.raises(TimeoutError):
        litellm_client.chat_completion([{"role": "user", "content": "x"}], provider="litellm", fallback=False)


def client(user: str) -> AsyncClient:
    app = FastAPI()
    app.include_router(router_mod.router)
    app.dependency_overrides[get_current_user] = lambda: user
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
async def test_state_is_visible_to_everybody_but_only_an_admin_can_switch(flags):
    async with client("alice") as c:
        r = (await c.get("/system/inkling")).json()
        assert r["enabled"] is True and r["can_switch"] is False and r["reachable"]["ok"] is True
        assert (await c.put("/system/inkling", json={"enabled": False})).status_code == 403
    async with client("root") as c:
        r = (await c.put("/system/inkling", json={"enabled": False})).json()
        assert r["enabled"] is False and r["override"] is False and r["can_switch"] is True
        assert models()["inkling"]["available"] is False
        r = (await c.put("/system/inkling", json={"enabled": None})).json()
        assert r["enabled"] is True and r["override"] is None


@pytest.mark.parametrize("message, tries", [("The model is busy: more than 40 calls are waiting.", 3), ("'messages' is required", 1)])
def test_a_busy_refusal_is_tried_again_other_bad_requests_are_not(monkeypatch, message, tries):
    import httpx
    import openai

    calls = []

    def refuse(*a, **kw):
        calls.append(1)
        response = httpx.Response(400, request=httpx.Request("POST", "https://proxy"))
        raise openai.BadRequestError(message, response=response, body=None)

    monkeypatch.setattr("services.litellm_client.chat_completion", refuse)
    monkeypatch.setattr(settings, "inkling_attempts", 3)
    monkeypatch.setattr("time.sleep", lambda s: None)
    with pytest.raises(openai.BadRequestError):
        llm._inkling_complete([{"role": "user", "content": "x"}], 10, False)
    assert len(calls) == tries
