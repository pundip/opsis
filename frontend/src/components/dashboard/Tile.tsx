// What a visual and a slicer have in common, on the canvas and on a phone.
import { type ReactNode, createContext, useId } from "react";
import { ApiError } from "../../lib/api";
import type { Item, ItemData } from "../../lib/dashboard";
import { overlapText } from "../../lib/semantic";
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

/** A page that is made into a PDF or PNG is ready when it has nothing left that waits. */
export const Loading = () => (
  <TileMessage>
    <span data-waiting>Loading...</span>
  </TileMessage>
);

/** What is said under each tile: in an exported file, who made it and how old its data is. */
export const Captions = createContext<(item: Item) => string | null>(() => null);

export const Caption = ({ children }: { children: string }) => (
  <p data-caption className="px-1 pt-1 text-[10px]/[13px] text-balance text-zinc-500 dark:text-zinc-400">
    {children}
  </p>
);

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

/** In place of a filter's or a slicer's control, where an exported file keeps its choice. */
export function KeptAsItWas({ chosen }: { chosen: string | null }) {
  return (
    <>
      <p className="text-sm break-words">{chosen ?? "All"}</p>
      <p className="mt-0.5 text-xs text-zinc-500">Kept as it was when this file was made.</p>
    </>
  );
}

const BYPASSED = "Row-level security rules exist on this data but do not apply to your role, so you are seeing every row.";

/** A badge that explains itself under a mouse, and to a tap. */
function Explained({ label, tone, children }: { label: string; tone: "bad" | "neutral"; children: string }) {
  const id = useId();
  return (
    <>
      <button type="button" popoverTarget={id} title={children} className="rgl-no-drag flex shrink-0 cursor-help">
        <Badge tone={tone}>{label}</Badge>
      </button>
      <span
        id={id}
        popover="auto"
        role="note"
        className="m-auto max-w-xs rounded-lg border border-zinc-300 bg-white p-4 text-sm font-normal text-zinc-900 shadow-xl dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
      >
        {children}
      </span>
    </>
  );
}

export const RlsBadge = () => (
  <Explained label="RLS bypassed" tone="bad">
    {BYPASSED}
  </Explained>
);

/** Shown where a row counts for more than one of the values that are beside each other. */
export function OverlapBadge({ data }: { data: Pick<ItemData, "columns" | "overlap"> | undefined }) {
  if (!data?.overlap?.length) return null;
  return (
    <Explained label="Parts overlap" tone="neutral">
      {overlapText(data.columns, data.overlap)}
    </Explained>
  );
}
