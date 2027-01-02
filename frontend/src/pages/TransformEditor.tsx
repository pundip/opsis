// A transform (BUILD_BRIEF_V2 4.2): ordered SQL steps, each reading the one before as
// `prev`, or one query. Each step previews its first 100 rows (as you: your row-level
// security applies) with its row count; quick actions on a preview's columns add steps
// of readable SQL; the agent writes, fixes and explains SQL. Every save is a version,
// with a diff and restore, and queues a build, which runs after what it reads.
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { DatasetAccessPanel } from "../components/DatasetAccessPanel";
import { HistoryPanel } from "../components/dataset/History";
import { OtherTools } from "../components/dataset/OtherTools";
import { LeaveGuard } from "../components/LeaveGuard";
import { AgentPanel } from "../components/sql/AgentPanel";
import { ResultGrid } from "../components/sql/ResultGrid";
import { SqlEditor } from "../components/sql/SqlEditor";
import { QuickActions } from "../components/table/QuickActions";
import { TableView } from "../components/table/TableView";
import { Badge, Button, Card, Empty, ErrorNote, Field, Input, PageHeader, StatusBadge, TH } from "../components/ui";
import { ApiError, errorText } from "../lib/api";
import type { AppConfig, Me } from "../lib/config";
import { isActive, useDatasets, useJobs } from "../lib/data";
import { formatDateTime, formatNumber, timeAgo } from "../lib/format";
import { useChartTheme } from "../lib/theme";
import {
  IDENTIFIER, type QuickAction, type SaveNext, type StepError, type StepPreview, type Transform,
  type TransformDefinition, type TransformStep, asSteps, failureOf, insertAfter, moveStep,
  newStepId, quickStep, schemaFromDatasets, stepOfPath, stepsOf, useBuildTransform,
  useDeleteTransform, useLineageOf, usePreviewStep, useRestoreTransform, useSaveTransform,
  useTransform, useTransformDiff, useTransformVersions, withSteps,
} from "../lib/transforms";
import { JobRow } from "./DatasetDetail";

const BLANK: TransformDefinition = {
  name: "",
  mode: "steps",
  steps: [{ id: "source", name: "Source", sql: "SELECT *\nFROM " }],
};

/** The definition as the server takes it: no empty label or description. */
function clean(definition: TransformDefinition): TransformDefinition {
  const next = { ...definition };
  if (!next.label?.trim()) delete next.label;
  if (!next.description?.trim()) delete next.description;
  return next;
}

const same = (a: TransformDefinition | null | undefined, b: TransformDefinition | null | undefined) =>
  JSON.stringify(a ? clean(a) : null) === JSON.stringify(b ? clean(b) : null);

function ErrorBox({ error, current, onGo }: { error: StepError; current: string; onGo: (stepId: string) => void }) {
  const elsewhere = error.stepId && error.stepId !== current;
  return (
    <div role="alert" className="space-y-1 rounded-md border border-red-200 bg-red-50 p-3 text-sm dark:border-red-900 dark:bg-red-950">
      <p className="font-medium text-red-800 dark:text-red-300">
        {error.title}
        {elsewhere && ` in step "${error.stepName}"`}
        {error.line ? ` at line ${error.line}${error.column ? `, column ${error.column}` : ""}` : ""}
      </p>
      <p className="whitespace-pre-wrap text-red-800 dark:text-red-300">{error.message}</p>
      {elsewhere && (
        <Button className="mt-1" onClick={() => onGo(error.stepId!)}>
          Go to step &quot;{error.stepName}&quot;
        </Button>
      )}
    </div>
  );
}

function NextNote({ next }: { next: SaveNext | null }) {
  if (!next) return null;
  if (next.problem) {
    return (
      <p role="status" className="text-sm text-amber-700 dark:text-amber-400">
        Saved, but it was not built: step &quot;{next.problem.stepName}&quot; does not run. {next.problem.message}
      </p>
    );
  }
  if (next.waiting.length) {
    return (
      <p role="status" className="text-sm text-zinc-600 dark:text-zinc-400">
        Saved. It is built when {next.waiting.join(", ")} {next.waiting.length === 1 ? "has" : "have"} data.
      </p>
    );
  }
  return (
    <p role="status" className="text-sm text-emerald-700 dark:text-emerald-400">
      Saved{next.job ? ": the build is queued, after anything it reads that is building." : "."}
    </p>
  );
}

