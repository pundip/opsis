// What a visual and a slicer have in common on the canvas.
import type { ReactNode } from "react";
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

export function RlsBadge() {
  return (
    <span title="Row-level security rules exist on this data but do not apply to your role, so you are seeing every row.">
      <Badge tone="bad">RLS bypassed</Badge>
    </span>
  );
}
