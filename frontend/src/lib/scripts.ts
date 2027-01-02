// Python scripts as sources (FEATURE_SCRIPTS): reading, saving, testing and running them.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiDelete, apiGet, apiPatch, apiPost } from "./api";
import { type JobStatus, type LoadedTable, type RefreshMode } from "./data";
import type { Schedule } from "./operations";

export const SCRIPT_JOB = "script.run";

export interface ScriptError {
  /** script: its own error. The others say what ended it, or what kept it from starting. */
  kind: string;
  type?: string | null;
  message: string;
  line?: number | null;
}

export interface ScriptRun {
  id: string;
  status: JobStatus;
  version: number | null;
  fromStart: boolean;
  scheduled: boolean;
  error: ScriptError | null;
  stopping: boolean;
  tables: LoadedTable[];
  seconds: number | null;
  createdAt: string;
  startedAt: string | null;
  finishedAt: string | null;
}

export interface ScriptSummary {
  id: string;
  name: string;
  version: number;
  datasets: { id: string; name: string; label: string }[];
  schedule: Schedule | null;
  lastRun: ScriptRun | null;
  updatedAt: string;
}

export interface ScriptDataset {
  id: string;
  name: string;
  label: string;
  /** The table of the script that it holds. */
  table: string;
  refreshMode: RefreshMode;
  primaryKey: string[];
  rowCount: number | null;
  emptiedValues: number;
  loadedAt: string | null;
}

export interface Script {
  id: string;
  name: string;
  version: number;
  code: string;
  packages: string[];
  /** Where Python cannot make sense of the saved code. */
  problem: { line: number | null; message: string } | null;
  timeoutMinutes: number;
  maxMinutes: number;
  /** The names of its keys. Their values are never sent. */
  keys: string[];
  keysReadable: boolean;
  /** What opsis.state holds for the next run. */
  state: Record<string, unknown> | null;
  /** The tables that its last run saved. */
  tables: { name: string; rows: number; columns: string[] }[];
  datasets: ScriptDataset[];
  schedule: Schedule | null;
  lastRun: ScriptRun | null;
  createdAt: string;
  updatedAt: string;
}

export interface ScriptVersion {
  version: number;
  current: boolean;
  note: string | null;
  author: string | null;
  createdAt: string;
}

export interface TestTable {
  name: string;
  rows: number;
  columns: { name: string; type: string }[];
  sample: unknown[][];
  problem: string | null;
}

export interface ScriptTest {
  id: string;
  status: "starting" | "packages" | "running" | "done";
  log: string;
  seconds: number | null;
  error: ScriptError | null;
  /** Why it was ended before its end. What it had by then is shown. */
  ended: ScriptError | null;
  tables: TestTable[];
  state: Record<string, unknown> | null;
}

/** What a page sends to save or to try a script. In `keys`, null removes one. */
export interface ScriptInput {
  name?: string;
  code?: string;
  packages?: string[];
  keys?: Record<string, string | null>;
  timeoutMinutes?: number;
  baseVersion?: number;
}

// ---- what a script can use -----------------------------------------------------------------

/** What `opsis` offers a script, for the editor's suggestions and the help beside it. */
export const OFFERED = [
  {
    name: "save",
    insert: 'save("${1:orders}", ${2:rows})',
    example: 'opsis.save("orders", rows)',
    says: "Adds rows to a table: a list of dictionaries, one dictionary, or a pandas or Arrow table. Call it as often as you like.",
  },
  {
    name: "secret",
    insert: 'secret("${1:API_KEY}")',
    example: 'opsis.secret("API_KEY")',
    says: "One of the keys on this page. It is blacked out wherever the script's output is shown.",
  },
  {
    name: "state",
    insert: "state",
    example: 'opsis.state["since"] = "2026-01-31"',
    says: "A dictionary that the next run finds as this one left it, so it can ask only for what is new. A run that fails changes nothing in it.",
  },
  {
    name: "set_secret",
    insert: 'set_secret("${1:REFRESH_TOKEN}", ${2:value})',
    example: 'opsis.set_secret("REFRESH_TOKEN", new)',
    says: "Replaces one of the keys, for a service that hands out a new one each time.",
  },
  {
    name: "testing",
    insert: "testing",
    example: "if opsis.testing: break",
    says: "True in a test, so that it can stop early.",
  },
] as const;

