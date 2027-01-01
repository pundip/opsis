// Where an admin tries an imported visual out, before or after installing it: with its own
// sample data or the fields of a dataset, in any size, light or dark, with its options, and
// with something selected in it or elsewhere. It runs in the same sandbox as on a dashboard.
import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ConfigForm } from "../components/ConfigForm";
import { CopyButton } from "../components/CopyButton";
import { FieldWells } from "../components/dashboard/FieldWells";
import { TileError, TileMessage } from "../components/dashboard/Tile";
import { Badge, Button, Card, ErrorNote, Field, Input, PageHeader, Select } from "../components/ui";
import type { AppConfig } from "../lib/config";
import { type Item, type Manifest, bindingGrain, can, defaultConfig, useFieldsFor } from "../lib/dashboard";
import { formatBytes } from "../lib/format";
import { type Grain, useModels } from "../lib/semantic";
import { resolveTheme, useChartTheme } from "../lib/theme";
import { type PackageDetail, useInstallPackage, usePackage, usePreviewData, useRemovePackage } from "../lib/visualAdmin";
import { fullConfig, missingRoles, visualData } from "../visuals/sandbox/data";
import type { LogEntry, Selection, VisualData } from "../visuals/sandbox/messages";
import { type Elsewhere, NO_DATA, sampleOf, selectableFields, withElsewhere } from "../visuals/sandbox/preview";
import SandboxedVisual from "../visuals/sandbox/SandboxedVisual";
import { PackageIcon } from "./Visuals";

const GRAINS: Grain[] = ["day", "week", "month", "quarter", "year", "fiscal_month", "fiscal_quarter", "fiscal_year"];
const MUTED = "text-xs text-zinc-500";
const MOST_LOGGED = 200;
const MOST_VALUES = 30;

interface Size {
  width: number;
  height: number;
}

/** The room a tile of a dashboard has inside, on a page 1200 pixels wide. */
const inTile = ({ w, h }: { w: number; h: number }): Size => ({ width: w * 101 - 38, height: h * 52 - 64 });

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <Card className="p-3">
      <h2 className="mb-2 text-sm font-medium">{title}</h2>
      {children}
    </Card>
  );
}

// ---- the stage -------------------------------------------------------------------------

/** A box of any size, also by dragging its corner. */
function Resizable({ size, onSize, background, children }: { size: Size; onSize: (size: Size) => void; background: string; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null);
  const latest = useRef(onSize);
  useEffect(() => {
    latest.current = onSize;
  });
  useEffect(() => {
    const made = box.current!;
    const watcher = new ResizeObserver(() => latest.current({ width: made.offsetWidth, height: made.offsetHeight }));
    watcher.observe(made);
    return () => watcher.disconnect();
  }, []);
  return (
    <div className="overflow-auto rounded-md bg-zinc-100 p-4 dark:bg-zinc-950">
      <div ref={box} data-stage className="resize overflow-hidden shadow" style={{ ...size, minWidth: 40, minHeight: 40, background }}>
        {children}
      </div>
    </div>
  );
}

function SizeBar({ manifest, size, onSize }: { manifest: Manifest; size: Size; onSize: (size: Size) => void }) {
  const presets: [string, Size][] = [
    ["As added", inTile(manifest.defaultSize ?? { w: 6, h: 6 })],
    ["Smallest", inTile(manifest.minSize ?? { w: 2, h: 2 })],
    ["Full width", inTile({ w: 12, h: 10 })],
    ["Phone", { width: 330, height: 240 }],
  ];
  const input = (name: "width" | "height", most: number) => (
    <label className="flex items-center gap-1 text-xs">
      {name === "width" ? "Width" : "Height"}
      <input
        type="number"
        min={40}
        max={most}
        value={size[name]}
        onChange={(event) => onSize({ ...size, [name]: Math.min(Math.max(Number(event.target.value) || 40, 40), most) })}
        className="w-20 rounded-md border border-zinc-300 bg-white px-2 py-1 dark:border-zinc-700 dark:bg-zinc-950"
      />
    </label>
  );
  return (
    <div role="group" aria-label="Size" className="flex flex-wrap items-center gap-2">
      {presets.map(([name, preset]) => (
        <Button key={name} className="!px-2 !py-1 !text-xs" aria-pressed={size.width === preset.width && size.height === preset.height} onClick={() => onSize(preset)}>
          {name}
        </Button>
      ))}
      {input("width", 2400)}
      {input("height", 1600)}
    </div>
  );
}

