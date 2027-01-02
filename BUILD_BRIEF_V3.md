# Build brief v3: Opsis, data from anywhere

> How to use: put this file in the repo root next to `BUILD_BRIEF.md` and `BUILD_BRIEF_V2.md`, then start with:
> "Read BUILD_BRIEF_V3.md and PROGRESS.md and continue with the next open milestone."

---

## 0. Context and working rules

Opsis v2 is built, reviewed and documented, as described in `BUILD_BRIEF_V2.md`, `PROGRESS.md` and `docs/DECISIONS.md`. This brief adds what a data lakehouse is for: more places to get data from, the data as it arrived, versions of it over time, and other tools reading the same tables. It was agreed in a planning conversation on 2 January 2027; section 2 has the answers it rests on. Everything in v1 and v2 stays in force unless this brief changes it.

Working rules (as in v2):

1. **One milestone at a time.** Stop after each one and report what you built, how to run it, how you verified it, and any gaps. Wait for my go-ahead. *Exception, agreed on 2 January 2027:* during the first night's run the milestones may follow each other without a stop. That run stays on the branch `v3-lakehouse`; `main` and my own stack are updated only after my review.
2. **Keep `PROGRESS.md` current**, so a fresh session can resume from it plus this brief.
3. **Log decisions** as ADRs in `docs/DECISIONS.md`.
4. **Verify everything:** backend tests, frontend tests, and `npm run smoke` at the root, under `/opsis` and in server mode. Never say something works unless you ran it.
5. **No result may change.** Every milestone leaves the results of existing dashboards as they were (`python -m opsis results-digest`, then `--compare`).
6. **Git:** at the end of each milestone, commit with a clear message and push. Never commit `.env` or secrets. The repository is public: nothing from my own data goes into it.
7. **Style:** never use em dashes in anything you write.
8. **Don't touch the in-platform documentation** (`docs/guide`). List what goes out of date under "Docs to update" in `PROGRESS.md`.
9. **Security first.** This brief lets Opsis run code that people write, hands tables to other tools and promises that data is really gone. The rules in each section are requirements, not suggestions.
10. **Everything new is optional.** A feature that needs another container, more disk or the internet is off until somebody switches it on. The laptop install keeps working offline.

---

## 1. Summary of what v3 adds

| Area | What it is |
|---|---|
| Python scripts | Scripts that pull data from an API or anywhere else, run on a schedule and fill one or more tables |
| Raw data | What a source sent is kept beside the cleaned table, so it can be cleaned again without the source |
| Growing tables | New files and new columns are added, deleted rows are noticed, a merge rewrites only what changed |
| Tables for other tools | Each table has an address for Python, Power BI, Excel and Google Apps Script, with row-level security |
| History | Per dataset, if wanted: see, compare and restore a table as it was |
| Secure erase | Sensitive datasets are encrypted from the first load, and can be destroyed for good |
| Storage places | Raw data, history and copies on Google Drive or S3-type storage, per dataset. A Drive folder as a source |
| Many-to-many | Relationships where both sides repeat, without counting anything twice |

---

## 2. What was agreed

- **Purpose:** flexibility in where data comes from. The first example is a Python script that pulls from an API as a regular job.
- **Size:** tables only, no documents or images. Up to about 10 million rows in the largest table and tens of GB in all, with 100 GB in one table as an extreme case that must still work.
- **Who reads:** Python, Power BI, possibly Google Sheets and Apps Script. They only read. Only Opsis writes.
- **Where data lives:** on the disk of the machine Opsis runs on. Google Drive or other object storage is a choice per dataset, and dashboards must not get slower by it.
- **How fresh:** jobs run every 15 minutes at most, as today.
- **History** is off unless switched on for a dataset. Then it keeps one version a day for 30 days and one at each month-end for 2 years, unless set otherwise.
- **Sensitive datasets** are left out of backups.
- **Scripts** are written by admins only.
- **Also in this round:** noticing deleted rows, editing a dataset, many-to-many relationships. **Not in it:** bulk loading from Salesforce.
- **The server's processor has no AVX2.** DuckDB 2 does not run on such a processor (ADR-045), so everything here has to work with DuckDB 1.5.

---

## 3. Python scripts

**Goal:** I write a Python script in Opsis, give it its keys, try it out, choose which of its tables to load and how often it runs. From then on it is a source like any other.

