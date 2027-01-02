// Choosing among the values of a slicer: a list, a dropdown, tiles, and the levels of a
// hierarchy, each opened when it is needed. What ends up ticked is decided in
// lib/slicers.ts.
import { useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useEffect, useId, useRef, useState } from "react";
import { errorText } from "../../../lib/api";
import { slicerOffer, useSlicerOffer } from "../../../lib/dashboard";
import {
  EVERYTHING,
  NOTHING,
  type Path,
  type Tick,
  type Ticked,
  type Value,
  levelsOf,
  matches,
  missingFrom,
  pick,
  readTicked,
  selectedIn,
  selectionLabel,
  splitAt,
  tickOf,
  toggle,
  valueLabel,
  withSelection,
  writeTicked,
} from "../../../lib/slicers";
import type { ChartTheme } from "../../../lib/theme";
import { CONTROL, type SlicerProps, controlStyle, useRested } from "./shared";

const NOT_OFFERED = "Selected, but not among the values the other filters leave here";
/** The same under a list, for a finger: it gets to see no title. */
function NotOffered({ values, theme }: { values: Value[]; theme: ChartTheme }) {
  if (values.length === 0) return null;
  return (
    <p className="hidden py-1 text-xs touch:block" style={{ color: theme.muted }}>
      The paler {values.length === 1 ? "one is" : "ones are"} selected, but the other filters leave nothing of {values.length === 1 ? "it" : "them"} here.
    </p>
  );
}
/** How few matches a search has to leave for each to show what is below it. */
const FEW = 5;

/** What is ticked, and what a click does. */
function useTicks({ dashboardId, item, spec, source, state, onState, calendar }: SlicerProps) {
  const client = useQueryClient();
  const [refused, setRefused] = useState<string | null>(null);
  const ticked = readTicked(item, selectedIn(spec, state, item));
  const change = (next: (now: Ticked) => Ticked) => {
    setRefused(null);
    onState((now) => withSelection(spec, now, item, writeTicked(item, next(readTicked(item, selectedIn(spec, now, item))))));
  };
  const choose = async (path: Path) => {
    if (item.slicer?.multi === false) return change((now) => pick(now, path));
    const split = splitAt(ticked, path);
    const known = new Map<string, readonly Value[] | null>();
    try {
      for (const place of ticked.except ? [...split, []] : split) {
        const query = slicerOffer(dashboardId, item, spec, source, state, { path: place });
        const offer = client.getQueryData(query.queryKey) ?? (await client.fetchQuery(query));
        known.set(JSON.stringify(place), offer.truncated ? null : (offer.values ?? []));
      }
    } catch (error) {
      return setRefused(errorText(error));
    }
    const valuesAt = (place: Path) => known.get(JSON.stringify(place)) ?? null;
    if (toggle(ticked, path, valuesAt) === null) {
      const above = valueLabel(split[0]!.at(-1)!, levelsOf(item)[split[0]!.length - 1]?.grain, calendar);
      return setRefused(`There are too many values in ${above} to leave one out. Untick ${above}, then tick the ones you want.`);
    }
    change((now) => toggle(now, path, valuesAt) ?? now);
  };
  return { ticked, change, choose, refused };
}

/** The values of one level (below `path`), narrowed by a search. */
function useValues({ dashboardId, item, spec, source, state, calendar }: SlicerProps, path: Path, text: string) {
  const levels = levelsOf(item);
  const below = path.length + 1 < levels.length;
  const wanted = text.trim();
  const rested = useRested(wanted);
  const searching = wanted !== "" && rested !== "";
  const all = useSlicerOffer(dashboardId, item, spec, source, state, { path, enabled: !(searching && below) });
  // Only the server can look below a level, or past the end of a long list.
  const ask = searching && (below || all.data?.truncated === true);
  const found = useSlicerOffer(dashboardId, item, spec, source, state, { path, search: rested, enabled: ask });
  const answer = ask ? found : all;
  const label = (value: Value) => valueLabel(value, levels[path.length]?.grain, calendar);
  const offered = answer.data?.values ?? [];
  const foundBelow = ask && below && answer.data?.searched === true;
  const values = wanted === "" || foundBelow ? offered : offered.filter((value) => matches(label(value), wanted));
  let note: string | null = null;
  if (!answer.data) note = answer.isError ? errorText(answer.error) : ask ? "Searching..." : "Loading...";
  else if (answer.data.truncated && !(ask && answer.data.searched)) {
    note = `Only the first ${offered.length} values are ${wanted ? "searched" : "listed"}.${item.slicer?.search && !wanted ? " Search to find others." : ""}`;
  } else if (values.length === 0) note = wanted ? "Nothing matches." : "No values for the current filters.";
  return { label, offered, values, below, note, failed: answer.isError };
}

