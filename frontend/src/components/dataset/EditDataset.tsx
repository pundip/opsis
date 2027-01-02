// Changing a dataset after it was made: its table, columns, refresh mode, cursor and label.
// What a change does is shown before it is made: whether every row is loaded again, and which
// columns go, with what uses them. Its name stays, as dashboards and SQL know it by that.
import { type ReactNode, useState } from "react";
import { ApiError } from "../../lib/api";
import {
  type ChangePlan, type Dataset, type RefreshMode, type Stream, useChangeDataset, usePlanChange, useStreams,
} from "../../lib/data";
import { type DatasetDraft, changeOf, draftOf, keepText, usesText } from "../../lib/datasets";
import { formatNumber } from "../../lib/format";
import { Button, Card, ErrorNote, Field, Input, Select } from "../ui";

export const MODE_LABELS: Record<RefreshMode, string> = {
  full: "Full: replace everything each time",
  append: "Append: add rows newer than the cursor",
  merge: "Merge: add new rows and update changed ones",
};
const MODES: RefreshMode[] = ["full", "append", "merge"];

interface PickProps {
  legend: string;
  names: string[];
  chosen: string[];
  /** Always part of it: the cursor and the key. */
  fixed?: string[];
  onChange: (names: string[]) => void;
  hint?: ReactNode;
  error?: string;
}

/** Columns to tick, in the table's own order. */
function PickColumns({ legend, names, chosen, fixed = [], onChange, hint, error }: PickProps) {
  return (
    <fieldset>
      <legend className="mb-1 text-sm font-medium">{legend}</legend>
      <div className="flex max-h-48 flex-wrap gap-x-4 gap-y-1 overflow-auto">
        {names.map((name) => (
          <label key={name} className="flex items-center gap-1.5 text-sm touch:min-h-11">
            <input
              type="checkbox"
              checked={chosen.includes(name) || fixed.includes(name)}
              disabled={fixed.includes(name)}
              onChange={(event) =>
                onChange(names.filter((other) => (other === name ? event.target.checked : chosen.includes(other))))
              }
            />
            {name}
          </label>
        ))}
      </div>
      {(error ?? hint) && (
        <p role={error ? "alert" : undefined} className={`mt-1 text-xs ${error ? "text-red-700 dark:text-red-400" : "text-zinc-500"}`}>
          {error ?? hint}
        </p>
      )}
    </fieldset>
  );
}

/** Of a merge: whether the rows go that the source deleted. */
export function DeletedField({ id, checked, onChange }: { id: string; checked: boolean; onChange: (checked: boolean) => void }) {
  return (
    <div>
      <label htmlFor={id} className="flex items-center gap-2 text-sm font-medium touch:min-h-11">
        <input id={id} type="checkbox" checked={checked} onChange={(event) => onChange(event.target.checked)} />
        Remove rows that were deleted in the source
      </label>
      <p className="mt-1 text-xs text-zinc-500">
        Each refresh then also reads the key of every row in the source, to see which ones are gone. Salesforce lists what
        it deleted, so there it takes no time. Without this, deleted rows stay until the next full load.
      </p>
    </div>
  );
}

const LOADS: Record<ChangePlan["load"], string> = {
  none: "No rows are loaded again.",
  full: "Every row is loaded again from the source. Until that is done, the table stays as it is.",
  script: "The script runs from the beginning, and fills every table of it again. Until that is done, they stay as they are.",
};

