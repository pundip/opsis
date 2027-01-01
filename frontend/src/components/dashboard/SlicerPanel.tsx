// The editor's panel for the selected slicer: its field, its options, what it starts
// with, and the pages it filters and is shown on. The rules are in lib/slicerSetup.ts.
import { type ReactNode, useMemo, useState } from "react";
import type { AppConfig } from "../../lib/config";
import {
  type Binding,
  type DateMode,
  type Effects,
  type Item,
  type SlicerOptions,
  type SlicerType,
  type Spec,
  type ViewState,
  bindingField,
  bindingGrain,
  useFieldsFor,
} from "../../lib/dashboard";
import { isSlicer } from "../../lib/interactions";
import { removeItems, shareOn, sharing } from "../../lib/pages";
import { type Field as ModelField, GRAIN_LABELS, type Grain } from "../../lib/semantic";
import { asDefault, levelsOf, selectedIn, selectionLabel } from "../../lib/slicers";
import { DATE_MODES, SLICER_KINDS, bind, has, kindFor, suits, withField, withLevels, withOptions, withType } from "../../lib/slicerSetup";
import { useCatalog } from "../../visuals/catalog";
import { Button, Field, Input, Select } from "../ui";
import { itemName } from "./itemName";
import { PageField } from "./PageField";

const SECTION = "space-y-2 border-t border-zinc-200 pt-3 dark:border-zinc-800";
const MAX_LEVELS = 6;

interface Props {
  item: Item;
  spec: Spec;
  state: ViewState;
  calendar: AppConfig["calendar"];
  /** The tables with data, and those the dashboard's visuals read. */
  datasets: string[];
  used: string[];
  effects: Effects | undefined;
  onChange: (item: Item) => void;
  onSpec: (change: (spec: Spec) => Spec) => void;
  onPage: (page: string) => void;
  onRemove: () => void;
}

/** Fields under the name of their table. */
function FieldOptions({ fields }: { fields: ModelField[] }) {
  return [...new Set(fields.map((field) => field.dataset))].map((table) => (
    <optgroup key={table} label={table}>
      {fields
        .filter((field) => field.dataset === table)
        .map((field) => (
          <option key={field.ref} value={field.ref}>
            {field.label}
          </option>
        ))}
    </optgroup>
  ));
}

function Check({ checked, disabled, onChange, children }: { checked: boolean; disabled?: boolean; onChange: (on: boolean) => void; children: ReactNode }) {
  return (
    <label className="flex items-center gap-2 text-sm">
      <input type="checkbox" checked={checked} disabled={disabled} onChange={(event) => onChange(event.target.checked)} />
      {children}
    </label>
  );
}

