// An exported dashboard (ADR-044): the tiles, slicers and filters of the app, answered from
// the file (engine/). What is chosen is kept while the file is open, and nowhere else.
import { type ReactNode, useMemo, useState } from "react";
import { DashboardView } from "../components/dashboard/DashboardView";
import { Captions as CaptionsUnderTiles } from "../components/dashboard/Tile";
import type { Spec, ViewState } from "../lib/dashboard";
import { currentPage } from "../lib/pages";
import { useChartTheme } from "../lib/theme";
import { Captions } from "./captions";
import type { Engine } from "./engine/engine";

export const captionsOf = ({ file, model, isClose }: Engine): Captions => new Captions(file.about, file.view, model, isClose);

export function Head({ over, spec, children }: { over: string; spec: Spec; children?: ReactNode }) {
  return (
    <header className="mb-4 phone:mb-2">
      <p className="text-xs text-zinc-500">{over}</p>
      <h1 className="text-2xl font-semibold phone:text-xl">{spec.title}</h1>
      {spec.description && <p className="text-sm text-zinc-600 dark:text-zinc-400">{spec.description}</p>}
      {children}
    </header>
  );
}

export const Foot = ({ children }: { children: ReactNode }) => (
  <footer className="mt-4 space-y-1 border-t border-zinc-200 pt-2 text-xs text-zinc-600 dark:border-zinc-800 dark:text-zinc-400">{children}</footer>
);

export function Viewer({ engine }: { engine: Engine }) {
  const { file, model } = engine;
  const { spec } = model;
  const { branding, calendar } = file.about;
  const [state, setState] = useState<ViewState>(model.state);
  const theme = useChartTheme(spec.theme);
  const captions = useMemo(() => captionsOf(engine), [engine]);
  const dated = spec.filters?.some(({ type }) => type === "dateRange") || spec.items.some(({ slicer }) => slicer?.type === "date");
  return (
    <div className="min-h-screen bg-zinc-50 p-6 phone:p-3 dark:bg-zinc-950">
      <Head over={`${branding.name} · exported dashboard`} spec={spec} />
      <CaptionsUnderTiles value={captions.tile}>
        <DashboardView
          dashboardId="file"
          spec={spec}
          source={{ kind: "file", file: engine }}
          state={state}
          onState={setState}
          theme={theme}
          calendar={calendar}
          empty={`This ${spec.items.length === 0 ? "dashboard" : "page"} is empty.`}
        />
      </CaptionsUnderTiles>
      <Foot>
        <p>{captions.page(currentPage(spec, state)?.id)}</p>
        <p>
          {dated && `Dates such as "last 30 days" count from ${captions.day}. `}
          Times are in {calendar.timezone}. Whoever has this file can read all of the data in it.
        </p>
      </Foot>
    </div>
  );
}
