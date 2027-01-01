// Imported visuals, for admins: have an AI write one, upload a package or the files of one,
// and look after those that are installed. The playground (VisualPlayground.tsx) is where an
// upload is tried out and installed.
import { type DragEvent, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { CopyButton } from "../components/CopyButton";
import { Badge, Button, Card, Empty, ErrorNote, Field, PageHeader, ROW, TD, TH } from "../components/ui";
import { ApiError } from "../lib/api";
import { formatBytes, timeAgo } from "../lib/format";
import { filesInAnswer, zipOf } from "../lib/packageFiles";
import { url } from "../lib/runtime";
import {
  type VisualPackage,
  packageFile,
  packagePath,
  useAuthoringPrompt,
  useRemovePackage,
  useSwitchPackage,
  useUploadPackage,
  useVisualAdmin,
} from "../lib/visualAdmin";

const AREA = "w-full rounded-md border border-zinc-300 bg-white p-2 text-sm dark:border-zinc-700 dark:bg-zinc-950";
const MUTED = "text-sm text-zinc-600 dark:text-zinc-400";

/** Where the person's own words go in the prompt (sdk/visuals/AUTHORING_PROMPT.md). */
const PLACEHOLDER = /^\(Replace this line.*$/m;

function WriteCard() {
  const prompt = useAuthoringPrompt();
  const [wanted, setWanted] = useState("");
  return (
    <Card className="p-4">
      <h2 className="mb-1 font-medium">Have an AI write one</h2>
      <p className={`mb-3 ${MUTED}`}>
        Describe the visual, copy the prompt and give it to any AI. The prompt has everything it needs to know about Opsis.
      </p>
      <Field label="The visual you want" htmlFor="visual-wanted">
        <textarea
          id="visual-wanted"
          rows={4}
          className={AREA}
          placeholder="For example: a calendar with a square for each day, darker for a higher amount. Clicking a day filters the dashboard."
          value={wanted}
          onChange={(event) => setWanted(event.target.value)}
        />
      </Field>
      <div className="mt-3">
        <CopyButton
          variant="primary"
          disabled={!prompt.data}
          text={() => (wanted.trim() ? prompt.data!.prompt.replace(PLACEHOLDER, () => wanted.trim()) : prompt.data!.prompt)}
        >
          Copy the prompt
        </CopyButton>
      </div>
      <ErrorNote error={prompt.error} />
    </Card>
  );
}

/** What an AI should be told, so that its next try is better. */
const forTheAi = (details: { path?: string; message: string }[]) =>
  [
    "Opsis refused the package:",
    "",
    ...details.map(({ path, message }) => `- ${path ? `${path}: ` : ""}${message}`),
    "",
    "Fix this, and give me every file of the package again, each one complete.",
  ].join("\n");

async function readFiles(chosen: File[]): Promise<Blob> {
  const [first] = chosen;
  if (chosen.length === 1 && /\.(opsisviz|zip)$/i.test(first!.name)) return first!;
  const files = new Map<string, Uint8Array<ArrayBuffer>>();
  for (const file of chosen) files.set(file.name, new Uint8Array(await file.arrayBuffer()));
  return zipOf(files);
}

function UploadCard() {
  const upload = useUploadPackage();
  const navigate = useNavigate();
  const [over, setOver] = useState(false);
  const [answer, setAnswer] = useState("");
  const [problem, setProblem] = useState<Error | null>(null);
  const details = upload.error instanceof ApiError ? upload.error.details : [];

  const send = (made: Promise<Blob>) => {
    setProblem(null);
    upload.reset();
    made.then(
      (file) => upload.mutate(file, { onSuccess: (found) => void navigate(`/visuals/${packagePath(found)}`) }),
      () => setProblem(new Error("These files could not be read. Choose files, not a folder.")),
    );
  };
  const choose = (list: FileList | null) => {
    if (list && list.length > 0) send(readFiles([...list]));
  };
  const readAnswer = () => {
    const { files, unfinished } = filesInAnswer(answer);
    if (unfinished) return setProblem(new Error(`The answer stops in the middle of ${unfinished}. Ask the AI to go on, and paste all of it.`));
    if (files.size === 0) {
      return setProblem(new Error("There are no files in this text. Each file must be in a code block that has its name, as the prompt asks."));
    }
    send(Promise.resolve(zipOf(new Map([...files].map(([name, text]) => [name, new TextEncoder().encode(text)])))));
  };
  const drag = (inside: boolean) => (event: DragEvent) => {
    event.preventDefault();
    setOver(inside);
  };

  return (
    <Card className="p-4">
      <h2 className="mb-1 font-medium">Import one</h2>
      <p className={`mb-3 ${MUTED}`}>Opsis checks the package, and you try it out before anyone can use it.</p>
      <label
        htmlFor="package-file"
        className={`block cursor-pointer rounded-md border-2 border-dashed p-5 text-center text-sm focus-within:border-brand ${over ? "border-brand" : "border-zinc-300 dark:border-zinc-700"}`}
        onDragOver={drag(true)}
        onDragLeave={drag(false)}
        onDrop={(event) => {
          drag(false)(event);
          choose(event.dataTransfer.files);
        }}
      >
        <span className="font-medium text-brand">{upload.isPending ? "Checking..." : "Choose a package"}</span>
        <span className="mt-1 block text-xs text-zinc-500">A .opsisviz file, or all the files of one together. Or drop them here.</span>
        <input
          id="package-file"
          type="file"
          multiple
          accept=".opsisviz,.zip,.json,.js,.mjs,.css,.svg,.png,.md,.txt"
          className="sr-only"
          onChange={(event) => {
            choose(event.target.files);
            event.target.value = ""; // so that the same file can be chosen again
          }}
        />
      </label>
      <details className="mt-3">
        <summary className="cursor-pointer text-sm">Or paste the AI's whole answer</summary>
        <textarea
          aria-label="The AI's answer"
          rows={5}
          className={`mt-2 font-mono text-xs ${AREA}`}
          value={answer}
          onChange={(event) => setAnswer(event.target.value)}
        />
        <div className="mt-2">
          <Button disabled={!answer.trim()} busy={upload.isPending} onClick={readAnswer}>
            Import the files in it
          </Button>
        </div>
      </details>
      {details.length > 0 ? (
        <div role="alert" className="mt-3 rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-300">
          <p className="mb-1 font-medium">{upload.error!.message}</p>
          <ul className="mb-2 max-h-64 list-disc space-y-1 overflow-auto pl-5">
            {details.map(({ path, message }, index) => (
              <li key={index} className="break-words">
                {path && <code className="text-xs">{path}</code>} {message}
              </li>
            ))}
          </ul>
          <CopyButton text={() => forTheAi(details)}>Copy for the AI</CopyButton>
        </div>
      ) : (
        <div className="mt-3">
          <ErrorNote error={problem ?? upload.error} />
        </div>
      )}
    </Card>
  );
}

export function PackageIcon({ icon }: { icon: string | null }) {
  return icon ? <img src={icon} alt="" className="size-6 shrink-0" /> : <span aria-hidden className="grid size-6 shrink-0 place-items-center rounded bg-zinc-200 text-xs dark:bg-zinc-700">?</span>;
}

function Name({ made }: { made: VisualPackage }) {
  return (
    <div className="flex items-start gap-2">
      <PackageIcon icon={made.icon} />
      <div className="min-w-0">
        <Link to={`/visuals/${packagePath(made)}`} className="font-medium text-brand hover:underline">
          {made.name}
        </Link>{" "}
        <span className="text-zinc-500">{made.version}</span> <code className="text-xs text-zinc-500">{made.visual}</code>
        <p className="text-xs text-zinc-500">
          By {made.author}. {made.description}
        </p>
      </div>
    </div>
  );
}

function UsedBy({ made }: { made: VisualPackage }) {
  const { usedBy } = made;
  if (usedBy.length === 0) return <span className="text-zinc-500">No dashboard</span>;
  return (
    <details>
      <summary className="cursor-pointer">
        {usedBy.length} dashboard{usedBy.length === 1 ? "" : "s"}
      </summary>
      <ul className="mt-1 space-y-0.5 text-xs">
        {usedBy.map((used) => (
          <li key={used.id}>
            <Link to={`/dashboards/${used.id}`} className="text-brand hover:underline">
              {used.title}
            </Link>{" "}
            <span className="text-zinc-500">({used.draft && used.published ? "draft and published" : used.published ? "published" : "draft"})</span>
          </li>
        ))}
      </ul>
    </details>
  );
}

function Installed({ packages }: { packages: VisualPackage[] }) {
  const change = useSwitchPackage();
  const remove = useRemovePackage();
  return (
    <section aria-labelledby="installed-visuals">
      <h2 id="installed-visuals" className="mb-2 text-lg font-medium">
        Installed
      </h2>
      <ErrorNote error={change.error ?? remove.error} />
      <Card className="overflow-x-auto">
        {packages.length === 0 ? (
          <Empty>No visual has been imported yet. The built-in ones are always there.</Empty>
        ) : (
          <table className="w-full min-w-[44rem]">
            <thead>
              <tr>
                {["Visual", "Used by", "Installed", "Actions"].map((title) => (
                  <th key={title} className={TH}>
                    {title}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {packages.map((made) => (
                <tr key={made.id} className={ROW}>
                  <td className={TD}>
                    <Name made={made} />
                  </td>
                  <td className={TD}>
                    <UsedBy made={made} />
                  </td>
                  <td className={`${TD} whitespace-nowrap`}>
                    <Badge tone={made.enabled ? "good" : "neutral"}>{made.enabled ? "On" : "Off"}</Badge>
                    <p className="mt-1 text-xs text-zinc-500">
                      {timeAgo(made.installedAt!)}
                      {made.installedBy && `, by ${made.installedBy}`}
                    </p>
                  </td>
                  <td className={TD}>
                    <div className="flex flex-wrap gap-1">
                      <Button
                        variant="ghost"
                        busy={change.isPending && change.variables.made.id === made.id}
                        title={made.enabled ? "Its tiles then say that it is off. No dashboard changes." : "Its tiles show it again."}
                        onClick={() => change.mutate({ made, enabled: !made.enabled })}
                      >
                        {made.enabled ? "Switch off" : "Switch on"}
                      </Button>
                      <a href={url(packageFile(made))} download className="rounded-md px-3 py-1.5 text-sm font-medium text-zinc-700 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800">
                        Download
                      </a>
                      <Button
                        variant="ghost"
                        disabled={made.usedBy.length > 0}
                        busy={remove.isPending && remove.variables.id === made.id}
                        title={made.usedBy.length > 0 ? "Dashboards use it. Change those first, or switch it off." : undefined}
                        onClick={() => {
                          if (window.confirm(`Remove ${made.name} ${made.version}? Older versions of dashboards that had it then show an empty tile.`)) remove.mutate(made);
                        }}
                      >
                        Remove
                      </Button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </section>
  );
}

function Waiting({ packages }: { packages: VisualPackage[] }) {
  const discard = useRemovePackage();
  if (packages.length === 0) return null;
  return (
    <section aria-labelledby="waiting-visuals">
      <h2 id="waiting-visuals" className="mb-2 text-lg font-medium">
        Not installed yet
      </h2>
      <ErrorNote error={discard.error} />
      <Card>
        <ul>
          {packages.map((made, index) => (
            <li key={made.id} className={`flex flex-wrap items-center gap-3 p-3 text-sm ${index > 0 ? ROW : ""}`}>
              <div className="mr-auto max-w-2xl">
                <Name made={made} />
              </div>
              <span className="text-xs text-zinc-500">
                {formatBytes(made.size)}, uploaded {timeAgo(made.uploadedAt)}
                {made.uploadedBy && ` by ${made.uploadedBy}`}
              </span>
              <Button variant="ghost" busy={discard.isPending && discard.variables.id === made.id} onClick={() => discard.mutate(made)}>
                Discard
              </Button>
            </li>
          ))}
        </ul>
      </Card>
      <p className="mt-1 text-xs text-zinc-500">Uploads that nobody installs are deleted after 7 days.</p>
    </section>
  );
}

export function Visuals() {
  const packages = useVisualAdmin();
  // What the playground has just installed.
  const installed = (useLocation().state as { installed?: string } | null)?.installed;
  return (
    <div className="mx-auto max-w-5xl">
      <PageHeader
        title="Visuals"
        description="Import visuals that you, a colleague or an AI made. Each runs shut off from Opsis and from the network, and gets only the rows of its own fields."
      />
      {installed && (
        <p role="status" className="mb-5 rounded-md border border-emerald-300 bg-emerald-50 px-3 py-2 text-sm dark:border-emerald-900 dark:bg-emerald-950/40">
          {installed} is installed. It is now under Add in the dashboard editor, and the assistant knows it.
        </p>
      )}
      <div className="mb-6 grid items-start gap-5 md:grid-cols-2">
        <WriteCard />
        <UploadCard />
      </div>
      <ErrorNote error={packages.error} />
      {packages.data && (
        <div className="space-y-6">
          <Waiting packages={packages.data.uploads} />
          <Installed packages={packages.data.installed} />
        </div>
      )}
    </div>
  );
}
