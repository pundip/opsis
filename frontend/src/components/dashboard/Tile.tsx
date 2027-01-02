// What a visual and a slicer have in common, on the canvas and on a phone.
import { type ReactNode, useId } from "react";
import { ApiError } from "../../lib/api";
import { Badge } from "../ui";

export function TileMessage({ children, tone = "muted" }: { children: ReactNode; tone?: "muted" | "error" }) {
  return (
    <div
      role={tone === "error" ? "alert" : undefined}
      className={`grid h-full place-items-center p-2 text-center text-xs ${tone === "error" ? "text-red-700 dark:text-red-400" : "text-zinc-500"}`}
    >
      <div>{children}</div>
    </div>
  );
}

export function TileError({ error }: { error: Error }) {
  const details = error instanceof ApiError ? error.details : [];
  return (
    <TileMessage tone="error">
      {error.message}
      {details.map((d) => (
        <span key={d.message} className="mt-1 block">
          {d.message}
        </span>
      ))}
    </TileMessage>
  );
}

const BYPASSED = "Row-level security rules exist on this data but do not apply to your role, so you are seeing every row.";

/** It explains itself under a mouse, and to a tap. */
export function RlsBadge() {
  const id = useId();
  return (
    <>
      <button type="button" popoverTarget={id} title={BYPASSED} className="rgl-no-drag flex shrink-0 cursor-help">
        <Badge tone="bad">RLS bypassed</Badge>
      </button>
      <span
        id={id}
        popover="auto"
        role="note"
        className="m-auto max-w-xs rounded-lg border border-zinc-300 bg-white p-4 text-sm font-normal text-zinc-900 shadow-xl dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
      >
        {BYPASSED}
      </span>
    </>
  );
}