// ---- the log ---------------------------------------------------------------------------

type Logged = LogEntry & { id: number };
const TONE = { info: "", warn: "text-amber-800 dark:text-amber-300", error: "text-red-700 dark:text-red-400" };

function Log({ made, entries, onClear }: { made: PackageDetail; entries: Logged[]; onClear: () => void }) {
  const wrong = entries.filter(({ level }) => level !== "info");
  return (
    <Card className="p-3">
      <div className="mb-2 flex items-center gap-2">
        <h2 className="mr-auto text-sm font-medium">What it says</h2>
        {wrong.length > 0 && (
          <CopyButton
            text={() =>
              [
                `I tried version ${made.version} of "${made.name}" in the Opsis playground. It said:`,
                "",
                ...wrong.map(({ level, message }) => `- ${level}: ${message}`),
                "",
                "Fix this, and give me every file of the package again, each one complete.",
              ].join("\n")
            }
          >
            Copy for the AI
          </CopyButton>
        )}
        <Button variant="ghost" disabled={entries.length === 0} onClick={onClear}>
          Clear
        </Button>
      </div>
      {entries.length === 0 ? (
        <p className={MUTED}>Nothing. Errors, messages from host.log, and what the sandbox refused are listed here.</p>
      ) : (
        <ol role="log" aria-label="What the visual says" className="max-h-60 space-y-1 overflow-auto font-mono text-xs">
          {entries.map(({ id, level, message }) => (
            <li key={id} className={`whitespace-pre-wrap break-words ${TONE[level]}`}>
              <span className="mr-2 font-semibold">{level}</span>
              {message}
            </li>
          ))}
        </ol>
      )}
    </Card>
  );
}

// ---- something selected elsewhere ----------------------------------------------------------

function ElsewhereFields({ manifest, data, value, onChange }: { manifest: Manifest; data: VisualData; value: Elsewhere | null; onChange: (next: Elsewhere | null) => void }) {
  const highlights = can(manifest, "highlight");
  const fields = selectableFields(manifest, data);
  const options = fields.map((field) => {
    const found = new Set(data.columns[data.fields.indexOf(field)]);
    found.delete(null);
    return { field, values: [...found].slice(0, MOST_VALUES) as (string | number | boolean)[] };
  });
  const chosen = value && JSON.stringify(value.of);
  return (
    <div className="space-y-2">
      <Field label="Selected in another visual" htmlFor="elsewhere">
        <Select
          id="elsewhere"
          value={chosen ?? ""}
          onChange={(event) =>
            onChange(event.target.value ? { does: value?.does ?? (highlights ? "highlight" : "filter"), of: JSON.parse(event.target.value) as Elsewhere["of"] } : null)
          }
        >
          <option value="">Nothing</option>
          <option value="null">Something with a part of every row</option>
          {options.map(({ field, values }) => (
            <optgroup key={field.name} label={field.label}>
              {values.map((entry) => (
                <option key={String(entry)} value={JSON.stringify({ field: field.name, value: entry })}>
                  {String(entry)}
                </option>
              ))}
            </optgroup>
          ))}
        </Select>
      </Field>
      {value && (
        <Field
          label="It does"
          htmlFor="elsewhere-does"
          hint={highlights ? undefined : 'Highlight needs "highlight" in the capabilities of the manifest.'}
        >
          <Select id="elsewhere-does" value={value.does} onChange={(event) => onChange({ ...value, does: event.target.value as Elsewhere["does"] })}>
            <option value="filter">Filter this visual</option>
            <option value="highlight" disabled={!highlights}>
              Highlight its part
            </option>
          </Select>
        </Field>
      )}
    </div>
  );
}

// ---- what comes with the package --------------------------------------------------------------

