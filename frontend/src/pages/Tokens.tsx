// Personal access tokens: how an AI client (Claude Code, Claude Desktop) signs in to the MCP
// server as you, and how another tool (Python, Power BI) reads tables. A token is shown once,
// when it is made. `?table=<id>` starts one for that table.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Badge, Button, Card, Empty, ErrorNote, Field, Input, PageHeader, Select, TD, TH } from "../components/ui";
import { apiDelete, apiGet, apiPost } from "../lib/api";
import type { AppConfig } from "../lib/config";
import { timeAgo } from "../lib/format";
import { useOpenTables } from "../lib/tables";

interface Token {
  id: string;
  name: string;
  prefix: string;
  scopes: string[];
  /** The only tables that it may read, or null when it is not limited to tables. */
  tables: { id: string; name: string | null }[] | null;
  status: "active" | "expired" | "revoked";
  expiresAt: string;
  lastUsedAt: string | null;
  createdAt: string;
}

interface TokenList {
  tokens: Token[];
  scopes: string[];
  mcpAuth: "none" | "token";
  mcpUrl: string;
}

const SCOPE_HELP: Record<string, string> = {
  read: "Look at datasets, models and dashboards, and run queries",
  edit: "Create and change dashboards and models, refresh datasets",
  publish: "Publish dashboards to viewers",
  admin: "Reserved for administration tools",
};

const LIFETIMES = [
  [7, "7 days"],
  [30, "30 days"],
  [90, "90 days"],
  [365, "1 year"],
] as const;

/** What a token may do, in a few words. */
function may(token: Token): string {
  if (!token.tables) return token.scopes.join(", ");
  return `only read ${token.tables.map((table) => table.name ?? "a deleted table").join(", ")}`;
}

