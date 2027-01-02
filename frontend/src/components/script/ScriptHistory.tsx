// The runs of a script with their logs, and the versions of its code.
import { useState } from "react";
import { formatDateTime, formatDuration, formatNumber, timeAgo } from "../../lib/format";
import {
  type ScriptActions, type ScriptRun, active, useScriptRun, useScriptRuns, useScriptVersion, useScriptVersions,
} from "../../lib/scripts";
import { Badge, Button, Card, Empty, ErrorNote, ROW, StatusBadge, TD, TH } from "../ui";
import { ScriptLog, ScriptProblem } from "./ScriptOutput";

const LEFT = { missing: "not saved by this run", unchanged: "nothing new", deleted: "deleted" };

function RunDetail({ script, run, actions }: { script: string; run: string; actions: ScriptActions }) {
  const found = useScriptRun(script, run);
  if (!found.data) return <ErrorNote error={found.error} />;
  const going = active(found.data);
  return (
    <div className="grid grid-cols-1 gap-3">
      <ScriptProblem error={found.data.error} />
      {found.data.tables.length > 0 && (
        <ul className="text-sm">
          {found.data.tables.map((table) => (
            <li key={table.datasetId}>
              <span className="font-mono text-xs">{table.table}</span> into {table.dataset}:{" "}
              {table.note ? LEFT[table.note] : `${formatNumber(table.given ?? 0)} saved, ${formatNumber(table.rowCount ?? 0)} rows now`}
            </li>
          ))}
        </ul>
      )}
      {found.data.status !== "queued" && <ScriptLog text={found.data.log} label="Output of the run" />}
      {going && (
        <Button className="justify-self-start" busy={actions.stop.isPending || found.data.stopping} onClick={() => actions.stop.mutate(run)}>
          {found.data.stopping ? "Stopping" : "Stop"}
        </Button>
      )}
      <ErrorNote error={actions.stop.error} />
    </div>
  );
}

interface RunsProps {
  script: string;
  timezone: string;
  actions: ScriptActions;
  open: string | null;
  onOpen: (run: string | null) => void;
}

export function ScriptRuns({ script, timezone, actions, open, onOpen }: RunsProps) {
  const runs = useScriptRuns(script);
  if (runs.isError) return <ErrorNote error={runs.error} />;
  if (!runs.data?.length) return <Card><Empty>It has not run yet.</Empty></Card>;
  const row = (run: ScriptRun) => (
    <tr key={run.id} className={ROW}>
      <td className={TD}>
        <StatusBadge status={run.status} />
        {run.fromStart && <span className="ml-1 text-xs text-zinc-500">from the beginning</span>}
      </td>
      <td className={TD}>
        <span title={timeAgo(run.createdAt)}>{formatDateTime(run.createdAt, timezone)}</span>
        <span className="block text-xs text-zinc-500">{run.scheduled ? "on schedule" : ""}</span>
      </td>
      <td className={`${TD} tabular-nums`}>{run.seconds === null ? "" : formatDuration(run.seconds)}</td>
      <td className={`${TD} tabular-nums phone:hidden`}>{run.version || ""}</td>
      <td className={`${TD} text-right`}>
        <Button variant="ghost" aria-expanded={open === run.id} onClick={() => onOpen(open === run.id ? null : run.id)}>
          {open === run.id ? "Hide" : "Show"}
        </Button>
      </td>
    </tr>
  );
  return (
    <Card>
      <table className="w-full">
        <thead>
          <tr>
            <th className={TH}>Status</th>
            <th className={TH}>Started</th>
            <th className={TH}>Took</th>
            <th className={`${TH} phone:hidden`}>Version</th>
            <th className={TH}>
              <span className="sr-only">Details</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {runs.data.flatMap((run) =>
            open === run.id
              ? [
                  row(run),
                  <tr key={`${run.id}-open`}>
                    <td colSpan={5} className="px-3 pb-3">
                      <RunDetail script={script} run={run.id} actions={actions} />
                    </td>
                  </tr>,
                ]
              : [row(run)],
          )}
        </tbody>
      </table>
    </Card>
  );
}

export function ScriptVersions({ script, version, timezone, actions }: { script: string; version: number; timezone: string; actions: ScriptActions }) {
  const versions = useScriptVersions(script, version);
  const [shown, setShown] = useState<number | null>(null);
  const old = useScriptVersion(script, shown);
  return (
    <Card>
      <ErrorNote error={versions.error ?? actions.restore.error} />
      <ul className="divide-y divide-zinc-200 dark:divide-zinc-800">
        {versions.data?.map((entry) => (
          <li key={entry.version} className="px-4 py-2 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <span>Version {entry.version}</span>
              {entry.current && <Badge tone="good">Current</Badge>}
              <span className="text-xs text-zinc-500">
                {formatDateTime(entry.createdAt, timezone)}
                {entry.author && `, ${entry.author}`}
                {entry.note && `: ${entry.note}`}
              </span>
              <span className="ml-auto flex gap-1">
                <Button
                  variant="ghost"
                  aria-expanded={shown === entry.version}
                  aria-label={`${shown === entry.version ? "Hide" : "Show"} version ${entry.version}`}
                  onClick={() => setShown(shown === entry.version ? null : entry.version)}
                >
                  {shown === entry.version ? "Hide" : "Show"}
                </Button>
                {!entry.current && (
                  <Button
                    variant="ghost"
                    aria-label={`Use version ${entry.version} again`}
                    busy={actions.restore.isPending}
                    onClick={() => actions.restore.mutate(entry.version)}
                  >
                    Use again
                  </Button>
                )}
              </span>
            </div>
            {shown === entry.version && old.data && (
              <pre tabIndex={0} aria-label={`Code of version ${entry.version}`} className="mt-2 max-h-72 overflow-auto rounded-md bg-zinc-100 p-3 font-mono text-xs dark:bg-zinc-950">
                {old.data.packages.length > 0 && `# Packages: ${old.data.packages.join(", ")}\n`}
                {old.data.code}
              </pre>
            )}
          </li>
        ))}
      </ul>
    </Card>
  );
}
