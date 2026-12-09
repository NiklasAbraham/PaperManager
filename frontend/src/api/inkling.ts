/** The Inkling switch (.specs/025_inkling_model.md): is the own-GPU model offered to wikis and reports. */
import { apiFetch } from "./client";

export interface InklingState {
  enabled: boolean;
  default: boolean;
  /** An admin's stored choice; null when the environment default applies. */
  override: boolean | null;
  configured: boolean;
  model: string;
  reachable: { ok: boolean; ms: number | null; error: string };
  can_switch: boolean;
}

export function getInkling(): Promise<InklingState> {
  return apiFetch("/system/inkling");
}

/** `enabled: null` clears the override and returns to the server's default. */
export function setInkling(enabled: boolean | null): Promise<InklingState> {
  return apiFetch("/system/inkling", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled }),
  });
}
