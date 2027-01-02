// One script: its code, its keys and packages, a test that shows what it would get, the
// datasets it fills, when it runs, and how its runs went (FEATURE_SCRIPTS, admins).
import { useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useEffect, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { LeaveGuard } from "../components/LeaveGuard";
import { ScheduleCard } from "../components/ScheduleCard";
import { ScriptRuns, ScriptVersions } from "../components/script/ScriptHistory";
import { ScriptKeys } from "../components/script/ScriptKeys";
import { TestResult } from "../components/script/ScriptOutput";
import { ScriptTables } from "../components/script/ScriptTables";
import { SqlEditor } from "../components/sql/SqlEditor";
import { Button, Card, ErrorNote, Field, Input, PageHeader, Select } from "../components/ui";
import { ApiError, errorText } from "../lib/api";
import type { AppConfig } from "../lib/config";
import {
  OFFERED, type Script, type ScriptInput, TEMPLATES, active, knownTables, packagesIn, useScript, useScriptActions, useScriptService,
  useScriptTest,
} from "../lib/scripts";
import { useChartTheme } from "../lib/theme";

const NEW_MINUTES = 30;

/** What is typed and not saved yet. What is not here is as it was saved. */
interface Draft {
  name?: string;
  code?: string;
  packages?: string;
  minutes?: string;
  keys: Record<string, string | null>;
  /** The version that was on the screen when the code was first changed. */
  base?: number;
}

const NOTHING: Draft = { keys: {} };

export function ScriptEditor({ config }: { config: AppConfig }) {
  const { id = "" } = useParams();
  return id === "new" ? <Editor key="new" config={config} script={null} /> : <SavedScript key={id} id={id} config={config} />;
}

function SavedScript({ id, config }: { id: string; config: AppConfig }) {
  const script = useScript(id);
  const client = useQueryClient();
  const status = script.data?.lastRun?.status;
  // When a run ends, its rows and its log are there to be read.
  useEffect(() => {
    void client.invalidateQueries({ queryKey: ["scripts", id, "runs"] });
    void client.invalidateQueries({ queryKey: ["datasets"] });
  }, [client, id, status]);
  if (script.data) return <Editor config={config} script={script.data} />;
  if (script.isPending) return <p className="text-sm text-zinc-500">Loading...</p>;
  return (
    <div className="mx-auto max-w-5xl">
      <ErrorNote error={script.error} />
      <Link to="/scripts" className="mt-3 inline-block text-sm text-brand underline">
        Back to scripts
      </Link>
    </div>
  );
}

function Panel({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mb-5">
      <h2 className="mb-2 text-base font-semibold">{title}</h2>
      {children}
    </section>
  );
}

function Editor({ config, script }: { config: AppConfig; script: Script | null }) {
  const navigate = useNavigate();
  const handed = (useLocation().state ?? null) as { test?: string } | null;
  const actions = useScriptActions(script?.id ?? "new");
  const service = useScriptService();
  const dark = useChartTheme(undefined).mode === "dark";
  const [draft, setDraft] = useState<Draft>(NOTHING);
  const [template, setTemplate] = useState(TEMPLATES[0]!);
  const [testId, setTestId] = useState<string | null>(handed?.test ?? null);
  const [goOn, setGoOn] = useState(false);
  const [tested, setTested] = useState<string | null>(null);
  const [openRun, setOpenRun] = useState<string | null>(null);
  const [created, setCreated] = useState<string | null>(null);
  const test = useScriptTest(testId);

  const code = draft.code ?? script?.code ?? template.code;
  const packages = draft.packages ?? script?.packages.join("\n") ?? "";
  const minutes = draft.minutes ?? String(script?.timeoutMinutes ?? Math.min(NEW_MINUTES, service.data?.maxMinutes ?? NEW_MINUTES));
  const name = draft.name ?? script?.name ?? "";
  const dirty = draft !== NOTHING;
  const change = (part: Partial<Draft>) => setDraft((now) => ({ base: script?.version, ...now, ...part }));
  const input: ScriptInput = { name, code, packages: packagesIn(packages), keys: draft.keys, timeoutMinutes: Number(minutes) || 0 };
  const details = [actions.save.error, actions.test.error].flatMap((error) => (error instanceof ApiError ? error.details : []));
  const problem = (path: string) => details.find((detail) => detail.path?.startsWith(path))?.message;

  const testing = testId !== null && !test.isError && test.data?.status !== "done";
  const running = active(script?.lastRun);
  const failed = test.data?.error ?? test.data?.ended;
  // Where the code on the screen went wrong: in the test, or when it was read.
  const marker =
    failed?.line && tested === code
      ? { line: failed.line, column: null, message: `${failed.type ?? "Error"}: ${failed.message}` }
      : script?.problem && script.code === code
        ? { ...script.problem, column: null }
        : null;

  // The page of a new script moves to its own address, with its test.
  useEffect(() => {
    if (created) navigate(`/scripts/${created}`, { replace: true, state: { test: testId } });
  }, [created, navigate, testId]);

  const save = () =>
    actions.save.mutate(script ? { ...input, baseVersion: draft.base } : input, {
      onSuccess: (saved) => (script ? setDraft(NOTHING) : setCreated(saved.id)),
    });
  const runTest = () => {
    if (testing) return;
    setTested(code);
    const { code: now, packages: wanted, keys } = input;
    actions.test.mutate({ code: now, packages: wanted, keys, scriptId: script?.id ?? null, goOn }, { onSuccess: (started) => setTestId(started.id) });
  };
  const run = (fromStart: boolean) => {
    if (fromStart && !window.confirm("Run from the beginning? The script forgets what it remembers, and every dataset that it fills is replaced.")) return;
    actions.run.mutate(fromStart, { onSuccess: (job) => setOpenRun(job.id) });
  };
  const grows = script?.state !== null || script?.datasets.some((d) => d.refreshMode !== "full");

  return (
    <div className="mx-auto max-w-6xl">
      <LeaveGuard when={dirty && !created} />
      <p className="mb-2 text-sm">
        <Link to="/scripts" className="text-brand underline">
          Scripts
        </Link>
        <span className="text-zinc-500"> / {script?.name ?? "New script"}</span>
      </p>
      <PageHeader
        title={script?.name ?? "New script"}
        description={script ? `Version ${script.version}.` : "Python that gets data and saves it as tables."}
        actions={
          <>
            <Button variant="primary" busy={actions.save.isPending} disabled={!dirty && script !== null} onClick={save}>
              Save
            </Button>
            {script && (
              <>
                <Button
                  busy={running || actions.run.isPending}
                  disabled={dirty}
                  title={dirty ? "Save first: a run uses the saved version" : "Run the saved version, and load its tables"}
                  onClick={() => run(false)}
                >
                  {running ? "Running" : "Run now"}
                </Button>
                {grows && (
                  <Button disabled={dirty || running} title="Forget what it remembers, and load everything again" onClick={() => run(true)}>
                    Run from the beginning
                  </Button>
                )}
                <Button
                  variant="danger"
                  onClick={() => {
                    if (window.confirm(`Delete the script "${script.name}", with its keys and versions?`)) {
                      actions.remove.mutate(undefined, { onSuccess: () => navigate("/scripts") });
                    }
                  }}
                >
                  Delete
                </Button>
              </>
            )}
          </>
        }
      />
      <div className="mb-3 grid gap-2 empty:hidden">
        <ErrorNote error={details.length ? null : actions.save.error} />
        {details.length > 0 && <ErrorNote error={new Error(details.map((detail) => detail.message).join(" "))} />}
        <ErrorNote error={actions.run.error ?? actions.remove.error} />
        {script && !script.keysReadable && (
          <ErrorNote error={new Error("The keys of this script cannot be read: ENCRYPTION_KEY has changed. Set them again.")} />
        )}
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        <div className="min-w-0 lg:col-span-2">
          <div className="mb-4 grid gap-3 sm:grid-cols-2">
            <Field label="Name" htmlFor="script-name" required>
              <Input id="script-name" value={name} onChange={(event) => change({ name: event.target.value })} />
            </Field>
            {!script && (
              <Field label="Start with" htmlFor="script-template">
                <Select
                  id="script-template"
                  value={template.id}
                  onChange={(event) => {
                    if (draft.code !== undefined && !window.confirm("Replace the code with this example?")) return;
                    setTemplate(TEMPLATES.find((t) => t.id === event.target.value)!);
                    setDraft((now) => ({ ...now, code: undefined }));
                  }}
                >
                  {TEMPLATES.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.label}
                    </option>
                  ))}
                </Select>
              </Field>
            )}
          </div>
          <SqlEditor
            language="python"
            label="Python code"
            value={code}
            onChange={(value) => change({ code: value })}
            dark={dark}
            marker={marker}
            onRun={runTest}
            height={460}
          />
          <div className="my-3 flex flex-wrap items-center gap-3">
            {testing ? (
              <Button busy={actions.stopTest.isPending} onClick={() => testId && actions.stopTest.mutate(testId)}>
                Stop the test
              </Button>
            ) : (
              <Button variant="primary" busy={actions.test.isPending} onClick={runTest}>
                Test
              </Button>
            )}
            <span className="text-xs text-zinc-500">
              Runs the code above for up to 5 minutes and shows the first rows. It loads nothing. Ctrl+Enter does the same.
            </span>
            {script?.state && (
              <label className="flex items-center gap-1.5 text-sm">
                <input type="checkbox" checked={goOn} onChange={(event) => setGoOn(event.target.checked)} />
                Go on from where the last run stopped
              </label>
            )}
          </div>
          {(testId || actions.test.error) && (
            <Panel title="Test">
              <Card className="p-4">
                <ErrorNote error={(details.length ? null : actions.test.error) ?? test.error ?? actions.stopTest.error} />
                {test.data && <TestResult test={test.data} />}
                {testId && test.isPending && <p className="text-sm text-zinc-500">Starting...</p>}
              </Card>
            </Panel>
          )}
          <Panel title="Tables">
            <Card>
              <ScriptTables tables={knownTables(script, test.data)} saved={script !== null} actions={actions} />
            </Card>
          </Panel>
          {script && (
            <Panel title="Runs">
              <ScriptRuns script={script.id} timezone={config.calendar.timezone} actions={actions} open={openRun} onOpen={setOpenRun} />
            </Panel>
          )}
        </div>

        <div className="min-w-0">
          <Card className="mb-5 p-4">
            <h2 className="mb-1 font-medium">Keys</h2>
            <p className="mb-3 text-xs text-zinc-500">
              Passwords and API keys, for <code>opsis.secret("NAME")</code>. They are stored encrypted and never shown again.
            </p>
            <ScriptKeys saved={script?.keys ?? []} changes={draft.keys} onChange={(keys) => change({ keys })} />
          </Card>
          {script && config.features.scheduledRefresh && (
            <ScheduleCard key={script.schedule?.cron ?? "none"} script id={script.id} schedule={script.schedule} />
          )}
          {script?.state && (
            <Card className="mb-5 p-4">
              <h2 className="mb-1 font-medium">What it remembers</h2>
              <pre tabIndex={0} aria-label="What the script remembers" className="max-h-40 overflow-auto font-mono text-xs whitespace-pre-wrap break-all">
                {JSON.stringify(script.state, null, 2)}
              </pre>
              <Button className="mt-3" busy={actions.forget.isPending} disabled={running} onClick={() => actions.forget.mutate()}>
                Forget it
              </Button>
              <ErrorNote error={actions.forget.error} />
            </Card>
          )}
          <Card className="mb-5 grid gap-4 p-4">
            <Field
              label="Packages"
              htmlFor="script-packages"
              error={problem("/packages")}
              hint="From pypi.org, one on each line with its exact version, such as paramiko==4.0.0."
            >
              <textarea
                id="script-packages"
                rows={2}
                spellCheck={false}
                value={packages}
                onChange={(event) => change({ packages: event.target.value })}
                className="w-full rounded-md border border-zinc-300 bg-white px-2.5 py-1.5 font-mono text-xs dark:border-zinc-700 dark:bg-zinc-950"
              />
            </Field>
            {service.data && (
              <details className="text-xs text-zinc-600 dark:text-zinc-400">
                <summary className="cursor-pointer">Python {service.data.python}, and what is there already</summary>
                <p className="mt-1">
                  {Object.entries(service.data.packages)
                    .map(([item, version]) => `${item} ${version}`)
                    .join(", ")}
                </p>
              </details>
            )}
            {service.isError && (
              <p role="alert" className="text-xs text-amber-800 dark:text-amber-300">
                {errorText(service.error)}
              </p>
            )}
            <Field
              label="Time limit in minutes"
              htmlFor="script-minutes"
              error={problem("/timeoutMinutes")}
              hint={service.data && `At most ${service.data.maxMinutes}. A run that takes longer is ended, and loads nothing.`}
            >
              <Input id="script-minutes" type="number" min={1} max={service.data?.maxMinutes} value={minutes} onChange={(event) => change({ minutes: event.target.value })} />
            </Field>
          </Card>
          <Card className="mb-5 p-4">
            <h2 className="mb-2 font-medium">What a script can use</h2>
            <dl className="grid gap-2 text-xs">
              {OFFERED.map((item) => (
                <div key={item.name}>
                  <dt className="font-mono break-words">{item.example}</dt>
                  <dd className="text-zinc-600 dark:text-zinc-400">{item.says}</dd>
                </div>
              ))}
            </dl>
            <p className="mt-3 text-xs text-zinc-600 dark:text-zinc-400">
              It can reach the internet and your network, but not Opsis's database or files, nor the keys of other scripts.
            </p>
          </Card>
          {script && (
            <Panel title="Versions">
              <ScriptVersions script={script.id} version={script.version} timezone={config.calendar.timezone} actions={actions} />
            </Panel>
          )}
        </div>
      </div>
    </div>
  );
}
