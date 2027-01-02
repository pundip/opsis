// SQL Lab (BUILD_BRIEF_V2 4.3): read-only queries over the datasets and transforms you
// may use, run as you (your row-level security applies), with your own history. A
// query can be saved as a transform. On by default locally, off on a server.
import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { AgentPanel } from "../components/sql/AgentPanel";
import { ResultGrid } from "../components/sql/ResultGrid";
import { SqlEditor } from "../components/sql/SqlEditor";
import { Button, Card, ErrorNote, Field, Input, PageHeader } from "../components/ui";
import { ApiError } from "../lib/api";
import type { AppConfig } from "../lib/config";
import { formatNumber, timeAgo } from "../lib/format";
import { useChartTheme } from "../lib/theme";
import {
  IDENTIFIER, type StepPreview, useForgetHistory, useRunSql, useSaveQueryAsTransform, useSqlHistory, useSqlSchema,
} from "../lib/transforms";

const DRAFT_KEY = "opsis.sqlLab.draft";

function SaveAsTransform({ sql, onClose }: { sql: string; onClose: () => void }) {
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [label, setLabel] = useState("");
  const save = useSaveQueryAsTransform();
  const problems = save.error instanceof ApiError ? save.error.details : [];
  const bad = name && !IDENTIFIER.test(name) ? "Lower-case letters, digits and underscores, starting with a letter." : problems.find((p) => p.path === "/name")?.message;
  return (
    <form
      aria-label="Save as transform"
      className="grid gap-3 rounded-md border border-zinc-200 p-3 md:grid-cols-[1fr_1fr_auto] dark:border-zinc-800"
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate({ name, label, sql }, { onSuccess: (saved) => navigate(`/transforms/${saved.id}`) });
      }}
    >
      <Field label="Name" htmlFor="lab-name" required error={bad} hint="Its name in SQL and the model.">
        <Input id="lab-name" maxLength={63} value={name} onChange={(e) => setName(e.target.value.trim())} />
      </Field>
      <Field label="Label" htmlFor="lab-label">
        <Input id="lab-label" maxLength={200} value={label} onChange={(e) => setLabel(e.target.value)} />
      </Field>
      <div className="flex items-end gap-2 pb-0.5">
        <Button type="submit" variant="primary" busy={save.isPending} disabled={!name || Boolean(bad)}>
          Save and build
        </Button>
        <Button variant="ghost" onClick={onClose}>
          Cancel
        </Button>
      </div>
      {save.error && !bad && (
        <div className="md:col-span-3">
          <ErrorNote error={save.error} />
        </div>
      )}
      <p className="text-xs text-zinc-500 md:col-span-3">
        A transform is built from every row of what it reads; row-level security then applies to everyone who reads it.
      </p>
    </form>
  );
}

