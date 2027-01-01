// The editor's side panels: the selected visual, filters, dashboard settings and history.
import { useState } from "react";
import { ApiError } from "../../lib/api";
import {
  type FilterControl,
  type FilterType,
  type Item,
  type Page,
  type Spec,
  bindingField,
  defaultConfig,
  newId,
  useDashboardVersion,
  useDashboardVersions,
  useRestoreDashboard,
} from "../../lib/dashboard";
import { countChanges, diffLines, withContext } from "../../lib/diff";
import { authorOf, timeAgo } from "../../lib/format";
import { isSlicer } from "../../lib/interactions";
import { usedIds } from "../../lib/pages";
import { type Field as ModelField, RELATIVE_RANGES } from "../../lib/semantic";
import { compareVersions, useCatalog, withVisual } from "../../visuals/catalog";
import { ConfigForm } from "../ConfigForm";
import { Badge, Button, ErrorNote, Field, Input, Select } from "../ui";
import { FieldWells, fieldLabel } from "./FieldWells";
import { itemName } from "./itemName";
import { missingVisual } from "./ItemFrame";
import { PageField } from "./PageField";

const SECTION = "border-t border-zinc-200 pt-3 dark:border-zinc-800";

// ---- the selected visual --------------------------------------------------------------

interface ItemPanelProps {
  item: Item;
  pages: Page[];
  /** The table it reads, and that table's fields with those it reaches. */
  dataset: string | undefined;
  datasets: string[];
  fields: ModelField[];
  onChange: (item: Item) => void;
  onPage: (page: string) => void;
  onRemove: () => void;
}

export function ItemPanel({ item, pages, dataset, datasets, fields, onChange, onPage, onRemove }: ItemPanelProps) {
  const catalog = useCatalog();
  const manifest = catalog.of(item);
  if (!manifest) {
    return (
      <div className="space-y-3">
        <p className="text-sm text-red-700 dark:text-red-400">{missingVisual(item)}</p>
        <Button variant="danger" onClick={onRemove}>
          Remove this visual
        </Button>
      </div>
    );
  }
  const newer = catalog
    .versions(item.visual)
    .filter((other) => other.package?.enabled && compareVersions(other.version, manifest.version) > 0)
    .at(-1);
  const hasData = Object.keys(manifest.roles).length > 0;
  const boundRefs = Object.values(item.bindings ?? {}).flat().map(bindingField);

  return (
    <div className="space-y-3">
      <Field label="Visual" htmlFor="item-visual">
        <Select
          id="item-visual"
          value={item.visual}
          onChange={(event) => {
            const next = catalog.of({ visual: event.target.value });
            if (next) onChange(withVisual(item, next));
          }}
        >
          {catalog.builtIn.map((visual) => (
            <option key={visual.id} value={visual.id}>
              {visual.name}
            </option>
          ))}
          {(catalog.imported.length > 0 || manifest.package) && (
            <optgroup label="Imported">
              {catalog.imported.map((visual) => (
                <option key={visual.id} value={visual.id}>
                  {visual.name}
                </option>
              ))}
              {manifest.package && !catalog.imported.some((visual) => visual.id === manifest.id) && <option value={manifest.id}>{manifest.name}</option>}
            </optgroup>
          )}
        </Select>
        <p className="mt-1 text-xs text-zinc-500">{manifest.description}</p>
        {manifest.package && (
          <p className="mt-1 text-xs text-zinc-500">
            Imported: version {manifest.version}, by {manifest.author}.{" "}
            {newer && (
              <button type="button" className="text-brand underline" onClick={() => onChange(withVisual(item, newer))}>
                Use version {newer.version}
              </button>
            )}
          </p>
        )}
      </Field>
      <Field label="Title" htmlFor="item-title" hint={`Leave empty to use the ${manifest.package ? "visual's name" : "measure names"}.`}>
        <Input id="item-title" value={item.title ?? ""} onChange={(e) => onChange({ ...item, title: e.target.value || undefined })} />
      </Field>
      <PageField pages={pages} page={item.page} onPage={onPage} />

      {hasData && (
        <div className={`${SECTION} space-y-3`}>
          <FieldWells item={item} manifest={manifest} dataset={dataset} datasets={datasets} fields={fields} onChange={onChange} />
          {dataset && (
            <div className="grid grid-cols-2 gap-2">
              <Field label="Sort by" htmlFor="item-sort">
                <Select
                  id="item-sort"
                  value={item.sort?.[0] ? `${item.sort[0].field}|${item.sort[0].dir ?? "asc"}` : ""}
                  onChange={(e) => {
                    const [field, dir] = e.target.value.split("|");
                    onChange({ ...item, sort: field ? [{ field, dir: dir as "asc" | "desc" }] : undefined });
                  }}
                >
                  <option value="">Default order</option>
                  {boundRefs.flatMap((ref) => [
                    <option key={`${ref}|desc`} value={`${ref}|desc`}>
                      {fieldLabel(fields, ref)}, high to low
                    </option>,
                    <option key={`${ref}|asc`} value={`${ref}|asc`}>
                      {fieldLabel(fields, ref)}, low to high
                    </option>,
                  ])}
                </Select>
              </Field>
              <Field label="Row limit" htmlFor="item-limit">
                <Input
                  id="item-limit"
                  type="number"
                  min={1}
                  max={10000}
                  placeholder="1000"
                  value={item.limit ?? ""}
                  onChange={(e) => onChange({ ...item, limit: e.target.value ? Math.max(1, Math.min(10000, Number(e.target.value))) : undefined })}
                />
              </Field>
            </div>
          )}
        </div>
      )}

      <div className={SECTION}>
        <h3 className="mb-2 text-sm font-medium">Options</h3>
        <ConfigForm
          key={`${item.id}-${item.visual}`}
          schema={manifest.configSchema}
          // With the defaults: the form would add them itself, and that would count as an edit.
          value={{ ...defaultConfig(manifest), ...item.config }}
          onChange={(config) => onChange({ ...item, config })}
          idPrefix={`cfg-${item.id}`}
        />
      </div>
      <div className={SECTION}>
        <Button variant="danger" onClick={onRemove}>
          Remove this visual
        </Button>
      </div>
    </div>
  );
}