export interface Template {
  id: string;
  label: string;
  code: string;
}

export const TEMPLATES: Template[] = [
  {
    id: "pages",
    label: "An API that answers in pages",
    code: `import opsis
import requests

page = 1
while True:
    answer = requests.get(
        "https://api.example.com/orders",
        params={"page": page},
        headers={"Authorization": "Bearer " + opsis.secret("API_KEY")},
        timeout=60,
    )
    answer.raise_for_status()
    rows = answer.json()
    if not rows:
        break
    opsis.save("orders", rows)
    print("Page", page, "with", len(rows), "rows")
    if opsis.testing:
        break  # one page is enough to try it out
    page += 1
`,
  },
  {
    id: "new",
    label: "An API, asked only for what is new",
    code: `import opsis
import requests

# The first run gets everything. Later ones start where the last one stopped.
# Load the table with "Update by key", so that a changed row replaces the old one.
since = opsis.state.get("since", "2000-01-01")

answer = requests.get(
    "https://api.example.com/orders",
    params={"updated_since": since},
    headers={"Authorization": "Bearer " + opsis.secret("API_KEY")},
    timeout=60,
)
answer.raise_for_status()
rows = answer.json()
opsis.save("orders", rows)

if rows:
    opsis.state["since"] = max(row["updated_at"] for row in rows)
print(len(rows), "rows changed since", since)
`,
  },
  {
    id: "file",
    label: "A CSV or Excel file on the web",
    code: `import opsis
import pandas

# For Excel: pandas.read_excel(address, sheet_name="Sheet1")
rows = pandas.read_csv("https://example.com/prices.csv")
opsis.save("prices", rows)
print(len(rows), "rows")
`,
  },
  { id: "empty", label: "An empty script", code: "import opsis\n\n" },
];

