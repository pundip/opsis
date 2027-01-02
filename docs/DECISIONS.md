# Decisions

Short ADR entries. Newest at the bottom. "Brief" means `BUILD_BRIEF.md`. An entry marked **Deviation** changes something the brief specified.

## ADR-001: Parquet snapshots queried by in-process DuckDB
- **Status:** accepted (from the brief), M0
- **Decision:** each refresh writes an immutable snapshot directory; Postgres holds a pointer to the current one; DuckDB reads the Parquet files in-process behind a `QueryEngine` protocol.
- **Why:** no DuckDB single-writer lock, atomic swaps, refresh history for free, works on Windows volumes.
- **Cost:** every refresh rewrites the whole dataset, including incremental ones (see risk R3 in `PROGRESS.md`).

## ADR-002: Postgres table as the job queue
- **Status:** accepted (from the brief), M0
- **Decision:** jobs are rows claimed with `SELECT ... FOR UPDATE SKIP LOCKED`. The inline runner and the worker share one `run_job()` function.
- **Why:** no Redis, same behaviour in both modes.

## ADR-003: JSON Schema draft 2020-12, shared definitions by cross-file `$ref`
- **Status:** accepted, M0
- **Decision:** `semantic-query.schema.json` owns the shared definitions (`identifier`, `fieldRef`, `grain`, `scalar`, `range`, `filter`, `sort`). `dashboard.schema.json` references them with relative `$ref`. Each schema has an `$id` under `https://opsis.invalid/spec/`. The ids are identifiers only and are never fetched.
- **Why:** one definition of a field reference, a range and a filter, so the UI, the agent and the compiler cannot drift apart.
- **Cost:** both validators must preload all three schemas (a `referencing.Registry` in Python, `ajv.addSchema` in the frontend). Verified in Python in M0.

## ADR-004: Two-phase spec validation
- **Status:** accepted, M0
- **Decision:** JSON Schema checks structure. A second semantic pass in the backend checks what a schema cannot: unique ids, the visual exists, bindings satisfy manifest roles, `config` matches the manifest `configSchema`, fields exist in the model, items fit the grid, filter `targets` exist. Both phases report JSON pointer paths in one error format.
- **Why:** keeps the schema small and readable, and gives the agent precise paths to self-correct.

## ADR-005: A binding is a field reference or `{ field, grain }`
- **Status:** accepted, M0 (extends the brief)
- **Decision:** `bindings.<role>` is an array whose entries are either `"gifts.fund_name"` or `{ "field": "gifts.gift_date", "grain": "month" }`.
- **Why:** the brief's bindings carry no time grain, and a line chart needs one. A time dimension bound without a grain uses the coarsest grain that gives a sensible number of points (decided in M4). Drill-down changes the grain as view state, not in the spec.

## ADR-006: Date filtering uses `in_range`, and `timeDimension.grain` is optional
- **Status:** accepted, M0 (extends the brief)
- **Decision:** the filter operator `in_range` takes a `range` (relative or absolute) instead of `values`. `timeDimension` needs a `grain`, a `range`, or both.
- **Why:** a dashboard date filter must apply to items that do not group by date (a KPI), and to date fields other than the item's own time dimension.

## ADR-007: `Connector.read` takes an optional `options` argument and connectors have `close()`
- **Status:** accepted, M0. **Deviation.**
- **Decision:** `read(stream, mode, state, options: ReadOptions | None = None)`, where `ReadOptions` carries the selected columns, cursor field, primary key and batch size. `close()` releases connections.
- **Why:** the brief's signature has nowhere to pass the cursor column or column selection, which are per-dataset choices, not connection config and not cursor state.

## ADR-008: One logical column type enum
- **Status:** accepted, M0
- **Decision:** `ColumnType` (string, integer, float, decimal, boolean, date, timestamp, json) is used by connector discovery, snapshot metadata and starter-model generation. Arrow types carry the physical detail.
- **Why:** the UI, the semantic model and the agent need a small stable vocabulary, not source-specific types.

## ADR-009: The engine runs compiled SQL only
- **Status:** accepted, M0
- **Decision:** `QueryEngine.execute` takes a `CompiledQuery` (SQL, parameters, snapshot refs, row limit, timeout). The semantic compiler, RLS and the cache sit outside the engine. The engine exposes its sqlglot `dialect` so the compiler can target it.
- **Why:** swapping the engine later means implementing four methods, with no change to the API, the compiler rules or the cache.

## ADR-010: A single `api` process in v1
- **Status:** accepted, M0
- **Decision:** `api` runs one Uvicorn process. Request handlers use sync SQLAlchemy sessions in the threadpool; DuckDB queries run in threads; SSE uses an in-process publish/subscribe.
- **Why:** the result cache and the SSE channels are in-process, and agent writes (MCP, assistant) happen in `api`, so live updates need no cross-process bus. The worker only reports job status, which the UI polls.
- **Revisit when:** more than one api process is needed. The likely answer is Postgres `LISTEN/NOTIFY`.

## ADR-011: Verification tooling runs in containers, tasks are npm scripts
- **Status:** accepted, M0, revised M1
- **Decision:** the dev machine has Git, Docker and Node, but no Python or uv. Backend lint, type checks and tests run in the `dev` image target through the `tools` service in `compose.dev.yml`. The task runner is the root `package.json` (no dependencies), not `tasks.py`, because Node is on the host and Python is not. `uv.lock` is generated in a container (`npm run lock:backend`).
- **Why:** nothing extra to install on the laptop, and the same commands work on the server.

## ADR-012: Financial-year calendar
- **Status:** accepted, M1 (requested in the M0 review)
- **Decision:**
  - Three workspace settings: `WORKSPACE_TIMEZONE` (default `Australia/Melbourne`), `WEEK_START` (default `monday`) and `FISCAL_YEAR_START_MONTH` (default `7`). They are exposed in `/api/config` under `calendar`.
  - Three extra grains: `fiscal_year`, `fiscal_quarter`, `fiscal_month`. Every grain, fiscal or not, returns the **start date of its period**, so results sort correctly and the engine needs no label logic. `fiscal_month` has the same buckets as `month`; it differs only in its label (period 1 to 12).
  - A fiscal year is named after the calendar year it **ends** in: with a July start, FY2027 is 1 July 2026 to 30 June 2027. With a January start, fiscal and calendar grains are identical.
  - Relative ranges gain `this_fiscal_year`, `last_fiscal_year`, `this_fiscal_quarter`, `last_fiscal_quarter`, `fiscal_year_to_date`, `fiscal_quarter_to_date` and `last_N_fiscal_years` / `last_N_fiscal_quarters`.
  - Meaning of relative ranges, for all units: `this_<unit>` is the whole current period (including its future part); `last_<unit>` is the previous complete period; `last_N_<units>` is N periods ending with the current one, up to today; `<unit>_to_date` runs from the start of the current period to today.
  - The rules live in one pure module, `opsis/semantic/calendar.py`, with tests. The M3 compiler resolves relative ranges to literal dates with it and emits date truncation that matches `period_start`. Labels such as "FY2027" or "Q2 FY2027" are formatted in the frontend from the period start date plus the `calendar` config.
- **Why:** one definition of the calendar for the compiler, the UI and the agent. Returning dates keeps the engine contract simple.
- **Not included:** 4-4-5 or week-based fiscal calendars, and a fiscal year that does not start on the first of a month.

## ADR-013: The api container is published on loopback in server mode
- **Status:** superseded by ADR-016 (M1 review). The brief now says the api publishes on `BIND_ADDRESS` in both modes, and on the server that is the LXC's LAN IP. The text below is kept for history only.
- **Decision:** `compose.yml` always publishes `api` on `${BIND_ADDRESS}:${HTTP_PORT}`. The server template sets `BIND_ADDRESS=127.0.0.1`, so the api is reachable only from the server itself and Caddy remains the only public entry. The brief says server mode publishes only Caddy's ports.
- **Why:** Compose cannot drop a `ports` entry based on `.env`, and the brief requires one `compose.yml` with all differences in `.env`. A loopback publish exposes nothing and is handy for diagnostics.
- **Guard:** `AUTH_MODE=none` and `MCP_AUTH=none` are rejected in server mode regardless of the bind address.

## ADR-014: What fails fast
- **Status:** accepted, M1; revised at the M1 review
- **Decision:** startup rejects:
  - `AUTH_MODE=none` or `MCP_AUTH=none` off loopback or in server mode;
  - public share links without sign-in or outside server mode;
  - a non-https `PUBLIC_BASE_URL` in server mode (localhost excepted);
  - an https `PUBLIC_BASE_URL` with empty `TRUSTED_PROXIES`;
  - `JOB_RUNNER=worker` without the `server` Compose profile;
  - in server mode, a placeholder or short `POSTGRES_PASSWORD` (under 12 characters, or containing words such as "change" or "password") and a missing `ENCRYPTION_KEY`;
  - an `ENCRYPTION_KEY` that is not a valid Fernet key, in any mode;
  - malformed URL, base path, proxy list, timezone, week start, fiscal month or fiscal label.
- All problems are reported together. Secret values are never echoed in the message.
- **How it fails:** a one-shot `config-check` service runs first; `api` and `worker` depend on it with `condition: service_completed_successfully`. A bad `.env` therefore stops `docker compose up` once, and the reason is in `docker compose logs config-check`. There is no restart loop.
- **Consequence:** the server template no longer boots as shipped. That is intended: it has three values marked CHANGE.
- **Local mode:** an empty `ENCRYPTION_KEY` is allowed. A key is generated on first use and stored in the `opsisdata` volume (`/data/secrets/encryption.key`), so a laptop install needs no setup. Losing that volume loses the key along with the data it protects.
- **Still to come:** the same placeholder rule will apply to each new secret as it is introduced (`ADMIN_INITIAL_PASSWORD` and `GOOGLE_CLIENT_SECRET` in M6, `ANTHROPIC_API_KEY` in M7).

## ADR-015: Smaller M1 choices
- **Status:** accepted, M1
- **Migrations** run in the `api` entrypoint before Uvicorn starts. The worker waits for `api` to be healthy, so only one process migrates.
- **Entrypoint** is `python -m opsis <api|worker|migrate|check-config>`, in Python for cross-platform parity.
- **Image tags:** base images are pinned to a release line (`python:3.12-slim-bookworm`, `node:24-bookworm-slim`, `postgres:16-bookworm`, `caddy:2-alpine`, uv `0.13.8`); Python and npm packages are pinned exactly by lockfiles. `cloudflared` and `ollama` use `latest` until the milestones that exercise them (M6, M7) pin a tested version.
- **Test HTTP client:** the dev dependency is `httpx2`, which the installed Starlette test client now asks for in place of `httpx`. The brief's `httpx` remains the choice for runtime HTTP calls when they arrive.
- **Frontend:** Tailwind v4 through its Vite plugin. shadcn/ui components and the other listed libraries are added when the first screen needs them (M2 forms), not before.
- **Errors:** every API error is `{"error": {"code", "message", "details"}}`; validation details carry JSON pointer paths.

## ADR-016: Sub-path hosting behind an existing reverse proxy
- **Status:** accepted, M1 catch-up (brief section 3.1). Supersedes ADR-013.
- **One setting:** `PUBLIC_BASE_URL` may carry a path. `Settings.base_path` is that path (`""` locally, `/opsis` on the server). Nothing else stores a URL or prefix.
- **The app owns the prefix:** every router is included with `prefix=base_path`, static assets are mounted at `{base}/assets`, and the SPA fallback is registered at `{base}/{path}`. A request outside the prefix matches no route and gets a JSON 404. `GET {base}` redirects to `{base}/`. I chose explicit prefixes over an ASGI `root_path` or a sub-application mount because the proxy forwards the path unchanged and there is then exactly one place where the prefix is applied.
- **Runtime frontend base:** Vite builds with `base: "./"`. The backend serves `index.html` with an injected `<base href="{base}/">` and a `<script id="opsis-config" type="application/json">` block. `src/lib/runtime.ts` reads it; the API client, React Router `basename` and (later) SSE URLs all go through it. The block is data, so the CSP stays `script-src 'self'` with no inline script.
- **Cookies:** names are prefixed `opsis_` and `Path` is the base path (`/` locally). `Secure` follows the scheme of `PUBLIC_BASE_URL`, not the request, so it cannot be downgraded by a missing forwarded header.
- **CSRF, brought forward from M6:** an `opsis_csrf` cookie is issued on first contact, and every POST, PUT, PATCH or DELETE under `{base}/api/` must repeat it in `X-CSRF-Token`. This is needed now because M2 adds write endpoints, and with `AUTH_MODE=none` any web page could otherwise post a form to `localhost:8080`. Requests with a Bearer token are exempt (browsers never attach those on their own).
- **Forwarded headers:** Uvicorn runs with proxy headers only when `TRUSTED_PROXIES` is set, and honours them only from those addresses or CIDR ranges.
- **HSTS:** never sent by the app. It applies to the whole domain, so it belongs to the proxy.
- **CORS:** none. The UI is same-origin.
- **Streaming:** `opsis/api/sse.py` builds SSE responses with `X-Accel-Buffering: no` and a keep-alive comment every `SSE_KEEPALIVE_SECONDS` (default 15). The first real stream arrives in M5.
- **Publishing:** `api` publishes `${BIND_ADDRESS}:${HTTP_PORT}` in both modes. The server template defaults to `0.0.0.0` with a note to set the LXC's LAN IP and firewall the port to the proxy.
- **Profiles:** `server` adds only the worker; `caddy` is its own optional profile; `proxytest` runs nginx at `http://localhost:8088` with another app at `/` and Opsis at `/opsis/`. `deploy/proxytest/nginx.conf` is the reference for the real proxy.
- **Healthcheck:** `python -m opsis healthcheck` calls `{base}/healthz`.
- **Several cookies with one name (found in M2 testing):** browsers do not separate cookies by port, so a laptop that has run Opsis at `localhost:8080/` and at `localhost:8088/opsis/` sends two `opsis_csrf` cookies. The CSRF check therefore accepts a header that matches any of them (`cookies.cookie_values`). The session cookie lookup in M6 must do the same.

## ADR-017: Data ingestion choices
- **Status:** accepted, M2
- **Connector ids:** `file` (CSV and Excel upload), `postgres`, `mysql`. The brief's layout calls the first folder `csv/`; `file` is used because it also reads Excel.
- **Registry:** a built-in connector is a package under `opsis/connectors/` that exports `CONNECTOR`. Drop-in connectors live in `plugins/connectors/<id>/__init__.py` (copied to `/app/plugins`), and installed packages can use the `opsis.connectors` entry point. A broken plugin is logged and skipped.
- **CSV reading uses DuckDB**, with dialect and type detection over the whole file, so a column that turns into text on row 90,000 does not break the load. Excel uses openpyxl; a column with mixed value types is stored as text.
- **SQL connectors** share `connectors/sql_base.py`. Table and column names come only from the connector's own discovery, are quoted per database, and cursor values are bound parameters. Sessions are read-only. Rows are streamed with a server-side cursor.
- **Type mapping:** eight logical types (ADR-008). Decimals keep their scale (`decimal128(38, s)`); a numeric with no declared scale is stored as float. Timestamps with a zone are stored as UTC. JSON and unknown types are stored as text.
- **Row estimates** are shown only when trustworthy: exact for files, the planner estimate for Postgres when it has one, never for MySQL (its figure was 0 for a 5,000 row table in testing).
- **Snapshots:** see `docs/ARCHITECTURE.md` for full, append and merge. Append hard-links the previous files, so it costs no extra disk for old rows. A source whose columns changed fails an incremental refresh with a message asking for a full rebuild; the current data stays in place.
- **One transaction:** the refresh handler does not commit. `run_one` commits the snapshot row, the dataset pointer, the cursor state and the job status together. Pruning runs after that commit and cannot fail the job.
- **Runner recovery:** v1 has one job runner per install. At start it marks any job still "running" as failed ("Interrupted by a restart") and deletes half-built `.tmp` snapshot directories.
- **Retention:** `SNAPSHOT_RETENTION` (default 3, minimum 2) applies to every dataset. A per-dataset setting can come with the scheduling UI in M8.
- **Uploads** go to `/data/uploads/<id>/<name>`, limited by `MAX_UPLOAD_MB` and to `.csv .tsv .txt .xlsx .xlsm`. File names are flattened to a safe name, and the connector refuses any path outside the uploads folder. An upload is deleted with its connection. Uploads from an abandoned form are not cleaned up yet.
- **Permissions:** admins manage connections and uploads (`connections:manage`). Editors can list connections and tables and manage datasets (`datasets:edit`). Per-dataset access control arrives in M6.
- **Sample data:** the `sample` Compose profile starts a MySQL 8.4 container with `donors` and `gifts` tables. It is a demo and test source only, with a published throwaway password; MySQL itself is not a dependency of Opsis.

