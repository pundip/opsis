// What a dashboard shows: what filters it, the items of one page, and the tabs of its
// pages. The same when it is viewed, opened from a share link, and edited. A phone gets
// the page as one column (PhonePage), and every other screen the grid (Canvas).
import { type ReactNode, useId } from "react";
import { RestMayLoad, useRestMayLoad } from "../../lib/loadOrder";
import { currentPage, itemsOn } from "../../lib/pages";
import { usePhone } from "../../lib/screen";
import { Canvas, type CanvasEditing } from "./Canvas";
import { FiltersBar } from "./FiltersBar";
import type { TileProps } from "./ItemFrame";
import { type PageEditing, PageTabs } from "./PageTabs";
import { type PhoneArranging, PhoneLayout } from "./PhoneLayout";
import { PhonePage } from "./PhonePage";

interface Props extends Omit<TileProps, "item" | "editing" | "inPanel"> {
  /** What to say of a page with nothing on it. */
  empty: ReactNode;
  editing?: CanvasEditing;
  /** In the editor: the page as a phone shows it, to arrange. */
  arranging?: PhoneArranging;
  pageEditing?: PageEditing;
}

export function DashboardView({ empty, editing, arranging, pageEditing, ...shared }: Props) {
  const { dashboardId, spec, source, state, onState, calendar } = shared;
  const panel = useId();
  const phone = usePhone() && !editing;
  const pages = spec.pages ?? [];
  const page = currentPage(spec, state)?.id;
  const items = itemsOn(spec, page);
  const tabbed = pages.length > 1 || Boolean(pageEditing && page);
  const asked = source.kind === "inline" || source.kind === "file" ? null : source;
  const rest = useRestMayLoad(dashboardId, JSON.stringify([state, asked]));
  const note = (text: ReactNode) => (
    <p className="rounded-lg border border-dashed border-zinc-300 p-10 text-center text-sm text-zinc-500 dark:border-zinc-700">{text}</p>
  );
  const nothing = note("Nothing on this page is shown on phones.");
  return (
    <RestMayLoad value={rest}>
      {!phone && !arranging && <FiltersBar dashboardId={dashboardId} spec={spec} page={page} source={source} state={state} onState={onState} calendar={calendar} />}
      {/* By page, so that tiles do not fly from one page's places to the next one's. */}
      <div key={page ?? ""} id={panel} role={tabbed ? "tabpanel" : undefined} aria-labelledby={tabbed ? `${panel}-${page}` : undefined}>
        {items.length === 0 ? (
          note(empty)
        ) : arranging ? (
          <PhoneLayout {...shared} {...arranging} page={page} empty={nothing} />
        ) : phone ? (
          <PhonePage {...shared} page={page} empty={nothing} />
        ) : (
          <Canvas {...shared} items={items} editing={editing} />
        )}
      </div>
      {(tabbed || pageEditing) && (
        <PageTabs
          pages={pages}
          current={page}
          panel={panel}
          onChange={(id) => {
            onState((now) => ({ ...now, page: id === pages[0]?.id ? undefined : id }));
            if (phone) window.scrollTo(0, 0); // the tabs are in sight anywhere on a long page
          }}
          editing={pageEditing}
        />
      )}
    </RestMayLoad>
  );
}