function FailureNote({ transform, onGo }: { transform: Transform; onGo: (stepId: string) => void }) {
  const failure = failureOf(transform.lastJob);
  if (!failure) return null;
  return (
    <div role="alert" className="mt-4 space-y-1 rounded-md border border-red-200 bg-red-50 p-3 text-sm dark:border-red-900 dark:bg-red-950">
      <p className="font-medium text-red-800 dark:text-red-300">
        The last build failed{failure.stepName ? ` at step "${failure.stepName}"` : ""}: {failure.title}
        {failure.line ? ` (line ${failure.line}${failure.column ? `, column ${failure.column}` : ""})` : ""}
      </p>
      <p className="whitespace-pre-wrap text-red-800 dark:text-red-300">{failure.message}</p>
      {failure.sql && !failure.hidden && (
        <pre aria-label="SQL of the failed step" className="max-h-40 overflow-auto rounded bg-white/70 p-2 font-mono text-xs whitespace-pre-wrap dark:bg-black/30">
          {failure.sql}
        </pre>
      )}
      {failure.stepId && (
        <Button onClick={() => onGo(failure.stepId!)}>Show the step</Button>
      )}
      {transform.snapshot && <p className="text-xs text-zinc-600 dark:text-zinc-400">The rows shown are from the last build that worked.</p>}
    </div>
  );
}

