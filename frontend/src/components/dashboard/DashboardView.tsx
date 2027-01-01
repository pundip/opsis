// What a dashboard shows: the filter bar, the items of one page, and the tabs of its
// pages. The same when it is viewed, opened from a share link, and edited.
import { type ReactNode, useId } from "react";
import { currentPage, itemsOn } from "../../lib/pages";
import { Canvas, type CanvasEditing } from "./Canvas";
import { FiltersBar } from "./FiltersBar";
import type { TileProps } from "./ItemFrame";
import { type PageEditing, PageTabs } from "./PageTabs";

interface Props extends Omit<TileProps, "item" | "editing" | "inPanel"> {
  /** What to say of a page with nothing on it. */
  empty: ReactNode;
  editing?: CanvasEditing;
  pageEditing?: PageEditing;
}

export function DashboardView({ empty, editing, pageEditing, ...shared }: Props) {
  const { dashboardId, spec, source, state, onState, calendar } = shared;
  const panel = useId();
  const pages = spec.pages ?? [];
  const page = currentPage(spec, state)?.id;
  const items = itemsOn(spec, page);
  const tabbed = pages.length > 1 || Boolean(pageEditing && page);
  return (
    <>
      <FiltersBar dashboardId={dashboardId} spec={spec} page={page} source={source} state={state} onState={onState} calendar={calendar} />
      <div id={panel} role={tabbed ? "tabpanel" : undefined} aria-labelledby={tabbed ? `${panel}-${page}` : undefined}>
        {items.length === 0 ? (
          <p className="rounded-lg border border-dashed border-zinc-300 p-10 text-center text-sm text-zinc-500 dark:border-zinc-700">{empty}</p>
        ) : (
          // By page, so that tiles do not fly from one page's places to the next one's.
          <Canvas key={page ?? ""} {...shared} items={items} editing={editing} />
        )}
      </div>
      {(tabbed || pageEditing) && (
        <PageTabs
          pages={pages}
          current={page}
          panel={panel}
          onChange={(id) => onState((now) => ({ ...now, page: id === pages[0]?.id ? undefined : id }))}
          editing={pageEditing}
        />
      )}
    </>
  );
}
