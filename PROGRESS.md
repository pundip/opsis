# Progress

Last updated: 2027-01-03 (v3 L5 is built on the branch `v3-lakehouse`; `main` and your stack are at 2.0.1)

Three briefs: `BUILD_BRIEF.md` (v1, milestones M0 to M8, done), `BUILD_BRIEF_V2.md` (v2, V0 to V7, done) and `BUILD_BRIEF_V3.md` (v3, L0 to L9). A fresh session resumes v3 from this file, `BUILD_BRIEF_V3.md` and ADR-045 onwards in `docs/DECISIONS.md`. The detail behind v2 is in `docs/V2_DESIGN.md`.

## v3 milestone status

| Milestone | Status |
|---|---|
| L0 Plan and proof | Done, waiting for your review |
| L1 Python scripts | Done, waiting for your review |
| L2 Raw data, and editing a dataset | Done, waiting for your review |
| L3 Growing tables | Done, waiting for your review |
| L4 Tables for other tools | Done, waiting for your review |
| L5 History | Done, waiting for your review |
| L6 Sensitive datasets and secure erase | Open (one thing to settle first, see L0) |
| L7 Google Drive and S3-type storage | Open |
| L8 Many-to-many relationships | Done, waiting for your review |
| L9 Large tables and release | Open |

## How the v3 run works (agreed on 2027-01-02)

- Everything is on the branch `v3-lakehouse`, in the folder `.claude/worktrees/v3-lakehouse`, pushed after each milestone. `main`, your stack on port 8080, your `.env` and the user guide's branch are not touched.
- The milestones follow each other without a stop, until the work is done or 90% of the week's limit is used. Each has its own commit, so you can review them one by one.
- Tests in this folder run with `OPSIS_TEST_PROJECT=opsis-v3` and `OPSIS_TEST_PORT_OFFSET=20000`, which keeps them off the other folder's.

## v3, L8: many-to-many relationships (waiting for your review)

Two tables can be related where both sides repeat, and a visual can be grouped by a field of which a row has several values (BUILD_BRIEF_V3 section 10, ADR-052). It needs no database migration, and no question that had an answer before has another one now. It was built before L6 and L7, which need something from you first.

### What L8 built

- **Many to many** as a third kind of relationship on the **Model** page. Opsis finds out by itself when both keys repeat, and the form says what that means for the numbers. You choose which side filters the other, or both.
- **A row counts once for each of its values, and once in the total.** A gift with the tags City and Culture counts for City and for Culture. What a bar shows is what the dashboard shows after a click on it.
- **Parts overlap:** a visual says this when its numbers add up to more than the total. A click or a tap on it explains it.
- **Tables in between** (people, memberships, programs) need nothing new: let filters go both ways between memberships and people, and people can be grouped by program. Before, Opsis refused that.
- **Row-level security, filters and slicers** travel along these relationships as along the others.
- **The assistant and other agents** are told which fields can have several values for a row, and when the numbers of an answer add up to more than the total.

### How L8 was checked

- **The brief's "done when":** the answers were compared with plain SQL, for tables, relationships, groups and filters made at random, half of them with row-level security. All of more than 17,000 questions had the same answer, with measures from one table and from two.
- **A bar and a filter on its value** gave the same number for every value of every field, also for empty ones.
- **Exported files:** 300 dashboards made at random gave the same answers in the file as on the server. What a file cannot work out stays as it is, and says so (see below).
- **Speed:** on 10 million gifts, by tag took 0.2 seconds, and by program through 3 million memberships 0.7 seconds.
- **Do the tests notice mistakes?** I broke the code on purpose in 19 ways, one at a time: values that count twice, rows without a match, filters beside the relationship, row-level security, the note, the model's checks, and exported files. Eighteen were noticed. For the last one, a path that leads through a restricted table, there was no test yet. There is one now.
- **Faults found and fixed on the way:** when a restricted table was in the way, the message advised to add a relationship that was already there. And one of the test runs for L5 was marked as failed although all its tests had passed, because the script container's test program broke down after its last test. It ends properly now.
- **Tests:** all 873 backend tests (20 of them new), 337 in the frontend (2 new), and the browser tests in all three places (54 at the root, 54 under `/opsis`, 59 in server mode; 1 new). In the full run the new browser test failed because of a mistake in the test itself. I corrected it and repeated it in all three places.

### What to look at in the review

- The words on the **Model** page when both keys repeat, and the note **Parts overlap** on a visual.
- Whether a row should count fully for each of its values, as it does now. Sharing it out (half a gift for each of two tags) would make the parts add up, but then no bar would show what a filter on it shows.
- **Good to know:** in an exported interactive file, a visual that is grouped by such a field, or that can be filtered through a many-to-many relationship, always shows what it showed when the file was made, and says so. If you keep the slicer as it is in the Export dialog, the others work again.

### Docs to update (the user guide, after the review)

- "Joins": many-to-many, tables in between, and **Parts overlap**. "Export": what stays as it is.

## v3, L5: history (waiting for your review)

Opsis can keep earlier versions of a table, for as long as you choose for each dataset (BUILD_BRIEF_V3 section 7, ADR-051). It adds one database migration (0021).

### What L5 built

- **History** on a dataset's page, and as a tab for a transform. It is off until you switch it on. You choose for how long every version stays, the last one of each day, and the last one of each month. It suggests one a day for 30 days and one a month for 24 months.
- **Keep this one** keeps a version under a name, whatever the choice above says.
- **Look at it** shows a version's rows, with search, filters and order.
- **Compare two versions** says how many rows are new, gone or changed, shows up to 50 of each, and names columns that came or went.
- **Bring back** makes an earlier version the newest. Nothing is deleted. The next refresh replaces it with what the source has then.
- **In SQL and transforms**, `history.gifts` has the rows of each day that is kept, with the day in `version_date`, for trends over time.
- **Backups** hold the versions that are kept.

### How L5 was checked

- **The brief's "done when":**
  - A version that was brought back gave the same results digest as on its day, for every chart and every viewer, also for somebody with row-level security.
  - Three loads a day over two and a half years of made-up dates, with clock changes, left exactly the right 57 versions: 31 days, 23 month-ends before them, the newest few, and one with a name. Random choices on random dates were checked against a second, plainer way of working it out.
- **Row-level security:** a rule that was made later holds for earlier versions, also one that comes from another table, in the rows, in the comparison and in what a transform makes of the history. A version without the column that a rule needs, or with another type of it, is refused to those whom the rule limits.
- **Comparing** was tried with new, gone and changed rows, empty keys, rows that repeat, numbers stored in another width, and columns that came, went or changed their type. Two versions of 10 million rows took 4 to 8 seconds.
- **Do the tests notice mistakes?** I broke the code on purpose in 17 ways, one at a time: which versions stay, whose rows of an old version are shown, who may use history, what a transform makes of it, bringing back, and backups. Sixteen were noticed. For the last one, a key of your choice that repeats in a file which both versions share, I wrote a test, and now all 17 are.
- **A fault found and fixed on the way:** a page could show a load as finished beside the table from before it, when the load ended at the very moment the page asked, and it then stayed that way until you opened the page again. It was rare, and older than history. There is a test for it now.
- **Tests:** all 853 backend tests (18 of them new), 335 in the frontend (5 new), and the browser tests in all three places (53 at the root, 53 under `/opsis`, 58 in server mode; 1 new).

### What to look at in the review

- The words on the **History** part of a dataset's page.
- Whether history should be on from the start for some of your datasets. Each version of a table that is replaced each time takes as much disk space as the table.
- **Good to know:** switching history off, or making it shorter, deletes at once what no longer stays, after a question that says how many versions that is.

### Docs to update (the user guide, after the review)

- "Datasets": **History** in place of "Snapshots kept". "Transforms": the **History** tab. "SQL Lab": `history.gifts`. "Backups": earlier versions are in them.

## v3, L4: tables for other tools (waiting for your review)

Python, Power BI, Excel and Google Sheets can read the tables in Opsis, with the same rules as everywhere else (BUILD_BRIEF_V3 section 6, ADR-048). It adds one database migration (0020).

### What L4 built

- **Use in other tools** on a dataset's page, and as a tab for a transform. You choose a tool and get a text to paste, with the table's address and each column's type, and the steps for signing in.
- **Download CSV** and **Download Parquet** in the same place.
- **An address for each table,** as CSV, JSON or Parquet, with a choice of columns, filters, order and parts. The README has all of it under "Tables in other tools".
- **Access tokens for chosen tables.** Such a token reads those tables and opens nothing else, so it is the one to put into a report or a spreadsheet. Your other tokens work too.
- **Who may:** editors and admins who may export. Row-level security applies. A table with restricted data is read only by its owner or an admin. Each reading is in the audit log.

### How L4 was checked

- **The brief's "done when":**
  - The Python text was copied from the page and run as it is, in a container of its own, through the proxy and with a token for one table. A million rows arrived as Parquet in about 2 seconds, three times, with their types. Opsis needed 50 to 120 MB for that. Without the web in between, ten million rows took hardly more memory than one million.
  - Somebody with row-level security got only their own rows, as CSV, JSON and Parquet, signed in on the page, with a bearer token and with a basic sign-in.
  - **Power BI: not checked, as it cannot run here.** This is yours to try once, and so are Excel and Google Sheets. The script for Google Sheets was run against stand-ins for Google's services.
- **A file that breaks off** never looks whole, in all three formats, against a real server. I also removed a table's files while it was being read: the reading broke off with an error.
- **Do the tests notice mistakes?** I broke the code on purpose in eight ways, one at a time: everybody's rows for everybody, restricted data, tokens that open too much, the role and the right to export, values in the audit log, and a broken file that ends as if it was whole. Seven were noticed at once. For the role there was no test that could, so I wrote one, and now all eight are.
- **Faults found and fixed on the way:** an answer that broke off half-way looked complete, because of how Opsis added headers to its answers. That part is replaced, for all of Opsis. A table with many columns took far too much memory, so its rows are now read in smaller pieces.
- **Tests:** all 835 backend tests (18 of them new), 330 in the frontend (7 new), and the browser tests in all three places (52 at the root, 52 under `/opsis`, 57 in server mode; 2 new).

### What to look at in the review

- **Try Power BI once:** open a dataset, choose Power BI, and follow the steps on the page.
- The words on **Use in other tools**, and the choice on the **Access tokens** page.
- Whether it should be on from the start, as it is now (`FEATURE_TABLE_API=true`).
- **Google Sheets** needs an Opsis with an address on the internet. The page says so when yours has none.

### Docs to update (the user guide, after the review)

- "Datasets" and "Transforms": **Use in other tools**. "Access tokens": tokens for chosen tables. "Users", **Export**: the right covers tables too.

## v3, L3: growing tables (waiting for your review)

A table that grows takes in new files, new columns and deletions, and a small change to a large table stays small (BUILD_BRIEF_V3 section 5, ADR-050). It adds one database migration (0019).

### What L3 built

- **Files** on the page of a dataset that came from a CSV or Excel file: add more files or remove some. The table has the rows of all of them, with columns matched by name. A file with the same name takes the place of the earlier one. A column can say which file each row came from.
- **New columns** in the source are added to a table that grows, without loading it all again. Before, such a refresh failed. Columns that are gone stay, and are empty in new rows.
- **Columns that changed in the source** is a new part of the dataset page. It names the measures, dashboards, rules, relationships and transforms that use a column that is gone. The edit form's plan (L2) names measures now too.
- **Remove rows that were deleted in the source** is a new choice for merges, in the forms for a new dataset and for editing one. It is off unless you tick it.
- **A merge writes only the files** that hold a changed row. Small files are put together from time to time.

### How L3 was checked

- **The brief's "done when":**
  - Random inserts, changes and deletes in a PostgreSQL table, with a column added and another one's type changed on the way, were loaded step by step. After each of 14 steps the table was the same as a full load of the source. So was the table that was made again from its raw data.
  - Two files with different columns became one table, from CSV and from Excel.
  - In a table of 6 million rows, a change of two rows wrote one of its six files again, and a row that had been deleted in the source cost one file too.
- **The storage by itself** was compared with a simple model after each of 270 random steps, with keys of two columns, empty keys and repeated rows. To see that these tests notice mistakes, I broke the code on purpose in four ways. They noticed three at first. After I sharpened a test (for a row that comes back right after its deletion), they notice all four.
- **Salesforce's list of deleted records** was tested against an imitation of Salesforce, also with a list that is behind, a record that is restored, and a list that does not reach back far enough. **Not tried with a real org.**
- **Cost:** 200,000 changed rows in a table of 10 million took 10 to 13 seconds and 1.2 GB of memory. Comparing all keys took 14 to 18 seconds, without the time that the source needs.
- **Faults found and fixed on the way:** deletions could have been missed when Salesforce's list is behind, rows could have moved to another table when a workbook with several sheets was added to one-sheet files, and an upload of one connection could have been taken by another.
- **Tests:** all 817 backend tests (23 of them new), 323 in the frontend (3 new), and the browser tests in all three places (50 at the root, 50 under `/opsis`, 55 in server mode; 2 new).

### What to look at in the review

- The words on the **Files** part and under **Columns that changed in the source**.
- Whether **Remove rows that were deleted in the source** should be ticked from the start for Salesforce, where it costs next to nothing. Now it is off everywhere.
- **Good to know:** if a source table is empty for a moment while it is filled again, a refresh with that choice empties the table in Opsis too, as a full refresh always did.

### Found on the way, not changed

- A file that is uploaded in the form for a connection, but not saved, stays on the disk. L6 needs that settled, as erasing has to reach every file.

### Docs to update (the user guide, after the review)

- "Connections" and "Datasets": **Files**, **Columns that changed in the source**, **Remove rows that were deleted in the source**. "Refresh": a new column no longer stops an append or a merge. "Salesforce": deleted records.

## v3, L2: raw data, and editing a dataset (waiting for your review)

Each load is kept as the source gave it, and the table is made from that (BUILD_BRIEF_V3 section 4, ADR-049). So a table can be made again with other choices after the import, without the source. It adds one database migration (0018).

### What L2 built

- **Raw data** on a dataset's page: how much is kept, how large it is, each load, and **Make the table again**. New datasets keep the 3 newest loads, or for a table that grows every load since the last full one.
- **Column types** use it: the table is made again without asking the source, and a value that had been emptied comes back.
- **Edit** on a dataset's page: its display name, table, columns, refresh mode, cursor and key. **See what changes** says first whether every row is loaded again, which columns go, and what uses them.
- **`raw.gifts` in SQL:** transforms, SQL Lab and AI agents can read what each load of `gifts` brought.
- **Backups** hold the raw data that each table is made from.

### How L2 was checked

- **The brief's "done when":**
  - Tables from MySQL, PostgreSQL, CSV and Excel were loaded with and without raw data: the same tables, to the last value. Tables were made again without their source (the database table dropped, the file deleted, the script not run), and were the same.
  - "n/a" in a column of whole numbers was emptied, and came back when the column was made text.
  - A table went from replacing to merging with the same name and rows, and its next refresh loaded only what had changed.
- **Cleaning from raw data** was compared with cleaning straight from the source for thousands of random columns with mixed values. The differences that remain are in mixes that no source sends, such as dates among plain numbers, and there the new way loses less.
- **Row-level security:** somebody whom a rule limits cannot read a table's raw data, and sees in a transform of it only what the rule allows. Where the rule cannot be checked, they see nothing.
- **Cost:** 1.5 million rows from PostgreSQL took 4.9 seconds instead of 4.3. One load of raw data took 56 MB beside a table of 48 MB. Making the table again took 1 second.
- **Faults found and fixed on the way:** settings that were changed during a load could have been lost, and a backup could have failed when somebody deleted a dataset meanwhile.
- **Tests:** all 794 backend tests (20 of them new), 320 in the frontend (13 new), 18 of the script container, and the browser tests in all three places (48 at the root, 48 under `/opsis`, 53 in server mode). One new browser test expected one message where the page rightly shows two. It was corrected, and passes in all three places.

### What to look at in the review

- **Your existing datasets keep no raw data** until you choose it: on a dataset's page, or **Keep it for all** on the Datasets page. With 3 loads each, that takes about three times the disk space of the tables.
- Whether the words in the edit form's plan are clear.
- **Not possible yet:** SQL over the raw data of a CSV or Excel file (it is the file itself), and moving a dataset to another connection.

### Found on the way, not changed

- A number as large as 1e300 in a decimal column with fixed places stops a refresh, where other values that do not fit are emptied and counted. It was so before version 3.

### Docs to update (the user guide, after the review)

- "Datasets": **Edit**, **Raw data**, **Keep it for all**, and the new field in the form for a dataset. "Column types": no load from the source any more when raw data is kept. "Transforms" and "SQL Lab": `raw.`. "Backups": what is in them.

## v3, L1: Python scripts (waiting for your review)

A script is a source like any other: it pulls data from an API, a website or another system, and each table that it saves can be a dataset (BUILD_BRIEF_V3 section 3, ADR-046). It adds one database migration (0017), one container, and is off until `FEATURE_SCRIPTS=true`.

### How to run it

Not on your stack, which stays as it is. To try it beside yours, in the folder `.claude/worktrees/v3-lakehouse`, say so and I start a demo of it on a port of its own. Once it runs: **Scripts**, **New script**, choose an example, **Test**, **Save**, **Make a dataset**, **Run now**.

### What L1 built

- **The Scripts page** (admins): the code with an editor that knows Python, keys, packages, a time limit, a test that shows the output and the first 1,000 rows of each table, the tables and their datasets, a schedule, every run with its log, and every version of the code.
- **The container** that runs them, with Python 3.12 and the usual packages. Others are added by name and exact version.
- **Each table is a dataset** whose rows a run replaces, adds to or updates by key. Columns widen and are added as needed, and all tables of a run change together or not at all.
- **Runs** have a lane of their own, so a slow script holds up nothing. They are on the Jobs and Schedules pages, and the transforms that read a table are built after them, once.

### How L1 was checked

- **The brief's "done when":** a script pulls three pages from a test API with a key, runs twice, and has each row once; it runs on its schedule, and a refresh goes through while a slow script runs; the database, Opsis, the computer, the files and the keys of others could not be reached; a search for the key in the log, errors, every answer of the API and the database found nothing; editors and access tokens are refused on all 19 routes.
- **A control:** the same container without its blocked routes refused to run a script, and said that it could reach Opsis.
- **A fault found and fixed:** a column that had only whole numbers lost a later 99.5. See "Types" in ADR-046.
- **Size:** 5 million rows with 8 columns loaded in 6 seconds and were updated by key in 6, with 0.9 GB of memory in the api.
- **A second fault found and fixed:** backups relied on jobs running one after the other, and scripts now run beside them. A backup written while a script changed a table could have been restored without that table's data. The two now wait for each other.
- **Tests:** all 738 backend tests from before and 36 new ones, 18 of the script container itself, 313 in the frontend, 70 of the visual SDK, 16 of the scripts, and the browser tests in all three places (45 at the root, 45 under `/opsis`, 50 in server mode). The first run stopped at one old phone test, because of today's date: the demo data gave exactly "0%" beside a number, and the test read the two as one. The test reads the number alone now, and passes.

### What to look at in the review

- Whether the words on the page and the three examples suit you.
- `SCRIPT_BLOCKED_NETWORKS` on your server: it needs the server's own address. Without it scripts refuse to run there.
- Not tried: the container inside an LXC on Proxmox. It needs the right to set routes in its own network, which Docker normally has there.

### Docs to update (the user guide, after the review)

- A new chapter on scripts; the lists of pages for admins; "Schedules" and "Jobs", where script runs appear; a dataset filled by a script (no schedule of its own, **Full rebuild** runs the script from the beginning); the settings `FEATURE_SCRIPTS` and `SCRIPT_*`.

## v3, L0: plan and proof (waiting for your review)

`BUILD_BRIEF_V3.md` is the plan as you approved it. ADR-045 to ADR-048 hold the main choices. Three trials ran in throwaway containers, nothing of which is left:

- **The server's processor:** everything Opsis needs works on an emulated processor without AVX2, the packages for scripts included. DuckDB 2.0.1 crashes there, as expected. So v3 is built on DuckDB 1.5 (ADR-045).
- **What a script can reach:** a network of its own is not enough. A container on one Docker network reached a published port of a container on another, and the laptop's own ports. With the routes blocked before the script starts, only the internet is left, and the script cannot undo it (ADR-046).
- **Encrypted files** can be queried through the locked connection, but not reliably when PyArrow wrote them: queries with filters fail. DuckDB can write them itself with its `httpfs` extension, which Opsis does not have today. That needs your yes and a trial of its own before L6 (ADR-047).

No code changed in L0. The 738 backend tests passed in this folder before the first change, which is the baseline for everything that follows.

## v2 milestone status

| Milestone | Status |
|---|---|
| V0 Plan | Done, reviewed |
| V1 BYO agent | Done, reviewed; the review's follow-ups done |
| V2 Workspace model and Model view | Done, reviewed (ADR-039 accepted); your stack migrated, no result changed |
| V3 Data prep | Done, reviewed (ADR-040 accepted); no result changed on your stack |
| V4 Slicers | Done, reviewed (ADR-041 accepted); your stack upgraded, no result changed |
| V5 Visual SDK | Done, reviewed (ADR-042 accepted); your stack upgraded, no result changed |
| V6 Mobile | Done, reviewed (ADR-043 accepted); your stack upgraded, the fixed names included, no result changed |
| V7 Export | Done, reviewed (ADR-044 accepted); your stack upgraded, with PDF and PNG, no result changed |

