// V5: imported visuals. One that an AI wrote, from the prompt to a dashboard; and the
// candlestick example with share prices, a slicer, a newer version and a share link. What a
// visual cannot do is in visual-sandbox.spec.ts.
import { type Locator, type Page, expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { serverMode } from "../playwright.config";
import { type Fixture, KIT, addVisual, api, createDataset, dashboardIdFrom, importModel, installPackage, kitFiles, makePackage, removeFixture, removeVisual, tiles, watchPage } from "./helpers";

const tile = (page: Page, title: string): Locator => tiles(page).filter({ has: page.getByRole("heading", { name: title, exact: true }) });
/** Windows gives back other line ends than it was given. */
const clipboard = async (page: Page): Promise<string> => (await page.evaluate(() => navigator.clipboard.readText())).replaceAll("\r\n", "\n");
const add = (page: Page, role: string, field: string) => page.getByLabel(`Add a field to ${role}`, { exact: true }).selectOption(field);

/** A new dashboard, open in the editor. */
async function newDashboard(page: Page, name: string): Promise<string> {
  await page.goto("dashboards");
  await page.getByLabel("Name of the new dashboard").fill(name);
  await page.getByRole("button", { name: "New dashboard" }).click();
  await expect(page).toHaveURL(/dashboards\/[0-9a-f-]{36}\/edit$/);
  return dashboardIdFrom(page.url());
}

async function save(page: Page, version: number): Promise<void> {
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByRole("status").filter({ hasText: /Saved as version/ })).toHaveText(`Saved as version ${version}`);
}

