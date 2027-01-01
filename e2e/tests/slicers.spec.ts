// V4: slicers, Edit interactions and pages. Two related tables, a date slicer and a
// list slicer that filter visuals of both, a visual left out with None, the selection
// kept in the URL, one slicer on two pages, and the same view behind a share link.
import { type Locator, type Page, expect, test } from "@playwright/test";
import { serverMode } from "../playwright.config";
import { type Fixture, addVisual, api, createDataset, dashboardIdFrom, removeFixture, tiles, watchPage } from "./helpers";

// VIC gave 700 (200 in February, 400 in April) and NSW 800, so 1,500 in all.
const GIFTS = [
  "id,donor_id,fund,amount,gift_date",
  "1,1,Library,100,2026-01-15",
  "2,1,Sport,200,2026-02-15",
  "3,2,Library,300,2026-03-15",
  "4,3,Sport,400,2026-04-15",
  "5,2,Arts,500,2026-05-15",
].join("\n");
const DONORS = ["id,name,region,age", "1,Ann,VIC,30", "2,Bob,NSW,45", "3,Cam,VIC,60"].join("\n");

interface Tables {
  gifts: Fixture;
  donors: Fixture;
}

/** The two tables, related: each gift has a donor. */
async function relatedTables(page: Page): Promise<Tables> {
  const gifts = await createDataset(page, GIFTS);
  const donors = await createDataset(page, DONORS);
  const { version } = await api(page, "GET", "api/model");
  const path = `/relationships/${gifts.dataset}__${donors.dataset}`;
  const value = { from: { table: gifts.dataset, columns: ["donor_id"] }, to: { table: donors.dataset, columns: ["id"] } };
  await api(page, "PATCH", "api/model", { ops: [{ op: "add", path, value }], baseVersion: version });
  return { gifts, donors };
}

const tile = (page: Page, title: string): Locator =>
  tiles(page).filter({ has: page.getByRole("heading", { name: title, exact: true }) });
const row = (table: Locator, text: string): Locator => table.getByRole("row").filter({ hasText: text });
const title = (page: Page, text: string) => page.getByLabel("Title", { exact: true }).fill(text);

async function addSlicer(page: Page, field: string, name: string): Promise<void> {
  await page.getByRole("toolbar", { name: "Add a visual" }).getByRole("button", { name: "Slicer", exact: true }).click();
  await page.getByLabel("Field", { exact: true }).selectOption(field);
  await title(page, name);
}

