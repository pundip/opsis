// "Export": the open dashboard as a file (ADR-044). It says first what whoever gets the file
// can see, how large it would be, and what would make it smaller.
import { type ReactNode, useId, useState } from "react";
import type { AppConfig } from "../../lib/config";
import type { DashboardDetail, Spec, ViewState } from "../../lib/dashboard";
import { type Estimate, type Format, type Keep, type Part, partsOf, sizeText, useEstimate, useExport } from "../../lib/exports";
import { formatNumber } from "../../lib/format";
import { fieldName } from "../../lib/slicers";
import { useCatalog } from "../../visuals/catalog";
import { Button, Card, ErrorNote } from "../ui";
import { itemName } from "./itemName";
import { useRested } from "./slicer/shared";

const FORMATS: [Format, string, string][] = [
  ["html", "Interactive file (HTML)", "Opens in any browser, without Opsis or a network. Its slicers, filters and cross-filtering work."],
  ["pdf", "PDF", "Every page of the dashboard, as it looks now."],
  ["png", "Picture (PNG)", "This page, as it looks now."],
];
/** From here on, in bytes, a file is slow to open on a phone and hard to email. */
const LARGE = 10_000_000;
const NOTHING: Keep = { filters: [], slicers: [], items: [] };
/** Something to choose, with its text beside it, and room for a finger all round. */
const LINE = "flex items-start gap-2 py-1 text-sm touch:gap-3 touch:py-3";
const BUTTON = "mt-1 shrink-0 touch:mt-0 touch:size-5";

interface Props {
  dashboardId: string;
  spec: Spec;
  source: "draft" | "published";
  state: ViewState;
  page?: string;
  offered: DashboardDetail["export"];
  calendar: AppConfig["calendar"];
}