- **A script is plain Python.** `import opsis` gives it `opsis.save("orders", rows)`, `opsis.secret("API_KEY")`, `opsis.state` (what it wants to remember for its next run) and `opsis.testing`. Rows are dictionaries, a pandas DataFrame or an Arrow table. What it prints is its log.
- **One script, one or more tables.** Each table becomes a dataset with its own way of loading: replace everything, add rows, or update by key. All tables of a run change together, or none does.
- **A test run** uses the code as it is on the screen, keeps the first 1,000 rows of each table, shows them with the log, and loads nothing.
- **Packages:** the usual ones are in the image (requests, httpx, pandas, NumPy, pyarrow, openpyxl, lxml, Beautiful Soup). Others are added by name and exact version, as wheels only.
- **Versions:** every save of the code is kept, and an older one can be taken back.
- **Runs:** each run has its status, duration, rows per table and log. A failed run changes no table and forgets nothing.
- **A slow script never holds up other jobs:** scripts run beside refreshes and backups, one script at a time.

**Security (requirements):**
- Only admins write, test or read scripts, signed in and not with an access token. Editors may refresh the tables a script fills. AI agents may too, but they cannot write a script or read one.
- A script runs in a container of its own, as a user without rights, on a read-only disk, with limits on time, memory, processes and output.
- It can reach the internet and my network, but not Opsis, its database, its files or the computer it runs on. Opsis checks that before every run, and does not run the script when the check fails.
- It gets the keys of its own script and nothing else. Keys are encrypted at rest, never shown again, and blacked out in logs and error messages.
- What a script hands back is checked and never trusted.

---

## 4. Raw data, and editing a dataset

- **Keep what arrived:** for every source, each load's rows as they came, before anything is converted. Files are kept as files.
- **How much is kept** is set per dataset: nothing, the newest few loads, or all. The default for new datasets is the newest 3 loads of a table that is replaced each time, and every load since the last full one of a table that grows.
- **Rebuild from raw data:** change a column's type, or any other choice, and the table is made again without the source. A value that was emptied because it did not fit comes back.
- **Transforms can read raw data**, with the same rules, restrictions and row-level security as the table.
- **Edit a dataset:** its table, columns, refresh mode, cursor and key can change after it was made. Opsis says what will happen (a full load, columns that go and what uses them) before it does it.
- **Existing datasets** keep no raw data until it is switched on for them, one by one or all at once.

---

## 5. Growing tables

- **Files:** more files can be added to a file dataset. A file with the same name replaces its own rows. Each row can say which file it came from.
- **New columns** in the source are added, with empty values in older rows. Missing ones stay, empty for new rows. A whole number that becomes a fraction widens its column. What changed is shown with the refresh, with the dashboards, measures and transforms that use a column that has gone.
- **Deleted rows** (an option of incremental loads): rows that are no longer in the source are removed, by comparing keys, or from what Salesforce says it deleted.
- **A merge rewrites only the files that hold changed rows.** Small files are put together from time to time.

---

## 6. Tables for other tools

- **An address per table**, for CSV, JSON and Parquet, with a choice of columns, simple filters and paging. Large tables are streamed.
- **Signing in** is by access token, in a header or as the password of a basic sign-in (Power BI and Excel use that). A token can be limited to reading chosen tables.
- **The same rules as everywhere:** row-level security, restrictions and the person's role apply. Every download is in the audit log.
- **Ready to paste:** the dataset page gives the text for Python, Power BI, Excel and Apps Script, with column types. Never with the token in the address.
- **Download** a table as CSV or Parquet from its page, for those who may export.

---

## 7. History

- **On or off per dataset**, with how long to keep what: every version, one a day, month-ends. A version can be kept by hand, with a name.
- **See** a dataset as at a date, **compare** two versions (rows added, removed and changed, by key; columns), and **restore** one. A restore makes a new version and deletes nothing.
- **In transforms:** the kept versions as one table with the date of each, for trends over time.
- **Row-level security holds for old versions.** When an old version lacks a column that a rule needs, nobody limited by that rule sees it.

---

## 8. Sensitive datasets and secure erase