test("slicers filter visuals of two related tables, except one set to None, and the URL keeps what is selected", async ({ page }) => {
  const problems = watchPage(page);
  const dashboards: string[] = [];
  let tables: Tables | undefined;
  await page.goto("dashboards");

  try {
    tables = await relatedTables(page);
    const [gifts, donors] = [tables.gifts.dataset, tables.donors.dataset];
    const status = page.getByRole("status").filter({ hasText: /Saved as version|Unsaved changes/ });
    const [total, byFund, people] = [tile(page, "Total"), tile(page, "By fund"), tile(page, "People")];
    const [region, date] = [tile(page, "Region"), tile(page, "When")];

    await test.step("build: three visuals on two tables, a list slicer and a date slicer", async () => {
      await page.getByLabel("Name of the new dashboard").fill(`Slicers ${tables!.gifts.stamp}`);
      await page.getByRole("button", { name: "New dashboard" }).click();
      await expect(page).toHaveURL(/dashboards\/[0-9a-f-]{36}\/edit$/);
      dashboards.push(dashboardIdFrom(page.url()));

      await addVisual(page, "KPI card", gifts, []);
      await page.getByLabel("Add a field to Value", { exact: true }).selectOption(`${gifts}.total_amount`);
      await title(page, "Total");
      await addVisual(page, "Table", gifts, []);
      await page.getByLabel("Add a field to Columns", { exact: true }).selectOption(`${gifts}.fund`);
      await page.getByLabel("Add a field to Columns", { exact: true }).selectOption(`${gifts}.total_amount`);
      await title(page, "By fund");
      await addVisual(page, "Table", donors, []);
      await page.getByLabel("Add a field to Columns", { exact: true }).selectOption(`${donors}.name`);
      await page.getByLabel("Add a field to Columns", { exact: true }).selectOption(`${donors}.row_count`);
      await title(page, "People");

      await addSlicer(page, `${donors}.region`, "Region");
      await expect(page.getByLabel("Slicer", { exact: true })).toHaveValue("list");
      await addSlicer(page, `${gifts}.gift_date`, "When");
      await expect(page.getByLabel("Slicer", { exact: true })).toHaveValue("date"); // it is a date
      await expect(tiles(page)).toHaveCount(5);
      await expect(total).toContainText("1,500");
      await expect(region.getByRole("checkbox")).toHaveCount(3); // Select all, NSW, VIC
    });

    await test.step("each slicer filters what the model relates to it", async () => {
      await region.getByRole("checkbox", { name: "VIC" }).check();
      await expect(total).toContainText("700");
      await expect(row(byFund, "Sport")).toContainText("600");
      await expect(row(byFund, "Arts")).toHaveCount(0);
      await expect(row(people, "Bob")).toHaveCount(0);
      await expect(row(people, "Cam")).toBeVisible();

      await date.getByLabel("When: from", { exact: true }).fill("2026-02-01");
      await expect(total).toContainText("600");
      await expect(row(byFund, "Library")).toHaveCount(0);
      // Donors have no gift dates, and the filter does not go from gifts to donors.
      await expect(row(people, "Ann")).toBeVisible();
    });

    await test.step("a visual set to None in Edit interactions is left alone", async () => {
      await region.getByRole("heading", { name: "Region" }).click();
      await page.getByRole("button", { name: "Edit interactions" }).click();
      const choices = total.getByRole("group", { name: /what a selection in Region/ });
      await expect(choices.getByRole("button", { name: "Filter" })).toHaveAttribute("aria-pressed", "true");
      await choices.getByRole("button", { name: "None" }).click();
      await expect(total).toContainText("1,400"); // every region, still from February
      await expect(row(byFund, "Sport")).toContainText("600");
      await expect(date.getByText("Selections are made here")).toHaveCount(0);

      // People is not related to gift dates: nothing to choose.
      await date.getByRole("heading", { name: "When" }).click();
      await expect(people.getByText("Not related", { exact: true })).toBeVisible();
      await page.getByRole("button", { name: "Done", exact: true }).click();
      await expect(people.getByText("Not related", { exact: true })).toHaveCount(0);

      await page.getByRole("button", { name: "Save", exact: true }).click();
      await expect(status).toHaveText("Saved as version 2");
      const saved = await api(page, "GET", `api/dashboards/${dashboards[0]}`);
      const id = (name: string) => saved.spec.items.find((item: any) => item.title === name).id;
      expect(saved.spec.specVersion).toBe(2);
      expect(saved.spec.interactions.matrix).toEqual({ [id("Region")]: { [id("Total")]: "none" } });
    });

    await test.step("what is selected survives a reload, through the URL", async () => {
      await page.goto(`dashboards/${dashboards[0]}`);
      await expect(total).toContainText("1,500");
      await region.getByRole("checkbox", { name: "VIC" }).check();
      await date.getByLabel("When: from", { exact: true }).fill("2026-02-01");
      await expect(total).toContainText("1,400");
      await expect(page).toHaveURL(/[?&]s=/);
      await page.reload();
      await expect(region.getByRole("checkbox", { name: "VIC" })).toBeChecked();
      await expect(date.getByLabel("When: from", { exact: true })).toHaveValue("2026-02-01");
      await expect(total).toContainText("1,400");
      await expect(row(byFund, "Sport")).toContainText("600");
      await expect(row(byFund, "Arts")).toHaveCount(0);

      await region.getByRole("button", { name: "Clear Region" }).click();
      await expect(row(byFund, "Arts")).toContainText("500");
      await page.getByRole("button", { name: "Reset filters" }).click();
      await expect(total).toContainText("1,500");
      await expect(page).not.toHaveURL(/[?&]s=/);
    });
    expect(problems).toEqual([]);
  } finally {
    await removeFixture(page, undefined, dashboards);
    await removeFixture(page, tables?.gifts, []);
    await removeFixture(page, tables?.donors, []);
  }
});