// ---- filters ------------------------------------------------------------------------------

interface FiltersPanelProps {
  spec: Spec;
  fields: ModelField[]; // dimensions of every dataset the dashboard uses
  onChange: (filters: FilterControl[]) => void;
}

const TYPE_LABELS: Record<FilterType, string> = {
  multiSelect: "Pick several",
  select: "Pick one",
  search: "Search text",
  dateRange: "Date range",
};

export function FiltersPanel({ spec, fields, onChange }: FiltersPanelProps) {
  const filters = spec.filters ?? [];
  const dimensions = fields.filter((f) => f.kind === "dimension");
  const update = (index: number, patch: Partial<FilterControl>) =>
    onChange(filters.map((f, i) => (i === index ? { ...f, ...patch } : f)));
  const typeFor = (ref: string, wanted: FilterType): FilterType => {
    const isTime = dimensions.find((f) => f.ref === ref)?.type === "time";
    if (isTime) return "dateRange";
    return wanted === "dateRange" ? "multiSelect" : wanted;
  };
  const pages = spec.pages ?? [];
  const catalog = useCatalog();
  // What shows no data, such as text, has nothing to filter.
  const items = spec.items.filter((item) => isSlicer(item) || Object.keys(catalog.of(item)?.roles ?? {}).length > 0);
  const byPage = pages.length > 1 ? pages.map((page) => ({ title: page.title, items: items.filter((i) => i.page === page.id) })) : [{ title: "", items }];
  return (
    <div className="space-y-3">
      <p className="text-xs text-zinc-500">
        These filters are above the dashboard, on every page. Each one filters what the model relates to its field. For a filter on the page itself, add a slicer.
      </p>
      {filters.map((filter, index) => {
        const isTime = dimensions.find((f) => f.ref === filter.field)?.type === "time";
        return (
          <fieldset key={filter.id} className="space-y-2 rounded-md border border-zinc-200 p-2 dark:border-zinc-800">
            <legend className="px-1 text-xs text-zinc-500">{filter.id}</legend>
            <Field label="Field" htmlFor={`f-field-${filter.id}`}>
              <Select
                id={`f-field-${filter.id}`}
                value={filter.field}
                onChange={(e) => update(index, { field: e.target.value, type: typeFor(e.target.value, filter.type), default: undefined })}
              >
                {dimensions.map((f) => (
                  <option key={f.ref} value={f.ref}>
                    {f.label} ({f.dataset})
                  </option>
                ))}
              </Select>
            </Field>
            <div className="grid grid-cols-2 gap-2">
              <Field label="Label" htmlFor={`f-label-${filter.id}`}>
                <Input id={`f-label-${filter.id}`} value={filter.label ?? ""} onChange={(e) => update(index, { label: e.target.value || undefined })} />
              </Field>
              <Field label="Control" htmlFor={`f-type-${filter.id}`}>
                <Select
                  id={`f-type-${filter.id}`}
                  value={filter.type}
                  disabled={isTime}
                  onChange={(e) => update(index, { type: e.target.value as FilterType, default: undefined })}
                >
                  {(isTime ? ["dateRange"] : ["multiSelect", "select", "search"]).map((type) => (
                    <option key={type} value={type}>
                      {TYPE_LABELS[type as FilterType]}
                    </option>
                  ))}
                </Select>
              </Field>
            </div>
            {filter.type === "dateRange" && (
              <Field label="Starts as" htmlFor={`f-default-${filter.id}`}>
                <Select
                  id={`f-default-${filter.id}`}
                  value={(filter.default as { relative?: string } | undefined)?.relative ?? ""}
                  onChange={(e) => update(index, { default: e.target.value ? { relative: e.target.value } : undefined })}
                >
                  {RELATIVE_RANGES.map(([key, label]) => (
                    <option key={key} value={key}>
                      {label}
                    </option>
                  ))}
                </Select>
              </Field>
            )}
            <Field label="Applies to" htmlFor={`f-targets-${filter.id}`}>
              <Select
                id={`f-targets-${filter.id}`}
                value={filter.targets ? "chosen" : ""}
                onChange={(e) => update(index, { targets: e.target.value ? items.map((i) => i.id) : undefined })}
              >
                <option value="">Everything it can filter</option>
                <option value="chosen">Only what is chosen here</option>
              </Select>
            </Field>
            {filter.targets && (
              <fieldset className="max-h-48 space-y-1 overflow-auto pl-2">
                <legend className="sr-only">What {filter.label ?? filter.id} applies to</legend>
                {byPage.map((page) => (
                  <div key={page.title}>
                    {page.title && page.items.length > 0 && <p className="text-xs text-zinc-500">{page.title}</p>}
                    {page.items.map((target) => (
                      <label key={target.id} className="flex items-center gap-2 text-sm">
                        <input
                          type="checkbox"
                          checked={filter.targets!.includes(target.id)}
                          onChange={(e) =>
                            update(index, {
                              targets: e.target.checked ? [...filter.targets!, target.id] : filter.targets!.filter((id) => id !== target.id),
                            })
                          }
                        />
                        <span className="truncate">{itemName(target, catalog)}</span>
                      </label>
                    ))}
                  </div>
                ))}
              </fieldset>
            )}
            <Button variant="ghost" onClick={() => onChange(filters.filter((_, i) => i !== index))}>
              Remove filter
            </Button>
          </fieldset>
        );
      })}
      <Button
        disabled={dimensions.length === 0}
        title={dimensions.length === 0 ? "Add a visual with a dataset first" : undefined}
        onClick={() => {
          const first = dimensions[0]!;
          const id = newId("f", usedIds(spec));
          onChange([...filters, { id, type: first.type === "time" ? "dateRange" : "multiSelect", field: first.ref }]);
        }}
      >
        Add a filter
      </Button>
    </div>
  );
}

