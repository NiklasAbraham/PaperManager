"""The proxy's model answers one call at a time: calls take turns here, no retries, a patient timeout."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from config import settings
from services import litellm_client as lc


@pytest.fixture
def proxy(monkeypatch):
    for key, value in {"ai_provider": "auto", "fast_model": "", "litellm_endpoint": "https://proxy", "litellm_api_key": "k", "anthropic_api_key": ""}.items():
        monkeypatch.setattr(settings, key, value)
    monkeypatch.setattr(lc, "_turn", threading.BoundedSemaphore(2))


def test_client_waits_and_does_not_retry(proxy):
    client = lc.get_litellm_client()
    assert client.max_retries == 0
    assert client.timeout.read == settings.litellm_timeout >= 120 and client.timeout.connect == 10.0


def _counting(monkeypatch, fail=False):
    lock, now, peak = threading.Lock(), [0], [0]

    def create(**kw):
        with lock:
            now[0] += 1
            peak[0] = max(peak[0], now[0])
        time.sleep(0.02)
        with lock:
            now[0] -= 1
        if fail:
            raise RuntimeError("down")
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(lc, "get_litellm_client", lambda provider=None: client)
    return peak


def test_at_most_two_calls_at_once(proxy, monkeypatch):
    peak = _counting(monkeypatch)
    with ThreadPoolExecutor(8) as pool:
        assert set(pool.map(lambda _: lc.chat_completion([{"role": "user", "content": "x"}]), range(16))) == {"ok"}
    assert peak[0] == 2


def test_a_failed_call_gives_its_turn_back(proxy, monkeypatch):
    _counting(monkeypatch, fail=True)
    for _ in range(5):
        with pytest.raises(RuntimeError):
            lc.chat_completion([{"role": "user", "content": "x"}])
    assert lc._turn.acquire(blocking=False) and lc._turn.acquire(blocking=False)


def test_openai_is_not_limited(proxy, monkeypatch):
    monkeypatch.setattr(settings, "ai_provider", "openai")
    peak = _counting(monkeypatch)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: lc.chat_completion([{"role": "user", "content": "x"}]), range(8)))
    assert peak[0] > 2
