// The raw data that a dataset keeps (ADR-049): the rows as the source gave them. How much of it
// is kept, what there is, and making the table again from it.
import { useState } from "react";
import {
  type Dataset, type RefreshMode, isActive, useChangeDataset, usePlanChange, useRebuildDataset,
} from "../../lib/data";
import { KEEP_ALL, keepChoices, loadText, usesText } from "../../lib/datasets";
import { formatBytes, formatDateTime, formatNumber } from "../../lib/format";
import { Button, Card, ErrorNote, Field, ROW, Select, TD, TH } from "../ui";

interface KeepProps {
  id: string;
  mode: RefreshMode;
  value: number;
  onChange: (value: number) => void;
  hint?: string;
}

export function KeepField({ id, mode, value, onChange, hint }: KeepProps) {
  return (
    <Field label="Raw data" htmlFor={id} hint={hint}>
      <Select id={id} value={value} onChange={(event) => onChange(Number(event.target.value))}>
        {keepChoices(mode, value).map((choice) => (
          <option key={choice.value} value={choice.value}>
            {choice.label}
          </option>
        ))}
      </Select>
    </Field>
  );
}

const fewer = (a: number, b: number) => a !== KEEP_ALL && (b === KEEP_ALL || a < b);

/** What there is, in a sentence or two. */
function Stand({ dataset }: { dataset: Dataset }) {
  const raw = dataset.raw!;
  if (raw.count > 0) {
    return (
      <>
        {formatBytes(raw.sizeBytes)} in {formatNumber(raw.count)} load{raw.count === 1 ? "" : "s"}.
        {raw.canRebuild
          ? raw.sqlName && (
              <>
                {" "}
                SQL reads the rows as <code className="font-mono">{raw.sqlName}</code>.
              </>
            )
          : dataset.snapshot?.mode === "restored"
            ? " The table is an earlier version now, which was not made from them. The next refresh makes one that is."
            : " They are from before the dataset was changed, so its table cannot be made from them."}
      </>
    );
  }
  if (raw.keep === 0) return <>None is kept.</>;
  if (dataset.refreshMode === "full") return <>None yet: it is kept from the next refresh on.</>;
  return (
    <>
      None yet: it starts with the next full load. Full rebuild makes one now. Rows that the source no longer has are
      then gone from the table too.
    </>
  );
}

export function RawDataCard({ dataset, timezone }: { dataset: Dataset; timezone: string }) {
  const raw = dataset.raw;
  const [chosen, setChosen] = useState<number | null>(null);
  const plan = usePlanChange(dataset.id);
  const save = useChangeDataset(dataset.id);
  const rebuild = useRebuildDataset(dataset.id);
  if (!raw) return null;
  const busy = isActive(dataset.lastJob);
  const keep = chosen ?? raw.keep;

  async function store() {
    if (keep === 0 && raw!.count > 0) {
      const found = await plan.mutateAsync({ rawKeep: 0 }).catch(() => null); // the page shows the error
      if (!found) return;
      const readers = found.rawUsedBy ? usesText(found.rawUsedBy) : "";
      const warning = readers ? ` It is read by ${readers}, which cannot be built without it.` : "";
      if (!window.confirm(`Delete the ${formatBytes(found.rawDeleted)} of raw data of "${dataset.label}"?${warning}`)) return;
    }
    save.mutate({ rawKeep: keep }, { onSuccess: () => setChosen(null) });
  }

  return (
    <section aria-labelledby="raw-data" className="mb-5">
      <h2 id="raw-data" className="mb-2 text-base font-semibold">
        Raw data
      </h2>
      <Card className="p-3">
        <p className="text-sm text-zinc-600 dark:text-zinc-400">
          What each load brought, as the source gave it. From it the table can be made again with other column types, or
          read by a transform, without asking the source again.
        </p>
        <p role="status" className="mt-2 text-sm">
          <Stand dataset={dataset} />
        </p>
        <div className="mt-3 flex flex-wrap items-end gap-2">
          <div className="min-w-64">
            <KeepField id="raw-keep" mode={dataset.refreshMode} value={keep} onChange={setChosen} />
          </div>
          <Button
            variant="primary"
            busy={save.isPending || plan.isPending}
            disabled={keep === raw.keep || busy}
            onClick={() => void store()}
          >
            Save
          </Button>
          <Button
            busy={rebuild.isPending}
            disabled={busy || !raw.canRebuild}
            title="Clean the raw data again and replace the table with the result. The source is not asked."
            onClick={() => rebuild.mutate()}
          >
            Make the table again
          </Button>
        </div>
        {keep !== raw.keep && (
          <p className="mt-2 text-xs text-zinc-500">
            {fewer(keep, raw.keep)
              ? "What is kept beyond that is deleted when you save."
              : "Each load takes disk space, about as much as the table."}
          </p>
        )}
        <div className="mt-2">
          <ErrorNote error={plan.error ?? save.error ?? rebuild.error} />
        </div>
        {raw.loads.length > 0 && (
          <details className="mt-2 text-sm">
            <summary className="cursor-pointer">
              {raw.count > raw.loads.length ? `The newest ${raw.loads.length} loads` : "The loads"}
            </summary>
            <div className="overflow-x-auto">
              <table className="mt-1 w-full" aria-label="Loads whose raw data is kept">
                <thead>
                  <tr>
                    <th className={TH}>Loaded</th>
                    <th className={TH}>What it did</th>
                    <th className={`${TH} text-right`}>Rows</th>
                    <th className={`${TH} text-right`}>Size</th>
                  </tr>
                </thead>
                <tbody>
                  {raw.loads.map((load) => (
                    <tr key={load.id} className={ROW}>
                      <td className={TD}>{formatDateTime(load.createdAt, timezone)}</td>
                      <td className={TD}>
                        {loadText(load)}
                        {load.used && <span className="block text-xs text-zinc-500">the table is made from it</span>}
                      </td>
                      <td className={`${TD} text-right tabular-nums`}>{formatNumber(load.rowCount)}</td>
                      <td className={`${TD} text-right tabular-nums`}>{formatBytes(load.sizeBytes)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        )}
      </Card>
    </section>
  );
}
