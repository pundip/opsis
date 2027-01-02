// The row above a dashboard: its filter controls, and a chip for each selection that
// filters the page shown and is made where it may not be seen: in a visual, or in a
// slicer of another page.
import { useEffect, useState } from "react";
import type { AppConfig } from "../../lib/config";
import {
  type DataSource,
  type FilterControl,
  type SetViewState,
  type Spec,
  type ViewState,
  isFixed,
  useFilterOptions,
} from "../../lib/dashboard";
import {
  type DateChoice,
  choose,
  chosenIn,
  filterLabel,
  filterName,
  isChosen,
  unseenSelections,
  withoutChoices,
} from "../../lib/filters";
import { isSlicer } from "../../lib/interactions";
import { RELATIVE_RANGES } from "../../lib/semantic";

const CONTROL = "rounded-md border border-zinc-300 bg-white px-2 py-1 text-sm touch:min-h-11 dark:border-zinc-700 dark:bg-zinc-950";

interface ControlProps {
  dashboardId: string;
  control: FilterControl;
  source: DataSource;
  value: unknown;
  onChange: (value: unknown) => void;
}

function DateRange({ control, value, onChange }: ControlProps) {
  const range = (value ?? {}) as DateChoice;
  const custom = !range.relative && (range.from !== undefined || range.to !== undefined);
  const selected = custom ? "custom" : (range.relative ?? "all_time");
  return (
    <span className="inline-flex flex-wrap items-center gap-1">
      <select
        id={`filter-${control.id}`}
        className={CONTROL}
        value={selected}
        onChange={(event) => {
          const next = event.target.value;
          if (next === "custom") onChange({ from: "", to: "" });
          else onChange({ relative: next });
        }}
      >
        <option value="all_time">All dates</option>
        {RELATIVE_RANGES.filter(([key]) => key).map(([key, label]) => (
          <option key={key} value={key}>
            {label}
          </option>
        ))}
        <option value="custom">Custom range</option>
      </select>
      {custom && (
        <>
          <input
            type="date"
            aria-label={`${control.label ?? "Date"} from`}
            className={CONTROL}
            value={range.from ?? ""}
            onChange={(e) => onChange({ ...range, from: e.target.value })}
          />
          <input
            type="date"
            aria-label={`${control.label ?? "Date"} to`}
            className={CONTROL}
            value={range.to ?? ""}
            onChange={(e) => onChange({ ...range, to: e.target.value })}
          />
        </>
      )}
    </span>
  );
}

function Choice({ dashboardId, control, source, value, onChange }: ControlProps) {
  const options = useFilterOptions(dashboardId, control, source, true);
  const values = options.data?.values ?? [];
  if (control.type === "select") {
    return (
      <select
        id={`filter-${control.id}`}
        className={CONTROL}
        value={value === null || value === undefined ? "" : String(value)}
        onChange={(event) => onChange(values.find((v) => String(v) === event.target.value) ?? null)}
      >
        <option value="">All</option>
        {values.map((option) => (
          <option key={String(option)} value={String(option)}>
            {String(option)}
          </option>
        ))}
      </select>
    );
  }
  const chosen = Array.isArray(value) ? (value as unknown[]) : [];
  const toggle = (option: unknown) =>
    onChange(chosen.includes(option) ? chosen.filter((v) => v !== option) : [...chosen, option]);
  return (
    <details className="relative inline-block">
      <summary id={`filter-${control.id}`} className={`${CONTROL} cursor-pointer list-none touch:flex touch:items-center touch:gap-1`}>
        {chosen.length === 0 ? "All" : chosen.length === 1 ? String(chosen[0]) : `${chosen.length} selected`}
        <span aria-hidden> ▾</span>
      </summary>
      <div className="absolute z-20 mt-1 max-h-64 min-w-40 overflow-auto rounded-md border border-zinc-300 bg-white p-2 shadow-lg dark:border-zinc-700 dark:bg-zinc-900">
        {options.isError && <p className="text-xs text-red-700 dark:text-red-400">{options.error.message}</p>}
        {values.map((option) => (
          <label key={String(option)} className="flex items-center gap-2 py-0.5 text-sm whitespace-nowrap touch:min-h-11 touch:pr-4">
            <input type="checkbox" className="touch:size-5" checked={chosen.includes(option)} onChange={() => toggle(option)} />
            {String(option)}
          </label>
        ))}
        {chosen.length > 0 && (
          <button type="button" className="mt-1 text-xs text-brand underline touch:min-h-11 touch:min-w-11" onClick={() => onChange([])}>
            Clear
          </button>
        )}
      </div>
    </details>
  );
}