## After V7: version 2.0.1, saving the model (2027-01-02)

A fault found while the candlestick chart was installed on your stack, and fixed at your request.

- **What was wrong:** every save of the model was refused, whatever was changed: on the Model page, as model files, by an agent. Before a save Opsis checked the whole model, the tables it generates itself included. One of those had a label of more than 200 characters, made from a column heading that is a whole note. Dashboards and data were not affected. It is as old as the workspace model (V2).
- **The fix:** a label made from a heading is put on one line and shortened to 200 characters, and a save no longer checks the generated tables that nobody changed, since it does not store them (ADR-039). That second part also covers a source with more than 500 columns and a heading of more than 300 characters, which stopped every save in the same way, and the check of a rule that replaces an inherited one.
- **What stays:** a table with more than 500 columns, or with a heading of more than 300 characters, can be used as it is but not changed on the Model page. The message names it.
- **Tests:** three that failed before the fix (one of them does what was tried on your stack), and all others: 738 in the backend, 307 in the frontend, 70 of the visual SDK, 16 of the scripts, and the browser tests in all three places (43 at the root, 43 under `/opsis`, 48 in server mode).
- **Your stack:** backed up first (`/backups/opsis-20270102-194232.tar`, 16.4 MB, and a copy with the same SHA-256, `3c4abfad...ca1238`, in `C:\Users\prakashm\opsis-backups\pre-2.0.1\`). The backup command keeps the newest seven, so the one from before V2 has left the volume; its copy in `C:\Users\prakashm\opsis-backups\pre-v2\` still has the fingerprint recorded at the time. All results were recorded in `/data/upgrade/results-digest-20270102-084246.json`. Rebuilt from `main` at 0030038; away for 7.8 seconds. "No result changed", neither against that record nor against the one from before V7. The log has no errors.
- **Your model** has no problems now, and can be saved: the model file of the sample share prices was imported, which made version 2 of the model and changed nothing else in it. The sample dashboard uses the kit's measures now: the price of the chosen company, and the average of all four with none chosen, both checked against the file.
- **Going back to 2.0.0:** the image is kept as `opsis/app:pre-2.0.1`, and there is no migration to undo: `docker tag opsis/app:pre-2.0.1 opsis/app:dev`, then `docker compose up -d --no-build --wait api`.

## v2, V7: export (reviewed)

V7 saves a dashboard as a file: an interactive one that works without Opsis and without a network, a PDF, or a picture (BUILD_BRIEF_V2 section 8, on ADR-035). The choices made while building it, and the places it differs from the plan, are in ADR-044, accepted at the review. It adds no database migration. Your stack runs V7 since the upgrade below.

### How to run it

Your stack at http://localhost:8080 runs it. The demo on made-up data that stood beside it for the review is removed.

- **Interactive file:** open **Giving overview (demo)**, choose something in its filters, and press **Export** above the dashboard, then **Export** in the panel. Open the saved file with a double-click, with the network off if you like. It starts with what you had chosen; slicers, bars, tables and **Reset filters** work.
- **A smaller file:** in the panel, **Keep parts as they are now** lists what makes the file large and what can stay as it is.
- **PDF and picture:** the same panel, also **As a phone shows it**.
- **The limit, and interactive files on or off:** the card **Exported files** under **Settings**.
- **Who may export** is set under **Users**, **Export**. That page is there with sign-in only, so not on your laptop. The tests in server mode use it.

On your own stack all three formats work: PDF and PNG were switched on after its upgrade (below).

### What V7 built

- **The interactive file** is one HTML file with a small engine of its own. It holds each tile's numbers for every choice that its slicers, filters and cross-filters allow, and nothing the dashboard could not show. All six kinds of slicers work in it, filters, clicks on charts and tables, highlighting, the levels of dates, sorting, pages, full screen, the phone layout, and imported visuals in the same sandbox. Every tile and page says who exported it, when, and how old the data is.
- **The data in it is yours:** it is read as the person who exports, through the same secured queries as their dashboard. Fixed filters, formulas as text, SQL and the keys of rows are not in it.
- **The Export panel** shows the size as measured, with the limit (25 MB, which an admin can change), warns from 10 MB, and says what makes the file large. Over the limit nothing is made, and parts can be kept as they are now to make it smaller. It also says when row-level security does not apply to you, so that the file has every row.
- **PDF and PNG** come from a service of its own, the renderer: a browser without a screen, in a container without a network, secrets or a disk to write on. A PDF has every page of the dashboard and a picture the one you are on, as on a computer or a phone. What a reader would have to scroll to is drawn smaller, or counted.
- **Who may export:** editors and admins, unless an admin says otherwise for a person or a group. Restricted data is exported only by its owner or an admin. No access tokens, share links or agents.
- **The audit log** has each export: who, which dashboard and version, the format, the rows, the size, the datasets, and what was kept.

### How V7 was checked

- **The brief's "done when":**
  - **A file works offline with its slicers and cross-filtering.** One test opens the same file from disk, without a network, in Chromium, Firefox and WebKit, beside the dashboard in the app. It then does 28 things in all four at once (every kind of slicer and filter, clicks on a bar and in tables, levels of dates, sorting, pages, resets), and after each one every tile has to say the same everywhere. One of the files is opened with the clock 40 days later. Another test exports from a phone and uses the file with fingers, upright and on its side, in both phone browsers.
  - **Somebody with row-level security has only their own data in their file.** In server mode, an editor who may see one region exports, and everything in the file is unpacked and searched: the people of that region are in it, and nobody else, nor the other regions.
  - **A restricted dashboard cannot be exported by somebody who is not allowed:** not by an editor it is shared with, also when the restricted data comes through a transform. Its owner and an admin can.
- **Backend:** 736 pytest tests pass (712 after V6). `ruff check`, `ruff format --check` and `mypy --strict` pass.
- **Frontend:** typecheck, lint and 307 unit tests (212 after V6). The visual SDK's 70 and the scripts' 16 tests pass.
- **The engine against the server:** the same numbers on more than 450 random dashboards, with random tables, relationships, rules, formulas and choices, 80 of them on the final code. 16 are now among the tests of both sides, so a rule that changes on one side only is found.
- **Smoke tests in all three places** (`npm run smoke`): at the root 42 passed (6 skipped), under `/opsis` 42 passed (6 skipped), in server mode 47 passed (1 skipped). New, besides the above: parts that are kept, an imported visual in a file, the limit, who may export and what the audit log says, and PDF and PNG files that are opened and read (pages, sizes, words, colours).
- **The sandbox of imported visuals,** attacked again in all three browsers, now also from inside an exported file: nothing gets out.
- **The renderer on its own:** 10 tests in its container, which also act as a page that got the better of its browser: no network, nothing it can read or change, nothing left for the next page.
- **On a copy of your stack's data** (your backup from before the V6 upgrade):
  - **`results-digest --compare`: "No result changed"**, counting relative dates from 2027-01-02, 2026-12-15 and 2026-07-15.
  - **Your six dashboards,** each exported in every format. The interactive files were compared with the app, tile by tile, as they open, as tables, and after a click in each table: the same numbers everywhere. In some tables the rows came in another order where the sort leaves it open. The files are 1.1 to 1.2 MB, made in less than a second, and open in about a quarter of a second. I also looked at each PDF and picture, which is how the last two faults below were found.
- **The checks did not touch your stack.** The tests, the copy and the demo run in projects of their own. The backup file was only read.
- **Found by these checks and fixed:**
  - A queue of exports could have used up the connections to the database and held up everyone. Now ten may be in line, and those that wait hold none.
  - One senseless message from its browser stopped the renderer. Now it stops only that page.
  - A page that arrived too late could be opened in the turn of the next one, and what was ended after a page was not waited for.
  - The choices in the Export panel were too small for a finger.
  - The picture of a short dashboard had an empty part below it.
  - Single values in line charts could not be seen (the first point under "To report at the review").
- **Not checked:** a real phone, Safari itself (WebKit here is the test browser for Windows), the renderer on Proxmox, and a screen reader.

### To report at the review

- **Single values in line and area charts now have a dot,** in the app too, so some of your charts will look different. A line goes from one value to the next, so a value with none beside it was not drawn at all: only the tooltip and the table told of it, and on paper there is no tooltip. On your own dashboards that concerns one chart above all, which my message for the review names. This is as old as the charts (M4).
- **A phone held sideways did not get V6's phone layout in full:** titles, margins and some buttons stayed those of a computer. Your stack had this fault until its upgrade to V7. Now there is a test for it.
- **Amounts of exactly half a cent are now rounded up everywhere,** in the app too. An average of exactly $955.565 was shown as $955.56 and is now $955.57. The numbers behind it did not change.
- **Differences from the plan** (all in ADR-044): the size is measured and not estimated; "by month when dates are too big" was left out, as keeping the date filter does the same; the renderer runs as root with two rights, so that its browser can run as a user who has none; and its Chromium is the newest at the time the image is built, and not a pinned one.
- **Limits:**
  - A tile whose formula uses text, dates or an unusual conversion always shows what it showed when it was exported, and says so.
  - Distinct counts over very many values are within about 2% in a file, marked with "≈".
  - Rows that a visual's own sort leaves equal, or that it does not sort at all, can come in another order in the file (V4-Q1 is about the same thing in the app).
  - A table in a PDF has the rows of its first page. A picture of a very long page is less sharp, and a PDF is better for it.
  - Large files open slowly on a phone. The panel warns from 10 MB.

### Your stack upgraded to V7 (2027-01-02)

Done at your go-ahead, before the review of V7 itself.

- **The version number** went from 0.1.0 to **2.0.0** with it, as you asked: V7 completes v2, and the number had never been changed. It is at the bottom of the menu, and in the log, backups, exported files and what agents are told. Nothing depends on it: a backup made by 0.1.0 is restored as before (tried). All tests ran again with it: 736 in the backend, 307 in the frontend, 70 of the visual SDK, 16 of the scripts, and the browser tests in all three places (43 at the root, 43 under `/opsis`, 48 in server mode; one is new and checks the number in the menu).
- **Before:** no job was running, and the database was at revision 0016, the one V7 uses. `python -m opsis backup` wrote `/backups/opsis-20270102-173127.tar` (16.3 MB) into your `opsis_backups` volume; a copy with the same SHA-256 (`67f1b679...a39094`) is in `C:\Users\prakashm\opsis-backups\pre-v7\`. `python -m opsis results-digest` then recorded what every dashboard shows on V6, in `/data/upgrade/results-digest-20270102-063136.json`.
- **Rebuilt** from `main` at 8c28d73: `docker compose build api` while V6 kept running, then `docker compose up -d --no-build --wait api`. The image has the same layers as the build that was tested. There was no migration to run, and the stack was away for 8.6 seconds. Only the api and config-check containers were recreated; Postgres and proxytest kept running, and sample-mysql stays stopped, as it was. New is a small empty volume, `opsis_render`, which only the renderer uses. The log has no errors.
- **`results-digest --compare`:** "No result changed" for all 25 results, against that digest, and for the 23 that are also in the one from before V2 (2026-11-28). Kept beside the digests: `results-compared-20270102-063237.json` and `results-compared-v7-with-20261128.json`, each with its `.md`.
- **Opened read-only through the API:** all 6 dashboards, with no warning, and all 21 saved versions. Each dashboard would be an interactive file of 1.1 to 1.2 MB (measured only, nothing was exported). The MCP server answers.
- **PDF and PNG switched on** the same day, at your request. Your `.env` has `FEATURE_STATIC_EXPORT=true` now, and `render` in `COMPOSE_PROFILES`; nothing else in it changed. The renderer's image has the same layers as the tested one. `docker compose up -d --no-build --wait api renderer` started it and restarted the api, and the stack was away for 7.7 seconds. The services are named because your `.env` also has the `sample` profile, and sample-mysql is meant to stay stopped. Checked with a PDF and a phone-size picture of the demo dashboard, which took about a second each and are in your audit log; no result changed. To switch it off again: `FEATURE_STATIC_EXPORT=false`, then `docker compose up -d --no-build api` and `docker compose stop renderer`.
- **Going back to V6:** the V6 image is kept as `opsis/app:pre-v7`, and there is no migration to undo. Tried on a copy restored from a backup and removed afterwards: V7 exported and saved every dashboard there, and V6 then opened all of them, saved them again, and showed the same results.

```
docker tag opsis/app:pre-v7 opsis/app:dev
docker compose up -d --no-build --wait api
```

## v2, V6: Opsis on a phone (reviewed)

V6 makes every dashboard usable on a phone, with fingers, and adds a phone layout to the editor (BUILD_BRIEF_V2 section 7, on ADR-033). The choices made while building it, and the places it differs from the plan, are in ADR-043, accepted at the review. It adds no database migration. Your stack was upgraded to V6 as described below.

### How to run it

Your stack at http://localhost:8080 has it.

- **As a phone:** in Chrome or Edge press F12, then Ctrl+Shift+M, and choose a phone in the list at the top; then reload the page. The mouse is now a finger. Or make the window narrower than half a screen: that gives the phone's layout, with a mouse.
- **Phone layout:** open a dashboard in the editor, and choose it in the toolbar.

A real phone cannot open it: a laptop install answers on this computer only, and has no sign-in. That comes with the server install (Proxmox).

**Pictures to look at,** of the demo dashboard on both phones and the tablet, are in `e2e/screenshots/` after `npm run smoke` (not in git). This review's are in the message that came with it.

### What V6 built

- **Dashboards on a phone:** one column at full width, in reading order. Filters and slicers are a row of buttons at the top that stays in sight. Each says what is selected and opens its choices in a sheet from below, with large controls; the range slider follows the finger. What was tapped in a chart, or is selected where the phone does not show it, comes first in the row, with a cross to remove it.
- **Charts:** a tap shows the tooltip, sliding moves it, and a second tap on the same value filters the other visuals by it. A tap on a tile's title, or two fingers, opens it over the whole screen, with its table, its periods and its selection. Imported visuals do the same without being changed.
- **Names in charts** are all there in a narrow tile, on a computer too. A donut or pie without room beside its slices lists their names and shares next to it or below, and each row works like its slice. Names under bars take a second line or stand at a slant.
- **Phone layout** in the editor: which tiles a phone shows of a page, in what order and how high, by dragging or with buttons, on a phone-shaped preview with the real numbers. Hidden ones are listed beside it, and **Back to automatic** forgets all of it. It is stored as `phone` on an item.
- **What is on the screen loads first,** then the rest, for each page and selection, on computers too.
- **The rest of the app:** a compact header with the menu in a drawer below 1,024 px, a list of dashboards made for thumbs, and sign-in, invitation and share-link pages, and every other page, no wider than the phone. On a phone, View as, emails and sharing are behind one button, **More**. Dashboards are not edited there; the editor's address says so and links to the dashboard.
- **Tablets** keep the grid and the editor, both with fingers: larger controls, sliders, taps on charts, arranging a phone layout.
- **The home screen:** Opsis can be put there as an app of its own (a manifest and icons; nothing is kept for offline).
- **The agent** can read and set the phone layout through the tools it has, and its guide says how.

### How V6 was checked

- **Backend:** 712 pytest tests pass (710 after V5). New: the manifest, the compressed files, `phone` in a spec and through MCP. `ruff check`, `ruff format --check` and `mypy --strict` pass.
- **Frontend:** typecheck, lint and 212 unit tests (176 after V5): the order and heights on a phone, moving and hiding, the words on the buttons, and the names in charts. Those are read from what the chart library draws, for 13 charts in 54 sizes each: every name and share is there, in sight and clear of the others. The main chunk is 1,145 kB (347 kB gzipped).
- **Smoke tests in all three places** (`npm run smoke`): at the root 37 passed (5 skipped), under `/opsis` 37 passed (5 skipped), in server mode 41 passed (1 skipped), 13 to 15 more in each than after V5. Each place now also runs on a phone in two browsers and on a tablet, with fingers only:
  - **The brief's "done when":** the demo dashboard at 390 x 844, at the root and under `/opsis`: filters, all three slicers (the range with a finger on its handle), taps on charts, a table, full screen. Each number is compared with the same question asked of the data directly.
  - A phone layout arranged in the editor, saved, and then shown on a phone; a slicer that is hidden there but still filters; pages; and that what is out of sight waits its turn.
  - An imported visual; the menu; the list; every page of the app no wider than the screen.
  - Every name in a donut and under bars, read from the chart itself on a phone upright and on its side and at three widths on a computer, and a row of the donut's list that shows and selects its slice.
  - In server mode: an invitation, signing in, sharing with a person and by a link from the phone, and that link with its password on another phone.
- **Found by these tests and fixed:**
  - **Sign out** did sign the person out, but left the page they were on in sight until they went somewhere else. This was so on every screen, and before V6: no test had pressed that button. Now one does, on a computer and on a phone. (Your stack has no sign-in, so it was never to be seen there.)
  - A dashboard's tiles were drawn for a width of 1,280 px and then slid into place, each time it was opened on a tablet or a computer.
  - A chart's tooltip vanished when new numbers came just after the tap, which a slow connection would have made common.
  - The **More** sheet could be pushed sideways once a dashboard had public links.
- **The sandbox of imported visuals** was tested again in all three browsers, because its script now also handles fingers: nothing gets out.
- **`results-digest --compare` on a copy of your stack's data** (your backup from before the V5 upgrade): **"No result changed"**, counting relative dates from 2027-01-02, 2026-12-15 and 2026-07-15.
- **On a computer, V5 beside V6** on that copy, in pictures: 17 pages and 3 of the 6 dashboards are the same to the pixel. The other 3 dashboards show the same numbers, with the bars, slices and rows that have no sort in another order (V4-Q1), and one of them has the new capital letters (see below). The editors have their new button.
- **The first visit to a dashboard** downloads 0.5 MB (1.8 MB with V5), and the next one 17 kB.
- **The checks did not touch your stack.** The tests, the copy and the demo run in projects of their own. The backup file was only read.
- **Not checked:** a real phone (see above), Safari on an iPhone itself (WebKit here is the test browser for Windows), and a screen reader on a phone.

### To report at the review

- **Slicers are not tiles on a phone.** They are in the row at the top, with the filters. ADR-033 and the design did not say where they go; as tiles they would be out of sight when the numbers they change are in sight.
- **Two taps to filter by a chart,** not one: the first shows the values. Tables filter with the first tap.
- **Additions you did not ask for:** the app's files are now compressed and kept by the browser, which is most of what a phone waited for; the demo dashboard has slicers (only where the demo is loaded from now on); what is on the screen loads first on computers as well.
- **Two small changes on a computer as well:** a filter without a label of its own is now called "Gift date", with a capital letter as everywhere else, and no longer "gift date"; and the "RLS bypassed" badge stays on one line in a narrow tile.
- **Limits:** two fingers inside an imported visual do nothing (its title opens it), and an imported visual that is drawn with ECharts selects with the first tap.
- **Found after the upgrade, and fixed since:**
  - **Names in narrow charts.** A donut or pie cut its labels, some to "..." with neither the name nor the share, even on the largest slice ("By channel" on the demo dashboard, "Activation by Department" on SF Licenses). A bar chart named only some of its bars. Both are as old as the charts (M4) and happened in narrow tiles on a computer too, so **some charts look different there as well:** a donut in a narrow tile now has a list, and more bars have names, some at a slant. Wide charts are as they were. Where the data has an "Other" of its own, as your departments do, the slice that holds the rest is now called "All others". The tests had read the tooltips and the numbers, not these names. Now they do.
  - **A chart could open full screen by itself.** On a dashboard without filters, the first selection brings the row of them and moves the page down. The browser's click for that tap then pressed what had come under the finger, such as the chart's title.
  - **Titles on a phone:** those of two or three lines touched the top of their tile, and the "RLS bypassed" badge sat a few pixels too low beside them.
  - **A test on the iPhone's browser failed now and then** (2 runs of it during this fix). That was the browser and not Opsis: about one start in ten of Playwright's WebKit for Windows does not draw its first tab or two, even with an empty page (7 of 90 starts). The phone tests now try its tabs before they use them, as the sandbox test of V5 did (none of 158). A real iPhone does not use that build.
- **For the server install:** phones offer the home-screen icon only for an `https://` address.

### Your stack upgraded to V6 (2027-01-02)

Done at your go-ahead, before the review of V6 itself.

- **Before:** no job was running, and the database was at revision 0016, the one V6 uses. `python -m opsis backup` wrote `/backups/opsis-20270102-094935.tar` (16.3 MB) into your `opsis_backups` volume; a copy with the same SHA-256 (`c48f3ce3...e26662`) is in `C:\Users\prakashm\opsis-backups\pre-v6\`. The data files in it are the same as in the backup that V6 was tested on. `python -m opsis results-digest` then recorded what every dashboard shows on V5, in `/data/upgrade/results-digest-20270101-224955.json`.
- **Rebuilt** from `main` at 1b6d58e: `docker compose build api` while V5 kept running, then `docker compose up -d --no-build --wait api`. The image has the same layers as the build that was tested. There was no migration to run, and the stack was away for 16 seconds. Only the api and config-check containers were recreated; Postgres and proxytest kept running, and sample-mysql stays stopped, as it was. The log has no errors.
- **`results-digest --compare`:** "No result changed" for all 25 results, against that digest, and for the 23 that are also in the one from before V2 (2026-11-28). Kept beside the digests: `results-compared-20270101-225148.json` and `results-compared-v6-with-20261128.json`, each with its `.md`.
- **Opened read-only through the API:** all 6 dashboards, with no warning, and all 21 saved versions. The MCP server answers.
- **Your dashboards at phone size,** on a copy restored from that backup and removed afterwards: all 6 open without an error, and nothing is wider than the screen. This is where the cut names were seen.
- **Going back to V5:** the V5 image is kept as `opsis/app:pre-v6`, and there is no migration to undo. First press **Back to automatic** on every page that has a phone layout: V5 still shows such a dashboard, but its editor cannot draw or save it (tried on the copy).

```
docker tag opsis/app:pre-v6 opsis/app:dev
docker compose up -d --no-build --wait api
```

### Your stack updated with the fixed names (2027-01-02)

The same day, with the fix you asked for.

- **Before:** no job was running. `python -m opsis backup` wrote `/backups/opsis-20270102-113826.tar` (16.3 MB) into your `opsis_backups` volume; a copy with the same SHA-256 (`f24ff906...130114`) is in `C:\Users\prakashm\opsis-backups\v6-before-names\`. What every dashboard shows was recorded in `/data/upgrade/results-digest-20270102-003847.json`.
- **Rebuilt** from `main` at 4afc88f, with the same layers as the build that was tested. Only the pages are new: the server's code and packages are the same files, and there is no migration. Your stack was away for 16 seconds. Only the api and config-check containers were recreated, and the log has no errors.
- **`results-digest --compare`:** "No result changed" for all 25 results, and for the 23 that are also in the digest from before V2. Kept beside it: `results-compared-20270102-003953.json` and `results-compared-v6-names-with-20261128.json`, each with its `.md`.
- **Opened read-only through the API:** all 6 dashboards, with no warning, and all 21 saved versions. The MCP server answers.
- **Your charts, counted** on a copy restored from a backup and removed afterwards, 14 of them at each size. Of the names they write, 19 were cut on a phone and 17 on a computer, 26 of these to nothing that can be read. Now it is 2 and 3, all of them the long ids in "Members by Segment" on The Bucket.
- **Going back:** the version before the fix is kept as `opsis/app:v6-before-names`.

```
docker tag opsis/app:v6-before-names opsis/app:dev
docker compose up -d --no-build --wait api
```

## v2, V5: imported visuals and the visual SDK (reviewed)

V5 lets an admin add visuals that Opsis does not come with, written by hand or by an AI, without changing or rebuilding it (BUILD_BRIEF_V2 section 6, on ADR-034). The choices made while building it, and the places it differs from the plan, are in ADR-042, accepted at the review. It adds one database migration (0016). Your stack runs V5 since the upgrade below.

### How to run it

Your stack at http://localhost:8080 has **Visuals** in the menu, and the candlestick chart installed since 2027-01-02, at your request: version 1.0.0, with its made-up share prices as the dataset `stock_prices` and a draft dashboard, **Share prices (sample)**. Clicking a candle and dragging over several were tried there, and no other result changed. Their model file could be imported only after the fix in 2.0.1 (above): since then the dashboard shows prices in dollars, and their average when no company is chosen. The demo on made-up data that stood beside it for the review is removed.

### What V5 built

- **A package format** (`.opsisviz`, a zip): a manifest in the format of the built-in visuals, one file of code, and optionally a style sheet, an icon and sample data (`spec/visual-package.schema.json`, `spec/visual-data.schema.json`). Limits and what is looked for in the code are in `spec/visual-package.rules.json`, which Opsis and the kit's command both read.
- **The sandbox** (`opsis/visuals/`, `frontend/src/visuals/sandbox/`): each imported visual runs in a frame of its own, without an origin, network, cookies, storage or any way to the page around it. It gets the rows of its own tile, after row-level security, and sends back only what the contract allows, checked on arrival. One that crashes, hangs or floods the page shows an error in its tile with Reload, and the dashboard carries on.
- **The Visuals page** (admins, `visuals:manage`): the prompt to give an AI, with your description in it; importing a package, its loose files, or an AI's whole answer pasted as text; the installed versions with who installed them and which dashboards use them; switching off and removing. Installs, upgrades and removals are in the audit log.
- **The playground:** a visual before it is installed, with its sample data or one of your datasets, in any size, light and dark, with its options and with values selected, and a list of what it said and what the sandbox refused. What is wrong can be copied in words for the AI.
- **In dashboards:** imported visuals are in the editor's toolbar with roles, options, filters, slicers, Edit interactions and cross-filtering like the built-in ones, in emails as tables, and on share links. A dashboard keeps the version it was made with until someone presses **Use version ...**.
- **The agent:** `list_visuals` has installed visuals with their hints and a ready-made item; the guide and the assistant know of them. No new tools.
- **The authoring kit** (`sdk/visuals/`): the specification, TypeScript types, a template, `npx opsis-viz validate` and `pack`, and `AUTHORING_PROMPT.md`, which stands on its own.
- **The candlestick chart,** entirely through the kit: open, high, low and close by date, optional volume below, moving averages with periods you choose, colours, zoom by dragging, and selecting days. It puts days together when there is no room for each.

### How V5 was checked

- **Backend:** 710 pytest tests pass (609 after V4). New: `tests/test_visual_package.py` (the check of a package: damaged and lying zips, hostile code against the scan, the frame page) and `tests/test_visuals.py` (upload, install, versions, use, permissions, share links, the agent). `ruff check`, `ruff format --check` and `mypy --strict` pass.
- **Frontend:** typecheck, lint and 176 unit tests (135 after V4). The main chunk is 1,101 kB (332 kB gzipped; 1,088 and 326 kB after V4).
- **The kit:** 70 tests. 63 packages, most with a mistake in them, are checked by the command and by Opsis, and both must say the same.
- **Smoke tests in all three places** (`npm run smoke`): at the root 24 passed (3 skipped), under `/opsis` 24 passed (3 skipped), in server mode 26 passed (1 skipped), seven more in each than after V4:
  - **The brief's first "done when":** the prompt is copied, an answer with mistakes is refused and its problems copied for the AI, a corrected one is tried in the playground, installed, put on a dashboard, and filters a KPI.
  - **The second:** the candlestick package, imported through the page, with share prices, a company slicer and a date slicer; clicking and dragging over candles filters the other visuals; a newer version; switched off; on a share link.
  - **The third:** a package that makes 35 attempts to get out (requests, cookies, storage, the page around it, workers, WebRTC, hints, links under a real mouse, a link that is dropped into its text and more), in Chromium, Firefox and WebKit. All fail, while the same code on an ordinary page gets through, and what a visual may use still works. Nor can it take the page or itself elsewhere.
  - Visuals that throw, never finish, loop for ever, talk without end or leave, side by side on a dashboard that carries on.
- **The sandbox was attacked a second time before this report,** and the first version did not hold in one respect. Ten ways were found to make Firefox, or a Chrome from before version 152, connect to a server. In Firefox a link under the mouse was enough, or dragging something inside the visual. Nothing is sent to that server, but its name alone can carry data. All of them are closed: the frame's script now lets through what it knows to be safe, and no longer only stops what it knows to be unsafe. 46 attacks on the script itself came to nothing, and so did a sweep over every element and about 50,000 function calls in each browser. A last look found two more, for browsers that cannot be tried here: in a Safari that has the new `<model>` element a visual could have sent data out (read in WebKit's source), and a function of the newest Chromium (`afterHTML`) would let a link in once Firefox has it too. Both are closed: what is new in a browser is refused until it is on the list. What was found, and 46 such attacks, are in the browser test now.
- **A real AI was tried:** a small model that runs on this PC (`gemma4:12b`, through Ollama), with the page's own prompt and nothing corrected by hand. An answer takes it 10 to 15 minutes here.
  - **A bar with a target:** accepted at the first answer and drawn right. Installed and put on a dashboard, a click in it filters a KPI and a second click lets go, and a slicer filters it. Only its highlighted part is missing where Edit interactions has Highlight for it.
  - **Three more answers were accepted and drawn, each with a mistake that the playground shows:** a table of the largest donors whose headings stand under each other, a calendar whose squares stand in one line, and the bar with a target, asked for once more, without its bars. So what a small model makes needs a look there before it is installed.
  - **What it got wrong made the check and the prompt better:** role names may have `_`, sample data that miscounts is only a warning, and the prompt now says how to sort rows, how to read highlighted values and what to look at last. The last of these changes came after the tries.
  - A large model (Claude, GPT) was not tried.
- **`results-digest --compare` on a copy of your stack's data** (your backup of 2027-01-01, made just before the V4 upgrade): **"No result changed"** for all 25 results, counting relative dates from 2027-01-01, 2026-12-15 and 2026-07-15. All 1,508 requests of the V4 check, recorded on V4 and sent again to V5, give the same answers, and all 21 saved versions open. Pictures of every dashboard, V4 beside V5, differ only in the order of bars, slices and rows in two of them (V4-Q1).
- **Going back to V4 was tried** on the copy, with a dashboard that uses an imported visual: it needs the migration undone first, because V4 does not start on a V5 database (see "Your stack upgraded to V5" below).
- **The checks did not touch your stack.** The smoke tests and the copy ran in projects of their own, removed afterwards with the copy of your data. The backup file was only read.
- **Not checked:** real Safari on a Mac or an iPhone (WebKit here is the test browser for Windows), and a screen reader on an imported visual (what it offers one is up to its author; the tile's own table view works as for any chart).

### To report at the review

- **In Firefox and Safari, a visual stuck in an endless loop freezes the whole page once.** These browsers run the frame on the page's own thread and give a page no means against it. Opsis remembers it in that browser, and leaves the visual undrawn from the next visit on, until someone presses Reload. In Chrome and Edge only its tile stops. Trying visuals in the playground first is the real protection.
- **A change from the plan:** packages are kept in the metadata database, not in `/data/visual-packages`. So every backup has them, and installing is one transaction.
- **In a Chrome or Edge from before version 152, one way out is open:** a visual that sends its own frame to another server is stopped before anything is asked for, but the browser has connected by then, and the server's name can carry data. Newer versions do not connect, nor does Firefox.
- **Visuals cannot have links or formulas (MathML),** because of what Firefox does with links, nor elements that browsers have only begun to get (`<model>`, `<fencedframe>`). A visual can have buttons that select or show more.
- **Two additions to the brief's contract** ("nothing else"): `host.lib` for ECharts or D3, as decided in V0, and `context.canSelect`, which says whether clicking is on.
- **Found on the way, fixed:** in the editor, selecting a visual whose options were not all set counted as an unsaved change; and the assistant's **Send** looked ready for a moment in which pressing it did nothing. Both were there before V5.
- **I installed two test browsers on this PC without asking:** Firefox and WebKit for Playwright, about 530 MB in its own folder (`%LOCALAPPDATA%\ms-playwright`), separate from any browser you use. The sandbox test needs them, and `npm run smoke` now installs them where they are missing.

### Your stack upgraded to V5 (2027-01-01)

Done at your go-ahead, before the review of V5 itself.

- **Before:** no job was running, and the database was at revision 0015. `python -m opsis backup` wrote `/backups/opsis-20270101-223408.tar` (16.3 MB) into your `opsis_backups` volume; a copy with the same SHA-256 (`f54e55c3...76ce3e`) is in `C:\Users\prakashm\opsis-backups\pre-v5\`. The data files in it are the same as in the backup that V5 was tested on. `python -m opsis results-digest` then recorded what every dashboard shows on V4, in `/data/upgrade/results-digest-20270101-113430.json`.
- **Rebuilt** from `main` at a2bd853: `docker compose build api` while V4 kept running, then `docker compose up -d --no-build --wait api`. The image has the same layers as the build that was tested. Migration 0016 ran at the start, and the stack was away for less than 20 seconds. Only the api and config-check containers were recreated; Postgres and proxytest kept running, and sample-mysql stays stopped, as it was. The log has no errors.
- **`results-digest --compare`:** "No result changed" for all 25 results, against that digest, and for the 23 that are also in the one from before V2 (2026-11-28). Kept beside the digests: `results-compared-20270101-113551.json` and `results-compared-v5-with-20261128.json`, each with its `.md`.
- **Opened read-only through the API:** all 6 dashboards, with no warning, and all 21 saved versions. The Visuals page is there, with nothing installed. The MCP server answers.
- **Going back to V4:** the V4 image is kept as `opsis/app:pre-v5`. V4 does not start on a V5 database, so the migration is undone with the V5 image first, which removes the imported visuals and nothing else (tried on the copy):

```
docker compose stop api
docker compose run --rm --no-deps --entrypoint python api -m alembic downgrade 0015
docker tag opsis/app:pre-v5 opsis/app:dev
docker compose up -d --no-build api
```

## v2, V4: pages, slicers and Edit interactions (reviewed)

V4 adds slicers, pages and Edit interactions (BUILD_BRIEF_V2 section 5, on ADR-033). The choices made while building it, and the places it differs from the plan, are in ADR-041, accepted at the review. It began with the two gaps found at the V3 review. It was paused half-way on the `v4-wip` branch and finished by another model, which checked the earlier work first (see "Checked when the work changed hands"). It adds no database migration. Your stack was upgraded to V4 on 2027-01-01, at your go-ahead (see "Your stack upgraded to V4" below).

### What V4 built

- **The two gaps from V3** (commit 7309ce1): a model proposal by the assistant may change only measures, relationships and the properties of tables and fields, compared before and after, so a rule hidden in a replaced table is refused too. A replacement rule that gives wider access warns wherever it is saved from (the YAML tab, MCP, model files, a restored version) and is audited (`model.rls_replacement_checked`).
- **Slicers** (`dashboards/slicers.py`, `SlicerFrame.tsx`, `slicer/`): tiles of six types: list, dropdown, buttons, a number range, dates (between, relative, before, after) and a hierarchy (periods or text, up to six levels). One slicer filters every visual on its page whose data the model relates to its field, on other tables too, and narrows what other slicers offer. It can reach chosen pages or all of them, and can be shown on several pages with one selection. Options: title, one or several values, Select all, search, Clear, order, direction of the buttons, and what the dashboard opens with.
- **Edit interactions** (the toolbar's button; `interactions.matrix`): select a slicer or a visual, and each other visual shows Filter, Highlight (bar and pie charts) or None, or says that the model does not relate them.
- **Pages:** tabs at the bottom, each with its own grid; add, rename, move and delete them, and move a visual to another page. A slicer of another page that filters this one shows its selection above the page.
- **The address** keeps the page, the filters, what slicers select and what was clicked, so a reload or a link opens the same view, on share links too. Links made before V4 still open.
- **Dashboards as `specVersion` 2** (`spec/dashboard.schema.json`, promoted; `dashboards/upgrade.py`): older ones are upgraded when they are read, and stored versions are never rewritten. Where V4's rule would reach more visuals than v1's did, the upgrade writes v1's answer down, so no number changes.
- **Warnings after a save** for what filters nothing: a filter or slicer that the model relates to nothing, a filter whose visuals are gone. Filters gain "Applies to".
- **The agent:** `list_visuals` has slicers with ready-made examples; `get_dashboard` gives each item's page and what a slicer cannot reach; the guide and the assistant's instructions cover slicers, Edit interactions and pages, and the assistant knows which page is on your screen. No new tools.
- **KPI comparisons** move every date range on the KPI's date field together. v1 moved only the first, and compared with the wrong days when a dashboard had two.

### Checked when the work changed hands

All 573 backend tests and 78 frontend tests of the earlier work passed. Reading its server code against the list of choices found four things, now fixed and tested:

- A date slicer whose mode had changed kept filtering by an end that it no longer shows, and a malformed date in a link would have made every visual fail.
- A KPI's comparison moved a date range but not separate periods picked beside it (January and March), so it compared unlike days. It now shows no comparison then.
- A hierarchy slicer asked for a path that does not fit its levels offered every value instead of refusing.
- The upgrade's description promised more than it does: two cases cannot be written down and are reported in the editor instead (ADR-041).

**One choice changed:** Select all, then unticking some values, is now kept as "all but these". Keeping the list of the rest made links longer than proxies accept, and left out values that a later refresh brings. The other choices stand.

### How V4 was checked

- **Backend:** 609 pytest tests pass (456 after V3). New: `tests/test_interactions.py` (the model relates a field to a query exactly when the compiler accepts it, on random models; every kind of selection as conditions; scope, shared selections, Edit interactions; the upgrade asks the same queries as v1 did; what a spec is refused and warned about) and `tests/test_slicers.py` (real queries against SQL: a date and a list slicer filtering visuals of two tables with one visual left out, every kind of slicer, what slicers offer and to whom, highlighting, restricted tables, emails). `ruff check`, `ruff format --check` and `mypy --strict` pass.
- **Frontend:** typecheck, lint and 135 unit tests (77 after V3). The main chunk is 1,088 kB (326 kB gzipped; 1,039 and 311 kB after V3).
- **Smoke tests in all three places** (`npm run smoke`): at the root 17 passed (3 skipped), under `/opsis` 17 passed (3 skipped), in server mode 19 passed (1 skipped), two more in each than after V3. `e2e/tests/slicers.spec.ts` is new: the brief's "done when" (a date and a list slicer filter visuals of two related tables, one visual set to None stays, a reload keeps it all), then every type of slicer, highlighting, a slicer on two pages with one selection, Undo, and the same view on a share link. `mcp.spec.ts` gains an agent adding a slicer to the dashboard that is open in the editor. The dashboards of specVersion 1 in `smoke.spec.ts` still save and open.
- **`results-digest --compare` on a copy of your stack's data:** your backup of 2026-12-15 restored into a scratch Compose project, its digest recorded with the V3 image your stack ran then, and compared with V4: **"No result changed"** for all 25 results of your 6 dashboards, counting relative dates from 2027-01-01, 2026-12-15 and 2026-07-15 (a new financial year). Three of your KPIs compare with the previous year, so the change to comparisons is covered.
- **Beyond the digest,** which opens each dashboard as it starts: 1,508 requests (every dashboard, draft and published, with other dates, filter values and clicks) recorded on V3 and sent again to V4: no answer differs. All 21 saved versions of your dashboards open as specVersion 2, valid, with no warning. Pictures of every dashboard in light and dark, V3 beside V4, show the same numbers.
- **Not checked:** slicers with a screen reader, and on a phone (V6 builds the phone layout).
- **The checks did not touch your stack:** the smoke tests and the copy ran in projects of their own, removed afterwards with the copy of your data. The backup file was only read.

### To report at the review

- **A security bug in V3, fixed:** the roles of a replacement rule were read from the wrong key, so an editor could change whom an admin's rule applies to, with no admin check and no entry in the audit log (commit 7309ce1). Your stack had it until the upgrade below.
- **Another, fixed:** an unsaved dashboard could filter by a field of a restricted dataset its editor may not use, and the totals gave its values away.
- **Bars, slices and rows in "Default order"** can change places between two runs, in V3 as well (V4-Q1 under "Questions for review").

### Your stack upgraded to V4 (2027-01-01)

Done at your go-ahead, before the review of V4 itself.

- **Before:** no job was running, and the database was at revision 0015. `python -m opsis backup` wrote `/backups/opsis-20270101-162110.tar` (16.3 MB) into your `opsis_backups` volume; a copy with the same SHA-256 (`61b43e07...a9c32d`) is in `C:\Users\prakashm\opsis-backups\pre-v4\`, beside the one of 2026-12-15. The data files in the two are the same, so your data is what V4 was tested on. `python -m opsis results-digest` then recorded what every dashboard shows on V3, in `/data/upgrade/results-digest-20270101-052126.json`.
- **Rebuilt** from `main` at ca89cc7: `docker compose build api`, then `docker compose up -d --no-build --wait api`. The image has the same layers as the build that was tested. Only the api and config-check containers were recreated; Postgres and proxytest kept running, and sample-mysql stays stopped, as it was. No database migration ran. The api was healthy within 11 seconds and its log has no errors.
- **`results-digest --compare`:** "No result changed" for all 25 results, against that digest, and for the 23 that are also in the one from before V2 (2026-11-28). Kept beside the digests: `results-compared-20270101-052251.json` and `results-compared-v4-with-20261128.json`, each with its `.md`.
- **Opened read-only through the API:** all 6 dashboards, with no warning, and all 21 saved versions, as specVersion 2. The MCP server answers and offers slicers.
- **Going back to V3:** there is no database migration to undo, and the V3 image is kept as `opsis/app:pre-v4`: `docker tag opsis/app:pre-v4 opsis/app:dev`, then `docker compose up -d --no-build api`. Tried on the copy: V3 opens a dashboard that V4 has saved and its visuals work (a slicer shows an error in its tile), but refuses to save it until you restore a version from before V4 in its **History**, which works.

## v2, V3: data prep (reviewed)

V3 adds the Table view, transforms (datasets made in SQL, step by step), SQL Lab, lineage and the agent's help with SQL, with row-level security and restrictions carried through transforms (R3 to R6 of ADR-032). It began with the two follow-ups agreed at the V2 review. The choices made while building it are in ADR-040, accepted at the review. Your stack was rebuilt with V3 on 2026-12-03, outside the checks (see "Your stack and V3" below).

### The V2 review's follow-ups

- **The assistant proposes model changes** (`propose_model_change`, `services/model_proposals.py`): in the dashboard editor's Assistant tab it may propose a measure, a relationship, or a table's or field's label, description, format or hidden setting. Opsis checks the proposal as a save would and shows a card in the conversation with what it changes, **Apply** and **Discard**. Nothing changes until Apply, which saves a model version authored by the assistant, with "Proposed by the assistant:" and its summary as the note. A proposal that adds a problem or changes nothing is not kept, one overtaken by a later save can only be discarded, and only the person it was proposed to sees it. MCP clients do not get the tool: they save with `patch_workspace_model`, as before. A version by the assistant now reads "Assistant for <person>".
- **The v1 history link** (V2-Q2) on each table's page (`/models/<table>`): the table's versions from before the workspace model, read only, with no restore.

### What V3 built

- **The Table view** (`services/table_view.py`, `components/table/`): on each dataset's page, a grid that reads its rows a page at a time from the server as it scrolls, sorts, filters each column (`vic`, `=VIC`, `^V`, `>100`, `<=2026-06-30`, `empty`, `not empty`, true or false) and searches every column. A column's profile (type, empty values, distinct values, lowest, highest, a distribution chart, the most common values, what the last refresh stored as empty) and its quick actions: rename, change type, hide, remove columns, split, trim spaces, replace values, fill empty values. Each quick action writes a transform step as SQL you can edit; on a dataset's page it starts a new transform. All of it reads only the person's rows.
- **Transforms** (`opsis/transforms/`, `services/transforms.py`, migration 0015, `spec/transform.schema.json`): a dataset of another kind, made of ordered steps that read `prev`, or of one query. The editor (`/transforms/<id>`, and **New transform** on the Datasets page) names, switches off, moves and previews steps (the first 100 rows and the row count), in Monaco with suggestions of tables, columns and `prev`'s columns, and has tabs for the agent, the built rows (the Table view), versions (diff and restore), builds, lineage and who may use it. A save checks every step and refuses loops; a step that cannot bind is reported at its line and column before anything builds.
- **Builds and chains:** a build is a job (`transform.build`) on the locked connection, within `TRANSFORM_TIMEOUT_SECONDS` and `TRANSFORM_MEMORY_LIMIT_MB`. A refresh or build that changes a dataset rebuilds every transform downstream, once each and in dependency order, as one chain that the Jobs page shows together. A failed build names its step and shows its SQL and DuckDB's message at the place in that step (the message only to people who may see every row it read).
- **Security, R3 to R6** (`transforms/lineage.py`, `services/replacements.py`, `services/access.py`): a transform's table carries its inputs' rules wherever they can still be checked row by row (worked out per build, the rules read live). Where one cannot be carried, the people it applies to see no rows until a replacement is written. For a transform's table, the Model view lists "Rules from what it reads", why a rule does not carry, and a form for a replacement whose "Check who would see what" names anyone who would see more than their own rows of the inputs, before it is saved. Replacements are audited and go stale when the input's rules change ("Confirm it"). A transform that reads restricted datasets is restricted to the people on every list, unless an admin lifts that; sharing and publishing check a dashboard that reads a transform against its inputs. Builds read everything; previews and SQL Lab read only the person's rows. Every query, the app's own too, now runs on the locked DuckDB connection (gate 4).
- **SQL Lab** (`/sql-lab`, `services/sql_lab.py`): read-only SQL for editors and admins, run as the person, up to 1,000 rows back, in Monaco with suggestions and Ctrl+Enter, with the person's history (Forget), Ask the agent, and Save as transform. `FEATURE_SQL_LAB` is on locally and off on a server unless set.
- **Ask the agent** (`assistant/sql_helper.py`, `POST /api/assistant/sql`): in SQL Lab and in each transform step it writes, fixes or explains SQL. It tries its drafts on the person's own rows and shows what it tried, then proposes SQL with a preview; **Use this SQL** puts it in the editor. Nothing is saved without the person.
- **Lineage** (`/lineage`, `/api/lineage`): connections, datasets, transforms, model tables and dashboards and what reads what, on a React Flow canvas with kinds to show or hide; a card opens its page.
- **MCP:** `list_transforms`, `get_transform`, `create_transform`, `patch_transform`, `preview_transform_step`, `run_sql` (behind `FEATURE_SQL_LAB`) and `get_lineage`. The in-app assistant gets the ones that read, and creates or changes no transform.

### How V3 was checked

- **Backend:** 456 pytest tests pass (425 after V2). New: `tests/test_transforms.py` (17: a transform saved, built, read, versioned and restored; saves refused at the place they fail; a refresh rebuilding everything downstream once, in order, as one chain; a failed build's step, and who sees its details; every row of the R3 table in `V2_DESIGN.md` 3.2; self-joins and unions; a rule reaching an input through a relationship, and rules edited after a build; replacements checked, audited, warned about and going stale; restriction inheritance, the admin waiver, and sharing through a transform; previews and SQL Lab as the person; SQL Lab off on a server; the Table view; lineage; the MCP tools; the assistant reading transforms and saving none; and the brief's "done when": a transform joining `a_codes` with another table, cleaning a column and adding a calculated column, made by quick actions and the agent, rebuilt when its source refreshes), `tests/test_transform_gates.py` (9: every hostile query of `V2_DESIGN.md` 3.3 and 3.5, sent to each gate on its own; the messages; names and `prev`; the SQL transforms need; every quick action; typed values as literals) and `tests/test_model_proposals.py` (5: a proposal changes nothing until it is applied as the assistant's version; proposals that add problems or change nothing; one overtaken by a save; who sees it, and MCP cannot propose; the v1 history). `ruff check`, `ruff format --check` and `mypy --strict` pass.
- **Frontend:** typecheck, lint and 77 unit tests (60 after V2; new for filters typed in a header, sorting and filtering rows already loaded, steps, SQL suggestions, chains of jobs, the agent's events, lineage, and authors), and the production build. The main chunk is 1,039 kB (311 kB gzipped; 962 and 289 kB after V2). The SQL editor shares the lazy Monaco chunks, and the Lineage canvas shares the Model view's lazy chunk (React Flow and dagre, 294 kB).
- **Found while checking, and fixed:** the column profile's chart had pulled ECharts (562 kB) into the main chunk, and the Lineage page dagre: the main chunk was 1,650 kB until both were loaded lazily again. A step's preview could show the result of an earlier preview that came back after a newer one; now only the newest one asked for is shown.
- **Smoke tests in all three places** (`npm run smoke`): at the root 15 passed (3 skipped), under `/opsis` 15 passed (3 skipped), in server mode 17 passed (1 skipped), two more in each than after V2. New: `e2e/tests/transforms.spec.ts` filters, sorts and profiles a codes dataset (typed with stray spaces) in the Table view; Trim spaces starts a transform, which is created and built; a step joins the gifts to `prev`, the agent adds a calculated column (the amount with GST), and the save builds version 2 (all 4 gifts, as only trimmed codes join); Versions shows both steps added; a second transform reads the first, and a refresh of the codes rebuilds both as one chain of 3 jobs on the Jobs page; Lineage shows them and opens one; SQL Lab runs a query, keeps it in History, has the agent explain it, and saves it as a transform. `assistant.spec.ts` gains the proposed model change (nothing saved until Apply, then a version by the assistant) and `model-warnings.spec.ts` the v1 history link. The fake model answers the SQL helper too, and SQL Lab is on in the server-mode test stack (`compose.servertest.yml`), so all three runs cover it.
- **The tests did not touch your stack:** every Compose command they run names a test project of its own, and the guard refuses `opsis` (ADR-037). Your stack was rebuilt meanwhile by something else: see below.

### Your stack and V3

**Rebuilt with V3 on 2026-12-03 at 12:58 (Melbourne time), while the checks above ran, but not by them.** A `docker compose` build in your project `opsis` (the image is labelled with that project) made `opsis/app:dev` from this folder, with this V3 code, and recreated the api. As it started, the api ran migration 0015 (new tables and columns only, for transforms and their versions, job chains, SQL Lab history and the assistant's proposals; no data changed) and came up healthy, with no errors in its log. SQL Lab is on, as your stack runs in local mode.

- **`results-digest --compare /data/upgrade/results-digest-20261128-040111.json`, run on 2026-12-15 for the review:** "No result changed." Of 25 results, the 23 that were there before are the same, and 2 are new since (the two visuals of The Bucket, made on 2026-12-01); none is missing and none fails. The comparison is kept beside the first file: `/data/upgrade/results-compared-20261215-105214.json` and its `.md`.
- **Backed up again on 2026-12-15, before V4:** `python -m opsis backup` in your api container wrote `/backups/opsis-20261215-221143.tar` (16.3 MB, database revision 0015) into your `opsis_backups` volume; a copy with the same SHA-256 (`532f3632...8717c7`) is in `C:\Users\prakashm\opsis-backups\pre-v4\`. The image your stack runs is kept as `opsis/app:pre-v4` (`3df08edff069`), so a rebuild does not lose it.
- **Going back to V2:** the V2 image is no longer on disk, and the rollback steps under V2 restore the backup from before V2. Going back to V2 itself would mean migrating the database down to 0014 with the V3 image (0015's downgrade removes only what V3 added, including any transforms, SQL Lab history and proposals made since), then building commit 729b6c9 and starting it. Those steps have not been tried.

## v2, V2: workspace model and Model view (reviewed)

One workspace model replaces the models per dataset: tables, and relationships between them, as in Power BI. Row-level security now travels through relationships (rule R2 of ADR-032). The choices made while building it are in ADR-039, accepted at the V2 review. Your stack is migrated at the review's go-ahead (see "Your stack migrated to V2" below).

### Step 1: the upgrade check (ADR-038)

V2's first step, alone, as ADR-031 and the V0 review ask: nothing the app does changes, and the migration waits until you have seen this report on your stack and approved it.

- **`python -m opsis results-digest`** runs every item of every dashboard, draft and published, at its default filters: as an admin, as every active person on the versions they can open, and as every live share link (published only, never exempt). It keeps a hash of each result with its row count and measure totals, then runs each item again as it will be once row-level security travels through relationships (R2). It prints and saves the report: who will see fewer rows, in which items and how (rows and totals, now and after); for each viewer, each table that loses rows and whose rules do it; loops to resolve before the migration; items that cannot be shown now either; and the relationships the migration will make, active or not. The files go to `/data/upgrade/` in the api container (or `--out`). It changes nothing.
- **`--compare <file>`** runs again, counting relative dates from the day of the file, and lists every result that changed since, with who saw it and whether the report predicted it. Run after the migration, it is the check that every dashboard renders unchanged apart from the predicted changes.
- **The R2 simulation** (`semantic/relationships.py`): the relationships the migration will make from the v1 joins (the planned migration's rules, and a test that they agree), and a scan that applies R2 through the active ones: transitive, empty and unmatched keys hidden, no access check on a table read only to filter. The compiler takes it through an optional `scan` hook whose default is v1's behaviour (`compile_query`, `queries.execute`, `dashboards.data_for_spec`), so dashboards, previews and MCP are unchanged.
- **Agreed at the review:** the check covers every active person and live share link, not only people with attributes, as a rule can also use the role or the email; and a loop of joins is refused when a rule is on the loop or reachable from it (V2-Q1).

### How step 1 was checked

- **Backend:** 396 pytest tests pass (380 before). The 16 new ones are in `tests/test_results_digest.py`: the relationships agree with the planned migration's (the demo models and four more cases); loops; the six v1 join patterns on real data (direct, two steps, inner, `one_to_many` declared, a restricted dataset in between, two ways to one dataset), each with the rows a person sees now and after, checked against SQL on the source; admins exempt, share links never; who is checked on drafts and on published versions; the command, `--compare`, and that no table, audit row or link's view count changes; the comparison report. `ruff check`, `ruff format --check` and `mypy --strict` pass. The new tests were run again on the final files after two typing fixes.
- **Frontend:** no frontend file changed.
- **Smoke tests in all three places,** as the step touches the query path every dashboard uses (the default scan is v1's): at the root 12 passed (3 skipped), under `/opsis` 12 passed (3 skipped), in server mode 14 passed (1 skipped), as before.
- **Your stack was not touched:** the same five containers, start times and images before and after, and no test env file left.

### The report on your stack (2026-11-28, after the review)

- **Rebuilt** at your go-ahead: `docker compose up -d --build` in your project `opsis`, on commit 9ed0670. The api and config-check containers were recreated; Postgres and proxytest kept running; sample-mysql, stopped for the 43 hours before, started again. No database migration ran (step 1 adds none).
- **`python -m opsis results-digest`:** "Nobody will see fewer rows. Every result stays the same." It checked 5 dashboards: 23 items that show data, in 4 versions (Test1's draft has none), as an admin. Your stack has no other people and no share links (local mode, the one built-in admin), so the admin is everyone there is to check. No loop to resolve, and no item that cannot be shown now. The migration will make three relationships, all active: gifts (donor_id) to donors (id), demo_donors (state_code) to demo_regions (code), demo_gifts (donor_id) to demo_donors (donor_id).
- **Kept:** `/data/upgrade/results-digest-20261128-040111.json` (the digest, for `--compare` after the migration) and the report beside it (`.md`), in the api container's data volume (`opsis_opsisdata`), which a rebuild keeps.
- **The three old worktrees** under `.claude/worktrees` held nothing uncommitted or unpushed (each branch was pushed and merged into main), so they were removed with `git worktree remove` and their local branches deleted. The branches on origin are kept.

### Steps 2 to 8: what was built

- **The workspace model, stored** (`semantic/workspace.py`, `services/workspace_model.py`, migration 0014): one document (the tables someone wrote, and relationships keyed by id) and an immutable version per save, with its author and note. A dataset with data and no table entry is a starter table, generated from its columns. People read and change only the tables they may use; the rest is kept as it is. A save takes a whole document (`PUT`) or JSON Patch (`PATCH`); a stale `baseVersion` is applied anyway when nobody changed the same places since, and refused with 409 otherwise. A save is refused only for problems it adds. Versions, diff, and restore as a new version. The Model view's layout is saved beside the model, not versioned. `spec/workspace-model.schema.json` and the v2 `spec/semantic-query.schema.json` were promoted from the drafts.
- **The migration** (0014, metadata only): edited v1 models become tables, starter ones stay implicit, and each v1 join becomes a relationship by the planned rules (`many_to_one` and `one_to_one` active, `one_to_many` turned round and inactive, a join declared on both sides kept once). The model starts at version 1, "Migrated from the v1 models". The v1 tables are kept as they were.
- **The compiler over relationships** (`semantic/compiler.py`, `semantic/relationships.py`, `semantic/security.py`): fields of any table that the measures' table reaches along active many-to-one relationships, any number of steps (the shortest path wins, two as short are an error that names both, never through a restricted table, and after a left join the rest stay left); filters through relationships as semi-joins in their filter direction (`crossFilter: both` included); measures of several tables in one query; a measure's `relationship`, which may be inactive (Power BI's USERELATIONSHIP); `{table.measure}` in formulas. Every read applies R1 and R2: queries, dashboards, previews, profiles, filter options, the data quality report and the samples MCP returns. A loop that a rule could travel round is refused.
- **Every caller moved to the workspace model:** dashboards, previews, profiles, filter options, the data quality report, model warnings (one per relationship), model files (`models/<table>.yml` and `models/workspace-model.yml`; v1 files still import, their joins as relationships), the demo data, dataset deletion (its table and relationships leave the model, as a version by the system), backups, and `results-digest` (it now runs queries as the app does, and `--compare` also lists predicted changes that did not happen). The v1 routes and MCP tools for one table are a view of the workspace model.
- **REST:** `/api/model` (GET, PUT, PATCH, `/validate`, `/layout`, `/versions`, `/diff`, `/versions/{n}/restore`, `/export`, `/key-check`, `/suggestions`, `/date-table`).
- **MCP:** `get_workspace_model`, `patch_workspace_model`, `validate_workspace_model` and `suggest_relationships`, and the guide. The in-app assistant reads the model and may suggest relationships, but does not get `patch_workspace_model`.
- **Help with relationships** (`services/model_suggestions.py`): a key check for a dragged pair (which side is the one side, the cardinality, and active unless it would make two equally short paths or close a refused loop), and suggestions from names, types and value overlap, each with a confidence and the evidence, read as the person.
- **Date tables** (`connectors/date`, `services/date_table.py`): a built-in date connector, and "Generate a date table": from the start of the financial year of the earliest date in the model to the end of the next one, with financial-year columns from the workspace calendar, refreshed daily, marked as the model's date table, and relationships from date columns offered.
- **The Model view** (`/model`, "Model" in the navigation): a canvas of table cards (keys and related fields always shown; date table, restricted, hidden and starter badges; collapse to the keys), relationships drawn with 1 and *, arrows in the filter direction, dashed when inactive. Drag a field onto a field of another table, check the keys and confirm in a side panel with the guessed settings; edit and remove; Auto layout (dagre) and saved positions. A table panel (label, description, hidden, date table, the fields' settings, and measures with a form for aggregations and arithmetic over measures, including "Through relationship"); a list of the relationships; a YAML tab (Monaco, Check, Save, a note when the model changed meanwhile, download); History (the changes against the version before, restore); Suggest relationships; Generate a date table; "Add a relationship" for keyboard users. The per-table pages stay at `/models` as "Model tables".

### How V2 was checked

- **Backend:** 425 pytest tests pass (396 after step 1). New: `tests/test_row_security.py` (9, the R2 tests of `V2_DESIGN.md` section 3.5: a direct rule, two steps, `securityFilter: both`, inactive relationships, admins and share links, previews and MCP samples and filter options, a restricted table whose rules still filter what is related to it, loops, and a rule on a date table), `tests/test_workspace_model.py` (8: the migration on the demo models and the v1 join patterns, against the app's own conversion, the planned rules and the schema, and the data step on a database at revision 0013), `tests/test_relationships.py` (5: fields of two tables with left and inner joins, keys of two columns, a measure on an inactive relationship, filters one way and both ways, two steps, each against hand-written SQL), `tests/test_relationship_help.py` (5: the date connector, a dragged pair guessed from its keys, suggestions read as the person, the agent getting suggestions and applying nothing, a date table generated and offered), and changes in the existing tests where v1 behaviour moved (MCP, model files, model warnings, queries, the semantic layer, the drafts). `ruff check`, `ruff format --check` and `mypy --strict` pass.
- **Frontend:** typecheck, lint, 60 unit tests (8 new, for the canvas's cards, layout and edges) and the production build. The canvas is a 304 kB chunk loaded only on the Model page; the main chunk is 962 kB (289 kB gzipped).
- **Smoke tests in all three places** (`npm run smoke`): at the root 13 passed (3 skipped), under `/opsis` 13 passed (3 skipped), in server mode 15 passed (1 skipped), one more in each than after step 1. New: `e2e/tests/model-view.spec.ts` drags gifts.donor_id onto donors.id on the canvas, sees the key check name the many side, adds the relationship, builds a table visual on the gifts dataset with the donors' region and the gifts' total (VIC 700, NSW 300), saves it, and edits a table's label in the YAML tab, which the canvas then shows. `e2e/tests/model-warnings.spec.ts` now expects one warning (the repeated key) instead of two, and checks that the lookup's rule filters the gifts for someone it applies to.
- **Found by the smoke test and fixed:** "Saved as version N." never showed on the YAML tab, because the editor reported the saved text as an edit.
- **Benchmark, 10 million rows** (`node scripts/benchmark.mjs --rows 10000000 --rule`, run twice in its own test stack on the laptop M8 used; `--rule` is new):
  - **Without a rule, as in M8:** a typical dashboard opens in 486 ms cold and 71 ms warm (M8: 492 and 81 ms), 426 ms after a filter change and 87 ms warm again; single queries take 55 to 398 ms cold and 10 to 13 ms warm; ingestion 31.3 s (325,000 rows/s). The first run was slower cold (the dashboard in 609 ms, the join query 463 ms against M8's 296 ms), the second was not, and the SQL without a rule has v1's shape, so that was variation between runs.
  - **With a rule on donors that applies to admins too** (`tier <> 'lapsed'`: 7.5 of the 10 million gifts are visible, each read through its donor): the dashboard opens in 1.11 s cold and 96 ms warm, 1.09 s after a filter change and 82 ms warm again; single queries take 165 to 488 ms cold and 11 to 15 ms warm. R2 about doubles a dashboard's cold time (an `EXISTS` on 200,000 donors for 10 million gifts) and leaves warm times as they were. **The brief's target, under 1.5 s warm on 10 million rows, is met with and without the rule.**
  - **Ten uncached queries at once** finished in 3.0 and 3.7 s while `/healthz` answered in a median of 9 and 19 ms. Peak api memory: 1,529 MB during the queries and the burst without the rule, 714 and 749 MB during the pass with the rule (which has no burst). M8 measured 422 MB and M3.5 1,138 MB (on 5 million rows): the peak depends on how the queries overlap, up to four at once with 1 GB each (`QUERY_MAX_CONCURRENT`, `QUERY_MEMORY_LIMIT_MB`).
- **Your stack was not touched:** no test reached the project `opsis` or port 8080 (ADR-037).

### Your stack migrated to V2 (2026-11-28, after the review)

In the order you set at the review.

1. **Backed up:** `python -m opsis backup` in your api container wrote `/backups/opsis-20261128-232820.tar` (1.7 MB: the database at revision 0013, the uploads, and the current snapshot of each of the 10 datasets) into your `opsis_backups` volume. A copy is in `C:\Users\prakashm\opsis-backups\pre-v2\` (the same SHA-256, `af4a7356...804363e`), out of reach of `BACKUP_RETENTION` and of `docker compose down -v`. The image your stack ran is kept as `opsis/app:pre-v2` (`e06c280134bf`, built from commit 9ed0670).
2. **The backup restores:** restored into a scratch Compose project of its own (`opsis-restore`, port 18084 on 127.0.0.1, its own env file with fresh secrets, set up through `scripts/test-stack.mjs` and its guard) on the pre-V2 image, it started (`/healthz` ok). Its database matched yours on every count: revision 0013; 5 dashboards, 17 dashboard versions, 10 datasets, 13 snapshots, 9 connections, 9 models, 15 model versions, 1 user, 1,029 audit rows; the same dashboard titles and dataset names. The app listed the same 5 dashboards as yours, and `results-digest --compare` against your saved digest said "No result changed", so every item shows the same results from the restored files. Then the project was removed, data and all; your containers kept their images and start times.
3. **The rollback steps,** written down before the migration. They put your stack back as it was at the backup (2026-11-28 23:28 Melbourne time); anything changed in Opsis after that is lost. In PowerShell, in `C:\Users\prakashm\Projects\opsis`:
   1. Stop the api: `docker compose stop api` (and `worker`, if you run it).
   2. Point your stack at the image from before: `docker tag opsis/app:pre-v2 opsis/app:dev`
   3. Copy the backup into the volume, in case it has gone from there (copying it again is harmless): `docker cp C:\Users\prakashm\opsis-backups\pre-v2\opsis-20261128-232820.tar opsis-api-1:/backups/`
   4. Restore it with that image: `docker compose run --rm --no-deps api restore /backups/opsis-20261128-232820.tar --yes`. It replaces the database and the data folder's uploads and datasets; the current ones are moved to `/data/before-restore-<time>` in the data volume, not deleted.
   5. Start the stack without building: `docker compose up -d --no-build`. The api is recreated on the old image, and the database is already at its revision (0013).
   6. Check: `docker compose exec api python -m opsis results-digest --compare /data/upgrade/results-digest-20261128-040111.json` should say "No result changed."

   `ENCRYPTION_KEY` stays as it is in your `.env` (a backup does not hold it, and the migration does not change it). After a rollback, `docker compose up -d --build` would build V2 again from this folder and migrate again: build only from the version you want.

4. **Rebuilt with V2:** `docker compose up -d --build` in your project `opsis`, on commit e8cb243 (V2, 94d5fcb, and the review's notes). The api and config-check containers were recreated on the new image (`48d8336c3d99`); Postgres, sample-mysql and proxytest kept running. As it started, the api ran the migration from 0013 to 0014 and came up healthy. The workspace model is at version 1 with the 10 tables and the three relationships the report predicted, all active: gifts (donor_id) to donors (id), demo_donors (state_code) to demo_regions (code), demo_gifts (donor_id) to demo_donors (donor_id).
5. **`results-digest --compare /data/upgrade/results-digest-20261128-040111.json`:** "No result changed." All 23 results (5 dashboards, in the 4 versions with items that show data, as the admin, the only person on your stack) are the same as before and as the report predicted; none is missing and none fails. The comparison is kept beside the first file: `/data/upgrade/results-compared-20261128-123354.json` and its `.md`.

## v2, V1: bring your own agent

People bring their own Anthropic or OpenAI keys, and the workspace's Claude key is only for people an admin allows. The decisions are in ADR-036, accepted at the review. Built:

- **Account page, "AI providers":** add, test, rename and delete Anthropic and OpenAI keys, several per person, each with an optional default model. Only the provider, a name and the last four characters are ever shown. **Test** asks the provider for the key's models (free) and shows the provider's own message when it refuses the key; a new key is tested as soon as it is added. When you edit a key, its default-model field offers the key's own list of models. Below the keys: your assistant use per key and provider (requests and tokens, in all and over the last 30 days).
- **Users page, "AI assistant" tab (admins, with sign-in):** "May use the workspace key" per person and per group, off for everyone by default (a person's own setting wins, then a "no" on any of their groups); each person's result and which providers they have keys for, never the keys; and "Personal API keys" on or off for the whole workspace.
- **The assistant panel:** a provider picker listing only what you may use (your own keys, the workspace key if allowed, Ollama if on) and, for your own keys, a model field offering the key's own list. The choice is remembered per person. With nothing to use, the panel explains how to get something, with a link to the Account page. When what you chose is taken away, you are asked to choose again rather than moved to something else, and a running request stops at its next step.
- **The OpenAI provider:** the official `openai` SDK (Apache-2.0) and its Responses API, with tool calling and streaming, sharing the tool loop, budgets, undo and history with Claude and Ollama. Claude on a person's own key gets the options its model takes.
- **Usage** per request in a new `assistant_usage` table and in the `assistant.request` audit row, which now says whose key answered (own, with the key's id and name; the workspace's; or Ollama). No key and none of the person's words in any log line or audit row.
- **Security:** keys are encrypted with `ENCRYPTION_KEY` and decrypted only inside the backend, for their owner's requests, Test and model list; a key is never in a response, a log line or an audit row (a test searches for both test keys everywhere); deactivating someone deletes their keys (Opsis deactivates people rather than deleting them). MCP is unchanged.
- **Settings:** `ANTHROPIC_API_KEY` is optional now with `ASSISTANT_PROVIDER=anthropic`; new `OLLAMA_ENABLED` (default: on when `ASSISTANT_PROVIDER=ollama`) and `OPENAI_BASE_URL` (for the tests' fake model). README and both `.env` templates are updated, with an upgrade note.
- **Migration 0013:** `user_api_keys`, `capability_grants`, `workspace_settings`, `assistant_choices`, `assistant_usage`, and the option each conversation was written with.
- **When you upgrade the server:** nobody may use the workspace key until you allow them on the Users page; until then people see the "add a key" message.

### How V1 was checked

- **Backend:** 379 pytest tests pass (367 at V0): the new ones are in `tests/test_byo_agent.py`, and the fakes in `tests/test_assistant.py` now answer over HTTP, so every provider runs through its own SDK. One v1 test changed on purpose: the server template no longer needs `ANTHROPIC_API_KEY` to start. `ruff check`, `ruff format --check` and `mypy --strict` pass. Run on the final files, in a Compose project of their own (`opsis-v1t`), removed afterwards.
- **Frontend:** typecheck, lint and the 52 unit tests pass (the new pages are covered by the browser tests).
- **Smoke tests in all three places,** against the same scripted fake model (`e2e/fake-llm.mjs`), which now speaks Ollama's, Anthropic's and OpenAI's APIs and says whose key answered: at the root 12 passed (3 server-only skipped), under `/opsis` 12 passed (3 skipped), and in server mode 14 passed (1 local-only skipped). New: `assistant.spec.ts` builds with an Anthropic key and an OpenAI key added on the Account page; `assistant-access.spec.ts` (server mode) covers the "add a key" message, two people each building with their own key, and a grant, then a revoke that stops the next request without a reload.
- **Found by the first server-mode run, and fixed:** the admin's toggles snapped back until the save came back, so a click looked ignored. They now show the click at once.
- **The done-when items:** no keys and no grant shows the "add a key" message (server-mode browser test, and pytest); an own Anthropic key and an own OpenAI key each build a dashboard (browser tests in all three places, and pytest); granting works and revoking takes effect at once, a running request included (browser test and pytest); no key in an API response, a log line or an audit row (`test_no_key_ever_appears_in_a_response_a_log_or_an_audit_row`, and the browser tests check the page and the key list).
- **Your stack on port 8080:** the root and sub-path runs were by hand in project `opsis-v1` on port 8094 (`smoke.mjs` hard-codes 8080 and restarts your stack), and the server stage in the usual disposable `opsis-servertest`. One thing reached your stack: in the first root run the test stack had loaded your `.env` (Compose's `env_file: .env`), so the fake Google sent the Google Sheets test's browser back to `http://localhost:8080`: one page load, then a POST to `/api/connections/google/finish`, which your stack refused (404). Nothing was written there. Later runs used an override that replaces `env_file`. The test projects, the test image and the test settings are removed.

## After the V1 review: the test message, keys kept when switched off, and test stacks kept apart from yours

Built:

- **"Send a test message"** beside Test on the Account page: one short request to the key's default model (an Anthropic key without one uses the workspace's `ANTHROPIC_MODEL`; an OpenAI key needs one), with `max_tokens` 1 on Anthropic and 16 on OpenAI (its minimum). It costs a fraction of a cent and shows whether the key's account can pay: an account with no credit shows the provider's own words (Anthropic's "credit balance is too low", OpenAI's "exceeded your current quota"). Its tokens count in the usage table, and it is audited (`assistant.key_test_message`, with no key in it). The free Test stays the default, and a new key is still tested with it.
- **Personal keys switched off:** the keys are kept, and their owners still see, rename and delete them. Test, the test message and the model list are refused (409 `byo_keys_off`), so no key is sent anywhere. The Account page says "You can still delete them", and the Users page's hint says the same.
- **A choice that is taken away** asks the person to choose again: V1 already did, so no change. **Usage** stays in tokens; estimated cost per provider is on the backlog.
- **Test stacks kept apart from yours (ADR-037).** `scripts/test-stack.mjs` gives every test stack its own Compose project (`opsis-test`, `opsis-test-server`, `opsis-test-backend`, `opsis-test-bench`), its own env file written from `.env.local.example` or `.env.server.example` with random test secrets (`.env.opsis-test*`, gitignored, removed afterwards), its own image tag, and its own ports: the usual ones plus 10000 (18080, 18088, 18089 and so on), bound to 127.0.0.1. `.env` is never read: `compose.yml`'s `env_file` is now `${OPSIS_ENV_FILE:-.env}`, the scripts pass `--env-file`, and they drop every shell variable the Compose files name, so nothing set in your shell leaks in. Before anything starts, each script checks its plan and the resolved Compose configuration (`docker compose config`, which needs no Docker daemon). It refuses the project `opsis`, port 8080, a published port it did not choose, a port not bound to 127.0.0.1, an image without the test tag, a service without the test marker, and `.env`, then exits with code 2 and "Refusing to start a test stack ... Nothing was started." Playwright refuses a target on port 8080 as well. `npm run smoke`, `npm run test:backend` (new), `npm run lint:backend` and `scripts/benchmark.mjs` all go through it; `npm run smoke -- --dry-run` shows what would start, with an env file of its own, so it can run beside a real run. In another checkout, `OPSIS_TEST_PROJECT` and `OPSIS_TEST_PORT_OFFSET` move its stacks off this one's (README, Development).
- **The proof:** `npm run test:scripts` (16 tests, part of `npm test`). The guard refuses each unsafe plan and each unsafe configuration; then every script is run with an unsafe setting and must exit with code 2 and the message, leaving no env file behind. Those runs point Docker at an address where nothing listens, so even a broken guard could not start anything. A last test runs the dry runs beside the env files of a run in progress and checks they are left as they were (found before the commit; the test fails without the fix).