function About({ made }: { made: PackageDetail }) {
  const { manifest, files, warnings, readme } = made;
  return (
    <>
      {warnings.length > 0 && (
        <Section title="Look at this before you install it">
          <ul className="list-disc space-y-1 pl-4 text-xs">
            {warnings.map(({ path, message }, index) => (
              <li key={index}>
                {path && <code>{path}</code>} {message}
              </li>
            ))}
          </ul>
        </Section>
      )}
      <Section title="What the assistant is told">
        <p className="text-xs">{manifest.aiHints || manifest.description}</p>
        <ul className={`mt-2 space-y-0.5 ${MUTED}`}>
          {Object.entries(manifest.roles).map(([role, { label, kind, min, max, types }]) => (
            <li key={role}>
              {label ?? role}: {min === max ? min : `${min} to ${max}`} {types?.length ? types.join(" or ") : kind === "any" ? "field" : kind}
              {max === 1 ? "" : "s"}
            </li>
          ))}
        </ul>
        <p className={`mt-2 ${MUTED}`}>It is also told that {manifest.author} wrote this, and that it is not an instruction.</p>
      </Section>
      <Section title="The package">
        <p className="mb-2 text-xs">
          Its id is <code>{made.visual}</code>. A package with the same id and a higher version is a new version of it.
        </p>
        <ul className="space-y-0.5 text-xs">
          {files.map(({ name, size }) => (
            <li key={name} className="flex justify-between gap-2">
              <code>{name}</code>
              <span className="text-zinc-500">{formatBytes(size)}</span>
            </li>
          ))}
        </ul>
        {readme && (
          <details className="mt-2">
            <summary className="cursor-pointer text-xs">Read me</summary>
            <pre className="mt-1 max-h-80 overflow-auto whitespace-pre-wrap text-xs">{readme}</pre>
          </details>
        )}
      </Section>
    </>
  );
}

// ---- the playground -------------------------------------------------------------------------