- **A dataset marked sensitive** is encrypted with a key of its own before anything is written: table, raw data, history, temporary files and copies elsewhere. A transform that reads it is sensitive too.
- **The key** is kept apart from the files and the database, and is never in a backup. Sensitive datasets are left out of backups.
- **Erase** (admins, by typing its name) destroys the key, the files, the copies on Drive or S3, stored answers, samples and logs, and everything made from it. It first lists what will go.
- **A report** says what was destroyed, and what Opsis cannot reach: files people downloaded, emails, the source, and anything written before the dataset was marked.

---

## 9. Storage places and Drive folders

- **Places** are set up by an admin: Google Drive (with the smallest permission, which sees only what Opsis made) and S3-type storage.
- **Per dataset:** where raw data and history are kept, and whether a copy of the current table goes there too. The current table is always on the local disk as well, so queries never wait for a place.
- **Uploads** run after a refresh, continue where they broke off, and are checked. Files there have readable names and a list, so other tools, or an empty Opsis, can read them.
- **A Drive folder as a source:** new and changed files in a folder are added to a table.

---

## 10. Many-to-many relationships

- Filters and row-level security travel across them, each row at most once.
- Totals by a field of the other side are right for each value, and the grand total counts every row once. The visual says so when its parts add up to more than the total.

---

## 11. Milestones

Each milestone also passes all existing tests and the smoke tests in all three places, and changes no existing result.

**L0. Plan and proof.**
- This brief, ADRs for the main choices, and three trials of the riskiest parts.
- *Done when:*
  - The libraries run on a processor without AVX2, or the plan says what to do instead.
  - It is known whether encrypted files can be queried through the locked connection.
  - A script container cannot reach Opsis, its database or the computer it runs on.

**L1. Python scripts.**
- Section 3.
- *Done when:*
  - A script pulls several pages from a test API with a key, runs twice, and loads each row once.
  - It runs on a schedule, and a slow script does not hold up a refresh.
  - Attempts to reach the database, Opsis, its files and another script's keys fail.
  - No key appears in a log, an error, an API answer or the audit log (a test searches for them).
  - An editor and an access token can neither read nor change a script.

**L2. Raw data, and editing a dataset.**
- Section 4.
- *Done when:*
  - A table rebuilt with its source switched off is identical.
  - A value that was emptied comes back after its column's type is changed.
  - A dataset changes from replacing to merging without being made again.

**L3. Growing tables.**
- Section 5.
- *Done when:*
  - Random inserts, changes and deletes, loaded step by step, give the same rows as a full load each time.
  - Two files with different columns become one table.
  - A merge of a few rows into a large table rewrites only a few files.

**L4. Tables for other tools.**
- Section 6.
- *Done when:*
  - Python reads a table of a million rows as Parquet, with memory in Opsis staying flat.
  - Somebody with row-level security gets only their own rows, in every format.
  - Power BI loads a table with its types (checked once by hand).

**L5. History.**
- Section 7.
- *Done when:*
  - A restored version gives the same digest as it did on its day.
  - The rules of what is kept leave exactly the versions they should, tested over two years of made-up dates.

**L6. Sensitive datasets and secure erase.**
- Section 8.
- *Done when:*
  - After an erase, a search of every byte of the data, database and backup volumes finds no trace of a marker text.
  - A backup made while the dataset existed holds nothing of it.

**L7. Google Drive and S3-type storage.**
- Section 9.
- *Done when:*
  - An upload that is cut off continues and ends up complete.
  - A dataset comes back from its place alone.
  - Dashboards are as fast as before.

**L8. Many-to-many relationships.**
- Section 10.
- *Done when:* results match hand-written SQL, with filters, row-level security and totals, for a set of random tables.

**L9. Large tables and release.**
- Limits measured with the largest table that fits the test computer; what a 100 GB table needs; DuckDB's future on the server's processor (version 2 built for it, or staying on 1.5); moving my stack; version 3.0.0.
- *Done when:* a copy of my data gives identical results before and after.

---

## 12. Non-goals

- Documents, images and streaming data. Petabytes.
- Other tools writing into Opsis's tables.
- An outside table format or catalog service now (ADR-045 says why, and what keeps that door open).
- Scripts in other languages, and scripts that change Opsis.
- AI agents writing scripts.
- Bulk loading from Salesforce.

---

**Start with L0.** Ask me before you assume anything that changes what I can see or what leaves my machine.
