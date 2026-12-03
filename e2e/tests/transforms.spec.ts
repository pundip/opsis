// V3: the Table view of a dataset; a transform that joins a codes table with gifts,
// trims its codes and adds a calculated column, built mostly from a quick action and
// the agent; its rebuild, with the transform that reads it, when its source
// refreshes; lineage; and SQL Lab, with its history and Save as transform.
import { type Page, expect, test } from "@playwright/test";
import { serverMode } from "../playwright.config";
import { type Fixture, api, createDataset, refreshDataset, removeFixture, watchPage } from "./helpers";

const GIFTS = ["gift_id,code,amount", "1,A1,100", "2,A2,200", "3,A1,300", "4,A3,400"].join("\n");
// Codes as people type them: with stray spaces, so that only trimmed codes join.
const CODES = ["code,label", '"A1  ",Annual fund', '" A2",Appeal', '"A3 ",Bequest'].join("\n");
const withModel = Boolean(process.env.OPSIS_FAKE_MODEL);
const UUID = /transforms\/([0-9a-f-]{36})$/;

/** Replace all the text of the SQL editor on the page, as pasting does. */
async function pasteSql(page: Page, text: string): Promise<void> {
  const editor = page.getByTestId("sql-editor").locator(".monaco-editor");
  await expect(editor).toBeVisible({ timeout: 30_000 });
  await editor.click();
  await page.keyboard.press("ControlOrMeta+A");
  await page.evaluate((value) => {
    const data = new DataTransfer();
    data.setData("text/plain", value);
    const event = new ClipboardEvent("paste", { clipboardData: data, bubbles: true, cancelable: true });
    document.activeElement?.dispatchEvent(event);
  }, text);
}

/** Wait until a transform's data is built from this version of it; a failed build fails at once. */
async function built(page: Page, id: string, version: number): Promise<any> {
  let found: any;
  await expect
    .poll(
      async () => {
        found = await api(page, "GET", `api/transforms/${id}`);
        if (found.lastJob?.status === "failed") return `failed: ${found.lastJob.error}`;
        return found.lastJob?.status === "succeeded" ? found.builtVersion : null;
      },
      { timeout: 60_000 },
    )
    .toBe(version);
  return found;
}

