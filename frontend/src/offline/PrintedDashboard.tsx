// A dashboard drawn for a PDF or a PNG, by the renderer (renderer/, ADR-044): each page whole,
// with what filters it in words. When all of it is there, the page says so on its <html>.
import { useEffect, useMemo } from "react";
import { Canvas } from "../components/dashboard/Canvas";
import { PhoneTiles } from "../components/dashboard/PhonePage";
import { Captions as CaptionsUnderTiles } from "../components/dashboard/Tile";
import { chosenIn, filterLabel, filterName, unseenSelections } from "../lib/filters";
import { isSlicer } from "../lib/interactions";
import { currentPage, itemsOn } from "../lib/pages";
import { onPhone } from "../lib/phone";
import { Printed } from "../lib/printed";
import { selectedIn, selectionLabel, slicerName } from "../lib/slicers";
import { useChartTheme } from "../lib/theme";
import { Foot, Head, captionsOf } from "./Viewer";
import type { Engine } from "./engine/engine";

/** How long nothing waits any more before the page is ready, in milliseconds. An imported
 * visual may still move after it says that it has drawn. */
const CALM = { built: 250, imported: 1500 };
/** How long a page of a PDF can be, in pixels: readers open no more than 200 inches. */
const LONGEST = 19_000;

/** Say that the page is ready, with a size for each page of the PDF: its own. */
function useReady(calm: number) {
  useEffect(() => {
    let quiet = 0;
    const timer = setInterval(() => {
      quiet = document.querySelector("[data-waiting]") ? 0 : quiet + 50;
      if (quiet < calm) return;
      clearInterval(timer);
      const sizes = [...document.querySelectorAll<HTMLElement>("section[data-page]")].map((section, index) => {
        const { width, height } = section.getBoundingClientRect();
        const zoom = Math.min(1, LONGEST / height); // a longer one is drawn smaller, so that no tile is cut in two
        Object.assign(section.style, { page: `p${index}`, width: `${width}px`, zoom });
        return `@page p${index} { size: ${Math.ceil(width * zoom)}px ${Math.ceil(height * zoom)}px; margin: 0 }`;
      });
      document.head.append(Object.assign(document.createElement("style"), { textContent: sizes.join("\n") }));
      document.documentElement.dataset.ready = "";
    }, 50);
    return () => clearInterval(timer);
  }, [calm]);
}

export function PrintedDashboard({ engine }: { engine: Engine }) {
  const { file, model } = engine;
  const { spec, state } = model;
  const { branding, calendar } = file.about;
  const phone = file.view.layout === "phone";
  const theme = useChartTheme(spec.theme);
  const captions = useMemo(() => captionsOf(engine), [engine]);
  useReady(Object.keys(file.frames).length > 0 ? CALM.imported : CALM.built);

  const shared = { dashboardId: "file", spec, source: { kind: "file", file: engine } as const, state, onState: () => undefined, theme, calendar };
  const asked = currentPage(spec, { page: file.view.page ?? state.page });
  const pages = file.view.pages === "all" && spec.pages?.length ? spec.pages : [asked];
  return (
    <Printed value={true}>
      <CaptionsUnderTiles value={captions.tile}>
        {pages.map((page) => {
          const { slicers, tiles } = onPhone(spec, page?.id);
          const items = phone ? tiles : itemsOn(spec, page?.id);
          // The slicers on a computer's page are there to be seen, but not all that is chosen in them.
          const inSlicers = (phone ? slicers : items.filter(isSlicer)).flatMap((slicer) => {
            const label = selectionLabel(slicer, selectedIn(spec, state, slicer), calendar);
            return label || phone ? [`${slicerName(slicer)}: ${label ?? "All"}`] : [];
          });
          const chosen = new Set([
            ...(spec.filters ?? []).map((control) => `${filterName(control)}: ${filterLabel(control, chosenIn(state, control), calendar) ?? "All"}`),
            ...inSlicers,
            ...unseenSelections(spec, page?.id, state, calendar, { phone }).map(({ label }) => label),
          ]);
          return (
            <section key={page?.id ?? ""} data-page className={`break-after-page bg-zinc-50 last:break-after-auto dark:bg-zinc-950 ${phone ? "p-3" : "p-6"}`}>
              <Head over={branding.name} spec={spec}>
                {page && (spec.pages ?? []).length > 1 && <h2 className="mt-1 text-lg font-medium">{page.title}</h2>}
              </Head>
              {chosen.size > 0 && (
                <ul aria-label="Filters" className="mb-3 flex flex-wrap gap-2 text-xs">
                  {[...chosen].map((label) => (
                    <li key={label} className="rounded-full border border-zinc-300 bg-white px-2.5 py-1 dark:border-zinc-700 dark:bg-zinc-900">
                      {label}
                    </li>
                  ))}
                </ul>
              )}
              {items.length === 0 ? (
                <p className="rounded-lg border border-dashed border-zinc-300 p-10 text-center text-sm text-zinc-500 dark:border-zinc-700">
                  {phone && itemsOn(spec, page?.id).length > 0 ? "Nothing on this page is shown on phones." : "This page is empty."}
                </p>
              ) : phone ? (
                <PhoneTiles {...shared} items={items} />
              ) : (
                <Canvas {...shared} items={items} />
              )}
              <Foot>
                <p>{captions.page(page?.id)}</p>
              </Foot>
            </section>
          );
        })}
      </CaptionsUnderTiles>
    </Printed>
  );
}
