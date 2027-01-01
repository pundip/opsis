// A dashboard opened through a public share link (/s/:token). No sign-in, read-only,
// always the published version.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useParams } from "react-router-dom";
import { DashboardView } from "../components/dashboard/DashboardView";
import { Button, ErrorNote, Field, Input } from "../components/ui";
import { ApiError, apiGet, apiPost } from "../lib/api";
import type { AppConfig } from "../lib/config";
import type { DataSource, Manifest, Spec } from "../lib/dashboard";
import { useChartTheme } from "../lib/theme";
import { useUrlViewState } from "../lib/urlState";
import { CatalogContext, catalogOf } from "../visuals/catalog";
import { AuthFrame } from "./Login";

type Opened = { needsPassword: true } | { needsPassword: false; title: string; spec: Spec; packages: Manifest[] };

export function PublicDashboard({ config }: { config: AppConfig }) {
  const { token = "" } = useParams();
  const client = useQueryClient();
  const opened = useQuery({
    queryKey: ["public-link", token],
    queryFn: () => apiGet<Opened>(`/api/public/links/${token}`),
    retry: false,
  });
  const unlock = useMutation({
    mutationFn: (password: string) => apiPost(`/api/public/links/${token}/unlock`, { password }),
    onSuccess: () => client.invalidateQueries({ queryKey: ["public-link", token] }),
  });
  const [password, setPassword] = useState("");
  const [state, setState] = useUrlViewState();
  const shown = opened.data && !opened.data.needsPassword ? opened.data : undefined;
  const spec = shown?.spec;
  const catalog = useMemo(() => catalogOf(shown?.packages ?? []), [shown?.packages]);
  const theme = useChartTheme(spec?.theme);

  if (opened.isPending) return <AuthFrame config={config} title="One moment">Opening the dashboard...</AuthFrame>;
  if (opened.isError) {
    const gone = opened.error instanceof ApiError && opened.error.status === 404;
    return (
      <AuthFrame config={config} title={gone ? "This link is not available" : "Something went wrong"}>
        <p className="text-sm text-zinc-600 dark:text-zinc-400">
          {gone ? "It may have expired or been revoked. Ask the person who sent it for a new one." : String(opened.error.message)}
        </p>
      </AuthFrame>
    );
  }
  if (opened.data.needsPassword || !spec) {
    return (
      <AuthFrame config={config} title="This dashboard needs a password">
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            unlock.mutate(password);
          }}
        >
          <Field label="Password" htmlFor="link-unlock">
            <Input id="link-unlock" type="password" required value={password} onChange={(e) => setPassword(e.target.value)} />
          </Field>
          <ErrorNote error={unlock.error} />
          <Button type="submit" variant="primary" busy={unlock.isPending} className="w-full">
            Open
          </Button>
        </form>
      </AuthFrame>
    );
  }

  const source: DataSource = { kind: "link", token };
  return (
    <div className="min-h-screen bg-zinc-50 p-6 phone:p-3 dark:bg-zinc-950">
      <header className="mb-4 phone:mb-2">
        <p className="text-xs text-zinc-500">{config.appName} · shared dashboard</p>
        <h1 className="text-2xl font-semibold phone:text-xl">{spec.title}</h1>
        {spec.description && <p className="text-sm text-zinc-600 dark:text-zinc-400">{spec.description}</p>}
      </header>
      <CatalogContext value={catalog}>
        <DashboardView
          dashboardId={`link:${token}`}
          spec={spec}
          source={source}
          state={state}
          onState={setState}
          theme={theme}
          calendar={config.calendar}
          empty={`This ${spec.items.length === 0 ? "dashboard" : "page"} is empty.`}
        />
      </CatalogContext>
    </div>
  );
}
