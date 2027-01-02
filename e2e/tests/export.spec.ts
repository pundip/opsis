// V7: dashboards as files (ADR-044). An interactive file is opened from disk, without a network,
// in three browsers. The same is then done in the app and in the files, and after each click
// every tile has to say the same in all of them. Then parts that stay as they are, the size
// limit, an imported visual, PDF and PNG. With sign-in: who may export, what is in the file of
// somebody who may not see every row, restricted data, and the audit log.
// What an imported visual cannot do in a file is in visual-sandbox.spec.ts.
import { type Browser, type Locator, type Page, expect, firefox, test, webkit } from "@playwright/test";
import { mkdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { gunzipSync } from "node:zlib";
import { RUN } from "../global-setup";
import { serverMode } from "../playwright.config";
import { type Fixture, api, createDataset, draws, importModel, installPackage, invitePerson, kitFiles, makePackage, removeFixture, removeVisual, watchPage } from "./helpers";

// To keep a copy of each page, Playwright puts a script into every frame. In the frame of a visual
// in a file it can come too late, and then uses what the sandbox refuses: so, no copies here.
test.use({ trace: { mode: "retain-on-failure", snapshots: false } });

const DAY = 86_400_000;

// ---- made-up data ------------------------------------------------------------------------------

/** Gifts of the last two years, and who gave them: some have no channel, no amount, no donor,
 * or one that is not in the list. */
function madeUp(): { gifts: string; donors: string } {
  let seed = 7;
  const below = (most: number) => Math.floor(((seed = (seed * 48_271) % 2_147_483_647) / 2_147_483_647) * most);
  const one = (...of: string[]) => of[below(of.length)]!;
  const first = ["Ann", "Bob", "Cam", "Dee", "Eli", "Fay", "Gus", "Hal"];
  const last = ["Abbott", "Brown", "Chen", "Dunn", "Evans"];
  const donors = Array.from({ length: 40 }, (_, i) =>
    [i + 1, `${first[i % 8]} ${last[i >> 3]}`, one("VIC", "NSW", "QLD", "TAS"), one("Major", "Regular", "New")].join(","),
  );
  const gifts = Array.from({ length: 1500 }, (_, i) =>
    [
      i + 1,
      below(42) || "",
      one("Library", "Sport", "Arts", "Scholarships", "Research"),
      one("Online", "Mail", "Phone", "Event", ""),
      below(25) ? (below(200_000) + 500) / 100 : "",
      new Date(Date.now() - below(730) * DAY).toISOString().slice(0, 10),
    ].join(","),
  );
  return {
    gifts: ["id,donor_id,fund,channel,amount,gift_date", ...gifts].join("\n"),
    donors: ["id,name,region,tier", ...donors].join("\n"),
  };
}

interface Tables {
  gifts: Fixture;
  donors: Fixture;
}

async function makeTables(page: Page): Promise<Tables> {
  const csv = madeUp();
  const gifts = await createDataset(page, csv.gifts);
  const donors = await createDataset(page, csv.donors);
  await importModel(
    page,
    `table: ${gifts.dataset}
label: Gifts
dimensions:
  gift_date: {column: gift_date, type: time, label: Date}
  fund: {column: fund, type: string, label: Fund}
  channel: {column: channel, type: string, label: Channel}
  amount: {column: amount, type: number, label: Amount}
measures:
  total: {agg: sum, column: amount, format: currency_aud, label: Total}
  gifts: {agg: count, label: Gifts}
  people: {agg: count_distinct, column: donor_id, label: People}
  average: {expr: "{total} / NULLIF({gifts}, 0)", format: currency_aud, label: Average}
`,
  );
  await importModel(
    page,
    `table: ${donors.dataset}
label: Donors
dimensions:
  name: {column: name, type: string, label: Donor}
  region: {column: region, type: string, label: Region}
  tier: {column: tier, type: string, label: Tier}
measures:
  donors: {agg: count, label: Donors}
`,
  );
  const { version } = await api(page, "GET", "api/model");
  const path = `/relationships/${gifts.dataset}__${donors.dataset}`;
  const value = { from: { table: gifts.dataset, columns: ["donor_id"] }, to: { table: donors.dataset, columns: ["id"] } };
  await api(page, "PATCH", "api/model", { ops: [{ op: "add", path, value }], baseVersion: version });
  return { gifts, donors };
}

async function removeTables(page: Page, tables: Tables | undefined, dashboards: string[]): Promise<void> {
  await removeFixture(page, tables?.gifts, dashboards);
  await removeFixture(page, tables?.donors, []);
}

type At = [x: number, y: number, w: number, h: number];
const at = ([x, y, w, h]: At) => ({ position: { x, y, w, h } });

/** Every kind of visual, slicer and filter there is, on two pages. */
function everything({ gifts: { dataset: g }, donors: { dataset: d } }: Tables, title: string) {
  const sort = (...fields: [field: string, dir?: string][]) => ({ sort: fields.map(([field, dir = "asc"]) => ({ field, dir })) });
  const slicer = (id: string, page: string, where: At, field: unknown[], options: object) => ({
    id, page, visual: "slicer", title: id, ...at(where), bindings: { field }, slicer: options,
  });
  const visual = (id: string, page: string, name: string, where: At, bindings: object, more: object = {}) => ({
    id, page, visual: name, title: id, ...at(where), dataset: g, bindings, ...more,
  });
  const month = { field: `${g}.gift_date`, grain: "month" };
  return {
    specVersion: 2,
    title,
    description: "Every visual, slicer and filter.",
    layout: { columns: 12, rowHeight: 40 },
    pages: [{ id: "one", title: "Overview" }, { id: "two", title: "Detail" }],
    filters: [
      { id: "period", type: "dateRange", field: `${g}.gift_date`, label: "Period", default: { relative: "last_12_months" } },
      { id: "fund", type: "multiSelect", field: `${g}.fund`, label: "Fund" },
      { id: "tier", type: "select", field: `${d}.tier`, label: "Tier" },
      { id: "who", type: "search", field: `${d}.name`, label: "Donor" },
    ],
    items: [
      slicer("Region", "one", [0, 0, 3, 5], [`${d}.region`], { type: "list", scope: "dashboard" }),
      slicer("Level", "one", [0, 5, 3, 3], [`${d}.tier`], { type: "tiles", syncGroup: "level" }),
      slicer("Channel", "one", [0, 8, 3, 2], [`${g}.channel`], { type: "dropdown", search: true }),
      slicer("Amount", "one", [0, 10, 3, 3], [`${g}.amount`], { type: "between" }),
      slicer("When", "one", [0, 13, 3, 3], [`${g}.gift_date`], { type: "date" }),
      slicer("People", "one", [0, 16, 3, 6], [`${d}.region`, `${d}.name`], { type: "hierarchy", search: true }),
      visual("total", "one", "kpi", [3, 0, 3, 3], { value: [`${g}.total`] }, { config: { comparison: "previous_year" } }),
      visual("people", "one", "kpi", [6, 0, 3, 3], { value: [`${g}.people`] }),
      visual("average", "one", "kpi", [9, 0, 3, 3], { value: [`${g}.average`] }),
      visual("months", "one", "combo", [3, 3, 9, 7], { category: [month], bars: [`${g}.total`], lines: [{ field: `${g}.average`, axis: "right" }] }),
      visual("funds", "one", "bar", [3, 10, 5, 6], { category: [`${g}.fund`], value: [`${g}.total`], series: [`${g}.channel`] }, { config: { stacked: true }, ...sort([`${g}.fund`], [`${g}.channel`]) }),
      visual("channels", "one", "bar", [8, 10, 4, 6], { category: [`${g}.channel`], value: [`${g}.total`] }, { config: { orientation: "horizontal" }, ...sort([`${g}.total`, "desc"]) }),
      visual("pie", "one", "pie", [3, 16, 4, 6], { category: [`${g}.fund`], value: [`${g}.gifts`] }, sort([`${g}.gifts`, "desc"], [`${g}.fund`])),
      visual("tiers", "one", "area", [7, 16, 5, 6], { x: [{ field: `${g}.gift_date`, grain: "fiscal_quarter" }], y: [`${g}.people`], series: [`${d}.tier`] }, sort([`${g}.gift_date`], [`${d}.tier`])),
      slicer("LevelAgain", "two", [0, 0, 3, 3], [`${d}.tier`], { type: "tiles", syncGroup: "level" }),
      visual(
        "donors", "two", "table", [3, 0, 9, 10],
        { columns: [`${d}.name`, `${d}.tier`, `${d}.region`, `${g}.total`, `${g}.gifts`, `${g}.average`] },
        sort([`${g}.total`, "desc"], [`${d}.name`]),
      ),
      visual("dots", "two", "scatter", [3, 10, 9, 7], { x: [`${g}.gifts`], y: [`${g}.average`], detail: [`${d}.name`], series: [`${d}.region`] }, sort([`${d}.name`])),
    ],
    interactions: { crossFilter: true, matrix: { Region: { pie: "highlight" } } },
  };
}

// ---- files -------------------------------------------------------------------------------------

const DOWNLOADS = `test-results/${RUN}-files`;
mkdirSync(DOWNLOADS, { recursive: true });

const panel = (page: Page): Locator => page.locator("section, div").filter({ has: page.getByRole("heading", { name: "Export", exact: true }) }).last();

/** Saves the open dashboard from its Export panel, which is open. Gives the path of the file. */
async function save(page: Page, name: string): Promise<string> {
  const download = page.waitForEvent("download");
  await panel(page).getByRole("button", { name: "Export", exact: true }).click();
  const file = await download;
  const path = join(DOWNLOADS, name);
  await file.saveAs(path);
  await expect(panel(page).getByRole("status").last()).toContainText(`Saved as ${file.suggestedFilename()} (`);
  return path;
}

interface Opened {
  page: Page;
  /** What the page complained about, and every address it asked for. */
  problems: string[];
  close: () => Promise<void>;
}

/** Opens a file from disk, in a tab that the browser draws and that has no network, so many days from now. */
async function open(browser: Browser, path: string, later = 0): Promise<Opened> {
  const context = await browser.newContext({ viewport: { width: 1500, height: 950 }, offline: true });
  if (later) await context.clock.install({ time: Date.now() + later * DAY });
  for (let tries = 1; ; tries++) {
    const page = await context.newPage();
    const problems = watchPage(page);
    page.on("request", (request) => {
      if (!/^(file|data|blob|about):/.test(request.url())) problems.push(`asked for ${request.url()}`);
    });
    await page.goto(pathToFileURL(path).href);
    if ((await draws(page)) || tries === 4) return { page, problems, close: () => context.close() };
    await page.close();
  }
}

/** A pattern in which a space is any space: dates have some that do not break. */
const words = (pattern: string) => new RegExp(pattern.replaceAll(" ", "\\s+"));

/** All that an exported file says of its data, packed or not. */
function textIn(path: string): string {
  const file = JSON.parse(/<script type="application\/json" id="opsis-export">(.*?)<\/script>/s.exec(readFileSync(path, "utf8"))![1]!);
  const unpacked = (text: string) => gunzipSync(Buffer.from(text, "base64")).toString();
  const { model, values, frames: _code, ...rest } = file;
  return [JSON.stringify(rest), unpacked(model), ...values.map(unpacked)].join("\n");
}

// ---- what a dashboard says ---------------------------------------------------------------------

const tile = (page: Page, id: string): Locator => page.locator(`[data-item="${id}"]`);
const filters = (page: Page): Locator => page.getByRole("group", { name: "Filters" });
const asTable = (page: Page, id: string) => tile(page, id).getByRole("button", { name: "Table", exact: true }).click();
const box = (page: Page, id: string, name: string) => tile(page, id).getByRole("checkbox", { name, exact: true });

/** Every text in every tile and in the row of filters, and what their controls are set to. */
const says = (page: Page): Promise<Record<string, string>> =>
  page.evaluate(() => {
    const about = (part: Element): string => {
      const words: string[] = [];
      const walk = document.createTreeWalker(part, NodeFilter.SHOW_TEXT);
      while (walk.nextNode()) {
        const text = walk.currentNode.textContent!.replace(/\s+/g, " ").trim();
        if (text && !walk.currentNode.parentElement!.closest("[data-caption]")) words.push(text);
      }
      for (const control of part.querySelectorAll<HTMLInputElement | HTMLSelectElement>("input, select")) {
        words.push(control.type === "checkbox" ? String((control as HTMLInputElement).checked) : control.value);
      }
      return [...words, ...[...part.querySelectorAll("[aria-pressed]")].map((button) => String(button.ariaPressed))].join(" | ");
    };
    const parts = [...document.querySelectorAll<HTMLElement>('[data-item], [role="group"][aria-label="Filters"]')];
    return Object.fromEntries(parts.map((part) => [part.dataset.item ?? "filters", about(part)]));
  });

/** What differs between the first page and each of the others, tile by tile. */
async function differences(pages: Page[]): Promise<string[]> {
  const [app, ...files] = await Promise.all(pages.map(says));
  const waiting = Object.entries(app!).filter(([, text]) => /Loading\.\.\.|Updating/.test(text));
  return [
    ...waiting.map(([id]) => `${id} is not ready in the app`),
    ...files.flatMap((file, n) =>
      [...new Set([...Object.keys(app!), ...Object.keys(file)])]
        .filter((id) => app![id] !== file[id])
        .map((id) => `${id} in file ${n + 1}:\n    app:  ${app![id]}\n    file: ${file[id]}`),
    ),
  ];
}

/** Does the same everywhere. Then something must have changed, and be the same everywhere. */
async function together(pages: Page[], act: (page: Page) => Promise<void>): Promise<void> {
  const before = JSON.stringify(await says(pages[0]!));
  await Promise.all(pages.map(act));
  await expect.poll(async () => JSON.stringify(await says(pages[0]!)), { message: "something changes" }).not.toBe(before);
  await expect.poll(() => differences(pages), { message: "the files say the same as the app", timeout: 20_000 }).toEqual([]);
}

/** In the middle of the bar that is so far down in a chart with horizontal bars, near the axis. */
async function barAt(page: Page, id: string, place: number, of: number): Promise<[number, number]> {
  const canvas = tile(page, id).locator("canvas");
  await canvas.scrollIntoViewIfNeeded();
  const { x, y, width, height } = (await canvas.boundingBox())!;
  return [x + width * 0.3, y + 12 + ((place + 0.5) * (height - 36)) / of];
}

test("an exported file does without a network what the dashboard does, in three browsers", async ({ page, browser }) => {
  test.setTimeout(300_000);
  const problems = watchPage(page);
  const dashboards: string[] = [];
  let tables: Tables | undefined;
  const browsers: Browser[] = [];
  const files: Opened[] = [];
  await page.goto("dashboards");
  try {
    tables = await makeTables(page);
    const title = `Exported ${tables.gifts.stamp}`;
    const spec = everything(tables, title);
    const made = await api(page, "POST", "api/dashboards", { title, spec });
    dashboards.push(made.id);
    await page.goto(`dashboards/${made.id}`);
    await expect(tile(page, "total")).toContainText("$");
    let path = "";

    await test.step("the panel says what the file is and how large it will be, and saves it", async () => {
      await page.getByRole("button", { name: "Export", exact: true }).click();
      await expect(panel(page)).toContainText("Whoever has the file can read all of the data in it");
      await expect(panel(page).getByRole("radio", { name: /^Interactive file \(HTML\)/ })).toBeChecked();
      const size = panel(page).getByText(/^Size: [\d.]+ MB of at most 25 MB, with [\d,]+ rows of data\.$/);
      await expect(size).toBeVisible();
      const said = Number(/[\d.]+/.exec(await size.innerText())![0]) * 1_000_000;
      path = await save(page, "everything.html");
      const bytes = readFileSync(path).length;
      expect(Math.abs(bytes - said) / bytes, "the size is about what was said").toBeLessThan(0.1);
      await page.getByRole("button", { name: "Export", exact: true }).first().click(); // closes the panel
      await expect(page.getByRole("heading", { name: "Export", exact: true })).toHaveCount(0);
    });

    await test.step("it opens from disk, and says whose it is and how old its data is", async () => {
      browsers.push(await firefox.launch(), await webkit.launch());
      files.push(await open(browser, path), await open(browsers[0]!, path, 40), await open(browsers[1]!, path));
      const exported = `Exported from Opsis by .+ on \\d{1,2} \\w{3,4} ${new Date().getFullYear()}\\.`;
      for (const { page: file } of files) {
        await expect(file).toHaveTitle(title);
        await expect(file.getByRole("heading", { name: title })).toBeVisible();
        await expect(file.locator("[data-caption]")).toHaveCount(14); // one under each tile
        await expect(tile(file, "total").locator("[data-caption]")).toHaveText(words(`^${exported} Data as at \\d{1,2} \\w{3,4} \\d{4}, \\d{1,2}:\\d\\d [ap]m\\.$`));
        await expect(file.getByRole("contentinfo")).toHaveText(words(`^${exported} Data as at .+ Whoever has this file can read all of the data in it\\.$`));
      }
      await expect.poll(() => differences([page, ...files.map((file) => file.page)]), { timeout: 20_000 }).toEqual([]);
    });

    const all = [page, ...files.map((file) => file.page)];
    for (const each of all) each.setDefaultTimeout(15_000);
    const steps: [name: string, act: (page: Page) => Promise<void>][] = [
      ["every chart as a table", async (on) => {
        for (const id of ["months", "funds", "channels", "pie", "tiers"]) await asTable(on, id);
      }],
      ["a slicer with a list, which highlights in one visual", (on) => box(on, "Region", "VIC").check()],
      ["another value in it", (on) => box(on, "Region", "NSW").check()],
      ["another level of dates", async (on) => void (await tile(on, "months").getByLabel("Group dates by").selectOption("quarter"))],
      ["a value in a visual filters the others", (on) => tile(on, "channels").getByRole("button", { name: "Online" }).click()],
      ["another one in a second visual", (on) => tile(on, "pie").getByRole("button", { name: "Library" }).click()],
      ["the first one goes", (on) => tile(on, "channels").getByRole("button", { name: "Online" }).click()],
      ["the slicer is cleared", (on) => tile(on, "Region").getByRole("button", { name: "Clear Region" }).click()],
      ["the filter with several values", async (on) => {
        await filters(on).locator("summary").click();
        await filters(on).getByRole("checkbox", { name: "Sport" }).check();
        await filters(on).getByRole("checkbox", { name: "Library" }).check();
        await filters(on).locator("summary").click();
      }],
      ["the filter with one", async (on) => void (await filters(on).getByLabel("Tier").selectOption("Major"))],
      ["the one that looks for a part of a name", async (on) => {
        await filters(on).getByLabel("Donor").fill("b");
        await filters(on).getByLabel("Donor").press("Enter");
      }],
      ["all dates", async (on) => void (await filters(on).getByLabel("Period", { exact: true }).selectOption("all_time"))],
      ["back to what it starts with", (on) => filters(on).getByRole("button", { name: "Reset filters" }).click()],
      ["a slicer with tiles", (on) => tile(on, "Level").getByRole("button", { name: "Regular" }).click()],
      ["a dropdown that is searched", async (on) => {
        await tile(on, "Channel").getByRole("button", { name: /^Channel:/ }).click();
        const list = on.getByRole("dialog", { name: "Channel" });
        await list.getByLabel("Search Channel").fill("PH");
        await expect(list.getByRole("checkbox")).toHaveCount(1);
        await list.getByRole("checkbox", { name: "Phone" }).check();
        await on.keyboard.press("Escape");
      }],
      ["everything but one value", async (on) => {
        await tile(on, "Channel").getByRole("button", { name: /^Channel:/ }).click();
        const list = on.getByRole("dialog", { name: "Channel" });
        await list.getByRole("checkbox", { name: "Select all" }).check();
        await list.getByRole("checkbox", { name: "Mail" }).uncheck();
        await on.keyboard.press("Escape");
      }],
      ["a range of numbers that is typed", async (on) => {
        await tile(on, "Amount").getByLabel("Lowest Amount", { exact: true }).fill("250");
        await tile(on, "Amount").getByLabel("Lowest Amount", { exact: true }).press("Enter");
      }],
      ["and one that is moved", (on) => tile(on, "Amount").getByRole("slider", { name: "Highest Amount, slider" }).press("PageDown")],
      ["dates from a day on", (on) => tile(on, "When").getByLabel("When: from", { exact: true }).fill(new Date(Date.now() - 200 * DAY).toISOString().slice(0, 10))],
      ["a branch of a hierarchy, without one of its leaves", async (on) => {
        await tile(on, "People").getByRole("button", { name: "Open NSW" }).click();
        await box(on, "People", "NSW").check();
        await tile(on, "People").locator("ul ul").getByRole("checkbox").first().uncheck(); // the first donor there
        await expect(box(on, "People", "NSW")).toBeChecked({ indeterminate: true });
      }],
      ["back to what it starts with, again", (on) => filters(on).getByRole("button", { name: "Reset filters" }).click()],
      ["a click on a bar", async (on) => {
        await tile(on, "channels").getByRole("button", { name: "Chart", exact: true }).click();
        await expect(tile(on, "channels").locator("canvas")).toBeVisible();
        await on.waitForTimeout(600); // the bars grow first
        await on.mouse.click(...(await barAt(on, "channels", 1, 5)));
      }],
      ["the other page", (on) => on.getByRole("tab", { name: "Detail" }).click()],
      ["sorted by another column", (on) => tile(on, "donors").getByRole("button", { name: "Gifts" }).click()],
      ["the next rows", (on) => tile(on, "donors").getByRole("button", { name: "Next" }).click()],
      ["a donor in the table filters the chart", async (on) => {
        await asTable(on, "dots");
        await tile(on, "donors").getByRole("button", { name: "Ann Abbott" }).or(tile(on, "donors").getByRole("row").nth(1).getByRole("button").first()).first().click();
      }],
      ["a slicer that both pages share", (on) => tile(on, "LevelAgain").getByRole("button", { name: "New" }).click()],
      ["and the first page follows", (on) => on.getByRole("tab", { name: "Overview" }).click()],
    ];
    for (const [name, act] of steps) await test.step(name, () => together(all, act));

    await test.step("a chart says the same about a bar under the mouse", async () => {
      const tips = await Promise.all(
        all.map(async (on) => {
          await filters(on).getByRole("button", { name: "Reset filters" }).click();
          const chart = tile(on, "channels").getByRole("button", { name: "Chart", exact: true });
          if (await chart.isVisible()) await chart.click();
          await on.waitForTimeout(600);
          const [x, y] = await barAt(on, "channels", 0, 5);
          await on.mouse.move(x, y - 3);
          await on.mouse.move(x, y, { steps: 3 });
          const tip = tile(on, "channels").locator(".opsis-tip");
          await expect(tip).toContainText("$");
          return (await tip.innerText()).replace(/\s+/g, ""); // one browser breaks a line where another does not
        }),
      );
      expect(new Set(tips).size, tips.join("\n")).toBe(1);
    });

    for (const file of files) expect(file.problems).toEqual([]);
    expect(problems).toEqual([]);
  } finally {
    for (const file of files) await file.close();
    for (const each of browsers) await each.close();
    await removeTables(page, tables, dashboards);
  }
});

// ---- smaller files, and the limit --------------------------------------------------------------

test("parts can stay as they are, an imported visual works in the file, and an admin sets the limit", async ({ page, browser }) => {
  const problems = watchPage(page);
  const dashboards: string[] = [];
  let fixture: Fixture | undefined;
  let visual = "";
  let opened: Opened | undefined;
  await page.goto("dashboards");
  try {
    fixture = await createDataset(page);
    const { dataset: g, stamp } = fixture;
    visual = `smoke_dots_${stamp}`;
    const kit = await kitFiles("template");
    kit.set("manifest.json", Buffer.from(kit.get("manifest.json")!.toString().replace("my_dot_list", visual)));
    await installPackage(page, await makePackage(kit));
    const money = { value: [`${g}.total_amount`] };
    const spec = {
      specVersion: 2,
      title: `Smaller ${stamp}`,
      layout: { columns: 12, rowHeight: 40 },
      filters: [],
      items: [
        { id: "channel", visual: "slicer", title: "Channel", ...at([0, 0, 3, 6]), bindings: { field: [`${g}.channel`] }, slicer: { type: "list" } },
        { id: "funds", visual, visualVersion: "1.0.0", title: "Funds", ...at([3, 0, 5, 6]), dataset: g, bindings: { category: [`${g}.fund`], ...money } },
        { id: "total", visual: "kpi", title: "Total", ...at([8, 0, 4, 3]), dataset: g, bindings: money },
        { id: "before", visual: "kpi", title: "Before", ...at([8, 3, 4, 3]), dataset: g, bindings: money },
      ],
      interactions: { crossFilter: true },
    };
    dashboards.push((await api(page, "POST", "api/dashboards", { title: spec.title, spec })).id);
    await page.goto(`dashboards/${dashboards[0]}`);
    await box(page, "channel", "Online").check();
    await expect(tile(page, "total")).toContainText("400");

    await test.step("what is kept as it is makes the file smaller", async () => {
      await page.getByRole("button", { name: "Export", exact: true }).click();
      const rows = async () => Number((/with ([\d,]+) rows/.exec(await panel(page).innerText())?.[1] ?? "NaN").replaceAll(",", ""));
      await expect.poll(rows).toBe(4); // a fund and a channel each
      await panel(page).getByText("Keep parts as they are now, for a smaller file").click();
      const choices = panel(page).getByRole("group", { name: "Filters and slicers" });
      await choices.getByRole("checkbox", { name: /^Channel: Online/ }).check();
      await expect.poll(rows).toBe(2); // only what is online
      await panel(page).getByRole("group", { name: "Visuals" }).getByRole("checkbox", { name: /^Before/ }).check();
      await expect(panel(page)).not.toContainText("Working it out again");
      const path = await save(page, "smaller.html");
      const text = textIn(path);
      expect(text).toContain("Online");
      expect(text, "what the kept slicer leaves out is not in the file").not.toMatch(/Mail|Event/);
      opened = await open(browser, path);
    });

    await test.step("in the file they say so, and the rest works, also the imported visual", async () => {
      const file = opened!.page;
      await expect(tile(file, "channel")).toContainText("Online");
      await expect(tile(file, "channel").getByRole("checkbox")).toHaveCount(0);
      const library = tile(file, "funds").frameLocator("iframe").getByRole("button", { name: "Library" });
      await library.click();
      await expect(library).toHaveAttribute("aria-pressed", "true");
      await expect(tile(file, "total")).toContainText("100");
      await expect(tile(file, "before")).toContainText("400");
      await expect(tile(file, "before").locator("[data-caption]")).toContainText("Kept as it was: filters and slicers do not change it.");
      await library.hover();
      await expect(file.getByRole("tooltip")).toContainText("Library");
      await filters(file).getByRole("button", { name: "Reset filters" }).click();
      await expect(tile(file, "total")).toContainText("400"); // and not the 1,000 of every channel
      expect(opened!.problems).toEqual([]);
    });

    await test.step("an admin sets the largest size, and switches interactive files off", async () => {
      const limit = page.getByLabel("Largest interactive file, in MB");
      const setLimit = async (size: string) => {
        await page.goto("settings");
        await limit.fill(size);
        await page.locator("form").filter({ has: limit }).getByRole("button", { name: "Save" }).click();
        await expect.poll(async () => String((await api(page, "GET", "api/export-access")).maxMb)).toBe(size);
      };
      const askForFile = async () => {
        await page.goto(`dashboards/${dashboards[0]}`);
        await page.getByRole("button", { name: "Export", exact: true }).click();
      };
      await setLimit("1");
      await askForFile();
      await expect(panel(page)).toContainText(/Too large\. The file would be 1\.\d MB, and here it may be 1 MB at most\./);
      await expect(panel(page).getByRole("button", { name: "Export", exact: true })).toBeDisabled();
      await setLimit("25");

      const switched = page.getByLabel("Dashboards can be exported as interactive files");
      await switched.uncheck();
      await expect.poll(async () => (await api(page, "GET", "api/export-access")).interactive).toBe(false);
      await askForFile();
      await expect(panel(page).getByRole("radio")).toHaveCount(2); // PDF and PNG
      await expect(panel(page).getByRole("radio", { name: /^PDF/ })).toBeChecked();
      await page.goto("settings");
      await switched.check();
      await expect.poll(async () => (await api(page, "GET", "api/export-access")).interactive).toBe(true);
    });
    expect(problems).toEqual([]);
  } finally {
    await opened?.close();
    await api(page, "PUT", "api/export-access/settings", { interactive: true, maxMb: null }).catch(() => undefined);
    await removeFixture(page, fixture, dashboards);
    if (visual) await removeVisual(page, visual).catch(() => undefined);
  }
});

// ---- PDF and PNG -------------------------------------------------------------------------------

interface Pdf {
  title: string;
  pages: { width: number; text: string }[];
}

/** A PDF as Firefox's own viewer reads it. */
async function readPdf(reader: Browser, path: string): Promise<Pdf> {
  const tab = await reader.newPage();
  await tab.goto(pathToFileURL(path).href);
  await tab.waitForFunction("window.PDFViewerApplication?.pdfDocument");
  const pdf = await tab.evaluate(async () => {
    /* eslint-disable @typescript-eslint/no-explicit-any */
    const shown = (window as any).PDFViewerApplication.pdfDocument;
    const pages: { width: number; text: string }[] = [];
    for (let number = 1; number <= shown.numPages; number++) {
      const one = await shown.getPage(number);
      const { items } = await one.getTextContent();
      pages.push({ width: one.getViewport({ scale: 1 }).width, text: items.map((item: any) => item.str + (item.hasEOL ? " " : "")).join("") });
    }
    return { title: (await shown.getMetadata()).info.Title as string, pages };
  });
  await tab.close();
  return { ...pdf, pages: pdf.pages.map(({ width, text }) => ({ width: Math.round(width), text: text.replace(/\s+/g, " ") })) };
}

/** The size of a picture, and how much of it is not the colour that most of it has. */
async function readPng(page: Page, path: string): Promise<{ width: number; drawn: number }> {
  const content = readFileSync(path);
  expect(content.subarray(1, 4).toString()).toBe("PNG");
  return page.evaluate(async (url) => {
    const image = Object.assign(new Image(), { src: url });
    await image.decode();
    const canvas = Object.assign(document.createElement("canvas"), { width: image.width, height: image.height });
    const context = canvas.getContext("2d")!;
    context.drawImage(image, 0, 0);
    const counted = new Map<number, number>();
    const points = new Uint32Array(context.getImageData(0, 0, canvas.width, canvas.height).data.buffer);
    for (const point of points) counted.set(point, (counted.get(point) ?? 0) + 1);
    const most = [...counted.values()].sort((a, b) => b - a);
    return { width: image.width, drawn: 1 - (most[0]! + (most[1] ?? 0)) / points.length };
  }, `data:image/png;base64,${content.toString("base64")}`);
}

test("a PDF has every page as it looks now, and a picture the open one, for a computer or a phone", async ({ page }) => {
  const dashboards: string[] = [];
  let tables: Tables | undefined;
  const reader = await firefox.launch({ firefoxUserPrefs: { "pdfjs.disabled": false } });
  await page.goto("dashboards");
  try {
    tables = await makeTables(page);
    const title = `Printed ${tables.gifts.stamp}`;
    dashboards.push((await api(page, "POST", "api/dashboards", { title, spec: everything(tables, title) })).id);
    await page.goto(`dashboards/${dashboards[0]}`);
    const shown = tile(page, "total").locator("p").first();
    await expect(shown).toHaveText(/^\$[\d.]+[KM]?$/);
    let total = await shown.innerText();
    for (const choose of [() => box(page, "Region", "VIC").check(), () => tile(page, "Level").getByRole("button", { name: "Regular" }).click()]) {
      await choose();
      await expect(shown).not.toHaveText(total); // the old number stays until the new one is there
      total = await shown.innerText();
    }
    await expect(tile(page, "funds").locator("canvas")).toBeVisible();
    await page.getByRole("button", { name: "Export", exact: true }).click();
    const phone = panel(page).getByRole("checkbox", { name: "As a phone shows it" });

    await test.step("PDF", async () => {
      await panel(page).getByRole("radio", { name: /^PDF/ }).check();
      for (const [width, name] of [[960, "computer.pdf"], [293, "phone.pdf"]] as const) {
        await phone.setChecked(width === 293);
        const pdf = await readPdf(reader, await save(page, name));
        expect(pdf.title).toBe(title);
        expect(pdf.pages.map((each) => each.width)).toEqual([width, width]);
        const [first, second] = pdf.pages.map((each) => each.text);
        for (const text of [title, "Overview", "Region: VIC", "Period: Last 12 months", total]) expect(first).toContain(text);
        expect(second).toContain("Detail");
        for (const text of [first, second]) expect(text).toMatch(new RegExp(`Exported from Opsis by .+ on \\d.+ Data as at \\d.+ [ap]m\\.`));
        expect(second, "the slicer of both pages").toContain("Regular");
      }
    });

    await test.step("PNG, of the page that is open", async () => {
      await page.getByRole("tab", { name: "Detail" }).click();
      await panel(page).getByRole("radio", { name: /^Picture/ }).check();
      for (const [width, name] of [[2560, "computer.png"], [780, "phone.png"]] as const) {
        await phone.setChecked(width === 780);
        const picture = await readPng(page, await save(page, name));
        expect(picture.width).toBe(width);
        expect(picture.drawn).toBeGreaterThan(0.01);
      }
    });
  } finally {
    await reader.close();
    await removeTables(page, tables, dashboards);
  }
});

// ---- with sign-in: who may export, and what --------------------------------------------------

test("a file has only what its maker may see, and only who may export makes one", async ({ page, browser }) => {
  test.skip(!serverMode, "Needs people: npm run smoke runs it in the server-mode stack.");
  test.setTimeout(240_000);
  const tables = await makeTablesWithRule(page);
  const { gifts, donors } = tables;
  const title = `Ours ${gifts.stamp}`;
  const spec = {
    specVersion: 2,
    title,
    layout: { columns: 12, rowHeight: 40 },
    filters: [{ id: "who", type: "select", field: `${donors.dataset}.name`, label: "Donor" }],
    items: [
      { id: "region", visual: "slicer", title: "Region", ...at([0, 0, 3, 6]), bindings: { field: [`${donors.dataset}.region`] }, slicer: { type: "list" } },
      { id: "total", visual: "kpi", title: "Total", ...at([3, 0, 3, 3]), dataset: gifts.dataset, bindings: { value: [`${gifts.dataset}.total`] } },
      {
        id: "donors", visual: "table", title: "Donors", ...at([3, 3, 9, 10]), dataset: gifts.dataset,
        bindings: { columns: [`${donors.dataset}.name`, `${donors.dataset}.region`, `${gifts.dataset}.total`] }, sort: [{ field: `${donors.dataset}.name`, dir: "asc" }],
      },
    ],
    interactions: { crossFilter: true },
  };
  const made = await api(page, "POST", "api/dashboards", { title, spec });
  const address = `dashboards/${made.id}`;
  await api(page, "POST", `api/dashboards/${made.id}/publish`);
  const erin = await invitePerson(page, browser, "Erin", "editor");
  const vera = await invitePerson(page, browser, "Vera", "viewer");
  for (const person of [erin, vera]) await api(page, "PATCH", `api/users/${person.id}`, { attributes: { regions: ["VIC"] } });
  const shares = [{ grantee: `user:${erin.id}`, role: "editor" }, { grantee: `user:${vera.id}`, role: "viewer" }];
  await api(page, "PUT", `api/dashboards/${made.id}/access`, { shares });
  const people = madeUp().donors.split("\n").slice(1).map((line) => line.split(","));
  const of = (mine: boolean) => people.filter(([, , region]) => (region === "VIC") === mine).map(([, name]) => name!);
  const exportButton = (on: Page) => on.getByRole("button", { name: "Export", exact: true });

  await test.step("an editor for whom a rule hides rows has only the others in the file", async () => {
    await erin.page.goto(address);
    await expect(tile(erin.page, "region").getByRole("checkbox")).toHaveCount(2); // all, and VIC
    await exportButton(erin.page).click();
    await expect(panel(erin.page)).toContainText(/with [\d,]+ rows of data/);
    await expect(panel(erin.page)).not.toContainText("Row-level security");
    const path = await save(erin.page, "erin.html");
    const text = textIn(path);
    for (const name of of(true)) expect(text).toContain(name);
    for (const name of [...of(false), "NSW", "QLD", "TAS", erin.email]) expect(text, name).not.toContain(name);

    const file = await open(browser, path);
    await expect(file.page.getByRole("contentinfo")).toContainText("Exported from Opsis by Erin Smoke on");
    await together([erin.page, file.page], (on) => filters(on).getByLabel("Donor").selectOption(of(true)[0]!).then(() => undefined));
    await together([erin.page, file.page], (on) => filters(on).getByRole("button", { name: "Reset filters" }).click());
    expect(file.problems).toEqual([]);
    await file.close();
  });

  await test.step("an admin, for whom no rule counts, is told that the file has every row", async () => {
    await page.goto(address);
    await exportButton(page).click();
    await expect(panel(page)).toContainText("Row-level security does not apply to your role, so the file has every row");
    const text = textIn(await save(page, "admin.html"));
    for (const name of [...of(true), ...of(false)]) expect(text).toContain(name);
  });

  await test.step("a viewer may not export, until an admin allows it for them or their group", async () => {
    const ask = async () =>
      vera.page.request.fetch(`api/dashboards/${made.id}/export`, {
        method: "POST",
        headers: { "X-CSRF-Token": decodeURIComponent((await vera.page.context().cookies()).find((each) => each.name === "opsis_csrf")!.value) },
        data: { format: "html" },
      });
    await vera.page.goto(address);
    await expect(tile(vera.page, "total")).toContainText("$");
    await expect(exportButton(vera.page)).toHaveCount(0);
    const refused = await ask();
    expect([refused.status(), (await refused.json()).error.code]).toEqual([403, "forbidden"]);

    const group = await api(page, "POST", "api/groups", { name: `Board ${gifts.stamp}`, memberIds: [vera.id] });
    await page.goto("users");
    await page.getByRole("tab", { name: "Export" }).click();
    const row = page.getByRole("row").filter({ hasText: vera.email });
    const hers = page.getByLabel(`Whether ${vera.email} may export`);
    const ours = page.getByLabel(`Whether the group ${group.name} may export`);
    await expect(row.getByText("No", { exact: true })).toBeVisible();
    await ours.selectOption("May export");
    await expect(row.getByText("Yes", { exact: true })).toBeVisible();
    await hers.selectOption("May not export"); // comes before their groups
    await expect(row.getByText("No", { exact: true })).toBeVisible();
    expect((await ask()).status()).toBe(403);
    await hers.selectOption("By role or group");
    await expect(row.getByText("Yes", { exact: true })).toBeVisible();

    await vera.page.reload();
    await exportButton(vera.page).click();
    const text = textIn(await save(vera.page, "vera.html"));
    for (const name of of(false)) expect(text, name).not.toContain(name);
    await api(page, "DELETE", `api/groups/${group.id}`);
    expect((await ask()).status()).toBe(403);
  });

  await test.step("restricted data goes only with its owner or an admin", async () => {
    await api(page, "PUT", `api/datasets/${gifts.datasetId}/access`, { restricted: true, grants: [`user:${erin.id}`] });
    await erin.page.goto(address);
    await expect(tile(erin.page, "total")).toContainText("$"); // Erin may still see it
    await exportButton(erin.page).click();
    await expect(panel(erin.page).getByRole("alert")).toContainText(`'${gifts.dataset}'`);
    await expect(panel(erin.page).getByRole("alert")).toContainText("owner");
    await expect(panel(erin.page).getByRole("button", { name: "Export", exact: true })).toBeDisabled();
    await panel(erin.page).getByRole("radio", { name: /^PDF/ }).check();
    await panel(erin.page).getByRole("button", { name: "Export", exact: true }).click();
    await expect(panel(erin.page).getByRole("alert")).toContainText(`'${gifts.dataset}'`);

    await page.goto(address);
    await exportButton(page).click();
    await save(page, "restricted.html");
  });

  await test.step("the audit log has who took what", async () => {
    await page.goto("audit");
    await page.getByLabel("Kind").selectOption("Dashboards");
    const exported = page.getByRole("row").filter({ hasText: "dashboard.exported" }).filter({ hasText: title });
    await expect(exported).toHaveCount(4); // two of the admin's, and one each
    for (const what of [/"format":"html"/, /"rows":\d+/, /"bytes":\d{6}/]) await expect(exported.filter({ hasText: "Erin Smoke" })).toContainText(what);
    await expect(exported.filter({ hasText: "Vera Smoke" })).toHaveCount(1);
  });
});

/** The tables, with a rule on who sees which donors, and so which gifts. */
async function makeTablesWithRule(page: Page): Promise<Tables> {
  await page.goto("dashboards");
  const tables = await makeTables(page);
  const { definition } = await api(page, "GET", `api/models/${tables.donors.dataset}`);
  await api(page, "PUT", `api/models/${tables.donors.dataset}`, { definition: { ...definition, rls: [{ filter: "region IN {{ user.attributes.regions }}" }] } });
  return tables;
}