// ---- dashboard settings -----------------------------------------------------------------------

export function SettingsPanel({ spec, onChange }: { spec: Spec; onChange: (spec: Spec) => void }) {
  return (
    <div className="space-y-3">
      <Field label="Title" htmlFor="d-title" required>
        <Input id="d-title" value={spec.title} maxLength={200} onChange={(e) => onChange({ ...spec, title: e.target.value })} />
      </Field>
      <Field label="Description" htmlFor="d-description">
        <Input id="d-description" value={spec.description ?? ""} onChange={(e) => onChange({ ...spec, description: e.target.value || undefined })} />
      </Field>
      <Field label="Colour mode" htmlFor="d-mode" hint="Auto follows each viewer's system setting.">
        <Select
          id="d-mode"
          value={spec.theme?.mode ?? "auto"}
          onChange={(e) => onChange({ ...spec, theme: { ...spec.theme, mode: e.target.value as "auto" | "light" | "dark" } })}
        >
          <option value="auto">Auto</option>
          <option value="light">Light</option>
          <option value="dark">Dark</option>
        </Select>
      </Field>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={spec.interactions?.crossFilter ?? false}
          onChange={(e) => onChange({ ...spec, interactions: { ...spec.interactions, crossFilter: e.target.checked } })}
        />
        Clicking a value in one visual filters the others on its page
      </label>
    </div>
  );
}

