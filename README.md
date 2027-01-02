# Opsis

A self-hosted, AI-native business intelligence platform. Open source, Docker-based, and built so that a person and an AI agent edit the same dashboards.

**Status:** version 1 is feature-complete and in its final install checks. You can connect to CSV or Excel files, PostgreSQL, MySQL, Google Sheets and Salesforce, pull tables into local storage on demand or on a schedule, define one model of your datasets (tables, measures, relationships, and row-level security that follows them), build dashboards of one or more pages with slicers in a drag-and-drop editor, read them on a phone, import visuals that you or an AI have written, let an AI agent build dashboards too through the built-in MCP server or the assistant in the editor, and, on a server, sign in (local accounts and Google), share dashboards, publish read-only share links, have dashboards emailed, and take nightly backups. See [PROGRESS.md](PROGRESS.md).

**How to use it:** the [user guide](docs/guide/README.md) walks through connections, datasets, joins, semantic models, dashboards, sharing, AI agents and running an install, with screenshots. A running Opsis shows it too: **Help** in the menu, at `<your address>/docs/guide` (for example http://localhost:8080/docs/guide). It works offline, and with sign-in on only signed-in people can read it.

## Quick start

You need Docker (Docker Desktop on Windows, Docker Engine on Linux) and Git.

### Laptop

```
copy .env.local.example .env
docker compose up -d
```

(On macOS or Linux use `cp` in place of `copy`.) Open http://localhost:8080. There is no sign-in in local mode: you are the built-in admin, and the app only listens on your own machine. The first start takes a minute or two while the image builds. The Windows set-up (Docker Desktop memory, Ollama, Claude Desktop) is in [deploy/windows/README.md](deploy/windows/README.md).

### Demo data

To have something to look at straight away, open **Settings** and choose **Load demo data**, or run:

```
docker compose exec api python -m opsis seed-demo
```

It makes three datasets of made-up giving data (`demo_gifts`, `demo_donors`, `demo_regions`, related to each other in the model), and a published dashboard with slicers, **Giving overview (demo)**. To remove it, delete the dashboard and the three datasets.

### Your own data

Open **Connections**, **New connection**, and choose the type:

- **CSV or Excel file:** upload it in the form. Each sheet of a workbook is a table. More files for the same table, such as one for each month, are added later on the dataset's page.
- **PostgreSQL or MySQL:** host, port, database, and a user that can read the tables. From inside Docker, a database on your own machine is at `host.docker.internal`.
- **Google Sheets:** see below.
- **Salesforce:** see below.

Press **Test**, then **Save**. Then **Datasets**, **New dataset**: choose the connection and a table, then **Create and refresh**. The dataset page shows a preview, the refresh history and the snapshots kept; **Refresh now** makes a new snapshot. Saved passwords and keys are encrypted with `ENCRYPTION_KEY` and never shown again.

**Old and untidy data.** A value that cannot be stored in its column's type, such as a MySQL zero date (`0000-00-00`, `2020-05-00`) or text in a number column, never fails a refresh. It is stored as empty (NULL), and **Data quality** on the dataset page shows, per column, how many, why, and a few of the raw values; so do the refresh job and MCP's `describe_dataset`. Each connection's **Invalid dates** setting chooses what happens to dates that cannot exist: store them as NULL (the default), read the connection's date columns as text exactly as stored, or stop the refresh. **Column types** on the dataset page sets a column to text, a whole or decimal number, a date (with a format such as `%d/%m/%Y` if it is not written `2026-12-31`), a date and time, or true or false. Opsis suggests a type for text columns that consistently hold dates, numbers or true/false values, but never applies one by itself. Your choices are kept when the source's columns change.

**Raw data.** Each load is also kept as the source gave it, before Opsis gives the columns their types. So after a change of **Column types** the table is made again without asking the source, and a value that was stored as empty comes back. **Raw data** on the dataset page says how much is kept: the 3 newest loads of a table that is replaced each time, every load since the last full one of a table that grows, more, or none. Each load kept takes about as much disk space as the table. SQL can read these rows too, as `raw.gifts` for the dataset `gifts`. Datasets from before version 3 keep none until you choose it on their page, or **Keep it for all** on the Datasets page; it then starts with the next full load.

**History.** Each load makes a new version of the table and leaves the one before as it was. **History** on the dataset page (and on a transform's) says for how long those versions stay: every one, the last one of each day, and the last one of each month. It is off until you switch it on, and then starts with one a day for 30 days and one a month for 24 months. The newest few always stay (`SNAPSHOT_RETENTION`), and a version that you keep under a name stays until you let it go. You can look at a version, compare two (which rows are new, gone or changed, and which columns), and bring one back: that makes a new version and deletes nothing, and the next refresh replaces it with what the source has then. SQL reads the versions as `history.gifts`, with the day of each in `version_date`. Today's row-level security holds for earlier versions too. A version of a table that is replaced each time takes as much disk space as the table; of a table that grows, only the files that changed.

**Changing a dataset.** **Edit** on the dataset page changes its display name, table, columns, refresh mode and cursor. Before anything is saved, **See what changes** says whether every row is loaded again, which columns go, and which measures, rules, relationships, transforms and dashboards use them. The name in SQL and dashboards stays. Until the new load is done, the table stays as it is.

**Tables that grow.** With the refresh modes **Append** and **Merge** a refresh reads only what is new or has changed, by a cursor column such as an id or the time of the last change. **Merge** also replaces the older version of a row with the same key, and writes only the files of the table that hold such rows, so a small change to a table of millions of rows takes seconds.

- **Deleted rows:** a source does not mention rows that are gone, so they stay until the next **Full rebuild**. Tick **Remove rows that were deleted in the source** (when you make the dataset, or under **Edit**) and each refresh also compares the keys of all rows, or asks Salesforce what it deleted.
- **Columns:** a new column in the source is added to the table, and empty in older rows. One that is gone stays, and is empty in new rows. Whole numbers become fractions, or text, when new values ask for it. The dataset page lists what changed, and names the measures, dashboards, rules, relationships and transforms that use a column that is gone.
- **Files:** under **Files** on the page of a dataset that came from a CSV or Excel file, add more files or remove some. The table has the rows of all of them. Columns are matched by name, a file with the name of an earlier one takes its place, and a column can say which file each row came from. Workbooks are matched by the names of their sheets, and if the table came from a workbook with one sheet, a one-sheet workbook belongs to it whatever its sheet is called.

A sample MySQL database is there to try connections with: set `COMPOSE_PROFILES=sample` in `.env`, run `docker compose up -d` again, and connect to host `sample-mysql`, database `sample`, user `reader`, password `reader-sample-pw`.

**Google Sheets.** Opsis reads spreadsheets with read-only access. It signs in with your own Google account, through your own OAuth client (the same `credentials.json` a Python script would use), or with a service account.

With your Google account:

1. In the Google Cloud console, pick or create a project, and enable the **Google Sheets API** and the **Google Drive API** (APIs and services, Library). Drive is used only to list your spreadsheets and to show which account is connected.
2. Set up the OAuth consent screen (Google Auth Platform). While its publishing status is **Testing**, add your account as a test user. Google then ends the sign-in's refresh token after 7 days, so you would reconnect every week; setting the app to **In production** stops that.
3. Create an OAuth client ID of type **Desktop app** and download its JSON (`credentials.json`). A **Web application** client works too.
4. In Opsis, a new **Google Sheets** connection: sign in with **My Google account (OAuth)**, load `credentials.json`, and save. Then choose **Connect** on the connection: Google asks you to allow read-only access to your spreadsheets and to the names of your Drive files.
   - On a laptop, with Opsis at `http://localhost:8080`, Google comes straight back to Opsis.
   - On a server, or under a sub-path, Google sends the browser to an address that does not load (it starts with `http://localhost`). Copy the whole address from the address bar and paste it into Opsis. With a Web application client whose authorised redirect URIs include Opsis's own address (for example `https://example.com/opsis/`), Google comes straight back instead.
   - Or use an existing `token.json` instead of consenting again, if it was made with the same OAuth client and may read spreadsheets.
5. Pick a spreadsheet from your list, or paste its URL in the connection's settings. Each tab becomes a table. Column types come from the cells: numbers, true or false, and cells formatted as dates or date-times. Sheets refresh in full.

Opsis keeps only a refresh token, encrypted, which nobody can see. If Google stops accepting it (you removed the app's access, your password changed, or 7 days passed in Testing), the connection shows **Needs reconnecting**, its scheduled refreshes pause, and, with email on, its owner is emailed. **Reconnect** puts it right.

With a service account instead: in the Google Cloud console, under IAM and admin, **Service accounts**, create one with no roles, then **Keys**, **Add key**, **JSON**. Share the spreadsheet with its email address (ending in `iam.gserviceaccount.com`) as a **Viewer**. In Opsis, sign in with **A service account**, and give the key file and the spreadsheet's URL.

**Salesforce.** Opsis reads objects (Account, Opportunity, your custom objects) through the Salesforce API:

1. In Setup, open the **External Client App Manager** and create an External Client App. In its OAuth settings, enable OAuth with the scope **Manage user data via APIs (api)** and any callback URL (it is not used), and enable the **Client Credentials Flow**. In its policies, choose the user it runs as: an integration user with the API Enabled permission who can read the objects you want.
2. Copy the app's **Consumer Key** and **Consumer Secret**.
3. In Opsis, a new **Salesforce** connection: your My Domain URL (Setup, My Domain, for example `https://acme.my.salesforce.com`), sign in with `client_credentials`, the key and the secret. Optionally list the objects to offer, such as `Account, Opportunity, Donation__c`. **Test** shows the org's name and edition. A username, password and security token also work (`password`).
4. For a dataset, choose **Merge** as the refresh mode: each refresh then reads only the records changed since the last one (by `SystemModstamp`) and merges them by `Id`. Records deleted in Salesforce stay until a **Full rebuild** on the dataset page, or go with the next refresh if **Remove rows that were deleted in the source** is ticked.

### The model

All your datasets share one model: a table for each dataset, and relationships between the tables. A dataset gets a generated table on its first refresh. Open **Model** to see the tables as cards on a canvas, and:

- **Relate two tables:** drag a field of one table onto the matching field of another, for example `donor_id` of gifts onto `id` of donors. Opsis checks the keys, says which side is the many side, or that both sides repeat (many-to-many), and shows the settings it guessed; **Add relationship** saves it. **Add a relationship** does the same from a form, and **Suggest relationships** proposes some from names, types and matching values, with the evidence.
- **Group by a field of which a row has several values:** relate gifts to a list of tags many-to-many, or let filters go **both ways** between memberships and people, and group gifts by tag, or people by program. A gift with two tags counts for both, and once in the total. The visual says **Parts overlap** when its numbers add up to more than the total.
- **Edit a table:** **Edit** on its card sets its label, its fields (label, format, hidden) and its measures.
- **Edit the model as YAML:** the **YAML** tab holds the whole model. **Check** reports every problem with its location; **Save model** stores it as a version. **History** shows what each version changed and can restore one.
- **Generate a date table:** one row per day with calendar and financial-year columns, refreshed daily, with relationships from your date columns offered.
- **Read the warnings:** they never stop a save. A relationship whose one side lists a key twice counts the matching rows twice ([user guide](docs/guide/05-joins.md#repeated-keys)).

The **tables** link on the Model page lists the tables, with **Export all** and **Import** for the model as files. Each table's page lets you try a query and, as an admin, test row-level security ("Run as" a viewer, with that user's attributes as JSON).

A model with a relationship and a security rule:

```yaml
modelVersion: 2
tables:
  gifts:
    source: {dataset: gifts}
    dimensions:
      fund_name: {column: fund_name, type: string, label: Fund}
      gift_date: {column: gift_date, type: time}
    measures:
      total_amount: {agg: sum, column: amount, format: currency_aud}
      gift_count: {agg: count}
      avg_gift: {expr: "{total_amount} / NULLIF({gift_count}, 0)", format: currency_aud}
  donors:
    source: {dataset: donors}
    dimensions:
      region: {column: region, type: string}
    rls:
      - filter: "region IN {{ user.attributes.regions }}"
relationships:
  gifts__donors:
    from: {table: gifts, columns: [donor_id]}
    to: {table: donors, columns: [id]}
```

The rule lets viewers and editors see only the donors in their `regions` attribute, and through the relationship only those donors' gifts. A user with no such attribute sees no rows. The full format is in [spec/workspace-model.schema.json](spec/workspace-model.schema.json).

More that a model can say:

- **Conditional measures:** `online_amount: {agg: sum, column: amount, filter: "channel = 'online'"}` counts only matching rows. A segment can be used by name: `filter: "{large} AND region = 'VIC'"`.
- **Timezones:** timestamps that carry an offset in the source are stored as instants and shown in `WORKSPACE_TIMEZONE`. A timestamp without one is taken as workspace-local time; if the source keeps it in another zone, say so on the dimension: `created: {column: created, type: time, timezone: UTC}`.
- **Fields of related tables:** a query on gifts can use fields of any table it reaches along many-to-one relationships, any number of steps (gifts to donors to regions). The shortest path wins, two as short are an error that names both, and a path never goes through a restricted dataset.
- **Inactive relationships:** a second relationship between the same tables (gifts' `referrer_id` to donors) is inactive, drawn dashed. A measure uses it by name: `referred: {agg: count, relationship: gifts__donors_2}`.
- **Filters and security both ways:** `crossFilter: both` lets a filter on gifts reach donors, and `securityFilter: both` lets a rule on gifts limit donors too.
- **Version history:** every save is a version of the whole model, with who and when.
- **The model as files:** on the tables page, **Export all** downloads a zip of `models/<table>.yml` and `models/workspace-model.yml` (the relationships) for version control, and **Import** takes such a zip (or v1 `models/<dataset>.yml` files) back. Every file is checked first and nothing is saved unless all of them are valid.
- **The assistant can propose model changes** (a measure, a relationship, a table's or field's label, description, format or hidden setting): the conversation shows what the change does, with **Apply** and **Discard**. Nothing changes until you apply it, and it is then saved as a version by the assistant. A table's page also has a read-only **v1 history** link: its versions from before the workspace model.

### Preparing data

**The Table view.** A dataset's page shows its rows a page at a time, read on the server. Sort by a column, filter each column (type `vic` for contains, `=VIC`, `!=VIC`, `^V` for starts with, `>100`, `<=2026-06-30`, `empty` or `not empty`) and search every column. Choose a column's name for its profile: its type, empty values, distinct values, lowest and highest, a distribution chart, its most common values and its data quality notes. You only ever see your own rows: row-level security and restrictions apply.

**Transforms** are datasets made in SQL from other datasets and transforms. **New transform** on the Datasets page starts one. A transform is a list of steps, each a SELECT, where `prev` is the step before. Steps can be named, switched off and moved; **Preview** shows a step's first 100 rows and its row count. **One query** writes the whole transform as one SELECT instead.

- **Quick actions** on a column (in the Table view, or in a step's preview) write a step for you as SQL you can edit: rename, change type, hide, remove columns, split, trim spaces, replace values, fill empty values. On a dataset's page, a quick action starts a new transform.
- **Ask the agent** (with the assistant on): say what the step should do, or ask it to fix the error or explain the SQL. It tries its drafts on your own rows, then proposes SQL and says what it does; **Use this SQL** puts it in the step. Nothing is saved until you save.
- **Save and build** keeps every save as a version (**Versions** compares and restores them) and builds the transform as a job. When a source refreshes or a transform is rebuilt, every transform that reads it is rebuilt after it, in order, as one chain on the **Jobs** page. A save that would make transforms read each other in a loop is refused.
- **A failed build** names its step on the transform's page, with the step's SQL and DuckDB's message at its line and column.
- **Security:** a transform's table carries the row-level security rules of what it reads wherever they can still be checked row by row (a column passed through, renamed or grouped by). Where a rule cannot be carried, the people it applies to see no rows of the transform until someone allowed to edit that input's rules writes a replacement on the **Model** page, which warns when it would show anyone more than their own rows of the inputs. A transform that reads restricted datasets may be used only by people who may use all of them. Builds read every row; previews and SQL Lab read only yours. SQL that people write is checked by four gates and runs with no access to files, the network or settings ([ADR-032](docs/DECISIONS.md)).

**SQL Lab** (`FEATURE_SQL_LAB`: on locally, off on a server unless you turn it on; for editors and admins) runs read-only SQL over the datasets and transforms you may use, as you: your rows only, at most `SQL_LAB_MAX_ROWS` rows back. The editor suggests tables and columns, and Ctrl+Enter runs. `FROM raw.gifts` reads what each load of `gifts` brought, as its source gave it (see [Raw data](#your-own-data)): transforms can use it too. `FROM history.gifts` reads the rows as they were at the end of each day that its [history](#your-own-data) keeps. People whom a row-level security rule limits cannot read a table's raw data or its history in SQL, and the raw data of a CSV or Excel file is the file itself, which SQL cannot read. **History** keeps your recent queries, **Ask the agent** writes, fixes or explains SQL, and **Save as transform** turns the query into a transform.

**Lineage** draws what reads what: connections, datasets, transforms, model tables and dashboards. Choose a card to open it.

### Dashboards

Open **Dashboards**, name a new one, and you are in the editor:

- **Add** a visual from the toolbar: table, KPI card, bar, line, area, combo, pie or donut, scatter, or text, or a slicer (see below). Drag a tile to move it and pull its corner to resize it. On a combo chart each measure can use the left or the right value axis (for example amount as bars on the left, number of gifts as a line on the right).
- Click a tile to select it. The **Visual** tab picks its dataset, puts fields into the visual's roles (for example Category, Values, Split by), sets sort and row limit, and shows the visual's own options. Drag a field from the list into a role, or between roles; a role only takes fields that fit it. Each role also has an **Add a field** menu.
- **Filters** adds controls above the dashboard: a dropdown, a multi-select, a date range (including "This financial year") or a text search. **Applies to** limits one to the visuals you choose.
- **Slicers** are filters on the dashboard itself, as tiles: a list, a dropdown, buttons, a number range, a date range (between two days, relative, before or after), or a hierarchy such as financial year, quarter and month. A slicer filters every visual on its page whose data the model relates to its field, other tables included. **It filters** lets it reach other pages, **Also show it on** shows it on several pages with one selection, and **Start with what is selected now** sets what the dashboard opens with.
- **Edit interactions**, in the toolbar: select a slicer or a visual, then choose on each other visual what a selection in it does there: **Filter**, **Highlight** (bar and pie charts keep the whole, faded, and draw the selected part over it) or **None**.
- **Pages** are the tabs at the bottom. **Add a page** makes one, and the menu of a page renames, moves or deletes it. Each visual's **Page** moves it to another.
- **Dashboard** holds the title, description, colour mode (auto, light or dark) and whether clicking a value filters the other visuals. **History** lists every saved version, shows what changed, and can restore one. **JSON** is the whole dashboard as text (the grid size is set there); Apply checks it first and reports each problem with its path.
- **Undo** and **Redo** (Ctrl+Z, Ctrl+Y) cover everything since you opened the editor. **Save** makes a new version. **Publish** makes the saved version the one viewers see.

When viewing, click a bar, slice, point or table value to filter the other visuals by it, change the time grain on a time chart (year to day), and switch any chart to a table of the same data. The address keeps the page, filters and selections, so a reload or a copied link shows the same view. A tile shows "RLS bypassed" when row-level security rules exist on its data but do not apply to your role. With email on, **Email me** sends you the dashboard on a schedule (see Email below).

The format is [spec/dashboard.schema.json](spec/dashboard.schema.json), now `specVersion` 2. Dashboards saved with version 1 open as they were: they are upgraded as they are read, and stored versions are never rewritten. Each built-in visual declares its roles and options in `frontend/src/visuals/<id>/manifest.json`.

### On a phone

Dashboards and share links fit a phone by themselves: one column, with every tile at full width.

- **Filters and slicers** are buttons in a row at the top, which stays in sight. Each says what is selected, and opens its choices in a sheet with large controls. What you tapped in a chart is in the row as well, with a cross to remove it.
- **Tap a chart** to read its values, or slide along it. Tap the same value again to filter the other visuals by it.
- **Tap a tile's title,** or spread two fingers on the tile, to see it on the whole screen, where a chart can also be switched to its table or to another time grain.
- **Phone layout**, in the toolbar of the editor, sets what a phone shows of a page: drag a tile by its bar to move it and by its lower edge to make it higher, and hide what a phone does not need. **Back to automatic** forgets all of that. Dashboards are edited on a computer or a tablet, not on a phone.
- **On the home screen:** where Opsis has an `https://` address, **Add to Home screen** in the phone's browser gives it an icon and a window of its own. It needs the network: nothing is kept for when there is none.

An install on a laptop can be opened on that laptop only, so a phone needs Opsis on a [server](#server), with sign-in.

### Exporting a dashboard

**Export**, above a dashboard (on a phone under **More**), saves it as a file, as you see it at that moment:

- **Interactive file (HTML):** opens in any current browser, without Opsis and without a network. Slicers, filters, cross-filtering, tooltips and tables work in it. It holds only rows that you may see: row-level security is applied first, as in the dashboard. The panel shows how large the file will be and what makes it large. Over the limit (25 MB, unless an admin chose another) it is not made: keep a filter or a visual as it is now to make it smaller. Dates such as "last 30 days" count from the day it was made, and each tile says who made it, when, and how old its data is.
- **PDF and picture (PNG):** every page of the dashboard, or the page you are on, as on a computer or as on a phone. These need one more service, the renderer: set `FEATURE_STATIC_EXPORT=true`, add `render` to `COMPOSE_PROFILES`, and run `docker compose up -d --build`. It adds an image of 1.4 GB with a browser in it (Chromium, without a screen and without any network).

**Whoever has the file can read all of the data in it, and Opsis can no longer control who that is.** So:

- Editors and admins may export, and viewers may not. An admin changes that for a person or a group under **Users**, **Export**. Interactive files can be switched off, and their limit changed, under **Settings**.
- A dashboard with data of a restricted dataset is exported only by the owner of that dataset or an admin.
- Every export is in the audit log: who, which dashboard, the format, the rows and the size. Access tokens, share links and AI agents cannot export a dashboard.

Chromium gets its security fixes when its image is built again. Do that now and then:

```
docker compose build --pull --no-cache renderer
docker compose up -d renderer
```

### Tables in other tools

Python, Power BI, Excel, Google Sheets and anything else that can read a web address can read the tables in Opsis. They cannot change anything.

- **The easy way:** open a dataset, and under **Use in other tools** choose the tool (a transform has a tab for it). You get a text to paste, with the table's address and the type of each column, and the steps for signing in. **Download CSV** and **Download Parquet** are there too.
- **Signing in** is with an access token, as a bearer token or as the password of a basic sign-in, which Power BI and Excel use (any user name will do). Under **Account**, **Access tokens** you can make one that reads only the tables you choose, and opens nothing else in Opsis. A token never belongs in an address.
- **Who may:** editors and admins, unless an admin took the right to export from them (see above). They get the rows that they may see in Opsis, as row-level security applies here too. A table with restricted data is read only by the owner of that data or an admin. Every reading is in the audit log.

`/api/tables` lists the tables. The address of one is `/api/tables/<name>.csv`, `.json` or `.parquet`, and after a `?` it takes:

| Option | For example | What it does |
|---|---|---|
| `columns` | `columns=id,amount` | Only these columns, in this order |
| `filter` | `filter=amount:gte:100` | Only rows that match. Several filters must all match. The comparisons are `eq`, `ne`, `gt`, `gte`, `lt`, `lte`, `contains`, `starts`, `in` (`fund:in:Arts\|Science`), `null` and `notnull` (`fund:null`) |
| `sort` | `sort=-amount,id` | The order; a minus sign puts the highest first |
| `limit`, `offset` | `limit=1000&offset=2000` | A part of the rows |
| `version` | `version=` and what the answer header `Opsis-Version` said | Refuses the next part if the table was refreshed since the first one, so that parts always fit together |
| `bom` | `bom=true` | For a CSV file that is opened in Excel with a double click |

A table of any size goes out bit by bit, so it does not need much memory in Opsis. If something goes wrong on the way, the connection breaks off, and a tool reports an error instead of working with half a table. For that, a proxy in front of Opsis has to speak HTTP/1.1 with it, as in the examples here (in nginx: `proxy_http_version 1.1`).

Google Sheets fetches from Google's computers, so Opsis needs an address on the internet for it. To switch all of this off, set `FEATURE_TABLE_API=false`.

### Imported visuals

An admin can add visuals that Opsis does not come with, without changing or rebuilding it. Open **Visuals**:

1. Describe what you want under **The visual you want**, press **Copy the prompt**, and give it to any AI ([the prompt](sdk/visuals/AUTHORING_PROMPT.md) stands on its own). Or write one yourself, starting from [the visual SDK](sdk/visuals/README.md).
2. Import what comes back: a package (`.opsisviz`), its separate files, or the AI's whole answer pasted as text. Opsis checks it and lists what is wrong; **Copy for the AI** takes that list back to the AI.
3. Try it in the **playground**: with its sample data or one of your datasets, at any size, in light and dark, with its options and with values selected, beside everything it logs and everything the sandbox refused.
4. **Install** it. It is then in the editor's toolbar under **Imported visuals**, with roles and options like any other, and AI agents can use it too.

To see one work, import [the candlestick chart](sdk/visuals/examples/candlestick-1.0.0.opsisviz) and, as data for it, [made-up share prices](sdk/visuals/examples/stock-prices.csv) with [their model](sdk/visuals/examples/stock-prices.yml); [its steps](sdk/visuals/README.md#the-candlestick-example) are in the SDK.

Versions stay side by side, and a dashboard keeps the one it was made with until someone presses **Use version ...** on the visual. A version can be switched off at any time; one that a dashboard uses cannot be removed.

**What an imported visual can do.** It is somebody else's code, so each runs in a closed frame of its own in the browser: no network, no cookies or storage, nothing of the page around it, and only the rows of its own tile, after row-level security. One that crashes or takes too long shows an error in its tile, and the dashboard carries on. The exception is a visual stuck in an endless loop in Firefox or Safari: it freezes the page, and from the next visit on it is left undrawn until you press **Reload** (Chrome and Edge stop it by itself). So try a visual in the playground before installing it. The details are in ADR-042 in [docs/DECISIONS.md](docs/DECISIONS.md).

### Python scripts

For a source that Opsis has no connection for, such as an API, an admin can write a script. It is switched off at first: set `FEATURE_SCRIPTS=true`, add `scripts` to `COMPOSE_PROFILES`, and run `docker compose up -d --build`. That adds a container with Python, requests, pandas and a few more.

```python
import opsis, requests

since = opsis.state.get("since", "2000-01-01")
answer = requests.get(
    "https://api.example.com/orders",
    params={"updated_since": since},
    headers={"Authorization": "Bearer " + opsis.secret("API_KEY")},
)
answer.raise_for_status()
rows = answer.json()
opsis.save("orders", rows)                     # a table; a script can save several
if rows:
    opsis.state["since"] = max(row["updated_at"] for row in rows)  # for the next run
```

1. Under **Scripts**, press **New script**, choose an example and change it. Set its keys on the right: they are stored encrypted, and dots take their place in everything the script prints.
2. **Test** runs the code on the screen and shows its output and the first rows. It loads nothing.
3. **Save** it, then press **Make a dataset** beside a table. Each run can replace its rows, add to them, or update them by a key.
4. **Run now**, or give it a schedule (every 15 minutes at most). A run that fails changes no table.

Scripts reach the internet and your network, but not Opsis, its database or the computer it runs on. Opsis checks that before each run. On a server, put the server's own address into `SCRIPT_BLOCKED_NETWORKS`. Editors and AI agents can refresh a script's datasets, but only an admin who is signed in can read or change a script.

### Working with an AI agent (MCP)

Opsis has an MCP server at `/mcp` (for example `http://localhost:8080/mcp`). Through it an agent can look at datasets, run queries, and build or change dashboards. Everything it saves is a normal version marked as made by the assistant, and an open editor shows the change at once with an **Undo** button.

**Claude Code.** This repository has a `.mcp.json` that points at `http://localhost:8080/mcp`, so Claude Code started in this folder finds the server by itself. Anywhere else:

```bash
claude mcp add --transport http opsis http://localhost:8080/mcp
```

Then ask, for example: "Build a dashboard of giving by fund and month from the gifts dataset." There is also a ready-made prompt, `build_dashboard`.

**Claude Desktop** connects through the `mcp-remote` bridge. Add this to its `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "opsis": { "command": "npx", "args": ["-y", "mcp-remote", "http://localhost:8080/mcp"] }
  }
}
```

**Access tokens.** On a laptop install (`MCP_AUTH=none`) the server accepts local connections without a token. On a server (`MCP_AUTH=token`) every client needs a personal access token: open **Access tokens**, create one, and copy it when it is shown (it is shown only once). A token has scopes (read, edit, publish), expires, can be revoked, and never allows more than your own role. Use it like this:

```bash
claude mcp add --transport http opsis https://your-domain/opsis/mcp --header "Authorization: Bearer <your token>"
```

The tools: `list_datasets`, `describe_dataset`, `list_visuals`, `get_spec_schema`, `list_connections`, `get_semantic_model`, `preview_dataset`, `run_query`, `profile_column`, `validate_model`, `patch_semantic_model`, `get_workspace_model`, `patch_workspace_model`, `validate_workspace_model`, `suggest_relationships`, `list_dashboards`, `get_dashboard`, `validate_spec`, `create_dashboard`, `patch_dashboard`, `list_versions`, `restore_version`, `publish_dashboard`, `trigger_refresh`, `get_job_status`, `list_transforms`, `get_transform`, `create_transform`, `patch_transform`, `preview_transform_step`, `get_lineage`, with SQL Lab on `run_sql`, and with sign-in `share_dashboard` and (with share links on) `create_share_link`. Previews and SQL read only your own rows.

### The assistant in the editor

The dashboard editor has an **Assistant** tab: ask it to build a dashboard, change a visual, or answer a question about the data. It uses the same tools as MCP, with your own access, and works on the dashboard you have open (the visual you have selected is what "this" means). Its reply streams in, each tool call is a step you can open to see what it sent and got back, and every change is saved as a new version with an **Undo** button. It cannot create, publish or share dashboards: you do that. It can read transforms, preview their steps and (with SQL Lab on) run read-only SQL, all as you, but it does not create or change transforms, and changes to the model are only proposed for you to apply. Save your own changes first; Send waits for that.

A picker at the top of the tab chooses what it runs on, from what you may use, and remembers your choice:

- **Your own API keys** for Anthropic (Claude) or OpenAI: add them on your **Account** page, under **AI providers**. A key is encrypted with `ENCRYPTION_KEY`, used only for your requests, and never shown again: the page shows its name and last four characters. **Test** asks the provider which models the key may use (it costs nothing). Each key can have a default model, and you can name another in the picker. Your use, per key, is on the same page.
- **The workspace's Claude key** (`ANTHROPIC_API_KEY`), but only for people an admin allows, per person or per group, on the **Users** page under **AI assistant**. It is off for everyone, admins included, until someone is allowed; taking it away stops a request that is running at its next step. In local mode (no sign-in) the one built-in admin may always use it.
- **Ollama**, when it is on (`OLLAMA_ENABLED`, or `ASSISTANT_PROVIDER=ollama`, the laptop default): a model on your own machine. Install Ollama, pull a model that can call tools (`ollama pull gemma4:12b`), and set `OLLAMA_MODEL`. Nothing else needs setting up in Ollama: the assistant uses Ollama's own chat API and asks for a 32,768-token context with each request (`OLLAMA_NUM_CTX`), which its instructions and tools need. With the `ollama` Compose profile, use `OLLAMA_URL=http://ollama:11434`. Local models are slower and less reliable than Claude: on this laptop `gemma4:12b` takes a few minutes to build a small dashboard.

With nothing to use, the panel says how to get something (a key of your own, or an admin's permission). Admins can also switch personal keys off for everyone on the **Users** page; keys already added are then kept but not used. Deactivating someone deletes their keys.

`ANTHROPIC_MODEL` (default `claude-opus-5-5`) is the workspace key's model, and the model of your own Anthropic key when you name none; `ANTHROPIC_EFFORT` (`low` to `max`, default `medium`) sets how much Claude thinks. A request Claude's safety checks decline is re-run on the model Anthropic recommends for it, where the model takes that, and the panel says when that happened (`ANTHROPIC_FALLBACKS=false` turns it off). OpenAI runs through its Responses API with nothing stored at OpenAI (`store: false`). `ASSISTANT_PROVIDER` is the default for people who have not chosen.

Each request has budgets: `ASSISTANT_MAX_STEPS` tool calls (25), `ASSISTANT_MAX_OUTPUT_TOKENS` (100,000), `ASSISTANT_TIMEOUT_SECONDS` (600) and `ASSISTANT_MAX_ROWS` rows of a result shown to the model (100). When one runs out the assistant stops and says so; ask it to continue. Token use is shown under each request, on your Account page per key, and in the audit log (with the provider and the key's name, never the key).

**Upgrading a server from v1:** the workspace key is no longer open to everyone. After the upgrade, allow the people (or a group) who should use it on the Users page, or ask them to add their own keys.

### Server

```
cp .env.server.example .env
```

Edit `.env` and set every value marked `CHANGE` (public URL, trusted proxy, database password, encryption key, the first admin, and the Google client). Generate the encryption key with:

```
docker compose run --rm --no-deps api generate-key
```

Then:

```
docker compose up -d
```

The stack refuses to start while a `CHANGE` value is still a placeholder. Server mode adds a worker container, which runs refreshes, schedules, backups and emails. The full walk-through for a Proxmox container, with Nginx and Caddy configurations, firewalling, email, backups to NFS, restore, Google set-up and an install checklist, is in [deploy/proxmox/README.md](deploy/proxmox/README.md).

### Signing in and sharing

With `AUTH_MODE=local` (email and password) or `AUTH_MODE=full` (also Sign in with Google), people sign in. On the first start `ADMIN_EMAIL` and `ADMIN_INITIAL_PASSWORD` create the first admin, who must choose a new password at the first sign-in.

- **People:** admins invite people from **Users**. An invitation is a one-time link (valid 7 days): with email on it is emailed, otherwise the admin passes it on. The person sets a password with it, or, with Google sign-in on, simply signs in with Google as that address. Admins can change roles, deactivate people, give them attributes for row-level security, put them in groups, and send password reset links. With email on, the sign-in page also has **Forgotten your password?**. Locked out completely? `docker compose exec api python -m opsis reset-link <email>` prints a link.
- **Roles:** viewers see published dashboards shared with them; editors build datasets, models and dashboards; admins can do everything.
- **Sharing a dashboard:** **Share** on the dashboard page shares it with people, groups or everyone, as viewers (the published version) or editors (the draft too).
- **Restricted datasets:** on a dataset's page an admin can restrict it to named people and groups. Dashboards built on it stay viewable by those they are shared with, with row-level security applied as the viewer.
- **Share links** (server mode, `FEATURE_PUBLIC_SHARE_LINKS=true`): a public, read-only link to the published version, optionally with an expiry and a password, revocable, with a view count. Row-level security shows nothing through a link unless its maker chose otherwise.
- **View as:** an admin can look at a dashboard's data as a particular person, or as a viewer with given attributes, to check row-level security.
- **Audit log:** sign-ins, people and group changes, sharing, links, publishing and every change made through MCP, for admins.
- **Access tokens** (**Account**, **Access tokens**) work for MCP clients and for scripts on the REST API, with the scopes read, edit, publish and admin; a token never does more than its owner may. One that is made for chosen tables only reads those, from another tool (see Tables in other tools).

Filter values, cross-filters and drill levels are kept in the address bar, so a filtered view can be bookmarked or sent.

### Schedules and backups

- **Refresh schedules** (`FEATURE_SCHEDULED_REFRESH=true`, on by default on a server): a dataset's page has a **Refresh schedule** card with presets (every hour, every day at 06:00, weekdays, Mondays, monthly) or a cron expression, and shows the next runs before you save. Times are in `WORKSPACE_TIMEZONE`, at most every 15 minutes. **Schedules** lists what runs on its own. A run missed while the stack was down is not made up; the next one runs as usual.
- **Backups** (`FEATURE_BACKUPS=true`, on by default on a server): every night (`BACKUP_SCHEDULE`, 02:30) a backup file goes to the `backups` volume, holding the database (imported visuals included), the uploaded files, each dataset's current data, the earlier versions that its history keeps, and the raw data that it is made from. The newest `BACKUP_RETENTION` (7) are kept. **Settings** lists them and has **Back up now**; so does `docker compose exec api python -m opsis backup`. Keep a copy of `.env` too: its `ENCRYPTION_KEY` is not in the backups, and without it saved connection passwords cannot be read.
- **Restore** replaces everything with a backup. The previous data is moved aside, not deleted:

```
docker compose stop api worker
docker compose run --rm api restore opsis-20261124-023000.tar --yes
docker compose up -d
```

- A **clean-up job** runs every night and removes ended sessions, used password links, long-ended share links, old finished jobs, and visuals that were uploaded a week ago and never installed. The audit log is kept.

### Email

Set `FEATURE_EMAIL=true` and the `SMTP_*` values in `.env` (with sign-in on). Opsis then emails invitations and password reset links, offers **Forgotten your password?** on the sign-in page, and lets people have a dashboard emailed to them: **Email me** on a dashboard, then a schedule. Each email shows the dashboard's numbers as that person sees them (their access and row-level security, the filters at their defaults), a KPI's value or a short table for each visual, and a link to the dashboard. Their emailed dashboards are listed under **Account**, where they can stop them. **Settings**, **Send me a test email** checks the mail server. Messages are sent straight away and never stored.

### Behind a reverse proxy at a sub-path

Opsis can live at a path such as `https://example.com/opsis` next to other apps on the same domain. Set `PUBLIC_BASE_URL` to that address and `TRUSTED_PROXIES` to your proxy's IP. The proxy must forward the path unchanged (do not strip the prefix). [deploy/proxytest/nginx.conf](deploy/proxytest/nginx.conf) is a working nginx example with the settings needed for streaming and uploads. Let the proxy pass on the security headers that Opsis sends, and add no `Content-Security-Policy` of its own: that would stop imported visuals.

To try this on a laptop, put these in `.env` and open http://localhost:8088/opsis/:

```
COMPOSE_PROFILES=proxytest
PUBLIC_BASE_URL=http://localhost:8088/opsis
TRUSTED_PROXIES=172.16.0.0/12
```

### Useful commands

| Command | What it does |
|---|---|
| `docker compose ps -a` | Show the services and their health |
| `docker compose logs config-check` | Show why the configuration was rejected |
| `docker compose logs api` | Show the API log |
| `docker compose down` | Stop the stack (data is kept in named volumes) |
| `docker compose up -d --build` | Rebuild after pulling new code |
| `docker compose exec api python -m opsis seed-demo` | Load the demo data |
| `docker compose exec api python -m opsis backup` | Write a backup now (to the `backups` volume) |
| `docker compose exec api python -m opsis reset-link <email>` | Print a one-time link to set someone's password |
| `docker compose exec api python -m opsis results-digest` | Before the v2 upgrade: print the report of who will see fewer rows once row-level security travels through joins, and save what every dashboard shows each viewer (under `/data/upgrade` in the api container). Changes nothing. After the upgrade, `--compare <file>` lists what changed |

### Compose profiles

| Profile | Adds |
|---|---|
| (none) | `api` and `postgres` |
| `server` | `worker`, needed for `JOB_RUNNER=worker` |
| `scripts` | The service that runs Python scripts (with `FEATURE_SCRIPTS=true`) |
| `render` | The renderer, which makes PDF and PNG files of dashboards (with `FEATURE_STATIC_EXPORT=true`) |
| `caddy` | A bundled Caddy proxy with TLS, for installs with no reverse proxy of their own |
| `tunnel` | Cloudflare Tunnel |
| `ollama` | An Ollama container |
| `proxytest` | nginx serving Opsis at `http://localhost:8088/opsis/`, to test sub-path hosting |
| `sample` | A MySQL database with sample data |

## Configuration

Everything is set in `.env`. The two templates document each value. After a change, run `docker compose up -d` again.

| Variable | Purpose | Local | Server |
|---|---|---|---|
| `DEPLOY_MODE` | `local` or `server` | `local` | `server` |
| `AUTH_MODE` | `none`, `local`, or `full` (local accounts plus Google) | `none` | `full` |
| `JOB_RUNNER` | `inline` (inside the api) or `worker` (own container) | `inline` | `worker` |
| `MCP_AUTH` | `none` (loopback only) or `token` | `none` | `token` |
| `FEATURE_SCHEDULED_REFRESH` | Cron-based refresh schedules | `false` | `true` |
| `FEATURE_PUBLIC_SHARE_LINKS` | Public read-only links | `false` | `true` |
| `FEATURE_EMAIL` | Email: invitations, password resets, emailed dashboards | `false` | `false` |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY` | The mail server, and `starttls`, `ssl` or `none` | empty, `587`, `starttls` | your mail server |
| `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM` | Sign-in to the mail server (both empty: none), and the sender | empty | the sender is required with email on |
| `FEATURE_ASSISTANT` | In-app AI panel | `true` | `true` |
| `ASSISTANT_PROVIDER` | `anthropic` or `ollama` | `ollama` | `anthropic` |
| `OLLAMA_ENABLED` | Offer the workspace's Ollama in the assistant | on when `ASSISTANT_PROVIDER=ollama` | same |
| `OLLAMA_URL`, `OLLAMA_MODEL`, `OLLAMA_NUM_CTX` | Where Ollama is, the model to use, and the context size asked for with each request | `http://host.docker.internal:11434`, `gemma4:12b`, `32768` | same, if used |
| `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` | The workspace's Claude key (for people an admin allows) and its model, also the default for people's own Anthropic keys | empty, `claude-opus-5-5` | optional |
| `ANTHROPIC_EFFORT`, `ANTHROPIC_FALLBACKS` | How much Claude thinks; re-run declined requests on another model | `medium`, `true` | same |
| `ASSISTANT_MAX_STEPS`, `ASSISTANT_MAX_OUTPUT_TOKENS`, `ASSISTANT_TIMEOUT_SECONDS`, `ASSISTANT_MAX_ROWS` | Budgets for one request to the assistant | `25`, `100000`, `600`, `100` | same |
| `FEATURE_BACKUPS` | Nightly backup job | `false` | `true` |
| `BACKUP_SCHEDULE`, `BACKUP_RETENTION` | When backups run (cron, workspace time), and how many are kept | `30 2 * * *`, `7` | same |
| `BIND_ADDRESS`, `HTTP_PORT` | Where the api container is published on the host | `127.0.0.1`, `8080` | the server's LAN IP, `8080` |
| `PUBLIC_BASE_URL` | The address users type. A path becomes the app's base path | `http://localhost:8080` | your https address |
| `TRUSTED_PROXIES` | IPs or CIDR ranges allowed to set forwarded headers | empty | your proxy's IP |
| `WORKSPACE_TIMEZONE` | Timezone for relative dates such as "this month" | `Australia/Melbourne` | same |
| `WEEK_START` | `monday` or `sunday` | `monday` | same |
| `FISCAL_YEAR_START_MONTH` | First month of the financial year, 1 to 12 | `7` | same |
| `FISCAL_YEAR_LABEL` | `fy_end_year` ("FY2027") or `year_span` ("2026-27") | `fy_end_year` | same |
| `MAX_UPLOAD_MB` | Largest CSV or Excel upload | `200` | same |
| `SNAPSHOT_RETENTION` | Newest versions that always stay for each dataset (minimum 2). Its history can keep more | `3` | same |
| `QUERY_TIMEOUT_SECONDS` | A query running longer than this is stopped | `30` | same |
| `QUERY_MAX_ROWS` | Most rows one query may return | `10000` | same |
| `QUERY_MEMORY_LIMIT_MB` | Memory one query may use before spilling to disk | `1024` | same |
| `QUERY_MAX_CONCURRENT` | Queries that run at once; others wait | `4` | same |
| `FEATURE_SQL_LAB` | SQL Lab: read-only SQL for editors and admins | `true` | `false` |
| `SQL_LAB_MAX_ROWS` | Most rows a SQL Lab query returns | `1000` | same |
| `TRANSFORM_TIMEOUT_SECONDS`, `TRANSFORM_MEMORY_LIMIT_MB` | Limits of one transform build (a transform may set lower ones) | `600`, `2048` | same |
| `FEATURE_TABLE_API` | An address for each table, for other tools, and downloads | `true` | same |
| `TABLE_READ_MAX_MINUTES` | The longest that reading one table may take | `60` | same |
| `FEATURE_STATIC_EXPORT` | Dashboards as PDF and PNG files, with the `render` profile | `false` | `false` |
| `EXPORT_MAX_MB`, `EXPORT_RENDER_SECONDS` | How large an interactive file may be until an admin chooses a limit (1 to 200), and how long a PDF or a PNG may take | `25`, `60` | same |
| `FEATURE_SCRIPTS` | Python scripts as sources, written by admins, with the `scripts` profile | `false` | `false` |
| `SCRIPT_MEMORY_MB`, `SCRIPT_DISK_MB`, `SCRIPT_MAX_MINUTES` | What one script may use, and the longest time limit that an admin may give it. The container has `SCRIPT_MEMORY_LIMIT` (`4g`) for a run and a test side by side | `2048`, `10000`, `120` | same |
| `SCRIPT_BLOCKED_NETWORKS`, `SCRIPT_ALLOWED_NETWORKS` | Networks that scripts cannot reach, in addition to Docker's own (a server should add its own address, such as `192.168.1.50/32`), and networks within those that they may reach | empty | your server's address |
| `ENCRYPTION_KEY` | Encrypts saved connection passwords, and sign-in cookies for Google and share links | empty (generated and kept in the data volume) | required |
| `ADMIN_EMAIL`, `ADMIN_INITIAL_PASSWORD` | The first admin, created on the first start (sign-in modes) | not used | required, then ignored |
| `SESSION_IDLE_HOURS`, `SESSION_MAX_DAYS` | A session ends after this long unused, and after this long anyway | `12`, `14` | same |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | Sign in with Google (`AUTH_MODE=full`) | not used | required for `full` |
| `GOOGLE_ALLOWED_DOMAINS`, `GOOGLE_ALLOWED_EMAILS` | Who may sign in with Google | not used | your domain |
| `GOOGLE_AUTO_PROVISION` | Give an allowed but uninvited Google user a viewer account | not used | `false` |
| `POSTGRES_PASSWORD` | Password of the internal metadata database | template value | required, 12 characters or more |
| `APP_NAME` | Product name shown in the UI | `Opsis` | same |

Unsafe or contradictory settings stop the stack once, before anything else starts, with a message that names the variable and the fix. For example, `AUTH_MODE=none` with `BIND_ADDRESS=0.0.0.0` is refused, and so is a server install with a placeholder password. To check a config without starting anything:

```
docker compose run --rm --no-deps api check-config
```

Feature flags are enforced by the backend. The UI reads `GET /api/config` only to decide what to show.

Colours and tagline come from `branding.json`; the name comes from `APP_NAME`.

## Development

The only tools needed on the host are Docker and Node.js (for the frontend tests and the task scripts). Backend tooling runs in containers.

| Command | What it does |
|---|---|
| `npm run dev` | Hot reload: API with auto-restart, Vite dev server on http://localhost:5173 |
| `npm test` | `test:backend`, `test:frontend`, `test:scripts` and `test:sdk`, one after the other |
| `npm run test:backend` | pytest in the dev image, in a test stack of its own with its own Postgres and the sample MySQL. Arguments after `--` go to pytest |
| `npm run lint:backend` | ruff and mypy (strict) |
| `npm run test:frontend` | TypeScript, ESLint and Vitest |
| `npm run test:scripts` | The guard that keeps tests off your stack (see below) |
| `npm run test:sdk` | The [visual SDK](sdk/visuals/README.md): its command, the template, the examples and their types |
| `npx opsis-viz validate <folder or package>` | Check a visual before importing it, as Opsis will. `npx opsis-viz pack <folder>` makes the package |
| `npm run smoke` | Playwright browser tests at http://localhost:18080, then behind nginx at http://localhost:18088/opsis/, then in server mode at http://localhost:18089/opsis/ with sign-in, a fake Google, share links and access tokens. In each place on a computer's screen, on a phone's (in Chromium and WebKit) and on a tablet's, the last two with fingers only. Exported files are opened from disk, without a network, in Chromium, Firefox and WebKit, and the renderer is also tested on its own, in its container. Pictures of the phone and the tablet are left in `e2e/screenshots/`. Add `-- --no-build` to skip the image rebuild, `-- --root`, `-- --subpath` or `-- --server` for one stage, or `-- --dry-run` to check the test stacks' settings and start nothing |
| `npm run lock:backend` | Regenerate `backend/uv.lock` after editing `pyproject.toml` |
| `node scripts/benchmark.mjs --rows 10000000` | Start a test stack of its own (http://localhost:18083), load a synthetic dataset, time ingestion, queries and a typical dashboard, then remove the stack. `--rule` times them again with a row-level security rule on the donors that reaches the gifts through their relationship; `--keep` leaves it running; `--remove` removes it later |

The version number that the app, its backups and its exported files show is in `backend/opsis/__init__.py`. `backend/pyproject.toml`, `backend/uv.lock` and `frontend/package.json` have it too: change them together.

Run `npm install` inside `frontend/` once before the frontend commands. The smoke tests install their own dependencies the first time (in `e2e/`), and the browsers that are missing: Chromium for every test, WebKit (the engine of Safari) for the tests on a phone, the sandbox of imported visuals and exported files, and Firefox for the last two.

**The tests never touch your own stack** (Compose project `opsis` on port 8080) **and never read your `.env`.** Each command above that needs containers starts a test stack of its own (`scripts/test-stack.mjs`): its own Compose project (`opsis-test`, `opsis-test-server`, `opsis-test-backend`, `opsis-test-bench`), an env file written for it from `.env.local.example` or `.env.server.example` with fresh random secrets, its own ports (the usual ones plus 10000) and its own image tag. It starts from nothing and is removed afterwards, data and all. A test stack that would use the project `opsis`, port 8080 or your `.env`, or that Compose would set up so it could reach your stack, is refused before anything starts, with the reason. Two settings change the defaults, for example in a second checkout whose tests must keep off this one's:

| Variable | Default | What it does |
|---|---|---|
| `OPSIS_TEST_PROJECT` | `opsis-test` | The test projects' name (`-server`, `-backend` and `-bench` are added) |
| `OPSIS_TEST_PORT_OFFSET` | `10000` | Added to each usual port: 18080 for the root, 18088 for the sub-path, 18089 for server mode |

Run one of each at a time in a checkout: two runs of the same test stack would remove each other's, and `npm run test:backend` and `npm run lint:backend` share one (`opsis-test-backend`). To run another beside it, give it its own `OPSIS_TEST_PROJECT`, as for a second checkout. A `--dry-run` is always safe to run beside the others.

On Windows, hot reload uses file polling. It is noticeably faster when the repository lives inside the WSL filesystem.

In the Claude desktop app, `.claude/launch.json` defines two launch configurations: `opsis` (the built stack on port 8080) and `opsis-dev` (hot reload on port 5173).

## Documentation

- [docs/guide/](docs/guide/README.md): the user guide, with screenshots. The only source of the guide in the app: the image carries a copy, so rebuild it to show changes (`docker compose up -d --build`; dev mode shows them at once)
- [BUILD_BRIEF.md](BUILD_BRIEF.md): the product spec and milestones
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): components, data flows, auth flows
- [docs/DECISIONS.md](docs/DECISIONS.md): decision log
- [sdk/visuals/](sdk/visuals/README.md): the visual SDK, for writing visuals by hand or with an AI: the specification, types, a template, the checker and a candlestick chart
- [spec/](spec): JSON Schemas for dashboards, semantic queries, the model, transforms and visuals

## Licence

[Apache License 2.0](LICENSE).