export function ExportPanel({ dashboardId, spec, source, state, page, offered, calendar }: Props) {
  const name = useId();
  const catalog = useCatalog();
  const formats = FORMATS.filter(([format]) => (format === "html" ? offered.interactive : offered.static));
  const [format, setFormat] = useState<Format>(formats[0]![0]);
  const [phone, setPhone] = useState(false);
  const [keep, setKeep] = useState<Keep>(NOTHING);
  const interactive = format === "html";
  const wanted = JSON.stringify({ source, state, keep });
  const asked = useRested(wanted, 400);
  const estimate = useEstimate(dashboardId, asked, interactive);
  const measuring = wanted !== asked || estimate.isFetching;
  const made = useExport(dashboardId);
  const ready = !interactive || (!measuring && estimate.isSuccess && !estimate.data.over);

  return (
    <Card className="mb-4 p-4">
      <h2 className="mb-1 font-medium">Export</h2>
      <p className="mb-3 text-sm text-zinc-600 dark:text-zinc-400">
        A file with this dashboard as you see it now. Whoever has the file can read all of the data in it, and Opsis can no longer
        control who that is.
      </p>
      <fieldset className="mb-3">
        <legend className="mb-1 text-sm font-medium">Save it as</legend>
        {formats.map(([value, label, about]) => (
          <label key={value} className={LINE}>
            <input
              type="radio"
              name={name}
              className={BUTTON}
              checked={format === value}
              onChange={() => {
                setFormat(value);
                made.reset();
              }}
            />
            <span>
              {label}
              <span className="block text-xs text-zinc-600 dark:text-zinc-400">{about}</span>
            </span>
          </label>
        ))}
      </fieldset>
      {interactive ? (
        <div className="mb-3 space-y-2 text-sm">
          <div role="status" aria-busy={measuring}>
            {measuring && !estimate.data ? "Working out the size..." : estimate.data && <Size estimate={estimate.data} measuring={measuring} />}
          </div>
          <ErrorNote error={measuring ? null : estimate.error} />
          {estimate.data && !estimate.isError && (
            <>
              <Notes estimate={estimate.data} spec={spec} />
              <Smaller
                open={estimate.data.over}
                parts={partsOf(estimate.data, spec, state, calendar, (item) => itemName(item, catalog))}
                keep={keep}
                onKeep={setKeep}
              />
            </>
          )}
        </div>
      ) : (
        <label className="mb-3 flex items-center gap-2 text-sm touch:min-h-11">
          <input type="checkbox" className="touch:size-5" checked={phone} onChange={(event) => setPhone(event.target.checked)} />
          As a phone shows it
        </label>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <Button
          variant="primary"
          busy={made.isPending}
          disabled={!ready}
          onClick={() => made.mutate({ format, source, state, keep: interactive ? keep : NOTHING, layout: phone && !interactive ? "phone" : "desktop", page })}
        >
          {made.isPending ? "Making the file" : "Export"}
        </Button>
        {made.isSuccess && (
          <p role="status" className="min-w-0 text-sm wrap-anywhere">
            Saved as {made.data.name} ({sizeText(made.data.bytes)}).
          </p>
        )}
      </div>
      {made.isError && (
        <div className="mt-3">
          <ErrorNote error={made.error} />
        </div>
      )}
    </Card>
  );
}

function Size({ estimate, measuring }: { estimate: Estimate; measuring: boolean }) {
  const { bytes, capBytes, over, rows, parts } = estimate;
  const more = parts.some((part) => part.more);
  const size = `${more ? "more than " : ""}${sizeText(bytes)}`;
  const again = measuring && <span className="text-zinc-500"> Working it out again...</span>;
  if (over) {
    return (
      <p className="rounded-md border border-red-300 bg-red-50 p-3 dark:border-red-900 dark:bg-red-950/40">
        <strong>Too large.</strong> The file would be {size}, and here it may be {capBytes / 1_000_000} MB at most. Keep parts of it as
        they are now to make it smaller.{again}
      </p>
    );
  }
  return (
    <>
      <p>
        Size: <strong>{size}</strong> of at most {capBytes / 1_000_000} MB, with {formatNumber(rows)} rows of data.{again}
      </p>
      {bytes > LARGE && <Warning>A file this large opens slowly on a phone, and many mail servers refuse it.</Warning>}
    </>
  );
}

const Warning = ({ children }: { children: ReactNode }) => (
  <p role="note" className="mt-2 rounded-md border border-amber-300 bg-amber-50 px-3 py-2 dark:border-amber-900 dark:bg-amber-950/40">
    {children}
  </p>
);

function Notes({ estimate, spec }: { estimate: Estimate; spec: Spec }) {
  const catalog = useCatalog();
  const stay = (why: string, text: (names: string) => string) => {
    const still = new Set(estimate.parts.filter((part) => part.kind === "tile" && part.still?.startsWith(why)).map((part) => part.id));
    const names = spec.items.filter((item) => still.has(item.id)).map((item) => itemName(item, catalog));
    if (names.length === 0) return null;
    return (
      <p>
        {text(names.join(", "))} {names.length === 1 ? "It always shows what it shows" : "They always show what they show"} now.
      </p>
    );
  };
  return (
    <>
      {estimate.rlsBypassed && (
        <Warning>Row-level security does not apply to your role, so the file has every row, and not only those that others may see.</Warning>
      )}
      {stay("formula", (names) => `A file cannot work out the formula of ${names}.`)}
      {stay("several", (names) => `A file cannot work out the many-to-many relationship that ${names} can be grouped or filtered through.`)}
      {estimate.approximate.length > 0 && (
        <p>
          To keep the file small, {estimate.approximate.map(fieldName).join(", ")} will be within about 2% once something else is chosen in it.
        </p>
      )}
    </>
  );
}

interface SmallerProps {
  open: boolean;
  parts: { choices: Part[]; tiles: Part[] };
  keep: Keep;
  onKeep: (keep: Keep) => void;
}

function Smaller({ open, parts, keep, onKeep }: SmallerProps) {
  const toggle = ({ list, key }: Part, on: boolean) => onKeep({ ...keep, [list]: on ? [...keep[list], key] : keep[list].filter((kept) => kept !== key) });
  const lines = (title: string, about: string, found: Part[]) =>
    found.length > 0 && (
      <fieldset className="mt-3">
        <legend className="text-sm font-medium">{title}</legend>
        <p className="text-xs text-zinc-600 dark:text-zinc-400">{about}</p>
        <ul>
          {found.map((part) => (
            <li key={`${part.list} ${part.key}`}>
              <label className={LINE}>
                <input type="checkbox" className={BUTTON} checked={keep[part.list].includes(part.key)} onChange={(event) => toggle(part, event.target.checked)} />
                <span className="min-w-0 wrap-anywhere">
                  {part.name}
                  {part.now !== undefined && `: ${part.now}`}
                  {part.bytes > 0 && ` (${part.more ? "more than " : ""}${sizeText(part.bytes)})`}
                  {part.note && <span className="block text-xs text-zinc-600 dark:text-zinc-400">{part.note}</span>}
                </span>
              </label>
            </li>
          ))}
        </ul>
      </fieldset>
    );
  return (
    // It opens by itself when there is a need for it, and then stays as it is left.
    <details key={String(open)} open={open}>
      <summary className="cursor-pointer text-brand touch:flex touch:min-h-11 touch:items-center">Keep parts as they are now, for a smaller file</summary>
      {lines("Filters and slicers", "What is chosen now stays chosen. The file has only what that leaves.", parts.choices)}
      {lines("Visuals", "They always show what they show now, and filter nothing.", parts.tiles)}
    </details>
  );
}