function Search({ control, value, onChange }: ControlProps) {
  const [text, setText] = useState(typeof value === "string" ? value : "");
  useEffect(() => setText(typeof value === "string" ? value : ""), [value]);
  return (
    <input
      id={`filter-${control.id}`}
      type="search"
      className={CONTROL}
      placeholder="Contains..."
      value={text}
      onChange={(event) => setText(event.target.value)}
      onBlur={() => onChange(text)}
      onKeyDown={(event) => event.key === "Enter" && onChange(text)}
    />
  );
}

/** A selection in words, with a click to remove it where it may be removed. */
function Chip({ label, onRemove }: { label: string; onRemove?: () => void }) {
  const look = "rounded-full border border-zinc-300 px-2.5 py-1 text-xs touch:min-h-9 touch:px-3.5 dark:border-zinc-700";
  if (!onRemove) return <span className={look}>{label}</span>;
  return (
    <button type="button" className={look} title="Remove this selection" onClick={onRemove}>
      {label} <span aria-hidden>×</span>
    </button>
  );
}

export interface FiltersProps {
  dashboardId: string;
  spec: Spec;
  /** The page shown, when the dashboard has pages. */
  page?: string;
  source: DataSource;
  state: ViewState;
  onState: SetViewState;
  calendar: AppConfig["calendar"];
}

export function FiltersBar({ dashboardId, spec, page, source, state, onState, calendar }: FiltersProps) {
  const controls = spec.filters ?? [];
  const fixed = (id: string) => isFixed(source, id);
  const unseen = unseenSelections(spec, page, state, calendar, { fixed });
  const chosen = isChosen(state, fixed);
  // With slicers the row is always there: the page would jump at the first selection.
  const sliced = spec.items.some(isSlicer);
  if (controls.length + unseen.length === 0 && !sliced) return null;
  return (
    <div className="mb-3 flex flex-wrap items-end gap-x-4 gap-y-2" role="group" aria-label="Filters">
      {controls.map((control) => {
        const props: ControlProps = {
          dashboardId,
          control,
          source,
          value: chosenIn(state, control),
          onChange: (value) => onState((now) => choose(now, control, value)),
        };
        if (fixed(control.id)) {
          return (
            <div key={control.id} title="Kept as it was when this file was made">
              <p className="mb-0.5 text-xs text-zinc-600 dark:text-zinc-400">{filterName(control)} (fixed)</p>
              <p className="max-w-80 truncate rounded-md border border-dashed border-zinc-300 px-2 py-1 text-sm dark:border-zinc-700">
                {filterLabel(control, props.value, calendar) ?? "All"}
              </p>
            </div>
          );
        }
        return (
          <div key={control.id}>
            <label htmlFor={`filter-${control.id}`} className="mb-0.5 block text-xs text-zinc-600 dark:text-zinc-400">
              {filterName(control)}
            </label>
            {control.type === "dateRange" ? <DateRange {...props} /> : control.type === "search" ? <Search {...props} /> : <Choice {...props} />}
          </div>
        );
      })}
      {unseen.map(({ key, label, without }) => (
        <Chip key={key} label={label} onRemove={without && (() => onState(without))} />
      ))}
      {(chosen || sliced) && (
        <button
          type="button"
          className="py-1 text-xs text-brand underline touch:min-h-11 disabled:cursor-default disabled:text-zinc-500 disabled:no-underline"
          disabled={!chosen}
          title="Back to what the dashboard starts with"
          onClick={() => onState((now) => withoutChoices(now, fixed))}
        >
          Reset filters
        </button>
      )}
    </div>
  );
}
