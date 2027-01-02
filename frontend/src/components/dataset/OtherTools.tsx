// A table for other tools (v3 L4, ADR-048): downloading it, and the text that reads it from
// Python, Power BI, Excel or Google Sheets.
import { type ReactNode, useState } from "react";
import { Link } from "react-router-dom";
import type { AppConfig } from "../../lib/config";
import { formatDateTime } from "../../lib/format";
import { url } from "../../lib/runtime";
import { type OpenTable, TOOLS, type Tool, onlyNearby, textFor, useOpenTable } from "../../lib/tables";
import { CopyButton } from "../CopyButton";
import { Card, ErrorNote, Field, Select } from "../ui";

const CODE = "rounded bg-zinc-100 px-1 py-0.5 font-mono text-xs dark:bg-zinc-800";
const DOWNLOAD =
  "inline-flex items-center rounded-md border border-zinc-300 bg-white px-3 py-1.5 text-sm font-medium text-zinc-800 hover:bg-zinc-50 touch:min-h-11 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100 dark:hover:bg-zinc-800";

/** What to do with the text, step by step. */
function steps(tool: Tool, table: OpenTable, signIn: boolean): ReactNode[] {
  const token = (
    <Link to={`/tokens?table=${table.id}`} className="text-brand underline">
      Make an access token for this table
    </Link>
  );
  const signingIn = signIn ? (
    <>
      When it asks how to sign in, choose <strong>Basic</strong>. The user name can be anything, and the password is the
      access token.
    </>
  ) : (
    <>
      When it asks how to sign in, choose <strong>Anonymous</strong>.
    </>
  );
  if (tool === "python") {
    return [
      ...(signIn ? [<>{token}, and put it in the environment variable <code className={CODE}>OPSIS_TOKEN</code>.</>] : []),
      <>Run this text.</>,
    ];
  }
  if (tool === "sheets") {
    return [
      <>{token}.</>,
      <>In the spreadsheet, open <strong>Extensions</strong>, <strong>Apps Script</strong>, and replace what is there with this text.</>,
      <>
        Under <strong>Project Settings</strong>, add a script property with the name <code className={CODE}>OPSIS_TOKEN</code> and the
        access token as its value.
      </>,
      <>Run it. To have it run regularly, add a trigger.</>,
    ];
  }
  return [
    ...(signIn ? [<>{token}.</>] : []),
    tool === "powerbi" ? (
      <>
        In Power BI Desktop, choose <strong>Get data</strong>, <strong>Blank query</strong>, and then <strong>Advanced Editor</strong>.
      </>
    ) : (
      <>
        On Excel's <strong>Data</strong> tab, choose <strong>Get Data</strong>, <strong>From Other Sources</strong>,{" "}
        <strong>Blank Query</strong>, and then <strong>Advanced Editor</strong>.
      </>
    ),
    <>Replace what is there with this text.</>,
    signingIn,
  ];
}

interface Props {
  name: string;
  snapshotId: string | undefined;
  config: AppConfig;
}

/** Downloads and texts, for use inside a card or a tab. */
export function OtherTools({ name, snapshotId, config }: Props) {
  const table = useOpenTable(name, snapshotId);
  const [tool, setTool] = useState<Tool | "">("");
  const signIn = config.authMode !== "none";
  if (snapshotId === undefined) return <p className="text-sm text-zinc-500">There is no data yet.</p>;
  if (table.isError) return <ErrorNote error={table.error} />;
  if (!table.data) return <p className="text-sm text-zinc-500">Loading...</p>;
  const nearby = tool === "sheets" && onlyNearby(table.data.addresses.json);
  const text = tool && textFor(tool, table.data, signIn);
  return (
    <div className="space-y-4 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <a href={url(`/api/tables/${name}.csv?bom=true`)} download className={DOWNLOAD}>
          Download CSV
        </a>
        <a href={url(`/api/tables/${name}.parquet`)} download className={DOWNLOAD}>
          Download Parquet
        </a>
        <span className="text-zinc-600 dark:text-zinc-400">
          Every row that you may see, as of {formatDateTime(table.data.dataAsOf, config.calendar.timezone)}.
        </span>
      </div>
      <div className="max-w-xs">
        <Field label="Read it from another tool" htmlFor="other-tool">
          <Select id="other-tool" value={tool} onChange={(event) => setTool(event.target.value as Tool | "")}>
            <option value="">Choose a tool</option>
            {Object.entries(TOOLS).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      {nearby && (
        <p role="note" className="rounded-md border border-amber-300 bg-amber-50 p-3 dark:border-amber-900 dark:bg-amber-950/40">
          Google cannot reach <code className={CODE}>{new URL(table.data.addresses.json).host}</code>, which only this computer or your
          own network knows. This needs an Opsis with an address on the internet.
        </p>
      )}
      {tool && (
        <>
          <ol className="list-decimal space-y-1 pl-5">
            {steps(tool, table.data, signIn).map((step, index) => (
              <li key={index}>{step}</li>
            ))}
          </ol>
          <div>
            <pre
              aria-label={`Text for ${TOOLS[tool]}`}
              tabIndex={0}
              className="max-h-96 overflow-auto rounded-md bg-zinc-100 p-3 font-mono text-xs dark:bg-zinc-950"
            >
              {text}
            </pre>
            <div className="mt-2">
              <CopyButton text={() => text}>Copy the text</CopyButton>
            </div>
          </div>
        </>
      )}
      <p className="text-zinc-600 dark:text-zinc-400">
        Anything else that can read a web address can read{" "}
        <code className={`${CODE} break-all`}>{table.data.addresses.csv}</code>. With <code className={CODE}>.json</code> or{" "}
        <code className={CODE}>.parquet</code> at its end, it is a file of that kind.{" "}
        {signIn && "It takes an access token as a bearer token, or as the password of a basic sign-in. "}
        Every reading is in the audit log.
      </p>
    </div>
  );
}

export function OtherToolsCard(props: Props) {
  return (
    <section aria-labelledby="other-tools" className="mb-5">
      <h2 id="other-tools" className="mb-2 text-base font-semibold">
        Use in other tools
      </h2>
      <Card className="p-4">
        <OtherTools {...props} />
      </Card>
    </section>
  );
}