test("V3: the Table view, a transform from quick actions and the agent, its rebuild, lineage and SQL Lab", async ({ page }) => {
  test.setTimeout(300_000);
  const problems = watchPage(page);
  let gifts: Fixture | undefined;
  let codes: Fixture | undefined;
  const transforms: string[] = []; // deleted newest first: what reads a transform goes before it
  await page.goto("datasets");
  const me = await api(page, "GET", "api/me");
  // With sign-in nobody may use the workspace key until an admin allows them.
  if (serverMode) await api(page, "PUT", "api/assistant-access/grants", { grantee: `user:${me.id}`, allowed: true });
  try {
    gifts = await createDataset(page, GIFTS);
    codes = await createDataset(page, CODES);
    const name = `codes_${codes.stamp}`;

    await test.step("the Table view filters, sorts and profiles the rows on the server", async () => {
      await page.goto(`datasets/${codes!.datasetId}`);
      const grid = page.getByRole("grid", { name: `Rows of ${codes!.dataset}` });
      await expect(grid.getByRole("gridcell", { name: "Annual fund" })).toBeVisible();
      await expect(page.getByText("3 rows, 2 columns.")).toBeVisible();
      await page.getByLabel("Filter label").fill("app");
      await expect(page.getByText("1 row match, 2 columns.")).toBeVisible();
      await expect(grid.getByRole("gridcell", { name: "Annual fund" })).toHaveCount(0);
      await page.getByLabel("Filter label").fill("");
      await expect(page.getByText("3 rows, 2 columns.")).toBeVisible();
      await page.getByRole("button", { name: "Sort by label" }).click();
      await page.getByRole("button", { name: "Sort by label" }).click();
      await expect(grid.getByRole("columnheader", { name: /Column label/ })).toHaveAttribute("aria-sort", "descending");
      await page.getByRole("button", { name: "Column code" }).click();
      const profile = page.getByRole("region", { name: "Profile of code" });
      await expect(profile).toContainText("Distinct values");
      await expect(profile.getByRole("table", { name: "Most common values of code" })).toBeVisible();
    });

    await test.step("a quick action starts a transform: its step trims the codes", async () => {
      await page.getByRole("region", { name: "Quick actions on code" }).getByRole("button", { name: "Trim spaces" }).click();
      await expect(page).toHaveURL(/transforms\/new$/);
      const steps = page.getByRole("list", { name: "Steps" });
      await expect(steps).toContainText("Source");
      await expect(steps).toContainText("Trim code");
      await expect(page.getByRole("grid", { name: "Preview of Trim code" })).toBeVisible({ timeout: 30_000 });
      await page.getByLabel(/^Name/).fill(name); // "Name *": it is required
      await page.getByRole("button", { name: "Create and build" }).click();
      await expect(page).toHaveURL(UUID);
      transforms.unshift(UUID.exec(page.url())![1]!);
      await built(page, transforms[0]!, 1);
      // Only trimmed codes equal "A2" exactly.
      const trimmed = await api(page, "POST", `api/datasets/${transforms[0]}/rows`, {
        offset: 0,
        limit: 10,
        filters: [{ column: "code", op: "eq", value: "A2" }],
      });
      expect(trimmed.rowCount).toBe(1);
    });

    await test.step("a step joins the gifts and the agent adds a calculated column", async () => {
      await page.getByRole("button", { name: "Add step" }).click();
      await pasteSql(page, `SELECT g.gift_id, g.amount, c.label\nFROM ${gifts!.dataset} AS g\nJOIN prev AS c ON c.code = g.code`);
      await page.getByRole("button", { name: "Preview", exact: true }).click();
      await expect(page.getByRole("grid", { name: "Preview of Step 3" }).getByRole("button", { name: "Column gift_id" })).toBeVisible();
      await expect(page.getByText(/^4 rows in \d+ ms\./)).toBeVisible();

      await page.getByRole("button", { name: "Add step" }).click();
      if (withModel) {
        const agent = page.getByRole("region", { name: "Ask the agent" });
        await agent.getByLabel("What should the SQL do?").fill("Add the amount with GST");
        await agent.getByRole("button", { name: "Ask", exact: true }).click();
        await expect(agent.getByText("Adds the amount with 10% GST, keeping every column.")).toBeVisible({ timeout: 60_000 });
        await expect(agent.getByRole("list", { name: "What the agent tried" })).toContainText("Try 1: it ran");
        await agent.getByRole("button", { name: "Use this SQL" }).click();
      } else {
        await pasteSql(page, "SELECT *, amount * 1.1 AS amount_with_gst\nFROM prev");
      }
      await page.getByRole("button", { name: "Preview", exact: true }).click();
      await expect(page.getByRole("grid", { name: "Preview of Step 4" }).getByRole("button", { name: "Column amount_with_gst" })).toBeVisible();
      await page.getByLabel("Note for this version").fill("Join the gifts and add GST");
      const saving = page.waitForResponse((r) => r.request().method() === "PUT" && r.url().endsWith(`api/transforms/${transforms[0]}`));
      await page.getByRole("button", { name: "Save and build" }).click();
      expect((await saving).status()).toBe(200);
      await expect(page.getByRole("status").filter({ hasText: /^Saved/ })).toBeVisible();
      const saved = await built(page, transforms[0]!, 2);
      expect(saved.inputs.sort()).toEqual([codes!.dataset, gifts!.dataset].sort());
      expect(saved.snapshot.rowCount).toBe(4);
      expect(saved.snapshot.columns.map((c: { name: string }) => c.name)).toEqual(["gift_id", "amount", "label", "amount_with_gst"]);
    });

    await test.step("versions show what changed", async () => {
      await page.reload();
      await page.getByRole("tab", { name: "Versions" }).click();
      await page.getByRole("button", { name: "Compare with the newest" }).click();
      const changes = page.getByRole("region", { name: "Changes from version 1 to 2" });
      await expect(changes).toContainText('Step "Step 3" added');
      await expect(changes).toContainText('Step "Step 4" added');
    });

    await test.step("a refresh of its source rebuilds it, then what reads it, as one chain", async () => {
      const totals = await api(page, "POST", "api/transforms", {
        definition: {
          name: `totals_${codes!.stamp}`,
          mode: "steps",
          steps: [{ id: "totals", name: "Totals", sql: `SELECT label, SUM(amount) AS total\nFROM ${name}\nGROUP BY label` }],
        },
      });
      transforms.unshift(totals.id);
      await built(page, totals.id, 1);
      const [before] = await api(page, "GET", `api/jobs?datasetId=${totals.id}&limit=1`);
      await refreshDataset(page, codes!.datasetId);
      await expect
        .poll(
          async () => {
            const [last] = await api(page, "GET", `api/jobs?datasetId=${totals.id}&limit=1`);
            return last && last.id !== before?.id && last.chainId ? last.status : "not yet";
          },
          { timeout: 60_000 },
        )
        .toBe("succeeded");
      await page.goto("jobs");
      // The refresh, then the build of the transform, then the build of what reads it.
      const chain = page.getByRole("row", { name: "Chain of 3 jobs" }).first();
      await expect(chain).toContainText("started by the refresh of");
    });

    await test.step("lineage shows what reads what and leads to it", async () => {
      await page.goto("lineage");
      await expect(page.getByLabel(`Transform ${name}`, { exact: true })).toBeVisible({ timeout: 30_000 });
      await expect(page.getByLabel(`Dataset ${gifts!.dataset}`, { exact: true })).toBeVisible();
      await page.getByLabel(`Transform totals_${codes!.stamp}`, { exact: true }).click();
      await expect(page).toHaveURL(new RegExp(`transforms/${transforms[0]}$`));
    });

    await test.step("SQL Lab runs a query as you, keeps it, explains it and saves it as a transform", async () => {
      const config = await api(page, "GET", "api/config");
      expect(config.features.sqlLab).toBe(true); // on in every smoke stage, the server one too
      await page.goto("sql-lab");
      const sql = `SELECT label, COUNT(*) AS n\nFROM ${name}\nGROUP BY label\nORDER BY label`;
      await pasteSql(page, sql);
      await page.getByRole("button", { name: "Run", exact: true }).click();
      await expect(page.getByRole("grid", { name: "Results" }).getByRole("gridcell", { name: "Bequest" })).toBeVisible();
      await expect(page.getByText(/^3 rows in \d+ ms\./)).toBeVisible();
      await page.getByRole("tab", { name: "History" }).click();
      await expect(page.getByRole("list", { name: "Your recent queries" })).toContainText(`FROM ${name}`);
      if (withModel) {
        await page.getByRole("tab", { name: "Ask the agent" }).click();
        await page.getByRole("button", { name: "Explain this SQL" }).click();
        await expect(page.getByText("It counts the rows of each group (the fake model's explanation).")).toBeVisible({ timeout: 60_000 });
      }
      await page.getByRole("button", { name: "Save as transform" }).click();
      const form = page.getByRole("form", { name: "Save as transform" });
      await form.getByLabel(/^Name/).fill(`lab_${codes!.stamp}`);
      await form.getByRole("button", { name: "Save and build" }).click();
      await expect(page).toHaveURL(UUID);
      transforms.unshift(UUID.exec(page.url())![1]!);
      const lab = await built(page, transforms[0]!, 1);
      expect(lab.snapshot.rowCount).toBe(3);
    });

    expect(problems).toEqual([]);
  } finally {
    for (const id of transforms) await api(page, "DELETE", `api/transforms/${id}`).catch(() => undefined);
    await removeFixture(page, codes, []);
    await removeFixture(page, gifts, []);
    if (serverMode) await api(page, "PUT", "api/assistant-access/grants", { grantee: `user:${me.id}`, allowed: null });
  }
});
