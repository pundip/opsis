// L2 (v3): raw data, and editing a dataset. A table is made again from what its loads brought,
// without the source: here its connection is gone from the disk by then. An edit says what it
// does and what uses the columns that go, before it is made. SQL reads raw data by name.
import { type Page, expect, test } from "@playwright/test";
import { type Fixture, CSV, api, createDataset, removeFixture, watchPage } from "./helpers";

const card = (page: Page, name: string) => page.locator("section").filter({ has: page.getByRole("heading", { name, exact: true }) });

/** Waits until the newest job of a dataset has ended well. */
async function settled(page: Page, id: string): Promise<any> {
  let found: any;
  await expect
    .poll(async () => (found = await api(page, "GET", `api/datasets/${id}`)).lastJob?.status, { timeout: 60_000 })
    .toBe("succeeded");
  return found;
}

test("L2: a table is made again from its raw data, and a dataset is changed after it was made", async ({ page }) => {
  test.setTimeout(180_000);
  const problems = watchPage(page);
  let fixture: Fixture | undefined;
  let transform = "";
  try {
    await page.goto("datasets");
    fixture = await createDataset(page, CSV.replace("300", "n/a"));
    const { datasetId: id, dataset: name } = fixture;
    await page.goto(`datasets/${id}`);
    const raw = card(page, "Raw data");
    const types = card(page, "Column types");

    await test.step("the page says what is kept, and how much", async () => {
      await expect(raw.getByRole("status")).toContainText(/ in \d loads?\./);
      await expect(raw.getByRole("combobox", { name: "Raw data" })).toHaveValue("3");
      await raw.getByText("The loads", { exact: true }).click();
      await expect(raw.getByRole("table")).toContainText("the table is made from it");
    });

    await test.step("a type is changed, and a value comes back when it is changed again", async () => {
      await expect(types).toContainText("without asking the source");
      const amounts = async () => {
        const found = await api(page, "GET", `api/datasets/${id}/preview?limit=10`);
        const at = found.columns.findIndex((column: any) => column.name === "amount");
        return found.rows.map((row: unknown[]) => row[at]);
      };
      for (const [choice, expected] of [
        ["Whole number", [100, 200, null, 400]],
        ["As the source gives it", ["100", "200", "n/a", "400"]],
      ] as const) {
        await types.getByLabel("Type of amount").selectOption({ label: choice });
        await types.getByRole("button", { name: "Save and rebuild" }).click();
        await expect(types.getByRole("status")).toContainText("being rebuilt");
        expect((await settled(page, id)).lastJob.fromRaw).toBe(true);
        expect(await amounts()).toEqual(expected);
      }
      await expect(page.getByText("from raw data").first()).toBeVisible();
      await page.reload();
      await raw.getByRole("button", { name: "Make the table again" }).click();
      await expect.poll(async () => (await api(page, "GET", `api/datasets/${id}/snapshots`))[0].mode).toBe("rebuilt");
      await settled(page, id);
    });

    await test.step("an edit says what it does and who it hurts, before it is made", async () => {
      const steps = [{ id: "s1", name: "Step 1", sql: `SELECT fund, channel FROM ${name}` }];
      const definition = { name: `${name}_t`, label: "Uses the channel", mode: "steps", steps };
      transform = (await api(page, "POST", "api/transforms", { definition })).id;
      await settled(page, transform);

      await page.getByRole("button", { name: "Edit", exact: true }).click();
      const form = page.getByRole("form", { name: "Edit the dataset" });
      await expect(form.getByRole("button", { name: "See what changes" })).toBeDisabled();
      await form.getByLabel("Display name").fill("Gifts, renamed");
      await expect(form.getByRole("button", { name: "Save", exact: true })).toBeEnabled(); // a name needs no plan
      await form.getByLabel("Columns", { exact: true }).selectOption("some");
      for (const column of ["channel", "amount"]) await form.getByRole("checkbox", { name: column, exact: true }).uncheck();
      await form.getByRole("button", { name: "See what changes" }).click();
      const plan = form.getByRole("status", { name: "What the change does" });
      await expect(plan).toContainText("Every row is loaded again");
      await expect(plan).toContainText("Columns that go: channel, amount.");
      await expect(plan).toContainText("channel is used by the transform Uses the channel. That stops working.");
      // A change of mind: the plan is of the change as it is now.
      await form.getByRole("checkbox", { name: "channel", exact: true }).check();
      await expect(plan).toHaveCount(0);
      await form.getByRole("button", { name: "See what changes" }).click();
      await expect(plan).toContainText("Columns that go: amount.");
      await expect(plan.getByRole("listitem")).toHaveCount(0);
      await form.getByRole("button", { name: "Save and load again" }).click();
      await expect(form).toHaveCount(0);
      await expect(page.getByRole("heading", { level: 1, name: "Gifts, renamed" })).toBeVisible();
      const found = await settled(page, id);
      expect(found.snapshot.columns.map((column: any) => column.name)).toEqual(["id", "fund", "channel", "gift_date"]);
      expect(found.name).toBe(name);
      await settled(page, transform); // built again after it
    });

    await test.step("keeping none deletes what there is, after a question", async () => {
      await page.reload();
      await raw.getByRole("combobox", { name: "Raw data" }).selectOption("0");
      page.once("dialog", (dialog) => void dialog.dismiss());
      await raw.getByRole("button", { name: "Save", exact: true }).click();
      await expect(raw.getByRole("button", { name: "Save", exact: true })).toBeEnabled();
      expect((await api(page, "GET", `api/datasets/${id}`)).raw.count).toBeGreaterThan(0);
      let asked = "";
      page.once("dialog", (dialog) => {
        asked = dialog.message();
        void dialog.accept();
      });
      await raw.getByRole("button", { name: "Save", exact: true }).click();
      await expect(raw.getByRole("status")).toHaveText("None is kept.");
      expect(asked).toContain('raw data of "Gifts, renamed"?');
      await expect(raw.getByRole("button", { name: "Make the table again" })).toBeDisabled();
      await expect(types).toContainText("Saving loads every row again from the source.");
    });

    await test.step("it is switched on for every dataset at once", async () => {
      await page.goto("datasets");
      page.once("dialog", (dialog) => void dialog.accept());
      await page.getByRole("button", { name: "Keep it for all" }).click();
      await expect(page.getByText(/Raw data is kept for/)).toHaveCount(0);
      expect((await api(page, "GET", `api/datasets/${id}`)).raw.keep).toBe(3);
    });
    expect(problems).toEqual([]);
  } finally {
    if (transform) await api(page, "DELETE", `api/datasets/${transform}`).catch(() => undefined);
    await removeFixture(page, fixture, []);
  }
});

