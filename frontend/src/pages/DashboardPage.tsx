// Viewing a dashboard. Editors see the draft by default and can switch to the published
// version. Filters, slicers, selections, drill levels and the page live in the URL, so a
// view can be bookmarked and shared. Admins can look at the data as someone else (View as).
import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Sheet } from "../components/Sheet";
import { DashboardView } from "../components/dashboard/DashboardView";
import { EmailPanel } from "../components/dashboard/EmailPanel";
import { ExportPanel } from "../components/dashboard/ExportPanel";
import { SharePanel } from "../components/dashboard/SharePanel";
import { MoreIcon } from "../components/icons";
import { Badge, Button, ErrorNote, Input, Select } from "../components/ui";
import { useDirectory } from "../lib/access";
import type { AppConfig, Me } from "../lib/config";
import { type DataSource, type ViewAs, useDashboard, useDashboardVersion } from "../lib/dashboard";
import { currentPage } from "../lib/pages";
import { usePhone } from "../lib/screen";
import { useChartTheme } from "../lib/theme";
import { useUrlViewState } from "../lib/urlState";
import { CatalogContext, catalogOf } from "../visuals/catalog";

function ViewAsControl({ config, value, onChange }: { config: AppConfig; value: ViewAs | null; onChange: (next: ViewAs | null) => void }) {
  const directory = useDirectory(config.authMode !== "none");
  const [choice, setChoice] = useState(!value ? "" : "userId" in value ? `user:${value.userId}` : "custom");
  const [attributes, setAttributes] = useState(JSON.stringify(value && "attributes" in value ? value.attributes : { regions: [] }));
  let parsed: Record<string, unknown> | null = null;
  try {
    const value_: unknown = JSON.parse(attributes);
    parsed = typeof value_ === "object" && value_ !== null && !Array.isArray(value_) ? (value_ as Record<string, unknown>) : null;
  } catch {
    parsed = null;
  }
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Select
        aria-label="View as"
        className="!w-56 phone:!w-full"
        value={choice}
        onChange={(event) => {
          const next = event.target.value;
          setChoice(next);
          if (next === "") onChange(null);
          else if (next.startsWith("user:")) {
            const user = directory.data?.users.find((u) => u.id === next.slice(5));
            if (user) onChange({ userId: user.id, label: `${user.name} (${user.role})` });
          }
        }}
      >
        <option value="">View as: yourself</option>
        {(directory.data?.users ?? []).map((user) => (
          <option key={user.id} value={`user:${user.id}`}>
            View as {user.name}
          </option>
        ))}
        <option value="custom">View as a viewer with attributes...</option>
      </Select>
      {choice === "custom" && (
        <>
          <Input aria-label="Attributes to view as" className="!w-64 font-mono" value={attributes} onChange={(e) => setAttributes(e.target.value)} />
          <Button
            disabled={parsed === null}
            onClick={() => parsed && onChange({ role: "viewer", attributes: parsed, label: `a viewer with ${JSON.stringify(parsed)}` })}
          >
            Apply
          </Button>
        </>
      )}
      {value && (
        <Button variant="ghost" onClick={() => { setChoice(""); onChange(null); }}>
          Stop
        </Button>
      )}
    </div>
  );
}

