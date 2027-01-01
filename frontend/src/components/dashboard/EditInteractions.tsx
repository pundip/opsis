// Edit interactions: what a selection in one slicer or visual does to each of the
// others. A row on top of each tile says it, and a note above the page whose it is.
import type { ReactNode } from "react";
import { type Effects, type Item, type Reaction, type Spec, can } from "../../lib/dashboard";
import { isSlicer, reactionOf, withinReach } from "../../lib/interactions";
import { setReaction } from "../../lib/pages";
import { type Catalog, useCatalog } from "../../visuals/catalog";
import { Button, ErrorNote } from "../ui";
import { itemName } from "./itemName";

const REACTIONS: [Reaction, string, string][] = [
  ["filter", "Filter", "Shows only what is selected"],
  ["highlight", "Highlight", "Keeps everything, and draws the selected part over it"],
  ["none", "None", "Does not change"],
];

/** Whether a selection in this item filters others: in any slicer, and where a click on a
 * value does (the dashboard says so) in the visuals that take one. */
export const selects = (spec: Spec, item: Item, catalog: Catalog): boolean =>
  isSlicer(item) || (Boolean(spec.interactions?.crossFilter) && can(catalog.of(item), "crossFilter"));

interface BarProps {
  spec: Spec;
  source: Item | null;
  error: unknown;
  onSpec: (change: (spec: Spec) => Spec) => void;
  onDone: () => void;
}

export function InteractionsBar({ spec, source, error, onSpec, onDone }: BarProps) {
  const catalog = useCatalog();
  let text: ReactNode;
  let turnOn = false;
  if (!source) {
    text = "Choose a slicer or a visual on the page, to say what a selection in it does to the others.";
  } else if (!isSlicer(source) && !can(catalog.of(source), "crossFilter")) {
    const others = [...catalog.builtIn, ...catalog.imported].filter((visual) => can(visual, "crossFilter")).map((visual) => visual.name.toLowerCase());
    text = `${itemName(source, catalog)} filters nothing: no value can be selected in it. Choose a slicer, or one of these: ${others.join(", ")}.`;
  } else if (!selects(spec, source, catalog)) {
    text = "Clicking a value in a visual does not filter the others on this dashboard.";
    turnOn = true;
  } else {
    text = (
      <>
        What a selection in <strong>{itemName(source, catalog)}</strong> does to each of the others. Choose another slicer or visual to set its own.
      </>
    );
  }
  return (
    <div className="mb-3 space-y-2">
      <div role="status" className="flex flex-wrap items-center gap-2 rounded-md border border-sky-300 bg-sky-50 px-3 py-2 text-sm dark:border-sky-900 dark:bg-sky-950/50">
        <span className="mr-auto">{text}</span>
        {turnOn && (
          <Button onClick={() => onSpec((now) => ({ ...now, interactions: { ...now.interactions, crossFilter: true } }))}>Turn it on</Button>
        )}
        <Button onClick={onDone}>Done</Button>
      </div>
      <ErrorNote error={error} />
    </div>
  );
}

interface RowProps {
  spec: Spec;
  source: Item;
  item: Item;
  effects: Effects | undefined;
  onSpec: (change: (spec: Spec) => Spec) => void;
}

/** The choices for one item, or why it has none. */
export function ReactionRow({ spec, source, item, effects, onSpec }: RowProps) {
  const catalog = useCatalog();
  const highlights = can(catalog.of(item), "highlight");
  const found = effects?.[source.id];
  const related = found?.[item.id];
  const note = (text: string, title?: string) => (
    <span className="px-1 py-0.5 text-zinc-500" title={title}>
      {text}
    </span>
  );
  const now = reactionOf(spec, source.id, item.id);
  const current = now === "highlight" && !highlights ? "filter" : now;
  let row: ReactNode;
  if (item.id === source.id) row = note("Selections are made here");
  else if (!found) row = note("...");
  else if (related === "unrelated") row = note("Not related", "The model relates nothing this shows to the field selected. Relate the tables on the Model page.");
  else if (related === undefined) {
    row = note("Not affected", withinReach(source, item) ? "A selection in the other one never changes this" : "It is not on a page that the other one filters");
  } else {
    row = (
      <div role="group" aria-label={`${itemName(item, catalog)}: what a selection in ${itemName(source, catalog)} does`} className="flex gap-0.5">
        {REACTIONS.filter(([how]) => how !== "highlight" || highlights).map(([how, label, title]) => (
          <button
            key={how}
            type="button"
            aria-pressed={current === how}
            title={title}
            onClick={() => onSpec((spec) => setReaction(spec, source.id, item.id, how))}
            className={`rounded px-1.5 py-0.5 ${current === how ? "bg-brand font-medium text-white dark:text-zinc-950" : "hover:bg-zinc-200 dark:hover:bg-zinc-700"}`}
          >
            {label}
          </button>
        ))}
      </div>
    );
  }
  return <div className="flex min-h-7 items-center border-b border-zinc-200 bg-zinc-100 px-1.5 py-0.5 text-xs dark:border-zinc-700 dark:bg-zinc-800">{row}</div>;
}
