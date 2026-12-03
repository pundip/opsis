// The quick actions of the Table view: each writes one transform step of readable SQL
// over prev, which can then be edited like any step (BUILD_BRIEF_V2 4.1, 4.2).
import { useState } from "react";
import { errorText } from "../../lib/api";
import { type QuickAction, type QuickActionType, isNumeric } from "../../lib/transforms";
import { Button, Input, Select } from "../ui";
import type { GridColumn } from "./DataGrid";

const ACTIONS: [QuickActionType, string][] = [
  ["rename", "Rename"],
  ["change_type", "Change type"],
  ["hide", "Hide"],
  ["remove", "Remove columns"],
  ["split", "Split"],
  ["trim", "Trim spaces"],
  ["replace_values", "Replace values"],
  ["fill_nulls", "Fill empty values"],
];
const TYPES = ["string", "integer", "float", "decimal", "boolean", "date", "timestamp"];
const NAME = /^[A-Za-z_][A-Za-z0-9_]{0,62}$/;

interface Props {
  column: GridColumn;
  columns: GridColumn[];
  /** Writes the step; a refusal comes back as an error to show. */
  onAction: (action: QuickAction) => Promise<void>;
  /** What applying an action does here, in a few words. */
  hint: string;
}

export function QuickActions({ column, columns, onAction, hint }: Props) {
  const [chosen, setChosen] = useState<QuickActionType | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [to, setTo] = useState("");
  const [type, setType] = useState("string");
  const [format, setFormat] = useState("");
  const [removed, setRemoved] = useState<string[]>([column.name]);
  const [delimiter, setDelimiter] = useState(",");
  const [parts, setParts] = useState(2);
  const [from, setFrom] = useState("");
  const [fromEmpty, setFromEmpty] = useState(false);
  const [toEmpty, setToEmpty] = useState(false);
  const typed = (text: string) => (isNumeric(column.type) && text.trim() !== "" ? Number(text) : text);

  function choose(action: QuickActionType) {
    setChosen(chosen === action ? null : action);
    setError(null);
    setTo(action === "rename" ? column.name : "");
    setRemoved([column.name]);
  }

  async function apply(action: QuickAction) {
    setBusy(true);
    setError(null);
    try {
      await onAction(action);
      setChosen(null);
    } catch (problem) {
      setError(errorText(problem));
    } finally {
      setBusy(false);
    }
  }

  const id = `qa-${column.name}`;
  let form: React.ReactNode = null;
  if (chosen === "rename") {
    const bad = to && !NAME.test(to) ? "Letters, digits and underscores, starting with a letter." : null;
    form = (
      <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); void apply({ type: "rename", column: column.name, to }); }}>
        <label htmlFor={`${id}-to`} className="block text-xs font-medium">New name</label>
        <Input id={`${id}-to`} value={to} maxLength={63} onChange={(e) => setTo(e.target.value.trim())} />
        {bad && <p className="text-xs text-red-700 dark:text-red-400">{bad}</p>}
        <Button type="submit" variant="primary" busy={busy} disabled={!to || Boolean(bad) || to === column.name}>Add the step</Button>
      </form>
    );
  } else if (chosen === "change_type") {
    form = (
      <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); void apply({ type: "change_type", column: column.name, to: type, ...(format && (type === "date" || type === "timestamp") ? { format } : {}) }); }}>
        <label htmlFor={`${id}-type`} className="block text-xs font-medium">New type</label>
        <Select id={`${id}-type`} value={type} onChange={(e) => setType(e.target.value)}>
          {TYPES.map((t) => (
            <option key={t} value={t}>{t}</option>
          ))}
        </Select>
        {(type === "date" || type === "timestamp") && (
          <>
            <label htmlFor={`${id}-format`} className="block text-xs font-medium">Written as (optional)</label>
            <Input id={`${id}-format`} value={format} placeholder="%d/%m/%Y" onChange={(e) => setFormat(e.target.value)} />
          </>
        )}
        <p className="text-xs text-zinc-500">Values that do not fit the new type become empty (NULL).</p>
        <Button type="submit" variant="primary" busy={busy}>Add the step</Button>
      </form>
    );
  } else if (chosen === "remove") {
    form = (
      <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); void apply({ type: "remove", columns: removed }); }}>
        <fieldset className="max-h-40 space-y-1 overflow-auto">
          <legend className="text-xs font-medium">Columns to remove</legend>
          {columns.map((c) => (
            <label key={c.name} className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={removed.includes(c.name)}
                onChange={() => setRemoved(removed.includes(c.name) ? removed.filter((r) => r !== c.name) : [...removed, c.name])}
              />
              {c.name}
            </label>
          ))}
        </fieldset>
        <Button type="submit" variant="primary" busy={busy} disabled={removed.length === 0 || removed.length >= columns.length}>Add the step</Button>
      </form>
    );
  } else if (chosen === "split") {
    form = (
      <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); void apply({ type: "split", column: column.name, delimiter, parts }); }}>
        <div className="grid grid-cols-2 gap-2">
          <div>
            <label htmlFor={`${id}-delimiter`} className="block text-xs font-medium">At</label>
            <Input id={`${id}-delimiter`} value={delimiter} maxLength={10} onChange={(e) => setDelimiter(e.target.value)} />
          </div>
          <div>
            <label htmlFor={`${id}-parts`} className="block text-xs font-medium">Into parts</label>
            <Input id={`${id}-parts`} type="number" min={2} max={10} value={parts} onChange={(e) => setParts(Math.min(10, Math.max(2, Number(e.target.value) || 2)))} />
          </div>
        </div>
        <p className="text-xs text-zinc-500">Adds {column.name}_1 to {column.name}_{parts}, keeping {column.name}.</p>
        <Button type="submit" variant="primary" busy={busy} disabled={!delimiter}>Add the step</Button>
      </form>
    );
  } else if (chosen === "replace_values") {
    form = (
      <form
        className="space-y-2"
        onSubmit={(e) => { e.preventDefault(); void apply({ type: "replace_values", column: column.name, from: fromEmpty ? null : typed(from), to: toEmpty ? null : typed(to) }); }}
      >
        <label htmlFor={`${id}-from`} className="block text-xs font-medium">Replace</label>
        <Input id={`${id}-from`} value={from} disabled={fromEmpty} onChange={(e) => setFrom(e.target.value)} />
        <label className="flex items-center gap-2 text-xs">
          <input type="checkbox" checked={fromEmpty} onChange={(e) => setFromEmpty(e.target.checked)} /> Empty values (NULL)
        </label>
        <label htmlFor={`${id}-with`} className="block text-xs font-medium">With</label>
        <Input id={`${id}-with`} value={to} disabled={toEmpty} onChange={(e) => setTo(e.target.value)} />
        <label className="flex items-center gap-2 text-xs">
          <input type="checkbox" checked={toEmpty} onChange={(e) => setToEmpty(e.target.checked)} /> Empty (NULL)
        </label>
        <Button type="submit" variant="primary" busy={busy}>Add the step</Button>
      </form>
    );
  } else if (chosen === "fill_nulls") {
    form = (
      <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); void apply({ type: "fill_nulls", column: column.name, value: typed(to) }); }}>
        <label htmlFor={`${id}-fill`} className="block text-xs font-medium">Fill empty values with</label>
        <Input id={`${id}-fill`} value={to} onChange={(e) => setTo(e.target.value)} />
        <Button type="submit" variant="primary" busy={busy} disabled={to === ""}>Add the step</Button>
      </form>
    );
  }

  return (
    <section aria-label={`Quick actions on ${column.name}`} className="space-y-2">
      <h3 className="text-sm font-semibold">Quick actions</h3>
      <p className="text-xs text-zinc-500">{hint}</p>
      <div className="flex flex-wrap gap-1">
        {ACTIONS.map(([action, label]) =>
          action === "hide" || action === "trim" ? (
            <Button
              key={action}
              variant="secondary"
              className="px-2 py-1 text-xs"
              busy={busy && chosen === null}
              disabled={action === "trim" && column.type !== "string"}
              title={action === "trim" && column.type !== "string" ? "Only text has spaces to trim." : undefined}
              onClick={() => void apply({ type: action, column: column.name })}
            >
              {label}
            </Button>
          ) : (
            <Button key={action} variant={chosen === action ? "primary" : "secondary"} className="px-2 py-1 text-xs" aria-expanded={chosen === action} onClick={() => choose(action)}>
              {label}
            </Button>
          ),
        )}
      </div>
      {form && <div className="rounded-md border border-zinc-200 p-2 dark:border-zinc-800">{form}</div>}
      {error && (
        <p role="alert" className="text-xs text-red-700 dark:text-red-400">
          {error}
        </p>
      )}
    </section>
  );
}