interface ChoiceProps {
  label: string;
  tick: Tick;
  /** The name of the group when one value can be selected at a time. */
  radio?: string;
  missing?: boolean;
  theme: ChartTheme;
  onChoose: () => void;
}

export function Choice({ label, tick, radio, missing, theme, onChoose }: ChoiceProps) {
  return (
    <label
      className="flex min-w-0 flex-1 cursor-pointer items-center gap-2 py-0.5 touch:min-h-11 touch:gap-3"
      title={missing ? NOT_OFFERED : label}
    >
      <input
        type={radio ? "radio" : "checkbox"}
        name={radio}
        className="size-3.5 shrink-0 touch:size-5"
        style={{ accentColor: theme.palette[0] }}
        checked={tick === "on"}
        ref={(input) => {
          if (input) input.indeterminate = tick === "part";
        }}
        onChange={onChoose}
        // A radio button says nothing when the one chosen is clicked again. That clears it.
        onClick={radio && tick === "on" ? onChoose : undefined}
      />
      <span className="truncate touch:whitespace-normal" style={missing ? { color: theme.muted } : undefined}>
        {label}
      </span>
    </label>
  );
}

interface BranchProps {
  slicer: SlicerProps;
  path: Path;
  text: string;
  radio?: string;
  ticked: Ticked;
  onChoose: (path: Path) => void;
  /** The places opened and closed by hand, by search and path. */
  opened: Record<string, boolean>;
  onOpen: (place: string, open: boolean) => void;
  first?: ReactNode;
}

/** The values of one level, and below each, when it is open, the next level. */
function Branch({ first, ...branch }: BranchProps) {
  const { slicer, path, text, radio, ticked, onChoose, opened, onOpen } = branch;
  const { label, offered, values, below, note, failed } = useValues(slicer, path, text);
  const missing = missingFrom(ticked, path, offered).filter((value) => matches(label(value), text));
  return (
    <>
      <ul>
        {first && offered.length > 0 && <li>{first}</li>}
        {[...values, ...missing].map((value, index) => {
          const at = [...path, value];
          const name = label(value);
          const place = JSON.stringify([text, at]);
          const self = text !== "" && matches(name, text);
          const open = below && (opened[place] ?? (text !== "" && !self && values.length <= FEW));
          return (
            <li key={JSON.stringify(value)}>
              <div className="flex items-center gap-1">
                {below && (
                  <button
                    type="button"
                    aria-expanded={open}
                    aria-label={`${open ? "Close" : "Open"} ${name}`}
                    className="grid size-4 shrink-0 place-items-center text-[10px] touch:size-11"
                    onClick={() => onOpen(place, !open)}
                  >
                    <span aria-hidden className={open ? "rotate-90" : undefined}>
                      ▶
                    </span>
                  </button>
                )}
                <Choice
                  label={name}
                  tick={tickOf(ticked, at)}
                  radio={radio}
                  missing={index >= values.length}
                  theme={slicer.theme}
                  onChoose={() => onChoose(at)}
                />
              </div>
              {open && (
                <div className="pl-5">
                  {/* What matched shows everything below it. */}
                  <Branch {...branch} path={at} text={self ? "" : text} />
                </div>
              )}
            </li>
          );
        })}
      </ul>
      {note && (values.length + missing.length === 0 || failed || !note.startsWith("No")) && (
        <p role={failed ? "alert" : undefined} className="py-0.5 text-xs" style={{ color: failed ? slicer.theme.bad : slicer.theme.muted }}>
          {note}
        </p>
      )}
      {values.length > 0 && <NotOffered values={missing} theme={slicer.theme} />}
    </>
  );
}

/** A list, and a hierarchy: checkboxes, or radio buttons for one value at a time. */
export function ValueList({ slicer, inDropdown, onPicked }: { slicer: SlicerProps; inDropdown?: boolean; onPicked?: () => void }) {
  const { item, name, theme } = slicer;
  const options = item.slicer!;
  const levels = levelsOf(item);
  const radioName = useId();
  const [text, setText] = useState("");
  const [opened, setOpened] = useState<Record<string, boolean>>({});
  const { ticked, change, choose, refused } = useTicks(slicer);
  const single = options.multi === false;
  // Periods have no text of their own to look for below a level.
  const searchable = options.search && (levels.length === 1 || levels.some((level) => !level.grain));
  const all: Tick = ticked.paths.length > 0 ? "part" : ticked.except ? "on" : "off";
  return (
    <div className="flex h-full min-h-0 flex-col gap-1.5 text-sm">
      {searchable && (
        <input
          type="search"
          aria-label={`Search ${name}`}
          placeholder="Search"
          // In a sheet it stays in sight while the values under it scroll.
          className={`${CONTROL} sticky top-0 z-10 w-full shrink-0 print:hidden`}
          style={controlStyle(theme)}
          value={text}
          // Opening a dropdown is asking for its values, so typing looks for one.
          autoFocus={inDropdown}
          onChange={(event) => setText(event.target.value)}
        />
      )}
      {refused && (
        <p role="alert" className="text-xs" style={{ color: theme.bad }}>
          {refused}
        </p>
      )}
      <div role="group" aria-label={name} className="min-h-0 flex-1 overflow-auto" style={{ colorScheme: theme.mode }}>
        <Branch
          slicer={slicer}
          path={[]}
          text={text.trim()}
          // Several can be selected by a link, or by a slicer that shares the selection.
          radio={single && !ticked.except && ticked.paths.length <= 1 ? radioName : undefined}
          ticked={ticked}
          onChoose={(path) => {
            void choose(path);
            if (single) onPicked?.();
          }}
          opened={opened}
          onOpen={(place, open) => setOpened((now) => ({ ...now, [place]: open }))}
          first={
            !single && options.selectAll !== false && text.trim() === "" ? (
              <Choice label="Select all" tick={all} theme={theme} onChoose={() => change(() => (all === "on" ? NOTHING : EVERYTHING))} />
            ) : undefined
          }
        />
      </div>
    </div>
  );
}