function Versions({ transform, onRestored }: { transform: Transform; onRestored: (saved: Transform & { next: SaveNext }) => void }) {
  const versions = useTransformVersions(transform.id, transform.version);
  const [compared, setCompared] = useState<number | null>(null);
  const newest = transform.version ?? 1;
  const diff = useTransformDiff(transform.id, compared, compared === null ? null : newest);
  const restore = useRestoreTransform(transform.id);
  return (
    <div className="space-y-3">
      <ErrorNote error={versions.error ?? restore.error} />
      <table aria-label="Versions" className="w-full">
        <thead>
          <tr>
            <th className={TH}>Version</th>
            <th className={TH}>By</th>
            <th className={TH}>Note</th>
            <th className={TH}>Saved</th>
            <th className={TH}>
              <span className="sr-only">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {versions.data?.map((entry) => (
            <tr key={entry.version} className="border-t border-zinc-200 dark:border-zinc-800">
              <td className="px-3 py-2 text-sm">
                {entry.version}
                {entry.version === newest && <Badge tone="good">Newest</Badge>}
                {entry.version === transform.builtVersion && <span className="ml-1 text-xs text-zinc-500">built</span>}
              </td>
              <td className="px-3 py-2 text-sm">{entry.author ?? "Deleted user"}</td>
              <td className="px-3 py-2 text-sm">{entry.message}</td>
              <td className="px-3 py-2 text-sm" title={entry.createdAt}>
                {timeAgo(entry.createdAt)}
              </td>
              <td className="px-3 py-2 text-right text-sm whitespace-nowrap">
                {entry.version !== newest && (
                  <>
                    <Button variant="ghost" aria-pressed={compared === entry.version} onClick={() => setCompared(compared === entry.version ? null : entry.version)}>
                      Compare with the newest
                    </Button>
                    <Button
                      variant="ghost"
                      busy={restore.isPending && restore.variables === entry.version}
                      onClick={() => {
                        if (window.confirm(`Save version ${entry.version} again as the newest version, and build it?`)) {
                          restore.mutate(entry.version, { onSuccess: onRestored });
                        }
                      }}
                    >
                      Restore
                    </Button>
                  </>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {compared !== null && diff.data && (
        <section aria-label={`Changes from version ${compared} to ${newest}`} className="space-y-2">
          <h3 className="text-sm font-semibold">
            From version {compared} to {newest}
          </h3>
          {diff.data.changes.length === 0 && <p className="text-sm text-zinc-500">No changes.</p>}
          <ul className="space-y-2">
            {diff.data.changes.map((change, index) => (
              <li key={index} className="rounded-md border border-zinc-200 p-2 text-sm dark:border-zinc-800">
                {change.change === "reordered"
                  ? "The steps were put in a different order."
                  : change.step
                    ? `Step "${change.name}" ${change.change}${change.fields ? ` (${change.fields.join(", ")})` : ""}.`
                    : `The ${change.field} changed.`}
                {change.before !== undefined && (
                  <div className="mt-2 grid gap-2 md:grid-cols-2">
                    <pre className="overflow-auto rounded bg-red-50 p-2 font-mono text-xs whitespace-pre-wrap dark:bg-red-950" aria-label="Before">
                      {change.before}
                    </pre>
                    <pre className="overflow-auto rounded bg-emerald-50 p-2 font-mono text-xs whitespace-pre-wrap dark:bg-emerald-950" aria-label="After">
                      {change.after}
                    </pre>
                  </div>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

function Builds({ transform, timezone }: { transform: Transform; timezone: string }) {
  const jobs = useJobs(transform.id);
  if (!jobs.data?.length) return <Empty>No builds yet.</Empty>;
  return (
    <div className="overflow-x-auto">
      <table aria-label="Builds" className="w-full">
        <thead>
          <tr>
            <th className={TH}>Status</th>
            <th className={TH}>Requested</th>
            <th className={TH}>Took</th>
            <th className={`${TH} text-right`}>Rows</th>
            <th className={TH}>Error</th>
          </tr>
        </thead>
        <tbody>
          {jobs.data.map((job) => (
            <JobRow key={job.id} job={job} timezone={timezone} />
          ))}
        </tbody>
      </table>
      <p className="px-3 py-2 text-xs text-zinc-500">
        A refresh of something it reads builds it again. The <Link to="/jobs" className="text-brand underline">Jobs</Link> page shows each chain of builds.
      </p>
    </div>
  );
}

function LineagePanel({ name }: { name: string }) {
  const lineage = useLineageOf(name);
  const datasets = useDatasets();
  const byName = new Map(datasets.data?.map((d) => [d.name, d]));
  const link = (item: string) => {
    const found = byName.get(item);
    if (!found) return <code key={item}>{item}</code>;
    return (
      <Link key={item} to={found.kind === "transform" ? `/transforms/${found.id}` : `/datasets/${found.id}`} className="text-brand underline">
        {found.label}
      </Link>
    );
  };
  const list = (items: React.ReactNode[]) =>
    items.length ? items.reduce<React.ReactNode[]>((all, item, i) => (i ? [...all, ", ", item] : [item]), []) : "nothing";
  if (lineage.error) return <ErrorNote error={lineage.error} />;
  if (!lineage.data) return <p className="text-sm text-zinc-500">Loading...</p>;
  return (
    <dl className="space-y-2 text-sm">
      <div>
        <dt className="text-xs text-zinc-500">Reads</dt>
        <dd>{list(lineage.data.reads.map(link))}</dd>
      </div>
      <div>
        <dt className="text-xs text-zinc-500">Read by (rebuilt after it)</dt>
        <dd>{list(lineage.data.readBy.map(link))}</dd>
      </div>
      <div>
        <dt className="text-xs text-zinc-500">Dashboards that show it</dt>
        <dd>
          {list(
            lineage.data.dashboards.map((d) => (
              <Link key={d.id} to={`/dashboards/${d.id}`} className="text-brand underline">
                {d.title}
              </Link>
            )),
          )}
        </dd>
      </div>
      <p>
        <Link to="/lineage" className="text-brand underline">
          See all of the lineage
        </Link>
      </p>
    </dl>
  );
}

type Tab = "agent" | "data" | "versions" | "builds" | "history" | "lineage" | "tools" | "access";

export function TransformEditor({ config, me }: { config: AppConfig; me: Me }) {
  const { id = "new" } = useParams();
  const creating = id === "new";
  const transform = useTransform(creating ? null : id);
  if (!creating && transform.isPending) return <p className="text-sm text-zinc-500">Loading...</p>;
  if (!creating && (transform.isError || !transform.data)) {
    return (
      <div className="mx-auto max-w-5xl">
        <ErrorNote error={transform.error} />
        <Link to="/datasets" className="mt-3 inline-block text-sm text-brand underline">
          Back to datasets
        </Link>
      </div>
    );
  }
  return <Editor key={creating ? "new" : id} config={config} me={me} saved={creating ? null : transform.data!} />;
}

function Editor({ config, me, saved }: { config: AppConfig; me: Me; saved: Transform | null }) {
  const navigate = useNavigate();
  const location = useLocation();
  const dark = useChartTheme(undefined).mode === "dark";
  const offered = (location.state as { definition?: TransformDefinition } | null)?.definition;
  const start = saved?.definition ?? offered ?? BLANK;
  const [draft, setDraft] = useState<TransformDefinition>(start);
  const [base, setBase] = useState<{ version: number | null; definition: TransformDefinition | null }>({
    version: saved?.version ?? null,
    definition: saved?.definition ?? null,
  });
  const steps = stepsOf(draft);
  const [selected, setSelected] = useState<string>(steps.at(-1)?.id ?? "source");
  const [message, setMessage] = useState("");
  const [next, setNext] = useState<SaveNext | null>(null);
  const [createdId, setCreatedId] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("agent");
  const [column, setColumn] = useState<string | null>(null);
  const [preview, setPreview] = useState<{ stepId: string; result: StepPreview } | null>(null);
  const [known, setKnown] = useState<Record<string, { name: string; type: string }[]>>({});
  const save = useSaveTransform(saved?.id ?? null);
  const build = useBuildTransform(saved?.id ?? "");
  const remove = useDeleteTransform();
  const run = usePreviewStep();
  const asked = useRef(0);
  const datasets = useDatasets();
  const schema = useMemo(
    () => schemaFromDatasets((datasets.data ?? []).filter((d) => d.name !== draft.name)),
    [datasets.data, draft.name],
  );
  const timezone = config.calendar.timezone;

  // A version saved elsewhere shows here when you have nothing unsaved.
  useEffect(() => {
    if (!saved?.definition || saved.version === base.version) return;
    if (same(draft, base.definition)) {
      setDraft(saved.definition);
      setBase({ version: saved.version, definition: saved.definition });
    }
    // Only when the saved version changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [saved?.version]);

  useEffect(() => {
    if (createdId) navigate(`/transforms/${createdId}`, { replace: true });
  }, [createdId, navigate]);

  // A step shows its rows when you come to it, once its SQL reads something.
  useEffect(() => {
    const current = stepsOf(draft).find((s) => s.id === selected);
    if (!current || preview?.stepId === current.id) return;
    if (/\bfrom\s+\S/i.test(current.sql)) void previewStep(current.id);
    // Only when another step is chosen.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected]);

  const dirty = saved ? !same(draft, base.definition) : !same(draft, offered ?? BLANK) || Boolean(offered);
  const behind = saved && saved.version !== base.version;
  const step = steps.find((s) => s.id === selected) ?? steps.at(-1);
  const index = step ? steps.indexOf(step) : -1;
  const problems = save.error instanceof ApiError ? save.error.details : [];
  const problemOf = (i: number) => problems.find((p) => stepOfPath(p.path) === i || (draft.mode === "query" && p.path === "/query"));
  const nameProblem = !saved && draft.name && !IDENTIFIER.test(draft.name) ? "Lower-case letters, digits and underscores, starting with a letter." : problems.find((p) => p.path === "/name")?.message;
  const earlier = steps.slice(0, Math.max(index, 0)).filter((s) => s.enabled !== false);
  const prevColumns = earlier.length ? known[earlier.at(-1)!.id] : undefined;
  const shown = preview && step && preview.stepId === step.id ? preview.result : null;
  const marker = shown?.error && (!shown.error.stepId || shown.error.stepId === step?.id) ? { line: shown.error.line, column: shown.error.column, message: shown.error.message } : null;
  const busy = isActive(saved?.lastJob);

  function update(nextSteps: TransformStep[]) {
    setDraft(withSteps(draft, nextSteps));
  }

  function changeStep(change: Partial<TransformStep>) {
    if (!step) return;
    update(
      steps.map((s) => {
        if (s.id !== step.id) return s;
        const updated = { ...s, ...change };
        if (change.sql !== undefined && change.sql !== s.sql) delete updated.action; // edited by hand now
        return updated;
      }),
    );
  }

  async function previewStep(stepId: string, definition: TransformDefinition = draft) {
    // Only the newest preview asked for is shown: an older one may come back after it.
    const ticket = ++asked.current;
    try {
      const result = await run.mutateAsync({ definition: clean(definition), stepId });
      if (ticket !== asked.current) return;
      setPreview({ stepId, result });
      if (result.columns) setKnown((found) => ({ ...found, [stepId]: result.columns! }));
    } catch (problem) {
      if (ticket !== asked.current) return;
      const message = errorText(problem);
      setPreview({ stepId, result: { error: { kind: "request", title: "It cannot be previewed", message, line: null, column: null, dataFree: true } } });
    }
  }

  async function quick(action: QuickAction, columns: { name: string; type: string }[], after: string | null) {
    const asStepsDraft = asSteps(draft);
    const current = stepsOf(asStepsDraft);
    const made = await quickStep(columns, action, current.map((s) => s.id));
    const anchor = after === null ? (current.at(-1)?.id ?? null) : draft.mode === "query" ? "source" : after;
    const nextDraft = withSteps(asStepsDraft, insertAfter(current, anchor, made));
    setDraft(nextDraft);
    setSelected(made.id);
    setColumn(null);
    await previewStep(made.id, nextDraft);
  }

  function addStep() {
    const current = stepsOf(asSteps(draft));
    const made: TransformStep = { id: newStepId(current.map((s) => s.id), "step"), name: `Step ${current.length + 1}`, sql: "SELECT *\nFROM prev" };
    setDraft(withSteps(asSteps(draft), insertAfter(current, draft.mode === "query" ? "source" : (step?.id ?? null), made)));
    setSelected(made.id);
  }

  function onSaved(found: Transform & { next: SaveNext }) {
    if (found.definition) {
      setDraft(found.definition);
      setBase({ version: found.version, definition: found.definition });
    }
    setNext(found.next);
    setMessage("");
    if (!saved) setCreatedId(found.id);
  }

  const title = draft.label || saved?.label || draft.name || "New transform";
  return (
    <div className="mx-auto max-w-7xl">
      <LeaveGuard when={dirty && !createdId} />
      <p className="mb-2 text-sm">
        <Link to="/datasets" className="text-brand underline">
          Datasets
        </Link>
        <span className="text-zinc-500"> / {saved?.name ?? "new transform"}</span>
      </p>
      <PageHeader
        title={title}
        description={
          saved ? (
            <>
              Transform <span className="font-mono">{saved.name}</span>, version {saved.version}
              {saved.builtVersion !== null && saved.builtVersion !== saved.version && `; its data is from version ${saved.builtVersion}`}.
            </>
          ) : (
            "SQL over your datasets and transforms, in steps that each read the one before as prev. Saving builds it."
          )
        }
        actions={
          saved && (
            <>
              <Button busy={busy || build.isPending} onClick={() => build.mutate(undefined, { onSuccess: setNext })}>
                {busy ? "Building" : "Build now"}
              </Button>
              <Button
                variant="danger"
                onClick={() => {
                  if (window.confirm(`Delete the transform "${saved.label}" and its data?`)) {
                    remove.mutate(saved.id, { onSuccess: () => navigate("/datasets") });
                  }
                }}
              >
                Delete
              </Button>
            </>
          )
        }
      />
      <ErrorNote error={build.error ?? remove.error} />

      {saved && (
        <Card className="mb-5 p-4">
          <dl className="grid grid-cols-2 gap-4 md:grid-cols-5">
            <div>
              <dt className="text-xs uppercase tracking-wide text-zinc-500">Status</dt>
              <dd className="mt-0.5 text-sm">{saved.lastJob ? <StatusBadge status={saved.lastJob.status} /> : "Never built"}</dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-zinc-500">Rows</dt>
              <dd className="mt-0.5 text-sm font-medium">{saved.snapshot ? formatNumber(saved.snapshot.rowCount) : "None yet"}</dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-zinc-500">Built</dt>
              <dd className="mt-0.5 text-sm font-medium" title={saved.snapshot ? formatDateTime(saved.snapshot.createdAt, timezone) : undefined}>
                {saved.snapshot ? timeAgo(saved.snapshot.createdAt) : "Not yet"}
              </dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-zinc-500">Reads</dt>
              <dd className="mt-0.5 font-mono text-xs">{saved.inputs.join(", ") || "nothing yet"}</dd>
            </div>
            <div>
              <dt className="text-xs uppercase tracking-wide text-zinc-500">Read by</dt>
              <dd className="mt-0.5 font-mono text-xs">{saved.readBy.join(", ") || "nothing"}</dd>
            </div>
          </dl>
          {saved.converted.length > 0 && (
            <p className="mt-3 text-xs text-zinc-500">The build stored {saved.converted.join(", ")} as text, as Parquet could not hold their type.</p>
          )}
          <FailureNote transform={saved} onGo={setSelected} />
        </Card>
      )}

      {!saved && (
        <Card className="mb-5 grid gap-4 p-4 md:grid-cols-2">
          <Field label="Name" htmlFor="transform-name" required error={nameProblem} hint="Its name in SQL and in the model, for example gifts_clean. Fixed once saved.">
            <Input id="transform-name" maxLength={63} value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value.trim() })} />
          </Field>
          <Field label="Label" htmlFor="transform-label" hint="What people see. The name if you leave it empty.">
            <Input id="transform-label" maxLength={200} value={draft.label ?? ""} onChange={(e) => setDraft({ ...draft, label: e.target.value })} />
          </Field>
        </Card>
      )}

      <div className="grid gap-5 lg:grid-cols-[16rem_minmax(0,1fr)]">
        <Card className="h-fit p-3">
          <div className="mb-2 flex items-center justify-between">
            <h2 className="text-sm font-semibold">{draft.mode === "query" ? "One query" : "Steps"}</h2>
            <ModeSwitch mode={draft.mode} steps={steps.length} onChange={(mode) => setDraft(mode === "query" ? { ...clean({ ...draft, steps: undefined }), mode: "query", query: steps[0]?.sql ?? "" } : asSteps(draft))} />
          </div>
          <ol aria-label="Steps" className="space-y-1">
            {steps.map((s, i) => {
              const problem = problemOf(i);
              return (
                <li key={s.id} className={`rounded-md border p-1.5 ${s.id === step?.id ? "border-brand bg-brand/5" : "border-zinc-200 dark:border-zinc-800"}`}>
                  <button
                    type="button"
                    className="flex w-full items-center gap-1 text-left text-sm"
                    aria-current={s.id === step?.id ? "step" : undefined}
                    onClick={() => setSelected(s.id)}
                  >
                    <span className="text-xs text-zinc-500 tabular-nums">{i + 1}.</span>
                    <span className={`min-w-0 flex-1 truncate ${s.enabled === false ? "text-zinc-400 line-through" : ""}`}>{s.name}</span>
                    {problem && <span className="size-2 rounded-full bg-red-600" title={problem.message} aria-label="Has a problem" />}
                  </button>
                  <div className="mt-1 flex items-center gap-1 text-xs">
                    {s.action && <Badge>quick action</Badge>}
                    {draft.mode === "steps" && (
                      <>
                        <label className="ml-auto flex items-center gap-1" title="A step that is off is skipped">
                          <input type="checkbox" checked={s.enabled !== false} aria-label={`Step ${s.name} on`} onChange={(e) => update(steps.map((x) => (x.id === s.id ? { ...x, enabled: e.target.checked ? undefined : false } : x)))} />
                          on
                        </label>
                        <button type="button" className="rounded px-1 hover:bg-zinc-100 disabled:opacity-30 dark:hover:bg-zinc-800" aria-label={`Move ${s.name} up`} disabled={i === 0} onClick={() => update(moveStep(steps, i, -1))}>
                          ↑
                        </button>
                        <button type="button" className="rounded px-1 hover:bg-zinc-100 disabled:opacity-30 dark:hover:bg-zinc-800" aria-label={`Move ${s.name} down`} disabled={i === steps.length - 1} onClick={() => update(moveStep(steps, i, 1))}>
                          ↓
                        </button>
                        <button
                          type="button"
                          className="rounded px-1 text-red-700 hover:bg-red-50 disabled:opacity-30 dark:text-red-400 dark:hover:bg-red-950"
                          aria-label={`Remove step ${s.name}`}
                          disabled={steps.length === 1}
                          onClick={() => {
                            update(steps.filter((x) => x.id !== s.id));
                            if (s.id === step?.id) setSelected(steps[i - 1]?.id ?? steps[i + 1]?.id ?? "");
                          }}
                        >
                          ×
                        </button>
                      </>
                    )}
                  </div>
                </li>
              );
            })}
          </ol>
          <Button className="mt-2 w-full" onClick={addStep}>
            Add step
          </Button>
        </Card>

        <div className="min-w-0 space-y-4">
          {step && (
            <Card className="space-y-3 p-4">
              {draft.mode === "steps" && (
                <Field label="Step name" htmlFor="step-name">
                  <Input id="step-name" maxLength={100} value={step.name} onChange={(e) => changeStep({ name: e.target.value })} />
                </Field>
              )}
              {problemOf(index) && <p role="alert" className="text-sm text-red-700 dark:text-red-400">{problemOf(index)!.message}</p>}
              <SqlEditor
                key={step.id}
                value={step.sql}
                onChange={(sql) => changeStep({ sql })}
                dark={dark}
                label={`SQL of ${step.name}`}
                schema={schema}
                prevColumns={prevColumns}
                marker={marker}
                onRun={() => void previewStep(step.id)}
              />
              <div className="flex flex-wrap items-center gap-2">
                <Button variant="primary" busy={run.isPending} onClick={() => void previewStep(step.id)}>
                  Preview
                </Button>
                <span className="text-xs text-zinc-500">
                  {index > 0 ? "prev is the step before. " : ""}Ctrl+Enter previews. The SQL is checked when you preview and save.
                </span>
              </div>
              {shown?.error && <ErrorBox error={shown.error} current={step.id} onGo={setSelected} />}
              {shown && !shown.error && shown.columns && (
                <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_18rem]">
                  <div className="min-w-0 rounded-md border border-zinc-200 dark:border-zinc-800">
                    <ResultGrid label={`Preview of ${step.name}`} result={shown} selected={column} onSelect={(name) => setColumn(column === name ? null : name)} />
                    <p role="status" className="border-t border-zinc-200 px-3 py-2 text-xs text-zinc-500 dark:border-zinc-800">
                      {formatNumber(shown.rowCount ?? 0)} {shown.rowCount === 1 ? "row" : "rows"}
                      {(shown.rows?.length ?? 0) < (shown.rowCount ?? 0) && `, the first ${formatNumber(shown.rows?.length ?? 0)} shown`}
                      {shown.elapsedMs !== undefined && ` in ${Math.round(shown.elapsedMs)} ms`}.
                      {shown.rlsApplied && " Your row-level security applies to the preview: the build reads every row."}
                    </p>
                  </div>
                  <div>
                    {column && shown.columns.some((c) => c.name === column) ? (
                      <QuickActions
                        key={`${step.id}:${column}`}
                        column={shown.columns.find((c) => c.name === column)!}
                        columns={shown.columns}
                        hint="Each adds a step after this one, with SQL you can edit."
                        onAction={(action) => quick(action, shown.columns!, step.id)}
                      />
                    ) : (
                      <p className="text-sm text-zinc-500">Choose a column&apos;s name for quick actions: rename, change type, hide, remove, split, trim, replace or fill values.</p>
                    )}
                  </div>
                </div>
              )}
            </Card>
          )}

          <Card className="space-y-3 p-4">
            {behind && (
              <p role="alert" className="text-sm text-amber-700 dark:text-amber-400">
                Someone saved version {saved?.version} while you were editing version {base.version}. Saving now is refused: reload to see their version.
              </p>
            )}
            <div className="flex flex-wrap items-end gap-2">
              <div className="min-w-60 flex-1">
                <Field label="Note for this version" htmlFor="transform-note" hint="Optional: what changed and why.">
                  <Input id="transform-note" maxLength={500} value={message} onChange={(e) => setMessage(e.target.value)} />
                </Field>
              </div>
              <Button
                variant="primary"
                busy={save.isPending}
                disabled={(saved !== null && !dirty) || !draft.name || Boolean(nameProblem && !saved)}
                onClick={() => save.mutate({ definition: clean(draft), baseVersion: base.version, message }, { onSuccess: onSaved })}
              >
                {saved ? "Save and build" : "Create and build"}
              </Button>
              {saved && (
                <Button variant="ghost" disabled={!dirty} onClick={() => base.definition && setDraft(base.definition)}>
                  Discard changes
                </Button>
              )}
            </div>
            {save.error && !(save.error instanceof ApiError && save.error.details.length) && <ErrorNote error={save.error} />}
            {save.error instanceof ApiError && save.error.details.length > 0 && (
              <ul role="alert" className="space-y-1 text-sm text-red-700 dark:text-red-400">
                <li>{save.error.message}</li>
                {save.error.details.map((d) => (
                  <li key={`${d.path}${d.message}`}>
                    {stepOfPath(d.path) !== null && steps[stepOfPath(d.path)!] ? `Step "${steps[stepOfPath(d.path)!]!.name}": ` : d.path ? `${d.path}: ` : ""}
                    {d.message}
                  </li>
                ))}
              </ul>
            )}
            <NextNote next={next} />
          </Card>

          <Card>
            <div role="tablist" aria-label="Transform" className="flex flex-wrap gap-1 border-b border-zinc-200 px-2 pt-2 dark:border-zinc-800">
              {(
                [
                  ["agent", "Ask the agent", config.features.assistant],
                  ["data", "Data", Boolean(saved?.snapshot)],
                  ["versions", "Versions", Boolean(saved)],
                  ["builds", "Builds", Boolean(saved)],
                  ["history", "History", Boolean(saved?.snapshot)],
                  ["lineage", "Lineage", Boolean(saved)],
                  ["tools", "Use in other tools", config.features.tableApi && Boolean(saved?.snapshot)],
                  ["access", "Who may use it", Boolean(saved) && config.authMode !== "none" && (me.role === "admin" || saved?.createdBy === me.id)],
                ] as [Tab, string, boolean][]
              )
                .filter(([, , shownTab]) => shownTab)
                .map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    role="tab"
                    aria-selected={tab === key}
                    className={`rounded-t-md px-3 py-1.5 text-sm ${tab === key ? "border border-b-0 border-zinc-200 bg-white font-medium dark:border-zinc-800 dark:bg-zinc-900" : "text-zinc-600 hover:text-zinc-900 dark:text-zinc-400"}`}
                    onClick={() => setTab(key)}
                  >
                    {label}
                  </button>
                ))}
            </div>
            <div role="tabpanel" className="p-4">
              {tab === "agent" && config.features.assistant && step && (
                <AgentPanel
                  where="transform"
                  sql={step.sql}
                  error={shown?.error ?? null}
                  definition={clean(draft)}
                  stepId={step.id}
                  onUse={(sql) => changeStep({ sql })}
                />
              )}
              {tab === "agent" && !config.features.assistant && <p className="text-sm text-zinc-500">The assistant is switched off in this workspace.</p>}
              {tab === "data" && saved?.snapshot && (
                <TableView
                  datasetId={saved.id}
                  snapshotId={saved.snapshot.id}
                  label={`Rows of ${saved.name}`}
                  quickActionHint="Each adds a step at the end, with SQL you can edit. Save to build it."
                  onQuickAction={(action, columns) => quick(action, columns, null)}
                />
              )}
              {tab === "versions" && saved && <Versions transform={saved} onRestored={onSaved} />}
              {tab === "builds" && saved && <Builds transform={saved} timezone={timezone} />}
              {tab === "history" && saved && (
                <HistoryPanel
                  datasetId={saved.id}
                  name={saved.name}
                  label={saved.label}
                  snapshotId={saved.snapshot?.id}
                  primaryKey={[]}
                  busy={false}
                  timezone={timezone}
                />
              )}
              {tab === "lineage" && saved && <LineagePanel name={saved.name} />}
              {tab === "tools" && saved && <OtherTools name={saved.name} snapshotId={saved.snapshot?.id} config={config} />}
              {tab === "access" && saved && <DatasetAccessPanel datasetId={saved.id} />}
            </div>
          </Card>
        </div>
      </div>
    </div>
  );
}

function ModeSwitch({ mode, steps, onChange }: { mode: "steps" | "query"; steps: number; onChange: (mode: "steps" | "query") => void }) {
  return (
    <label className="flex items-center gap-1 text-xs text-zinc-600 dark:text-zinc-400" title={steps > 1 ? "One query needs a single step." : undefined}>
      <input type="checkbox" checked={mode === "query"} disabled={mode === "steps" && steps > 1} onChange={(e) => onChange(e.target.checked ? "query" : "steps")} />
      One query
    </label>
  );
}
