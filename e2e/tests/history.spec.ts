// L5 (v3): the history of a table. Earlier versions are looked at, compared and brought back on
// the dataset's page, one is kept under a name, and SQL reads them by their day.
import { type Page, expect, test } from "@playwright/test";
import { type Fixture, api, createDataset, removeFixture, uploadCsv, watchPage } from "./helpers";

const card = (page: Page, name: string) => page.locator("section").filter({ has: page.getByRole("heading", { name, exact: true }) });

/** The table has this many rows, and nothing is loading. */
async function settled(page: Page, id: string, count: number): Promise<void> {
  await expect
    .poll(
      async () => {
        const found = await api(page, "GET", `api/datasets/${id}`);
        return [found.lastJob?.status, found.snapshot?.rowCount];
      },
      { timeout: 60_000 },
    )
    .toEqual(["succeeded", count]);
}

test("L5: earlier versions of a table", async ({ page }) => {
  test.setTimeout(150_000);
  const problems = watchPage(page);
  let fixture: Fixture | undefined;
  try {
    await page.goto("datasets");
    fixture = await createDataset(page, "id,fund,amount\n1,Arts,10\n2,Science,20\n3,Law,30\n");
    const id = fixture.datasetId;
    await page.goto(`datasets/${id}`);
    const history = card(page, "History");
    const versions = history.getByRole("region", { name: /^Versions of / }).getByRole("row");
    const first = versions.last();
    await expect(first).toContainText("Current");
    const before = await versions.count(); // with the head

    await test.step("history is off until somebody switches it on", async () => {
      await expect(history.getByRole("status").first()).toContainText("Off: the newest 3 versions stay");
      await expect(history.getByRole("button", { name: "Save" })).toBeDisabled();
      await history.getByRole("checkbox", { name: "Keep history" }).check();
      const daily = history.getByLabel("The last one of each day, for how many days");
      await expect(daily).toHaveValue("30");
      await daily.fill("x");
      await expect(history.getByText("A whole number from 0 to 3660.")).toBeVisible();
      await daily.fill("14");
      await history.getByRole("button", { name: "Save" }).click();
      await expect(history.getByRole("status").first()).toContainText(
        "On: one version a day for 14 days and one a month for 24 months. The newest 3 always stay.",
      );
      await expect(history.getByRole("button", { name: "Save" })).toBeDisabled();
    });

    await test.step("another load is another version, and the two are compared", async () => {
      const connection = (await api(page, "GET", `api/datasets/${id}`)).connectionId;
      const added = await uploadCsv(page, "more.csv", "id,fund,amount\n4,Arts,40\n5,Arts,50\n");
      await api(page, "POST", `api/connections/${connection}/files`, { add: [added.file] });
      await settled(page, id, 5);
      await page.reload();
      await expect(versions).toHaveCount(before + 1);
      await history.getByLabel("What tells rows apart").selectOption({ label: "id" });
      await history.getByRole("button", { name: "Compare" }).click();
      await expect(history.getByText("2 rows are new.")).toBeVisible();
      const differing = history.getByRole("region", { name: "Rows that differ" });
      await expect(differing.getByRole("row")).toHaveText([/Row\s*id/, /New4Arts40/, /New5Arts50/]);
    });

    await test.step("an earlier one is looked at, with its own rows", async () => {
      await first.getByRole("button", { name: "Look at it" }).click();
      const shown = page.getByRole("dialog");
      await expect(shown.getByRole("status")).toContainText("3 rows, 3 columns.");
      await shown.getByLabel(/^Search Rows of/).fill("science");
      await expect(shown.getByRole("status")).toContainText("1 row match");
      await shown.getByRole("button", { name: "Close" }).click();
      await expect(shown).toHaveCount(0);
    });

    await test.step("one is kept under a name, and let go", async () => {
      await first.getByRole("button", { name: "Keep this one" }).click();
      await first.getByLabel("Name of this version").fill("The first three");
      await first.getByRole("button", { name: "Keep", exact: true }).click();
      await expect(first).toContainText("The first three");
      await first.getByRole("button", { name: "Let go" }).click();
      await expect(first.getByRole("button", { name: "Keep this one" })).toBeVisible();
      await first.getByRole("button", { name: "Keep this one" }).click();
      await first.getByLabel("Name of this version").fill("The first three");
      await first.getByRole("button", { name: "Keep", exact: true }).click();
      await expect(first).toContainText("The first three");
    });

    await test.step("one is brought back, as a new version", async () => {
      let asked = "";
      page.once("dialog", (dialog) => {
        asked = dialog.message();
        void dialog.accept();
      });
      await first.getByRole("button", { name: "Bring back" }).click();
      await settled(page, id, 3);
      expect(asked).toContain("with 3 rows? It becomes the newest version, and nothing is deleted.");
      await expect(versions.nth(1)).toContainText("brought back");
      await expect(first).toContainText("The first three");
      await expect(page.getByText("an earlier version", { exact: true })).toBeVisible(); // in the list of refreshes
    });

    await test.step("SQL reads the versions, and the page of a transform has them too", async () => {
      const { name } = await api(page, "GET", `api/datasets/${id}`);
      await expect(history.getByText(`history.${name}`, { exact: true })).toBeVisible();
      const lab = { sql: `SELECT version_date, count(*) AS n FROM history.${name} GROUP BY 1` };
      const config = await api(page, "GET", "api/config");
      if (config.features.sqlLab) expect((await api(page, "POST", "api/sql-lab/run", lab)).rows).toHaveLength(1);
      const definition = { name: `${name}_days`, mode: "steps", steps: [{ id: "s1", name: "One", sql: lab.sql }] };
      const made = await api(page, "POST", "api/transforms", { definition });
      try {
        await settled(page, made.id, 1);
        await page.goto(`transforms/${made.id}`);
        await page.getByRole("tab", { name: "History" }).click();
        await expect(page.getByRole("region", { name: `Versions of ${name}_days` }).getByRole("row")).toHaveCount(2);
        await expect(page.getByRole("button", { name: "Bring back" })).toHaveCount(0);
        await expect(api(page, "PUT", `api/datasets/${id}/history`, { rules: null })).rejects.toThrow("history_used");
      } finally {
        await api(page, "DELETE", `api/transforms/${made.id}`);
      }
    });

    await test.step("switched off, after a question when that deletes versions", async () => {
      await page.goto(`datasets/${id}`);
      await history.getByRole("checkbox", { name: "Keep history" }).uncheck();
      await history.getByRole("button", { name: "Save" }).click();
      await expect(history.getByRole("status").first()).toContainText("Off:");
    });
    expect(problems).toEqual([]);
  } finally {
    await removeFixture(page, fixture, []);
  }
});
