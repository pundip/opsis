// "Ask the agent" in SQL Lab and the transform editor (BUILD_BRIEF_V2 4.4). It writes,
// fixes or explains SQL: it may try drafts as you (your row-level security applies),
// then proposes SQL with a short explanation and a preview. Nothing changes until you
// choose to use it, and nothing is saved until you save.
import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { errorText } from "../../lib/api";
import { type AgentAsk, type AgentDone, type AgentTry, type StepError, askAboutSql } from "../../lib/transforms";
import { Button } from "../ui";
import { ResultGrid } from "./ResultGrid";

interface Props {
  where: AgentAsk["where"];
  /** The SQL in the editor now. */
  sql: string;
  /** The error of the last run, for "fix it". */
  error: StepError | null;
  definition?: AgentAsk["definition"];
  stepId?: string;
  /** Put the proposed SQL in the editor. */
  onUse: (sql: string) => void;
}

export function AgentPanel({ where, sql, error, definition, stepId, onUse }: Props) {
  const [request, setRequest] = useState("");
  const [tries, setTries] = useState<AgentTry[]>([]);
  const [done, setDone] = useState<AgentDone | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const stop = useRef<AbortController | null>(null);

  async function ask(explain: boolean, text: string) {
    setTries([]);
    setDone(null);
    setFailed(null);
    setRunning(true);
    const controller = new AbortController();
    stop.current = controller;
    try {
      const body: AgentAsk = {
        where,
        request: text,
        sql: sql.trim() || undefined,
        error: error ? { message: error.message, line: error.line, column: error.column } : null,
        explain,
        ...(where === "transform" ? { definition, stepId } : {}),
      };
      const answer = await askAboutSql(body, (step) => setTries((found) => [...found, step]), controller.signal);
      setDone(answer);
      if (!answer) setFailed("The agent stopped before it answered.");
    } catch (problem) {
      if (!controller.signal.aborted) setFailed(errorText(problem));
    } finally {
      setRunning(false);
      stop.current = null;
    }
  }

  const fixable = Boolean(error) && Boolean(sql.trim());
  return (
    <section aria-label="Ask the agent" className="space-y-3">
      <form
        className="space-y-2"
        onSubmit={(event) => {
          event.preventDefault();
          if (request.trim()) void ask(false, request.trim());
        }}
      >
        <label htmlFor={`agent-${where}`} className="block text-sm font-medium">
          What should the SQL do?
        </label>
        <textarea
          id={`agent-${where}`}
          rows={3}
          maxLength={4000}
          value={request}
          onChange={(event) => setRequest(event.target.value)}
          placeholder={where === "transform" ? "Add a column with the amount including 10% GST" : "Total amount by region this year"}
          className="w-full rounded-md border border-zinc-300 bg-white px-2.5 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-950"
        />
        <div className="flex flex-wrap gap-2">
          <Button type="submit" variant="primary" busy={running} disabled={!request.trim()}>
            Ask
          </Button>
          <Button disabled={running || !fixable} title={fixable ? undefined : "Run it first: fixing needs an error."} onClick={() => void ask(false, request.trim() || "Fix the error.")}>
            Fix the error
          </Button>
          <Button disabled={running || !sql.trim()} onClick={() => void ask(true, request.trim() || "What does this SQL do?")}>
            Explain this SQL
          </Button>
          {running && (
            <Button variant="ghost" onClick={() => stop.current?.abort()}>
              Stop
            </Button>
          )}
        </div>
        <p className="text-xs text-zinc-500">
          The agent sees the tables you may read and their columns, and tries its drafts as you. It saves nothing.
        </p>
      </form>

      {tries.length > 0 && (
        <ol aria-label="What the agent tried" className="space-y-1 text-xs">
          {tries.map((step, index) => (
            <li key={index} className={step.ok ? "text-emerald-700 dark:text-emerald-400" : "text-amber-700 dark:text-amber-400"}>
              Try {index + 1}: {step.ok ? "it ran" : `${step.error?.title ?? "it failed"}: ${step.error?.message ?? ""}`}
            </li>
          ))}
        </ol>
      )}
      {failed && (
        <p role="alert" className="text-sm text-red-700 dark:text-red-400">
          {failed}
          {/no AI provider|workspace's key/i.test(failed) && (
            <>
              {" "}
              <Link to="/account" className="text-brand underline">
                Your account
              </Link>{" "}
              shows what you may use.
            </>
          )}
        </p>
      )}
      {done && (
        <div role="status" className="space-y-2">
          {done.message && <p className="text-sm text-amber-700 dark:text-amber-400">{done.message}</p>}
          {done.answer && !done.proposal && <p className="text-sm whitespace-pre-wrap">{done.answer}</p>}
          {done.proposal && (
            <div className="space-y-2 rounded-md border border-zinc-200 p-2 dark:border-zinc-800">
              <p className="text-sm font-medium">The agent proposes</p>
              <p className="text-sm whitespace-pre-wrap">{done.proposal.explanation}</p>
              <pre aria-label="Proposed SQL" className="max-h-48 overflow-auto rounded bg-zinc-50 p-2 font-mono text-xs whitespace-pre-wrap dark:bg-zinc-950">
                {done.proposal.sql}
              </pre>
              {done.preview?.error ? (
                <p className="text-xs text-red-700 dark:text-red-400">
                  It does not run as it is: {done.preview.error.message}
                </p>
              ) : done.preview?.columns ? (
                <ResultGrid label="Preview of the proposed SQL" result={done.preview} height={180} />
              ) : null}
              <div className="flex gap-2">
                <Button variant="primary" onClick={() => onUse(done.proposal!.sql)}>
                  Use this SQL
                </Button>
                <Button variant="ghost" onClick={() => setDone(null)}>
                  Discard
                </Button>
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
