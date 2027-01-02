// What a script printed, why it ended, and the rows that a test got.
import { useEffect, useRef } from "react";
import { formatNumber } from "../../lib/format";
import { type ScriptError, type ScriptTest, explain } from "../../lib/scripts";
import { DataGrid } from "../table/DataGrid";
import { ErrorNote } from "../ui";

export function ScriptLog({ text, label }: { text: string; label: string }) {
  const box = useRef<HTMLPreElement>(null);
  const atEnd = useRef(true);
  useEffect(() => {
    // Follow the end, unless the reader has scrolled up.
    if (atEnd.current && box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [text]);
  return (
    <pre
      ref={box}
      role="log"
      aria-label={label}
      tabIndex={0}
      onScroll={(event) => {
        const at = event.currentTarget;
        atEnd.current = at.scrollHeight - at.scrollTop - at.clientHeight < 20;
      }}
      className="max-h-72 overflow-auto rounded-md bg-zinc-100 p-3 font-mono text-xs whitespace-pre-wrap break-words dark:bg-zinc-950"
    >
      {text || "It printed nothing."}
    </pre>
  );
}

export function ScriptProblem({ error }: { error: ScriptError | null }) {
  return error ? <ErrorNote error={new Error(explain(error))} /> : null;
}

const DOING = { starting: "Starting", packages: "Installing its packages", running: "Running", done: "Done" };

export function TestResult({ test }: { test: ScriptTest }) {
  const took = test.seconds === null ? "" : ` ${test.status === "done" ? "in" : "for"} ${Math.round(test.seconds * 10) / 10} s`;
  const stopped = test.error ?? test.ended;
  return (
    <div className="grid grid-cols-1 gap-3">
      <p role="status" className="text-sm text-zinc-600 dark:text-zinc-400">
        {test.status === "done" && stopped ? `Ended${took}` : `${DOING[test.status]}${took}`}. A test loads nothing.
      </p>
      <ScriptProblem error={stopped} />
      <ScriptLog text={test.log} label="Output of the test" />
      {test.tables.map((table) => (
        <section key={table.name} aria-label={`Table ${table.name}`}>
          <h3 className="mb-1 text-sm font-medium">
            <span className="font-mono">{table.name}</span>{" "}
            <span className="font-normal text-zinc-500">
              {formatNumber(table.rows)} {table.rows === 1 ? "row" : "rows"}
              {table.sample.length < table.rows && `, the first ${formatNumber(table.sample.length)} shown`}
            </span>
          </h3>
          {table.problem ? (
            <ErrorNote error={new Error(table.problem)} />
          ) : (
            <DataGrid
              label={`Rows of ${table.name}`}
              columns={table.columns}
              rowCount={table.sample.length}
              rowAt={(index) => table.sample[index]}
              height={Math.min(320, 60 + table.sample.length * 30)}
            />
          )}
        </section>
      ))}
      {test.state && (
        <p className="text-xs text-zinc-500">
          A run would remember <code className="break-all">{JSON.stringify(test.state)}</code>
        </p>
      )}
    </div>
  );
}
