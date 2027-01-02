// L3 (v3): tables that grow. Files with other columns become one table, on the dataset's page.
// Columns that are gone from the source are named, with what uses them.
import { type Page, expect, test } from "@playwright/test";
import { type Fixture, api, createDataset, removeFixture, watchPage } from "./helpers";

const card = (page: Page, name: string) => page.locator("section").filter({ has: page.getByRole("heading", { name, exact: true }) });

const file = (name: string, text: string) => ({ name, mimeType: "text/csv", buffer: Buffer.from(text) });

/** The rows of a dataset once its newest job has ended well, as objects. */
async function rows(page: Page, id: string, count: number): Promise<Record<string, unknown>[]> {
  await expect
    .poll(
      async () => {
        const found = await api(page, "GET", `api/datasets/${id}`);
        return [found.lastJob?.status, found.snapshot?.rowCount];
      },
      { timeout: 60_000 },
    )
    .toEqual(["succeeded", count]);
  const shown = await api(page, "GET", `api/datasets/${id}/preview?limit=100`);
  return shown.rows.map((row: unknown[]) => Object.fromEntries(shown.columns.map((column: any, i: number) => [column.name, row[i]])));
}

test("L3: files with different columns are one table", async ({ page }) => {
  test.setTimeout(120_000);
  const problems = watchPage(page);
  let fixture: Fixture | undefined;
  try {
    await page.goto("datasets");
    fixture = await createDataset(page, "id,fund,amount\n1,Arts,10\n2,Science,20\n");
    const id = fixture.datasetId;
    await page.goto(`datasets/${id}`);
    const files = card(page, "Files");
    const list = files.getByRole("table", { name: "Files of the table" });

    await test.step("one file is there, and a table needs at least one", async () => {
      await expect(list.getByRole("row")).toHaveCount(2); // with the head
      await expect(files.getByRole("button", { name: /^Remove smoke_/ })).toBeDisabled();
      await expect(card(page, "Columns that changed in the source")).toHaveCount(0);
    });

    await test.step("two more are added at once, with other columns", async () => {
      await files.getByLabel("Add files").setInputFiles([
        file("february.csv", "AMOUNT,id,city\n7.5,3,Here\n"),
        file("march.csv", "id, fund ,amount\n4,Arts,n/a\n"),
      ]);
      const found = await rows(page, id, 4);
      expect(found.map((row) => [row.id, row.fund, row.amount, row.city])).toEqual([
        [1, "Arts", "10", null], [2, "Science", "20", null], [3, null, "7.5", "Here"], [4, "Arts", "n/a", null],
      ]);
      await expect(list.getByRole("row")).toHaveCount(4);
      await expect(card(page, "Columns that changed in the source")).toContainText(
        "New: city. Another type: amount (whole number, now text).",
      );
    });

    await test.step("a column says which file a row came from", async () => {
      await files.getByRole("checkbox", { name: /source_file/ }).check();
      await expect.poll(async () => (await rows(page, id, 4)).map((row) => row.source_file)).toEqual([
        expect.stringContaining("smoke_"), expect.stringContaining("smoke_"), "february.csv", "march.csv",
      ]);
      await expect(files.getByRole("checkbox", { name: /source_file/ })).toBeChecked();
    });

    await test.step("a file that does not fit is refused, and nothing changes", async () => {
      await files.getByLabel("Add files").setInputFiles([file("april.xlsx", "not a workbook")]);
      await expect(files.getByRole("alert")).toContainText("cannot be one table");
      await expect(list.getByRole("row")).toHaveCount(4);
    });

    await test.step("a file goes, with its rows, after a question", async () => {
      let asked = "";
      page.once("dialog", (dialog) => {
        asked = dialog.message();
        void dialog.accept();
      });
      await files.getByRole("button", { name: "Remove march.csv" }).click();
      expect((await rows(page, id, 3)).map((row) => row.amount)).toEqual([10, 20, 7.5]);
      expect(asked).toBe("Delete the file march.csv, and its rows from the table?");
      await expect(list).not.toContainText("march.csv");
    });
    // The refused file is the one answer that is not a success.
    expect(problems.filter((problem) => !problem.includes("422"))).toEqual([]);
  } finally {
    await removeFixture(page, fixture, []);
  }
});

test("L3: columns that are gone are named with what uses them, and deleted rows are counted", async ({ page }) => {
  let fixture: Fixture | undefined;
  try {
    await page.goto("datasets");
    fixture = await createDataset(page);
    // As if the file were a table of a database, which grows (backend/tests/test_growing.py).
    await page.route(`**/api/datasets/${fixture.datasetId}`, async (route) => {
      const response = await route.fetch();
      const found = await response.json();
      const at = "2027-01-02T03:04:05Z";
      found.columnChanges = {
        missing: [
          { column: "channel", kept: true, uses: [{ kind: "dashboard", name: "Giving", id: "x" }], hidden: 1 },
          { column: "ratio", kept: false, uses: [], hidden: 0 },
        ],
        log: [{ at, new: [], gone: ["channel", "ratio"], types: [] }, { at, new: ["fund"], gone: [], types: [] }],
      };
      found.raw.loads = [{ ...found.raw.loads[0], id: "b", starts: false, goneRows: 2 }, ...found.raw.loads];
      await route.fulfill({ response, json: found });
    });
    await page.goto(`datasets/${fixture.datasetId}`);
    const changes = card(page, "Columns that changed in the source");
    await expect(changes.getByRole("list", { name: "Columns that are gone" }).getByRole("listitem")).toHaveText([
      "channel is not in the source any more. The table keeps it for the rows that it has, and new rows have no value there. " +
        "It is used by the dashboard Giving and 1 more that you may not see.",
      "ratio is not in the source any more. The table does not have it either.",
    ]);
    await changes.getByText("What changed, and when").click();
    await expect(changes.getByText("New: fund.")).toBeVisible();
    const raw = card(page, "Raw data");
    await raw.getByText("The loads", { exact: true }).click();
    await expect(raw.getByRole("table")).toContainText("Added to it, and 2 deleted rows went");
  } finally {
    await removeFixture(page, fixture, []);
  }
});