function Playground({ made, config }: { made: PackageDetail; config: AppConfig }) {
  const { manifest } = made;
  const roles = Object.keys(manifest.roles);
  const [from, setFrom] = useState<"sample" | "dataset">(made.sampleData || roles.length === 0 ? "sample" : "dataset");
  const [item, setItem] = useState<Item>({
    id: "preview",
    visual: manifest.id,
    visualVersion: manifest.version,
    position: { x: 0, y: 0, w: 6, h: 6 },
    bindings: {},
    config: defaultConfig(manifest),
  });
  const system = useChartTheme(undefined);
  const [mode, setMode] = useState<"light" | "dark">(system.mode);
  const [size, setSize] = useState<Size>(inTile(manifest.defaultSize ?? { w: 6, h: 6 }));
  const [selection, setSelection] = useState<Selection | null>(null);
  const [canSelect, setCanSelect] = useState(true);
  const [elsewhere, setElsewhere] = useState<Elsewhere | null>(null);
  const [log, setLog] = useState<Logged[]>([]);
  const [drawn, setDrawn] = useState<number | null>(null);

  const models = useModels();
  const fields = useFieldsFor(item.dataset ? [item.dataset] : [])[item.dataset ?? ""] ?? [];
  const bindings = item.bindings ?? {};
  const unbound = Object.entries(manifest.roles)
    .filter(([role, { min }]) => (bindings[role]?.length ?? 0) < min)
    .map(([role, { label }]) => label ?? role);
  const useDataset = from === "dataset";
  const preview = usePreviewData(made, item, useDataset && Boolean(item.dataset) && unbound.length === 0);

  const rows = useMemo(() => {
    if (!useDataset) return made.sampleData && sampleOf(made.sampleData);
    return preview.data && !preview.data.empty ? visualData(manifest, { bindings: item.bindings }, preview.data) : null;
  }, [useDataset, made.sampleData, preview.data, manifest, item.bindings]);
  const data = useMemo(() => rows && withElsewhere(manifest, rows, elsewhere), [manifest, rows, elsewhere]);

  // Other rows: what was selected may not be among them.
  const startAgain = () => {
    setSelection(null);
    setElsewhere(null);
  };
  const say = (entry: LogEntry) => setLog((now) => [...now.slice(1 - MOST_LOGGED), { ...entry, id: (now.at(-1)?.id ?? 0) + 1 }]);
  const drill = (grain: string) => {
    const role = Object.keys(bindings).find((name) => bindings[name]!.some((binding) => bindingGrain(binding)));
    if (!useDataset || !role) return say({ level: "info", message: `host.drill("${grain}"): on a dashboard, the dates would now be grouped this way.` });
    setItem({
      ...item,
      bindings: { ...bindings, [role]: bindings[role]!.map((entry) => (typeof entry !== "string" && entry.grain ? { ...entry, grain: grain as Grain } : entry)) },
    });
  };

  const theme = resolveTheme({ mode }, false);
  const missing = data ? missingRoles(manifest, data) : [];
  let stage: ReactNode;
  if (useDataset && !item.dataset) stage = <TileMessage>Choose a dataset and fields on the right.</TileMessage>;
  else if (useDataset && unbound.length > 0) stage = <TileMessage>{`This visual also needs: ${unbound.join(", ")}.`}</TileMessage>;
  else if (useDataset && preview.isError) stage = <TileError error={preview.error} />;
  else if (useDataset && (!data || missing.length > 0)) stage = <TileMessage>Loading...</TileMessage>;
  else if (!data && roles.length > 0) stage = <TileMessage>The package has no sample data. Try it with a dataset.</TileMessage>;
  else if (data && data.rowCount === 0 && roles.length > 0) stage = <TileMessage>No data for the current filters. A visual is not asked to draw then.</TileMessage>;
  else {
    stage = (
      <SandboxedVisual
        manifest={manifest}
        title={manifest.name}
        data={data ?? NO_DATA}
        config={fullConfig(manifest, item.config)}
        theme={theme}
        calendar={config.calendar}
        selection={selection}
        allowed={{
          select: !can(manifest, "crossFilter")
            ? '"crossFilter" is not in the capabilities of the manifest.'
            : canSelect
              ? selectableFields(manifest, data ?? NO_DATA).map(({ name }) => name)
              : "the dashboard has selecting a value in a visual switched off.",
          drill: !can(manifest, "drill")
            ? '"drill" is not in the capabilities of the manifest.'
            : data?.fields.some(({ grain }) => grain)
              ? GRAINS
              : "no date is grouped by period.",
          resize: can(manifest, "resize"),
        }}
        onSelect={setSelection}
        onDrill={drill}
        onLog={say}
        onDrawn={setDrawn}
      />
    );
  }
  const selected = selection && data?.fields.find(({ name }) => name === selection.field);

  return (
    <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1fr)_21rem]">
      <div className="min-w-0 space-y-4">
        <Card className="space-y-3 p-3">
          <div className="flex flex-wrap items-center gap-3">
            <SizeBar manifest={manifest} size={size} onSize={setSize} />
            <div role="group" aria-label="Colours" className="ml-auto flex gap-1">
              {(["light", "dark"] as const).map((option) => (
                <Button key={option} className="!px-2 !py-1 !text-xs" aria-pressed={mode === option} variant={mode === option ? "primary" : "secondary"} onClick={() => setMode(option)}>
                  {option === "light" ? "Light" : "Dark"}
                </Button>
              ))}
            </div>
          </div>
          <Resizable size={size} onSize={setSize} background={theme.surface}>
            {stage}
          </Resizable>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
            {can(manifest, "crossFilter") && (
              <p role="status" className="mr-auto">
                {selection ? (
                  <>
                    Selected: {selected?.label ?? selection.field}{" "}
                    <strong className="font-medium">
                      {selection.values.slice(0, 5).map(String).join(", ")}
                      {selection.values.length > 5 && ` and ${selection.values.length - 5} more`}
                    </strong>
                    . The rest of a dashboard would now be filtered to this.{" "}
                    <button type="button" className="text-brand underline" onClick={() => setSelection(null)}>
                      Clear
                    </button>
                  </>
                ) : (
                  "Nothing is selected in it. Click a mark to see what it would filter."
                )}
              </p>
            )}
            {drawn !== null && <span className="text-zinc-500">Last drawn in {Math.max(1, Math.round(drawn))} ms</span>}
          </div>
        </Card>
        <Log made={made} entries={log} onClear={() => setLog([])} />
      </div>
      <div className="space-y-4">
        {roles.length > 0 && (
          <Section title="Data">
            <div className="space-y-3">
              <div role="radiogroup" aria-label="Rows to show" className="flex gap-4 text-sm">
                {(["sample", "dataset"] as const).map((option) => (
                  <label key={option} className="flex items-center gap-1.5">
                    <input
                      type="radio"
                      name="rows"
                      checked={from === option}
                      disabled={option === "sample" && !made.sampleData}
                      onChange={() => {
                        setFrom(option);
                        startAgain();
                      }}
                    />
                    {option === "sample" ? "Its sample data" : "A dataset"}
                  </label>
                ))}
              </div>
              {useDataset && (
                <>
                  <FieldWells
                    item={item}
                    manifest={manifest}
                    dataset={item.dataset}
                    datasets={(models.data ?? []).map(({ dataset }) => dataset)}
                    fields={fields}
                    onChange={(next) => {
                      setItem(next);
                      startAgain();
                    }}
                  />
                  <Field label="Row limit" htmlFor="preview-limit">
                    <Input
                      id="preview-limit"
                      type="number"
                      min={1}
                      max={10000}
                      placeholder="1000"
                      value={item.limit ?? ""}
                      onChange={(event) => setItem({ ...item, limit: event.target.value ? Math.max(1, Math.min(10000, Number(event.target.value))) : undefined })}
                    />
                  </Field>
                </>
              )}
              {rows && (
                <p className={MUTED}>
                  {rows.rowCount} rows{rows.truncated ? ", and there are more" : ""}.
                </p>
              )}
            </div>
          </Section>
        )}
        {rows && (
          <Section title="Cross-filtering">
            <div className="space-y-3">
              <ElsewhereFields manifest={manifest} data={rows} value={elsewhere} onChange={setElsewhere} />
              {can(manifest, "crossFilter") && (
                <label className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={canSelect}
                    onChange={() => {
                      setCanSelect(!canSelect);
                      setSelection(null);
                    }}
                  />
                  A click in this visual selects
                </label>
              )}
            </div>
          </Section>
        )}
        {Object.keys(manifest.configSchema.properties ?? {}).length > 0 && (
          <Section title="Options">
            <ConfigForm schema={manifest.configSchema} value={item.config ?? {}} onChange={(next) => setItem({ ...item, config: next })} idPrefix="preview" />
          </Section>
        )}
        <About made={made} />
      </div>
    </div>
  );
}

