// What filters a page, on a phone: one row of buttons at the top, which stays there. Each
// filter and each slicer is a button that says what is chosen in it, and opens its control
// in a sheet from the bottom. Selections made in the visuals come first, to be taken away.
import { type ReactNode, useEffect, useRef, useState } from "react";
import { errorText } from "../../lib/api";
import { type FilterControl, type Item, isFixed, useFilterOptions } from "../../lib/dashboard";
import {
  type DateChoice,
  NO_CHOICE,
  choose,
  chosenIn,
  filterLabel,
  filterName,
  isChosen,
  unseenSelections,
  withoutChoices,
} from "../../lib/filters";
import { RELATIVE_RANGES } from "../../lib/semantic";
import { matches, relativeLabel, selectedIn, selectionLabel, slicerName } from "../../lib/slicers";
import { Sheet } from "../Sheet";
import { Button } from "../ui";
import type { TileProps } from "./ItemFrame";
import { Choice } from "./slicer/choices";
import { CONTROL, controlStyle } from "./slicer/shared";
import { SlicerSheet } from "./SlicerFrame";

interface Props extends Omit<TileProps, "item" | "editing" | "inPanel"> {
  page?: string;
  slicers: Item[];
}

/** A button of the row. What can be pressed is higher than it looks. */
function Pill({ on, children, ...rest }: { on: boolean; children: ReactNode; onClick?: () => void; "aria-haspopup"?: "dialog" }) {
  return (
    <button type="button" className="flex min-h-11 max-w-72 shrink-0 items-center" disabled={!rest.onClick} {...rest}>
      <span
        className={`flex min-w-0 items-center gap-1.5 rounded-full border px-3 py-1.5 text-sm ${
          on ? "border-brand bg-brand/10 font-medium" : "border-zinc-300 bg-white dark:border-zinc-700 dark:bg-zinc-900"
        }`}
      >
        {children}
      </span>
    </button>
  );
}

export function PhoneFilters({ page, slicers, ...shared }: Props) {
  const { spec, source, state, onState, calendar } = shared;
  const fixed = (id: string) => isFixed(source, id);
  const [open, setOpen] = useState<FilterControl | Item | null>(null);
  const row = useRef<HTMLDivElement>(null);
  const controls = spec.filters ?? [];
  const unseen = unseenSelections(spec, page, state, calendar, { phone: true, fixed });

  // What has just been selected in a visual is at the start: bring that into sight.
  const count = useRef(unseen.length);
  useEffect(() => {
    if (unseen.length > count.current) row.current?.scrollTo({ left: 0, behavior: "smooth" });
    count.current = unseen.length;
  }, [unseen.length]);

  if (controls.length + slicers.length + unseen.length === 0) return null;
  const pill = (entry: FilterControl | Item, name: string, chosen: string | null) =>
    fixed(entry.id) ? (
      <Pill key={entry.id} on={chosen !== null}>
        <span className="truncate">
          {name}: {chosen ?? "All"} (fixed)
        </span>
      </Pill>
    ) : (
      <Pill key={entry.id} on={chosen !== null} aria-haspopup="dialog" onClick={() => setOpen(entry)}>
        <span className="truncate">
          {name}: {chosen ?? "All"}
        </span>
        <span aria-hidden>▾</span>
      </Pill>
    );
  return (
    <div className="sticky top-0 z-20 -mx-3 mb-3 border-b border-zinc-200 bg-zinc-50 dark:border-zinc-800 dark:bg-zinc-950">
      <div
        ref={row}
        role="group"
        aria-label="Filters"
        className="flex items-center gap-2 overflow-x-auto px-3 py-1 [scrollbar-width:thin] touch:[scrollbar-width:none]"
      >
        {unseen.map(({ key, label, without }) => (
          <Pill key={`unseen ${key}`} on onClick={without && (() => onState(without))}>
            <span className="truncate">{label}</span>
            {without && (
              <>
                <span aria-hidden>×</span>
                <span className="sr-only">: remove</span>
              </>
            )}
          </Pill>
        ))}
        {controls.map((control) => pill(control, filterName(control), filterLabel(control, chosenIn(state, control), calendar)))}
        {slicers.map((slicer) => pill(slicer, slicerName(slicer), selectionLabel(slicer, selectedIn(spec, state, slicer), calendar)))}
        {isChosen(state, fixed) && (
          <button type="button" className="min-h-11 shrink-0 px-2 text-sm text-brand underline" onClick={() => onState((now) => withoutChoices(now, fixed))}>
            Reset filters
          </button>
        )}
      </div>
      {open &&
        ("visual" in open ? (
          <SlicerSheet {...shared} item={open} onClose={() => setOpen(null)} />
        ) : (
          <FilterSheet {...shared} control={open} onClose={() => setOpen(null)} />
        ))}
    </div>
  );
}

interface FilterProps extends Omit<Props, "slicers"> {
  control: FilterControl;
}