## ADR-018: Connection forms use a small built-in schema form, not react-jsonschema-form
- **Status:** accepted for M2. **Deviation**, to revisit in M4.
- **Decision:** `frontend/src/components/SchemaForm.tsx` renders a connector's `config_schema()` (text, number, boolean, enum, secret and upload fields). Validation is done by the backend with `jsonschema`, which returns one message per JSON path, and the form shows each under its field.
- **Why:** rjsf validates in the browser with ajv, which compiles validators using `new Function`. The brief requires a strict CSP with no inline or evaluated script on a domain shared with other apps, and that blocks ajv's compiler. The alternatives were to weaken the CSP with `unsafe-eval` or to precompile validators at build time, which does not work for schemas that arrive at runtime from plugins.
- **Cost:** only flat schemas are supported. That covers connectors. Visual config panels in M4 may need nested objects and arrays.
- **To decide in M4:** keep extending the built-in form, or use rjsf with a validator that does not need `eval` (for example a non-compiling JSON Schema validator behind rjsf's validator interface). The same question applies to validating dashboard specs in the browser with ajv.
- **Also deferred:** shadcn/ui. The M2 screens use a handful of Tailwind components in `components/ui.tsx`. shadcn/ui is worth adding when dialogs, menus and popovers are needed (the M4 editor).
- **M2 review:** keep the built-in form for connections. At the start of M4, prototype rjsf with a validator that works under the strict CSP, then decide.
- **Decided in M4:** visual config panels use rjsf (`@rjsf/core` 6) with our own validator, `frontend/src/lib/schemaValidator.ts`, built on `@cfworker/json-schema`, which interprets a schema instead of compiling it. The prototype and the finished editor run under the strict CSP with no violations. ajv is not used anywhere in the browser: rjsf's own `@rjsf/validator-ajv8` import is aliased to our validator in `vite.config.ts` so it is never bundled. Connection forms keep the built-in `SchemaForm` (flat schemas, secret and upload fields, errors from the backend). Dashboard specs are validated by the backend only (`POST /api/dashboards/validate`); the JSON tab gets inline hints from Monaco's JSON worker using the same schema files.
- **Still deferred:** shadcn/ui. The editor is built from the existing Tailwind components; no dialog or popover library was needed.

## ADR-019: Semantic layer and query compiler
- **Status:** accepted, M3

**Models**
- One model per dataset, described by `spec/semantic-model.schema.json` (a fourth spec file). Stored as JSON, not JSONB, because JSONB re-sorts keys and a model must keep its author's order in field lists and YAML.
- A starter model is generated when a dataset is first refreshed: a dimension per column, a row count, and a sum for each numeric column that is not an identifier. While nobody has edited it, it is regenerated on each refresh so it follows the source's columns. The first save makes it "edited" and it is never touched again.
- Validation is two-phase like dashboards (ADR-004): the schema, then columns, expressions, measure references and cycles, joins and RLS rules. Every problem has a JSON pointer path.
- YAML uses the YAML 1.2 rule for booleans (only `true` and `false`). Under YAML 1.1 the `on:` key of a join is read as `True`.
- Not built: model version history, and a command to sync a whole `models/` folder. Export and import are per model, through the API and the UI.

**Expressions (risk R4)**
- Dimension expressions, segment filters, RLS filters and measure formulas are parsed with sqlglot and every node is checked against an allow-list in `opsis/semantic/expressions.py`: columns of the dataset, literals, operators, CASE, CAST to basic types, and a fixed list of scalar functions. Subqueries, table functions, aggregates, window functions, parameters and unknown functions are rejected by name.
- Non-deterministic functions (`now()`, `current_date`, `random()`) are not allowed, so a cached result is always the right result. Relative dates come from query ranges instead.
- A measure formula may only combine other measures (`{total} / NULLIF({count}, 0)`). It cannot contain a column or an aggregate, so every aggregate in a query comes from a declared base measure.

**Compiler**
- Output is one SELECT built as a sqlglot tree. Field references are looked up in the model; values become literals in the tree; sqlglot renders the text. Values are literals, not bound parameters, so the SQL text alone identifies the result (see the cache). This narrows the M0 note that said "values as parameters".
- Every grain returns the start date of its period (ADR-012). The SQL truncation is tested against `calendar.period_start` for every grain, both week starts and six fiscal start months.
- Joins: only joins declared in the base dataset's model, one hop, and only `many_to_one` or `one_to_one`. Dimensions may come from the joined dataset; measures must come from the base dataset. A `one_to_many` join is refused because it would double-count.
- Text matching (`contains`, `starts_with`, `ends_with`) is case-insensitive and literal: `%` and `_` in the value are ordinary characters.
- Filters on measures become HAVING. Decimal results are sent to the browser as JSON numbers; exact decimals stay in the snapshot.
- A query's row limit is capped by `QUERY_MAX_ROWS` (default 10,000); one extra row is fetched to report `truncated`.

**Row-level security**
- A dataset's rules are applied inside the subquery that reads its snapshot, so no filter, join or segment can widen them. On a joined dataset this hides that dataset's rows (the joined fields become null); it does not remove rows of the base dataset.
- Rules that apply to the user's role are ANDed. The default roles are viewer and editor; admins are exempt unless a rule lists them.
- A rule whose user attribute is missing, empty, or not a text, number or boolean (or list of those) denies every row. A list is only valid after `IN`.
- A rule that fails to compile blocks queries on that dataset for the roles it applies to. It never fails open.
- User values are substituted as literals in the tree. A value containing SQL is just a string that matches nothing.
- Admins can run a query as another role and attribute set (`previewAs`) to test rules. No other role can.

**Engine and cache**
- `DuckDBEngine` opens an in-memory connection per query, with a memory limit, a thread cap, a temp directory, extension auto-install and auto-load switched off, and a watchdog timer that interrupts the query at `QUERY_TIMEOUT_SECONDS`.
- `ResultCache` is an LRU per process (`QUERY_CACHE_ENTRIES`, default 200) keyed by a hash of the SQL. The SQL contains the snapshot path, the user's RLS values and relative dates resolved to real dates, so a refresh, a different user or a new day each produce a different key without any invalidation logic.

**Other**
- DuckDB treats column names case-insensitively, so columns that differ only by case are stored under distinct names at ingestion (`Fund`, `fund_2`).
- Reading models and running queries needs `dashboards:edit`; saving a model needs `models:edit`. Viewers will query through published dashboards (M4), not through `/api/query`.
- **Timezones:** resolved in ADR-020.

## ADR-020: M3.5 additions to the semantic layer
- **Status:** accepted, M3.5 (from the M3 review)

**Timezones**
- A source value that identifies an instant (Postgres `timestamptz`, a CSV timestamp written with an offset) is stored as a UTC instant: the Parquet column is `timestamp[us, tz=UTC]` and the snapshot's column list carries `"tz": "UTC"`.
- A timestamp without a zone is wall-clock time and is taken to be in `WORKSPACE_TIMEZONE`. A model can override that per dimension with `timezone: <IANA name>` (for example `timezone: UTC` for Salesforce datetimes that arrive without an offset).
- The compiler converts both kinds to workspace wall-clock time in `dimension_sql`, before anything else uses the value, so grains, date ranges, filters and plain selection all agree. Dates are never shifted.
- The conversion is explicit in the SQL (`TIMEZONE('Australia/Melbourne', col)`), the engine's session timezone is pinned to UTC, and the zone name is part of the SQL text, so it is part of the cache key.
- Datasets refreshed before this change stored `timestamptz` as naive UTC. They convert correctly after their next full refresh. An incremental refresh of such a dataset reports "the columns have changed, run a full refresh".
- MySQL `DATETIME` and `TIMESTAMP` are both read as wall-clock time. Set `timezone` on the dimension if the server keeps them in UTC.

**Conditional measures**
- A measure with `agg` may have a `filter`: a boolean expression over the dataset's columns, in which a segment can be used by name in braces (`{large} AND region = 'VIC'`). It compiles to `agg(...) FILTER (WHERE ...)` and goes through the same allow-list as every other model expression. Formula measures cannot have a filter; they combine measures that already do.

**Model version history**
- `semantic_model_versions` holds an immutable row per save: definition, version number, author type (user, agent or system), author, optional message. `semantic_models` keeps the current definition and its version number.
- Restore copies an old version into a new one after validating it against today's columns. History is never rewritten.
- `PUT /api/models/{dataset}` accepts `baseVersion`. A stale value returns 409 `version_conflict`. This is what the agent will use in M5; the UI sends it too.
- Starter models are versions as well: version 1 when generated, and a new version only when a refresh actually changes the generated model.

**Values in queries**
- sqlglot literals are kept (not bound parameters). Every value is checked in one place, `compiler._value`, before it becomes a literal: numbers must be finite `int` or `float` (not strings, booleans, NaN or infinity, and within 64 bits); dates must match `YYYY-MM-DD` exactly and be real dates; booleans must be booleans; text is capped at 1,000 characters and may not contain a null byte. The query schema also caps text at 1,000 characters. RLS attribute values get the same checks and deny when they fail.

**Concurrency**
- Query endpoints are plain `def` functions, so FastAPI runs them in its worker thread pool and DuckDB never runs on the event loop. `QueryRuntime` holds a semaphore of `QUERY_MAX_CONCURRENT` slots (default 4); other queries wait, and get 503 `busy` if they wait longer than the query timeout. Cached results need no slot.
- Worst-case query memory is therefore about `QUERY_MAX_CONCURRENT` times `QUERY_MEMORY_LIMIT_MB`. Measured figures are in `PROGRESS.md`.

**RLS exemptions (decided at the M3 review)**
- Admins stay exempt by default. The compiler reports when an exemption applied (`rlsBypassed` in every query result) and the UI shows an "RLS bypassed" badge.
- `UserContext.may_be_exempt = False` makes every rule apply whatever its role list says. Share links and any anonymous access will use it (M6), so they never inherit an owner's exemption.
- "View as" a specific user or role on a dashboard is planned for M6.

## ADR-021: Dashboards, the editor and the v1 visuals
- **Status:** accepted, M4

**Storage and versions**
- `dashboards` holds the title, the latest version number and the published version number. `dashboard_versions` holds one immutable row per save: the full spec, author type (user, agent or system), author and an optional note. Specs are stored as JSON, not JSONB, so key order survives (same reason as models, ADR-019).
- The draft is the latest version. Published is a pointer to one version. Restore copies an old version into a new one after validating it against today's models; history is never rewritten.
- `PUT /api/dashboards/{id}` takes the full spec and `baseVersion`. A stale value returns 409 `version_conflict`. JSON Patch writes for the agent arrive with MCP in M5.

**Validation**
- Two phases (ADR-004). Phase one is `spec/dashboard.schema.json`. Phase two checks unique ids, that the visual exists, that bindings satisfy the manifest's roles (count and field kind), that `config` matches the manifest's `configSchema`, that every field is reachable from the item's dataset, that sorts and filters refer to real fields, and that items fit the grid. Every problem carries a JSON pointer path, for example `/items/0/bindings/value/0`.
- Invalid specs are never stored. The JSON tab applies nothing unless the whole document is valid.

**Queries**
- The browser never sends a query for a dashboard item. It sends the item id and the view state (filter values, cross-filter selections, drill grains) to `POST /api/dashboards/{id}/data`, and the backend derives the semantic query from the stored spec. A viewer can therefore only ask the questions the dashboard author defined.
- Editors may send an unsaved spec inline (`source: "inline"`) so the editor can preview changes; it is validated the same way and needs `dashboards:edit`. Editors also get the derived query back for the "show query" use; viewers do not.
- Viewers read the published version only. Row-level security applies as in ADR-019, and `rlsBypassed` is passed through so each tile shows an "RLS bypassed" badge when an exemption applied.
- Filter option lists come from `POST /api/dashboards/{id}/filter-options`, which runs a distinct-values query on the filter's field under the same RLS.

**Filters, cross-filtering and drill-down**
- Filter controls: single select, multi-select, date range (relative ranges including financial years, or fixed dates) and text search. A filter applies to every item whose dataset can reach its field, or to the items listed in `targets`.
- Clicking a mark on a chart, or a row value in a table, sets a cross-filter on that field for the other items. It is view state, not part of the spec, shown as a removable chip. A dashboard can switch it off (`interactions.crossFilter`).
- Drill-down through time grains is a per-tile grain selector (year, quarter, month, week, day, and the fiscal grains when the binding uses them). It is also view state.
- KPI comparison (`previous_period` or `previous_year`) runs a second query with the date range shifted.

**Visuals**
- Each visual is a folder in `frontend/src/visuals/<id>/` with `manifest.json` (roles, `configSchema`, minimum size) and `Render.tsx`. The frontend finds them with `import.meta.glob`; the backend reads the same manifests from `VISUALS_DIR` to validate specs. v1: table, KPI, bar, line, area, combo, pie or donut, scatter, text.
- Charts use ECharts 6 with the canvas renderer, loaded as a lazy chunk. Text is a small safe Markdown subset rendered as React elements (no HTML pass-through; links limited to http, https and mailto).
- Chart rules, fixed in code rather than left to each dashboard: an eight-colour categorical palette checked for colour-blind separation in light and dark; colours assigned by series name in a fixed order so a filter never repaints the survivors; a ninth and later series folded into "Other"; bars at most 24px wide with a rounded data end; 2px lines; a legend whenever there are two or more series; text in ink colours, never the series colour; every chart can be switched to a table of the same data.
- The combo chart draws bars and lines on one value axis by default. **Changed at the M4 review:** a measure in the bars or lines role may ask for the right-hand axis with `{"field": ..., "axis": "right"}` (the usual case is gift amount as bars against gift count as a line, which is flat on a shared axis). Roles opt in with `"axis": true` in the manifest, so no other visual accepts it. To keep two scales readable, each axis is named after its measures, the legend marks right-axis series, and only the left axis draws grid lines.
- Scatter plots colour at most three groups plus "Other".
- Themes: `theme.mode` (auto, light, dark) and an optional palette override in the spec. Named presets beyond "default" wait for branding in M6.

**Editor**
- react-grid-layout 2 for drag and resize. Only a finished drag or resize is recorded as an edit; the grid's own re-packing after a removal or an undo is not, otherwise it buried the real step in the undo history.
- Selection is on an element inside each tile, because the grid library owns the tile's own mouse handlers. Tiles can also be selected from the keyboard.
- **Deviation (accepted at the M4 review for v1):** field wells are role lists with an "Add a field" selector and remove buttons, not drag-and-drop of fields. Drag-and-drop is in the M8 backlog.
- Undo and redo keep up to 100 states in memory. Version history shows a line diff of the JSON between a version and what is on screen.
- Monaco is bundled locally (no CDN) as a lazy chunk with its JSON worker, so it works under the CSP and offline. It is about 3.4 MB (0.9 MB gzipped) and loads only when the JSON tab is opened.

## ADR-022: MCP server, access tokens, agent writes and live updates
- **Status:** accepted, M5

**Transport**
- The official MCP Python SDK (2.3), using its low-level `Server` with our own handlers, served over Streamable HTTP at `{BASE_PATH}/mcp`. It is added to the FastAPI app as one exact route, not a mount, so no trailing-slash redirect can happen behind a proxy.
- **Stateless, with plain JSON responses.** Every request stands alone: there is no session id to keep, nothing to store and nothing to stream, which is the simplest thing to carry through a reverse proxy. GET and DELETE on the endpoint answer 405, as the MCP spec allows for a server that offers no stream. The cost is that the server cannot push notifications to an MCP client; no tool needs that.
- Tool code is ordinary synchronous service code and runs in a worker thread, so a slow query never blocks the event loop.

**Tools**
- Defined in `opsis/mcp/tools.py` as plain functions behind one entry point, `tools.call`. Nothing in that file knows about MCP, so the in-app assistant (M7) will call the same functions.
- 21 tools. Not built yet: `share_dashboard` and `create_share_link`, which need the sharing model of M6. The catalogue supports a feature flag per tool, so a tool of a feature that is off is not listed and cannot be called.
- Written for small models (asked for at the M4 review):
  - datasets are referred to by name and fields by `dataset.field`, never by internal id; a dashboard may be named by title when the title is unique;
  - every description says when to use the tool and ends with one example input, and a test checks that each example is valid input for its tool;
  - arguments are validated against the schema of the tool before anything runs. An object or list sent as a JSON string, and a number sent as a string, are accepted;
  - `list_visuals` with a dataset returns a ready-to-use example item for every visual, built from the real fields of that dataset. A test checks that every example passes validation as it stands;
  - every failure is text with a stable code, the problems by JSON path, and a "What to do" line naming the next call. A wrong name gets "Did you mean" and the list of real names; a stale version says which version is current and to read again and retry;
  - results are compact JSON, lists are capped (`run_query` 1,000 rows, `preview_dataset` 100), and write results say what to do next and carry the editor link.
- Agent edits to dashboards and models are JSON Patch (RFC 6902) with `base_version`. The patch code is our own (`opsis/dashboards/patch.py`) so that each error names the operation and what is really at that path. All operations apply or none do, and the result goes through the same validation as a save from the UI.
- Row-level security: `run_query` goes through the semantic layer like everything else. `preview_dataset`, `profile_column` and the sample values in `describe_dataset` read rows directly, so they are refused (or left out) when a rule applies to the role of the caller.

**Who is calling**
- `MCP_AUTH=none` (allowed only on a loopback bind): calls run as the built-in admin.
- `MCP_AUTH=token`: `Authorization: Bearer <token>`. Personal access tokens are made on the Access tokens page, shown once, and stored as a SHA-256 hash (the token is 256 random bits, so a slow password hash adds nothing). Each has scopes (`read`, `edit`, `publish`, `admin`), an expiry of at most a year, can be revoked, and records when it was last used.
- A call runs as the owner of the token. A tool needs both the role permission of the owner and the scope on the token, so a token can narrow what its owner may do but never widen it. Tools the caller cannot use are not listed. The `admin` scope exists but no tool needs it yet.
- Tokens work for MCP only, not for the REST API.
- A request that carries an `Origin` header from another site is refused, so a web page cannot drive a local server from the browser.
- Not built: OAuth for claude.ai connectors (a later milestone in the brief).

**Audit**
- Versions created through MCP have `author_type = agent` and the user the call ran as. Every write tool also adds an audit row `agent.<tool>` with the tool, a summary of its arguments (paths of patch operations, not whole specs), the version it created, and how the caller was authenticated.

**Live updates**
- `GET /api/dashboards/{id}/events` is a server-sent event stream for an open editor: `hello` (the current version, on every connect), `version_created` and `published`.
- The hub is in the memory of the api process (`opsis/services/events.py`). All dashboard writes happen in that one process (REST, MCP, and later the assistant), so no broker is needed. If the api ever runs as several processes this must become Postgres LISTEN/NOTIFY; the interface is two functions.
- Each browser tab sends a random id with its writes (`X-Opsis-Client`), echoed in the event, so a tab ignores the events it caused.
- In the editor: a change from elsewhere is loaded at once when there is no unsaved work, with a notice "Updated by assistant. Undo". Undo restores the version the editor had before, as a new version, so the change by the agent stays in the history. With unsaved work the editor keeps it and offers to load the new version instead.

**Testing**
- Playwright (`e2e/`, run with `npm run smoke`) drives a real browser, and the official MCP TypeScript client, against the running stack at the root and at the sub-path. It replaces manual browser checks from M5 on.

## ADR-023: Sign-in, access lists, share links and tokens on the REST API
- **Status:** accepted, M6

**Sign-in**
- Passwords are hashed with argon2id (`argon2-cffi` defaults). Rules: at least 12 characters, not the email, at least four different characters. A failed sign-in takes as long for an unknown email as for a wrong password, and the message is the same.
- Sessions are rows in `sessions` keyed by the SHA-256 of a random cookie value (`opsis_session`, HttpOnly, SameSite=Lax, Secure under https, `Path` = base path). They end after `SESSION_IDLE_HOURS` without use (default 12), after `SESSION_MAX_DAYS` (default 14), on sign-out, on "sign out everywhere", when the password changes (other sessions only) and when the user is deactivated. `last_seen_at` is written at most once a minute.
- A password set by someone else (`ADMIN_INITIAL_PASSWORD`) must be changed before anything else works: every other route answers 403 `password_change_required`.
- Lockouts (`login_attempts`): failures are counted per email (5), per client address (30) and per share link (5) within 15 minutes; each failure past the limit locks the key for 1, 2, 4 ... minutes, at most an hour. Counting in Postgres makes it hold across restarts and processes. A lockout can be used to annoy someone; it is short and backs off, which is the usual trade-off.
- Invitations and admin resets are one-time links (`/set-password/<token>`, stored hashed, 7 days and 24 hours), shown once to the admin to pass on. `FEATURE_EMAIL` (M8) will send them instead.
- **Deviation:** `ADMIN_INITIAL_PASSWORD` is not required. With `AUTH_MODE=full` the first admin can sign in with Google instead; otherwise the log says how to get a link with `python -m opsis reset-link`. `ADMIN_EMAIL` is required.

**Google**
- Authorization code flow with PKCE (S256), state and nonce, scopes `openid email profile`. The flow's secrets travel in a 10-minute encrypted cookie (Fernet with `ENCRYPTION_KEY`, bound to its purpose), so a callback from another browser is refused. The ID token is verified against the provider's published keys: signature (RS256), issuer, audience, expiry and nonce; the keys are fetched again once if they have rotated.
- Only a Google-verified email is used. The allowlists (domains, addresses) are checked first, then the account: linked by Google subject, else matched by email (which links it), else created as a viewer only with `GOOGLE_AUTO_PROVISION=true`, which in turn requires an allowlist. Each refusal returns to the sign-in page with a reason, and is audited.
- **Deviation:** Authlib provides PKCE and token generation; the ID token is verified with `joserfc` (Authlib's JOSE library, which Authlib 1.9 depends on); the two HTTP calls use the standard library rather than an Authlib client, to avoid adding an HTTP client dependency.
- `GOOGLE_DISCOVERY_URL` exists so the smoke tests can use a fake provider (`e2e/fake-oidc.mjs`). It defaults to Google.

**Access**
- Dashboards: owner, shares to `user:<id>`, `group:<id>` or `everyone` as viewer or editor, and admins. Viewers see the published version only, including its title in lists. Editing also needs the editor role; deleting needs the owner or an admin. A dashboard someone cannot view answers 404, so its existence is not revealed (MCP lookups by title and "Did you mean" follow the same rule).
- Datasets: unrestricted by default; when restricted, only admins and granted users or groups may query, preview, model or build on them. A dataset someone may not use counts as missing when they validate or save a dashboard. Viewing a dashboard built on it needs no grant: the dashboard decides the questions, and RLS applies as the viewer.
- **Decided at the M5 review:** raw previews (REST and MCP) read through the same RLS-filtered scan as queries (`compiler.secured_scan`), and leave out the total row count when a rule applies. A rule that cannot be applied refuses.
- "View as" (admins): data requests may carry `viewAs`, a user id or a role and attribute set; RLS then applies as for that user. It shows their data, not whether they may open the dashboard.

**Share links**
- 32 random bytes, stored as a SHA-256, shown once; optional expiry and password; revocable; view count. They serve only the published version, and stop when the dashboard is unpublished.
- The link's attribute set is chosen when it is made. Empty (the default) means every RLS rule denies. Only an admin may choose any set; others may give none or their own, so a link can never show more than its maker can see. The link's viewer is never exempt from a rule.
- Available only with `FEATURE_PUBLIC_SHARE_LINKS`, which needs server mode and sign-in; otherwise the routes are not registered.

**Access tokens on the REST API (decided at the M5 review)**
- The same personal access tokens as MCP, with the same scopes: `read` for reading (including POSTs that change nothing, such as queries and validation), `edit` for changes, `publish` for publishing and sharing, `admin` for admin work. A token never exceeds its owner's role.
- Tokens cannot create tokens, change passwords or sign out sessions: those need a person in a browser.

**Local mode**
- With `AUTH_MODE=none` none of the sign-in, people, groups, sharing or share-link routes exist (404). The audit log page works in every mode.

## ADR-024: Dataset owners, sharing rights and restricted data through dashboards
- **Status:** accepted, decided at the M6 review, built at the start of M7

**Who restricts a dataset**
- A dataset's owner is the person who created it. The owner (while an editor) and admins can restrict it and change its list; the owner is always on the list.
- A restriction saved by an admin is admin-set (`datasets.restricted_by_admin`), and is the admins' alone: only an admin changes who is on its list or lifts it (decided at the M7 review). Its owner then sees it read-only. Restrictions made in M6, when only admins could make them, count as admin-set (migration 0008).

**Who shares a dashboard**
- Only the dashboard's owner and admins change its sharing: people, groups, everyone, and share links. Editors change content, not access. The MCP tools `share_dashboard` and `create_share_link` follow the same rule.

**Restricted data cannot leave its list through a dashboard**
- A dashboard built on a restricted dataset shows that dataset's data to everyone who can see the dashboard. So only the dataset's owner or an admin may show it to someone outside the dataset's list. The check runs wherever the audience or the data changes: sharing (new viewers against the published version's datasets, new or upgraded editors against the draft's), creating a share link (a link's audience is always outside), saving a draft (datasets new to the draft against everyone who edits it, its owner included), and publishing (datasets new to the published version against everyone who sees it, including active links). A refusal is 403 `restricted_data`, naming the dataset, its owner and who is outside.
- The share dialog lists the restricted datasets a dashboard uses and who would gain access to their data, and blocks the save when the person may not allow that. The dataset access panel lists the dashboards that already show the dataset's data outside its list.
- Cross-filters in data requests are limited to fields the dashboard itself uses, so a viewer cannot probe other fields of a dataset through a dashboard.

## ADR-025: The in-app assistant
- **Status:** accepted, M7

**Providers** (`opsis/assistant/providers.py`)
- `anthropic`: the official Python SDK (`anthropic` 2.x, which speaks API version 2026-10-21), streamed. Model `ANTHROPIC_MODEL` (default `claude-opus-5-5`). Thinking is adaptive (always on for current models) with `display: "updates"` (beta `thinking-display-updates-2026-08-18`), so the short notes the model writes between tool calls reach the panel. Effort comes from `ANTHROPIC_EFFORT` (default `medium`, the model's own default).
- Refusal fallbacks are on: `fallbacks: "default"` (beta `server-side-fallback-2026-07-01`) re-runs a request the safety checks decline on the model Anthropic recommends for it, and the panel says which model answered. After a fallback in mid-reply, the declined part's thinking and tool calls are not sent back, as the API requires. `ANTHROPIC_FALLBACKS=false` turns this off, for a model without server-side fallbacks. A declined reply's partial output is dropped, not stored.
- No forced tool use (current models refuse it) and no sampling parameters (API version 2026-10-21 refuses them). Every tool has `eager_input_streaming`; each input is checked against the tool's JSON Schema before it runs (the MCP `call` already does this), a reply cut off at `max_tokens` never runs its calls, and an input the SDK cannot parse at all is asked for again, at most twice.
- Prompt caching: a breakpoint on the system prompt caches the tools and instructions, and automatic caching covers the conversation. The instructions never change (no date or state in them) and the tools are sorted by name, so the prefix is stable. The history is append-only and sent back byte for byte, thinking blocks included, which both the cache and Claude's preserved thinking need.
- `ollama`: Ollama's own chat API (`/api/chat`, streamed as JSON lines) at `OLLAMA_URL`, over `httpx2` (the SDK is for Claude only). Model `OLLAMA_MODEL` (default `gemma4:12b`). Every request sets the context size, `options.num_ctx` from `OLLAMA_NUM_CTX` (default 32,768, at least 16,384), so a default Ollama install works: its own default (4,096 tokens on this laptop) cuts off the instructions and tools, which take about 10,000 tokens.
- **Deviation, decided at the M7 review:** the brief names Ollama's OpenAI-compatible endpoint. That endpoint cannot set the context size per request, so in M7 it needed `OLLAMA_CONTEXT_LENGTH` set where Ollama runs. The native API replaced it. A reply that used 95% or more of the context is reported (Ollama drops the oldest messages of a conversation that does not fit), with a suggestion to start a new conversation or raise `OLLAMA_NUM_CTX`. The `ollama` Compose service is pinned to 0.40.16.
- Fail fast: `ASSISTANT_PROVIDER=anthropic` needs `ANTHROPIC_API_KEY`; the URL settings must be http or https; the model must not be empty. `ANTHROPIC_BASE_URL` exists for the smoke tests' fake model.

**The tool loop** (`opsis/assistant/loop.py`)
- Our own loop rather than the SDK's beta tool runner: one loop drives both providers, enforces the budgets, stops on request, and stores each step as it happens.
- Tools are 17 of the 23 MCP tools, called through `opsis.mcp.tools.call` with the person's own role and access, so every rule (RLS, restricted datasets, validation, audit as `agent.<tool>`) applies unchanged. Left out: `create_dashboard`, `publish_dashboard`, `share_dashboard` and `create_share_link` (the person does those with the editor's buttons), `list_connections` and `validate_model`. `patch_dashboard` and `restore_version` may change only the open dashboard.
- Budgets per request: `ASSISTANT_MAX_STEPS` tool calls (25), `ASSISTANT_MAX_OUTPUT_TOKENS` written by the model (100,000; at most 32,000 per call), `ASSISTANT_TIMEOUT_SECONDS` (600), and `ASSISTANT_MAX_ROWS` rows of a tool result shown to the model (100), with every result cut at 40,000 characters. Every tool call gets a result, run or not, so the history stays valid for the next request.
- Token usage per request is logged, audited (`assistant.request`, with tokens, cached tokens, model calls, steps, model and outcome) and added to the conversation's totals.
- Small local models: with gemma4 12B, Ollama often could not convert a long nested `patch_dashboard` call from the model's own tool-call format to JSON, logged "tool call parsing failed", and sent only the text before it, or nothing. So for Ollama the instructions ask for one dashboard item per call (three of three such calls came through in testing, against about half of the all-at-once calls), and a reply that is empty, or only announces a step ("I will add ..."), is answered with a request to make the call again, at most twice a request; the panel says when that happened. Claude keeps the all-at-once instruction, and its replies are taken as they come.
- Tried and reverted at the M7 review: every gemma4 build first wrote the line chart's time field as a bare object instead of a list of one, which validation refuses with its path, and fixed it in the next call. Showing the list form in `list_visuals` and the guide made it worse: gemma4 then wrote `x:[{...}]` in its own tool-call format with one bracket too many, Ollama dropped 3 calls in 3 builds, and one build ran out of time (against 3 of 3 builds and no dropped calls before). The examples stay as they were; the extra call is cheaper than a dropped one.
- Context per request: a `<context>` block at the start of the person's message with today's date, the open dashboard (id, version, items, filters), the selected item's spec and the datasets the person may use.

**Conversations and runs**
- Tables (migration 0009): `assistant_conversations` (one person, one dashboard, the provider and model), `assistant_messages` (the provider's own history, JSON rather than JSONB to keep key order, append-only) and `assistant_entries` (what the panel shows). Only the person can read their conversations, admins included. A conversation continues only on the provider and model that wrote it; after a change the next request starts a new one.
- A request runs as a task of its own on the event loop (`opsis/assistant/runs.py`). `POST .../assistant/messages` streams its events as server-sent events, but closing the panel does not stop it; Stop does, keeping the text written so far. One request per conversation at a time (409). In-process, like the live-update hub (R5).
- Only people use the panel, not access tokens: it spends the workspace's model budget on a person's behalf, and scripts and agents have MCP.

**The panel**
- A tab in the editor. Replies stream in; progress notes show in grey; each tool call is a step that opens to show its input and result; each change shows the version it saved, with **Undo** (restore the version before it) and **Undo all of this** per request. Undo is the ordinary restore: a new version, nothing lost.
- Send waits until the editor's changes are saved, so the assistant works on what the person sees. With the tab open the editor reloads the assistant's versions without its "Updated by assistant" banner, since the panel shows each change.

## ADR-026: Connectors, schedules, backups, email and the M8 backlog
- **Status:** accepted, M8

**Google Sheets** (`opsis/connectors/gsheets`, `opsis/services/google_oauth.py`)
- Each tab of one spreadsheet is a table. Two ways to sign in, chosen on the connection: the person's own Google account through their own OAuth client (the default), or a service account. The service account stays as the second option because it already existed and cost nothing to keep.
- **OAuth, installed-app style (decided after M8).** The connection holds the OAuth client (`credentials.json`, a Desktop app or Web application client) as an encrypted secret. "Connect Google account" runs Google's consent flow with `google-auth-oauthlib`: offline access, `prompt=consent`, PKCE (S256), and two read-only scopes. `spreadsheets.readonly` reads the sheets; `drive.metadata.readonly` lists the spreadsheets to pick from and gives the account's address (Drive's `about`). The refresh token is kept in the connection's encrypted secrets and never returned. `connections.auth_state` (migration 0011, not secret) holds the account, the scopes and the status.
- **Where Google comes back to.** Google's documentation (checked after M8) keeps the loopback redirect for Desktop clients, on "a random available port", and allows `localhost` with a firewall caveat. It does not say whether a path may follow the port, so Opsis uses the bare root, as google-auth-oauthlib's own local server does. In local mode, where Opsis is at `http://localhost:PORT` with no sub-path, the redirect URI is therefore Opsis's root, and the page there finishes the flow ("direct"). A Web client is direct when Opsis's root is one of its authorised redirect URIs. Everywhere else ("paste"), Google sends the browser to a loopback address that does not load (the client's own, usually `http://localhost`), and the person pastes the whole address into Opsis. Google has blocked the out-of-band copy-and-paste flow, so this is its substitute. The state carries the connection's id, and the pending flow (state, PKCE verifier, redirect URI, who started it) waits in the encrypted secrets for 15 minutes.
- An existing `token.json` can be used instead of consenting again. It must have a refresh token and the same client id, and it is checked by renewing it once. If it does not list its scopes, Google's `tokeninfo` endpoint says what the token may do.
- **When Google refuses the sign-in** (`invalid_grant`: access removed, a password change, or the 7-day limit of apps in Testing), the connection is marked as needing reconnecting. Its datasets' scheduled refreshes pause (skipped, not queued, until it is reconnected), and its owner is emailed once. The UI explains the 7-day limit of Testing apps. Saving a different OAuth client on the connection ends the old sign-in.
- **Deviation:** the brief names the Google Sheets API client. The connector calls the Sheets and Drive REST APIs directly over `httpx2`, with `google-auth` for the tokens: the full client library is large and adds nothing for a few read calls. `GOOGLE_API_BASE_URL` (tests only) points those calls at a fake.
- Types come from the cells, read unformatted: numbers (integers when every value is whole), booleans, and cells formatted as dates or date-times, which become dates and timestamps in the spreadsheet's timezone (Sheets counts days from 30 December 1899). Mixed columns are text. A sheet has no reliable change marker, so only full refresh is offered.

**Salesforce** (`opsis/connectors/salesforce`)
- Each object (standard or custom) is a table, read with SOQL through the REST API (`simple-salesforce` 1.12). Sign-in goes to the org's My Domain, either with an External Client App using the OAuth client credentials flow (what Salesforce recommends for integrations) or with a username, password and security token.
- Incremental refresh merges by `Id`, following `SystemModstamp` (else `LastModifiedDate` or `CreatedDate`). SOQL date-time literals have whole seconds, so each refresh reads from the last second seen (`>=`) and the merge removes the repeats. Append is not offered: a record changes in place, so appending would keep every old copy. Records deleted in Salesforce stay until a full refresh, as with the SQL connectors. Compound fields (addresses, locations) and files are skipped; their parts are fields of their own.
- Test connection names the org's edition and whether it is a sandbox, so a test org can be confirmed as a Developer Edition before any data is read. Requests time out after 120 seconds.

**Schedules** (`opsis/services/schedules.py`, migration 0010)
- One `schedules` row per thing: `refresh:<dataset>`, `snapshot:<dashboard>:<person>`, `backup` and `cleanup`. Each has a cron expression in `WORKSPACE_TIMEZONE`, worked out with `croniter`, so 06:00 stays 06:00 across daylight saving. At most every 15 minutes. Presets cover the usual cases, and the dataset page shows the next runs before saving.
- The job runner (inline thread or worker) ticks every 30 seconds. A due row queues its job (with the dedupe key, so a refresh already queued or running is not queued twice) and moves on to its next time after now: runs missed while the runner was down are not made up, one run happens. Rows of deleted datasets and dashboards are removed. Each kind follows its flag.

**Backups** (`opsis/services/backups.py`)
- A backup is one tar file in `BACKUP_DIR`: a manifest, the metadata database (`pg_dump`, custom format), the uploaded files, and each dataset's current snapshot, so dashboards work straight after a restore. It runs as a job, and the runner runs one job at a time, so no refresh swaps a snapshot during a backup. `BACKUP_SCHEDULE` (default 02:30) and `BACKUP_RETENTION` (default 7 kept). The image carries `pg_dump` and `pg_restore` 16 from the PostgreSQL apt repository, to match the database.
- Restore is a command run with the api and worker stopped: `python -m opsis restore <file> --yes`. It replaces the database and the data folder's uploads and datasets, moving the previous ones aside. `ENCRYPTION_KEY` is not in a backup (it is in `.env`): without it a restored database's connection passwords cannot be read.
- **The clean-up job** runs every night at 03:15. It removes sessions a week after they ended, password links a month after they were used or expired, share links three months after they ended, sign-in failure counts after a day, and finished jobs after a month (each dataset keeps its latest). The audit log is kept.

**Email** (`opsis/services/mail.py`, `FEATURE_EMAIL`)
- SMTP with `smtplib`: STARTTLS, implicit TLS or none (`SMTP_SECURITY`), with optional sign-in. A message is sent while its request or job runs, with a 20 second timeout, and is never stored, so a password link never sits in a table. Each message has a plain-text part and an HTML part with inline styles. `FEATURE_EMAIL=true` without `SMTP_HOST` and an `SMTP_FROM` address fails fast.
- Invitations and reset links are emailed. If sending fails, the admin gets the link to pass on, with the reason. Without email, links are shown as before.
- "Forgotten your password?" on the sign-in page answers the same whether or not the address has an account. Every request counts, known address or not: 3 per address and 10 per client in 15 minutes, then a wait for everyone alike.
- **Emailed dashboards** ("scheduled snapshots" in the brief): a person asks for a dashboard to be emailed to them on a preset schedule. Each email is built as that person (their access, row-level security, the filters at their defaults, the version their dashboard page shows) and holds each visual's numbers: a KPI's value and comparison, and for the others the first 10 rows, with a bar beside a chart's first measure. **Deviation:** no pictures of charts. That would need a headless browser in the image, while tables show reliably in every mail client, and the email links to the dashboard. A subscription is personal and needs sign-in (an address to send to). If the person can no longer open the dashboard, or their account ends, the subscription is removed when it is next due, and nothing is sent.

**Agent inputs** (`opsis/mcp/lenient.py`, decided at the M7 review)
- The MCP tools and the assistant accept a single value where a list is expected and read it as a list of one, before validation. Where lists are expected comes from the JSON Schemas themselves (references, `allOf`, `if`/`then`/`else`, `oneOf`/`anyOf`, object properties, array items). Each normalisation is logged at debug level (`opsis.agent.lenient`) with the client, the tool and the path, to see which slips models make. Stored specs are always the strict canonical form, and the REST API and the JSON tab stay strict.

**The M8 backlog**
- **Models as a folder:** `GET /api/model-files` is a zip of `models/<dataset>.yml`, one per dataset the caller may use. `POST /api/model-files` takes such a zip, or `.yml` files: every file is checked first and nothing is saved unless all are valid (`dryRun=true` only reports). Files whose model is already the same are left alone; each changed model gets a version noted "Imported from <file>". At most 200 files and 20 MB.
- **Two-hop joins:** a dimension can come from a dataset two joins away (gifts to donors to regions). Every join on the way must be many-to-one or one-to-one. A path never goes through a restricted dataset. If two paths lead to the same dataset, a direct join must say which. After a left join the next join is left too, so no rows of the query's dataset are lost. The compiler, the spec check and the field lists share one rule (`semantic.model.reachable`), and REST and MCP queries check access to every dataset a query reads.
- **Drag and drop** in the editor: fields from a list into a visual's roles, and bound fields between roles. A role only accepts a field that fits it. The "Add a field" menus stay for the keyboard. This replaces the selectors-only wells of ADR-021.
- **Demo data:** `python -m opsis seed-demo`, or Settings, Load demo data. Three made-up datasets (15,000 gifts over the last three years, 1,500 donors, 8 regions) with their models and joins, and a published dashboard that uses a field two joins away. The rows depend only on the day. Running it again finishes a half-made demo and otherwise changes nothing.

**Other**
- A POST, PUT, PATCH or DELETE to an `/api` path that no router has answers 404, as a GET does, so a feature whose flag is off looks the same to every method. It answered 405 before, because the frontend's catch-all route matched the path.
- **Deviation, decided at M8:** SQL Lab is not in v1. `FEATURE_SQL_LAB`, its permission and its menu entry are gone; it is on the post-v1 backlog. The brief's rule still holds: there is no raw SQL from users or agents anywhere.

## ADR-027: Legacy data: values that do not fit are NULL and reported
- **Status:** accepted, after M8 (a MySQL dataset failed on a MyISAM table with zero dates)

**The problem.** Old databases hold values their column's type cannot: MySQL in a non-strict `sql_mode` keeps `0000-00-00`, `2020-00-00` and `2020-05-00`, PyMySQL returns them as text, and building the Arrow timestamp column failed the whole refresh with a Python error. Postgres has `infinity` and dates before year 1 or after 9999, which Python cannot hold. Spreadsheets and CSV files put text in number columns.

**One conversion layer for every connector** (`opsis/connectors/convert.py`)
- Connectors build their record batches through `rows_to_batch`, which hands each column's values to a `Conversion` that the refresh job passes in `ReadOptions.conversion`. Arrow first infers the values' own type; when that is exactly the column's type (nearly always), Arrow builds the array. Otherwise each value is converted on its own, and one that cannot become the column's type is stored as NULL and counted, per column and reason, with up to five distinct raw samples. Arrow is never given the target type for raw values, because it quietly bends some of them (1.5 into an integer column becomes 1).
- Conversion is lenient where the meaning is clear: `1,234` is a number, `yes`/`no`/`t`/`f`/`1`/`0` are booleans, MySQL `BIT(n)` bytes are numbers, a whole float is an integer, a decimal gets its column's scale (rounded half up, as databases round). Binary data in a text column is shown as `0x...`, never mangled. MySQL `TIME` reads as `HH:MM:SS` (hours past 24 allowed), Postgres intervals as Postgres writes them.
- **Type mapping fixes:** MySQL `BIGINT UNSIGNED` and `BIT(64)` are decimals with no fractional digits (they exceed a 64-bit signed integer), `BIT(n)` is an integer, and a `DECIMAL` or Postgres `numeric` of more than 38 digits is a double (Arrow's decimal128 holds 38). Postgres date and timestamp loaders return the server's text for values Python cannot hold, so they reach the layer instead of failing the read. Google Sheets and Salesforce pass a value that does not parse on to the layer rather than dropping it unseen.
- A failure inside the layer itself names the table, the column, its source type and a sample value; so does a failure of the cursor column.

**Invalid dates are a setting of every connection** (`invalid_dates`, added to each connector's form by the connections service): stored as NULL (the default), read as text (the connection's date and time columns become text, exactly as stored), or stop the refresh with a message naming the table, column, source type and value. Text keeps the whole column as text because a stored column has one type; a column can be set back to a date by hand.

**Column types by hand** (`datasets.column_overrides`, migration 0012): text, integer, decimal (a double), date, datetime or boolean, with an optional `strptime` format for dates. They are applied after the connector, keyed by the stored column name, so they survive the source's columns being read again. Saving them queues a full refresh (an incremental one could not add to files of the old types) and is audited. Text columns that consistently hold dates, numbers or booleans get a suggestion (from up to 1,000 values, at least 5, all fitting, with placeholders such as `n/a` and invalid dates counted apart, and numbers with leading zeros left as text); a suggestion is never applied on its own.

**The report** is kept with the snapshot (`snapshots.report`, migration 0012) and is the refresh job's `dataQuality` result: per column the values stored as NULL, why, and samples; the invalid-dates setting; date columns read as text; the overrides applied; the suggestions; the source types. The dataset page shows it, job lists show the count, and MCP's `describe_dataset` and `get_job_status` return it. Samples are the source's data, so they are left out for people who may not use a restricted dataset (job lists are open to every editor) and where row-level security hides rows from the caller. Lists of datasets carry only the count.

**Not done:** a CSV file is typed by DuckDB over the whole file, so a column with one value that is not a number or a date is text and gets a suggestion, rather than being typed with NULLs. An invalid UTF-8 byte in a CSV still fails the read with DuckDB's message (line and column).

## ADR-028: Warnings on a semantic model: repeated join keys and rules across joins
- **Status:** accepted, after M8 (both found while writing the user guide)

**The problem.** The compiler trusts a join declared `many_to_one` or `one_to_one`, so a lookup that lists a key twice counts every matching row twice, without a word. And row-level security is applied inside the subquery of its own dataset only: a rule on a joined dataset does not restrict the base dataset's rows, even through an inner join.

**Warn, never block** (`opsis/services/model_warnings.py`). The data of a joined dataset changes with each refresh, so a save that was fine can be wrong tomorrow, and a duplicate that no base row refers to does no harm. Query semantics do not change. Each warning has a code, a JSON path to the base model's join, a message and the dataset it is about. They come with `GET`, `PUT` and restore of a model and with `validate` (REST), and with `get_semantic_model`, `validate_model` and `patch_semantic_model` (MCP and the assistant). The model page shows them at the top and after Check and Save.

- **`duplicate_join_key`:** for every `many_to_one` and `one_to_one` join a query can use, two-join paths included (the path rule of the compiler, restricted datasets excluded), the key columns of the joined dataset's current snapshot are grouped and the values on more than one row are counted, with up to five of them and their row counts. Rows with an empty key column are left out, as no join matches them. The key is compared as stored: two values that differ only after a type cast in the join are not found.
- **When it is checked:** whenever the model is checked, saved or viewed. Nothing is stored and the refresh job is unchanged: the result goes through the query cache, whose key holds the snapshot, so the first look after a refresh checks the new data. A check that fails (the server is busy, a timeout, unreadable data) is its own warning, `join_key_not_checked`, and never fails the request or the save.
- **Who sees the examples:** not someone who may not use the joined dataset (restricted), nor someone whom its row-level security applies to. They still see the key and the number of repeated values. The check itself reads every row, because the double counting is a fact about the whole dataset.
- **`joined_rules_not_applied`:** a model with no rules of its own that joins to a dataset with rules, through any relationship, directly or two joins away. It is about the model alone, and is not shown once the model has any rule: whether that rule hides the right rows is for **Run as** to check.

**Not done:** dashboards, the models list and the model file import show no warnings, and `describe_dataset` does not return them.

## ADR-029: The user guide inside the app
- **Status:** accepted, after M8 (the guide could be read only in the source code)

**Goal.** Read the guide in the running app, at `{BASE_PATH}/docs/guide`, at the root and under a sub-path, offline, and with sign-in only by signed-in people. `docs/guide` stays the only source.

**Decision**
- The Docker build copies `docs/guide` into the image (`/app/guide`); `.dockerignore` lets that one folder of `docs` through. Dev mode and the tests mount it.
- The api renders a page when it is asked for: `GET /api/guide`, `/api/guide/{page}` and `/api/guide/images/{name}`, for anyone signed in (so simply open in local mode). Not under `/api/docs`: that is the API reference, which is served without the Content Security Policy.
- Markdown becomes HTML with markdown-it-py (MIT, with mdurl, MIT): CommonMark plus tables, and HTML written in the Markdown stays text.
- Links are rewritten with the base path as the page is rendered. Chapters and headings keep GitHub's anchor names (heading ids are prefixed `guide-`, so none can take an id the app uses). Screenshots carry their size, so a link to a heading below them lands on it.
- A link that leaves the guide (the deployment guides, the schemas, the project README) is shown as its text followed by the file's path. The app does not ship those files, and no address of a source repository is hard-coded.
- The app page puts that HTML into the document and follows links within the guide with its router. This is safe because the HTML comes only from files in the image, raw HTML is off, the parser refuses `javascript:` links, and the CSP allows no inline script.

**Not chosen**
- Extending `lib/markdown.tsx` (the renderer for text tiles): the guide also needs tables, code blocks, quotes, images and nested lists, which means writing a Markdown parser of our own and changing what text tiles accept.
- Rendering in the browser (react-markdown with remark-gfm): dozens of packages in the bundle, and the api would still have to serve the files behind sign-in.
- Putting the files in the frontend build: static files are served to anyone.
- Shipping the deployment guides too, to link to them: they are for whoever installs Opsis, who has the source.

**Consequences.** A change to the guide reaches the app with the next image build. A backend test renders every page and fails on a broken link, heading anchor or screenshot, so keep links relative, as GitHub reads them.

# v2 (BUILD_BRIEF_V2.md)

ADR-030 to ADR-035 were written in milestone V0, the plan, and accepted at the V0 review (2026-11-26) with the changes marked "Decided at the V0 review". "Brief v2" means `BUILD_BRIEF_V2.md`. The details behind each one are in `docs/V2_DESIGN.md`; the draft schemas are in `spec/drafts/v2`.

## ADR-030: The v2 plan and the choices every milestone shares
- **Status:** accepted, V0 review
- **Order:** V1 to V7 as in the brief. V2's compiler (relationships) is on the critical path: V4's slicers across tables and V7's export both build on it.
- **Draft schemas** live in `spec/drafts/v2` until the milestone that builds each one moves it into `spec/` with its code and migration. The app does not read them (it loads `spec/*.schema.json` without subfolders); `tests/test_spec_drafts.py` keeps them valid and checks the examples.
- **Grants per person and group, one mechanism:** a `capability_grants` table (capability, grantee, allowed) for "may use the workspace key" (V1, off by default) and "may export" (V7, on for editors and admins). A setting on the person wins; otherwise a deny on any of their groups wins over an allow; otherwise the role's default.
- **Settings an admin changes without a restart** go in a `workspace_settings` table, audited: whether people may bring their own keys (V1) and whether interactive export is allowed (V7). Environment flags still switch whole features on or off at start, as in v1.
- **SQL Lab returns** in V3 behind `FEATURE_SQL_LAB` (removed in M8, ADR-026), on by default locally and off on a server as in the v1 brief, for editors and admins (brief v2), under ADR-032's rules.
- **The in-app guide (`docs/guide`) is not edited in v2 runs.** What it will need is listed under "Docs to update" in `PROGRESS.md`. Developer material for the visual SDK goes in `sdk/`.
- **New MCP tools** follow ADR-022: compact results, one example input in each description, flag and permission checks, audited writes. They are listed per milestone in `V2_DESIGN.md`.

## ADR-031: One workspace model, migrated from the models per dataset
- **Status:** accepted, V0 review (built in V2)
- **Decided at the V0 review:** measures from several tables in one visual and measures that name a relationship are in V2; many-to-many stays on the backlog; row-level security through relationships applies to migrated models, but only after a report of which dashboards and which people will see fewer rows has been shown to you and approved (section 1.4 of `V2_DESIGN.md`: the report ships, alone, before the migration).
- **Decision: one workspace model for the whole workspace**, not one per subject area. A table is named after the dataset or transform it reads, so every field reference in dashboards, queries, MCP calls and URLs (`gifts.total_amount`) means what it means today, and dashboards need no model reference. Several models would put a model name in every dashboard and query, and the same dataset would need a different name in each model. Subject areas can come later as display folders or perspectives, which change no reference.
- **Shape** (`spec/drafts/v2/workspace-model.schema.json`): `tables` (each the v1 model of a dataset without its `joins`, plus `source`, `hidden`, `dateTable` and field `hidden`, `format`, `dataCategory`), `relationships` keyed by id, and `layout`. Everything is a map, never a list, so a JSON Patch path means the same in the whole model and in the part someone may see. A dataset with data and no table entry is a table with its generated starter definition, as in v1, until someone edits it.
- **Storage:** one `workspace_model` row and `workspace_model_versions` (the whole document per save, like dashboards: diff, restore, author, note). Table positions in the Model view are stored beside the model, not in its history. Saves carry `baseVersion`; a stale patch is applied anyway when none of its paths changed since, so two people working on different tables do not collide.
- **Who sees what:** reading and patching cover only the tables the person may use; a relationship to a table they may not use is hidden from them; restoring a version restores the part they may see.
- **Relationships, as in Power BI:** from the many side to the one side; one-to-many or one-to-one (`cardinality`); `crossFilter` single (filters flow from the one side to the many side) or both; `securityFilter` (ADR-032); `active`, with inactive ones dashed and used only by a measure that names them (`relationship`, Power BI's USERELATIONSHIP); `joinType` left or inner (v1's join type). The one side's key is checked for repeated values as joins are today (ADR-028).
- **Paths:** a query may group by fields of any table its measures' table reaches through active many-to-one relationships, any number of steps, not only two. The shortest path wins; two shortest paths of the same length are ambiguous, and the error names both and asks the author to make one inactive or use a measure's `relationship`. A path never goes through a restricted table, and after a left join the rest stay left (both v1 rules). Filters (and slicers) reach further: through relationships in their filter direction, compiled as semi-joins (`key IN (SELECT ...)`), which never multiply rows. Measures of several tables in one visual are computed per table and joined on the grouped fields.
- **Many-to-many: backlog.** Filtering across it would be cheap and safe (a semi-join), but grouping across it is neither.
- **Date tables:** a built-in date connector makes a dataset with one row per day and calendar and financial-year columns from `semantic/calendar.py`, refreshed daily. "Mark as date table" sets `dateTable`. A timestamp column relates to its date column on its date in the workspace timezone.
- **YAML:** `models/<table>.yml` per table and `models/workspace-model.yml` for the rest; the YAML editor and the canvas edit the same document. v1 files still import: their `joins` become relationships.
- **Migration (one Alembic migration, metadata only):** edited v1 models become tables; each `many_to_one` or `one_to_one` join becomes an active relationship from its model's dataset; each `one_to_many` join, which v1 never used, is turned round and made inactive; joins declared on both sides are kept once. The rules are written out and tested in `tests/test_spec_drafts.py`. Dashboards keep v1's rule for which items a filter reaches (at most two joins) until V4 migrates them.
- **Checking "every dashboard renders unchanged":** V2 first ships, alone, a command `python -m opsis results-digest` that records a hash of every dashboard item's result (draft and published, default filters) as an admin and as each person with attributes. Run before and after the upgrade, it lists every difference. The only expected ones are rows that row-level security on a joined table now hides (ADR-032), and the upgrade report names those models beforehand. Built as V2's first step: ADR-038.
- **Not chosen:** keeping joins inside each table (a relationship belongs to two tables, and the Model view and two-way filters need them global); per-table rows with their own versions (a change often touches two tables, and restoring "the model as it was on Monday" needs one history).

## ADR-032: Row-level security through relationships and transforms, and SQL written by people
- **Status:** accepted, V0 review (relationships in V2, transforms and SQL Lab in V3)
- **Decided at the V0 review:**
  - The tests for these rules (section 3.5 of `V2_DESIGN.md`) must exist and pass before V2 and V3 can count as done.
  - R4 changes: a replacement rule may be written by anyone allowed to edit the input's rules, **except where an admin set the input's rule or its restriction: then only an admin may.** A rule saved by an admin is admin-set, as restrictions are (ADR-024). Every replacement is audited, and the UI warns clearly when it gives wider access than the input's rule: for each person with attributes and each role, Opsis compares the transform computed from what they may see of the inputs with what the replacement shows them, and names who would see more.
- **The rules.** R1 to R6 are the requirement; `V2_DESIGN.md` section 3 has examples and the tests that must pass.
  - **R1, a table's own rules:** as in v1 (ADR-019, ADR-020): the rules that apply to the person's role are ANDed, a missing attribute denies, a broken rule blocks, admins are exempt unless listed (with the badge), share links are never exempt.
  - **R2, through relationships:** a table keeps only rows related to visible rows of each table that filters it for security. For each active relationship from T (many) to S (one) where S's rows are restricted for this person, T keeps rows whose key is in S's visible keys; rows with an empty or unmatched key are hidden. With `securityFilter: both`, S likewise keeps only rows related to visible rows of T. Inactive relationships carry no security filter, and a measure that uses one still reads T's visible rows only. A loop of active relationships through a table with rules is refused: a rule on the loop, or reachable from it along active relationships (made precise at the V2 step 1 review, ADR-038; explicit path selection for that case is on the backlog). A table read only to apply a security filter is not a use of it: no access check, and none of its rows are returned.
  - **R3, transforms inherit:** a transform's table carries every rule of its inputs, including filters that reach an input through relationships (R2), rewritten onto its own columns, when the rule can still be checked row by row: every column the rule uses reaches the output unchanged (renamed, or as a GROUP BY key), and no output row mixes rows the rule could separate (the input is read only in FROM and JOIN of plain select, project and join steps; GROUP BY, DISTINCT and window partitions include the rule's columns; no LIMIT, OFFSET, QUALIFY, SAMPLE, INTERSECT, EXCEPT or subquery over that input). Inherited rules are worked out at query time from the inputs' current rules, so a change to a source rule reaches every transform at once.
  - **R4, otherwise it denies, until a rule is re-declared:** when an input's rule cannot be carried over, the transform's table shows no rows to the roles that rule applies to. Someone who may edit that input's rules can write a replacement on the transform's table (`replaces`), which is audited (`model.rls_redeclared`, with both rules) and stops counting when the input's rules change (`rulesHash`). Rules written on a transform's table add to the inherited ones; they never loosen them.
  - **R5, builds read everything; reads apply the rules:** a build runs over full data like a Power BI refresh. A step preview and a SQL Lab query read each input through its secured rows, as the person (R1, R2, R3).
  - **R6, restrictions are inherited:** only people who may use every restricted input may use the transform (the intersection, worked out live). Only an admin can lift that on a transform (audited). Sharing, links, publishing and export treat a dashboard that reads a transform as reading its restricted inputs, with their owners (ADR-024).
- **SQL that people write (transforms, SQL Lab, the agent) passes four gates**, each enough on its own:
  1. sqlglot: exactly one SELECT (WITH allowed); every table is an Opsis dataset or transform, `prev` or one of its own WITH names; no table functions; only allow-listed functions.
  2. The names are replaced by CTEs over each input's snapshot files (secured for previews and SQL Lab), and sqlglot writes the SQL that will run.
  3. DuckDB's own parser (`json_serialize_sql`) reads that SQL: one SELECT node, and its function and table names inside the allow-list. This closes any difference between the two parsers.
  4. It runs on a locked connection: `allowed_paths` set to exactly the input files (never `allowed_directories`), `enable_external_access = false`, `lock_configuration = true`, extensions neither installed nor loaded, memory and thread limits set before the lock, and a watchdog timeout. Results stream to Arrow and Python writes the Parquet, so DuckDB never writes a file.
- **Checked in V0 against DuckDB 1.5.6** (in the test image, offline): with that lock, the input files read, and other files, `..` paths, globs, `read_csv`, `read_text`, `https://` URLs, `INSTALL`, `LOAD`, `ATTACH`, `getenv`, unlocking settings and changing the memory limit are all refused. Two findings shaped the gates: with `allowed_directories` (rather than exact paths) `COPY ... TO` could still write into the snapshot folder, and the `query()` table function runs SQL from a string, which only gates 1 and 3 can refuse.
- **Consequence:** R2 changes results: people a joined table's rule applies to see fewer rows than in v1 (the trap ADR-028 warns about, now closed). Question Q1 asks whether that is wanted on migrated models.

## ADR-033: Pages, slicers and Edit interactions
- **Status:** accepted, V0 review (built in V4; phone layout in V6, see ADR-043)
- **Pages: yes, in V4.** They are cheap now: items stay in one flat list and gain a `page`, so JSON Patch paths, the agent's instructions, the data endpoint (one item at a time) and validation per item are unchanged; a position is already per item, so each page has its own grid. A dashboard without `pages` is one page, which is what migrated dashboards are. Tabs sit at the bottom; the page is in the URL.
- **Slicers are items** with `visual: "slicer"`, a `field` binding (several fields, top level first, for a hierarchy; a date hierarchy is one field at several grains) and a `slicer` object: type (list, dropdown, tiles, between, date, hierarchy), date mode (between, relative, before, after), single or multiple, select all, search, clear, default, sort, `scope` (its page, the dashboard, or listed pages) and `syncGroup` (slicers that share one selection, so one slicer can appear on several pages). The filter bar stays for dashboard-wide filters.
- **One slicer filters many visuals:** within its scope, every item whose query the model relates to the slicer's field, through relationships in their filter direction (ADR-031), including items on other tables. The server decides which slicers apply to an item; the browser only sends their values. Slicers narrow each other's options the same way.
- **Edit interactions:** `interactions.matrix` holds, per source item (slicer or cross-filtering visual), the targets that react differently from the default `filter`: `none`, or `highlight` where the target's manifest has the `highlight` capability (two results, the whole and the selected part). Cross-filtering follows the same matrix.
- **URL state:** the `s` parameter gains the slicer selections (by sync group or slicer id) and the page. Older links still open.
- **Migration (specVersion 1 to 2):** when a version is read; stored versions are never rewritten. Only `specVersion` changes, except where the v2 reach of a filter or a cross-filter would differ from v1's: the migration then writes `targets`, or `none` in the matrix, so no result changes.
- **Phone layout (V6):** `phone` on each item (hidden, order, height); without it, tiles stack in reading order at full width.

## ADR-034: Visual packages and their sandbox
- **Status:** accepted, V0 review (built in V5)
- **Package:** an `.opsisviz` zip with `manifest.json` (the manifest format of built-in visuals plus `sdkVersion`, `entry`, `author`, optional `style`, `icon`, `licence`, `sampleData`, `libraries`, and `capabilities` as a list), one self-contained ES module, optional CSS, README, icon and sample data. Flat file names only; at most 5 MB zipped, 15 MB unpacked, 20 files. ECharts 6 and D3 7 are provided inside the frame on request, so packages stay small.
- **Contract** (TypeScript types in `sdk/visuals/` in V5): the module exports `create(host)`, returning `update(data, config, context)` and `destroy()`. `data` is columnar (field metadata plus one array per field, and which fields fill which role); `context` has the theme, size, locale, financial-year settings and current selection; `host` has `select`, `drill`, `tooltip`, `requestResize` and `log`, nothing else.
- **Sandbox:** one iframe per tile, `sandbox="allow-scripts"` without `allow-same-origin`, so it has an opaque origin: no cookies, no storage, no access to the parent, no popups, forms, downloads or top-level navigation. The frame page is built by the server from the stored package and sent with its own policy: `default-src 'none'`, scripts only by hash (plus `blob:` for importing the bundle), inline styles, images and fonts only as `data:` and `blob:`, `connect-src 'none'`, no frames, workers, forms or base URL, `frame-ancestors 'self'` and `sandbox allow-scripts`. Opsis's own policy gains an explicit `frame-src 'self'`, which also stops a frame navigating itself to another site with data in the address.
- **Messages:** only `postMessage`, in a versioned schema checked on both sides, from that tile's own frame (`event.source`), with size and rate limits. A selection may only name values in the data the tile was given.
- **Data:** the page fetches the tile's rows as for any visual (RLS applied) and hands them over; the frame never talks to the server.
- **Failure:** an error, or no "rendered" message within 5 seconds, shows an error tile with Reload; the rest of the dashboard carries on.
- **Install:** admins only (a new `visuals:manage` permission), from the playground, where a package is previewed before install. Checks: zip rules, the package schema, one entry file, sizes, the files named exist, an id that is not built in or taken, and a scan for obviously forbidden APIs (warnings: the sandbox is the protection). Versions live side by side (`/data/visual-packages/<id>/<version>`, a `visual_packages` table); items record `visualVersion`; a version in use cannot be removed; installs, upgrades and removals are audited; backups include the packages.
- **Built-in visuals** keep running natively. An SVG icon is served with a sandboxing policy and shown only as an image.
- **Residual risks, accepted with admins as the gate:** a visual can see the rows of its own tile; WebRTC is outside every browser's CSP, so the frame's runtime removes it before the visual loads (best effort); a visual stuck in a loop can freeze the page in browsers that run sandboxed frames on the page's own thread, which the playground preview is there to catch.

## ADR-035: Export: data per tile, aggregated for its controls, and a renderer for PDF and PNG
- **Status:** accepted, V0 review (built in V7, see ADR-044)
- **Decided at the V0 review:** the renderer container, as proposed. The export cap is 25 MB by default and admins can change it (a workspace setting, ADR-030).
- **Decision: each tile's data is pre-aggregated** at the grain of its own fields plus every filter, slicer and cross-filter field that can reach it, and a small engine in the file filters and re-aggregates it. Not DuckDB-WASM with Parquet: its WebAssembly alone is tens of megabytes, base64 makes that a third bigger, it needs `wasm-unsafe-eval` and workers, and it would carry row-level data for every table the dashboard reads. Tile data is usually far smaller, opens at once, and needs no eval.
- **Fidelity:** every control of the dashboard works offline. Sums, counts, minimums, maximums and averages (as sum and count) re-aggregate exactly, and formula measures are worked out from them. Distinct counts are exact while the value lists fit a cap, then approximate (a HyperLogLog sketch, shown with "≈" and a note). Relative dates are resolved when the file is made; the file says so.
- **Size:** before export, Opsis counts each tile's rows as the person and shows the estimated size per tile and in all. Over the cap (`EXPORT_MAX_MB`, default 25) it refuses, names the tiles and what makes them big, and offers to fix a control at its current value for the offline copy.
- **As the person sees it:** every query runs as the exporting person (their RLS and restrictions), exactly as their dashboard requests do, and only fields the dashboard uses are included. Each page and tile has the footer "Exported from Opsis by <name> on <date>. Data as at <refresh time>."
- **The file:** one HTML file: the viewer (the app's visuals and chart code, built as a separate entry), the data as compressed JSON unpacked by the browser's own decompression, imported visuals in `srcdoc` frames with the same sandbox, and a policy that allows no network at all, so nothing in the file can send its data anywhere.
- **PDF and PNG: a separate optional renderer service**, a Compose profile with headless Chromium, which opens the same export file with no network and prints or captures it at desktop or phone width. **Deviation:** the brief suggests the worker container; local mode has no worker, and a separate image keeps Chromium (some hundreds of MB, and a browser to keep patched, the reason in ADR-026 for tables in emails) out of every install that does not want it. It could later put chart pictures in emailed dashboards.
- **Governance:** export is a permission (`dashboards:export`, editors and admins by default, granted or revoked per person or group, ADR-030); a dashboard that uses restricted data, directly or through a transform, is exported only by that data's owner or an admin; every export is audited (who, which dashboard, format, rows, bytes); interactive export can be switched off in the workspace settings. No MCP tool exports: an export leaves every Opsis control, so a person asks for it.

## ADR-036: Bring your own agent: people's own keys, the workspace key by grant, and OpenAI
- **Status:** accepted at the V1 review (2026-11-26), with its answers: the free Test stays the default, and an optional "Send a test message" shows whether a key's account can pay; a choice that is taken away asks the person to choose again; switching personal keys off keeps them, and their owners can still delete them; usage stays in tokens (estimated cost per provider is on the backlog).

**What a person may use** (`opsis/assistant/choices.py`)
- The picker lists, in this order: the person's own keys, unless an admin has switched personal keys off; the workspace's Claude key (`ANTHROPIC_API_KEY`), only for people an admin allows (the `assistant.workspace_key` capability of ADR-030, off by default; in local mode the built-in admin, the only person, always may); and Ollama while it is on.
- The choice (and, for one's own key, a model) is remembered per person (`assistant_choices`), not per dashboard. Without one, a request uses the workspace's default (`ASSISTANT_PROVIDER`) when the person may use it, otherwise the first option.
- **A choice that is gone is never swapped for another.** When a grant is taken away, a key deleted or personal keys switched off, the panel says why and asks the person to choose again (409 `choice_unavailable`). Moving them silently could put them on a key they pay for. Deleting the key you chose clears the choice.
- **A revoke takes effect at once:** the loop checks the option again before every model call, so a running request stops at its next step, with the reason, and the next one is refused.
- With nothing to use, the panel says how to get something (a key on the Account page, with a link, or the workspace key from an admin), and Send is off.
- A conversation records the option that wrote it (`assistant_conversations.option`, filled in for existing ones by migration 0013). A different option or model starts a new conversation, as a different provider did in M7 (ADR-025): each provider's history is in its own format.

**People's keys** (`opsis/services/api_keys.py`, `/api/account/api-keys`)
- `user_api_keys`: provider (`anthropic` or `openai`), a label unique to the person, the key encrypted with `ENCRYPTION_KEY` (the Fernet helper that encrypts connection secrets), its last four characters, a default model, the last test's result and when it was last used. At most 20 a person.
- Keys are for people who build (editors and admins), the ones who use the assistant. Access tokens cannot reach these routes, and someone else's key answers 404, as a missing one does.
- **Never sent back:** responses carry the provider, label, last four characters, default model and test result. The key is decrypted only in the backend: in `choices.resolve` for one of its owner's requests, and for its Test and model list. A provider's message that echoes a key gets the key replaced by its last four characters.
- **Test** asks the provider which models the key may use (its models endpoint). That is free and proves the key is accepted; when it is not, the provider's own message is shown (refused, forbidden, rate limited or out of credit, unreachable). It does not prove the account has credit to spend: that shows at the first request, again in the provider's words. The Account page tests a key as soon as it is added.
- **Send a test message** (V1 review, optional): one short request, which the provider bills (a fraction of a cent), so it shows whether the key's account can pay. "Reply with OK." goes to the key's default model (for an Anthropic key without one, `ANTHROPIC_MODEL`; an OpenAI key needs one, or the request names it: 409 `no_model`), not streamed and without tools: one output token for Claude, 16 for OpenAI (the least its Responses API takes), `store: false`. Any answer counts, even one cut off at that limit (a model that thinks first spends its token on that). Its tokens count as use of the key (`assistant_usage`), and it is audited (`assistant.key_test_message`: provider, label, last four characters, model, whether it worked, tokens). A key whose account has no credit passes Test and fails this, in the provider's words.
- **Models:** the Account page and the picker offer the key's own list (OpenAI's filtered to chat models) and take any typed name. An Anthropic key without a default model uses `ANTHROPIC_MODEL`; for an OpenAI key without one, the picker asks for a model.
- **Deleted with their person:** Opsis deactivates people rather than deleting them, so deactivating someone deletes their keys (the audit row says how many). The foreign key cascades too, should a person's row ever be deleted.
- Audited: `assistant.key_added`, `assistant.key_changed`, `assistant.key_deleted` and `assistant.key_test_message`, with the provider, label and last four characters, never the key.

**Admins** (the Users page's AI assistant tab, `/api/assistant-access`, only with sign-in)
- "May use the workspace key" per person and per group, with ADR-030's rule: the person's own setting wins, then a "no" on any of their groups wins over a "yes", and otherwise no. The table shows each person's result and how many keys of each provider they have, never the keys. Changes are audited (`grant.changed`).
- "Personal API keys" on or off (the workspace setting `assistant.byo_keys`, on by default, audited as `settings.changed`). Off, people's keys stay stored (V1 review) and their owners still see, rename and delete them on the Account page, but they are not offered in the assistant and not sent anywhere, tests and model lists included (409 `byo_keys_off`), and no new ones can be added; switched on again, they are back.

**Providers** (`opsis/assistant/providers.py`)
- A provider is built for each request from the chosen option: the key, the model, and whose key it is (for the messages people read). Nothing holds a decrypted key once the request ends.
- **OpenAI, new:** the official `openai` SDK (3.x, Apache-2.0) and its Responses API, streamed, behind the same tool loop, budgets, undo and stored history as Claude and Ollama. `store: false`, so OpenAI keeps nothing and the whole history goes with each call, as for Claude. A reasoning model's reasoning comes back encrypted (`include: ["reasoning.encrypted_content"]`) and goes back unchanged, so it keeps its train of thought between tool calls; a model that has none is asked again without it. Text marked as commentary (between tool calls) shows as a progress note. Tools are function tools sorted by name with `strict: false`: the loop checks every input against the tool's schema itself, and strict mode would need every MCP schema rewritten (every property required, no open objects). No sampling parameters or reasoning effort are sent, so each model keeps its defaults.
- **Claude on a person's key** can be any model the key may use, so what is sent depends on the model: adaptive thinking and effort for current models, and progress updates and refusal fallbacks (ADR-025) only where the model takes them. The table comes from Anthropic's model documentation (November 2026); a model newer than the table gets everything, and an older one gets plain tool use.
- The SDKs' loggers stay at WARNING whatever `LOG_LEVEL` says: at debug level they log whole requests, people's words included.
- Found while testing: the Anthropic SDK 2.x sends the key as `Authorization: Bearer`, not `x-api-key`, so the fake model tells the two APIs apart by the `anthropic-version` header.

**Usage**
- Every request that called a model adds a row to `assistant_usage` (person, source, provider, model, the key's id and label, tokens in, cached and out) and sets the key's `last_used_at`. The `assistant.request` audit row gains `source`, `keyId` and `keyLabel`, and the log line keeps its counts. Neither ever holds the request's words or a key.
- The Account page shows the person's own use per key (or per workspace option) and provider: requests and tokens, in all and over the last 30 days. A deleted key's use stays, under its name.

**Settings**
- `ASSISTANT_PROVIDER=anthropic` no longer needs `ANTHROPIC_API_KEY` at start: without it there is no workspace key, and people bring their own.
- `OLLAMA_ENABLED` (new) offers the workspace's Ollama; by default it is on when `ASSISTANT_PROVIDER=ollama`, so laptops keep what they had. `OPENAI_BASE_URL` (new) is for the fake model, like `ANTHROPIC_BASE_URL`.
- **Upgrading a server:** with sign-in, nobody may use the workspace key until an admin allows them, as the brief asks, and people see the "add a key" message until then. Local mode changes nothing for its one person.

**Tests**
- `tests/test_byo_agent.py`: an OpenAI build with a person's own key, through the SDK, against a fake that answers as the Responses API does; reasoning sent back unchanged; Claude's options per model; keys added, tested, renamed and deleted but never shown; the workspace key only with a grant, and a revoke that stops a running request at its next step; a lost choice never swapped; keys only for people who build; deactivating deletes keys. **One test searches for both test keys** in every API response and stream, every log line at DEBUG from every logger, and every row of the audit, assistant, job, user, setting and grant tables; it also checks that a marker in the person's message is in no log line and no audit row.
- Browser (`e2e/`): `assistant.spec.ts` builds with the workspace's option, then with an Anthropic key and an OpenAI key added on the Account page, all against the same scripted fake model (`e2e/fake-llm.mjs`, which now speaks Ollama's, Anthropic's and OpenAI's APIs); `assistant-access.spec.ts` (server mode) covers the "add a key" message, two people each building with their own key, and a grant, then a revoke that stops the next request without a reload.
- After the V1 review: `test_a_test_message_shows_whether_the_account_can_pay` (each provider's request exactly, the model it goes to, `no_model`, an account without credit that passes Test but not the test message, the usage and audit rows); the grants test switches personal keys off and checks that nothing reaches a provider while a person can still delete their key; the leak test sends test messages too. In the browser, a test message with an Anthropic key, and a key with no credit (the fake model answers "broke" keys as each provider does) that passes Test, fails the message and is deleted; in server mode, personal keys switched off: the key is kept, its Test buttons gone, and its owner deletes it.

## ADR-037: Test stacks are kept apart from your own
- **Status:** accepted at the V1 review (2026-11-26), which asked for it before V2

The review asked that no test can ever reach the stack a person runs: Compose project `opsis`, port 8080, and their `.env`. Until then the smoke tests ran on that stack (they restarted it with the fake model and the sub-path settings, then brought it back), the backend's tests used its Postgres (their own database, on the same server), and the server-mode stack, though it had its own project, read `.env` through compose.yml's `env_file`. V1 found the cost of that: a test stack that had loaded `.env` sent a browser to port 8080 (PROGRESS, V1).

- **Every test stack is its own** (`scripts/test-stack.mjs`): a Compose project of its own (`opsis-test` for the root and the sub-path, `opsis-test-server`, `opsis-test-backend`, `opsis-test-bench`); an env file written for it from `.env.local.example` or `.env.server.example` with fresh random secrets (`.env.<project>`, deleted with the stack); its own ports, the usual ones plus 10000 (18080, 18088, 18089 and so on), on 127.0.0.1 only; and its own image tag (`opsis/app:opsis-test`), so your image is not rebuilt either. It starts from nothing and is removed afterwards, data and all.
- **`.env` is never read:** `--env-file` names the test file, so Compose interpolates from it alone, and `env_file` in compose.yml is now `${OPSIS_ENV_FILE:-.env}`, which the test file sets to itself. Variables in your shell that the Compose files read, and `COMPOSE_*`, are left out of docker's environment, so they cannot change a test stack either. Profiles come from `--profile` only.
- **The guard, before anything starts.** Refused, with a message that says why and what to set, and exit code 2: the project `opsis` (or `OPSIS_TEST_PROJECT=opsis`), any port 8080, an offset that is not a whole number from 1 to 50000, tests aimed at an address on port 8080, `.env` as the env file. Then `docker compose config`, which only reads the files, shows how Compose would set the stack up, and that is refused too if the project is not the test one, a port is published that is not one of the stack's or not on 127.0.0.1 alone, an app container would not read the test env file (it carries a random token), an image is not the test tag, or `PUBLIC_BASE_URL` is on port 8080. Playwright's own config refuses `OPSIS_URL` on port 8080, for a run by hand.
- `OPSIS_TEST_PROJECT` renames the projects and `OPSIS_TEST_PORT_OFFSET` moves the ports, for a second checkout (a worktree) whose tests must keep off this one's.
- Everything that starts a stack for testing goes through it: `npm run smoke` (`--dry-run` checks and starts nothing, with an env file of its own so that a run in progress keeps its own), `npm run test:backend` and `npm run lint:backend` (`scripts/test-backend.mjs`), and `scripts/benchmark.mjs`, which now starts a stack of its own too (`--keep` leaves it running, `--remove` removes it).
- **The proof** is `scripts/test-stack.test.mjs` (`npm run test:scripts`, part of `npm test`): the guard's rules one by one, Compose views with each kind of problem, and the scripts themselves run with `OPSIS_TEST_PORT_OFFSET=0` or `OPSIS_TEST_PROJECT=opsis`, which must stop with exit code 2 and leave no env file behind, plus a safe dry run of each and one beside a run in progress, whose env files must be left as they were. They run with docker pointed at a daemon that does not exist, and with `--dry-run` where a script has it, so even a broken guard could start nothing.
- The cost: each run starts its own Postgres (the backend's tests their own sample MySQL too), about half a minute more, and nothing of yours is restarted.

## ADR-038: The upgrade check for v2 (results-digest)
- **Status:** accepted at the V2 step 1 review (2026-11-28): every person and every share link are checked, and the loop rule below is agreed. Explicit path selection for such a loop goes to the backlog.

ADR-031 and the V0 review ask for a report of who will see fewer rows before the workspace model migrates, and for a way to check every dashboard's results after it. This is that check. It is V2's first step, and nothing else changes in it.

- **`python -m opsis results-digest`** reads and changes nothing: no table, no snapshot, no audit row, no share link's view count. For every dashboard, draft and published (once when they are the same version), and every item that shows data (text items do not), it runs the item at its default filters as each viewer:
  - an admin with no attributes;
  - every active person, on the versions they can open (a draft only with edit access);
  - every live share link, on its dashboard's published version, never exempt.
  This is wider than `V2_DESIGN.md` section 1.4 ("each person who has attributes"): a rule can also use the role or the email, and links follow their own attributes.
- **Each result is kept as a hash** (sha256 of its column names and its rows in any order, with floats to 12 significant digits, so a sum added up in another order is the same number), its row count and the total of each measure column. No rows are written.
- **R2 simulated:** each item runs again with a scan that applies R2. `compile_query`, `queries.execute` and `dashboards.data_for_spec` take an optional `scan` (`compiler.Scan`); the default, `secured_scan`, is v1's behaviour, so nothing else changes. The relationships are the ones the migration will make from the v1 joins (`semantic.relationships.from_v1_joins`, checked against the planned migration in `tests/test_spec_drafts.py`). For each active relationship from T to S where S's rows are restricted for this viewer (its own rules apply, or R2 restricts it in turn), T keeps the rows with a match among S's visible rows: an `EXISTS` on the key, so empty and unmatched keys are hidden. S is read without an access check, and none of its rows are returned.
- **A precision of ADR-032's loop rule (agreed at the review):** a loop of active relationships is refused when a rule could travel round it, that is a table with rules on the loop or reachable from it along active relationships. ADR-032 says "through a table with rules"; with a rule only beyond the loop, the rows the loop leaves would still depend on themselves. The report lists such loops under "To resolve before the migration", and items that reach one cannot be checked until it is.
- **The report** (Markdown, printed and saved): who will see fewer rows, by dashboard and version, item by item (rows now and after, and the measure totals); for each viewer, each table that loses rows, how many, and whose rules do it; loops to resolve; items that cannot be shown now either; the relationships the migration will make, active or not.
- **Files:** `/data/upgrade/results-digest-<time>.json` (the digest, for `--compare`) and the report beside it (`.md`), or where `--out` says. People's names and email addresses are in both, as on the Users page.
- **`--compare <file>`** runs again, counting relative dates from the day the file was made, and lists every result that changed since, with who saw it and whether the report predicted it (the result now is the one it simulated). Datasets refreshed since are named, as new data changes results too. Run after the migration, the migration counts as checked when every change was predicted.
- **Tests** (`tests/test_results_digest.py`, 16): the relationships match the planned migration's for the demo models and four more cases; loops; the six v1 join patterns on real data (direct, two steps, inner, `one_to_many` declared, a restricted dataset in between, two ways to one dataset); viewers, versions, admins and share links; the command, `--compare` and that nothing in the database changes; the comparison report.

## ADR-039: The workspace model as built in V2
- **Status:** accepted at the V2 review (2026-11-28). V2-Q2: each table's page gets a small read-only "v1 history" link, with no restore. The assistant may propose model changes as a diff that the person reviews and applies with one click (see "MCP and the assistant"). Both are built at the start of V3.

V2 builds ADR-031 (one workspace model) and R2 of ADR-032 (row-level security through relationships). These are the choices made while building it that the design left open, and the places it differs from the plan.

**Saving the model**
- **A save that changes nothing writes nothing:** no version, no audit row, and a stale `baseVersion` is then no conflict (200 with the model as it is).
- **A starter table saved unchanged stays a starter**, generated from its dataset's columns, so it keeps following new columns. It becomes a written table once it differs from its starter. Since 2.0.1 a save does not check starter tables either, because it does not store them: a source with more than 500 columns, or a heading too long for the model, used to refuse every save, whatever was changed. Such a table can be used as it is, and has to fit once somebody changes it. A label made from a heading is put on one line and shortened to 200 characters, the most a label may have.
- **Only new problems stop a save.** Problems the stored model already has are listed ("Problems the model already has") but do not block, so one broken table never stops work on the others. Restoring a version is a save of the part of it the person may use, under the same rule; tables whose datasets are gone stay out, and the version's note says so.
- **Someone who may not use a table** never names it in a save: a change that names it is refused as if the table did not exist, and the relationships they cannot see are kept as they are.
- **The v1 routes and MCP tools for one table** (`/api/models/{dataset}`, `get_semantic_model`, `patch_semantic_model`) are a view of the workspace model: a table's v1 `joins` are its relationships. `patch_semantic_model` applies its operations to the table as it was at `base_version`, then saves that like a stale change: refused with `version_conflict` only when the same part changed since, or when the operations no longer fit.
- **A table's history** on its page is the workspace versions in which that table changed. The v1 per-dataset history (`semantic_model_versions`) is kept in the database, unchanged. Agreed at the V2 review: a small "v1 history" link on the table's page shows it, read-only, with no restore from it.

**Relationships and warnings**
- **Warnings are per relationship:** a repeated key on the one side (`duplicate_key`, or `key_not_checked` when the check could not run), key columns of different types, two paths as short as each other, and a relationship into a restricted table. v1's warning that a joined table's rules do not apply is gone, as R2 applies them. Inactive relationships are key-checked too, as a measure can name them.
- **Uniqueness is counted over every row** (counts only, no values): a relationship's cardinality is the same for everyone. Examples of repeated values are left out for people who may not see all of that table. Value overlap for suggestions is read as the person, through their rules.
- **Dragging a field onto a field** checks the keys first: which side is the one side (swapped when needed), the cardinality, one filter direction, and active unless it would make two paths as short as each other or close a loop a rule could travel round, in which case it is offered inactive with the reason. Nothing is saved until the person confirms.
- **Suggestions** come from names, types and value overlap, each with a confidence and the evidence, and leave out restricted datasets (no path may go through them). Nothing is applied: the person ticks the ones to add.
- **A query that names a field of a restricted dataset** the person may not use gets 403 `dataset_forbidden`. That dataset's rules still filter the tables related to it (R2), read without an access check.

**Date tables**
- **A built-in `date` connector** makes one row per day with calendar and financial-year columns from the workspace calendar, which the app passes in as `_calendar`. It reads nothing outside Opsis and holds no secrets.
- **"Generate a date table" needs `datasets:edit` and `models:edit`.** The app makes the date connection for the person even when they may not create connections (editors), since it holds nothing secret.
- **Its range** runs from the start of the financial year of the earliest date in the model that the person may see (a note says so when rules hid rows from them) to the end of the next financial year. It is refreshed daily at 00:05 in the workspace timezone when scheduled refreshes are on (`FEATURE_SCHEDULED_REFRESH`; otherwise a note says so). Its only measure is `days`. Relationships from date columns are offered, not made.
- **A timestamp relates to a date** on its day in the workspace timezone, in queries and in R2 alike (one shared key expression).

**MCP and the assistant**
- **MCP gains** `get_workspace_model`, `patch_workspace_model`, `validate_workspace_model` and `suggest_relationships`, each permission-checked, with compact results and an example input in its description.
- **The in-app assistant** gains `get_workspace_model` and `suggest_relationships`, not `patch_workspace_model`. It keeps v1's `get_semantic_model` and `patch_semantic_model` for one table, as before, acting with the person's permissions.
- **Agreed at the V2 review:** the assistant may propose model changes (new measures, relationships, table and field properties) as a diff that the person reviews and applies with one click. Nothing changes until they click Apply, and the change is saved as a model version authored by the assistant.

**The Model view**
- **At `/model`** ("Model" in the navigation, for people with `models:edit`). The per-table pages stay at `/models` as "Model tables", for trying queries and importing model files.
- **The canvas** is React Flow, loaded only on this page (a 304 kB chunk), with dagre for "Auto layout". The whole field row is the drag handle; every handle is a source and the connection mode is loose, so a relationship can be dragged either way and the key check finds the one side. "Add a relationship" opens the same form, for keyboard users. Positions and collapsed cards are saved beside the model, not in its history.
- **The YAML tab** is Monaco with YAML highlighting only: Check runs the server's validation, which also knows the data, so no YAML language worker or schema is bundled. Text the page puts in the editor (a saved version, a discard) does not count as an edit.

**results-digest after the upgrade**
- **`--compare` also lists results the report predicted would change and did not** (`missed`), so a rule that should reach a table but does not cannot pass unnoticed.

**Left for later:** choosing a path explicitly through a loop that a rule could travel round (backlog, agreed at the V2 step 1 review); dashboards keep v1's reach for filters until V4; many-to-many stays on the backlog (ADR-031).

## ADR-040: Data prep as built in V3
- **Status:** accepted, V3 review (2026-12-15).

V3 builds the Table view, transforms, SQL Lab and the agent's help with SQL (BUILD_BRIEF_V2 4.1 to 4.4) on the rules R3 to R6 and the four gates of ADR-032, and the two follow-ups agreed at the V2 review. These are the choices made while building it that the design left open, and the places it differs from the plan.

**The Table view**
- **Every page is read on the server:** at most 500 rows a request (the grid asks for 200 at a time as it scrolls), up to 10 sort columns, 50 column filters and a search over every column. A filter is typed in its column's header: plain text means "contains" (ignoring case), then `=`, `!=` and `^` (starts with), comparisons for numbers and dates, `empty` and `not empty`, and true or false. What people type becomes a literal of the column's type, never SQL.
- **A column's profile** gives its type, empty values, distinct values, lowest and highest, a distribution in 12 equal bins for numbers, dates and times, the 10 most common values, and what the last refresh stored as empty (with sample values only for people who may see every row), all over the person's own rows (R1 to R4).
- **Quick actions write steps** (`POST /api/transforms/quick-step`): readable SQL over `prev`, which keeps a note of its action until someone edits the SQL. On a dataset's page a quick action starts a new transform with two steps, the dataset and the action, which nothing saves until the person does.

**Transforms**
- **The definition** (`spec/transform.schema.json`, promoted from the drafts): a name that shares the datasets' namespace and is fixed once created, a label, a description, and either steps (an id, a name, the SQL, and whether it is on) or one query. `build` may set lower limits than `TRANSFORM_TIMEOUT_SECONDS` (600) and `TRANSFORM_MEMORY_LIMIT_MB` (2,048), never higher.
- **A save** passes every step through gate 1, refuses a loop of transforms reading each other (naming the loop), and keeps a version with its author and note. A stale `baseVersion` is refused with 409 `version_conflict`: a transform is one piece of SQL, so unlike the model there is nothing to merge. When every input has data, each step is bound on empty tables with its inputs' columns, so a mistake is reported at once at its step, line and column; such a save is kept but not built ("Saved, but it was not built"). When an input has no data yet, the transform is built once it has.
- **Versions** compare step by step (added, changed with the fields that changed, removed, moved) and restore as a new version.
- **A dataset or transform that a transform reads is not deleted under it** (409 `dataset_in_use`, naming the readers).
- **A transform's table in the model** is a starter table like any dataset's, generated from its columns.

**Builds and chains**
- **A build pins its inputs' current snapshots,** runs the steps that are on as one query on the locked connection with its limits, and records in its snapshot the version built, the snapshots read and how each input's rules carry over (the R3 analysis). A column of a type a snapshot cannot hold is stored as text (HUGEINT as a 38-digit decimal), and no rule is carried on it.
- **Chains:** when a refresh or a build succeeds, the transforms reading that dataset are queued in dependency order with one `chain_id`, which the refresh or build that started it joins. A transform reading two datasets the chain rebuilds is built once, after both: the last of them to finish queues it. After a failure, a transform further down is still built when another of its inputs changed in the same chain. A build that read something older than there is now (a save or a refresh while it ran) is queued again. The Jobs page shows a chain together, in the order it ran.
- **A failed build names its step.** A step DuckDB cannot bind is found on empty tables, so the line and column are exact in that step's own text; one that fails on the data is found by running the steps in turn. An error about the data (a failed cast, a value out of range) can quote a value from a row, so its message is shown only to people who may see every row the build read; others see the step and the kind of error. Someone who may not use the transform sees neither.

**Security (R3 to R6)**
- **R3, which rules carry:** the query is read once per build. Each place an input is read is an occurrence (a self-join reads it twice). A rule carries when, for every occurrence, the columns it uses reach the output unchanged (a plain reference, renamed or not, through joins, CTEs and subqueries in FROM, or as a GROUP BY key) and every step that combines rows (GROUP BY, DISTINCT, a window, UNION) keeps them apart. Beyond ADR-032's list, these also stop a rule carrying: SEMI, ANTI, ASOF and POSITIONAL joins, and ROLLUP, CUBE and GROUPING SETS (their subtotals mix everything). Anything the analysis cannot follow counts as not unchanged, so a rule is never carried on a guess. The rules themselves are read at query time, so a changed source rule reaches every transform at once.
- **R4, replacements:** written on the Model view, in a transform table's "Rules from what it reads", which lists each input rule, whether it carries and why not. "Check who would see what" compares, for each person with attributes and each role, the rows the replacement shows them with what they could work out from their own rows of the inputs (more rows, or totals over hidden rows), and names who would see more before anything is saved. A stale replacement (its input's rules changed) says so, with "Confirm it".
- **R5, previews and SQL Lab:** an input whose rows are limited for the person is first copied into a table of their rows only, then their SQL runs over it, so it never sees a row the rules hide. Inputs not limited for them are read from their files.
- **R6, restrictions:** worked out live from the inputs' lists. An admin may lift it on a transform ("Let everyone who may use this transform use it, whatever its inputs' lists say"), audited and shown on its access panel. Sharing, links and publishing check a dashboard that reads a transform against the restricted datasets the transform reads.
- **Every query now runs on the locked connection** (gate 4), the app's own too: the compiler lists the exact snapshot files instead of a glob, as the design planned.

**SQL Lab**
- **For editors and admins** (`datasets:edit`), behind `FEATURE_SQL_LAB`: on locally and off on a server unless set. The v1 backlog said admins only; the v2 brief says editors and admins, which is what was built.
- **At most `SQL_LAB_MAX_ROWS` rows (1,000) come back.** Each person's history keeps their newest 200 runs (100 listed), which they can forget one at a time or all at once. **Save as transform** saves the query as a transform in one-query mode.

**The agent**
- **One request, no conversation** (`POST /api/assistant/sql`, streamed): the request, the SQL and its error, and the columns of what the person may read go to the model, on the person's own assistant choice and access (ADR-036). It may try drafts with `try_sql` (as the person, 10 rows, at most 4 tries) within 6 model calls and the assistant's token and time budgets, then answers with `propose_sql` (the SQL and what it does, previewed on 50 of the person's rows) or, to explain, in words. Nothing is saved: the person puts the proposal in the editor or discards it. Each request is audited (`assistant.sql_request`) with its usage.
- **MCP gains** `list_transforms`, `get_transform`, `create_transform`, `patch_transform`, `preview_transform_step`, `run_sql` (behind `FEATURE_SQL_LAB`) and `get_lineage`, each permission-checked, with compact results and an example input in its description. A transform someone may not use does not exist for them. **The in-app assistant** reads with `list_transforms`, `get_transform`, `preview_transform_step`, `run_sql` and `get_lineage`, but does not create or change transforms: it changes only the open dashboard (ADR-025).

**Lineage**
- **`/api/lineage`** gives every connection, dataset, transform, model table and dashboard the person may see, and what reads what; `/api/lineage/{name}` gives one dataset's reads, readers and dashboards. The Lineage page draws it with the Model view's canvas (React Flow and dagre), with kinds to show or hide, and a list for screen readers.

**The V2 review's follow-ups**
- **The assistant proposes model changes** (`propose_model_change`, for the in-app assistant only, not MCP clients): JSON Patch on the version it read, checked as a save would be. A proposal that adds a problem or changes nothing is not kept. The conversation shows what it changes, with Apply and Discard; Apply saves it as a model version authored by the assistant, with "Proposed by the assistant:" and its summary as the note. A proposal overtaken by a save cannot be applied, only discarded. Only the person it was proposed to sees it.
- **The v1 history link** on each table's page lists the table's versions from before the workspace model, read only, with no restore (`/api/models/{dataset}/v1-history`).

**Left for later:** the Table view does not edit cells; SQL Lab keeps no named queries apart from its history and Save as transform.

## ADR-041: Pages, slicers and Edit interactions as built in V4
- **Status:** accepted at the V4 review (2027-01-01).

V4 builds section 5 of BUILD_BRIEF_V2 (slicers, Edit interactions, pages) on ADR-033 and `V2_DESIGN.md` section 4. These are the choices the design left open, and the places it differs from the plan. The rules are in `dashboards/interactions.py` and `dashboards/slicers.py`; the browser has the same ones in `lib/interactions.ts` and `lib/slicers.ts`, and only uses them to leave out of a request what cannot change its answer.

**What filters what**
- **A relation is what the query compiler accepts** (`semantic/reach.py`): a slicer filters an item when the item's query could be filtered by the slicer's field, whichever table the item reads. A test compares the two on random models. Two shortest ways to a table count as not related (the compiler refuses to choose), and an item with measures of several tables is filtered when the field reaches any of them (the measures it does not reach stay whole, as in any query). A hierarchy is one condition, so all its levels must relate.
- **A value clicked in a visual filters the other visuals of its own page,** never those of another page, and never what a slicer offers. A selection whose visual is gone (an old link) still filters, and shows as a chip like any other.
- **What a slicer offers is narrowed** by the filter bar (unless its `targets` leave the slicer out) and by the other slicers that reach it, not by a slicer that shares its selection, with the viewer's row-level security. A slicer's own `filters` limit its values for everyone, on dimensions only. At most 500 values are listed; its search finds the rest.
- **Nothing filters a page unseen:** a slicer of another page that filters this one shows its selection as a chip above it.

**Selections**
- **What is kept:** a list of values (`null` is the blank one, a period is its first day), `{min, max}`, `{from, to}` or `{relative}`, a list of paths for a hierarchy; under the slicer's id or its sync group. A key with `null` or nothing selected clears the slicer's default.
- **Select all is `"all"` and filters nothing,** so rows whose value the list does not show (gifts with no donor) stay. Unticking some afterwards keeps `{"except": [...]}`, all but these: listing the rest would make links longer than proxies accept (8 KB in nginx) and would leave out values that the next refresh brings. Blanks are not among the exceptions unless they are unticked too. Every value unticked one by one is nothing selected.
- **A selection that does not fit its slicer filters nothing** (an old link, or a slicer changed since): values of another type, a path that is not in the hierarchy, a range whose ends are crossed. A date slicer only uses what its mode shows, so an end that nobody can see never filters.
- **Periods that touch become one date range,** and paths that differ only in their last value one list. More than 200 separate groups, or 100 exceptions, are refused with 422 `too_many_selections` rather than cut short.
- **A date in a list, dropdown, tiles or hierarchy slicer needs a grain;** a date slicer takes days and has none. The levels of a date hierarchy go from long periods to short ones.
- **Searching a hierarchy looks below a level too,** through its text fields; the answer says whether the server could search (`searched`). Where it could not (periods, numbers), the browser looks through the labels it has.

**One selection on several pages**
- **A sync group** needs the same fields, the same kind of selection (list, dropdown and tiles are one kind; a date slicer also the same mode) and the same default, and its name may not be another slicer's id. Its selection applies to an item once. When its slicers disagree on an item, filtering wins over highlighting. In the editor, "Also show it on" makes the group, a change to one of its slicers changes the others, and what Edit interactions says of one holds for all.

**Edit interactions**
- **Filter, Highlight, None** per pair, kept in `interactions.matrix` only where it is not Filter. **Highlight** is for bar and pie charts (a new `highlight` capability in the manifests): a second query for the selected part, matched to the whole by category in the browser and drawn in full colour over a faded whole, with both numbers in the tooltip and in the table view. On a visual that cannot highlight, the server filters instead.
- **The editor shows, on each tile, what a selection does to it,** including "Not related" (the model relates nothing it shows to the field) and "Not affected" (on a page the slicer does not filter).
- **Warnings, not errors,** for a filter or a slicer that the model relates to nothing, a filter that applies to no visual (the one it was for is gone), and filter targets it does not reach. A saved draft is judged on the whole model, and an unsaved one on the tables its editor may use, so a warning never names a table they may not know of.

**KPI comparisons**
- **The comparison now moves every date range on the KPI's date field together.** v1 moved only the first one it found: with a dashboard filter and a filter of the KPI's own on the same date, it compared with the wrong days. When separate periods are selected (January and March), there is no single period before, and the KPI shows no comparison.
- A relative range longer than the calendar has no beginning, rather than failing. A custom range in the filter bar that is still empty filters nothing, where v1 showed an error.

**Opening older dashboards**
- **Upgraded when read, never rewritten** (ADR-033). Where v2 would reach more items than v1, the upgrade writes v1's answer down as `targets`, or as `none` in the matrix, so numbers stay. Two cases cannot be written down and are reported in the editor: a model changed since, so that v2 reaches less; and a visual with several fields to click, of which only some reached another one.
- **A specVersion 1 spec is still taken** everywhere a spec is (the API, MCP, the JSON tab) and comes back as version 2. The JSON tab applies the spec that the check returns, not what was typed.
- A pie of periods no longer takes clicks, as bars of periods never did: it filtered the others by one day, not by the period.

**Viewer and editor**
- **A choice shows at once** and the URL follows. What is dragged or typed in a range is selected once it rests (350 ms), so a drag is one query. Resetting brings back what the dashboard starts with.
- **Slicers are drawn in the dashboard's colours,** like charts. A slicer whose first field is a date becomes a date slicer. Its size follows its type until someone changes it.
- **Deleting a page** deletes what is on it, and clears what named it (scopes, targets, the matrix). Undo brings it all back. The first added page makes the existing items page 1.
- **Emails** go page by page, at the dashboard's default filters and selections, without the slicers.

**The agent**
- **No new tools:** slicers are items, so `patch_dashboard` and `create_dashboard` make them. `list_visuals` has an entry for them, with its options read from the schema and ready-made examples (a list, a date slicer, a hierarchy of periods). The guide covers slicers, Edit interactions and pages. `get_dashboard` gives each item's page and the visuals a slicer cannot reach, and it, `validate_spec` and every save pass on the warnings.
- **The assistant** is told the pages, which one is on the person's screen, and that new items go there.

**Security**
- **A dashboard reads what it filters by.** Until now an unsaved dashboard could filter by a field of a restricted dataset its editor may not use, and the totals gave values away. Now every table that a spec names is checked, in filters and slicers too. What a slicer offers goes through the same checks as an item's data, on share links as well.

**The schema, against the draft of V0:** a selection may hold `null`, `sort` is only `asc` or `desc`, a list may be of periods, and defaults may be `{"except": [...]}`. `phone` and `visualVersion` are left out until V6 and V5 build them; their shapes are kept in `spec/drafts/v2/README.md`.

**Left for later:** the server does not search the labels of periods; Edit interactions has one answer for a pair of visuals, not one for each field that can be clicked.

## ADR-042: Imported visuals as built in V5
- **Status:** accepted at the V5 review (2027-01-01).

V5 builds section 6 of BUILD_BRIEF_V2 on ADR-034 and `V2_DESIGN.md` section 5. These are the choices the design left open, and the places it differs from the plan. The check of a package and its frame are in `opsis/visuals/`, installing and versions in `services/visuals.py`, the page's side of the sandbox in `frontend/src/visuals/sandbox/`, and the kit for authors in `sdk/visuals/`.

**The sandbox**
- **Measured, not assumed.** About 55 ways out (requests, images, styles, scripts, sockets, beacons, workers, storage, cookies, the page around it, popups, forms, leaving, frames inside the frame) were each tried in a frame of its own in Chromium 159, Firefox 159 and WebKit 27.2 (Playwright's builds, on Windows). All fail in all three. Importing a module from a `blob:` address works in all three, so the fallback in the design is not needed. A package that makes 35 of the attempts is a browser test in the three of them, beside an ordinary page where the same code gets through, and a second package shows that what a visual may use still works (`e2e/tests/visual-sandbox.spec.ts`).
- **What a content policy does not cover** is WebRTC, and everything that makes a browser connect to a server, or look up its name, before it asks that server for anything: hints such as `<link rel="preconnect">`, and in Firefox any link that the mouse is over. Nothing is sent, but the name of the host can itself carry data. So there are more layers:
  - `Connection-Allowlist: ()` refuses every connection in Chrome and Edge (from version 152).
  - For the other browsers `frame.js`, which runs before the visual's code, takes these things away: WebRTC, and the elements for hints, links, frames and formulas (in Firefox every part of a formula can be a link). Of `navigator` only facts about the browser stay: Firefox fetches the picture that a page gives for its sound (`mediaSession`) outside the page's policy.
  - Elements that are new in a browser are refused as well: those it has a class of its own for, and that are not among the elements of HTML as it is today. The policy may not cover what they load. In WebKit's source it does not for `<model>` (`CachedResourceLoader.cpp`, as of 2027-01-01), so in a Safari that has this element a visual could have sent data out in an address. That was read and not tried, because the test browser does not have the element.
  - Elements can be made from text in five ways only, and `frame.js` is in all of them. In HTML the tags above become text. In XML, where a prefix or an entity can hide a name, each element is looked at once it is there. The other ways are taken away from every class, so that one that is new in a browser is gone too. Trusted Types are a second guard where there are any, but not for functions that clean the text themselves (`setHTML`), which leave links in.
  - Text that can be edited (`contenteditable`) takes only what is typed. Otherwise the browser puts HTML there by itself when something is dropped or pasted, and a visual says what is dragged out of it: in Firefox, dragging inside a visual was enough to get a link in.
  - Images only as `data:`, as the brief has it, and not as `blob:` too, as the design had it: Firefox connects for a link in an SVG file that is loaded that way.
- **Why a list of what is allowed.** The first version had a list of what is refused, and attacking it found ten ways around it, most of them through XML, and one with a tag written in two halves. Against the version here, 46 attacks on `frame.js` itself and 13 kinds of hint came to nothing in Chromium and Firefox, with the header above taken away in Chromium, and with Trusted Types switched off in Firefox. The browser test has 46 such attacks (`e2e/tests/sandbox-attacks.ts`), so that a change of the script is held against them. A last look found two things that no browser here can be tried with: `<model>`, as above, and that the newest Chromium makes elements from text next to a piece of text as well (`afterHTML`). That connects nowhere in Chromium, but would let a link in once Firefox has it. So both rules now go by what the browser has, and not by where such things were known to be: the functions are looked for in every class, which takes 5 to 12 ms for each visual, and up to 50 in Firefox.
- **A sweep of everything else.** 222 elements, each with every attribute that takes an address and the mouse over it, then the global functions, the constructors and the methods of what these make, called with an address (50,000 to 70,000 calls in each browser; those for plain values, graphics and sound left out): no connection in Chromium (without the header), Firefox or WebKit. On an ordinary page in Firefox 206 of the elements connect.
- **A process for each visual** in Chrome and Edge on a computer (`Document-Isolation-Policy`, from version 137). An endless loop then stops only its own tile, and no visual shares memory with another. It costs about 23 MB and 50 ms for each visual on a page (twelve candlestick charts: 1.4 s until all are drawn, not 0.8 s). The browser ends the runaway process within about ten seconds of Opsis giving up on it.
- **In Firefox and Safari an endless loop freezes the whole page,** because they run the frame on the page's own thread, and nothing in a page can interrupt that. It can be kept from happening at every visit: while a visual draws, its tile keeps a note in the browser with the time the page was last seen running. A note that got old is of a visual that froze its page, and at the next visit that version is not drawn until somebody presses Reload; the rest of the dashboard works (`sandbox/frozen.ts`). An admin can switch the visual off under **Visuals**, where nothing is drawn.
- **A frame that leaves** for another site is stopped by the `frame-src 'self'` of Opsis's own pages. It can still go to an address of Opsis itself, with anything in that address, which reaches no one but Opsis's own logs. WebKit sends the session cookie with that, so a GET route must never change anything. None does, apart from the way back from a Google sign-in, which needs the state of a sign-in that the same browser began.
- **The frame's page is public and kept by browsers for good:** it has code and no data, and its address has a revision (`?v=`) that changes with the package and with Opsis's own script. The page of an upload that is not installed needs `visuals:manage`, and is never kept.
- **Proxies** must pass the headers of `/visual-frames/` on, and a `Content-Security-Policy` of their own stops every imported visual. An `X-Frame-Options: DENY`, which the Caddyfile in `deploy/caddy` adds, does not: all three browsers go by the page's `frame-ancestors` instead (tried). The policy is in the page as well, for a proxy that drops headers.

**The contract between the page and a visual**
- **One port:** the frame says `ready`, and is given one end of a message channel. Everything else goes over that, so nothing else in the browser can speak for either side. `init` carries nothing but the port, and there is no `resize` message: `update` has only the parts that changed (data, options, or single parts of `context`), and the frame's script puts them together, so that a visual always gets all of it. One update is drawn at a time, and of those that come meanwhile only the last.
- **Two additions to the brief's list** ("nothing else"): `host.lib("echarts" | "d3")`, as ADR-034 had it, so that packages stay small and need no build step; and `context.canSelect`, so that marks do not look as if they could be clicked where the dashboard has that off. `data.highlight` has the selected part of each measure, for a visual with the `highlight` capability of ADR-041.
- **A selection** may name only values that the visual was given, and never a date grouped by period, as for built-in charts.
- **Limits:** 30 seconds to load, 5 to start, 5 for each drawing, 1,000 messages a second, 50 log lines a second, a height of 5,000 pixels. Time in which the tile or the page cannot be seen does not count, because browsers draw nothing then. Past a limit, or after an error before anything is drawn, the tile says what happened, with Reload. A later error in an event handler goes to the log only.
- **A frame that loads again** (moving a tile in the page does that, and so can the visual) starts afresh, three times at most.

**The package**
- **Kept in the metadata database** (`visual_packages`, migration 0016), the file included, at most 5 MB. **This differs from the plan,** which had `/data/visual-packages`. Installing is one transaction with its audit entry, every backup has the packages without more work, and nothing can leave a row without its file.
- **The options are a strict subset of JSON Schema:** a flat list of text, numbers, yes or no, colours, choices and short lists, each with a title and a default. That is what the options panel shows, and it leaves out what could make a check slow or look elsewhere (`pattern`, `$ref`). A role cannot name an axis: only built-in charts have a left and a right one. Its name may have `_` in it, in the `bindings` of a dashboard too, which did not allow that before: an AI names roles the way it names fields.
- **The limits and what the scan looks for are data** (`spec/visual-package.rules.json`), read by Opsis and by `npx opsis-viz`; both are tested on the same 63 cases. Opsis never runs a package's code on the server.
- **Three ways in:** a package, its loose files, or an AI's whole answer pasted as text, of which the browser takes the code blocks, wherever in or beside them a file's name is. All become the same zip, checked in the same way. What is wrong is listed in words that **Copy for the AI** takes along. This is more than the brief asked for, and is what makes "give the prompt to any AI, import what it produces" work with a chat that cannot make files.
- **Sample data may miscount.** An AI that writes it column by column loses count: a small local model did so twice running. Uneven columns are a warning, and the playground takes as many rows as the shortest has.

**Versions**
- **Saving fills in `visualVersion`** when an item has none: the newest version that is switched on. A version that is not installed is a problem; one that is switched off is only a warning, and its tiles say so.
- **In use** means in the current draft or the published version of a dashboard. Older versions of dashboards do not count: restoring one whose visual has been removed shows a tile that names what is missing.
- **Each version is switched off or on by itself.** Nothing is ever replaced: a changed package needs a higher version. Uploads that nobody installs go after 7 days.
- **Audited:** `visual.installed`, `visual.upgraded` (with the version before), `visual.enabled`, `visual.disabled` and `visual.removed`, with the package's SHA-256.

**The editor and the dashboard**
- A click on an imported visual in the editor first selects its tile, as for any other, and only then reaches the visual. While tiles are moved or resized, frames let the pointer through.
- A tile without rows says so itself and does not ask the visual to draw.
- **Found on the way:** choosing a tile whose options were not all set counted as an unsaved change, for built-in visuals too. It no longer does.

**The agent**
- **No new tools.** `list_visuals` has the installed visuals with their roles, options and a ready-made item for a dataset, and both the guide and the assistant know of them. What a package says of itself is somebody else's text, so it comes with a note that it describes the visual and is not an instruction.

**The kit** (`sdk/visuals/`): the specification, the TypeScript types, a template, the command (`validate` and `pack`, in plain Node, nothing to install), `AUTHORING_PROMPT.md` and the candlestick chart. The prompt has the template's files in it, and a test keeps the two the same. The candlestick chart takes daily rows and puts days together itself where there is no room, because a model's measures have no "first" and "last" value of a week.

**Risks that stay,** with admins as the gate: a visual sees the rows of its own tile; the freeze in Firefox and Safari above, once in each browser; and in a Chrome or Edge from before version 152, a visual that sends its own frame to another server is stopped before anything is asked for, but the browser has connected by then, so that the host's name can carry data. Real Safari on a Mac or an iPhone has not been tried: WebKit here is Playwright's build for Windows, which does not act on hints.

## ADR-043: Opsis on a phone, as built in V6
- **Status:** accepted at the V6 review (2027-01-02).

V6 builds section 7 of BUILD_BRIEF_V2 on the phone layout of ADR-033 and `V2_DESIGN.md` section 4.4. These are the choices those left open, and the places it differs from them.

**What counts as a phone**
- A screen narrower than 768 px, or a touched one less than 500 px high: a phone on its side. Tablets keep the grid and the editor. Below 1,024 px the menu is behind a button in a compact header. On every touched screen, what can be pressed is at least 38 px high, and mostly 44. With a mouse nothing has changed size. The queries are in two places, for the code (`lib/screen.ts`) and for the styles (`index.css`).

**A page of a dashboard**
- **One column, drawn by a component of its own** (`PhonePage.tsx`), not by the grid with one column. Viewers, share links and the editor's preview all use it, and the export of V7 can.
- **Filters and slicers are one row of buttons at the top, which stays in sight.** Each says what is selected, and opens its choices in a sheet from below. The design had them open as sheets too, but did not say from where. As tiles in the column they would be out of sight by the time the numbers they change are in sight. So on a phone a slicer has an order, and can be hidden, but has no height. What it offers loads when it is opened.
- **Nothing filters in silence.** A selection that no button in the row shows (a hidden slicer with a default, a slicer on another page, a tap in a chart) comes first in the row, with a cross to remove it where that is possible.
- **Heights.** A number or a text is as high as what is in it. Everything else has its height in the grid, but at most 560 px and never more than the screen, so that it can be seen whole. `phone.h` is taken as it is.
- **A hidden item** is not there and does not load. If it is a slicer, it still filters.

**Fingers**
- **The first tap on a chart shows its tooltip, and a second one on the same value selects it.** The tooltip says so ("Tap again to filter by it"). A finger cannot point without touching: with one tap for both, nobody could read a value without filtering by it. Sliding along the chart moves the tooltip, and up and down scrolls the page. The chart library takes a finger for a mouse (a tooltip for every scroll that starts on a chart, a click with the first touch), so its touch events are kept from it, and `lib/fingers.ts` tells taps and slides apart. A table selects with the first tap, as it has nothing more to show.
- **A tooltip survives new numbers.** The chart library drops it when a chart is drawn anew. On a slow connection the numbers often arrive just after a tap, so it is brought back at the same place, with what is there now.
- **A tap presses nothing but the chart.** What it selects can move the page: the first selection adds the row of filters where there was none. A browser makes its click of the tap a moment later, and that would press what has come under the finger by then, such as the chart's title, which opens it full screen. So that click is ignored.
- **Full screen** opens from a tile's title, or with two fingers that move apart; on a tablet from the button in the tile's corner. It has what the tile has on a computer, such as the table view and the periods to drill to. Its cross, Escape and Android's Back close it.
- **Imported visuals follow the same rule without knowing of it.** They are written for a mouse, and after a tap a browser tells them that the pointer has gone. The script in their frame (`frame.js`, ADR-042) leaves the pointer where the tap was, and a tap that brings up a tooltip reaches the visual as a press that came to nothing. Tried in Chromium, Firefox and WebKit with visuals that listen to the pointer, to a mouse only, and to the press itself, as the candlestick chart does. Not covered: a visual that handles fingers itself (one drawn with ECharts selects with the first tap), and two fingers inside a frame, which the page cannot hear, so that an imported visual opens from its title only.

**Names in charts** (added after the upgrade, when your own dashboards were looked at on a phone)
- **Every name can be read, however narrow the chart is.** The chart library cuts a name that does not fit beside its slice, or leaves out the name of a bar, and a phone makes every chart narrow. What happens instead goes by the room a chart has and not by the device, so a narrow tile on a computer gets the same.
- **A donut or pie** keeps its names beside the slices as long as all of them fit there whole. Otherwise they are a list with the shares, next to it or below: where the names are whole, and then where the donut is larger. Each row is the label of its slice, only moved, so pointing at it, tapping and selecting do what they do on the slice. The library's own legend was no help: it has no shares, and pressing it hides a slice.
- **The names under bars** (and lines, when their axis is not time) go on one line, on two, at a slant or upright: the first of these that shows them all. They take at most a third of the chart's height, and a name that is longer is cut at its end. Left as it was: a chart with less than 14 pixels for a bar or less than 120 high, and periods, where a few are enough to tell the others.
- The rules are apart from the drawing, in `lib/chartRoom.ts`, and are tested against what the library really draws.
- **The slice that holds the rest** is called "Other", and "All others" where the data has an "Other" of its own: in a list, two rows of one name could not be told apart.

**Loading**
- **What is on the screen, or within half a screen of it, loads first,** and the rest as soon as that is there, without waiting to be scrolled to. This starts anew with every page and selection, on computers too. The design had tiles load only when they come near; the brief also asks for the rest, and scrolling down then finds the numbers there.
- **On a phone a chart is drawn once its tile comes near.** Twenty at once are too much for a small one. The export of V7 has to ask for all of them.
- **The grid is measured before it is drawn,** on every screen. Until now it was drawn 1,280 px wide first, and its tiles then slid into place each time a dashboard was opened.

**Arranging it in the editor**
- **Phone layout** shows the page in a frame as wide as a phone, with its real tiles and numbers. A bar over each tile moves it and its lower edge changes its height. Buttons do the same a step at a time, and hide it. What is hidden is in a list beside the phone, to show again. Undo works as everywhere, and **Back to automatic** forgets all of it.
- It changes nothing but `phone`. The first move gives every item of that page an `order`, so that the phone stays as it was arranged when somebody later changes the grid.
- **Dashboards are not edited on a phone** (a non-goal). The address of an editor says so there, with a link to the dashboard. An editor that is open stays open behind that, so a window made narrow, or a tablet that is turned, loses nothing.

**The rest of Opsis**
- On a phone a dashboard's page has one button, **More**, for what stands beside its title elsewhere: which version this is, View as, emails, sharing and public links. The list of dashboards has a row to tap for each, and no form. Every other page fits the screen; wide tables scroll inside their card.
- **The agent:** no new tools. The schema, the guide, `list_visuals` and the assistant know `phone`, so "hide the table on phones" works.

**Additions nobody asked for,** because they decide how Opsis feels on a phone
- **The app's files are compressed and kept.** Until now a browser got them as they are, and asked for them again at each visit, unless a proxy in front did better: the first visit to a dashboard took 1.8 MB. The build now writes a Brotli and a gzip copy beside each file, and the api serves these as they are (`opsis/frontend.py`): 0.5 MB on the first visit, and 17 kB on the next. Their names change with their content, so a browser may keep them for good. They come without the cookie that guards against requests from other sites, which a cache in between could otherwise give to several people.
- **The demo dashboard has three slicers,** a dropdown, tiles and a range, because "slicers included" is how V6 is judged. A demo that was loaded before stays as it is.

**On the home screen** (the optional part, which was cheap)
- A manifest and four icons, and no service worker: nothing is kept for when there is no network. The api makes the manifest, because it knows the name from `APP_NAME`, and its addresses work under any base path. A page opened through a share link has none, so that its icon opens that dashboard and not the start page, which asks to sign in. Phones offer this for an `https://` address only.

**How it is tested:** `npm run smoke` now also runs on a phone in two browsers (390 x 844, Chromium as on Android and WebKit as on an iPhone) and on a tablet (820 x 1,180), in all three places, with fingers only. It leaves pictures in `e2e/screenshots/`. The names in charts are read from the canvas they are written on (`chart-names.spec.ts`), on a computer too. WebKit's test build for Windows sometimes does not draw its first tabs after a start, whatever is in them, so the tests try its tabs first. In Chromium the fingers slide and pinch as well; in WebKit a test can only tap.

**Limits**
- **No real phone has been used.** These are the browsers' own phone modes, on Windows. In Safari on an iPhone a tap that changes the page may send no click, so taps are read from the pointer; that is from its documentation and not tried.
- Chromium's phone mode draws only a part of a frame that has a process of its own, as imported visuals have in Chrome on a computer. The tests switch that off, which is how Chrome on Android runs them.

## ADR-044: Export, as built in V7
- **Status:** accepted at the V7 review (2027-01-02).

V7 builds ADR-035 and `V2_DESIGN.md` section 6. These are the choices those left open, and the places it differs from them.

**What is in an interactive file**
- **Nothing the dashboard could not show through its own controls.** Each tile has its own data (a cube), at the grain of its own fields, every filter, slicer and cross-filter that reaches it, and nothing else. Two tiles share a cube only when tables, fixed filters and fields are all the same. A tile may also read a cube that is in the file anyway, when it holds all it needs. Cubes are never joined into one with more fields, as that would answer questions no tile asks. Fixed filters and segments are applied on the server, and their text is left out of the file.
- **A value nobody could choose is not named.** A slicer or a visual with filters of its own leaves values out of what it offers. Their rows still count in a tile's total, so they are in the file, as one value without a name.
- **A cube comes from the compiler the dashboard uses** (`semantic/cube.py` extends `semantic/compiler.py`): the same secured rows, paths and semi-joins, run as the person who exports. There is no second way to read a table.
- **Measures** are kept as parts that add up: sums, counts, lowest and highest values; an average as its sum and count; a distinct count as a list of numbers that stand for the values (the values themselves are not in the file). When those lists are long and a sketch is much shorter, a HyperLogLog sketch takes their place (4,096 registers, within about 2%, marked "≈" with a note). It is made with a secret of its own for each export, so nobody can test whether a known person is in it. DuckDB's own hash was up to 11% off on plain numbers, so the sketch uses MD5.
- **Formulas** are kept as a tree of operations from a fixed list, and worked out from the parts with DuckDB's rules for dividing by zero, rounding and blanks. Nothing in a file is ever run as code. DuckDB works with whole numbers and decimals exactly, and a browser does not, so each step says which of the two it is.
- **Filters that go back along a relationship** (`crossFilter: both`) work too. Each row has the list of combinations of values it is related to, and passes when one of them passes. No keys are in the file.
- **Dates** are kept by day, or by month, quarter or year when nothing in the dashboard can ask for less.
- **The server's own answers** for the view it was exported in are in the file as well. So it opens with exactly what was on the screen, and a tile that cannot be worked out again still shows that.

**What a file cannot work out stays as it was, and says so** under the tile, and in the dialog before the export. That is a tile whose formula uses a date or a function of text or dates, casts to anything but DOUBLE, or uses text and numbers as one; and a tile that is limited by a measure that is not a number. A tile with an error has the same message in the file. A filter or slicer that is kept shows its choice, and its other values are not in the file.

**The engine in the file** (`frontend/src/offline/engine`) has no model and no SQL. The server works out which control reaches which tile, in which way, and writes that down. The engine turns selections into the same conditions as the server does, and applies them to the cubes. Only the order of rows can differ, where a visual's own sort leaves it open: DuckDB then gives them in an order that can change from one query to the next, and a file always in the same one. That also holds for two groups with the very same total, as the engine adds amounts exactly, and DuckDB's sums of binary numbers are off by a hair.

**Size**
- **The size shown is measured, not guessed.** The design was one `COUNT(*)` a tile, multiplied by an estimate for each row. How well data compresses differs too much for that to refuse a file by. So Opsis makes the file and says what it takes. A tile with more than two million rows is measured on its first two million, called "more than" that, and always refused.
- **Over the cap** nothing leaves. The dialog lists filters, slicers and tiles by size, with what makes each of them big, and offers two ways out: keep a filter or slicer at its current value, or keep a tile as it is now (it shows what it shows, reacts to nothing and filters nothing).
- The cap is a workspace setting (1 to 200 MB), and `EXPORT_MAX_MB` (25) is what it starts at. From 10 MB the dialog warns that a phone opens such a file slowly and that many mail servers refuse it.
- **Two files are made at once.** Eight more may wait, for up to 30 seconds and without holding a connection to the database, so a queue of exports does not stop the rest of Opsis. Everyone after that is told to try again in a minute.
- **Left out:** "by month for dates that are too big" (section 6.1). Keeping the date filter as it is does the same, and says what it does.

**The file itself**
- One HTML file: the viewer, the data, and a content policy that allows no network, no frames from elsewhere and no forms.
- **Imported visuals** run in `srcdoc` frames with the same sandbox and script as in the app. In the app, the server also tells Chrome and Edge (from version 152) to let such a frame connect to nothing. A file has no server, so there the policy and the frame's own script do it alone. The sandbox tests attack both, in three browsers: no frame could load or send anything, leave its page or move the page around it.
- **It asks nobody who they are.** Whoever has the file can read all that is in it. The dialog says so, and says it again when row-level security does not apply to the person who exports.
- What was selected is where the file starts. Reset goes back to the dashboard's own defaults. Relative dates ("last 30 days") count from the day it was made, and the file says so.
- **Footers:** every tile and page says who exported it, when, and how old the data is: the oldest refresh of the tables that tile reads. Text and slicers say only who and when. On a phone the line is under the tile, and not in it.

**PDF and PNG**
- **A service of its own, `renderer`** (Compose profile `render`, flag `FEATURE_STATIC_EXPORT`), as decided. It has no network at all: the api hands it the file over a Unix socket in a small shared volume, and checks what comes back.
- **It does not trust its browser,** which can have the code of an imported visual in it. The service runs as root with two rights only, to change user and group, and uses them to run each browser as a user that can touch nothing. When a page is done, everything of that user is ended and removed, so nothing of one person's dashboard is there for the next. Whatever a browser says, only its own page fails by it. Chromium's own sandbox needs rights that containers do not have, so it is off: the container is the sandbox, with a read-only disk, no secrets, and limits on memory and processes.
- **Chromium is not pinned** to a version, as risk V-R9 had it. It comes from Debian when the image is built, because Debian keeps only the current one. So building the image again is what brings its security fixes (README).
- It gets a file with the answers only, so a PDF or PNG shows the same numbers as the screen. A PDF has every page of the dashboard, each on one page of its own size. A PNG has the page you are on, with two pixels for each of the screen's. Both can have the phone layout, and both are light, whatever the person's own screen is.
- **Nobody can scroll on paper, or point at anything.** So a table or a text that does not fit is drawn smaller, to half its size at most, and then says what is there ("Rows 1 to 30 of 120"); legends and titles are there in full, and what is selected is written at the top of each page. A table has the rows of its first page.
- **Very long pages:** a PDF page longer than 19,000 pixels is drawn smaller, as readers open no more than 200 inches. A picture can be 16,384 pixels high, so one of a very long page is less sharp, and a PDF is better for it.

**Who may export**
- **`dashboards:export`** is a capability of ADR-030 whose default goes by role: editors and admins may, viewers may not. Admins change it for a person or a group, with the same rule as for the workspace key. It is checked with every request.
- **Restricted data** (directly or through a transform) is exported only by its owner or an admin. The check covers what the dashboard names and every table its queries really read. A restricted table that only a rule of row-level security looks at does not stop an export, as nothing of it is in the file.
- **Only signed-in people:** no access tokens, no share links, no MCP tool, and not while viewing as someone else.
- **Audited** as `dashboard.exported`, before the file leaves: who, dashboard, version, format, rows, bytes, the datasets, whether row-level security was passed over, and what was kept. Opsis keeps no copy of the file.

**Three things outside export changed with it**
- **Exact halves round up everywhere.** An average of exactly 955.565 arrived as 955.5649999 and was $955.56 on the screen; the file had $955.57. What is shown now ignores such a hair, so both say $955.57. The numbers the API gives are unchanged.
- **A value without a neighbour in a line or area chart has a dot.** A line goes from one value to the next, so such a value was not drawn at all, and only the tooltip told of it. On paper there is none. Now it has the dot it used to get when it was pointed at, in the app as well.
- **A phone on its side** did not get V6's rules for phones, as the short form of a Tailwind variant drops what comes after a comma (`frontend/src/index.css`). Now it does, and a test holds it there.

## ADR-045: Opsis extends its own storage; no outside table format
- **Status:** agreed in the planning conversation for v3 (2027-01-02).

**Decision:** tables stay what they are: unchangeable snapshots of plain Parquet files, with Postgres knowing which files make up a table. V3 adds to that storage: raw data, kept versions, merges that replace only some files, places for copies. Other tools read tables over HTTPS, through Opsis.

**Why**
- **Nothing is rewritten, so no result can change.**
- **The locked connection stays.** Every query reads an exact list of files on a connection without extensions (ADR-032, gate 4). A table format inside DuckDB needs an extension and `ATTACH` there.
- **The server's processor has no AVX2.** DuckDB 2.0.0 and 2.0.1 crash on it with "Illegal instruction" (tried, below), and DuckDB has announced no fix ([issue 27691](https://github.com/duckdb/duckdb/issues/27691)). What has to work there has to work with DuckDB 1.5.
- **The readers that were named do not need a format.** Python reads Parquet. Power BI, Excel and Apps Script read CSV or JSON from a web address.

**Not chosen**
- **DuckLake** has snapshots and merges, and can keep its catalog in Postgres. But [version 1.1 goes with DuckDB 2](https://ducklake.select/2026/10/21/ducklake-11/), so the server would stay on 1.0, and the format's fate would hang on DuckDB's version.
- **Apache Iceberg through DuckDB** can only be [written through a REST catalog with object storage](https://duckdb.org/docs/2.0/core_extensions/iceberg/writing_to_iceberg.html): two more services.
- **Apache Iceberg through PyIceberg** needs neither, and can register Parquet files that exist already. That is the door kept open: should a tool need it, tables can be published that way without loading anything again.

**Cost:** Opsis maintains its own merges, clean-up and versions. And [DuckDB 1.5 is supported until March 2027](https://duckdb.org/release_calendar). After that it still works, without fixes, unless version 2 can be built for that processor (L9).

**Tried (L0), on an emulated Ivy Bridge processor** (QEMU, in a container that was thrown away): DuckDB 1.5.6 and pyarrow 26.0.1 as Opsis has them, and the packages for scripts (NumPy 2.6, pandas 3.1, lxml 6.2, pyarrow 27), all work. DuckDB 2.0.1 ends with signal 4, "Illegal instruction", which also shows that the emulation catches it.

## ADR-046: Python scripts run in a container of their own
- **Status:** built in L1, for your review. Only admins write scripts, as agreed on 2027-01-02.

**Decision:** a service `scriptrunner` (Compose profile `scripts`, flag `FEATURE_SCRIPTS`, off by default) runs scripts. Opsis hands it the code, the script's own keys and what it remembers, over a Unix socket in a small volume, as with the renderer (ADR-044). It hands back the log and Parquet files.

**What a script can reach** was tried in L0, with Docker 29 on a laptop:

| From the script's container | A network of its own | With routes blocked and all rights dropped |
|---|---|---|
| A container on another network, port not published (Postgres) | blocked | blocked |
| A container on another network, port published (Opsis) | **reached** | blocked |
| `host.docker.internal`, a port bound to 127.0.0.1 (Opsis on a laptop) | **reached** | blocked |
| The internet | reached | reached |

So a network of its own is not enough, above all on a laptop, where Opsis asks nobody to sign in. The container therefore starts with the right to change routes, sends Docker's own networks, the computer it runs on and link-local addresses nowhere, and gives that right up before it runs anything. A script could not take the routes back ("Operation not permitted"). Before each run Opsis also names its own addresses, and a run only starts when none of them answers.

**As built:**
- **Rights.** The service itself is root with two rights left, to become another user. A script runs as one of two users without any, one for jobs and one for tests, and packages are installed by a third. So a script cannot read the service, its socket, or the files of the other place. Each run starts in an empty folder, and every process of its user is ended after it.
- **Opsis's addresses** are its database, its own containers, its port on the computer as Docker sees it (`host.docker.internal` and the gateways), and `BIND_ADDRESS`. When an ordinary user in the container can reach one of them, the run is refused, and the message says which and what to do. A server has to add its own address to `SCRIPT_BLOCKED_NETWORKS`. The address that people type is not checked: it may be a proxy for more than Opsis or open to everybody, and it asks for a sign-in.
- **Kept as a connection.** A script is a connection of its own kind, so its datasets, restrictions, lineage and refreshes work as for any source. Its code, versions, log and memory are in tables of their own, which only the scripts pages read. The pages and tools for connections do not know it.
- **Two lanes.** A second thread runs scripts, one at a time, beside the other jobs. A backup relied on jobs running one after the other. So a table now waits with its change while a backup is written, and a backup waits for a change under way (a lock in Postgres).
- **Types.** A script's rows arrive in the types that Python gave them, and one type is found for each column that holds all its values. A table that is added to follows the same rule: a column of whole numbers becomes one of fractions when a fraction comes, and a new column is added. So a table is the same whether its rows came at once or bit by bit. A type chosen by hand stays. This was planned for L3 and is here already, because a browser test lost a value without it.
- **Loading.** All tables of a run are built first and change in one transaction. An update by key also removes rows that came twice in the first load. The first load of a table that grows runs the script from the beginning.
- **Keys** are replaced by dots in the log, errors, sample rows and what a script remembers, also in the forms that an address, JSON or Base64 gives them. A script that changes a key before it prints it can still show it: this guards against accidents, not against the admin who wrote the script.
- **What others see:** a failed run says "The script stopped with an error in line 12 (HTTPError)" to editors. The error itself may hold data, so it is for admins.

**What stays possible:** a script can read and change what it finds on your network, as its author can. That is what it is for. In local mode without sign-in, whoever uses the computer is the admin. So the feature is off until you switch it on.

**Not chosen:** running scripts in the worker (they would have the database password, every key and all files); a proxy for outgoing traffic (only web traffic could pass it, and one more service).

## ADR-047: Erasing by destroying a key
- **Status:** proposed, for L6. Sensitive datasets are left out of backups, as agreed on 2027-01-02.

**Decision:** a sensitive dataset is encrypted with a key of its own from its first byte, with Parquet's own encryption. Erasing destroys the key, then the files. Overwriting alone proves nothing on SSDs, on file systems that copy on write, or inside Docker's disk image.

**Tried (L0):**
- **Reading works.** DuckDB 1.5.6 reads an encrypted file on the locked connection when its key is added before the lock. No function shows the key, the query names the key and never holds it, and the file shows neither values nor column names.
- **Files written by PyArrow are not safe to use.** Plain totals were right, but with several pages in a column, or a filter in the query, DuckDB stopped with "Computed AES tag differs from read AES tag".
- **DuckDB can write such files itself only with its `httpfs` extension loaded**, which brings OpenSSL. So L6 would put that extension into the image, load it only on the connection that writes, and never on the one that runs queries. That has to be tried first. Until then this decision is open.

## ADR-048: Other tools read through Opsis, not from its files
- **Status:** built in L4, for your review.

**Decision:** tables are offered over HTTPS, and every request goes through the secured scan of all other queries. Files on disk, or a share of them, would pass by row-level security, restrictions and the audit log.

**What the tools can do** (their documentation, January 2027):
- **Power BI and Excel:** the [Parquet connector](https://learn.microsoft.com/en-us/power-query/connectors/parquet) supports local files and Azure storage only. So they get CSV, a basic sign-in with the token as the password, and a query text that sets the column types.
- **Apps Script** can send a token in a header, and takes [50 MB a call](https://developers.google.com/apps-script/guides/services/quotas). So large tables are paged.
- **`IMPORTDATA` in Google Sheets** takes an address and nothing else. It would need the token in the address, where logs keep it, so it is not offered.

**As built:**
- **Who:** people whose role builds (editors and admins) and who may export (ADR-030). A table with restricted data, directly or through a transform, is read only by its owner or an admin, as with an exported dashboard (ADR-044): whoever gets the rows can pass them on. Row-level security applies as everywhere. Each reading is in the audit log before its first row leaves, with the columns of a filter but not its values, which can be about a person.
- **A token for chosen tables** opens those tables and nothing else: no page, no other address, no MCP. That is the one to put into a report or a spreadsheet, where others may find it. A basic sign-in works only for tables.
- **A file that breaks off never looks whole.** Rows leave while they are read, so an error can come when half of them are gone. The connection then closes without the mark that ends an answer, and every tool reports an error. This did not work at first: the web framework's usual way of adding headers to each answer (`@app.middleware`) ended a broken answer properly. `api/guard.py` takes its place, for all of Opsis. HTTP/1.0 has no such mark, so tables are refused over it, and the message says what to set in nginx.
- **Parts that fit together:** a table that is read in parts (`limit`, `offset`) comes in the same order each time, and `version` refuses a part when a refresh came between.
- **Four tables at a time,** apart from the dashboards' queries. Others wait up to 45 seconds and are then told to come back. A reading ends when nobody takes its rows for a minute, and after an hour at the latest (`TABLE_READ_MAX_MINUTES`).
- **CSV** has quotes around text only, so that an empty text differs from no value. Times that are an instant are in UTC, with a Z. **Parquet** keeps every type, and is packed with Snappy, which every reader knows. **JSON** is a list with one object for each row.
- **The texts** set each column's type, as CSV has none. The one for Google Sheets marks text columns as text before it fills them, so that 0800 keeps its zero and no text becomes a formula.

**Cost:** a million rows of 13 columns take Opsis less than a second and at most 320 MB, of which it holds about 160 MB anyway. Ten million rows take 5 to 6 seconds and no more than 345 MB. Many columns need more: with 100 columns of text, 560 MB for CSV, 670 MB for Parquet and 1.2 GB for JSON.

**Good to know**
- In a CSV file that is opened with a double click, Excel takes a text that starts with `=`, `+`, `-` or `@` for a formula. Opsis does not change data to prevent that. Through the text for Excel on the page, it stays text.
- A table that takes longer to send than three refreshes can break off, because its files are then removed. The tool reports an error and can start again.

**Not chosen**
- **A database address** (the PostgreSQL protocol, or ODBC with a driver of Opsis's own): a second way in, with a sign-in and an SQL door of its own to guard, for tools that can all read a web address.
- **Excel files:** they hold a million rows at most, and what the text for Excel loads can be refreshed there.

## ADR-049: Raw data is what the table is made from
- **Status:** built in L2, for your review.

**Decision:** each load's rows are kept as the source gave them, as Parquet files in a folder of their own beside the table. A CSV or Excel file is kept as the file, and a script's tables as the files that the script handed over. The table is then made from what was kept, never beside it. So making it again later gives the same table, and that holds by construction, not by care.

**As built:**
- **Chains.** A load that replaces the table starts a chain, and loads that add to it belong to that chain. The newest chain is what the table can be made from. A dataset keeps its newest few chains, all, or none: 3 for a table that is replaced each time, 1 for one that grows, none for date tables and every dataset from before version 3.
- **As it came** means: one type per column and load that holds every value unchanged. Where a source sends different kinds in one column, such as dates and numbers, the column is kept as text, because a shared type would bend some of them.
- **Only for the settings it was loaded with.** Raw data of another table, or of other columns, is not used after an edit. The source is asked again.
- **A change of column types** uses raw data when there is some. Without it every row is loaded again, as before.
- **A load and an edit at the same time:** a load remembers the settings that it began with. When they are not the same any more at its end, its result is thrown away and the job says so. What an edit asked for stays noted until a load has done it, also when that load fails the first time.
- **Backups** hold the newest chain of each dataset. Older ones are left out, and after a restore Opsis forgets them. While a backup is written, its files have second names (hard links), so that somebody who deletes a dataset meanwhile does not spoil it.

**In SQL** (transforms, SQL Lab, AI agents), `raw.gifts` is the newest chain of `gifts`: of a table that grows, every version of a row that was loaded.
- `raw` is the only schema that a query may name, and only for datasets that the person may use. The four gates of ADR-032 see to that as before. The query itself still reads an exact list of files.
- **Row-level security** is written for the table, whose values may differ from the raw ones. So somebody whom a rule limits on `gifts` cannot read `raw.gifts`. In a transform, `raw.gifts` counts as `gifts`: the rules carry over by columns that have the same type in both. Where none has, people with limits see no rows.
- **Not possible:** SQL over the raw data of a CSV or Excel file, as that is the file.

**Editing** keeps the dataset's name, because dashboards, the model and SQL know it by that. Before it is saved, Opsis lists the columns that go and what uses them. Somebody who may not see one of those dashboards learns only that there is one more.

**Cost:** disk space, about as much as the table for each load kept, and a little time. 1.5 million rows from PostgreSQL took 4.9 seconds instead of 4.3, and 56 MB of raw data beside a table of 48 MB. Making the table again took 1 second.

**Not chosen**
- **Switching it on for existing datasets by itself:** the disk of your server fills without anybody having asked.
- **One folder of raw files that Opsis reads at every query:** dashboards would pay for the cleaning each time.

## ADR-050: A table that grows shares its files with the one before
- **Status:** built in L3, for your review.

**Decision:** a snapshot is still a folder of Parquet files that never change (ADR-045). The next snapshot of a table that grows has second names (hard links) for every file of the one before, except those that hold a row which changed or is gone. Only these are written again, with the new rows in files of their own. Readers and backups see no difference.

**As built:**
- **Merging:** the new rows' keys are looked up in the key columns of the table, which says which files to write again. Rows that came again unchanged are left out (up to 10,000 of them are compared), because a source that is asked for "changed since" often sends the last rows twice. Two empty values in a key count as the same.
- **One row per key, always.** Also after the first full load, where a source with a wrong key could bring two before.
- **Small files:** once more than 16 files are less than half full, they are put together. A file holds up to 1 million rows.
- **Columns:** a table has the columns that hold all its rows. New ones are added at the end, ones that are gone stay, and a type becomes wider when it has to: whole number, then fraction, then text. So rows that come bit by bit are stored as if they had come at once. A wider type stays until the next full load. An append that failed before, because the source had a new column, now works. When a type changes, the whole table is written once.
- **What changed** is kept with the snapshot, and the dataset page names what uses a column that is gone.
- **Deleted rows** go only if the dataset says so, and only in a merge. After the new rows are read, Opsis reads the key of every row in the source and removes the rows that are not there. Salesforce lists what it deleted in the last 15 days, so there only that list is read, from 10 minutes before the last time on, as clocks differ. When the list does not reach back far enough, the keys are compared.
- **Raw data** keeps the keys of the rows that went, in their place among the loads. So a table that is made again has the same rows. If the key is given another type, those keys say nothing any more, and the table is loaded from its source instead.
- **Several files, one table:** each change reads all files again. They are small next to what a database holds, and the types of the columns depend on all of them. The rule is the same as for columns: matched by name, without regard to letter case or outer spaces, and a column that ends as text is read as it is written in every file, so that 1.50 stays 1.50. CSV files and workbooks cannot be one table.
- **4 threads** for a merge. With 32, as many as your server has, it was no faster and needed twice the memory. That was tried on the development computer, not on your server.

**Cost:** 200,000 changed rows, spread over all of a table of 10 million, took 10 to 13 seconds and 1.2 GB of memory. Comparing all 10 million keys took 14 to 18 seconds and 1.3 GB, without the time that the source needs to send them. In a table of 100 text columns, writing 1 million rows again took 17 seconds and 1.7 GB.

**Good to know**
- If a source table is emptied for a moment, for example while it is filled again, a refresh with this option empties the table in Opsis too, as a full refresh always did.
- A change that does not move the cursor is not noticed, as before.
- The raw data of a growing table is one folder for each refresh that brought something, until the next full load.

**Not chosen**
- **Comparing keys by default:** for a large table it reads far more than the new rows, and some people want to keep what the source throws away.
- **Marking rows as deleted** instead of removing them: every dashboard would have to know about the mark. History (L5) will show what was there before.
- **One set of files per uploaded file:** quicker for hundreds of large files, but a type that widens in one would still mean writing all of them.

## ADR-051: History is the snapshots that stay
- **Status:** built in L5, for your review.

**Decision:** every load already makes a new snapshot and leaves the one before as it was (ADR-045), and a growing table shares its unchanged files between them (ADR-050). History only says which of them stay, for each dataset. There is no second store, and no other format.

**As built:**
- **How long what stays:** every version for some days, the last one of each day for some days, and the last one of each month for some months. History is off unless somebody switches it on, and then starts with no more than one a day for 30 days and one a month for 24 months. Days and months are those of the workspace's time zone. The newest few always stay (`SNAPSHOT_RETENTION`), and so does a version that has a name.
- **Deleting** happens after each load, and at once when the choice changes, after Opsis says how many versions go.
- **Today's rules hold for old versions:** restrictions, row-level security and relationships. Where a version does not have a column that a rule needs, or has it with another type, those whom the rule limits do not see that version. A transform's version inherits by the way in which it was built.
- **Comparing:** rows are told apart by the key that the table is loaded by, or by a column of your choice, and the rest of each row by one number that stands for it. The same number in a wider type is the same value. Without a key, a row that changed counts as one that is gone and one that is new. A key whose values repeat is refused. Files that both versions share are left out, unless the key is one of your choice.
- **Bringing one back** makes a new snapshot with second names for its files, so it is quick and deletes nothing. A table that grows is then loaded afresh the next time, because what changed since that version would be missing. Until then it is not made again from its raw data, as it does not come from that.
- **In SQL** `history.gifts` has the last version of each day, with the day in `version_date`. A column that a version does not have is empty in its rows. What a transform makes of it inherits the dataset's rules, by columns that every version has with today's type. Otherwise those whom the rules limit see nothing of it. They cannot read `history.gifts` itself either, as with raw data (ADR-049), but they have their own rows of each version on the page.
- **Backups** hold the versions of datasets with history and those with a name. A file that versions share is in the backup once.

**Cost:** comparing two versions of 10 million rows and 8 columns took 3.5 seconds by a number and 8 seconds by a text, within the memory limit for queries (1 GB). On the disk, a version of a table that is replaced each time takes as much as the table. With the suggested choice that is up to 56 times its size after two years, so for a very large table keep fewer, or let it grow instead.

**Good to know**
- A version says what Opsis had loaded by then, not when something changed in the source. Of a day without a load there is no version: the one before is what Opsis showed.
- A transform that reads `history.gifts` reads all of its versions again with each build.

**Not chosen**
- **One table in which each row says from when to when it held.** It is smaller when little changes, but it needs a key, and every old version would have to be put together from it first.
- **Bringing back a transform's table:** the next build would replace it. Its definition has versions of its own, which can be brought back.
- **The rules of that day for old versions:** somebody who may no longer see a region would still see it in them.

## ADR-052: A row counts once for each of its values
- **Status:** built in L8, for your review.

**Decision:** a relationship can be many-to-many (`cardinality: many_to_many`). Grouped by a field of the other side, a row counts once for each different value it is related to. Without that grouping each row counts once, so the grand total is right, and the values can add up to more than it. The visual then says so.

**As built:**
- **What a value shows is what a filter on that value shows.** This one rule settles the rest: a row that is related to the same value twice counts once for it, and a click on a bar gives the bar's number everywhere else.
- **Direction:** filters go from `to` to `from`, as in every relationship, so `from` can be grouped by the fields of `to`. With `crossFilter: both` it is also the other way round.
- **Back along a relationship that filters both ways** a table can now be grouped too, as in Power BI. So a table in between (people, memberships, programs) needs no many-to-many relationship: give the one between memberships and people `crossFilter: both`, and people can be grouped by program. Before, Opsis refused that question.
- **Nothing that worked before changes.** A table that is reached many-to-one is always read that way, however long the path. Only a table that is not reached so is read in the new way, along the path that its filters take, and never through a restricted table.
- **Rows without a match** in a many-to-many relationship stay, with empty fields, or are left out, as `joinType` says. A filter for empty values finds the same rows. Back along a relationship that filters both ways, only rows with a match are found, as for its filters.
- **How:** the tables behind the first step that can find several rows are read together, as each key with each of its different values once, and joined to the base table. Filters on those tables go in there. Everything else is as before.
- **Row-level security** needed no change: rules travel as `EXISTS`, which never multiplies rows.
- **The note** (`overlap` in the answer) is there only when a row on the screen does count for several values, and only for sums, counts and distinct counts. A filter to one value makes it go away.
- **Suggestions and checks** say many-to-many where neither key is unique, and what that means for the numbers. There is no warning about repeated keys then, as they are meant to repeat.

**Cost:** on 10 million gifts, by a tag from a short list took 0.2 seconds, and by program through 3 million memberships 0.7 seconds, within the memory limit for queries (1 GB). Grouping by a field of the table itself took under 0.1.

**Good to know**
- **Exported interactive files** cannot work this out. A tile that is grouped, or can be filtered, through a many-to-many relationship always shows what it shows now, and says so. Filters and slicers that are kept as they are do not count, so keeping them makes the other tiles work.
- The older per-table model page leaves many-to-many relationships alone and does not show them.

**Not chosen**
- **Sharing a row out** among its values (half a gift for each of two tags): the total would add up, but no value would be what a filter on it shows, and no count would be a whole number.
- **A hidden table in between,** as Power BI makes for two lists that repeat: it would be one more thing to explain, and gives the same numbers.