export function SqlLab({ config }: { config: AppConfig }) {
  const dark = useChartTheme(undefined).mode === "dark";
  const [sql, setSql] = useState(() => window.sessionStorage.getItem(DRAFT_KEY) ?? "");
  const [result, setResult] = useState<StepPreview | null>(null);
  const [saving, setSaving] = useState(false);
  const [side, setSide] = useState<"tables" | "history" | "agent">("tables");
  const schema = useSqlSchema();
  const history = useSqlHistory();
  const forget = useForgetHistory();
  const run = useRunSql();
  const tables = useMemo(() => schema.data ?? [], [schema.data]);

  function change(text: string) {
    setSql(text);
    window.sessionStorage.setItem(DRAFT_KEY, text);
  }

  function execute() {
    if (!sql.trim()) return;
    run.mutate(sql, {
      onSuccess: setResult,
      onError: (error) =>
        setResult({ error: { kind: "request", title: "It did not run", message: error.message, line: null, column: null, dataFree: true } }),
    });
  }

  const error = result?.error ?? null;
  return (
    <div className="mx-auto max-w-7xl">
      <PageHeader
        title="SQL Lab"
        description={
          <>
            Read-only queries over the datasets and transforms you may use, run as you: your row-level security applies. At most{" "}
            {formatNumber(result?.limit ?? 1000)} rows come back.
          </>
        }
        actions={
          <Link to="/lineage" className="self-center text-sm text-brand underline">
            Lineage
          </Link>
        }
      />
      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <div className="min-w-0 space-y-4">
          <Card className="space-y-3 p-4">
            <SqlEditor
              value={sql}
              onChange={change}
              dark={dark}
              label="SQL"
              schema={tables}
              marker={error ? { line: error.line, column: error.column, message: error.message } : null}
              onRun={execute}
              height={260}
            />
            <div className="flex flex-wrap items-center gap-2">
              <Button variant="primary" busy={run.isPending} disabled={!sql.trim()} onClick={execute}>
                Run
              </Button>
              <Button disabled={!sql.trim()} onClick={() => setSaving(!saving)} aria-expanded={saving}>
                Save as transform
              </Button>
              <span className="text-xs text-zinc-500">Ctrl+Enter runs it. Only one SELECT, over tables by name.</span>
            </div>
            {saving && <SaveAsTransform sql={sql} onClose={() => setSaving(false)} />}
          </Card>

          {error && (
            <div role="alert" className="space-y-1 rounded-md border border-red-200 bg-red-50 p-3 text-sm dark:border-red-900 dark:bg-red-950">
              <p className="font-medium text-red-800 dark:text-red-300">
                {error.title}
                {error.line ? ` at line ${error.line}${error.column ? `, column ${error.column}` : ""}` : ""}
              </p>
              <p className="whitespace-pre-wrap text-red-800 dark:text-red-300">{error.message}</p>
              {config.features.assistant && (
                <Button className="mt-1" onClick={() => setSide("agent")}>
                  Ask the agent to fix it
                </Button>
              )}
            </div>
          )}
          {result && !error && result.columns && (
            <Card>
              <ResultGrid label="Results" result={result} height={460} />
              <p role="status" className="border-t border-zinc-200 px-3 py-2 text-xs text-zinc-500 dark:border-zinc-800">
                {formatNumber(result.rows?.length ?? 0)} {result.rows?.length === 1 ? "row" : "rows"}
                {result.elapsedMs !== undefined && ` in ${Math.round(result.elapsedMs)} ms`}.
                {result.truncated && ` Only the first ${formatNumber(result.limit ?? 0)} rows came back.`}
                {result.rlsApplied && " Row-level security applies to you: only rows you may see are counted."}
              </p>
            </Card>
          )}
        </div>

        <Card className="h-fit">
          <div role="tablist" aria-label="SQL Lab" className="flex gap-1 border-b border-zinc-200 px-2 pt-2 dark:border-zinc-800">
            {(
              [
                ["tables", "Tables"],
                ["history", "History"],
                ...(config.features.assistant ? [["agent", "Ask the agent"]] : []),
              ] as ["tables" | "history" | "agent", string][]
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={side === key}
                className={`rounded-t-md px-3 py-1.5 text-sm ${side === key ? "border border-b-0 border-zinc-200 bg-white font-medium dark:border-zinc-800 dark:bg-zinc-900" : "text-zinc-600 dark:text-zinc-400"}`}
                onClick={() => setSide(key)}
              >
                {label}
              </button>
            ))}
          </div>
          <div role="tabpanel" className="max-h-[36rem] overflow-auto p-3">
            {side === "tables" && (
              <>
                <ErrorNote error={schema.error} />
                <ul aria-label="Tables you may query" className="space-y-2 text-sm">
                  {tables.map((table) => (
                    <li key={table.name}>
                      <details>
                        <summary className="cursor-pointer">
                          <span className="font-mono">{table.name}</span>{" "}
                          <span className="text-xs text-zinc-500">{table.kind === "transform" ? "transform" : "dataset"}{table.hasData ? "" : ", no data yet"}</span>
                        </summary>
                        {table.raw && (
                          <p className="mt-1 ml-4 text-xs text-zinc-500">
                            <span className="font-mono">raw.{table.name}</span> has what its loads brought, as the source gave it.
                          </p>
                        )}
                        {table.history && (
                          <p className="mt-1 ml-4 text-xs text-zinc-500">
                            <span className="font-mono">history.{table.name}</span> has its rows as they were on each day that is kept.
                          </p>
                        )}
                        <ul className="mt-1 ml-4 space-y-0.5 text-xs">
                          {table.columns.map((column) => (
                            <li key={column.name}>
                              <span className="font-mono">{column.name}</span> <span className="text-zinc-500">{column.type}</span>
                            </li>
                          ))}
                        </ul>
                      </details>
                    </li>
                  ))}
                  {tables.length === 0 && !schema.isPending && <li className="text-zinc-500">No tables you may query yet.</li>}
                </ul>
              </>
            )}
            {side === "history" && (
              <>
                <ErrorNote error={history.error ?? forget.error} />
                <ul aria-label="Your recent queries" className="space-y-2">
                  {history.data?.map((entry) => (
                    <li key={entry.id} className="rounded-md border border-zinc-200 p-2 text-xs dark:border-zinc-800">
                      <button type="button" className="block w-full text-left" title="Put it in the editor" onClick={() => change(entry.sql)}>
                        <code className="line-clamp-3 font-mono whitespace-pre-wrap">{entry.sql}</code>
                      </button>
                      <div className="mt-1 flex items-center justify-between text-zinc-500">
                        <span>
                          {timeAgo(entry.ranAt)},{" "}
                          {entry.error ? <span className="text-red-700 dark:text-red-400">failed</span> : `${formatNumber(entry.rowCount ?? 0)} rows`}
                        </span>
                        <button type="button" className="rounded px-1 hover:bg-zinc-100 dark:hover:bg-zinc-800" aria-label="Forget this query" onClick={() => forget.mutate(entry.id)}>
                          ×
                        </button>
                      </div>
                    </li>
                  ))}
                  {history.data?.length === 0 && <li className="text-sm text-zinc-500">Queries you run show here. Only you see them.</li>}
                </ul>
                {Boolean(history.data?.length) && (
                  <Button variant="ghost" className="mt-2" onClick={() => window.confirm("Forget every query in your history?") && forget.mutate(null)}>
                    Forget them all
                  </Button>
                )}
              </>
            )}
            {side === "agent" && <AgentPanel where="sql_lab" sql={sql} error={error} onUse={change} />}
          </div>
        </Card>
      </div>
    </div>
  );
}
