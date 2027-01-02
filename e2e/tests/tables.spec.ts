// L4 (v3): tables for other tools. A table is downloaded from its page, the page gives the text
// for each tool, and a token for one table reads that table, with nothing else around it.
import { readFile } from "node:fs/promises";
import { type Page, expect, test } from "@playwright/test";
import { baseURL } from "../playwright.config";
import { type Fixture, api, createDataset, removeFixture, watchPage } from "./helpers";

const ROWS = "id,fund,amount,day\n1,Arts,10.5,2026-07-01\n2,Zoë's,20,2026-07-02\n3,Arts,,2026-07-03\n";
const card = (page: Page) => page.locator("section").filter({ has: page.getByRole("heading", { name: "Use in other tools" }) });

/** What a click on a download link saves. */
async function download(page: Page, link: string): Promise<{ name: string; content: Buffer }> {
  const [file] = await Promise.all([page.waitForEvent("download"), card(page).getByRole("link", { name: link }).click()]);
  return { name: file.suggestedFilename(), content: await readFile((await file.path())!) };
}

test("L4: a table is downloaded, and read by other tools with a token of its own", async ({ page, playwright }) => {
  test.setTimeout(120_000);
  const problems = watchPage(page);
  const label = `Report ${Date.now().toString(36)}`;
  let fixture: Fixture | undefined;
  try {
    await page.goto("datasets");
    const signIn = (await api(page, "GET", "api/config")).authMode !== "none";
    fixture = await createDataset(page, ROWS);
    const table = (await api(page, "GET", `api/datasets/${fixture.datasetId}`)).name as string;
    const address = new URL(`api/tables/${table}`, baseURL).toString();
    await page.goto(`datasets/${fixture.datasetId}`);

    await test.step("downloads are files with every row", async () => {
      const csv = await download(page, "Download CSV");
      expect(csv.name).toBe(`${table}.csv`);
      expect(csv.content.toString("utf8")).toBe(
        '\ufeff"id","fund","amount","day"\n1,"Arts",10.5,2026-07-01\n2,"Zoë\'s",20,2026-07-02\n3,"Arts",,2026-07-03\n',
      );
      const parquet = await download(page, "Download Parquet");
      expect(parquet.name).toBe(`${table}.parquet`);
      expect(parquet.content.subarray(0, 4).toString() + parquet.content.subarray(-4).toString()).toBe("PAR1PAR1");
    });

    await test.step("each tool has its text, with this address and the columns' types", async () => {
      const tool = card(page).getByLabel("Read it from another tool");
      await tool.selectOption("Python");
      await expect(card(page).getByLabel("Text for Python")).toContainText(`"${address}.parquet"`);
      for (const other of ["Power BI", "Excel"]) {
        await tool.selectOption(other);
        const text = card(page).getByLabel(`Text for ${other}`);
        await expect(text).toContainText(`Web.Contents("${baseURL.replace(/\/$/, "")}", [RelativePath = "api/tables/${table}.csv"`);
        await expect(text).toContainText('{"amount", type number}');
        await expect(text).toContainText('{"day", type date}');
        await expect(card(page).getByText(signIn ? "choose Basic" : "choose Anonymous")).toBeVisible();
      }
      await tool.selectOption("Google Sheets");
      await expect(card(page).getByLabel("Text for Google Sheets")).toContainText('const TEXT = ["fund"];');
      await expect(card(page).getByRole("note")).toContainText("Google cannot reach localhost");
    });

    await test.step("a token is made for this table", async () => {
      const link = card(page).getByRole("link", { name: "Make an access token for this table" });
      if (signIn) await link.first().click();
      else await page.goto(`tokens?table=${fixture!.datasetId}`);
      await expect(page.getByRole("radio", { name: /Only read the tables/ })).toBeChecked();
      await expect(page.getByRole("checkbox", { name: new RegExp(table) })).toBeChecked();
      await page.getByLabel("Name").fill(label);
      await page.getByRole("button", { name: "Create token" }).click();
    });
    const secret = (await page.getByLabel("New access token").innerText()).trim();
    const row = page.getByRole("row").filter({ hasText: label });
    await expect(row).toContainText(`only read ${table}`);

    // A tool: no session, and an address as the page gave it.
    const tools = await playwright.request.newContext({ storageState: { cookies: [], origins: [] } });
    const basic = { Authorization: `Basic ${Buffer.from(`report:${secret}`).toString("base64")}` };
    const bearer = { Authorization: `Bearer ${secret}` };
    await test.step("the token reads its table, and opens nothing else", async () => {
      const json = await tools.get(`${address}.json?columns=id,amount&filter=amount:notnull&sort=-id`, { headers: bearer });
      expect(await json.json()).toEqual([{ id: 2, amount: 20 }, { id: 1, amount: 10.5 }]);
      const csv = await tools.get(`${address}.csv?limit=1&offset=1`, { headers: basic });
      expect(await csv.text()).toBe('"id","fund","amount","day"\n2,"Zoë\'s",20,2026-07-02\n');
      const list = await (await tools.get(new URL("api/tables", baseURL).toString(), { headers: basic })).json();
      expect(list.tables.map((found: { name: string }) => found.name)).toEqual([table]);
      for (const path of ["api/datasets", "api/me", "api/dashboards"]) {
        expect((await tools.get(new URL(path, baseURL).toString(), { headers: bearer })).status(), path).toBe(401);
      }
      if (signIn) {
        const refused = await tools.get(`${address}.csv`);
        expect([refused.status(), refused.headers()["www-authenticate"]]).toEqual([401, expect.stringContaining("Basic")]);
      }
    });

    await test.step("revoked, it reads nothing", async () => {
      await page.getByRole("button", { name: `Revoke ${label}` }).click();
      await expect(row).toContainText("Revoked");
      expect((await tools.get(`${address}.csv`, { headers: basic })).status()).toBe(401);
      await page.getByRole("button", { name: `Delete ${label}` }).click();
      await expect(row).toHaveCount(0);
    });
    await tools.dispose();

    await test.step("every reading is in the audit log, and nothing that was refused", async () => {
      const entries = (await api(page, "GET", "api/audit?action=table.read&limit=50")).entries as any[];
      const mine = entries.filter((entry) => entry.detail.table === table);
      expect(mine.map((entry) => [entry.detail.format, entry.detail.token ?? null]).reverse()).toEqual([
        ["csv", null], ["parquet", null], ["json", secret.slice(0, 16)], ["csv", secret.slice(0, 16)],
      ]);
    });
    expect(problems).toEqual([]);
  } finally {
    await removeFixture(page, fixture, []);
  }
});