function FilterSheet({ onClose, ...props }: FilterProps & { onClose: () => void }) {
  const { control, state, onState, calendar, theme } = props;
  const name = filterName(control);
  const value = chosenIn(state, control);
  const change = (next: unknown) => onState((now) => choose(now, control, next));
  const [text, setText] = useState(typeof value === "string" ? value : "");
  // What is searched for is asked for once, when it is written.
  const close = () => {
    if (control.type === "search" && text !== (value ?? "")) change(text);
    onClose();
  };
  return (
    <Sheet
      title={name}
      theme={theme}
      onClose={close}
      action={
        <Button
          className="min-h-11"
          disabled={filterLabel(control, value, calendar) === null && text === ""}
          onClick={() => {
            setText("");
            change(NO_CHOICE[control.type]);
          }}
        >
          Clear
        </Button>
      }
    >
      {control.type === "search" ? (
        <input
          type="search"
          aria-label={name}
          placeholder="Contains..."
          className={`${CONTROL} w-full`}
          style={controlStyle(theme)}
          value={text}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => event.key === "Enter" && close()}
        />
      ) : control.type === "dateRange" ? (
        <Dates {...props} name={name} value={(value ?? {}) as DateChoice} change={change} />
      ) : (
        <Values {...props} name={name} value={value} change={change} />
      )}
    </Sheet>
  );
}

interface ChoiceProps<T> extends FilterProps {
  name: string;
  value: T;
  change: (next: unknown) => void;
}

const intoView = (element: HTMLElement | null) => element?.scrollIntoView({ block: "nearest" });

function Dates({ name, value, change, theme }: ChoiceProps<DateChoice>) {
  const custom = !value.relative && (value.from !== undefined || value.to !== undefined);
  const chosen = custom ? "custom" : (value.relative ?? "all_time");
  const known: [string, string][] = [["all_time", "All dates"], ...RELATIVE_RANGES.filter(([key]) => key), ["custom", "Custom range"]];
  const choices = known.some(([key]) => key === chosen) ? known : [[chosen, relativeLabel(chosen)] as [string, string], ...known];
  const day = (end: "from" | "to") => (
    <label className="flex flex-1 flex-col gap-1 text-xs" style={{ color: theme.inkSecondary }}>
      {end === "from" ? "From" : "To"}
      <input
        type="date"
        className={`${CONTROL} w-full`}
        style={controlStyle(theme)}
        value={value[end] ?? ""}
        onChange={(event) => change({ from: value.from ?? "", to: value.to ?? "", [end]: event.target.value })}
      />
    </label>
  );
  return (
    <div role="radiogroup" aria-label={name} className="text-sm">
      {choices.map(([key, label]) => (
        <Choice
          key={key}
          label={label}
          radio={name}
          tick={key === chosen ? "on" : "off"}
          theme={theme}
          onChoose={() => change(key === "custom" ? (custom ? value : { from: "", to: "" }) : { relative: key })}
        />
      ))}
      {custom && (
        <div ref={intoView} className="flex gap-3 pt-1 pb-2">
          {day("from")}
          {day("to")}
        </div>
      )}
    </div>
  );
}

/** More values than this are searched. */
const MANY = 12;

function Values({ dashboardId, control, source, name, value, change, theme }: ChoiceProps<unknown>) {
  const options = useFilterOptions(dashboardId, control, source, true);
  const [text, setText] = useState("");
  const several = control.type === "multiSelect";
  const chosen: unknown[] = Array.isArray(value) ? value : value === null || value === undefined || value === "" ? [] : [value];
  const offered: unknown[] = options.data?.values ?? [];
  // One that a link chose may not be offered, and can still be taken away.
  const values = [...offered, ...chosen.filter((entry) => !offered.includes(entry))];
  const shown = values.filter((entry) => matches(String(entry), text));
  const pick = (entry: unknown) =>
    change(!several ? entry : chosen.includes(entry) ? chosen.filter((other) => other !== entry) : [...chosen, entry]);

  let note: string | null = null;
  if (options.isError) note = errorText(options.error);
  else if (!options.data) note = "Loading...";
  else if (shown.length === 0) note = text ? "Nothing matches." : "There is nothing to choose from.";
  else if (options.data.truncated) note = `Only the first ${offered.length} values are listed.`;
  return (
    <div className="text-sm">
      {offered.length > MANY && (
        <input
          type="search"
          aria-label={`Search ${name}`}
          placeholder="Search"
          className={`${CONTROL} sticky top-0 z-10 mb-1 w-full`}
          style={controlStyle(theme)}
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
      )}
      <div role={several ? "group" : "radiogroup"} aria-label={name}>
        {!several && text === "" && options.data && (
          <Choice label="All" radio={name} tick={chosen.length === 0 ? "on" : "off"} theme={theme} onChoose={() => change(null)} />
        )}
        {shown.map((entry) => (
          <Choice
            key={JSON.stringify(entry)}
            label={String(entry)}
            radio={several ? undefined : name}
            tick={chosen.includes(entry) ? "on" : "off"}
            theme={theme}
            onChoose={() => pick(entry)}
          />
        ))}
      </div>
      {note && (
        <p role={options.isError ? "alert" : undefined} className="py-1 text-xs" style={{ color: options.isError ? theme.bad : theme.muted }}>
          {note}
        </p>
      )}
    </div>
  );
}