### How it was checked

- **Backend:** 380 pytest tests pass (379 at V1; new: `test_a_test_message_shows_whether_the_account_can_pay`, and the grants and leak tests cover keys switched off and test messages). `ruff check`, `ruff format --check` and `mypy --strict` pass. Both through the new scripts (`npm run test:backend`, `npm run lint:backend`), so in the project `opsis-test-backend`, removed afterwards, on the final backend files.
- **Frontend:** typecheck, lint and the 52 unit tests pass.
- **The guard:** `npm run test:scripts`, 16 tests pass (the safe dry runs included, as Docker was running).
- **Smoke tests in all three places,** now through `npm run smoke` and its own stacks: at the root (http://localhost:18080) 12 passed (3 server-only skipped), under `/opsis` (http://localhost:18088/opsis/) 12 passed (3 skipped), and in server mode (http://localhost:18089/opsis/) 14 passed (1 local-only skipped), as at V1. New steps: a test message on an Anthropic key, then a key whose account has no credit, which passes Test and fails the test message with Anthropic's words (all three places); and in server mode, personal keys switched off: Ann's key is kept, she has no Test, test message or Add, and she deletes it.
- **Your stack was not touched:** before and after all the runs, project `opsis` had the same five containers, with the same ids, start times and images, and no test env file is left in the folder.

## v2, V0: the plan

No feature code: the app behaves exactly as before. Built:

- **ADR-030 to ADR-035** in `docs/DECISIONS.md` (proposed until your review): the plan and shared choices; one workspace model and its migration; row-level security through relationships and transforms, and the four gates for SQL people write; pages (yes, in V4), slicers and Edit interactions; visual packages and their sandbox; export as data per tile with a renderer service for PDF and PNG.
- **`docs/V2_DESIGN.md`:** the detail behind each ADR (query plans and their SQL, the exact rules with examples, the tests each milestone must pass, the frame page and its policy, the export file), the MCP tools per milestone, risks and questions. Its first lines say how to review it in 30 minutes.
- **Draft schemas in `spec/drafts/v2`:** `workspace-model` (new), `semantic-query`, `dashboard` (specVersion 2), `visual-manifest`, `visual-package` (new) and `transform` (new), with a README that lists what changes in each, the milestone that promotes it, and the migrations planned, plus six examples. They sit in a subfolder because the app loads `spec/*.schema.json` only, so editing the live schemas in place would have changed the running app.
- **`backend/tests/test_spec_drafts.py`** (30 checks): every draft is a valid JSON Schema whose references resolve; every example validates; the queries the v1 demo dashboard makes are valid v2 queries; the demo dashboard migrates by changing only its version; the demo's three models migrate to the workspace model example under the planned rules (written out in the test, with three more cases); the nine built-in manifests fit the draft after their planned change; and 14 documents the drafts must refuse.
- **A DuckDB check for the transform design** (throwaway, not committed), run offline in the test image against DuckDB 1.5.6: with exact allowed paths, external access off and the configuration locked, only the input files can be read, and other files, globs, URLs, extensions, `ATTACH`, `COPY` and settings changes are refused. It found two things the design now handles: `allowed_directories` would still let `COPY` write into a snapshot folder (so exact paths), and the `query()` table function runs SQL from a string (so two parsers check every query). Results are in ADR-032.
- `BUILD_BRIEF_V2.md` is committed, next to `BUILD_BRIEF.md`.

### How V0 was checked

- **Backend:** 367 pytest tests pass (the 337 from before and the 30 new ones); `ruff check`, `ruff format --check` and `mypy --strict` pass. Run on the final files.
- **Frontend:** typecheck, lint and the 52 unit tests pass (no frontend file changed).
- **Smoke tests:** not run. V0 changes nothing the app runs: no code outside the tests, and the drafts are not loaded (the Docker image copies `spec/drafts` but nothing reads it).
- Your stack on port 8080 was not touched: the backend checks ran in a Compose project of their own (`opsis-v0`, its own Postgres and MySQL), removed afterwards.

### Docs to update

The in-app guide (`docs/guide`) is not edited in v2 runs (brief v2, rule 7). What each milestone will make out of date:

- **V0:** nothing (no behaviour changed).
- **V1:** chapter 8 (the providers table: the workspace's Claude key only for people an admin allows, your own Anthropic and OpenAI keys, Ollama with `OLLAMA_ENABLED`; the picker and its "add a key" message; a revoke stopping a request at its next step); chapter 1 (the Account page's AI providers section and its usage table); chapter 7 (admins: the Users page's AI assistant tab, per person and per group, personal keys on or off, deactivating deletes keys); chapter 9 (settings: `ANTHROPIC_API_KEY` optional, `OLLAMA_ENABLED`, the upgrade note). After the review: chapter 1 (the Account page's "Send a test message", which costs a fraction of a cent and shows whether the key's account can pay, and which needs a default model for an OpenAI key); chapter 7 (personal keys switched off: kept, not used or tested, and their owners can still delete them).
- **V2:** chapter 4 (one workspace model; the Model page: the canvas, dragging a field onto a field and the key check, the table panel with fields and the measures form, "Through relationship", the YAML tab with Check and Save, History and restore; starter tables; "Generate a date table"; the "Model tables" pages at `/models`; model files, `models/workspace-model.yml` beside `models/<table>.yml`); chapter 5 (relationships instead of joins: many to one or one to one, filter direction, security filter, active and inactive, a measure that names a relationship, left or inner, paths of any length and ties, Suggest relationships; the warnings are now per relationship, and the one about rules that do not carry over is gone); chapter 7 (row-level security through relationships: what a rule on a lookup hides in related tables, `securityFilter: both`, inactive relationships carry nothing, loops a rule could travel round are refused, a restricted table's rules still filter related tables, and asking for its fields gives 403); chapter 8 (MCP: `get_workspace_model`, `patch_workspace_model`, `validate_workspace_model`, `suggest_relationships`; the assistant's new tools); chapter 9 (the upgrade: back up, `results-digest` before, the migration, `--compare` after; the date table's daily refresh needs `FEATURE_SCHEDULED_REFRESH`; current limits). New screenshots of the Model page.
- **V3:** chapter 3 (a dataset's page: the Table view, typing a column filter, the profile and quick actions; the Lineage page; chains on the Jobs page); a new chapter on data prep (transforms: steps and `prev`, One query, previews, quick actions, Ask the agent, Save and build, versions and restore, a failed build; SQL Lab: who may use it, `FEATURE_SQL_LAB`, history, Ask the agent, Save as transform); chapter 4 (the assistant's proposed model changes with Apply and Discard; the v1 history link; a transform's table in the Model view: "Rules from what it reads", replacements, "Check who would see what", "Confirm it"); chapter 7 (rules carried through transforms and when they are not, replacements and who may write them, restrictions carried to a transform and the admin waiver, sharing a dashboard that reads a transform; previews and SQL Lab read your own rows while builds read every row); chapter 8 (the MCP tools for transforms, SQL and lineage; the in-app assistant reads transforms and proposes model changes; Ask the agent); chapter 9 (`FEATURE_SQL_LAB`, `SQL_LAB_MAX_ROWS`, `TRANSFORM_TIMEOUT_SECONDS`, `TRANSFORM_MEMORY_LIMIT_MB`; migration 0015). New screenshots of the Table view, the transform editor, SQL Lab and Lineage.
- **V4:** chapter 4 (the assistant may propose only measures, relationships and the properties of tables and fields); chapter 6 (slicers: the six types and their options, "It filters", "Also show it on", "Start with what is selected now", Select all, what narrows the values a slicer offers; Edit interactions: Filter, Highlight, None and "Not related"; pages: the tabs at the bottom, a page's menu, a visual's Page; "Applies to" on a filter; the warnings after a save; "Reset filters"; links that keep the page and what slicers select; the JSON tab with `specVersion` 2; a KPI's comparison with more than one date filter; emailed dashboards page by page, without slicers); chapter 7 (the wider-access warning for a replacement rule wherever it is saved from, and its entry in the audit log); chapter 8 (MCP: slicers in `list_visuals`, each item's page and `notRelated` in `get_dashboard`, warnings with every save; the assistant knows the page on your screen). New screenshots of the editor (its toolbar has Edit interactions, and page tabs at the bottom), a slicer's settings and Edit interactions.
- **V5:** a new chapter on imported visuals (the **Visuals** page: the prompt with your description in it, importing a package, its files or an AI's answer as text, what the check says and **Copy for the AI**, the installed versions, switching off, removing; the playground: sample data or a dataset, sizes, light and dark, options, selected values, what the visual says; what an imported visual can and cannot do); chapter 6 (imported visuals in the toolbar; in the editor the first click selects the tile and only then reaches the visual; **Use version ...**; what a tile says when its visual is switched off, removed or stopped, and **Reload**); chapter 7 (the permission `visuals:manage`, which admins have; the entries in the audit log; imported visuals on share links and, as tables, in emails); chapter 8 (`list_visuals` has the installed visuals, and the assistant can use them); chapter 9 (migration 0016; backups have the installed visuals in them; a proxy must pass on the headers of `/visual-frames/` and must not add a `Content-Security-Policy`; what browsers differ in: Chrome and Edge from version 137 give each visual a process of its own, from 152 they let it connect to nothing, and in Firefox and Safari an endless loop freezes the page once). New screenshots of the Visuals page, the playground and a dashboard with the candlestick chart.
- **V6:** chapter 1 (using Opsis on a phone and a tablet: the menu button, the list of dashboards, **More**, the home-screen icon and its `https://` address; the demo dashboard's picture and text, which now has three slicers); chapter 6 (**Phone layout**: moving, heights, hiding, **Back to automatic**; what a phone does without it; filters and slicers as buttons at the top with sheets; tapping charts and tapping again, full screen; that dashboards are not edited on a phone; the list of names and shares beside or below a donut that is narrow, on a computer too; the rest of a pie is called "All others" where the data has an "Other" of its own); chapter 7 (sharing from a phone, and what a share link looks like on one); the chapter on imported visuals asked for under V5 (what a tap does in one, and that its title opens it full screen); chapter 9 (the app's files are compressed and kept by browsers, so a proxy need not do that).
- **V7:** chapter 1 (**Export** above a dashboard, and under **More** on a phone; opening a file that somebody sent you, and that it works offline); chapter 6 (the Export panel: the three formats, the size, the limit and what makes a file large, **Keep parts as they are now**, the page you are on or all of them, **As a phone shows it**; what an interactive file does and does not do: relative dates count from the day it was made, a tile whose formula uses text or dates stays as it was, distinct counts marked "≈"; the line under each tile; exact halves are rounded up everywhere; a value without a neighbour in a line or area chart has a dot); chapter 7 (who may export: **Users**, **Export**, per person and per group; the card **Exported files** under **Settings**; restricted data only by its owner or an admin; what row-level security means for a file, and that whoever has it can read it; the entry `dashboard.exported` in the audit log); chapter 8 (agents and access tokens cannot export); chapter 9 (the renderer: the profile `render`, `FEATURE_STATIC_EXPORT`, `EXPORT_MAX_MB`, `EXPORT_RENDER_SECONDS`, its size, and building it again for Chromium's fixes); the chapter on imported visuals asked for under V5 (they work in an exported file, in the same sandbox). New screenshots of the Export panel, a file open in a browser, and the Export tab on Users.

## v1 milestone status

| Milestone | Status |
|---|---|
| M0 Plan | Done, reviewed |
| M1 Skeleton and modes | Done, reviewed, catch-up to the revised brief done |
| M2 Data ingestion | Done, reviewed |
| M3 Semantic layer and queries | Done, reviewed |
| M3.5 Timezones, conditional measures, model versions, benchmark | Done, reviewed |
| M4 Dashboards and visuals | Done, reviewed |
| M5 MCP | Done, reviewed |
| M6 Auth and sharing | Done, reviewed |
| M7 In-app assistant | Done, reviewed |
| M8 More connectors and hardening | Done, awaiting review. Still to do: your part of the install check (Proxmox, real Google sign-in), and a real Salesforce run with your credentials. Google Sheets works with the real service (your own connection, 2026-11-24) |
| After M8: legacy data | Done, awaiting review |
| After M8: leaving the editor | Done, awaiting review |
| After M8: join warnings | Done, awaiting review |
| After M8: user guide in the app | Done, awaiting review |

## After M8: the three changes merged into main

Join warnings, asking before the editor is left, and the guide inside the app are merged into `main`, to be deployed. The only conflicts were in `PROGRESS.md` and `docs/DECISIONS.md`, where both sides are kept. There is no new database migration or setting, so an upgrade is a pull and `docker compose up -d --build`.

Verified on the combined code: 337 backend tests, `ruff check`, `ruff format --check` and `mypy --strict`; frontend typecheck, lint and 52 unit tests; the smoke tests at the root (by hand on port 8093, as your stack holds 8080: 11 passed, 2 server-mode tests skipped), under the sub-path (the same) and in server mode (12 passed, 1 local-mode test skipped).

## After M8: the user guide inside the app

The guide could be read only in the source code. A running Opsis now shows it at `{BASE_PATH}/docs/guide`, under **Help** in the menu (details in ADR-029):

- **One source.** The image carries a copy of `docs/guide`, and the api renders a page when it is asked for (`opsis/services/user_guide.py`, `GET /api/guide`, with markdown-it-py, MIT): tables, code blocks, screenshots, and links between chapters and to headings. The page is `frontend/src/pages/Guide.tsx`.
- **Any base path, offline.** Every link and screenshot is written with the base path, nothing is loaded from elsewhere, and the Content Security Policy is unchanged.
- **Who may read it.** Open in local mode. With sign-in, only signed-in people: others get the sign-in page (and the page they asked for after it), and the files answer 401.
- **Links that leave the guide** (the deployment guides, the schemas, the project README) are shown as their text with the file's path, not as links: the app does not ship those files.
- The guide says where to find itself (contents page, and the menu table in chapter 1). Its screenshots predate the Help link.

### How it was verified

- **Backend:** 329 pytest tests pass (12 new, `tests/test_user_guide.py`); `ruff check`, `ruff format --check` and `mypy --strict` pass. The new tests render the real guide at the root and under /opsis and follow every link, heading anchor and screenshot. They also check how links and images are rewritten, that HTML and `javascript:` links stay text, that nothing outside the guide can be read, that local mode is open, and that with sign-in only signed-in people (an admin and a viewer) get anything.
- **Frontend:** typecheck, lint and 52 unit tests pass (4 new).
- **Browser:** the new `e2e/tests/guide.spec.ts` passes with the others at the root and under the sub-path (9 passed, 2 server-mode tests skipped, each) and in server mode (10 passed, 1 local-mode test skipped). It opens **Help**, follows every page, link and screenshot, moves around inside the app (to a heading in another chapter, within a page, Back to the same place, a deep link and a reload), and checks that nothing is requested outside the base path and the page reports no Content Security Policy violation. In server mode a signed-out visitor gets the sign-in page and 401s, then the page they asked for.
- The root stage was run by hand at http://localhost:8093 in a Compose project of its own, because your stack holds port 8080; `npm run smoke -- --subpath --server` ran unchanged. The pages were also looked at in a browser: light and dark, and 768 px wide.

## After M8: warnings for two join traps

Both were found while writing the user guide: a lookup that lists a key twice silently doubled totals, and a row-level security rule on a joined dataset did not restrict the base dataset's rows. Query results are unchanged; the model now says so (details in ADR-028).

- **Repeated join keys:** for every `many_to_one` and `one_to_one` join a query can use, two joins away included, the key columns of the joined dataset's current data are checked. A warning names the key, how many values repeat and up to 5 examples. It is checked again after a refresh (the result is cached by snapshot; nothing is stored, and the refresh job is unchanged). Examples are hidden from people who may not use that dataset or whom its row-level security applies to.
- **Rules across joins:** a model with no rules of its own that joins to a dataset with rules gets a warning.
- **Never an error:** Check and Save go through. Warnings show on the model page (at the top, and after Check and Save), in the model API (get, save, restore, validate) and in MCP `get_semantic_model`, `validate_model` and `patch_semantic_model`.
- **Guide:** chapters 4, 5 and 9. The guide commit (`d92767f`) was fast-forwarded into this branch first.

### How it was verified

- **Backend:** 325 pytest tests pass (8 new, in `tests/test_model_warnings.py`: the doubled totals and the check after a refresh; composite keys, the 5 examples, empty keys and which relationships are checked; two joins away and restricted datasets; rules across joins; examples hidden from an editor on the page, Check, Save and over MCP; the MCP tools; a check that cannot run). `ruff check`, `ruff format --check` and `mypy --strict` pass.
- **Frontend:** typecheck, lint and the 48 unit tests pass.
- **Browser:** the smoke tests, with the new `e2e/tests/model-warnings.spec.ts`, pass at the root, under the sub-path and in server mode. Your stack was running on port 8080, so nothing of it was touched: the root run used this branch's own stack (project `opsis-joinwarn`, port 8091) with the same commands as `npm run smoke`, and the other two ran as `npm run smoke -- --subpath --server`. The test stacks, their volumes and image, and the test `.env` were removed afterwards.

Not done: dashboards, the models list, the model file import and `describe_dataset` show no warnings.

## After M8: leaving the editor

- Leaving the dashboard editor with unsaved changes now asks, **Stay** or **Leave without saving**, for the menu, the breadcrumb links and the Back button. Reloading and closing the tab still get the browser's own warning. A save that finishes while the question is open lets you go (`components/LeaveGuard.tsx`).
- The question needs `useBlocker`, which needs React Router's data router: `main.tsx` uses `createBrowserRouter` with one catch-all route and the same runtime `basename`, and `App` keeps its own `<Routes>`. The main chunk grew by 56 kB (17 kB gzipped).
- The Home page no longer says that semantic models and dashboards are still to come.
- Not covered: **Sign out**, and edits in the JSON tab that were never applied.
- The user guide (chapters 6 and 9) no longer says that the editor drops changes without asking.
- Verified: `npm run test:frontend`, and the smoke tests at the root, under /opsis and in server mode, with a new spec (`e2e/tests/unsaved-changes.spec.ts`). They ran in a Compose project of their own with the root on port 8090, because the laptop's stack held 8080. The first root run found a race (a way out taken just as the question was answered got no question); it is fixed, and a step in the spec reproduces it.

## After M8: legacy data that does not fit its column

The bug: a dataset from a MyISAM table (utf8mb3, non-strict `sql_mode`) failed with `Reading 'a_codes' failed: object of type <class 'str'> cannot be converted to int`. PyMySQL returns zero dates as text, and building the Arrow timestamp column failed the whole read. Fixed at the root, for every connector (details in ADR-027):

- **One conversion layer** (`opsis/connectors/convert.py`) that every connector builds its batches through: CSV, Excel, PostgreSQL, MySQL, Google Sheets and Salesforce. A value that cannot become its column's type is stored as NULL and counted, per column and reason, with up to 5 raw samples. One bad value never fails a read. Clean columns still go straight through Arrow.
- **Invalid dates** (`0000-00-00`, `2020-00-00`, `2020-05-00`, `2021-02-30`, Postgres `infinity` and dates outside years 1 to 9999) follow a new setting on every connection, **Invalid dates**: store as NULL (the default), read the connection's date columns as text, or stop the refresh.
- **The report** is kept with each snapshot (migration 0012) and is the refresh job's `dataQuality` result: per column the count stored as NULL, the reason and samples. It shows on the dataset page (**Data quality**) and in the refresh history, and MCP's `describe_dataset` and `get_job_status` return it. Samples are left out for people who may not use a restricted dataset and where row-level security hides rows from them.
- **Column types by hand** on the dataset page (**Column types**): text, whole number, decimal number, date (with a format such as `%d/%m/%Y`), date and time, or true or false. Saving rebuilds the dataset; the choices are kept when the source's columns change, and audited.
- **Suggestions:** a text column whose values are consistently dates (ISO or a common format), numbers or true/false gets a suggested type with a **Use this type** button. Nothing is applied by itself; placeholders such as `n/a`, codes with leading zeros, and columns with too few values are handled.
- **Errors** from conversion or a cursor column name the table, the column, its source type and a sample value.
- **Type fixes:** MySQL `BIGINT UNSIGNED` and `BIT(64)` are exact decimals, `BIT(n)` is a number, `DECIMAL` or `numeric` beyond 38 digits is a double, `TIME` reads as `HH:MM:SS` (also past 24 hours), Postgres intervals read as Postgres writes them, binary data shows as `0x...`. An incremental cursor ignores invalid dates.

### How it was verified

- **Backend:** 317 pytest tests pass (22 new); `ruff check`, `ruff format --check` and `mypy --strict` pass. New tests cover the conversion layer (zero, zero-day, zero-month and impossible dates; NULLs; garbage in number columns; no rounding of 1.5 into an integer column; samples capped at 5; the three invalid-date settings; suggestions; overrides with formats), a MyISAM table created in `sql_mode=''` in the sample MySQL with ENUM, SET, YEAR, BIT(1), BIT(8), BIT(64), TINYINT(1), DECIMAL(10,2), DECIMAL(65,30), BIGINT UNSIGNED, JSON, TIME and virtual and stored generated columns (the report through the API, the job and MCP; column types set by hand, refused when wrong, kept after the source gains a column; stop and text; an append cursor over zero dates), Postgres `infinity`, BC dates, year 10000 and intervals, CSV and Excel suggestions and overrides, text in Google Sheets date and boolean columns, unparseable Salesforce values, and samples hidden from someone who may not see a restricted dataset.
- **Frontend:** typecheck, lint and the 48 unit tests pass.
- **Smoke tests:** `npm run smoke` passes at the root, under the sub-path and in server mode, with a new spec (`e2e/tests/data-quality.spec.ts`): suggestions shown but not applied, one taken and a type chosen by hand, the dataset rebuilt, the report's table with reasons and samples, the count in the refresh history, and back to the source's types. The root and the sub-path were run again on the final code.
- **Your `a_codes` table:** the dataset that failed now refreshes (154 rows). Its report shows 96 values in `end_date` and 2 in `date_created` stored as NULL, all zero dates, and MCP's `describe_dataset` returns the same.

## M8 More connectors and hardening

Built (details in ADR-026):

- **Google Sheets connector:** each tab of a spreadsheet is a table, read-only. It signs in with your own Google account through your own OAuth client (`credentials.json`, Desktop or Web), or with a service account. **Connect Google account** runs the consent flow (offline access, prompt=consent, PKCE, `spreadsheets.readonly` and `drive.metadata.readonly`). On a laptop Google comes straight back to Opsis; on a server you paste the address Google sent you to. A `token.json` can be used instead. The refresh token is stored encrypted and shown to nobody, the connected account is shown with a **Reconnect** button, and you pick the spreadsheet from your list. When Google answers `invalid_grant`, the connection says it needs reconnecting, its scheduled refreshes pause, and its owner is emailed. Migration 0011. Column types come from the cells. Full refresh only.
- **Salesforce connector:** each object is a table. Sign-in through an External Client App (client credentials, recommended) or a username, password and security token. Merge refresh follows `SystemModstamp` and merges by `Id`. Test connection names the org's edition, so a Developer Edition can be confirmed before anything is read.
- **Refresh schedules** (`FEATURE_SCHEDULED_REFRESH`): presets or cron in the workspace timezone, the next runs shown before saving, at most every 15 minutes, and a **Schedules** page. Migration 0010.
- **Backups** (`FEATURE_BACKUPS`): a nightly job writes one file to the `backups` volume (database, uploads, each dataset's current data), keeps the newest 7, and **Settings** has **Back up now**. Restore is `python -m opsis restore <file> --yes` with the api and worker stopped; the previous data is moved aside. The image now carries `pg_dump` 16.
- **Clean-up job**, nightly: ended sessions, used password links, long-ended share links, old sign-in counts and old finished jobs. The audit log is kept.
- **Email** (`FEATURE_EMAIL`, SMTP): invitations and password reset links are emailed (the admin gets the link instead if sending fails), **Forgotten your password?** on the sign-in page (the same answer for any address, rate-limited), **Send me a test email** in Settings, and **Email me** on a dashboard: the dashboard's numbers on a schedule, as that person sees them, listed under Account. Messages are never stored.
- **Lenient agent inputs** (from the M7 follow-up): the MCP tools and the assistant read a single value as a list of one where a list is expected, worked out from the schemas, and log each one at debug level (`opsis.agent.lenient`). Stored specs, the REST API and the JSON tab stay strict.
- **Models as a folder:** **Export all** (a zip of `models/<dataset>.yml`) and **Import** on the Semantic models page: every file checked first, nothing saved unless all are valid, unchanged models left alone.
- **Two-hop joins:** a dimension two joins away (gifts to donors to regions), every join many-to-one or one-to-one, never through a restricted dataset; two ways to one dataset need a direct join to say which.
- **Drag and drop** of fields into a visual's roles, and between roles, in the editor. The menus stay for the keyboard.
- **Demo data:** **Settings**, **Load demo data**, or `python -m opsis seed-demo`: three made-up datasets with their models and joins, and a published dashboard that uses a field two joins away.
- **SQL Lab is out of v1** (your M8 instructions): `FEATURE_SQL_LAB`, its permission and its menu entry are gone, and it is on the post-v1 backlog.
- **Docs:** the README (demo data, Google Sheets and Salesforce set-up, schedules, backups and restore, email), the Windows guide, the Proxmox guide (backups on NFS, restore, email, an install checklist), ADR-026, an architecture section, and `BACKUP_*` and `SMTP_*` in both env templates.

### How M8 was verified

- **Backend:** 295 pytest tests pass (42 new); `ruff check`, `ruff format --check` and `mypy --strict` pass. New tests cover: both connectors against realistic fakes of the Google and Salesforce APIs (types, header rows, sign-in failures, merge refresh with the repeated second, append refused); schedules (presets, cron checks, the next runs across the end of daylight saving, the tick, no make-up runs, flags); backups (a real `pg_dump` and `pg_restore` into a separate database, retention, the manifest) and the clean-up job; email against a local SMTP server (invitations and resets by email and when sending fails, the same answer for unknown addresses, the rate limit, the test email, emailed dashboards with row-level security, escaping and the removal of a subscription when access ends); lenient inputs; the models folder (export, unchanged re-import, all-or-nothing, dry run, bad files); two-hop joins in the compiler and through the API, with ambiguous, unsafe, restricted and three-hop paths refused; the demo data locally and in server mode. Google Sheets through your own OAuth client is tested against a fake Google token endpoint on a local port, which checks the PKCE verifier, renews tokens, revokes them and answers tokeninfo. The tests cover: the consent address (offline access, prompt=consent, S256, both scopes); finishing straight back in local mode and by a pasted address on a server; a Web client's redirect URIs; unticked scopes; the wrong kind of file; token.json (with and without its scopes, from another client, revoked); the refresh token never in an answer or in plain text; invalid_grant marking the connection, emailing its owner once, pausing its schedule and resuming it after a reconnect; and a new OAuth client ending the old sign-in.
- **Frontend:** `tsc`, ESLint and 48 Vitest tests pass.
- **Browser (`npm run smoke`), all passed** at http://localhost:8080, at http://localhost:8088/opsis/ and in server mode. New: a dataset's refresh schedule (a preset, its next runs, a too-frequent cron refused), the Schedules page and Settings; dragging a field into a role in the editor; and in server mode, against a stand-in mail server whose messages the test reads (`e2e/fake-smtp.mjs`): an invitation by email whose link sets the password, **Email me** and stopping it from Account, **Forgotten your password?** through to a new password, the test email, a real backup made by the worker, and the demo data with its dashboard. Also, at all three, Google Sheets through your own Google account against a stand-in Google (`e2e/fake-google.mjs`). At the root Google comes straight back to Opsis; under /opsis and in server mode the test pastes the address. Then it picks a spreadsheet from the list and refreshes it, the sign-in is revoked (invalid_grant), the connection asks to be reconnected (in server mode its owner is emailed), and it is reconnected and refreshes again. The first run found two problems, both fixed: the Settings page stopped looking for a finished backup or demo after its first check (so a slow job never showed as done), and a wrong button name in the new test.
- **Fresh install from the README:** see below.

### Performance, 10 million rows

`node scripts/benchmark.mjs --rows 10000000` against your stack on this laptop (Docker Desktop, 16 CPUs, 15.4 GB for containers, default query settings, inline job runner). The new step opens a typical dashboard as a browser does: 8 visuals (4 KPI cards with a comparison to the year before, a line by month and channel, a pie, a bar, a table through a join), so 12 queries, 6 requests at a time, with a date range and a region filter.

| Step | Result |
|---|---|
| Ingestion, 10.2 million rows from Postgres to Parquet | 32.2 s (322,000 rows/s); snapshot 147 MB; api peak 290 MB |

| Dashboard load | Total | Slowest item | Cached |
|---|---|---|---|
| Cold: first open | 492 ms | 380 ms | 0 of 8 |
| **Warm: opened again** | **81 ms** | 65 ms | 8 of 8 |
| After a filter change (two regions) | 516 ms | 381 ms | 0 of 8 |
| That filter, warm | 92 ms | 71 ms | 8 of 8 |

**The brief's target, under 1.5 s warm on 10 million rows, is met: 81 ms warm, and 0.5 s even with nothing cached.**

| Query | Cold | Warm | Rows |
|---|---|---|---|
| KPI: total, count, distinct donors, last 12 months | 198 ms | 15 ms | 1 |
| Bar: total by fund, two regions | 84 ms | 15 ms | 8 |
| Line: total by month and channel, 3 years | 114 ms | 13 ms | 148 |
| Join: by donor tier and financial quarter | 296 ms | 13 ms | 39 |
| Table: top 100 of 200,000 donors | 185 ms | 12 ms | 100 |

- Ten different uncached queries at once finished in 3.4 s and 2.6 s (two rounds), while `/healthz` answered in a median of 16 and 12 ms. Peak api memory during the queries: 422 MB.
- At twice the M3.5 size, single queries are about 1.2 times slower and ingestion runs at the same speed per row.

Not measured: the Proxmox LXC (fewer cores, less memory), slow disks, worker mode, and many people at once.

### Fresh install from the README

On this laptop, from a clean clone from GitHub (the `m8-wip` branch, before the merge) into an empty folder, following the README alone. Two test-only differences, because your own stack holds port 8080 and the project name `opsis`: ports 8090 and 8091, and the Compose project name `opsis-fresh`, so it had volumes of its own. All of it was removed afterwards (containers, volumes, image and folder).

- **Laptop template:** `copy .env.local.example .env`, then `docker compose up -d`. The image built from scratch, with no cache, in 64 s; `config-check` reported a valid configuration and the api became healthy. `docker compose exec api python -m opsis seed-demo` loaded the demo data. The browser tests that fit the default settings passed against it (4 of 4): building a dashboard, local mode, MCP with live updates, and access tokens.
- **Server template:** `cp .env.server.example .env`, the key from `generate-key`, and every `CHANGE` value filled with test values (`FEATURE_ASSISTANT=false`, for want of a Claude key). Postgres, the api and the worker became healthy, serving at `/opsis`. The first sign-in asked for a new password, and the nightly backup and clean-up were scheduled. The worker loaded the demo data (all 8 visuals with rows) and made a backup; `python -m opsis backup` wrote another. After the demo dashboard was deleted, the README's restore (stop, `restore <file> --yes`, start) brought it back with its data and moved the previous data aside, and the admin's password was again the one from the time of the backup.
- Not covered here: TLS, a real reverse proxy, Google sign-in, real email, and Linux itself. The server-mode smoke test covers a proxy, a fake Google and a stand-in mail server; the rest is the Proxmox install check.

### Your stack

- **Test leftovers deleted**, as you approved: the ten check dashboards ("Real model check" four times, "Ollama check 1" to "3" twice each), and "Smoke mwh0pics" with its dataset and connection.
- **The demo data is loaded** (with `python -m opsis seed-demo`): **Giving overview (demo)** and the datasets `demo_gifts`, `demo_donors` and `demo_regions`.
- Left as they were: "Gifts overview", "Giving overview (built over MCP)", and **"Test1"** (made today at 17:04, not one of mine, so not on the list).
- Your `.env` still has `FEATURE_SQL_LAB=true`. It is now ignored, so the line can go.

Not verified:

- Salesforce and Google Sheets against the real services (they need your credentials; see the next step).
- A real mail server (only the stand-in and a local SMTP server in pytest), and how emailed dashboards look in Outlook and Gmail.
- The Proxmox install, backups on NFS, the real reverse proxy and Google sign-in: your part, the checklist in `deploy/proxmox/README.md`, section 11.
- Restoring a backup made by an older version.

## M7 In-app assistant (reviewed)

Built in M7 (ADR-025): the Assistant tab in the editor, on Claude (the `anthropic` SDK, adaptive thinking, prompt caching, refusal fallbacks) or Ollama (its own chat API, with the context size sent on every request), a tool loop over 17 of the MCP tools with budgets and Stop, and conversations kept in Postgres. At the M7 review: admin-set restrictions became admin-only, Ollama moved to its native API, and the real Ollama check passed 3 of 3 builds (2 min 21 s to 3 min 4 s, no dropped tool calls). The real Claude check was skipped, as agreed.

## M6 Auth and sharing (reviewed)

Built in M6 (ADR-023): sign-in with local accounts and Google, sessions and lockouts, people and groups, access lists for dashboards and datasets, share links, View as, view state in the URL, the audit log screen, tokens on the REST API, the MCP sharing tools, and the Proxmox and Windows guides. Verified with 231 backend tests, 42 frontend tests and the smoke tests at the root, the sub-path and in server mode. Real Google sign-in and the real server are still to check: that is now a checklist in the Proxmox guide, part of the M8 install check.

## M5 MCP (reviewed)

Built in M5 (ADR-022): the MCP server at `/mcp` (stateless, JSON), tools written for small models, JSON Patch with `base_version`, personal access tokens, audit of agent writes, live editor updates over server-sent events, the Playwright smoke tests and the combo chart's right-hand axis.

M3.5 benchmark, in one line: 5 million rows on this laptop, typical queries 77 to 250 ms cold and 11 to 14 ms warm; 10 uncached queries at once finished in 3.4 to 3.6 s; peak api memory 1.1 GB (full tables below).

## Review outcomes so far

- **V7 (export):** approved as built, ADR-044 accepted, and your stack upgraded first (no result changed), as version 2.0.0. PDF and PNG were switched on there at your request.
- **V6 (Opsis on a phone):** approved as built, ADR-043 accepted, and your stack upgraded first (no result changed). Found after that upgrade and fixed at your request: names that narrow charts cut short. Your stack runs the fix too.
- **V5 (imported visuals and the visual SDK):** approved as built, ADR-042 accepted, and your stack upgraded first (no result changed).
- **V4 (pages, slicers and Edit interactions):** approved as built, ADR-041 accepted, and your stack upgraded first (no result changed). V4-Q1, a fixed order for visuals with no sort, was not answered: nothing changes until it is, and it stays under "Questions for review".
- **V3 (data prep):** approved as built, ADR-040 accepted. V3-Q1: the assistant proposing transforms goes to the backlog. Before V4: a fresh backup of your stack. At the start of V4, two gaps found while checking what earlier reviews asked for: the server limits what a model proposal by the assistant may change (measures, relationships, and table and field properties), and a replacement rule that gives wider access warns wherever it is saved from (the YAML tab and MCP too, not only the Model page's form) and says so in the audit log.
- **V2 (the workspace model and the Model view):** approved, ADR-039 accepted. V2-Q2: a small read-only "v1 history" link on each table's page, with no restore from it. The assistant may propose model changes (new measures, relationships, table and field properties) as a diff that you review and apply with one click: nothing changes until you click Apply, and the change is saved as a model version authored by the assistant. Both at the start of V3. V2-Q3, the migration of your stack, in this order: back it up; prove the backup restores in a separate scratch Compose project (it starts, and the dashboard count matches), then remove that project; write down the exact rollback steps here; rebuild your stack with V2 and run `results-digest --compare` against the saved file; show you the summary. If anything in the comparison was not predicted, stop and show you; otherwise continue with V3.
- **V2 step 1 (the upgrade check):** approved, with the V1 review's fixes. ADR-038 accepted: the check covers every person and every share link. V2-Q1 agreed: a loop of joins is refused when a rule is on the loop or reachable from it; explicit path selection for that case goes to the backlog. The three old worktrees go if they hold nothing unsaved (they held nothing: removed). Then the report runs on your stack: V2 continues if nobody sees fewer rows and nothing needs fixing, and stops to show you otherwise. (It was clean, so V2 continues.)
- **V1 (bring your own agent):** approved, ADR-036 accepted. The free model-list Test stays the default, plus an optional "Send a test message" (one short billed request) that shows whether the account can pay. A choice that is taken away asks the person to choose again. Switching personal keys off keeps the keys, and people can still delete their own. Usage stays in tokens; estimated cost per provider goes to the backlog. Before V2: test isolation, so that no test can reach your stack (every test stack with its own Compose project, an explicit env file, its own ports, never `.env`; the scripts refuse port 8080 and the project `opsis` with a clear error; a test that proves the guard). All done (ADR-037).
- **V0 (v2 plan):** approved, ADR-030 to ADR-035 accepted. Row-level security through relationships applies to migrated models, after a report of which dashboards and which people will see fewer rows is shown and approved. Measures from several tables and measures that name a relationship are in V2; many-to-many is on the backlog. Replacement rules on a transform: anyone allowed to edit the input's rules, except where an admin set the input's rule or restriction (then admins only); every replacement audited, with a clear warning when it gives wider access. The renderer container for PDF and PNG. The security rules' tests must exist and pass before V2 and V3 count as done. Pages in V4. Export cap 25 MB by default, adjustable by admins.
- **M0:** keep psycopg; `Australia/Melbourne`, Monday weeks, financial years in v1 (ADR-012); Apache 2.0; deviations ADR-005, 006 and 007 approved.
- **M1:** brief replaced with the current version (sub-path hosting, section 3.1); ADR-013 superseded by ADR-016; `FISCAL_YEAR_LABEL` added; one-shot config check; placeholder secrets refused in server mode; `httpx2` kept.
- **M2:** keep the built-in schema form for connections; at the start of M4 prototype rjsf with a CSP-safe validator and decide then (ADR-018). `BIND_ADDRESS` stays `0.0.0.0` in the server template and is not a required value. Editors may see connections and their non-secret settings.
- **M3:** approved with M3.5 (timezones, conditional measures, model versions, value checks, benchmark; all done). Admins stay exempt from RLS by default, with a visible badge (done in M4), share links never exempt and "View as" in M6. Bulk model export and two-hop joins go to M8. Every milestone is verified at the root and under /opsis.
- **M4:** approved. Field selector is fine for v1 (drag-and-drop to the M8 backlog). Playwright smoke test at the start of M5, at both URLs, replacing manual browser checks from then on. Combo chart gets an optional right-hand axis per measure. Filter and drill state in the URL in M6 with share links. MCP tool descriptions and errors must work for a smaller model: anything Sonnet struggles with counts as a tool design issue.
- **M5:** approved. REST previews apply the RLS filter, or refuse where a rule cannot be applied. Access tokens on the REST API in M6 with the MCP scopes. Keep MCP stateless. In M6, verify `MCP_AUTH=token` against the running container in server mode through the proxytest profile (done).
- **M6:** approved. Dataset owners restrict their datasets; admins can override, and only an admin lifts an admin's restriction. Sharing is limited to a dashboard's owner and admins. Restricted data must not reach people outside its list through a dashboard, with warnings in the share dialog, and the same rules in the MCP sharing tools. Real Google sign-in becomes a checklist in the Proxmox guide and part of the M8 install check. The Sonnet test has not been run yet. (All done at the start of M7.)
- **M7:** approved. Admin-set restrictions are admin-only, list included. The real Claude check is skipped for now. Ollama moves to its own chat API with the context size set per request (`OLLAMA_NUM_CTX`, default 32768), keeping one visual per call; then the test alias goes and `OLLAMA_MODEL=gemma4:12b`. Refusal fallbacks stay on by default. (All done.)
- **M7 follow-up and M8 instructions:** agent tool inputs accept a single value where a list is expected (stored specs, REST and the JSON tab stay strict; each normalisation logged at debug level). Salesforce is tested against a Developer Edition org only, never a production org, with credentials you provide when needed; for Google Sheets I say when a service account is needed and what access it needs. The Proxmox install and the real Google sign-in are the final install check, done by you from the checklist. SQL Lab is not built for v1 (post-v1 backlog). The test leftovers in your stack are deleted, keeping the demo data. (Done, apart from the real Salesforce and Google Sheets runs and the Proxmox check: see the next step.)
- **For the LXC work (noted at the M2 review):** the server will use port forwarding to the LXC. Check then what source address the api sees for proxied requests, because that is the address `TRUSTED_PROXIES` must list (it may be the forwarder or the Docker gateway, not the reverse proxy itself).

## What exists

Run: `copy .env.local.example .env`, `docker compose up -d`, open http://localhost:8080, then Settings, Load demo data. Add `COMPOSE_PROFILES=sample` for a sample MySQL source (see README).

**v2 plan (V0)**
- `docs/V2_DESIGN.md`, ADR-030 to ADR-035, and the draft schemas with examples in `spec/drafts/v2` (not read by the app), checked by `backend/tests/test_spec_drafts.py`.

**Workspace model (V2)**
- One workspace model (ADR-031, ADR-039): `semantic/workspace.py` (the document, starter tables, checks), `services/workspace_model.py` (read the part a person may use, save, JSON Patch, versions, diff, restore), migration 0014, `spec/workspace-model.schema.json`, REST `/api/model` (`api/workspace_model.py`). The v1 per-table routes and MCP tools are a view of it (`services/models.py`).
- Relationships in queries: `semantic/relationships.py` (paths, loops), `semantic/compiler.py` (fields and measures of several tables, filters as semi-joins, a measure's `relationship`), `semantic/security.py` (R1 and R2 for every read).
- Help with relationships (`services/model_suggestions.py`), date tables (`connectors/date`, `services/date_table.py`), model warnings per relationship (`services/model_warnings.py`), YAML (`services/model_yaml.py`).
- The Model view: `pages/ModelView.tsx`, `components/model/` (the React Flow canvas, side panels, YAML, history), `lib/workspaceModel.ts` and `lib/modelGraph.ts`.
- The upgrade check: `python -m opsis results-digest` (`services/results_digest.py`, ADR-038), and `--compare` after an upgrade.

**Pages, slicers and Edit interactions (V4)**
- `opsis/dashboards/`: `slicers.py` (selections as conditions, what a slicer offers), `interactions.py` (what filters, highlights or leaves alone an item), `checks.py` (what the schema cannot check, and warnings), `tables.py` (the tables a spec reads), `upgrade.py` (specVersion 1 to 2 on read), `spec.py` (the queries). `opsis/semantic/reach.py`: what the model relates to what, as the compiler does.
- Routes: `POST /api/dashboards/{id}/slicer-options` (also on share links) and `POST /api/dashboards/interactions` (for the editor).
- Frontend libraries: `lib/slicers.ts` (selections), `interactions.ts` (what a request needs), `pages.ts`, `slicerSetup.ts` (types and their options), `highlight.ts`, `urlState.ts`.
- Frontend components in `components/dashboard/`: `DashboardView` (the view that the viewer, the editor and share links use), `Tile`, `SlicerFrame` and `slicer/`, `PageTabs`, `SlicerPanel`, `EditInteractions`, `PageField`.
- `e2e/tests/slicers.spec.ts`.

**Imported visuals and the visual SDK (V5)**
- `opsis/visuals/`: `package.py` (what a package must be), `frame.py` and `frame.js` (the page it runs in, and the script that guards it). `opsis/services/visuals.py` (uploads, installed versions, where they are used). `opsis/api/visuals.py` (`/api/visual-packages` for admins, and the pages at `/visual-frames/`). Migration `0016` (`visual_packages`), permission `visuals:manage`.
- `spec/`: `visual-package.schema.json`, `visual-data.schema.json` and `visual-package.rules.json` (the limits, and what is looked for in the code). `visual-manifest.schema.json` is the manifest of built-in and imported visuals alike.
- Frontend: `visuals/catalog.ts` (built-in and installed visuals together), `visuals/sandbox/` (the frame, its messages, its data, the note on a page that froze), `components/dashboard/ImportedVisual.tsx`, `pages/Visuals.tsx`, `pages/VisualPlayground.tsx`, `lib/packageFiles.ts` (the files in an AI's answer), `lib/visualAdmin.ts`.
- `sdk/visuals/`: the kit, with the candlestick chart and its share prices in `examples/`.
- `e2e/tests/visuals.spec.ts`, `visual-sandbox.spec.ts` and `sandbox-attacks.ts`. Run them after any change to `frame.js`.

**On a phone (V6)**
- `spec/dashboard.schema.json`: `phone` on an item (`hidden`, `order`, `h`).
- Frontend libraries: `lib/phone.ts` (order and heights, and changing them), `screen.ts` (phone, compact, touch; the same queries in `index.css`), `fingers.ts` (taps, slides and two fingers on a chart), `loadOrder.ts` (what loads first), `filters.ts` (what the filters' buttons say).
- Frontend components: `components/Sheet.tsx` (sheets and full screen), `components/dashboard/PhonePage.tsx`, `PhoneFilters.tsx` and `PhoneLayout.tsx` (the editor's mode); the compact header in `app/Layout.tsx`.
- `opsis/frontend.py`: the app's page, its compressed files (written by `vite.config.ts` at build time) and the manifest. `frontend/public/icons/`.
- The section "fingers" in `opsis/visuals/frame.js`, for imported visuals.
- `e2e/tests/phone.spec.ts` (two browsers), `tablet.spec.ts`, `phone-layout.spec.ts` and `touch.ts`; pictures in `e2e/screenshots/`.

**Exported dashboards (V7)**
- `opsis/exports/`: `plan.py` (what filters each tile, and with which fields), `formulas.py` (formulas as a tree of operations), `build.py` (everything a file holds), `pack.py` (columns, compressed), `page.py` (the HTML), `renderer.py` (asking for a PDF or a PNG). `opsis/semantic/cube.py`: the compiler's queries, with the columns a file needs.
- `opsis/services/exports.py` (who may, how many at once, the audit entry) and `export_access.py` (the settings and grants); `opsis/api/exports.py`: `POST /api/dashboards/{id}/export` and `/export/estimate`, `/api/export-access`. Capability `dashboards:export`.
- `frontend/src/offline/`: the file's engine (`engine/`), its viewer, and the page that is printed; built by `vite.offline.config.ts` into `dist-offline/`.
- Frontend in the app: `components/dashboard/ExportPanel.tsx`, `components/ExportAccess.tsx`, `lib/exports.ts`.
- `renderer/`: the service that makes PDF and PNG files, and its tests. Compose profile `render`.
- `backend/tests/offline_cases.py` makes the questions both sides are tested with (`offline_cases.json.gz`); `e2e/tests/export.spec.ts` and `export-phone.spec.ts`.

**Platform (M1 and catch-up)**
- `compose.yml` profiles: `server` (worker), `render` (PDF and PNG), `caddy`, `tunnel`, `ollama`, `proxytest`, `sample`. A one-shot `config-check` service gates `api` and `worker`.
- `opsis/settings.py`: all flags, fail-fast rules (ADR-014), `base_path` derived from `PUBLIC_BASE_URL`, `TRUSTED_PROXIES`.
- `opsis/main.py`: everything mounted under the base path; `index.html` served with a runtime `<base href>` and JSON config block; security headers; CSRF check (`opsis/auth/cookies.py`).
- `opsis/auth/principal.py`: `Principal`, roles, permissions. `AUTH_MODE=none` uses a built-in admin. Other modes return 401 until M6.
- `opsis/api/sse.py`: SSE helper for use behind proxies (first real stream in M5).
- Tests: `npm test`, `npm run smoke`, `npm run test:backend`, `npm run test:scripts`, `npm run test:sdk`. Every test stack has its own Compose project, env file and ports, and `scripts/test-stack.mjs` refuses yours (ADR-037).

**Data ingestion (M2)**
- Connectors: `opsis/connectors/file` (CSV, Excel), `postgres`, `mysql`, with `registry.py`, `sql_base.py` and `tabular.py`. Drop-in connectors go in `plugins/connectors/<id>/`.
- `opsis/services/`: `connections.py`, `datasets.py`, `refresh.py` (the refresh job), `crypto.py` (Fernet).
- `opsis/storage/snapshots.py`: Parquet snapshots for full, append and merge refresh; preview; cleanup.
- `opsis/jobs/`: `queue.py` and `worker.py` (`run_one`, the worker loop, and `InlineRunner`).
- `opsis/api/ingestion.py`: connectors, connections, uploads, datasets, jobs.
- Frontend: Connections, Datasets, dataset page, Jobs.

**Semantic layer (M3)**
- `spec/semantic-model.schema.json`: the model format (a fourth spec file).
- `opsis/semantic/`: `model.py` (parse, validate, starter models), `expressions.py` (the allow-list for author-written SQL), `compiler.py` (semantic query to DuckDB SQL through a sqlglot tree, with RLS), `calendar.py` (grains, ranges, fiscal years).
- `opsis/query/duckdb_engine.py`: `DuckDBEngine` (per-query connection, memory limit, timeout) and `ResultCache` (LRU).
- `opsis/services/models.py` (storage, YAML import and export, field lists) and `query.py` (validate, compile, run through the cache).
- `opsis/api/semantic.py`: `GET /api/models`, `GET|PUT /api/models/{dataset}`, `/validate`, `/starter`, `/export`, and `POST /api/query` (with `previewAs` for admins and `includeSql`).
- Migration `0003`: `semantic_models`.
- A starter model is generated at a dataset's first refresh and follows its columns until someone edits it.
- Frontend: Semantic models list; a model page with a query builder (measures, group by, date grain and range, one filter, segments, limit, "Run as" for RLS) and a YAML editor with Check, Save, Discard, Regenerate and Download.

**Dashboards (M4)**
- `opsis/dashboards/`: `spec.py` (validation, query derivation), `manifests.py`. `opsis/services/dashboards.py`, `opsis/api/dashboards.py`. Migration `0005`.
- `frontend/src/visuals/<id>/`: manifest and renderer for each of the nine visuals; `registry.ts`; shared `Cartesian.tsx`.
- `frontend/src/lib/`: `dashboard.ts` (types and API hooks), `chartOptions.ts`, `theme.ts` (palette), `history.ts`, `diff.ts`, `markdown.tsx`, `schemaValidator.ts`.
- `frontend/src/components/dashboard/`: `Canvas`, `ItemFrame`, `FiltersBar`, `EditorPanels`, `MonacoJson`; `components/ConfigForm.tsx` (rjsf), `components/EChart.tsx`.
- Pages: `Dashboards`, `DashboardPage`, `DashboardEditor`.

**MCP and agent writes (M5)**
- `opsis/mcp/`: `tools.py` (the 21 tools and `call`), `server.py` (endpoint, authentication, resources, prompt), `guide.py` (instructions, guide and prompt text).
- `opsis/dashboards/patch.py` (JSON Patch), `opsis/services/tokens.py`, `opsis/services/events.py`, `opsis/api/tokens.py`. Migration `0006`.
- Frontend: `pages/Tokens.tsx`; `useDashboardEvents` in `lib/dashboard.ts`; the remote-change notice in `DashboardEditor`.
- `e2e/` (Playwright tests and helpers), `scripts/smoke.mjs`, `compose.subpath.yml`, `.mcp.json`.

**Sign-in and sharing (M6)**
- `opsis/auth/`: `passwords.py` (argon2id), `google.py` (OpenID Connect), `principal.py` (groups, scopes, session).
- `opsis/services/`: `accounts.py` (first admin, invitations, password sign-in, Google matching, admin changes), `sessions.py`, `lockout.py`, `access.py` (dashboard and dataset access, sharing, groups), `links.py` (share links), `crypto.py` (sealed cookies).
- `opsis/api/`: `auth.py`, `admin.py` (users, groups, audit), `sharing.py` (access lists, links, the public side); `deps.py` (sessions, tokens, scopes). Migration `0007`. CLI `reset-link`.
- Frontend: `pages/Login`, `SetPassword`, `Account`, `Users`, `Audit`, `PublicDashboard`; `components/dashboard/SharePanel`, `components/DatasetAccessPanel`; `lib/access.ts`, `lib/urlState.ts`.
- `e2e/auth.spec.ts`, `e2e/local.spec.ts`, `e2e/global-setup.ts`, `e2e/fake-oidc.mjs`, `compose.servertest.yml`; `deploy/proxmox/README.md`, `deploy/windows/README.md`.

**In-app assistant (M7)**
- `opsis/assistant/`: `providers.py` (Claude and Ollama, streamed), `loop.py` (the tool loop and its budgets), `prompt.py` (instructions and the context block), `runs.py` (requests in progress, Stop).
- `opsis/services/assistant.py` (conversations, history, entries), `opsis/api/assistant.py` (the panel's routes). Migration `0009`. `opsis/mcp/guide.py` now shares its spec reference (`SPEC_GUIDE`) with the assistant.
- Frontend: `components/dashboard/AssistantPanel.tsx`, `lib/assistant.ts` (state, the event stream, the live view), the Assistant tab in `DashboardEditor`.
- `e2e/fake-llm.mjs`, `e2e/tests/assistant.spec.ts`, `compose.fakellm.yml`.

**Connectors, schedules, backups, email (M8)**
- Connectors: `opsis/connectors/gsheets`, `opsis/connectors/salesforce`; `x-file-text` in the schema form reads a key file into a field.
- `opsis/services/`: `schedules.py` (cron, presets, the tick), `backups.py` (backup and restore), `maintenance.py` (the clean-up job), `mail.py` (SMTP and the messages), `subscriptions.py` (emailed dashboards), `model_files.py` (the models folder), `demo.py` (the demo data). Migration `0010` (`schedules`).
- `opsis/api/operations.py`: schedules, backups, the test email, emailed dashboards and the demo data. `POST /api/auth/forgot-password`. `GET|POST /api/model-files`. CLI `backup`, `restore`, `seed-demo`.
- `opsis/mcp/lenient.py`; two-hop joins in `opsis/semantic/compiler.py` with `reachable` in `opsis/semantic/model.py`.
- Frontend: `pages/Schedules`, `pages/Settings`, `components/ScheduleCard`, `components/dashboard/EmailPanel`, drag and drop in `EditorPanels`, import and export on `pages/Models`, `lib/operations.ts`.
- `e2e/fake-smtp.mjs`, `e2e/tests/operations.spec.ts`; `scripts/benchmark.mjs` times a dashboard too.

## M3.5 (from the M3 review)

Built (details in ADR-020):

- **Timezones:** timezone-aware timestamps are stored as UTC instants and converted to `WORKSPACE_TIMEZONE` before grouping, ranges and filters. Naive timestamps are workspace-local unless the dimension sets `timezone`.
- **Conditional measures:** `filter` on an aggregate measure, compiled to `agg(...) FILTER (WHERE ...)`, with segments usable by name.
- **Model version history:** immutable versions, author and message, restore, and `baseVersion` conflict detection. A "Version history" panel on the model page.
- **Values:** every query value is type-checked before rendering; new injection tests with quotes, backslashes, comment markers, unicode and null bytes (21 hostile strings, each matched exactly as data and as an RLS attribute).
- **Concurrency:** queries run in the thread pool, at most `QUERY_MAX_CONCURRENT` (default 4) at a time.
- **RLS exemptions:** reported as `rlsBypassed`, with a badge in the query builder; `may_be_exempt=False` for future share links.

Verified: 204 backend tests pass (12 new), lint and strict types clean; 17 frontend tests pass. Checked in the Browser pane at http://localhost:8080 and at http://localhost:8088/opsis/ (save with a note, version list, restore, stale save refused with 409, conditional measure equal to the filtered total, timezone conversion present in the SQL).

### Benchmark, 5 million rows

`node scripts/benchmark.mjs --rows 5000000`, on this laptop: Docker Desktop with 16 CPUs and 15.4 GB of memory available to containers, default settings (`QUERY_MAX_CONCURRENT=4`, `QUERY_THREADS=4`, `QUERY_MEMORY_LIMIT_MB=1024`), inline job runner. Source: a synthetic `gifts` table (8 columns, 3 years of dates, 200,000 donors) in Postgres, plus a 200,000 row `donors` table.

| Step | Result |
|---|---|
| Ingestion, 5.2 million rows from Postgres to Parquet | 18.5 s (about 300,000 rows/s); snapshot 74 MB |
| Peak api memory during ingestion | 264 MB |

| Query | Cold | Warm (cached) | Rows |
|---|---|---|---|
| KPI: total, count, distinct donors, last 12 months | 138 ms | 11 ms | 1 |
| Bar: total by fund, two regions | 77 ms | 12 ms | 8 |
| Line: total by month and channel, 3 years | 96 ms | 13 ms | 148 |
| Join: total and conditional total by donor tier and financial quarter | 250 ms | 13 ms | 39 |
| Table: top 100 of 200,000 donors by total | 197 ms | 14 ms | 100 |

Times are wall-clock for the HTTP request. All are well inside the brief's target of 1.5 s warm for a typical dashboard, at half the brief's 10 million rows.

| 10 different uncached queries at once | Round 1 | Round 2 |
|---|---|---|
| All ten finished in | 3.6 s | 3.4 s |
| Per request: fastest, median, slowest | 1.4, 2.7, 3.6 s | 1.3, 2.6, 3.4 s |
| Longest single engine time | 1.4 s | 1.4 s |
| `/healthz` during the burst: median, worst | 20 ms, 104 ms | 29 ms, 93 ms |

- Peak api memory during the query phases: 1,138 MB (four queries running at once).
- The health check stayed fast during the bursts, which confirms the queries are not blocking the event loop. Requests beyond the four slots waited their turn, which is why the slowest request took as long as the whole burst.
- Each concurrent query was slower than the same kind of query alone (about 1.4 s against 0.1 to 0.25 s), because four queries each using four threads compete for CPU, and these burst queries are heavier (week grain, distinct donors, a HAVING filter).

Not measured: 10 million rows, the Proxmox LXC (fewer cores and less memory than this laptop), slow disks, and worker mode.

## How M3 was verified

All on the Windows laptop with Docker Desktop.

- **Backend:** 192 pytest tests pass; `ruff check`, `ruff format --check` and `mypy --strict` pass. New in M3 (73 tests):
  - Every aggregation, expression measures and nested formulas, compared with results computed in plain Python over 400 generated rows.
  - All eight grains against the calendar rules, plus a sweep of 900 consecutive dates across both week starts and six fiscal start months, for date and timestamp columns.
  - Relative and absolute ranges, every filter operator, measure filters, segments, sort, limit, offset, truncation and the server row cap.
  - Joins, and refusal of fan-out joins, missing joins and measures from a joined dataset.
  - RLS: per attribute, lists and scalars, several rules, roles, `user.email` and `user.role`, rules on joined datasets, eight ways an attribute can be missing or unusable (all deny), and a broken rule blocking instead of failing open.
  - Injection: 23 rejected expressions (subqueries, `read_csv`, `getenv`, semicolons, window and aggregate functions, parameters, unsafe casts and more), SQL inside filter values and inside user attributes, hostile field references, unsafe YAML tags.
  - Model validation paths, starter models, engine timeout, cache keys and eviction.
- **Acceptance, automated (`tests/test_query_api.py`):** datasets loaded from a real Postgres source through the API; semantic query results equal hand-written SQL run on the source for (1) measures by dimension with a filter and a segment, (2) financial quarters joined to another dataset over a date range, (3) a relative financial-year range. RLS preview returns exactly the rows for each attribute set.
- **Acceptance, in the Browser pane:** on the sample `gifts` dataset I edited the model as YAML (the editor reported three deliberate mistakes with their paths, then saved the corrected model with a join and an RLS rule), ran total amount and gift count by fund, and got the same five totals as `SELECT fund_name, SUM(amount), COUNT(*) ... GROUP BY fund_name` on the MySQL source. A query grouped by donor region and financial quarter for "Last financial year" returned Q1 to Q4 FY2026. "Run as a viewer" with `{"funds": ["Library", "Sport"]}` returned those two funds only, and with `{}` returned no rows.
- **Frontend:** `tsc`, ESLint and 17 Vitest tests pass; the production build succeeds.

Three bugs were found by this testing and fixed: YAML reading `on:` as a boolean; the database column type re-sorting model keys; and a save that only reordered fields being skipped.

Not verified:

- Query speed or memory on large data. The largest query ran over 5,000 rows. The 10M-row target is an M8 check.
- The query builder at the `proxytest` sub-path. The pages use the same API client and router as the M2 screens that were tested there, but I did not repeat the browser run under `/opsis`.
- Queries in worker mode specifically (queries run in the api process in both modes, so nothing differs, but it was only exercised in inline mode).
- Concurrent queries under load.
- Everything already listed as unverified for M1 and M2: the Proxmox LXC and real proxy, https end to end, the `caddy`, `tunnel` and `ollama` profiles, dev mode after recent changes, MariaDB and other server versions, and the Mermaid diagrams in a renderer.

## Deviations from the brief

- ADR-005, 006, 007 (approved).
- ADR-016: CSRF protection brought forward from M6.
- ADR-017: the CSV and Excel connector id is `file`, not `csv`.
- ADR-018: connection forms use a small built-in schema form; visual config panels use rjsf with our own CSP-safe validator. shadcn/ui is still not added.
- ADR-019: a fourth spec file; query values are SQL literals rendered by sqlglot (approved); the model editor is still a plain text area.
- ADR-021: field wells were selectors (drag and drop came in M8, ADR-026); cross-filter and drill state live in the view (now also in the URL), not in the spec; the chart palette and mark rules are fixed in code.
- ADR-022: the MCP endpoint is stateless with JSON responses (kept at the M5 review); JSON Patch is our own code.
- ADR-023 (new, M6): `ADMIN_INITIAL_PASSWORD` is optional (Google or `reset-link` instead); Google's ID token is verified with `joserfc` (Authlib's JOSE library) and the HTTP calls use the standard library; `GOOGLE_DISCOVERY_URL` exists for testing; invitations and resets are links the admin passes on unless email is on (M8); the audit log page is available in local mode too.
- ADR-025 (new, M7): the assistant uses 17 of the 23 MCP tools (no creating, publishing or sharing from the panel); only people in the editor can use it, not access tokens; Ollama through its own chat API (`/api/chat`, with `num_ctx` on every request) rather than the OpenAI-compatible endpoint the brief names (decided at the M7 review); our own tool loop rather than the SDK's beta tool runner, so one loop serves both providers.
- ADR-026 (new, M8): Google Sheets signs in with your own OAuth client (installed-app style, with a pasted address where Google cannot come back) or a service account, through its REST API with `google-auth` for the token, not the Google API client library; emailed dashboards carry numbers and tables, not pictures of charts; SQL Lab is not in v1 (your decision); unknown non-GET `/api` paths answer 404.
- ADR-015: the task runner is npm scripts, not `tasks.py`; `httpx2` for the test client (approved), and now also for Ollama.
- **v2, proposed in V0:** the draft schemas are in `spec/drafts/v2`, not edited in place in `spec/` (the app reads `spec/`, and V0 changes no behaviour); ADR-035: PDF and PNG from an optional renderer container rather than the worker container (local mode has no worker).
- **v2, proposed in V1 (ADR-036):** "deleting a user deletes their keys" happens when someone is deactivated, since Opsis deactivates people rather than deleting them (the foreign key cascades as well); in local mode the one built-in admin may always use the workspace key, as there is nobody to grant it to; the key's Test lists its models rather than sending a message, which is free but cannot tell whether the account has credit (kept as the default at the review, with an optional "Send a test message" beside it).
- **v2, agreed at the V2 step 1 review (ADR-038):** the upgrade check runs as every active person and every live share link, not only the people who have attributes (`V2_DESIGN.md` section 1.4), since a rule can also use the role or the email; a loop of relationships is refused when a rule is on it or reachable from it (V2-Q1).
- **v2, proposed in V2 (ADR-039):** a table's page shows the workspace versions in which that table changed; the v1 per-dataset history stays in the database, unchanged, but is no longer shown (the drafts README said it would stay readable; V2-Q2). The in-app assistant gets `get_workspace_model` and `suggest_relationships` but not `patch_workspace_model`, and keeps v1's `patch_semantic_model` for one table. The per-table pages stay, at `/models`, beside the Model view. The YAML tab highlights YAML but leaves checking to the server's Check (no YAML language worker).
- **v2, approved at the V5 review (ADR-042):** imported visuals are kept in the metadata database, not in `/data/visual-packages`, so that every backup has them; the contract has two additions to "nothing else" (`host.lib` for ECharts or D3, as decided in V0, and `context.canSelect`); an AI's whole answer can be pasted as text, beside importing files; a visual cannot have links.
- **v2, approved at the V6 review (ADR-043):** on a phone, slicers are buttons at the top of the page and not tiles; what is off the screen loads after what is on it, and not only when it comes near; a phone on its side counts as a phone too. Added: compressed files that the browser keeps, and slicers in the demo dashboard.
- **v2, approved at the V7 review (ADR-044):** the Export panel shows the size as measured and not an estimate; a dashboard whose dates take too much room is made smaller by keeping its date filter, and not by month; some tiles (formulas with text or dates) stay as they were in a file, and say so; the renderer's Chromium is the one that Debian has when its image is built. Changed in the app as well: exact halves are rounded up everywhere, and single values in line and area charts have a dot.

## Open issues and notes

- No TOTP second factor (a later item in the brief).
- "View as" shows a person's data, not whether they may open the dashboard.
- A dashboard's owner cannot be changed in the UI, and a deleted owner leaves admins and existing shares as the only way in.
- Lockouts can be used to lock someone out for a while by guessing their email; they back off from one minute to an hour. The per-address limit only works if the api sees real client addresses, which depends on `TRUSTED_PROXIES` being right.
- The MCP SDK is on 2.3, a new major version, used through its low-level API.
- The live event hub lives in the single api process; several processes would need Postgres LISTEN/NOTIFY (R5).
- A right-hand axis showing counts can have decimal tick labels.
- Bundle size: main chunk 1,162 kB (348 kB gzipped): 962 kB after V2, 1,039 kB after V3, 1,088 kB after V4, 1,101 kB after V5, 1,145 kB after V6. The viewer inside an exported file is 1,067 kB, so a file is never smaller than about 1.1 MB. ECharts (572 kB), Monaco (3.4 MB), the Model view's canvas (React Flow and dagre, 304 kB) and the Visuals pages are lazy.
- The query builder has one filter row.
- A visual with no sort ("Default order") shows its bars, slices or rows in the order DuckDB returns them, which can differ from one run to the next (in V3 too): see V4-Q1. An exported file always shows them in one order, which need not be the one on the screen.
- An imported visual in an endless loop freezes the whole page once in Firefox and Safari. Opsis then leaves it undrawn in that browser until someone presses Reload.
- In a Chrome or Edge from before version 152, an imported visual that sends its own frame to another server is stopped, but the browser connects to that server first, without asking it for anything.
- On a phone, two fingers that move apart inside an imported visual are not heard: its title opens it over the whole screen. One that is drawn with ECharts selects with the first tap.
- A bar chart names only the bars it has room for when each has less than 14 pixels, or when the chart is less than 120 pixels high. A name longer than about 20 letters is cut at its end under bars and beside them. A chart over time names some of its periods. The pointer or a tap names each.
- No real phone has opened Opsis yet: that needs the server install. The tests use the phone modes of Chromium and WebKit.
- An exported file shows some tiles only as they were when it was made: those whose formula uses text, dates or an unusual conversion. Each says so, and the Export panel says it before.
- A table in a PDF or a picture has the rows of its first page only, and a picture of a page longer than about 8,000 pixels is less sharp.
- The renderer's Chromium gets security fixes only when its image is built again (README).
- No PDF or PNG with hot reload (`npm run dev`), and no interactive file either: the viewer is made by the build.
- A repeated join key is found by comparing the values as stored: two that differ only after the join casts one side's type are not seen.
- Merge refresh does not remove rows deleted in the source (Salesforce included) until a full rebuild. One job runs at a time, so a long refresh delays a scheduled backup or email. Datasets cannot be edited after creation.
- Google Sheets refresh in full only (a sheet has no change marker). Dates in sheets must be formatted as dates to be read as dates. With an OAuth app in Testing status, Google ends the sign-in after 7 days (reconnect, or publish the app). Picking a spreadsheet from the list needs the Google Drive API enabled in the OAuth client's project.
- Emailed dashboards show numbers and short tables, not chart pictures, and use each filter's default.
- A schedule run missed while the stack was down is not made up.
- Backups on NFS need the export to let uid 110001 write (an unprivileged LXC's view of the containers' uid 10001).
- Assistant conversations are kept until their dashboard or their person is deleted; there is no clean-up or export yet.
- A request to the assistant runs in the api process (R5): a restart stops it (Stop is pressed for it, and after 10 seconds it is cancelled). The next request carries on with the conversation.
- A local model is slower than Claude: `gemma4:12b` builds a three-visual dashboard in 2.5 to 3 minutes on this laptop. After a dropped tool call it can think for several minutes, and one such build ran out of the 10-minute budget (`ASSISTANT_TIMEOUT_SECONDS`).
- Risks still open: R2 (DuckDB memory in the api process), R3 (snapshot rewrite cost), R5 (single api process), R8 (hot reload on the Windows filesystem). R10 (share links on RLS datasets) is closed: links deny by default, never inherit an exemption, and cannot exceed their maker's access.

## Backlog agreed at reviews

- **M8:** bulk export and import of a `models/` folder; two-hop joins; the 10 million row check; drag-and-drop of fields into wells; email for invitations, resets and snapshots; a clean-up job for ended sessions and links. (All done.)
- **Post-v1 (decided at M8):** SQL Lab, the admin-only read-only SQL page (`FEATURE_SQL_LAB` in the brief). (Done in V3, for editors and admins as the v2 brief says.)
- **Later (decided at V2 step 1):** explicit path selection for a loop of relationships that a rule could travel round: the model's author says which path the security filter takes, instead of the loop being refused.
- **Agreed at the V2 review, for the start of V3:** a read-only "v1 history" link on each table's page (`semantic_model_versions`, no restore); the assistant proposing model changes as a diff that you apply with one click, saved as a version by the assistant. (Both done in V3.)
- **Later (decided at V1):** estimated cost per provider beside the tokens on the Account page (prices differ per model and change, so they need a table to keep up to date).
- **Later (decided at the V3 review):** the assistant in the dashboard editor proposing transforms the way it proposes model changes: a card with the steps, Apply and Discard, saved as a version by the assistant.
- **Later (brief):** OAuth for the MCP server so it can be a claude.ai connector; TOTP second factor.

## Questions for review

The V1 questions were answered at its review (see "Review outcomes so far").

V2-Q1 was answered at the step 1 review, V2-Q2 and V2-Q3 at the V2 review, V3-Q1 at the V3 review (see "Review outcomes so far").

From the V4 review, still open:

- **V4-Q1. Visuals with no sort.** With "Default order", a bar or pie chart or a table shows its groups in whatever order DuckDB returns them, and two runs of the same query can differ. V3 does this too: it came up while comparing pictures of your dashboards. I suggest a fixed default: the largest value first in bar and pie charts, as Power BI does, and the first column in tables. Not changed in V4, because it changes how existing dashboards look.

From v1, still open:

- **Q1. Emailed dashboards carry numbers, not pictures of charts** (ADR-026): a KPI's value and its comparison, the first 10 rows of each other visual with a bar beside a chart's first measure, and a link to the dashboard. Pictures would need a headless browser in the image (a few hundred MB more, and a browser to keep patched), while tables show reliably in every mail client. Is that enough for v1? (V7's renderer can draw them, so pictures in emails are now possible where it runs.)

## Exact next step

**v2 is complete:** V0 to V7 are built and reviewed, and your stack runs them. Nothing is in progress. What is left:

1. **The in-app guide** (`docs/guide`) still describes v1. The brief leaves it to a run of its own, when you ask for it; what each milestone made out of date is under "Docs to update".
2. **V4-Q1** (under "Questions for review") is still open. Nothing waits for it.
3. **Still yours from M8:** steps 1 and 3 below. Step 2 is done but for one thing.

Your part of M8, then the M8 review:

1. **Salesforce, Developer Edition only.** In your Developer Edition org, create an External Client App as the README's Salesforce section describes (OAuth with the `api` scope, the Client Credentials Flow, running as a user who can read Account, Contact and Opportunity). Then add a **Salesforce** connection yourself in Opsis at http://localhost:8080 with the My Domain URL, the consumer key and the consumer secret, press **Test** (it should name a Developer Edition org), save it, and tell me its name. I will confirm the edition before reading anything, then test discovery, a full refresh and a merge refresh. I will not type the key or the secret myself.
2. **Google Sheets with your own Google account: done, apart from a reconnect.** Your own connection has signed in with Google, listed its sheets and loaded them since 2026-11-24, which this list had missed. Not tried: connecting again after the sign-in has ended. How it was to be done: No service account is needed. In the Google Cloud project of the OAuth client your Python scripts use, enable the Google Sheets API and the Google Drive API. Then add a **Google Sheets** connection in Opsis at http://localhost:8080: sign in with **My Google account (OAuth)**, load your `credentials.json`, save, and choose **Connect**. Google comes straight back to Opsis on the laptop. Pick a spreadsheet (a few tabs, with numbers, dates and text is best) and tell me the connection's name. I will then test discovery, the column types, a refresh and a reconnect. If your OAuth app is in Testing status, its sign-in will last 7 days.
3. **The install check on Proxmox:** follow `deploy/proxmox/README.md` from section 1, then its section 11 checklist, which includes the Google sign-in checklist in section 3. Tell me anything that fails, and which address the audit log shows for your sign-in.