export function Tokens({ config }: { config: AppConfig }) {
  const client = useQueryClient();
  const [address] = useSearchParams();
  const asked = config.features.tableApi ? address.get("table") : null;
  const open = useOpenTables(config.features.tableApi);
  const list = useQuery({ queryKey: ["tokens"], queryFn: () => apiGet<TokenList>("/api/tokens") });
  const refresh = () => void client.invalidateQueries({ queryKey: ["tokens"] });
  const [name, setName] = useState("");
  const [scopes, setScopes] = useState<string[]>(["read", "edit"]);
  // null: a token that works in Opsis as you. A list: one that reads these tables only.
  const [tables, setTables] = useState<string[] | null>(asked ? [asked] : null);
  const [days, setDays] = useState(90);
  const [created, setCreated] = useState<(Token & { token: string }) | null>(null);
  const [copied, setCopied] = useState(false);

  const create = useMutation({
    mutationFn: () =>
      apiPost<Token & { token: string }>("/api/tokens", {
        name: name.trim(),
        days,
        ...(tables ? { scopes: ["read"], tables } : { scopes }),
      }),
    onSuccess: (made) => {
      setCreated(made);
      setCopied(false);
      setName("");
      refresh();
    },
  });
  const revoke = useMutation({ mutationFn: (id: string) => apiPost<Token>(`/api/tokens/${id}/revoke`), onSuccess: refresh });
  const remove = useMutation({ mutationFn: (id: string) => apiDelete(`/api/tokens/${id}`), onSuccess: refresh });

  const url = list.data?.mcpUrl ?? "";
  const toggled = (list: string[], one: string) => (list.includes(one) ? list.filter((other) => other !== one) : [...list, one]);
  const choices = open.data?.tables ?? [];
  const nothing = tables ? !tables.some((id) => choices.some((table) => table.id === id)) : scopes.length === 0;

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        title="Access tokens"
        description="A token lets another program work in Opsis as you: an AI client such as Claude Code, or a tool such as Python or Power BI that reads tables. It can never do more than your own role allows."
      />
      <ErrorNote error={list.error ?? create.error ?? revoke.error ?? remove.error} />

      {list.data && (
        <Card className="mb-5 p-4 text-sm">
          <h2 className="mb-1 font-medium">Connecting an AI client</h2>
          <p className="text-zinc-600 dark:text-zinc-400">
            The MCP server is at <code className="rounded bg-zinc-100 px-1 py-0.5 dark:bg-zinc-800">{url}</code>.{" "}
            {list.data.mcpAuth === "none"
              ? "On this install it accepts local connections without a token, so a token is only needed if you turn MCP_AUTH=token on."
              : "It needs a token, sent as an Authorization header."}
          </p>
          <pre className="mt-2 overflow-x-auto rounded-md bg-zinc-100 p-2 font-mono text-xs dark:bg-zinc-950" aria-label="Command to add Opsis to Claude Code">
            {list.data.mcpAuth === "none"
              ? `claude mcp add --transport http opsis ${url}`
              : `claude mcp add --transport http opsis ${url} --header "Authorization: Bearer <your token>"`}
          </pre>
        </Card>
      )}

      {created && (
        <div role="alert" className="mb-5 rounded-lg border border-emerald-300 bg-emerald-50 p-4 text-sm dark:border-emerald-900 dark:bg-emerald-950/40">
          <p className="font-medium">Copy the token for "{created.name}" now. It will not be shown again.</p>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <code className="break-all rounded bg-white px-2 py-1 font-mono text-xs dark:bg-zinc-900" aria-label="New access token">
              {created.token}
            </code>
            <Button
              onClick={() =>
                void navigator.clipboard.writeText(created.token).then(
                  () => setCopied(true),
                  () => setCopied(false),
                )
              }
            >
              {copied ? "Copied" : "Copy"}
            </Button>
            <Button variant="ghost" onClick={() => setCreated(null)}>
              Done
            </Button>
          </div>
        </div>
      )}

      <Card className="mb-5 p-4">
        <h2 className="mb-3 font-medium">New token</h2>
        <form
          className="grid gap-3 sm:grid-cols-2"
          onSubmit={(event) => {
            event.preventDefault();
            create.mutate();
          }}
        >
          <Field label="Name" htmlFor="token-name" hint="Where it will be used, for example: Claude Code on my laptop, or Power BI." required>
            <Input id="token-name" value={name} maxLength={100} required onChange={(event) => setName(event.target.value)} />
          </Field>
          <Field label="Expires after" htmlFor="token-days">
            <Select id="token-days" value={days} onChange={(event) => setDays(Number(event.target.value))}>
              {LIFETIMES.map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </Select>
          </Field>
          <fieldset className="sm:col-span-2">
            <legend className="mb-1 text-sm font-medium">What it may do</legend>
            {config.features.tableApi && (
              <div className="mb-2 space-y-1 text-sm">
                <label className="flex items-center gap-2">
                  <input type="radio" name="token-kind" checked={tables === null} onChange={() => setTables(null)} />
                  Work in Opsis as you
                </label>
                <label className="flex items-center gap-2">
                  <input type="radio" name="token-kind" checked={tables !== null} onChange={() => setTables(asked ? [asked] : [])} />
                  Only read the tables that you choose, from another tool
                </label>
              </div>
            )}
            {tables === null ? (
              <div className="grid gap-1 sm:grid-cols-2">
                {(list.data?.scopes ?? []).map((scope) => (
                  <label key={scope} className="flex items-start gap-2 text-sm">
                    <input type="checkbox" className="mt-1" checked={scopes.includes(scope)} onChange={() => setScopes(toggled(scopes, scope))} />
                    <span>
                      <span className="font-medium">{scope}</span>
                      <span className="block text-xs text-zinc-600 dark:text-zinc-400">{SCOPE_HELP[scope] ?? ""}</span>
                    </span>
                  </label>
                ))}
              </div>
            ) : (
              <div role="group" aria-label="Tables" className="grid max-h-64 gap-1 overflow-y-auto rounded-md border border-zinc-200 p-2 sm:grid-cols-2 dark:border-zinc-800">
                {open.isError && <ErrorNote error={open.error} />}
                {open.data && choices.length === 0 && <p className="text-sm text-zinc-500">There are no tables with data that you may read.</p>}
                {choices.map((table) => (
                  <label key={table.id} className="flex items-start gap-2 text-sm">
                    <input type="checkbox" className="mt-1" checked={tables.includes(table.id)} onChange={() => setTables(toggled(tables, table.id))} />
                    <span>
                      <span className="font-mono">{table.name}</span>
                      {table.label !== table.name && <span className="block text-xs text-zinc-600 dark:text-zinc-400">{table.label}</span>}
                    </span>
                  </label>
                ))}
              </div>
            )}
          </fieldset>
          <div className="sm:col-span-2">
            <Button type="submit" variant="primary" busy={create.isPending} disabled={!name.trim() || nothing}>
              Create token
            </Button>
          </div>
        </form>
      </Card>

      <Card>
        {list.data?.tokens.length ? (
          <div className="overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr>
                  <th className={TH}>Name</th>
                  <th className={TH}>Token</th>
                  <th className={TH}>May</th>
                  <th className={TH}>Status</th>
                  <th className={TH}>Last used</th>
                  <th className={TH}>
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {list.data.tokens.map((token) => (
                  <tr key={token.id} className="border-t border-zinc-200 dark:border-zinc-800">
                    <td className={TD}>{token.name}</td>
                    <td className={`${TD} font-mono text-xs`}>{token.prefix}...</td>
                    <td className={TD}>{may(token)}</td>
                    <td className={TD}>
                      {token.status === "active" ? (
                        <Badge tone="good">Active until {new Date(token.expiresAt).toLocaleDateString()}</Badge>
                      ) : (
                        <Badge tone="bad">{token.status === "revoked" ? "Revoked" : "Expired"}</Badge>
                      )}
                    </td>
                    <td className={TD}>{token.lastUsedAt ? timeAgo(token.lastUsedAt) : "Never"}</td>
                    <td className={`${TD} text-right`}>
                      {token.status === "active" ? (
                        <Button busy={revoke.isPending && revoke.variables === token.id} onClick={() => revoke.mutate(token.id)} aria-label={`Revoke ${token.name}`}>
                          Revoke
                        </Button>
                      ) : (
                        <Button variant="ghost" busy={remove.isPending && remove.variables === token.id} onClick={() => remove.mutate(token.id)} aria-label={`Delete ${token.name}`}>
                          Delete
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <Empty>No tokens yet.</Empty>
        )}
      </Card>
    </div>
  );
}
