// The fields of a visual: its dataset, the fields to choose from, and a well for each of its
// roles. In the editor's panel, and in the playground for imported visuals.
import { useState } from "react";
import { type Binding, type Item, type Manifest, bindingAxis, bindingField, bindingGrain } from "../../lib/dashboard";
import { type Field as ModelField, GRAIN_LABELS, type Grain } from "../../lib/semantic";
import { Field, Select } from "../ui";

const short = (ref: string) => ref.split(".")[1]?.replace(/_/g, " ") ?? ref;

export function fieldLabel(fields: ModelField[], ref: string): string {
  return fields.find((f) => f.ref === ref)?.label ?? short(ref);
}

interface Props {
  item: Item;
  manifest: Manifest;
  /** The table it reads, and that table's fields with those it reaches. */
  dataset: string | undefined;
  datasets: string[];
  fields: ModelField[];
  onChange: (item: Item) => void;
}

export function FieldWells({ item, manifest, dataset, datasets, fields, onChange }: Props) {
  // Drag and drop: a field from the list (from undefined) or from another role.
  const [dragging, setDragging] = useState<{ ref: string; from?: string } | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const roles = Object.entries(manifest.roles);
  type Rule = (typeof roles)[number][1];
  const bindings = item.bindings ?? {};
  const boundRefs = Object.values(bindings).flat().map(bindingField);
  const setAll = (all: Record<string, Binding[]>) => {
    const still = new Set(Object.values(all).flat().map(bindingField));
    onChange({ ...item, bindings: all, sort: item.sort?.filter((s) => still.has(s.field)) });
  };
  const setBindings = (role: string, next: Binding[]) => setAll({ ...bindings, [role]: next });
  const hasGrain = Object.values(bindings).flat().some((b) => bindingGrain(b));
  const fits = (rule: Rule, field: ModelField) =>
    (field.kind === "dimension" || (field.kind === "measure" && field.dataset === dataset)) &&
    (rule.kind === "any" || rule.kind === field.kind) &&
    (!rule.types || field.kind !== "dimension" || rule.types.includes(field.type));
  // A date on a chart starts grouped by month; a table shows each value, and so does an
  // imported visual: most of those that show dates are made for days.
  const firstEntry = (field: ModelField): Binding => {
    const grain =
      field.type === "time" && item.visual !== "table" && !manifest.package && !hasGrain
        ? field.grains?.includes("month")
          ? "month"
          : field.grains?.[0]
        : undefined;
    return grain ? { field: field.ref, grain } : field.ref;
  };
  /** Add a field to a role, or move it there from the role it was dragged from. */
  const place = (role: string, rule: Rule, field: ModelField, from?: string) => {
    const target = bindings[role] ?? [];
    if (from === role || target.length >= rule.max || !fits(rule, field)) return;
    if (!from) {
      setBindings(role, [...target, firstEntry(field)]);
      return;
    }
    const moved = (bindings[from] ?? []).find((e) => bindingField(e) === field.ref) ?? field.ref;
    // A right-hand axis only means something in a role that has axes.
    const entry: Binding =
      typeof moved === "string" || rule.axis || !moved.axis ? moved : moved.grain ? { field: moved.field, grain: moved.grain } : moved.field;
    setAll({ ...bindings, [from]: (bindings[from] ?? []).filter((e) => bindingField(e) !== field.ref), [role]: [...target, entry] });
  };
  const dragged = dragging ? fields.find((f) => f.ref === dragging.ref) : undefined;
  const endDrag = () => {
    setDragging(null);
    setOver(null);
  };
  const palette = fields.filter(
    (f) => (f.kind === "dimension" || (f.kind === "measure" && f.dataset === dataset)) && !boundRefs.includes(f.ref),
  );

  return (
    <>
      <Field label="Dataset" htmlFor="item-dataset">
        <Select
          id="item-dataset"
          value={dataset ?? ""}
          onChange={(e) => onChange({ ...item, dataset: e.target.value || undefined, bindings: {}, sort: undefined, filters: undefined, segments: undefined })}
        >
          <option value="">Choose a dataset</option>
          {datasets.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </Select>
      </Field>
      {dataset && palette.length > 0 && (
        <div>
          <p id="fields-hint" className="mb-1 text-xs text-zinc-500">
            Drag a field into a role below, or choose it under Add a field.
          </p>
          <ul aria-label="Fields" aria-describedby="fields-hint" className="flex max-h-40 flex-wrap gap-1 overflow-auto">
            {palette.map((field) => (
              <li
                key={field.ref}
                draggable
                title={field.several ? `${field.ref}: a row can have several of these` : field.ref}
                onDragStart={(event) => {
                  event.dataTransfer.setData("text/plain", field.ref);
                  event.dataTransfer.effectAllowed = "copy";
                  setDragging({ ref: field.ref });
                }}
                onDragEnd={endDrag}
                className={`cursor-grab rounded border px-1.5 py-0.5 text-xs ${
                  field.kind === "measure"
                    ? "border-sky-300 bg-sky-50 dark:border-sky-800 dark:bg-sky-950/40"
                    : "border-zinc-300 bg-white dark:border-zinc-700 dark:bg-zinc-900"
                }`}
              >
                {field.label}
                {field.dataset !== dataset ? ` (${field.dataset})` : ""}
              </li>
            ))}
          </ul>
        </div>
      )}
      {dataset &&
        roles.map(([role, rule]) => {
          const entries = bindings[role] ?? [];
          const eligible = fields.filter((f) => !boundRefs.includes(f.ref) && fits(rule, f));
          const count = rule.min === rule.max ? `${rule.min}` : `${rule.min} to ${rule.max}`;
          const accepts = dragged !== undefined && dragging?.from !== role && entries.length < rule.max && fits(rule, dragged);
          return (
            <fieldset
              key={role}
              data-role={role}
              className={`rounded-md ${over === role ? "outline outline-2 outline-brand" : accepts ? "outline-1 outline-dashed outline-zinc-400" : ""}`}
              onDragOver={(event) => {
                if (!accepts) return;
                event.preventDefault();
                event.dataTransfer.dropEffect = dragging?.from ? "move" : "copy";
                if (over !== role) setOver(role);
              }}
              onDragLeave={(event) => {
                if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOver((now) => (now === role ? null : now));
              }}
              onDrop={(event) => {
                event.preventDefault();
                if (dragged && accepts) place(role, rule, dragged, dragging?.from);
                endDrag();
              }}
            >
              <legend className="mb-1 text-sm font-medium">
                {rule.label ?? role} <span className="font-normal text-zinc-500">({count})</span>
              </legend>
              <ul className="space-y-1">
                {entries.map((entry, index) => {
                  const ref = bindingField(entry);
                  const field = fields.find((f) => f.ref === ref);
                  const replace = (next: Binding) => setBindings(role, entries.map((e, i) => (i === index ? next : e)));
                  return (
                    <li
                      key={ref}
                      draggable
                      title={`${ref}: drag it to another role to move it`}
                      onDragStart={(event) => {
                        event.dataTransfer.setData("text/plain", ref);
                        event.dataTransfer.effectAllowed = "move";
                        setDragging({ ref, from: role });
                      }}
                      onDragEnd={endDrag}
                      className="flex cursor-grab items-center gap-1 rounded-md bg-zinc-100 px-2 py-1 text-sm dark:bg-zinc-800"
                    >
                      <span className="mr-auto truncate">{fieldLabel(fields, ref)}</span>
                      {field?.type === "time" && item.visual !== "table" && (
                        <select
                          aria-label={`Group ${fieldLabel(fields, ref)} by`}
                          className="rounded border border-zinc-300 bg-transparent text-xs dark:border-zinc-600"
                          value={bindingGrain(entry) ?? ""}
                          onChange={(e) => replace(e.target.value ? { field: ref, grain: e.target.value as Grain } : ref)}
                        >
                          <option value="">Each value</option>
                          {(field.grains ?? []).map((grain) => (
                            <option key={grain} value={grain}>
                              {GRAIN_LABELS[grain]}
                            </option>
                          ))}
                        </select>
                      )}
                      {rule.axis && (
                        <select
                          aria-label={`Value axis for ${fieldLabel(fields, ref)}`}
                          title="Which value axis this measure is drawn against. Use the right axis for a measure in a different unit, such as a count next to an amount."
                          className="rounded border border-zinc-300 bg-transparent text-xs dark:border-zinc-600"
                          value={bindingAxis(entry)}
                          onChange={(e) => replace(e.target.value === "right" ? { field: ref, axis: "right" } : ref)}
                        >
                          <option value="left">Left axis</option>
                          <option value="right">Right axis</option>
                        </select>
                      )}
                      <button
                        type="button"
                        aria-label={`Remove ${fieldLabel(fields, ref)}`}
                        className="px-1 text-zinc-500 hover:text-red-700"
                        onClick={() => setBindings(role, entries.filter((_, i) => i !== index))}
                      >
                        ×
                      </button>
                    </li>
                  );
                })}
              </ul>
              {entries.length < rule.max && (
                <Select
                  aria-label={`Add a field to ${rule.label ?? role}`}
                  className="mt-1"
                  value=""
                  onChange={(event) => {
                    const field = fields.find((f) => f.ref === event.target.value);
                    if (field) place(role, rule, field);
                  }}
                >
                  <option value="">Add a field...</option>
                  {eligible.map((f) => (
                    <option key={f.ref} value={f.ref}>
                      {f.label}
                      {f.dataset !== dataset ? ` (${f.dataset})` : ""}
                      {f.kind === "measure" ? " · measure" : ""}
                    </option>
                  ))}
                </Select>
              )}
            </fieldset>
          );
        })}
    </>
  );
}