test("L4: a transform's table is there too", async ({ page }) => {
  test.setTimeout(120_000);
  const problems = watchPage(page);
  let fixture: Fixture | undefined;
  let transform = "";
  try {
    await page.goto("datasets");
    fixture = await createDataset(page, ROWS);
    const source = (await api(page, "GET", `api/datasets/${fixture.datasetId}`)).name as string;
    const name = `${source}_arts`.slice(0, 63);
    const steps = [{ id: "s1", name: "Arts", sql: `SELECT id, amount FROM ${source} WHERE fund = 'Arts'` }];
    transform = (await api(page, "POST", "api/transforms", { definition: { name, mode: "steps", steps } })).id;
    await expect
      .poll(async () => (await api(page, "GET", `api/datasets/${transform}`)).snapshot?.rowCount, { timeout: 60_000 })
      .toBe(2);
    await page.goto(`transforms/${transform}`);
    await page.getByRole("tab", { name: "Use in other tools" }).click();
    const [file] = await Promise.all([page.waitForEvent("download"), page.getByRole("link", { name: "Download CSV" }).click()]);
    expect((await readFile((await file.path())!)).toString("utf8")).toBe('\ufeff"id","amount"\n1,10.5\n3,\n');
    expect(problems).toEqual([]);
  } finally {
    if (transform) await api(page, "DELETE", `api/transforms/${transform}`);
    await removeFixture(page, fixture, []);
  }
});