// ---- history ----------------------------------------------------------------------------------

interface HistoryPanelProps {
  dashboardId: string;
  present: Spec;
  dirty: boolean;
  onRestored: (spec: Spec) => void;
}

export function HistoryPanel({ dashboardId, present, dirty, onRestored }: HistoryPanelProps) {
  const versions = useDashboardVersions(dashboardId);
  const restore = useRestoreDashboard(dashboardId);
  const [selected, setSelected] = useState<number | null>(null);
  const chosen = useDashboardVersion(dashboardId, selected);
  const lines = chosen.data
    ? diffLines(JSON.stringify(chosen.data.spec, null, 2), JSON.stringify(present, null, 2))
    : [];
  const changes = countChanges(lines);
  const details = restore.error instanceof ApiError ? restore.error.details : [];
  return (
    <div className="space-y-3">
      <ErrorNote error={versions.error ?? restore.error} />
      {details.map((d) => (
        <p key={d.path + d.message} className="text-xs text-red-700 dark:text-red-400">
          <code>{d.path}</code> {d.message}
        </p>
      ))}
      <ul className="divide-y divide-zinc-200 dark:divide-zinc-800">
        {versions.data?.map((version) => (
          <li key={version.version} className="py-1.5 text-sm">
            <button
              type="button"
              aria-pressed={selected === version.version}
              className={`w-full rounded px-1 text-left ${selected === version.version ? "bg-zinc-200/70 dark:bg-zinc-800" : "hover:bg-zinc-100 dark:hover:bg-zinc-800/60"}`}
              onClick={() => setSelected(selected === version.version ? null : version.version)}
            >
              <span className="font-medium">Version {version.version}</span>{" "}
              {version.current && <Badge>Latest saved</Badge>} {version.published && <Badge tone="good">Published</Badge>}
              <span className="block text-xs text-zinc-500">
                {authorOf(version)}, {timeAgo(version.createdAt)}
                {version.message && `: ${version.message}`}
              </span>
            </button>
          </li>
        ))}
      </ul>
      {selected !== null && chosen.data && (
        <div>
          <p className="mb-1 text-xs text-zinc-600 dark:text-zinc-400" role="status">
            From version {selected} to what you see now: {changes.added} line{changes.added === 1 ? "" : "s"} added,{" "}
            {changes.removed} removed.
          </p>
          {changes.added + changes.removed > 0 && (
            <pre className="max-h-72 overflow-auto rounded-md bg-zinc-100 p-2 font-mono text-[11px] leading-4 dark:bg-zinc-950" aria-label={`Changes since version ${selected}`}>
              {withContext(lines).map((line, index) =>
                line === "gap" ? (
                  <span key={index} className="block text-zinc-400">
                    {"  ..."}
                  </span>
                ) : (
                  <span
                    key={index}
                    className={`block whitespace-pre-wrap ${line.kind === "added" ? "bg-emerald-100 text-emerald-900 dark:bg-emerald-950 dark:text-emerald-200" : line.kind === "removed" ? "bg-red-100 text-red-900 dark:bg-red-950 dark:text-red-200" : ""}`}
                  >
                    {line.kind === "added" ? "+ " : line.kind === "removed" ? "- " : "  "}
                    {line.text}
                  </span>
                ),
              )}
            </pre>
          )}
          <Button
            className="mt-2"
            busy={restore.isPending}
            disabled={dirty}
            title={dirty ? "Save or undo your changes first" : undefined}
            onClick={() => restore.mutate(selected, { onSuccess: (saved) => { onRestored(saved.spec); setSelected(null); } })}
          >
            Restore version {selected}
          </Button>
          {dirty && <p className="mt-1 text-xs text-zinc-500">Save or undo your changes before restoring.</p>}
        </div>
      )}
    </div>
  );
}