/** What the change does, before it is made. */
function PlanNote({ plan, mode, removes }: { plan: ChangePlan; mode: RefreshMode; removes: boolean }) {
  const used = plan.columnsGone.filter((gone) => gone.uses.length || gone.hidden);
  return (
    <div
      role="status"
      aria-label="What the change does"
      className={`space-y-1 rounded-md border p-3 text-sm ${
        used.length
          ? "border-amber-300 bg-amber-50 dark:border-amber-900 dark:bg-amber-950/40"
          : "border-sky-300 bg-sky-50 dark:border-sky-900 dark:bg-sky-950/40"
      }`}
    >
      <p>{LOADS[plan.load]}</p>
      {plan.columnsGone.length > 0 && <p>Columns that go: {plan.columnsGone.map((gone) => gone.column).join(", ")}.</p>}
      {used.length > 0 && (
        <ul className="list-disc pl-5">
          {used.map((gone) => (
            <li key={gone.column}>
              <strong>{gone.column}</strong> is used by {usesText(gone)}. That stops working.
            </li>
          ))}
        </ul>
      )}
      {plan.columnsNew.length > 0 && <p>New columns: {plan.columnsNew.join(", ")}.</p>}
      {plan.changes.includes("removeDeleted") && (
        <p>{removes ? "The next refresh removes the rows that are gone from the source." : "Rows that are deleted in the source stay in the table."}</p>
      )}
      {plan.changes.includes("rawKeep") && <p>Raw data: {keepText(mode, plan.rawKeep).toLowerCase()}.</p>}
    </div>
  );
}