export function DashboardPage({ config, me }: { config: AppConfig; me: Me }) {
  const { id = "" } = useParams();
  const dashboard = useDashboard(id);
  const [state, setState] = useUrlViewState();
  const [showPublished, setShowPublished] = useState(false);
  const [sharing, setSharing] = useState(false);
  const [emailing, setEmailing] = useState(false);
  const [exporting, setExporting] = useState(false);
  const phone = usePhone();
  const [more, setMore] = useState(false);
  const [viewAs, setViewAs] = useState<ViewAs | null>(null);
  const data = dashboard.data;
  const published = useDashboardVersion(id, showPublished && data ? data.publishedVersion : null);
  const spec = showPublished && published.data ? published.data.spec : data?.spec;
  const packages = showPublished && published.data ? published.data.packages : data?.packages;
  const catalog = useMemo(() => catalogOf(packages ?? []), [packages]);
  const theme = useChartTheme(spec?.theme);
  const admin = me.permissions.includes("settings:manage");

  if (dashboard.isPending) return <p className="text-sm text-zinc-500">Loading...</p>;
  if (dashboard.isError || !data || !spec) {
    return (
      <div className="mx-auto max-w-5xl">
        <ErrorNote error={dashboard.error} />
        <Link to="/dashboards" className="mt-3 inline-block text-sm text-brand underline">
          Back to dashboards
        </Link>
      </div>
    );
  }
  const viewingPublished = data.source === "published" || showPublished;
  const source: DataSource = { kind: viewingPublished ? "published" : "draft", viewAs };
  const draft = !viewingPublished && (data.publishedVersion === null || data.hasUnpublishedChanges);
  const viewAsControl = admin && <ViewAsControl config={config} value={viewAs} onChange={setViewAs} />;
  const version = data.canEdit && (
    <>
      {draft ? <Badge>Draft</Badge> : <Badge tone="good">Published version</Badge>}
      {data.publishedVersion !== null && data.hasUnpublishedChanges && (
        <button type="button" className="text-sm text-brand underline touch:min-h-11" onClick={() => setShowPublished(!showPublished)}>
          {showPublished ? "Show the draft" : "Show the published version"}
        </button>
      )}
    </>
  );
  const emailPanel = config.features.email && config.authMode !== "none" && <EmailPanel dashboardId={id} />;
  const sharePanel = data.canShare && config.authMode !== "none" && (
    <SharePanel dashboardId={id} config={config} me={me} published={data.publishedVersion !== null} canPublish={data.canPublish} />
  );
  // Not while looking at it as someone else: a file is of what you may see.
  const mayExport = (data.export.interactive || data.export.static) && !viewAs;
  const exportButton = mayExport && (
    <Button aria-expanded={exporting} className="phone:w-full" onClick={() => setExporting(!exporting)}>
      Export
    </Button>
  );
  const exportPanel = mayExport && exporting && (
    <ExportPanel
      dashboardId={id}
      spec={spec}
      source={viewingPublished ? "published" : "draft"}
      state={state}
      page={currentPage(spec, state)?.id}
      offered={data.export}
      calendar={config.calendar}
    />
  );
  return (
    <CatalogContext value={catalog}>
      <div className="mb-3 flex flex-wrap items-center gap-2 phone:mb-1 phone:flex-nowrap phone:items-start">
        <div className="mr-auto min-w-0">
          <p className="text-sm">
            <Link to="/dashboards" className="text-brand underline touch:inline-flex touch:min-h-11 touch:items-center">
              Dashboards
            </Link>
          </p>
          <h1 className="text-2xl font-semibold phone:text-xl">{spec.title}</h1>
          {spec.description && <p className="text-sm text-zinc-600 dark:text-zinc-400">{spec.description}</p>}
          {phone && data.canEdit && draft && <Badge>Draft</Badge>}
        </div>
        {/* On a phone, what can be done with a dashboard is one tap away, and its visuals come first. */}
        {phone
          ? (viewAsControl || version || exportButton || emailPanel || sharePanel) && (
              <button type="button" aria-haspopup="dialog" aria-label="More" className="grid size-11 shrink-0 place-items-center" onClick={() => setMore(true)}>
                <MoreIcon />
              </button>
            )
          : viewAsControl}
        {!phone && version}
        {!phone && exportButton}
        {!phone && emailPanel && (
          <Button aria-expanded={emailing} onClick={() => setEmailing(!emailing)}>
            Email me
          </Button>
        )}
        {!phone && sharePanel && (
          <Button aria-expanded={sharing} onClick={() => setSharing(!sharing)}>
            Share
          </Button>
        )}
        {!phone && data.canEdit && (
          <Link
            to={`/dashboards/${id}/edit`}
            className="inline-flex items-center rounded-md bg-brand px-3 py-1.5 text-sm font-medium text-white touch:min-h-11 dark:text-zinc-950"
          >
            Edit
          </Link>
        )}
      </div>
      {phone && more && (
        <Sheet title="More" onClose={() => setMore(false)}>
          <div className="flex flex-col gap-4 pt-1">
            {version && <p className="flex flex-wrap items-center gap-x-3 text-sm">You see: {version}</p>}
            {viewAsControl}
            {exportPanel || exportButton}
            {emailPanel}
            {sharePanel}
            {data.canEdit && (
              <p className="text-sm text-zinc-600 dark:text-zinc-400">To edit this dashboard, open it on a computer or a tablet.</p>
            )}
          </div>
        </Sheet>
      )}
      {!phone && exportPanel}
      {!phone && sharing && sharePanel}
      {!phone && emailing && emailPanel}
      {viewAs && (
        <p role="status" className="mb-3 rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-sm dark:border-amber-900 dark:bg-amber-950/40">
          Viewing as {viewAs.label}: row-level security applies as it would for them. This shows their data, not whether
          they may open the dashboard.
        </p>
      )}
      <DashboardView
        dashboardId={id}
        spec={spec}
        source={source}
        state={state}
        onState={setState}
        theme={theme}
        calendar={config.calendar}
        empty={`This ${spec.items.length === 0 ? "dashboard" : "page"} is empty.${!data.canEdit ? "" : phone ? " Add visuals to it on a computer or a tablet." : " Choose Edit to add visuals."}`}
      />
    </CatalogContext>
  );
}
