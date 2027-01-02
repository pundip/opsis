// The tables of a script, and the datasets that hold them.
import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiError } from "../../lib/api";
import { type RefreshMode, useDatasets } from "../../lib/data";
import { formatNumber, timeAgo } from "../../lib/format";
import { type KnownTable, type ScriptActions, datasetNameFor } from "../../lib/scripts";
import { Button, Empty, ErrorNote, Field, Input, Select } from "../ui";

const MODES: { value: RefreshMode; label: string; short: string; hint: string }[] = [
  { value: "full", label: "Replace all rows", short: "replaced by each run", hint: "The dataset holds what the last run saved." },
  { value: "append", label: "Add rows", short: "each run adds rows", hint: "The rows of each run are added to those already there." },
  {
    value: "merge",
    label: "Update by key",
    short: "updated by key",
    hint: "A row takes the place of the one with the same key. Others are added.",
  },
];

interface FormProps {
  table: KnownTable;
  actions: ScriptActions;
  onDone: () => void;
}

function NewDataset({ table, actions, onDone }: FormProps) {
  const datasets = useDatasets();
  const suggested = datasetNameFor(table.name, datasets.data?.map((d) => d.name) ?? []);
  const [name, setName] = useState<string | null>(null);
  const [label, setLabel] = useState(table.name);
  const [mode, setMode] = useState<RefreshMode>("full");
  const [key, setKey] = useState<string[]>([]);
  const create = actions.addDataset;
  const details = create.error instanceof ApiError ? create.error.details : [];
  const problem = (path: string) => details.find((d) => d.path === path)?.message;
  const id = `script-table-${table.name}`;

  return (
    <form
      aria-label={`Dataset for ${table.name}`}
      className="mt-2 grid max-w-xl gap-3 rounded-md border border-zinc-200 p-3 dark:border-zinc-800"
      onSubmit={(event) => {
        event.preventDefault();
        create.mutate({ table: table.name, name: name ?? suggested, label, refreshMode: mode, primaryKey: mode === "merge" ? key : [] }, { onSuccess: onDone });
      }}
    >
      <Field label="Dataset name" htmlFor={`${id}-name`} required error={problem("/name")} hint="Used in queries. Lower-case letters, digits and underscores.">
        <Input id={`${id}-name`} value={name ?? suggested} required onChange={(event) => setName(event.target.value)} />
      </Field>
      <Field label="Display name" htmlFor={`${id}-label`}>
        <Input id={`${id}-label`} value={label} onChange={(event) => setLabel(event.target.value)} />
      </Field>
      <Field label="What a run does" htmlFor={`${id}-mode`} error={problem("/refreshMode")} hint={MODES.find((m) => m.value === mode)?.hint}>
        <Select id={`${id}-mode`} value={mode} onChange={(event) => setMode(event.target.value as RefreshMode)}>
          {MODES.map((m) => (
            <option key={m.value} value={m.value}>
              {m.label}
            </option>
          ))}
        </Select>
      </Field>
      {mode === "merge" && (
        <fieldset>
          <legend className="mb-1 text-sm font-medium">
            Key<span className="text-red-600 dark:text-red-400"> *</span>
          </legend>
          <div className="flex max-h-40 flex-wrap gap-x-4 gap-y-1 overflow-auto">
            {table.columns.map((column) => (
              <label key={column} className="flex items-center gap-1.5 text-sm touch:min-h-11">
                <input
                  type="checkbox"
                  checked={key.includes(column)}
                  onChange={(event) => setKey(event.target.checked ? [...key, column] : key.filter((k) => k !== column))}
                />
                {column}
              </label>
            ))}
          </div>
          <p className={`mt-1 text-xs ${problem("/primaryKey") ? "text-red-700 dark:text-red-400" : "text-zinc-500"}`}>
            {problem("/primaryKey") ?? "The columns that together tell one row from another, such as an id."}
          </p>
        </fieldset>
      )}
      <ErrorNote error={details.length ? null : create.error} />
      <div className="flex gap-2">
        <Button type="submit" variant="primary" busy={create.isPending} disabled={mode === "merge" && key.length === 0}>
          Create dataset
        </Button>
        <Button variant="ghost" onClick={onDone}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

export function ScriptTables({ tables, saved, actions }: { tables: KnownTable[]; saved: boolean; actions: ScriptActions }) {
  const [open, setOpen] = useState<string | null>(null);
  if (tables.length === 0) return <Empty>Test the script to see the tables that it saves.</Empty>;
  return (
    <ul className="divide-y divide-zinc-200 dark:divide-zinc-800">
      {tables.map((table) => (
        <li key={table.name} className="px-4 py-3">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-sm">{table.name}</span>
            <span className="text-xs text-zinc-500">{table.columns.length > 0 && `${formatNumber(table.columns.length)} columns`}</span>
            {open !== table.name && (
              <Button className="ml-auto" disabled={!saved} title={saved ? undefined : "Save the script first"} onClick={() => setOpen(table.name)}>
                {table.datasets.length ? "Another dataset" : "Make a dataset"}
              </Button>
            )}
          </div>
          {table.datasets.map((dataset) => (
            <p key={dataset.id} className="mt-1 text-sm">
              <Link to={`/datasets/${dataset.id}`} className="text-brand underline">
                {dataset.label}
              </Link>{" "}
              <span className="text-xs text-zinc-500">
                {MODES.find((m) => m.value === dataset.refreshMode)?.short}
                {dataset.primaryKey.length > 0 && ` (${dataset.primaryKey.join(", ")})`}.{" "}
                {dataset.rowCount === null
                  ? "Empty until the script runs."
                  : `${formatNumber(dataset.rowCount)} rows, loaded ${timeAgo(dataset.loadedAt ?? "")}.`}
              </span>
            </p>
          ))}
          {open === table.name && <NewDataset table={table} actions={actions} onDone={() => setOpen(null)} />}
        </li>
      ))}
    </ul>
  );
}