/** The same list, folded away behind a button that says what is selected. */
export function Dropdown({ slicer }: { slicer: SlicerProps }) {
  const { item, name, selected, theme, calendar } = slicer;
  const id = useId();
  const button = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const summary = selectionLabel(item, selected, calendar) ?? "All";

  // It opens over everything else, where no tile cuts it off, and keeps to its button.
  useEffect(() => {
    if (!open) return;
    const place = () => {
      const at = button.current?.getBoundingClientRect();
      const style = panel.current?.style;
      if (!at || !style) return;
      const [below, above] = [window.innerHeight - at.bottom - 12, at.top - 12];
      const up = below < 220 && above > below;
      const width = Math.max(at.width, 208);
      style.width = `${width}px`;
      style.left = `${Math.max(8, Math.min(at.left, window.innerWidth - width - 8))}px`;
      style.top = up ? "auto" : `${at.bottom + 4}px`;
      style.bottom = up ? `${window.innerHeight - at.top + 4}px` : "auto";
      style.maxHeight = `${Math.min(360, up ? above : below)}px`;
    };
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [open]);

  return (
    <>
      <button
        ref={button}
        type="button"
        popoverTarget={id}
        aria-label={`${name}: ${summary}`}
        className={`${CONTROL} flex w-full items-center gap-2 text-left`}
        style={controlStyle(theme)}
      >
        <span className="mr-auto truncate">{summary}</span>
        <span aria-hidden>▾</span>
      </button>
      <div
        ref={panel}
        id={id}
        popover="auto"
        role="dialog"
        aria-label={name}
        className="fixed inset-auto m-0 flex-col overflow-hidden rounded-md border p-2 shadow-lg open:flex"
        style={controlStyle(theme)}
        onBeforeToggle={(event) => setOpen(event.newState === "open")}
      >
        {open && <ValueList slicer={slicer} inDropdown onPicked={() => panel.current?.hidePopover()} />}
      </div>
    </>
  );
}

/** A button for each value, in rows or one under another. */
export function Tiles({ slicer }: { slicer: SlicerProps }) {
  const { item, name, theme } = slicer;
  const { ticked, choose, refused } = useTicks(slicer);
  const { label, offered, values, note, failed } = useValues(slicer, [], "");
  const missing = missingFrom(ticked, [], offered);
  const upright = item.slicer?.orientation === "vertical";
  return (
    <div className="h-full overflow-auto" style={{ colorScheme: theme.mode }}>
      <div
        role="group"
        aria-label={name}
        className="grid gap-1.5 text-sm touch:gap-1"
        style={{ gridTemplateColumns: upright ? "minmax(0, 1fr)" : "repeat(auto-fit, minmax(min(100%, 5.5rem), 1fr))" }}
      >
        {[...values, ...missing].map((value, index) => {
          const on = tickOf(ticked, [value]) === "on";
          const gone = index >= values.length;
          return (
            <button
              key={JSON.stringify(value)}
              type="button"
              aria-pressed={on}
              title={gone ? NOT_OFFERED : label(value)}
              className="truncate rounded-md border px-2 py-1.5 touch:min-h-11 touch:whitespace-normal"
              style={on ? { background: theme.ink, color: theme.surface, borderColor: theme.ink, opacity: gone ? 0.6 : 1 } : { borderColor: theme.axis }}
              onClick={() => void choose([value])}
            >
              {label(value)}
            </button>
          );
        })}
      </div>
      {(refused ?? note) && (
        <p role={refused || failed ? "alert" : undefined} className="py-1 text-xs" style={{ color: refused || failed ? theme.bad : theme.muted }}>
          {refused ?? note}
        </p>
      )}
      <NotOffered values={missing} theme={theme} />
    </div>
  );
}