test("every kind of slicer, highlighting, pages that share a selection, and a share link", async ({ page, browser }) => {
  const problems = watchPage(page);
  const dashboards: string[] = [];
  let tables: Tables | undefined;
  await page.goto("dashboards");

  try {
    tables = await relatedTables(page);
    const [gifts, donors] = [tables.gifts.dataset, tables.donors.dataset];
    const slicer = (id: string, x: number, y: number, h: number, field: unknown[], options: object) => ({
      id, visual: "slicer", title: id, position: { x, y, w: 3, h }, bindings: { field }, slicer: options,
    });
    const date = `${gifts}.gift_date`;
    const spec = {
      specVersion: 2,
      title: `Kinds ${tables.gifts.stamp}`,
      layout: { columns: 12, rowHeight: 40 },
      items: [
        slicer("Place", 0, 0, 2, [`${donors}.region`], { type: "dropdown", search: true }),
        slicer("Fund", 3, 0, 2, [`${gifts}.fund`], { type: "tiles", multi: false }),
        slicer("Age", 6, 0, 3, [`${donors}.age`], { type: "between" }),
        slicer("Recent", 9, 0, 3, [date], { type: "date", dateMode: "relative" }),
        slicer("Period", 0, 3, 7, ["quarter", "month"].map((grain) => ({ field: date, grain })), { type: "hierarchy" }),
        { id: "total", visual: "kpi", title: "Total", position: { x: 3, y: 3, w: 3, h: 3 }, dataset: gifts, bindings: { value: [`${gifts}.total_amount`] } },
        {
          id: "bars", visual: "bar", title: "Bars", position: { x: 6, y: 3, w: 6, h: 7 }, dataset: gifts,
          bindings: { category: [`${gifts}.fund`], value: [`${gifts}.total_amount`] },
        },
      ],
      interactions: { crossFilter: true, matrix: { Place: { bars: "highlight" } } },
    };
    const made = await api(page, "POST", "api/dashboards", { title: spec.title, spec });
    dashboards.push(made.id);
    await page.goto(`dashboards/${made.id}`);
    const [total, bars] = [tile(page, "Total"), tile(page, "Bars")];
    const clear = (name: string) => tile(page, name).getByRole("button", { name: `Clear ${name}` }).click();

    await test.step("a dropdown, tiles, a number range, dates and a hierarchy", async () => {
      const place = tile(page, "Place").getByRole("button", { name: /^Place:/ });
      await place.click();
      const list = page.getByRole("dialog", { name: "Place" });
      await list.getByLabel("Search Place").fill("ns");
      await expect(list.getByRole("checkbox")).toHaveCount(1);
      await list.getByRole("checkbox", { name: "NSW" }).check();
      await expect(total).toContainText("800");
      await page.keyboard.press("Escape");
      await expect(list).toBeHidden();
      await expect(place).toHaveText(/NSW/);

      // The bars keep every gift and show which part is selected, in the table too.
      await bars.getByRole("button", { name: "Table", exact: true }).click();
      await expect(bars.getByRole("columnheader", { name: /selected/ })).toBeVisible();
      await expect(row(bars, "Library").getByRole("cell")).toHaveText(["Library", "400", "300"]);
      await expect(row(bars, "Sport").getByRole("cell").nth(1)).toHaveText("600");
      await bars.getByRole("button", { name: "Chart", exact: true }).click();
      await expect(bars.locator("canvas")).toBeVisible();
      await clear("Place");

      const fund = tile(page, "Fund");
      await fund.getByRole("button", { name: "Arts" }).click();
      await expect(total).toContainText("500");
      await fund.getByRole("button", { name: "Sport" }).click(); // one at a time
      await expect(total).toContainText("600");
      await expect(fund.getByRole("button", { name: "Arts" })).toHaveAttribute("aria-pressed", "false");
      await clear("Fund");

      const age = tile(page, "Age");
      await age.getByLabel("Lowest Age", { exact: true }).fill("40");
      await age.getByLabel("Lowest Age", { exact: true }).press("Enter");
      await expect(total).toContainText("1,200"); // Bob 800 and Cam 400
      await age.getByRole("slider", { name: "Highest Age, slider" }).press("ArrowLeft");
      await expect(total).toContainText("800");
      await clear("Age");
      await expect(total).toContainText("1,500");

      await tile(page, "Recent").getByLabel("Recent", { exact: true }).selectOption("last_n");
      await tile(page, "Recent").getByLabel("Recent: how many").fill("9999");
      await tile(page, "Recent").getByLabel("Recent: of what").selectOption("year");
      await expect(tile(page, "Recent").getByRole("button", { name: "Clear Recent" })).toBeVisible();
      await expect(total).toContainText("1,500");
      await clear("Recent");

      const period = tile(page, "Period");
      await period.getByRole("button", { name: "Open Q1 2026" }).click();
      await period.getByRole("checkbox", { name: "Q1 2026" }).check();
      await expect(total).toContainText("600");
      await period.getByRole("checkbox", { name: "Feb 2026" }).uncheck();
      await expect(total).toContainText("400");
      await clear("Period");
      await expect(total).toContainText("1,500");
    });

    await test.step("pages: a slicer on two of them has one selection, and Undo", async () => {
      await page.goto(`dashboards/${made.id}/edit`);
      await page.getByRole("button", { name: "+ Add a page" }).click();
      const tabs = page.getByRole("tablist", { name: "Pages" });
      await expect(tabs.getByRole("tab")).toHaveText(["Page 1", "Page 2"]);
      await page.getByRole("button", { name: "Rename", exact: true }).click();
      await page.getByLabel("Name of the page").fill("Detail");
      await page.keyboard.press("Enter");
      await expect(tabs.getByRole("tab", { selected: true })).toHaveText("Detail");
      await expect(tiles(page)).toHaveCount(0);
      await addVisual(page, "Table", gifts, []);
      await page.getByLabel("Add a field to Columns", { exact: true }).selectOption(`${gifts}.total_amount`);
      await title(page, "Detail total");

      await tabs.getByRole("tab", { name: "Page 1" }).click();
      await expect(tiles(page)).toHaveCount(7);
      await tile(page, "Fund").getByRole("heading", { name: "Fund" }).click();
      await page.getByRole("group", { name: "Also show it on" }).getByLabel("Detail").check();
      await page.getByRole("button", { name: "Save", exact: true }).click();
      await expect(page.getByRole("status").filter({ hasText: /Saved as version/ })).toHaveText("Saved as version 2");

      // Ctrl+Z works from a checkbox on the page too.
      await tile(page, "Period").getByRole("checkbox", { name: "Select all" }).focus();
      await page.keyboard.press("ControlOrMeta+Z");
      await expect(page.getByText("Unsaved changes")).toBeVisible();
      await page.keyboard.press("ControlOrMeta+Shift+Z");
      await expect(page.getByText("Saved as version 2")).toBeVisible();

      await page.goto(`dashboards/${made.id}`);
      await tile(page, "Fund").getByRole("button", { name: "Arts" }).click();
      await expect(total).toContainText("500");
      await tabs.getByRole("tab", { name: "Detail" }).click();
      await expect(tile(page, "Fund").getByRole("button", { name: "Arts" })).toHaveAttribute("aria-pressed", "true");
      await expect(row(tile(page, "Detail total"), "500")).toBeVisible();
      await page.reload(); // the page is in the URL too
      await expect(tabs.getByRole("tab", { selected: true })).toHaveText("Detail");
      await expect(row(tile(page, "Detail total"), "500")).toBeVisible();
    });

    if (serverMode) {
      await test.step("a share link opens the same view, and its slicers work", async () => {
        await api(page, "POST", `api/dashboards/${made.id}/publish`);
        const link = await api(page, "POST", `api/dashboards/${made.id}/links`, { name: "Slicers" });
        const state = new URL(page.url()).searchParams.get("s");
        const context = await browser.newContext({ storageState: { cookies: [], origins: [] }, viewport: { width: 1500, height: 950 } });
        const visitor = await context.newPage();
        const trouble = watchPage(visitor);
        await visitor.goto(`${link.url}?s=${state}`);
        await expect(row(tile(visitor, "Detail total"), "500")).toBeVisible();
        await tile(visitor, "Fund").getByRole("button", { name: "Sport" }).click();
        await expect(row(tile(visitor, "Detail total"), "600")).toBeVisible();
        await visitor.getByRole("tab", { name: "Page 1" }).click();
        await expect(tile(visitor, "Total")).toContainText("600");
        expect(trouble).toEqual([]);
        await context.close();
      });
    }
    expect(problems).toEqual([]);
  } finally {
    await removeFixture(page, undefined, dashboards);
    await removeFixture(page, tables?.gifts, []);
    await removeFixture(page, tables?.donors, []);
  }
});