export function EditDataset({ dataset, onDone }: { dataset: Dataset; onDone: () => void }) {
  const script = dataset.connectorId === "script";
  const streams = useStreams(script ? null : dataset.connectionId);
  const [draft, setDraft] = useState<DatasetDraft>(() => draftOf(dataset));
  const plan = usePlanChange(dataset.id);
  const save = useChangeDataset(dataset.id);
  const change = changeOf(dataset, draft);
  const fields = Object.keys(change);
  const onlyLabel = fields.length === 1 && fields[0] === "label";
  const failed = plan.error ?? save.error;
  const details = failed instanceof ApiError ? failed.details : [];
  const problem = (path: string) => details.find((d) => d.path === path)?.message;
  const beside = ["/label", "/refreshMode", "/cursorField", "/primaryKey", "/columns"]; // shown at their fields

  const stream = streams.data?.find((s) => s.name === draft.stream);
  const columns = script ? (dataset.snapshot?.columns ?? []).map((c) => c.name) : (stream?.columns ?? []).map((c) => c.name);
  const modes = script ? MODES : (stream?.supportedModes ?? [dataset.refreshMode]);
  const merge = draft.refreshMode === "merge";
  const needed = draft.refreshMode === "full" ? [] : [...(draft.cursorField ? [draft.cursorField] : []), ...(merge ? draft.primaryKey : [])];

  /** Anything that changes makes what was said about the change out of date. */
  function edit(next: Partial<DatasetDraft>) {
    setDraft((current) => ({ ...current, ...next }));
    plan.reset();
    save.reset();
  }

  function pickTable(next: Stream) {
    const mode = next.supportedModes.includes(draft.refreshMode) ? draft.refreshMode : "full";
    const cursor = draft.cursorField && next.cursorCandidates.includes(draft.cursorField) ? draft.cursorField : (next.cursorCandidates[0] ?? null);
    edit({ stream: next.name, columns: null, refreshMode: mode, cursorField: mode === "full" ? null : cursor, primaryKey: next.primaryKey });
  }

  function pickMode(mode: RefreshMode) {
    const cursor = draft.cursorField ?? stream?.cursorCandidates[0] ?? null;
    const key = draft.primaryKey.length ? draft.primaryKey : (stream?.primaryKey ?? []);
    edit({ refreshMode: mode, cursorField: mode === "full" || script ? null : cursor, primaryKey: key });
  }

  return (
    <Card className="mb-5 p-4">
      <h2 className="mb-4 text-base font-semibold">Edit the dataset</h2>
      <form
        aria-label="Edit the dataset"
        className="grid max-w-xl gap-4"
        onSubmit={(event) => {
          event.preventDefault();
          if (onlyLabel || plan.data) save.mutate(change, { onSuccess: onDone });
          else plan.mutate(change);
        }}
      >
        <Field
          label="Display name"
          htmlFor="edit-label"
          error={problem("/label")}
          hint={
            <>
              Its name in SQL and dashboards stays <span className="font-mono">{dataset.name}</span>.
            </>
          }
        >
          <Input id="edit-label" value={draft.label} maxLength={200} onChange={(event) => edit({ label: event.target.value })} />
        </Field>
        {!script && (
          <>
            <ErrorNote error={streams.error} />
            <Field label="Table" htmlFor="edit-stream" hint={streams.isFetching ? "Reading the list of tables..." : undefined}>
              <Select
                id="edit-stream"
                value={draft.stream}
                disabled={!streams.data}
                onChange={(event) => {
                  const next = streams.data?.find((s) => s.name === event.target.value);
                  if (next) pickTable(next);
                }}
              >
                {streams.data && !stream && <option value={draft.stream}>{draft.stream} (not in the source any more)</option>}
                {!streams.data && <option value={draft.stream}>{draft.stream}</option>}
                {streams.data?.map((s) => (
                  <option key={s.name} value={s.name}>
                    {s.label}
                    {s.rowCountEstimate !== null ? ` (about ${formatNumber(s.rowCountEstimate)} rows)` : ""}
                  </option>
                ))}
              </Select>
            </Field>
          </>
        )}
        {!script && stream && (
          <>
            <Field label="Columns" htmlFor="edit-columns" error={draft.columns === null ? problem("/columns") : undefined}>
              <Select
                id="edit-columns"
                value={draft.columns === null ? "all" : "some"}
                onChange={(event) => edit({ columns: event.target.value === "all" ? null : columns })}
              >
                <option value="all">All of them, also those that the source gets later</option>
                <option value="some">Only the ones that I choose</option>
              </Select>
            </Field>
            {draft.columns !== null && (
              <PickColumns
                legend="Columns to load"
                names={columns}
                chosen={draft.columns}
                fixed={needed}
                onChange={(names) => edit({ columns: names })}
                hint={needed.length ? "The cursor and the key are always loaded." : undefined}
                error={problem("/columns")}
              />
            )}
          </>
        )}
        {(script || stream) && (
          <Field label={script ? "What a run does" : "Refresh mode"} htmlFor="edit-mode" error={problem("/refreshMode")}>
            <Select id="edit-mode" value={draft.refreshMode} onChange={(event) => pickMode(event.target.value as RefreshMode)}>
              {modes.map((mode) => (
                <option key={mode} value={mode}>
                  {script && mode === "append" ? "Append: add the rows that a run saves" : MODE_LABELS[mode]}
                </option>
              ))}
            </Select>
          </Field>
        )}
        {!script && stream && draft.refreshMode !== "full" && (
          <Field
            label="Cursor column"
            htmlFor="edit-cursor"
            error={problem("/cursorField")}
            hint={merge ? "A column that increases whenever a row changes." : "A column that only increases, such as an id or a created date."}
          >
            <Select id="edit-cursor" value={draft.cursorField ?? ""} onChange={(event) => edit({ cursorField: event.target.value })}>
              {stream.cursorCandidates.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </Select>
          </Field>
        )}
        {(script || stream) && merge && (
          <PickColumns
            legend="Key"
            names={columns}
            chosen={draft.primaryKey}
            onChange={(names) => edit({ primaryKey: names })}
            hint="The columns that together tell one row from another, such as an id."
            error={problem("/primaryKey")}
          />
        )}
        {!script && stream && merge && (
          <DeletedField id="edit-deleted" checked={draft.removeDeleted} onChange={(removeDeleted) => edit({ removeDeleted })} />
        )}
        {plan.data && <PlanNote plan={plan.data} mode={draft.refreshMode} removes={merge && draft.removeDeleted} />}
        <ErrorNote error={details.some((d) => d.path && beside.includes(d.path)) ? null : failed} />
        <div className="flex gap-2">
          <Button type="submit" variant="primary" busy={plan.isPending || save.isPending} disabled={fields.length === 0}>
            {onlyLabel ? "Save" : !plan.data ? "See what changes" : plan.data.load === "none" ? "Save" : "Save and load again"}
          </Button>
          <Button variant="ghost" onClick={onDone}>
            Cancel
          </Button>
        </div>
      </form>
    </Card>
  );
}
