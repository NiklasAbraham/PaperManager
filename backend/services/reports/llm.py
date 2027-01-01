"""One ``complete()`` over the models a report can be written with.

``fast``        the app's fast provider (LiteLLM, Anthropic Haiku or OpenAI) via
                ``services.litellm_client.chat_completion``
``inkling``     Inkling-2-Mini on the own GPU server, through the LiteLLM proxy whatever the fast
                provider is, never retried on a paid provider; can be switched off (``inkling_enabled``)
``claude``      the user's personal Anthropic key, ``REPORTS_CLAUDE_MODEL``
``claude-work`` the work gateway key, same model

The Anthropic clients read the effective AI config of the request user, so the job thread sets
the report owner as request user before calling.
"""
from __future__ import annotations

import json
import logging
import re

from config import settings

log = logging.getLogger(__name__)

MODELS = ("fast", "inkling", "claude", "claude-work")
INKLING_FLAG = "inkling"
DEFAULT_MODEL = "fast"
_FENCE = re.compile(r"^```[\w-]*\s*|\s*```$")


def claude_label(model_id: str | None = None) -> str:
    """``claude-sonnet-4-6`` -> ``Claude Sonnet 4.6``."""
    name = re.sub(r"-\d{8}$", "", model_id or settings.reports_claude_model)
    name = re.sub(r"^claude-", "", name)
    name = re.sub(r"(\d)-(\d)", r"\1.\2", name)
    return "Claude " + " ".join(w.capitalize() for w in name.split("-"))


def model_label(model: str) -> str:
    """Human label of a model id as used in the UI and the HTML export."""
    if model == "claude":
        return claude_label()
    if model == "claude-work":
        return claude_label() + " (work)"
    if model == "inkling":
        return "Inkling-2-Mini"
    try:
        from services import litellm_client

        return litellm_client.fast_model_label()
    except Exception:  # noqa: BLE001
        return "fast model"


def inkling_enabled() -> bool:
    """The switch: an admin's stored choice, else ``INKLING_ENABLED``."""
    from services import runtime_flags

    return runtime_flags.get(INKLING_FLAG, settings.inkling_enabled)


def inkling_configured() -> bool:
    """Inkling is reached through the LiteLLM proxy, so it needs the proxy's endpoint and key."""
    return bool(settings.litellm_endpoint.strip() and settings.litellm_api_key.strip())


_PROBE_TTL = 30.0
_probe: dict = {"at": 0.0, "value": None}


def inkling_reachable() -> dict:
    """``{"ok", "ms", "error"}``: does the LiteLLM proxy list the Inkling model right now (cached 30 s, 5 s timeout)."""
    import time

    now = time.monotonic()
    if _probe["value"] is not None and now - _probe["at"] < _PROBE_TTL:
        return _probe["value"]
    value = {"ok": False, "ms": None, "error": ""}
    if inkling_configured():
        try:
            from services.litellm_client import get_litellm_client

            t0 = time.monotonic()
            ids = [m.id for m in get_litellm_client("litellm").with_options(timeout=5.0, max_retries=0).models.list().data]
            ok = settings.inkling_model in ids
            value = {"ok": ok, "ms": round((time.monotonic() - t0) * 1000),
                     "error": "" if ok else "the proxy does not list the model"}
        except Exception as exc:  # noqa: BLE001
            value["error"] = type(exc).__name__
    _probe.update(at=now, value=value)
    return value


def available_models(username: str | None = None) -> list[dict]:
    """``[{"id", "label", "available"}]`` for the models (``inkling`` carries ``enabled`` and ``note`` too)."""
    fast = False
    try:
        from services import litellm_client

        fast = litellm_client.fast_provider() is not None
    except Exception:  # noqa: BLE001
        pass
    personal = work = False
    try:
        from services.user_ai_config import get_effective_ai_config

        cfg = get_effective_ai_config(username)
        personal = bool((cfg.get("anthropic_api_key") or "").strip())
        work = bool((cfg.get("anthropic_work_api_key") or "").strip())
    except Exception as exc:  # noqa: BLE001
        log.warning("could not read the AI config: %s", exc)
    on, configured = inkling_enabled(), inkling_configured()
    reach = inkling_reachable() if on and configured else {"ok": False, "error": ""}
    note = "" if configured else "no LiteLLM endpoint"
    if on and configured and not reach["ok"]:
        note = "not reachable" + (f" ({reach['error']})" if reach["error"] else "")
    return [
        {"id": "fast", "label": model_label("fast"), "available": fast},
        {"id": "inkling", "label": model_label("inkling") + " (own GPU)", "available": on and configured and reach["ok"],
         "enabled": on, "note": note},
        {"id": "claude", "label": model_label("claude"), "available": personal},
        {"id": "claude-work", "label": model_label("claude-work"), "available": work},
    ]


