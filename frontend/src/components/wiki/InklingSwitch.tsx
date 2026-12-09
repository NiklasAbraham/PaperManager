import { useEffect, useState } from "react";
import { getInkling, setInkling } from "../../api/inkling";
import type { InklingState } from "../../api/inkling";
import { btnSecondary } from "../insights/ui";

/** Shows whether Inkling-2-Mini (the model on the own GPU) is on and reachable; admins can switch it. */
export default function InklingSwitch({ onChange }: { onChange?: () => void }) {
  const [state, setState] = useState<InklingState | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    getInkling().then(setState).catch(() => undefined);
  }, []);

  if (!state) return null;

  const flip = async () => {
    setBusy(true);
    try {
      setState(await setInkling(!state.enabled));
      onChange?.();
    } catch {
      /* a refused switch (not an admin) leaves the state as it was */
    } finally {
      setBusy(false);
    }
  };

  const reach = !state.configured
    ? "no LiteLLM endpoint"
    : state.reachable.ok
      ? `reachable${state.reachable.ms != null ? `, ${state.reachable.ms} ms` : ""}`
      : `not reachable${state.reachable.error ? ` (${state.reachable.error})` : ""}`;

  return (
    <span className="inline-flex items-center gap-2 text-xs text-ink-3" aria-label="Inkling status">
      <span
        aria-hidden="true"
        className={`inline-block h-2 w-2 rounded-full ${state.enabled && state.reachable.ok ? "bg-ok" : state.enabled ? "bg-warn" : "bg-line"}`}
      />
      <span>Inkling {state.enabled ? "on" : "off"} · {reach}</span>
      {state.can_switch ? (
        <button
          type="button"
          role="switch"
          aria-checked={state.enabled}
          aria-label="Inkling"
          disabled={busy}
          onClick={() => void flip()}
          className={`${btnSecondary} px-2 py-0.5 text-xs`}
          title={`${state.model} on the own GPU server. ${state.override === null ? "Using the server default." : "Set by an admin."}`}
        >
          {state.enabled ? "Turn off" : "Turn on"}
        </button>
      ) : null}
    </span>
  );
}
