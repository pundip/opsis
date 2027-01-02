// The history of a table (ADR-051): for how long its earlier versions stay, looking at one,
// what differs between two, keeping one under a name, and bringing one back.
import { useId, useState } from "react";
import { ApiError } from "../../lib/api";
import { formatBytes, formatDateTime, formatNumber } from "../../lib/format";
import {
  type Difference, type History, type Rules, type Version, amount, askRules, differenceText, keyChoices, madeBy,
  rulesText, shown, useDifference, useHistory, useKeepVersion, useRestoreVersion, useSetRules,
} from "../../lib/versions";
import { Modal } from "../Sheet";
import { TableView } from "../table/TableView";
import { Badge, Button, Card, Empty, ErrorNote, Field, Input, ROW, Select, TD, TH } from "../ui";

interface Props {
  datasetId: string;
  name: string;
  label: string;
  /** The current version. */
  snapshotId: string | undefined;
  /** The columns by which the table's rows are told apart when it is loaded. */
  primaryKey: string[];
  /** While it refreshes, nothing can be brought back. */
  busy: boolean;
  timezone: string;
}

const FIELDS: [keyof Rules, string, string][] = [
  ["every", "Every version", "days"],
  ["daily", "The last one of each day", "days"],
  ["monthly", "The last one of each month", "months"],
];

function RulesForm({ datasetId, label, history }: { datasetId: string; label: string; history: History }) {
  const id = useId();
  const [draft, setDraft] = useState<Record<keyof Rules, string> | null>(null);
  const [on, setOn] = useState<boolean | null>(null);
  const [asking, setAsking] = useState<unknown>(null);
  const save = useSetRules(datasetId);
  const keeps = on ?? history.rules !== null;
  const stored = history.rules ?? history.suggested;
  const texts = draft ?? { every: String(stored.every), daily: String(stored.daily), monthly: String(stored.monthly) };
  const numbers = FIELDS.map(([name]) => amount(texts[name], history.most[name]));
  const valid = !keeps || (numbers.every((n) => n !== null) && numbers.some((n) => n! > 0));
  const rules = keeps ? ({ every: numbers[0], daily: numbers[1], monthly: numbers[2] } as Rules) : null;
  const now = history.rules;
  const unchanged = rules === null || now === null ? rules === now : FIELDS.every(([name]) => rules[name] === now[name]);

  async function store() {
    setAsking(null);
    try {
      const { goes } = await askRules(datasetId, rules);
      const which = goes === 1 ? "1 earlier version" : `${formatNumber(goes)} earlier versions`;
      if (goes > 0 && !window.confirm(`Delete ${which} of "${label}"? They cannot be brought back after that.`)) return;
    } catch (error) {
      setAsking(error);
      return;
    }
    save.mutate(rules, {
      onSuccess: () => {
        setDraft(null);
        setOn(null);
      },
    });
  }

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        void store();
      }}
    >
      <label className="flex items-center gap-2 text-sm font-medium">
        <input type="checkbox" checked={keeps} onChange={(event) => setOn(event.target.checked)} />
        Keep history
      </label>
      {keeps && (
        <div className="mt-3 flex flex-wrap items-end gap-3">
          {FIELDS.map(([name, text, unit], index) => (
            <div key={name} className="w-52">
              <Field
                label={`${text}, for how many ${unit}`}
                htmlFor={`${id}-${name}`}
                error={numbers[index] === null ? `A whole number from 0 to ${history.most[name]}.` : undefined}
              >
                <Input
                  id={`${id}-${name}`}
                  inputMode="numeric"
                  value={texts[name]}
                  onChange={(event) => setDraft({ ...texts, [name]: event.target.value })}
                />
              </Field>
            </div>
          ))}
        </div>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-3">
        <Button type="submit" variant="primary" busy={save.isPending} disabled={!valid || unchanged}>
          Save
        </Button>
        {keeps && !valid && numbers.every((n) => n !== null) && (
          <p className="text-xs text-zinc-500">Keep something, or switch history off.</p>
        )}
      </div>
      {(asking ?? save.error) != null && <ErrorNote error={asking ?? save.error} />}
    </form>
  );
}

function Cell({ before, after, changed }: { before: unknown; after: unknown; changed: boolean }) {
  if (!changed) return <>{shown(after ?? before)}</>;
  return (
    <>
      <del className="text-zinc-500">{shown(before) || "empty"}</del>{" "}
      <ins className="font-medium no-underline">{shown(after) || "empty"}</ins>
    </>
  );
}

const WHAT = { changed: "Changed", added: "New", removed: "Gone" } as const;
const TONE = { changed: "busy", added: "good", removed: "bad" } as const;

