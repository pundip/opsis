// Lineage: where every dataset, transform, model table and dashboard you may see gets
// its data from. A transform is built again after anything it reads changes.
import { Suspense, lazy, useState } from "react";
import { Card, ErrorNote, PageHeader } from "../components/ui";
import { KIND_LABELS, type LineageKind, useLineage } from "../lib/transforms";

const LineageCanvas = lazy(() => import("../components/lineage/LineageCanvas"));
const KINDS: LineageKind[] = ["connection", "source", "transform", "table", "dashboard"];

export function Lineage() {
  const lineage = useLineage();
  const [hidden, setHidden] = useState<Set<LineageKind>>(new Set());
  return (
    <div className="mx-auto max-w-7xl">
      <PageHeader
        title="Lineage"
        description="What reads what: connections, the datasets pulled from them, transforms built from datasets, the model's tables and the dashboards that show them. Choose one to open it."
      />
      <ErrorNote error={lineage.error} />
      <fieldset className="mb-3 flex flex-wrap gap-4 text-sm">
        <legend className="sr-only">Show</legend>
        {KINDS.map((kind) => (
          <label key={kind} className="flex items-center gap-1.5">
            <input
              type="checkbox"
              checked={!hidden.has(kind)}
              onChange={() => {
                const next = new Set(hidden);
                if (next.has(kind)) next.delete(kind);
                else next.add(kind);
                setHidden(next);
              }}
            />
            {KIND_LABELS[kind]}s
          </label>
        ))}
      </fieldset>
      <Card className="overflow-hidden">
        {lineage.data ? (
          lineage.data.nodes.length ? (
            <Suspense fallback={<p className="p-4 text-sm text-zinc-500">Loading...</p>}>
              <LineageCanvas lineage={lineage.data} hidden={hidden} />
            </Suspense>
          ) : (
            <p className="p-4 text-sm text-zinc-500">Nothing yet: add a dataset first.</p>
          )
        ) : (
          <p className="p-4 text-sm text-zinc-500">Loading...</p>
        )}
      </Card>
      {lineage.data && (
        <ul aria-label="Lineage as a list" className="sr-only">
          {lineage.data.nodes.map((node) => (
            <li key={node.id}>
              {KIND_LABELS[node.kind]} {node.label}: reads{" "}
              {lineage.data.edges.filter((e) => e.to === node.id).map((e) => lineage.data.nodes.find((n) => n.id === e.from)?.label ?? e.from).join(", ") || "nothing"}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
