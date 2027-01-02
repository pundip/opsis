// The viewer of an exported dashboard. It is one script inside the file (made by
// vite.offline.config.ts, put there by backend/opsis/exports/page.py), with no address, no
// network and no sign-in: all that it shows is in the file.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Component, type ReactNode, useEffect } from "react";
import { createRoot } from "react-dom/client";
import "../index.css";
import { CatalogContext, catalogOf } from "../visuals/catalog";
import { PrintedDashboard } from "./PrintedDashboard";
import { Viewer } from "./Viewer";
import { Engine } from "./engine/engine";
import { type ExportedFile, unpackedText } from "./engine/file";

const client = new QueryClient({
  // "always": with the browser offline, nothing would be asked for otherwise.
  defaultOptions: { queries: { networkMode: "always", retry: false, refetchOnWindowFocus: false } },
});

function Unreadable() {
  useEffect(() => {
    document.documentElement.dataset.failed = ""; // for the renderer, which would wait
  }, []);
  return (
    <main role="alert" className="mx-auto max-w-lg p-10 text-sm">
      <h1 className="mb-2 text-lg font-semibold">This dashboard cannot be opened</h1>
      <p>The file may be damaged, or this browser too old to read it. Try a current version of Chrome, Edge, Firefox or Safari.</p>
    </main>
  );
}

/** Something to read instead of an empty page, when drawing it fails. */
class Guarded extends Component<{ children: ReactNode }, { failed: boolean }> {
  override state = { failed: false };
  static getDerivedStateFromError = () => ({ failed: true });
  override render = () => (this.state.failed ? <Unreadable /> : this.props.children);
}

async function opened(): Promise<ReactNode> {
  const file = JSON.parse(document.getElementById("opsis-export")!.textContent) as ExportedFile;
  const { colors } = file.about.branding;
  if (colors?.primary) document.documentElement.style.setProperty("--brand", colors.primary);
  if (colors?.primaryDark) document.documentElement.style.setProperty("--brand-dark", colors.primaryDark);
  const engine = await Engine.open(file);
  // The page of an imported visual is text in the file, and not at an address.
  const packages = await Promise.all(
    engine.model.packages.map(async (manifest) => {
      const frame = `${manifest.id}@${manifest.version}`;
      const page = file.frames[frame];
      return { ...manifest, package: { ...manifest.package!, frame, page: page === undefined ? "" : await unpackedText(page) } };
    }),
  );
  return (
    <QueryClientProvider client={client}>
      <CatalogContext value={catalogOf(packages)}>
        {file.view.interactive ? <Viewer engine={engine} /> : <PrintedDashboard engine={engine} />}
      </CatalogContext>
    </QueryClientProvider>
  );
}

const root = createRoot(document.getElementById("root")!);
opened().then(
  (page) => root.render(<Guarded>{page}</Guarded>),
  (reason: unknown) => {
    console.error(reason);
    root.render(<Unreadable />);
  },
);
