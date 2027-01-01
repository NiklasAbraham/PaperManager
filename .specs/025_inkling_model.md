# Inkling model choice — developer context

User guide: `docs/user-guide/project-wiki.md` ("Choosing the model"). Used by the project wiki (`.specs/024_project_wiki.md`)
and by reports (`.specs/014_reports.md`), which share `services/reports/llm.py`.

## What it is

A fourth model id, `inkling`, next to `fast`, `claude` and `claude-work`: a model on the owner's own GPU server
(Inkling-2-Mini, served behind the LiteLLM proxy as `thinkingmachines/inkling-2-mini`). It is a **named** choice:

- it always goes through the LiteLLM proxy, whatever `AI_PROVIDER` is (`litellm_client.chat_completion(provider="litellm")`);
- it is **never retried** on Anthropic (`fallback=False`): `fast` falls back to Haiku when the proxy fails and `AI_FALLBACK`
  is on, which would silently turn a "run it on my own GPU" job into a paid one;
- no cost in the token ledger (`USAGE_LITELLM_FREE`), `max_retries=0`, timeout `INKLING_TIMEOUT` (default 300 s per attempt: the GPU
  serves one request at a time, so calls queue behind each other and behind other users of the same server);
- an attempt that times out, loses the connection or gets a 500 or 429 from the proxy is repeated, `INKLING_ATTEMPTS` (default 5) times in all, waiting `INKLING_BACKOFF` (20 s, then 40, 60, 60) between them, also on the proxy's HTTP 500 and 429 (the GPU server restarting), because one hung call ended a 6-hour wiki build on 9 Dec 2026; an abandoned attempt stays in line behind the proxy until the server's queue refuses it after 10 minutes with a 400 "The model is busy", which is also repeated;
- every call to the proxy, `fast` included: one at a time from this process (`LITELLM_PARALLEL`), `LITELLM_TIMEOUT` (240 s), no SDK retries (`litellm_client.create_completion`, 31 Dec 2026);
- evidence budget 20,000 characters per section, like `fast` on LiteLLM.

On the author's instance `fast` already ends up on the same model (the proxy's old Gemma id is an alias for it); the
choice exists to name it, to keep the fallback off, and to be switchable.

## The switch

`INKLING_ENABLED` (default **false**: a server without that model offers nothing) is the default; an admin's choice on
the wiki page overrides it at runtime and is stored in the graph as `(:AppFlag {key: "inkling", value, updated_by,
updated_at})` (`services/runtime_flags.py`, 5 s read cache). `PUT {"enabled": null}` clears the override.

`GET /system/inkling` (everybody logged in): `{enabled, default, override, configured, model, reachable: {ok, ms, error},
can_switch}`. `PUT /system/inkling` `{"enabled": bool | null}`: admins (the owner counts), 403 otherwise.
`reachable` asks the proxy's `/v1/models` whether `INKLING_MODEL` is listed (5 s timeout, cached 30 s).

`llm.available_models()` lists `inkling` with `available = enabled and LiteLLM configured and reachable`, plus `enabled`
and `note` (`no LiteLLM endpoint` / `not reachable (…)`). A job that starts while the switch is off fails with
"Inkling is switched off"; the wiki sweeper leaves failed wikis to a manual Update.

## Frontend

`components/wiki/InklingSwitch.tsx` on the wiki page: a dot (green on and reachable, amber on but not reachable, grey
off), "Inkling on · reachable, 120 ms", and for admins a switch button. The model select shows "(switched off)" or "(not
configured)" on the option; the status line shows the model the wiki was started with. Reports pick the model from the
same list.

## Tests

`backend/tests/test_inkling.py` (offered when on, default vs stored choice, unreachable, no endpoint, call arguments, no
fallback, switched off, router permissions), `frontend/src/pages/ProjectWiki.test.tsx` (build with Inkling, switch it off,
no switch for a non-admin).