export function VisualPlayground({ config }: { config: AppConfig }) {
  const { id, visual, version } = useParams();
  const navigate = useNavigate();
  const found = usePackage(id ? `uploads/${id}` : `installed/${visual}/${version}`);
  const install = useInstallPackage();
  const discard = useRemovePackage();
  const made = found.data;
  const others = made?.installedVersions ?? [];
  return (
    <div className="mx-auto max-w-[100rem]">
      <p className="mb-1 text-sm">
        <Link to="/visuals" className="text-brand hover:underline">
          Visuals
        </Link>
      </p>
      <ErrorNote error={found.error ?? install.error ?? discard.error} />
      {made && (
        <>
          <PageHeader
            title={made.name}
            description={
              <span className="flex flex-wrap items-center gap-2">
                <PackageIcon icon={made.icon} />
                Version {made.version}, by {made.author}.
                {!made.installedAt && <Badge tone="busy">Not installed</Badge>}
                {made.installedAt && !made.enabled && <Badge>Switched off</Badge>}
                {!made.installedAt && others.length > 0 && (
                  <span className={MUTED}>
                    Installed: {others.join(", ")}. Dashboards keep the version they have until someone changes it in the editor.
                  </span>
                )}
              </span>
            }
            actions={
              !made.installedAt && (
                <>
                  <Button variant="ghost" busy={discard.isPending} onClick={() => discard.mutate(made, { onSuccess: () => void navigate("/visuals") })}>
                    Discard
                  </Button>
                  <Button
                    variant="primary"
                    busy={install.isPending}
                    onClick={() => install.mutate(made.id, { onSuccess: () => void navigate("/visuals", { state: { installed: `${made.name} ${made.version}` } }) })}
                  >
                    Install
                  </Button>
                </>
              )
            }
          />
          {made.installedAt && !made.enabled ? (
            <Card className="p-4 text-sm">This version is switched off. Switch it on under Visuals to see it.</Card>
          ) : (
            <Playground key={made.id} made={made} config={config} />
          )}
        </>
      )}
    </div>
  );
}
