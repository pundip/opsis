// What a viewer has chosen (filters, slicers, selections, drill levels and the page) in
// the URL (?s=...), so a view can be bookmarked, reloaded and shared. Base64url JSON
// keeps it compact. Links from before slicers and pages still open.
import { startTransition, useCallback, useEffect, useMemo, useOptimistic, useRef } from "react";
import { useSearchParams } from "react-router-dom";
import { EMPTY_STATE, type SetViewState, type ViewState } from "./dashboard";

const PARAM = "s";

function toBase64Url(text: string): string {
  const bytes = new TextEncoder().encode(text);
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function fromBase64Url(value: string): string {
  const base64 = value.replace(/-/g, "+").replace(/_/g, "/");
  const binary = atob(base64 + "=".repeat((4 - (base64.length % 4)) % 4));
  return new TextDecoder().decode(Uint8Array.from(binary, (c) => c.charCodeAt(0)));
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** Empty when there is nothing to keep. */
export function encodeViewState(state: ViewState): string | null {
  const kept = Object.entries(state).filter(([, part]) => (typeof part === "string" ? part : Object.keys(part ?? {}).length > 0));
  return kept.length === 0 ? null : toBase64Url(JSON.stringify(Object.fromEntries(kept)));
}

/** Anything malformed is ignored rather than breaking the page. */
export function decodeViewState(value: string | null): ViewState {
  if (!value) return EMPTY_STATE;
  try {
    const parsed: unknown = JSON.parse(fromBase64Url(value));
    if (!isRecord(parsed)) return EMPTY_STATE;
    return {
      filters: isRecord(parsed.filters) ? parsed.filters : {},
      slicers: isRecord(parsed.slicers) ? parsed.slicers : {},
      cross: Array.isArray(parsed.cross) ? (parsed.cross.filter(isRecord) as unknown as ViewState["cross"]) : [],
      grains: isRecord(parsed.grains) ? (parsed.grains as ViewState["grains"]) : {},
      ...(typeof parsed.page === "string" ? { page: parsed.page } : {}),
    };
  } catch {
    return EMPTY_STATE;
  }
}

/** The router updates the URL in a transition, which can wait for a busy page. What was
 * chosen shows at once, and the next choice builds on it. */
export function useUrlViewState(): [ViewState, SetViewState] {
  const [params, setParams] = useSearchParams();
  const encoded = params.get(PARAM);
  const inUrl = useMemo(() => decodeViewState(encoded), [encoded]);
  const [state, showAtOnce] = useOptimistic(inUrl);
  const latest = useRef(state);
  useEffect(() => {
    latest.current = state;
  }, [state]);
  const setState = useCallback<SetViewState>(
    (update) => {
      const next = typeof update === "function" ? update(latest.current) : update;
      latest.current = next;
      startTransition(() => {
        showAtOnce(next);
        setParams(
          (current) => {
            const updated = new URLSearchParams(current);
            const value = encodeViewState(next);
            if (value) updated.set(PARAM, value);
            else updated.delete(PARAM);
            return updated;
          },
          { replace: true },
        );
      });
    },
    [setParams, showAtOnce],
  );
  return [state, setState];
}