/** The packages in a text with one on each line (or separated by commas). */
export function packagesIn(text: string): string[] {
  return text
    .split(/[\n,]/)
    .map((line) => line.replace(/#.*$/, "").trim())
    .filter(Boolean);
}

/** A name for the dataset of a table: lower-case, and not one that is taken. */
export function datasetNameFor(table: string, taken: readonly string[]): string {
  let stem = table.toLowerCase().replace(/[^a-z0-9_]+/g, "_").replace(/^_+|_+$/g, "");
  if (!/^[a-z]/.test(stem)) stem = `t_${stem}`.replace(/_+$/, "");
  stem = stem.slice(0, 60);
  let name = stem;
  for (let n = 2; taken.includes(name); n += 1) name = `${stem}_${n}`;
  return name;
}

/** One line on why a run or a test ended. */
export function explain(error: ScriptError): string {
  if (error.kind !== "script") return error.message;
  const where = error.line ? `Line ${error.line}: ` : "";
  return `${where}${error.type ?? "Error"}${error.message ? `. ${error.message}` : ""}`;
}

export interface KnownTable {
  name: string;
  columns: string[];
  datasets: ScriptDataset[];
}

/** Every table the page knows of: from the test, the last run, and the datasets. */
export function knownTables(script: Script | null, test: ScriptTest | undefined): KnownTable[] {
  const found = new Map<string, KnownTable>();
  const note = (name: string, columns: string[]) => {
    const known = found.get(name);
    if (known) known.columns = columns.length ? columns : known.columns;
    else found.set(name, { name, columns, datasets: [] });
  };
  for (const table of script?.tables ?? []) note(table.name, table.columns);
  for (const table of test?.tables ?? []) note(table.name, table.columns.map((column) => column.name));
  for (const dataset of script?.datasets ?? []) {
    note(dataset.table, []);
    found.get(dataset.table)!.datasets.push(dataset);
  }
  return [...found.values()];
}

// ---- requests ---------------------------------------------------------------------------------

const FAST = 1500;

export const useScripts = () =>
  useQuery({
    queryKey: ["scripts"],
    queryFn: () => apiGet<ScriptSummary[]>("/api/scripts"),
    refetchInterval: (query) => (query.state.data?.some((s) => active(s.lastRun)) ? FAST : false),
  });

export const active = (run: ScriptRun | null | undefined) => run?.status === "queued" || run?.status === "running";

export const useScript = (id: string) =>
  useQuery({
    queryKey: ["scripts", id],
    queryFn: () => apiGet<Script>(`/api/scripts/${id}`),
    refetchInterval: (query) => (active(query.state.data?.lastRun) ? FAST : false),
  });

export const useScriptRuns = (id: string) =>
  useQuery({
    queryKey: ["scripts", id, "runs"],
    queryFn: () => apiGet<ScriptRun[]>(`/api/scripts/${id}/runs`),
    refetchInterval: (query) => (query.state.data?.some(active) ? FAST : false),
  });

export const useScriptRun = (id: string, run: string | null) =>
  useQuery({
    queryKey: ["scripts", id, "runs", run],
    queryFn: () => apiGet<ScriptRun & { log: string }>(`/api/scripts/${id}/runs/${run ?? ""}`),
    enabled: run !== null,
    refetchInterval: (query) => (query.state.data === undefined || active(query.state.data) ? FAST : false),
  });

export const useScriptVersions = (id: string, version: number) =>
  useQuery({
    queryKey: ["scripts", id, "versions", version],
    queryFn: () => apiGet<ScriptVersion[]>(`/api/scripts/${id}/versions`),
  });

export const useScriptVersion = (id: string, version: number | null) =>
  useQuery({
    queryKey: ["scripts", id, "version", version],
    queryFn: () => apiGet<{ version: number; code: string; packages: string[] }>(`/api/scripts/${id}/versions/${version ?? 0}`),
    enabled: version !== null,
    staleTime: Infinity,
  });

/** Which Python runs scripts, and the packages they have without asking. */
export const useScriptService = () =>
  useQuery({
    queryKey: ["script-service"],
    queryFn: () => apiGet<{ python: string; packages: Record<string, string>; maxMinutes: number }>("/api/scripts/about"),
    retry: false,
  });

/** A test, looked at until it is done. Each question waits a little for the end. */
export const useScriptTest = (test: string | null) =>
  useQuery({
    queryKey: ["script-test", test],
    queryFn: () => apiGet<ScriptTest>(`/api/scripts/tests/${test ?? ""}?wait=1`),
    enabled: test !== null,
    retry: false,
    refetchInterval: (query) => (query.state.status === "error" || query.state.data?.status === "done" ? false : 300),
    gcTime: 10 * 60_000,
  });

/** Changes to one script, each of which is shown at once by every page that lists it. */
export function useScriptActions(id: string) {
  const client = useQueryClient();
  const settled = () => {
    void client.invalidateQueries({ queryKey: ["scripts"] });
    void client.invalidateQueries({ queryKey: ["datasets"] });
    void client.invalidateQueries({ queryKey: ["jobs"] });
  };
  const path = `/api/scripts/${id}`;
  return {
    save: useMutation({
      mutationFn: (input: ScriptInput) => (id === "new" ? apiPost<Script>("/api/scripts", input) : apiPatch<Script>(path, input)),
      onSuccess: (saved) => {
        client.setQueryData(["scripts", saved.id], saved);
        settled();
      },
    }),
    test: useMutation({
      mutationFn: (input: ScriptInput & { scriptId: string | null; goOn: boolean }) => apiPost<{ id: string }>("/api/scripts/tests", input),
    }),
    stopTest: useMutation({ mutationFn: (test: string) => apiPost(`/api/scripts/tests/${test}/stop`) }),
    run: useMutation({ mutationFn: (fromStart: boolean) => apiPost<ScriptRun>(`${path}/runs`, { fromStart }), onSuccess: settled }),
    stop: useMutation({ mutationFn: (run: string) => apiPost(`${path}/runs/${run}/stop`), onSuccess: settled }),
    restore: useMutation({
      mutationFn: (version: number) => apiPost<Script>(`${path}/versions/${version}/restore`),
      onSuccess: settled,
    }),
    forget: useMutation({ mutationFn: () => apiDelete(`${path}/state`), onSuccess: settled }),
    remove: useMutation({ mutationFn: () => apiDelete(path), onSuccess: settled }),
    addDataset: useMutation({
      mutationFn: (input: { table: string; name: string; label: string; refreshMode: RefreshMode; primaryKey: string[] }) =>
        apiPost(`${path}/datasets`, input),
      onSuccess: settled,
    }),
  };
}

export type ScriptActions = ReturnType<typeof useScriptActions>;