def evidence_budget(model: str) -> int:
    """Characters of evidence per section: the setting, else 20,000 on LiteLLM, 60,000 elsewhere."""
    if settings.reports_evidence_chars > 0:
        return settings.reports_evidence_chars
    if model == "inkling":
        return 20_000
    if model == "fast":
        try:
            from services import litellm_client

            if litellm_client.fast_provider() == "litellm":
                return 20_000
        except Exception:  # noqa: BLE001
            return 20_000
    return 60_000


def _anthropic_client(model: str):
    from services import ai

    return ai._work_client() if model == "claude-work" else ai._personal_client()


def _inkling_complete(messages: list[dict], max_tokens: int, json_mode: bool) -> str:
    """One Inkling call, tried again when the server does not answer in time or drops the connection.
    An abandoned attempt stays in line behind the proxy until the server's harness refuses it (after 10 min), so there is no short timeout here."""
    import time

    import openai

    from services import litellm_client

    attempts = max(1, settings.inkling_attempts)
    for n in range(1, attempts + 1):
        try:
            return litellm_client.chat_completion(
                messages, model=settings.inkling_model, provider="litellm", fallback=False, json_mode=json_mode,
                max_tokens=max_tokens, timeout=settings.inkling_timeout, max_retries=0,
            )
        except (openai.APITimeoutError, openai.APIConnectionError, openai.InternalServerError, openai.RateLimitError, openai.BadRequestError) as exc:
            # No answer in time, a dropped connection, the proxy's 500 / 429 (the GPU server restarting), or the 400 "The model is busy" of its queue
            if n == attempts or (isinstance(exc, openai.BadRequestError) and "model is busy" not in str(exc)):
                raise
            wait = min(60.0, settings.inkling_backoff * n)
            log.warning("Inkling did not answer (%s), attempt %d of %d, again in %.0f s", type(exc).__name__, n, attempts, wait)
            time.sleep(wait)
    raise AssertionError("unreachable")


def complete(messages: list[dict], *, model: str, max_tokens: int, json_mode: bool = False) -> str:
    """Run one chat completion and return the text. Raises on provider errors."""
    if model not in MODELS:
        raise ValueError(f"Unknown report model: {model}")
    if model == "inkling":
        from services import litellm_client

        if not inkling_enabled():
            raise RuntimeError("Inkling is switched off")
        return _inkling_complete(messages, max_tokens, json_mode)
    if model == "fast":
        from services import litellm_client

        return litellm_client.chat_completion(
            messages, json_mode=json_mode, max_tokens=max_tokens, timeout=300
        )
    system = "\n\n".join(m["content"] for m in messages if m.get("role") == "system")
    turns = [{"role": m["role"], "content": m["content"]} for m in messages if m.get("role") != "system"]
    if json_mode:
        system = (system + "\n\nReply with one JSON object and nothing else.").strip()
    kwargs = {"system": system} if system else {}
    response = _anthropic_client(model).messages.create(
        model=settings.reports_claude_model, max_tokens=max_tokens, messages=turns, **kwargs
    )
    return "".join(getattr(b, "text", "") for b in response.content).strip()


def parse_json(text: str) -> dict:
    """The outermost ``{...}`` of a model reply (code fences stripped); ValueError if none."""
    cleaned = _FENCE.sub("", (text or "").strip()).strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("No JSON object in the model reply")
    try:
        data = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in the model reply: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("The model reply is not a JSON object")
    return data
