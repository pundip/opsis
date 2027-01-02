// What happened to a dataset's columns in the source: what is gone, with what uses it, and what
// each load found out.
import type { ColumnChanges } from "../../lib/data";
import { columnChangeText, usesText } from "../../lib/datasets";
import { formatDateTime } from "../../lib/format";
import { Card } from "../ui";

export function ColumnChangesCard({ changes, timezone }: { changes: ColumnChanges; timezone: string }) {
  const { missing, log } = changes;
  return (
    <section aria-labelledby="column-changes" className="mb-5">
      <h2 id="column-changes" className="mb-2 text-base font-semibold">
        Columns that changed in the source
      </h2>
      <Card className="p-3 text-sm">
        {missing.length > 0 && (
          <ul
            aria-label="Columns that are gone"
            className="mb-2 space-y-1 rounded-md border border-amber-300 bg-amber-50 p-3 dark:border-amber-900 dark:bg-amber-950/40"
          >
            {missing.map((gone) => {
              const users = usesText(gone);
              return (
                <li key={gone.column}>
                  <strong>{gone.column}</strong> is not in the source any more.{" "}
                  {gone.kept
                    ? "The table keeps it for the rows that it has, and new rows have no value there."
                    : "The table does not have it either."}
                  {users && (gone.kept ? ` It is used by ${users}.` : ` It was used by ${users}, which cannot show it now.`)}
                </li>
              );
            })}
          </ul>
        )}
        {log.length > 0 && (
          <details open={missing.length === 0 && log.length === 1}>
            <summary className="cursor-pointer">What changed, and when</summary>
            <ul className="mt-1 space-y-1">
              {log.map((change) => (
                <li key={change.at}>
                  <span className="text-zinc-500">{formatDateTime(change.at, timezone)}:</span> {columnChangeText(change)}
                </li>
              ))}
            </ul>
          </details>
        )}
      </Card>
    </section>
  );
}
