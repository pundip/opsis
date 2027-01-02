// The editor for SQL and Python, loaded when first needed: Monaco is large.
import { type ComponentProps, Suspense, lazy } from "react";

const MonacoSql = lazy(() => import("./MonacoSql"));

export type SqlEditorProps = ComponentProps<typeof MonacoSql>;

export function SqlEditor(props: SqlEditorProps) {
  return (
    <Suspense
      fallback={
        <div
          style={{ height: props.height ?? 220 }}
          className="grid place-items-center rounded-md border border-zinc-300 text-sm text-zinc-500 dark:border-zinc-700"
        >
          Loading the editor...
        </div>
      }
    >
      <MonacoSql {...props} />
    </Suspense>
  );
}