test("a visual that an AI wrote goes from the prompt, through the playground, to a dashboard", async ({ page, context }) => {
  const problems = watchPage(page);
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  let fixture: Fixture | undefined;
  const dashboards: string[] = [];
  await page.goto("visuals");
  try {
    fixture = await createDataset(page);
    const { dataset, stamp } = fixture;
    let files: { kind: string; name: string; text: string }[] = [];
    /** What an AI says: a few words, and each file in a code block with its name. */
    const answer = (change: (text: string) => string = (text) => text) =>
      ["Here is your visual.", ...files.map(({ kind, name, text }) => `\`\`\`${kind} ${name}\n${change(text)}\n\`\`\``), "Shall I change the colours?"].join("\n\n");

    await test.step("the prompt has what was asked for, and an example of each file", async () => {
      await page.getByLabel("The visual you want").fill("A dot for each fund, further right for more money.");
      await page.getByRole("button", { name: "Copy the prompt" }).click();
      await expect(page.getByRole("button", { name: "Copied" })).toBeVisible();
      const prompt = await clipboard(page);
      expect(prompt.trim().endsWith("A dot for each fund, further right for more money.")).toBe(true);
      expect(prompt).not.toContain("(Replace this line");
      const example = prompt.slice(prompt.indexOf("\n## An example\n"));
      files = [...example.matchAll(/^```(\w+) (\S+)\n([\s\S]*?)\n```$/gm)].map(([, kind, name, text]) => ({
        kind: kind!,
        name: name!,
        text: text!.replace("my_dot_list", `smoke_dots_${stamp}`).replace('"name": "Dot list"', '"name": "Smoke dots"'),
      }));
      expect(files.map(({ name }) => name)).toEqual(["manifest.json", "visual.js", "sample.json"]);
    });

    await test.step("an answer with mistakes is refused, in words for the AI", async () => {
      await page.getByText("Or paste the AI's whole answer").click();
      const text = page.getByLabel("The AI's answer");
      const read = page.getByRole("button", { name: "Import the files in it" });
      await text.fill(answer((each) => each.replace('"version": "1.0.0"', '"version": "one"').replace('"role": "value"', '"role": "amount"')));
      await read.click();
      const alert = page.getByRole("alert");
      await expect(alert).toContainText("manifest.json#/version");
      await alert.getByRole("button", { name: "Copy for the AI" }).click();
      await expect(alert.getByRole("button", { name: "Copied" })).toBeVisible();
      const copied = await clipboard(page);
      expect(copied).toMatch(/^Opsis refused the package:\n\n- manifest\.json#\/version: /);
      expect(copied).toContain("Fix this");

      await text.fill(answer());
      await read.click();
      await expect(page).toHaveURL(/visuals\/uploads\/[0-9a-f-]{36}$/);
    });

    const stage = page.locator("[data-stage]");
    const shown = stage.frameLocator("iframe");
    const sample = JSON.parse(files[2]!.text) as { columns: [string[], number[]] };
    const first = sample.columns[0][0]!;

    await test.step("the playground shows it with its sample data, and what it does", async () => {
      await expect(page.getByRole("heading", { name: "Smoke dots" })).toBeVisible();
      const line = shown.getByRole("button", { name: first });
      await expect(line).toBeVisible();
      await expect(shown.getByRole("button")).toHaveCount(sample.columns[0].length);

      await line.click();
      await expect(page.getByText(/^Selected: /)).toContainText(first);
      await expect(line).toHaveAttribute("aria-pressed", "true");
      await expect(page.getByRole("tooltip")).toContainText(first); // outside its frame
      await line.click();
      await expect(page.getByText("Nothing is selected in it.")).toBeVisible();

      await page.getByLabel("Selected in another visual").selectOption("null");
      await line.hover();
      await expect(page.getByRole("tooltip")).toContainText("Selected");
      await page.getByLabel("Selected in another visual").selectOption("");

      await page.getByLabel("Show the amounts").uncheck();
      await expect(line).toHaveText(first);
      const background = () => shown.locator("body").evaluate((body) => getComputedStyle(body).backgroundColor);
      const light = await background();
      await page.getByRole("button", { name: "Dark", exact: true }).click();
      await expect.poll(background).not.toBe(light);
      await page.getByRole("button", { name: "Smallest" }).click();
      await expect.poll(async () => (await stage.boundingBox())!.width).toBeLessThan(400);
      await expect(page.getByText("Nothing. Errors, messages from host.log")).toBeVisible();
    });

    await test.step("and with the rows of a dataset", async () => {
      await page.getByRole("radio", { name: "A dataset" }).check();
      await page.getByLabel("Dataset", { exact: true }).selectOption(dataset);
      await expect(stage).toContainText("This visual also needs: Category, Value.");
      await add(page, "Category", `${dataset}.fund`);
      await add(page, "Value", `${dataset}.total_amount`);
      await expect(shown.getByRole("button", { name: "Library" })).toBeVisible();
      await expect(shown.getByRole("button")).toHaveCount(2);
    });

    await test.step("installed, it is a visual like any other in the editor", async () => {
      await page.getByRole("button", { name: "Install", exact: true }).click();
      await expect(page.getByRole("status")).toContainText("Smoke dots 1.0.0 is installed.");
      dashboards.push(await newDashboard(page, `Dots ${stamp}`));
      await addVisual(page, "Smoke dots", dataset, []);
      await add(page, "Category", `${dataset}.fund`);
      await add(page, "Value", `${dataset}.total_amount`);
      await page.getByLabel("Title", { exact: true }).fill("Funds");
      await expect(page.getByText("Imported: version 1.0.0, by Your name.")).toBeVisible();
      await addVisual(page, "KPI card", dataset, []);
      await add(page, "Value", `${dataset}.total_amount`);
      await page.getByLabel("Title", { exact: true }).fill("Total");
      await expect(tile(page, "Funds").frameLocator("iframe").getByRole("button", { name: "Library" })).toBeVisible();
      await save(page, 2);

      // The first click chooses the tile, and is not a change to the dashboard.
      await tile(page, "Funds").locator("[data-cover]").click();
      await expect(page.getByText("Imported: version 1.0.0, by Your name.")).toBeVisible();
      await expect(page.getByText("Saved as version 2")).toBeVisible();
      const saved = await api(page, "GET", `api/dashboards/${dashboards[0]}`);
      expect(saved.spec.items[0]).toMatchObject({ visual: `smoke_dots_${stamp}`, visualVersion: "1.0.0", title: "Funds" });
    });

    await test.step("and a selection in it filters the dashboard", async () => {
      await page.goto(`dashboards/${dashboards[0]}`);
      const [funds, total] = [tile(page, "Funds").frameLocator("iframe"), tile(page, "Total")];
      await expect(total).toContainText("1,000");
      const library = funds.getByRole("button", { name: "Library" });
      const amount = (await library.innerText()).split("\n").at(-1)!.trim();
      await library.click();
      await expect(library).toHaveAttribute("aria-pressed", "true");
      await expect(total).not.toContainText("1,000");
      await expect(total).toContainText(amount.replace(/^\$|\.00$/g, ""));
      await library.click();
      await expect(total).toContainText("1,000");
    });
    expect(problems).toEqual([]);
  } finally {
    await removeFixture(page, fixture, dashboards);
    if (fixture) await removeVisual(page, `smoke_dots_${fixture.stamp}`).catch(() => undefined);
  }
});

test("the candlestick example works with share prices, a slicer and the rest of a dashboard", async ({ page, browser }) => {
  const problems = watchPage(page);
  const ID = "opsis_candlestick";
  const example = (name: string) => new URL(`examples/${name}`, KIT);
  const csv = readFileSync(example("stock-prices.csv"), "utf8").trim();
  const prices = csv.split(/\r?\n/).slice(1).map((line) => line.split(","));
  const [kelp, recent] = [prices.filter((row) => row[1] === "Kelp Robotics"), (row: string[]) => row[0]! >= "2026-12-01"];
  let fixture: Fixture | undefined;
  const dashboards: string[] = [];
  await page.goto("visuals");
  try {
    await removeVisual(page, ID);
    fixture = await createDataset(page, csv);
    const { dataset, stamp } = fixture;
    await importModel(page, readFileSync(example("stock-prices.yml"), "utf8").replace("table: stock_prices", `table: ${dataset}`));
    const [candles, days, companies] = [tile(page, "Price"), tile(page, "Days"), tile(page, "By company")];
    const chart = (where: Locator) => where.frameLocator("iframe").getByLabel(/^Candlestick chart from/);

    await test.step("import it from its file, try it out, install it", async () => {
      await page.reload();
      await page.locator("#package-file").setInputFiles(fileURLToPath(example("candlestick-1.0.0.opsisviz")));
      await expect(page.getByRole("heading", { name: "Candlestick chart" })).toBeVisible();
      await expect(chart(page.locator("[data-stage]"))).toBeVisible();
      await expect(page.getByText("Look at this before you install it")).toHaveCount(0);
      await page.getByRole("button", { name: "Install", exact: true }).click();
      await expect(page.getByRole("status")).toContainText("Candlestick chart 1.0.0 is installed.");
    });

    await test.step("build a dashboard with it and a slicer", async () => {
      dashboards.push(await newDashboard(page, `Shares ${stamp}`));
      await addVisual(page, "Candlestick chart", dataset, []);
      for (const [role, field] of Object.entries({ Date: "trade_date", Open: "open", High: "high", Low: "low", Close: "close", Volume: "volume" })) {
        await add(page, role, `${dataset}.${field}`);
      }
      await page.getByLabel("Title", { exact: true }).fill("Price");
      await addVisual(page, "KPI card", dataset, []);
      await add(page, "Value", `${dataset}.days`);
      await page.getByLabel("Title", { exact: true }).fill("Days");
      await addVisual(page, "Table", dataset, []);
      await add(page, "Columns", `${dataset}.company`);
      await add(page, "Columns", `${dataset}.days`);
      await page.getByLabel("Title", { exact: true }).fill("By company");
      for (const [field, name] of Object.entries({ company: "Company", trade_date: "When" })) {
        await page.getByRole("toolbar", { name: "Add a visual" }).getByRole("button", { name: "Slicer", exact: true }).click();
        await page.getByLabel("Field", { exact: true }).selectOption(`${dataset}.${field}`);
        await page.getByLabel("Title", { exact: true }).fill(name);
      }
      await expect(chart(candles)).toHaveAttribute("aria-label", /from 1 July 2025 to 31 Dec 2026/);
      await save(page, 2);
    });

    await test.step("the slicer filters the candlestick, and candles filter the rest", async () => {
      await page.goto(`dashboards/${dashboards[0]}`);
      await expect(days).toContainText("1,540");
      await tile(page, "Company").getByRole("checkbox", { name: "Kelp Robotics" }).check();
      await expect(chart(candles)).toHaveAttribute("aria-label", new RegExp(`The last close is \\$${kelp.at(-1)![6]!.replace(".", "\\.")}\\.`));
      await expect(days).toContainText(String(kelp.length));

      await tile(page, "When").getByLabel("When: from", { exact: true }).fill("2026-12-01");
      const shown = kelp.filter(recent).length;
      await expect(chart(candles)).toHaveAttribute("aria-label", /from 1 Dec(ember)? 2026/);
      await expect(days).toContainText(String(shown));
      // One candle, then several, then none.
      await page.evaluate(() => window.scrollTo(0, 0));
      const at = async (part: number): Promise<[number, number]> => {
        const box = (await candles.locator("iframe").boundingBox())!;
        return [box.x + box.width * part, box.y + box.height / 2];
      };
      const number = async () => Number((await days.innerText()).replace(/\D/g, ""));
      await page.mouse.click(...(await at(0.5)));
      await expect.poll(number).toBe(1);
      await expect(companies.getByRole("row").filter({ hasText: "Kelp Robotics" })).toContainText("1");
      await page.mouse.move(...(await at(0.3)));
      await page.mouse.down();
      await page.mouse.move(...(await at(0.6)), { steps: 5 });
      await page.mouse.up();
      await expect.poll(number).toBeGreaterThan(3);
      expect(await number()).toBeLessThan(shown);
      await chart(candles).press("Escape");
      await expect.poll(number).toBe(shown);
    });

    if (serverMode) {
      await test.step("a share link shows it to somebody who is not signed in", async () => {
        await api(page, "POST", `api/dashboards/${dashboards[0]}/publish`);
        const link = await api(page, "POST", `api/dashboards/${dashboards[0]}/links`, { name: "Shares" });
        const context = await browser.newContext({ storageState: { cookies: [], origins: [] }, viewport: { width: 1500, height: 950 } });
        const visitor = await context.newPage();
        const trouble = watchPage(visitor);
        await visitor.goto(link.url);
        await expect(chart(tile(visitor, "Price"))).toHaveAttribute("aria-label", /from 1 July 2025/);
        await tile(visitor, "Company").getByRole("checkbox", { name: "Kelp Robotics" }).check();
        await expect(chart(tile(visitor, "Price"))).toHaveAttribute("aria-label", new RegExp(`\\$${kelp.at(-1)![6]!.replace(".", "\\.")}\\.`));
        expect(trouble).toEqual([]);
        await context.close();
      });
    }

    await test.step("a newer version is used once somebody says so", async () => {
      const files = await kitFiles("examples/candlestick");
      const manifest = JSON.parse(files.get("manifest.json")!.toString());
      await installPackage(page, await makePackage(new Map<string, Buffer | object>([...files, ["manifest.json", { ...manifest, version: "1.1.0" }]])));
      await page.goto(`dashboards/${dashboards[0]}/edit`);
      await expect(candles.locator("iframe")).toHaveAttribute("src", new RegExp(`${ID}/1\\.0\\.0\\?`));
      await candles.locator("[data-cover]").click();
      await page.getByRole("button", { name: "Use version 1.1.0" }).click();
      await expect(candles.locator("iframe")).toHaveAttribute("src", new RegExp(`${ID}/1\\.1\\.0\\?`));
      await expect(chart(candles)).toHaveAttribute("aria-label", /from 1 July 2025/);
      await save(page, 3);
    });

    await test.step("one that is switched off says so, and one in use cannot be removed", async () => {
      await page.goto("visuals");
      const newest = page.getByRole("row").filter({ hasText: "1.1.0" });
      await expect(newest.getByRole("button", { name: "Remove" })).toBeDisabled();
      await newest.getByRole("button", { name: "Switch off" }).click();
      await expect(newest.getByRole("button", { name: "Switch on" })).toBeVisible();
      await page.goto(`dashboards/${dashboards[0]}/edit`);
      await expect(candles).toContainText("An admin has switched this visual off (Candlestick chart 1.1.0).");
      await expect(days).toContainText("1,540");
    });
    expect(problems).toEqual([]);
  } finally {
    await removeFixture(page, fixture, dashboards);
    await removeVisual(page, ID).catch(() => undefined);
  }
});