export function SlicerPanel({ item, spec, state, calendar, datasets, used, effects, onChange, onSpec, onPage, onRemove }: Props) {
  const catalog = useCatalog();
  const slicer = item.slicer!;
  const entries: Binding[] = item.bindings?.field ?? [];
  const own = levelsOf(item).map((level) => level.field.split(".")[0]!);
  const [everyTable, setEveryTable] = useState(false);
  const tables = everyTable || used.length === 0 ? datasets : [...new Set([...used, ...own])];
  const byTable = useFieldsFor(tables);
  const dimensions = useMemo(() => {
    const found = new Map(Object.values(byTable).flat().filter((field) => field.kind === "dimension").map((field) => [field.ref, field]));
    return [...found.values()].sort((a, b) => a.dataset.localeCompare(b.dataset));
  }, [byTable]);
  const fieldOf = (binding: Binding) => dimensions.find((field) => field.ref === bindingField(binding));
  const nameOf = (binding: Binding) => fieldOf(binding)?.label ?? bindingField(binding);
  const fitting = dimensions.filter((field) => suits(slicer.type, field));
  const set = (options: Partial<SlicerOptions>) => onChange(withOptions(item, options));
  const columns = spec.layout.columns;
  const levels = slicer.type === "hierarchy";

  const grainOf = (entry: Binding, index: number) => {
    const grains = fieldOf(entry)?.grains ?? [];
    if (slicer.type === "date" || fieldOf(entry)?.type !== "time") return null;
    return (
      <select
        aria-label={`Periods of ${nameOf(entry)}${levels ? `, level ${index + 1}` : ""}`}
        className="rounded border border-zinc-300 bg-transparent text-xs dark:border-zinc-600"
        value={bindingGrain(entry) ?? ""}
        onChange={(event) =>
          onChange(withLevels(item, entries.map((e, i) => (i === index ? { field: bindingField(e), grain: event.target.value as Grain } : e))))
        }
      >
        {grains.map((grain) => (
          <option key={grain} value={grain}>
            {GRAIN_LABELS[grain]}
          </option>
        ))}
      </select>
    );
  };

  const pages = spec.pages ?? [];
  const scope = slicer.scope ?? "page";
  const chosenPages = typeof scope === "object" ? scope.pages : [];
  const copies = sharing(spec, item);
  const now = asDefault(item, selectedIn(spec, state, item));
  const starts = selectionLabel(item, slicer.default, calendar);

  const reactions = effects?.[item.id] ?? {};
  const named = (how: string, slicers = false) =>
    spec.items.filter((other) => reactions[other.id] === how && isSlicer(other) === slicers).map((other) => itemName(other, catalog)).join(", ");
  const does = [
    ["Filters", named("filter")],
    ["Highlights the selected part of", named("highlight")],
    ["Narrows what is offered by", named("filter", true)],
    ["Is not related to", named("unrelated")],
  ].filter(([, names]) => names);
  const visuals = spec.items.filter((other) => !isSlicer(other) && reactions[other.id]);
  const useless = entries.length > 0 && visuals.length > 0 && visuals.every((other) => reactions[other.id] === "unrelated");

  return (
    <div className="space-y-3">
      <Field label="Slicer" htmlFor="slicer-type">
        <Select id="slicer-type" value={slicer.type} onChange={(event) => onChange(withType(item, event.target.value as SlicerType, dimensions, columns))}>
          {SLICER_KINDS.map((kind) => (
            <option key={kind.type} value={kind.type}>
              {kind.name}
            </option>
          ))}
        </Select>
        <p className="mt-1 text-xs text-zinc-500">{kindFor(slicer.type).description}</p>
      </Field>
      <Field label="Title" htmlFor="slicer-title" hint="Leave empty to use the field's name.">
        <Input id="slicer-title" maxLength={200} value={item.title ?? ""} onChange={(event) => onChange({ ...item, title: event.target.value || undefined })} />
      </Field>
      <PageField pages={pages} page={item.page} onPage={onPage} />

      <div className={SECTION}>
        {levels ? (
          <fieldset>
            <legend className="mb-1 text-sm font-medium">
              Levels <span className="font-normal text-zinc-500">(top level first)</span>
            </legend>
            <ol className="space-y-1">
              {entries.map((entry, index) => (
                <li key={JSON.stringify(entry)} className="flex items-center gap-1 rounded-md bg-zinc-100 px-2 py-1 text-sm dark:bg-zinc-800">
                  <span className="mr-auto truncate" title={bindingField(entry)}>
                    {nameOf(entry)}
                  </span>
                  {grainOf(entry, index)}
                  {index > 0 && (
                    <button
                      type="button"
                      aria-label={`Move level ${index + 1}, ${nameOf(entry)}, up`}
                      title="Move up"
                      className="px-1 text-zinc-500 hover:text-brand"
                      onClick={() => onChange(withLevels(item, [...entries.slice(0, index - 1), entry, entries[index - 1]!, ...entries.slice(index + 1)]))}
                    >
                      ↑
                    </button>
                  )}
                  <button
                    type="button"
                    aria-label={`Remove level ${index + 1}, ${nameOf(entry)}`}
                    className="px-1 text-zinc-500 hover:text-red-700"
                    onClick={() => onChange(withLevels(item, entries.filter((_, i) => i !== index)))}
                  >
                    ×
                  </button>
                </li>
              ))}
            </ol>
            {entries.length < MAX_LEVELS && (
              <Select
                aria-label="Add a level"
                className="mt-1"
                value=""
                onChange={(event) => {
                  const field = dimensions.find((f) => f.ref === event.target.value);
                  const added = field ? bind("hierarchy", field).filter((e) => !entries.some((other) => JSON.stringify(other) === JSON.stringify(e))) : [];
                  onChange(withLevels(item, [...entries, ...added].slice(0, MAX_LEVELS)));
                }}
              >
                <option value="">Add a level...</option>
                <FieldOptions fields={fitting.filter((f) => f.type === "time" || !entries.some((e) => bindingField(e) === f.ref))} />
              </Select>
            )}
          </fieldset>
        ) : (
          <Field label="Field" htmlFor="slicer-field">
            <Select
              id="slicer-field"
              value={entries[0] ? bindingField(entries[0]) : ""}
              onChange={(event) => {
                const field = fitting.find((f) => f.ref === event.target.value);
                if (field) onChange(withField(item, field, columns));
              }}
            >
              <option value="" disabled>
                {fitting.length > 0 ? "Choose a field" : `No ${slicer.type === "between" ? "number" : slicer.type === "date" ? "date" : ""} fields`}
              </option>
              {entries[0] && !fieldOf(entries[0]) && <option value={bindingField(entries[0])}>{bindingField(entries[0])}</option>}
              <FieldOptions fields={fitting} />
            </Select>
            {entries[0] && <div className="mt-1 flex items-center gap-2 text-xs empty:hidden">{grainOf(entries[0], 0)}</div>}
          </Field>
        )}
        {tables.length < datasets.length && (
          <button type="button" className="text-xs text-brand underline" onClick={() => setEveryTable(true)}>
            Show the fields of every table
          </button>
        )}
        {useless ? (
          <p role="alert" className="text-xs text-amber-700 dark:text-amber-400">
            This filters no visual: the model does not relate the field to what any of them shows. Relate the tables on the Model page, or choose
            another field.
          </p>
        ) : (
          entries.length > 0 && does.length > 0 && <p className="text-xs text-zinc-500">{does.map(([what, names]) => `${what} ${names}.`).join(" ")}</p>
        )}
      </div>

      <div className={SECTION}>
        {slicer.type === "date" && (
          <Field label="Dates" htmlFor="slicer-date-mode">
            <Select id="slicer-date-mode" value={slicer.dateMode ?? "between"} onChange={(event) => set({ dateMode: event.target.value as DateMode })}>
              {DATE_MODES.map(([mode, label]) => (
                <option key={mode} value={mode}>
                  {label}
                </option>
              ))}
            </Select>
          </Field>
        )}
        {has(slicer.type, "multi") && (
          <Field label="Order" htmlFor="slicer-sort">
            <Select id="slicer-sort" value={slicer.sort ?? "asc"} onChange={(event) => set({ sort: event.target.value as "asc" | "desc" })}>
              <option value="asc">A to Z, lowest and oldest first</option>
              <option value="desc">Z to A, highest and latest first</option>
            </Select>
          </Field>
        )}
        {has(slicer.type, "multi") && (
          <Check checked={slicer.multi !== false} onChange={(multi) => set({ multi })}>
            Select several values
          </Check>
        )}
        {has(slicer.type, "selectAll") && slicer.multi !== false && (
          <Check checked={slicer.selectAll !== false} onChange={(selectAll) => set({ selectAll })}>
            Offer Select all
          </Check>
        )}
        {has(slicer.type, "search") && (
          <Check checked={slicer.search ?? false} onChange={(search) => set({ search })}>
            Search the values
          </Check>
        )}
        {has(slicer.type, "orientation") && (
          <Check checked={slicer.orientation === "vertical"} onChange={(upright) => set({ orientation: upright ? "vertical" : undefined })}>
            One under another
          </Check>
        )}
        <Check checked={slicer.showClear !== false} onChange={(showClear) => set({ showClear })}>
          Show Clear while something is selected
        </Check>
      </div>

      <div className={SECTION}>
        <p className="text-sm">
          <span className="font-medium">Starts with:</span> {starts ?? "nothing selected"}
        </p>
        <div className="flex flex-wrap gap-2">
          <Button
            disabled={now === undefined || JSON.stringify(now) === JSON.stringify(slicer.default)}
            title="Select something in the slicer on the page first. That is what the dashboard then opens with."
            onClick={() => set({ default: now })}
          >
            Start with what is selected now
          </Button>
          {slicer.default !== undefined && <Button onClick={() => set({ default: undefined })}>Start with nothing</Button>}
        </div>
      </div>

      {pages.length > 1 && (
        <div className={SECTION}>
          <Field label="It filters" htmlFor="slicer-scope">
            <Select
              id="slicer-scope"
              value={typeof scope === "object" ? "pages" : scope}
              onChange={(event) =>
                set({ scope: event.target.value === "pages" ? { pages: [item.page!] } : event.target.value === "dashboard" ? "dashboard" : undefined })
              }
            >
              <option value="page">The page it is on</option>
              <option value="dashboard">Every page</option>
              <option value="pages">Chosen pages</option>
            </Select>
          </Field>
          {typeof scope === "object" && (
            <fieldset className="space-y-1 pl-2">
              <legend className="sr-only">The pages it filters</legend>
              {pages.map((page) => (
                <Check
                  key={page.id}
                  checked={chosenPages.includes(page.id)}
                  disabled={chosenPages.length === 1 && chosenPages[0] === page.id}
                  onChange={(on) => set({ scope: { pages: pages.map((p) => p.id).filter((id) => (id === page.id ? on : chosenPages.includes(id))) } })}
                >
                  {page.title}
                </Check>
              ))}
            </fieldset>
          )}
          <fieldset className="space-y-1">
            <legend className="text-sm font-medium">Also show it on</legend>
            {pages
              .filter((page) => page.id !== item.page)
              .map((page) => {
                const there = copies.filter((copy) => copy.page === page.id).map((copy) => copy.id);
                return (
                  <Check
                    key={page.id}
                    checked={there.length > 0}
                    onChange={(on) => onSpec((current) => (on ? shareOn(current, item.id, page.id) : removeItems(current, there, catalog.of)))}
                  >
                    {page.title}
                  </Check>
                );
              })}
            <p className="text-xs text-zinc-500">Slicers on several pages share one selection.</p>
          </fieldset>
        </div>
      )}

      <div className="border-t border-zinc-200 pt-3 dark:border-zinc-800">
        <Button variant="danger" onClick={onRemove}>
          Remove this slicer
        </Button>
      </div>
    </div>
  );
}