function DifferenceTable({ found }: { found: Difference }) {
  const count = found.added + found.removed + found.changed;
  return (
    <div className="mt-3">
      <p role="status" className="text-sm">
        {differenceText(found)}
        {found.rlsApplied && " Row-level security applies to you: only rows you may see are compared."}
      </p>
      {found.rows.length > 0 && (
        <>
          {found.rows.length < count && (
            <p className="mt-1 text-xs text-zinc-500">{formatNumber(found.rows.length)} of them are shown, up to 50 of each kind.</p>
          )}
          <div className="mt-2 max-h-96 overflow-auto rounded border border-zinc-200 dark:border-zinc-800" tabIndex={0} role="region" aria-label="Rows that differ">
            <table className="w-full">
              <thead>
                <tr>
                  <th className={TH}>Row</th>
                  {found.columns.map((column) => (
                    <th key={column.name} className={`${TH} normal-case`}>
                      {column.name}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {found.rows.map((row, index) => (
                  <tr key={index} className={ROW}>
                    <td className={TD}>
                      <Badge tone={TONE[row.what]}>{WHAT[row.what]}</Badge>
                    </td>
                    {found.columns.map((column, at) => (
                      <td key={column.name} className={`${TD} max-w-72 truncate whitespace-nowrap`}>
                        <Cell
                          before={row.before?.[at]}
                          after={row.after?.[at]}
                          changed={row.what === "changed" && shown(row.before?.[at]) !== shown(row.after?.[at])}
                        />
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}

function Compare({ datasetId, versions, choices, timezone }: {
  datasetId: string; versions: Version[]; choices: string[][]; timezone: string;
}) {
  const id = useId();
  const [chosen, setChosen] = useState<{ before: string; after: string }>({ before: "", after: "" });
  const [keyText, setKeyText] = useState<string | null>(null);
  const compare = useDifference(datasetId);
  const of = (version: string, otherwise: number) => versions.find((v) => v.id === version) ?? versions[otherwise]!;
  const after = of(chosen.after, 0);
  const before = of(chosen.before, 1);
  const key = choices.find((choice) => JSON.stringify(choice) === keyText) ?? choices[0]!;
  const say = (version: Version) =>
    `${formatDateTime(version.createdAt, timezone)}${version.current ? ", now" : ""}${version.keptAs ? `, ${version.keptAs}` : ""}`;

  return (
    <form
      className="border-t border-zinc-200 p-3 dark:border-zinc-800"
      onSubmit={(event) => {
        event.preventDefault();
        compare.mutate({ before: before.id, after: after.id, key });
      }}
    >
      <h3 className="text-sm font-semibold">Compare two versions</h3>
      <div className="mt-2 flex flex-wrap items-end gap-3">
        {(["before", "after"] as const).map((side) => (
          <div key={side} className="min-w-56">
            <Field label={side === "before" ? "From" : "To"} htmlFor={`${id}-${side}`}>
              <Select
                id={`${id}-${side}`}
                value={side === "before" ? before.id : after.id}
                onChange={(event) => setChosen({ before: before.id, after: after.id, [side]: event.target.value })}
              >
                {versions.map((version) => (
                  <option key={version.id} value={version.id}>
                    {say(version)}
                  </option>
                ))}
              </Select>
            </Field>
          </div>
        ))}
        <div className="min-w-56">
          <Field label="What tells rows apart" htmlFor={`${id}-key`}>
            <Select id={`${id}-key`} value={JSON.stringify(key)} onChange={(event) => setKeyText(event.target.value)}>
              {choices.map((choice) => (
                <option key={JSON.stringify(choice)} value={JSON.stringify(choice)}>
                  {choice.length ? choice.join(", ") : "All columns together"}
                </option>
              ))}
            </Select>
          </Field>
        </div>
        <Button type="submit" busy={compare.isPending} disabled={before.id === after.id}>
          Compare
        </Button>
      </div>
      {key.length === 0 && (
        <p className="mt-2 text-xs text-zinc-500">A row that changed then counts as one that is gone and one that is new.</p>
      )}
      {compare.error && <ErrorNote error={compare.error} />}
      {compare.data && !compare.isPending && <DifferenceTable found={compare.data} />}
    </form>
  );
}

const ACTION = "-my-1 -ml-3 whitespace-nowrap touch:my-0";

/** A version's name, and the field for a new one. */
function KeptAs({ datasetId, version }: { datasetId: string; version: Version }) {
  const [name, setName] = useState<string | null>(null);
  const keep = useKeepVersion(datasetId);
  if (name !== null) {
    return (
      <form
        className="flex flex-wrap gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          keep.mutate({ version: version.id, name }, { onSuccess: () => setName(null) });
        }}
      >
        <Input aria-label="Name of this version" autoFocus maxLength={100} value={name} className="w-44" onChange={(event) => setName(event.target.value)} />
        <Button type="submit" busy={keep.isPending} disabled={!name.trim()}>
          Keep
        </Button>
        <Button variant="ghost" onClick={() => setName(null)}>
          Cancel
        </Button>
        {keep.error && <ErrorNote error={keep.error} />}
      </form>
    );
  }
  if (version.keptAs === null) {
    return (
      <Button
        variant="ghost"
        className={ACTION}
        title="It stays under a name until you let it go, whatever the settings above say."
        onClick={() => setName("")}
      >
        Keep this one
      </Button>
    );
  }
  return (
    <>
      <span>{version.keptAs}</span>
      <Button
        variant="ghost"
        className={ACTION}
        busy={keep.isPending}
        title="The settings above then decide whether it stays."
        onClick={() => keep.mutate({ version: version.id, name: null })}
      >
        Let go
      </Button>
      {keep.error && <ErrorNote error={keep.error} />}
    </>
  );
}

/** The card's content, which the page of a transform has in a tab. */
export function HistoryPanel({ datasetId, name, label, snapshotId, primaryKey, busy, timezone }: Props) {
  const history = useHistory(datasetId, snapshotId);
  const restore = useRestoreVersion(datasetId);
  const [looking, setLooking] = useState<Version | null>(null);
  const title = useId();
  if (history.error instanceof ApiError) return <ErrorNote error={history.error} />;
  if (!history.data) return <Empty>Loading the versions...</Empty>;
  const { rules, newest, sqlName, versions, columns, sizeBytes, mayRestore } = history.data;
  const day = (version: Version) => formatDateTime(version.createdAt, timezone);

  function bringBack(version: Version) {
    const question =
      `Bring back the version of ${day(version)}, with ${formatNumber(version.rowCount)} rows? It becomes the newest ` +
      "version, and nothing is deleted. The next refresh replaces it with what the source has then.";
    if (window.confirm(question)) restore.mutate(version.id);
  }

  return (
    <>
      <div className="p-3">
        <p className="text-sm text-zinc-600 dark:text-zinc-400">
          Each time {name} is loaded, that makes a new version and leaves the one before as it was. Say here for how long
          earlier versions stay, to look at them, compare them or go back to one.
        </p>
        <p role="status" className="my-2 text-sm">
          {rules
            ? `On: ${rulesText(rules)}. The newest ${newest} always stay.`
            : `Off: the newest ${newest} versions stay, and those kept under a name.`}
          {versions.length > 1 && ` Earlier versions take ${formatBytes(sizeBytes)}.`}
          {sqlName && (
            <>
              {" "}
              SQL reads them as <code className="font-mono">{sqlName}</code>, with each day in{" "}
              <code className="font-mono">version_date</code>.
            </>
          )}
        </p>
        <RulesForm key={JSON.stringify(rules)} datasetId={datasetId} label={label} history={history.data} />
      </div>
      {versions.length === 0 ? (
        <Empty>No versions yet.</Empty>
      ) : (
        <div className="max-h-96 overflow-auto border-t border-zinc-200 dark:border-zinc-800" tabIndex={0} role="region" aria-label={`Versions of ${name}`}>
          <table className="w-full">
            <thead>
              <tr>
                <th className={TH}>Version</th>
                <th className={`${TH} text-right`}>Rows</th>
                <th className={`${TH} hidden text-right sm:table-cell`}>Size</th>
                <th className={`${TH} w-full`}>Kept as</th>
              </tr>
            </thead>
            <tbody>
              {versions.map((version) => (
                <tr key={version.id} className={ROW}>
                  <td className={TD}>
                    <span className="whitespace-nowrap">{day(version)}</span> {version.current && <Badge tone="good">Current</Badge>}
                    <span className="block text-xs text-zinc-500">{madeBy(version.mode)}</span>
                  </td>
                  <td className={`${TD} text-right tabular-nums`}>{formatNumber(version.rowCount)}</td>
                  <td className={`${TD} hidden text-right whitespace-nowrap tabular-nums sm:table-cell`}>{formatBytes(version.sizeBytes)}</td>
                  <td className={TD}>
                    <div className="flex flex-wrap items-baseline gap-x-5 gap-y-2 touch:gap-y-0">
                      <KeptAs datasetId={datasetId} version={version} />
                      {!version.current && (
                        <Button variant="ghost" className={ACTION} onClick={() => setLooking(version)}>
                          Look at it
                        </Button>
                      )}
                      {!version.current && mayRestore && (
                        <Button variant="ghost" className={ACTION} disabled={busy || restore.isPending} onClick={() => bringBack(version)}>
                          Bring back
                        </Button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {restore.error && (
        <div className="p-3">
          <ErrorNote error={restore.error} />
        </div>
      )}
      {versions.length > 1 && (
        <Compare datasetId={datasetId} versions={versions} choices={keyChoices(primaryKey, columns)} timezone={timezone} />
      )}
      {looking && (
        <Modal labelledBy={title} onClose={() => setLooking(null)} className="opsis-full">
          <div className="flex items-center justify-between gap-3 border-b border-zinc-200 px-4 py-3 dark:border-zinc-800">
            <h2 id={title} className="text-base font-semibold">
              {name} on {day(looking)}
            </h2>
            <Button onClick={() => setLooking(null)}>Close</Button>
          </div>
          <TableView datasetId={datasetId} version={looking.id} label={`Rows of ${name} on ${day(looking)}`} />
        </Modal>
      )}
    </>
  );
}

export function HistoryCard(props: Props) {
  return (
    <section aria-labelledby="history" className="mb-5">
      <h2 id="history" className="mb-2 text-base font-semibold">
        History
      </h2>
      <Card>
        <HistoryPanel {...props} />
      </Card>
    </section>
  );
}