test("L2: the edit form asks for a cursor and a key where the way of loading needs them", async ({ page }) => {
  let fixture: Fixture | undefined;
  try {
    await page.goto("datasets");
    fixture = await createDataset(page);
    // As if the file were a table of a database, which can be merged.
    await page.route("**/api/connections/*/streams", async (route) => {
      const response = await route.fetch();
      const merging = { supportedModes: ["full", "append", "merge"], cursorCandidates: ["id", "gift_date"], primaryKey: ["id"] };
      await route.fulfill({ response, json: (await response.json()).map((stream: object) => ({ ...stream, ...merging })) });
    });
    await page.goto(`datasets/${fixture.datasetId}`);
    await page.getByRole("button", { name: "Edit", exact: true }).click();
    const form = page.getByRole("form", { name: "Edit the dataset" });
    await form.getByLabel("Refresh mode").selectOption("merge");
    await expect(form.getByLabel("Cursor column")).toHaveValue("id");
    await expect(form.getByRole("group", { name: "Key" }).getByRole("checkbox", { name: "id", exact: true })).toBeChecked();
    await form.getByLabel("Cursor column").selectOption("gift_date");
    await form.getByRole("checkbox", { name: "Remove rows that were deleted in the source" }).check();
    const asked = page.waitForRequest((request) => request.url().endsWith("/plan"));
    await form.getByRole("button", { name: "See what changes" }).click();
    expect((await asked).postDataJSON()).toEqual({
      refreshMode: "merge", cursorField: "gift_date", primaryKey: ["id"], removeDeleted: true,
    });
    // It is a file after all: what the server says is shown at each field, and nothing changed.
    await expect(form.getByRole("alert")).toHaveText(["This table supports: full.", "Choose a cursor column: none available."]);
    await form.getByRole("button", { name: "Cancel" }).click();
    await expect(form).toHaveCount(0);
    expect((await api(page, "GET", `api/datasets/${fixture.datasetId}`)).refreshMode).toBe("full");
  } finally {
    await removeFixture(page, fixture, []);
  }
});

test("L2: a new dataset says how much raw data it keeps", async ({ page }) => {
  let fixture: Fixture | undefined;
  let made = "";
  try {
    await page.goto("datasets");
    fixture = await createDataset(page);
    await page.reload();
    await page.getByRole("button", { name: "New dataset" }).click();
    await page.getByLabel("Connection").selectOption(fixture.connectionId);
    await page.getByLabel("Table *").selectOption({ index: 1 });
    await expect(page.getByLabel("Raw data")).toHaveValue("3");
    await page.getByLabel("Raw data").selectOption({ label: "Keep the newest load" });
    await page.getByLabel("Dataset name *").fill(`${fixture.dataset}_b`);
    await page.getByRole("button", { name: "Create and refresh" }).click();
    await expect(page).toHaveURL(/\/datasets\/[0-9a-f-]{36}$/);
    made = page.url().split("/").pop()!;
    expect((await settled(page, made)).raw).toMatchObject({ keep: 1, count: 1, canRebuild: true, sqlName: null });
  } finally {
    if (made) await api(page, "DELETE", `api/datasets/${made}`).catch(() => undefined);
    await removeFixture(page, fixture, []);
  }
});
