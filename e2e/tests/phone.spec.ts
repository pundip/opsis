// V6: Opsis on a phone (ADR-043). The demo dashboard is used from top to bottom with
// fingers: filters and slicers in their sheets, taps on charts, full screen. Then the
// order of a phone layout, what loads first, the menu, the list and every other page;
// and with sign-in, signing in, an invitation and a share link.
// It runs in two browsers: Chromium as on Android, and WebKit as on an iPhone.
import { type Browser, type Locator, type Page, expect, request } from "@playwright/test";
import { SET_PASSWORD_LINK, fakeMailURL, serverMode } from "../playwright.config";
import { type Fixture, api, createDataset, installPackage, kitFiles, makePackage, removeFixture, removeVisual, watchPage } from "./helpers";
import { expectToFit, fingers, picture, smallTargets, tapAt, test, tooWide, within } from "./touch";

const tile = (page: Page, title: string): Locator =>
  page.locator("[data-item]").filter({ has: page.getByRole("heading", { name: title }) });
const filters = (page: Page): Locator => page.getByRole("group", { name: "Filters" });
const pill = (page: Page, name: string | RegExp): Locator => filters(page).getByRole("button", { name });
/** What was selected in a visual. Its cross tells it from the slicer of the same field. */
const chip = (page: Page, text: string): Locator => pill(page, new RegExp(`^${text}.*: remove$`));
const sheet = (page: Page, name: string): Locator => page.getByRole("dialog", { name, exact: true });
const done = async (page: Page, name: string) => {
  await sheet(page, name).getByRole("button", { name: "Done" }).tap();
  await expect(sheet(page, name)).toHaveCount(0);
};

/** The id of the demo dashboard, which is loaded first when it is not there. */
async function demoDashboard(page: Page): Promise<string> {
  const look = () => api(page, "GET", "api/admin/demo");
  if (!(await look()).loaded) {
    const job = await api(page, "POST", "api/admin/demo");
    await expect.poll(async () => (await api(page, "GET", `api/jobs/${job.id}`)).status, { timeout: 90_000 }).toBe("succeeded");
  }
  return (await look()).dashboardId;
}

test("the demo dashboard is used with fingers only: filters, slicers, charts, full screen", async ({ page, browserName }) => {
  test.setTimeout(240_000);
  const swipes = browserName === "chromium";
  const problems = watchPage(page);
  await page.goto("dashboards");
  const id = await demoDashboard(page);

  // What the Gifts tile must say, asked of the same data without the dashboard.
  const gifts = async (...chosen: object[]): Promise<string> => {
    const period = { field: "demo_gifts.gift_date", op: "in_range", range: { relative: "last_12_months" } };
    const query = { dataset: "demo_gifts", measures: ["demo_gifts.gifts"], filters: [period, ...chosen] };
    return Number((await api(page, "POST", "api/query", { query })).rows[0][0]).toLocaleString("en-AU");
  };
  const all = await gifts();
  const shown = tile(page, "Gifts");
  const expectGifts = async (number: string) => expect(shown.getByText(number, { exact: true })).toBeVisible(); // not the text beside it, which can begin with a digit ("0%")

  await test.step("its tiles are one column, as wide as the screen", async () => {
    await page.goto(`dashboards/${id}`);
    await expectGifts(all);
    await expect(page.locator("[data-item]")).toHaveCount(8);
    await expect(page.locator(".react-grid-item")).toHaveCount(0);
    const boxes = await page.locator("[data-item]").evaluateAll((tiles) => tiles.map((tile) => tile.getBoundingClientRect().toJSON()));
    for (const [index, box] of boxes.entries()) {
      expect([box.left, Math.round(box.right)]).toEqual([12, page.viewportSize()!.width - 12]);
      if (index > 0) expect(box.top).toBeGreaterThanOrEqual(boxes[index - 1]!.bottom);
    }
    await expectToFit(page, "The demo dashboard");
    await picture(page, "01-demo");
  });

  await test.step("filters are a row of buttons that stays in sight, and open from the bottom", async () => {
    await expect(filters(page).getByRole("button")).toHaveText([
      /^Period: Last 12 months/, /^Fund: All/, /^State: All/, /^Donor tier: All/, /^Gift amount: All/,
    ]);
    await tile(page, "By state").scrollIntoViewIfNeeded();
    await expect.poll(async () => Math.round((await filters(page).boundingBox())!.y)).toBe(0);

    await pill(page, /^Period/).tap();
    await expect(sheet(page, "Period").getByRole("radio", { name: "Last 12 months" })).toBeChecked();
    await picture(page, "02-period");
    await sheet(page, "Period").getByRole("radio", { name: "Custom range" }).tap();
    await expect(sheet(page, "Period").getByLabel("From")).toBeInViewport();
    await sheet(page, "Period").getByRole("radio", { name: "All dates" }).tap();
    await done(page, "Period");
    await expectGifts("15K");
    await pill(page, "Reset filters").tap();
    await expectGifts(all);
  });

  await test.step("a filter with values, and ways to close a sheet", async () => {
    await pill(page, /^Fund/).tap();
    const fund = sheet(page, "Fund");
    await fund.getByText("Library", { exact: true }).tap();
    await fund.getByText("Sport", { exact: true }).tap();
    await expect(pill(page, /^Fund: Library, Sport/)).toHaveCount(1);
    await picture(page, "03-fund");
    expect(await smallTargets(fund)).toEqual([]);
    await page.touchscreen.tap(200, 60); // the page behind it
    await expect(fund).toHaveCount(0);
    await expectGifts(await gifts({ field: "demo_gifts.fund", op: "in", values: ["Library", "Sport"] }));
    await pill(page, /^Fund/).tap();
    await fund.getByRole("button", { name: "Clear" }).tap();
    await page.keyboard.press("Escape");
    await expect(fund).toHaveCount(0);
    await expectGifts(all);
  });

  await test.step("slicers: a dropdown, tiles, and a range with two handles", async () => {
    await pill(page, /^State/).tap();
    await sheet(page, "State").getByText("Victoria", { exact: true }).tap();
    await picture(page, "04-state");
    expect(await smallTargets(sheet(page, "State"))).toEqual([]);
    await done(page, "State");
    await expectGifts(await gifts({ field: "demo_regions.state", op: "eq", values: ["Victoria"] }));
    await expect(pill(page, /^State: Victoria/)).toBeVisible();

    await pill(page, /^Donor tier/).tap();
    await sheet(page, "Donor tier").getByRole("button", { name: "Major" }).tap();
    expect(await smallTargets(sheet(page, "Donor tier"))).toEqual([]);
    await done(page, "Donor tier");
    await expectGifts(
      await gifts({ field: "demo_regions.state", op: "eq", values: ["Victoria"] }, { field: "demo_donors.tier", op: "eq", values: ["Major"] }),
    );
    await pill(page, "Reset filters").tap();
    await expectGifts(all);

    await pill(page, /^Gift amount/).tap();
    const amount = sheet(page, "Gift amount");
    const handle = amount.getByRole("slider", { name: "Lowest Gift amount, slider" });
    const line = amount.locator("div:has(> input[type=range])");
    if (swipes) {
      // The handle follows the finger, and the page behind stays where it is.
      const before = await page.evaluate(() => scrollY);
      await fingers(page, [await within(line, 0.03, 0.5), await within(line, 0.3, 0.5)]);
      expect(await page.evaluate(() => scrollY)).toBe(before);
    } else {
      await tapAt(page, line, 0.3, 0.5);
    }
    await expect(handle).not.toHaveValue("0");
    await expect(pill(page, /^Gift amount: /)).not.toHaveText(/All/);
    await picture(page, "05-gift-amount");
    const least = Number(await amount.getByLabel("Lowest Gift amount", { exact: true }).inputValue());
    expect(least).toBeGreaterThan(5);
    await done(page, "Gift amount");
    await expectGifts(await gifts({ field: "demo_gifts.amount", op: "gte", values: [least] }));
    await pill(page, "Reset filters").tap();
    await expectGifts(all);
  });

  const tip = (title: string) => tile(page, title).locator(".opsis-tip");
  await test.step("a tap on a chart says what is there, and a second one filters by it", async () => {
    const canvas = tile(page, "By fund").locator("canvas");
    await expect(canvas).toBeVisible();
    await tapAt(page, canvas, 0.5, 0.3);
    await expect(tip("By fund")).toBeVisible();
    expect(await tip("By fund").evaluate((element) => getComputedStyle(element, "::after").content)).toContain("Tap again to filter by it");
    await expect(chip(page, "Fund: ")).toHaveCount(0);
    await picture(page, "06-tooltip");
    await tapAt(page, canvas, 0.5, 0.3);
    await expect(chip(page, "Fund: ")).toBeVisible(); // the row goes back to its start
    const fund = /^Fund: (.*)×: remove$/.exec((await chip(page, "Fund: ").textContent())!)![1]!;
    await tile(page, "Gifts").scrollIntoViewIfNeeded();
    await expectGifts(await gifts({ field: "demo_gifts.fund", op: "eq", values: [fund] }));
    await picture(page, "07-filtered-by-a-chart");
    await chip(page, "Fund: ").tap();
    await expectGifts(all);
  });

  await test.step("new numbers that come after a tap leave its tooltip there, with what they are", async () => {
    let arrive = () => {};
    const waiting = new Promise<void>((resolve) => (arrive = resolve));
    await page.route("**/data", async (route) => {
      await waiting;
      await route.continue();
    });
    await pill(page, /^Fund/).tap();
    await sheet(page, "Fund").getByText("Scholarships", { exact: true }).tap(); // not asked for before
    await done(page, "Fund");
    await tapAt(page, tile(page, "Given each month").locator("canvas"), 0.3, 0.5);
    await expect(tip("Given each month")).toBeVisible();
    const before = (await tip("Given each month").textContent())!;
    arrive();
    await expect(tip("Given each month")).not.toHaveText(before);
    await expect(tip("Given each month")).toContainText(/\d{4}.*\$/);
    await expect(tip("Given each month")).toBeVisible();
    await page.unroute("**/data");
    await pill(page, "Reset filters").tap();
    await expectGifts(all);
  });

  if (swipes) {
    await test.step("a finger that slides along a chart reads it, and one that goes up scrolls", async () => {
      const canvas = tile(page, "Given each month").locator("canvas");
      await tapAt(page, canvas, 0.3, 0.5);
      await expect(tip("Given each month")).toBeVisible();
      const first = await tip("Given each month").textContent();
      const before = await page.evaluate(() => scrollY);
      await fingers(page, [await within(canvas, 0.3, 0.5), await within(canvas, 0.8, 0.55)]);
      await expect(tip("Given each month")).not.toHaveText(first!);
      await expect(tip("Given each month")).toBeVisible();
      expect(await page.evaluate(() => scrollY)).toBe(before);
      await fingers(page, [await within(canvas, 0.5, 0.9), await within(canvas, 0.5, 0.1)]);
      await expect.poll(() => page.evaluate(() => scrollY)).toBeGreaterThan(before + 50);
      await expect(tip("Given each month")).toBeHidden();
      await expect(pill(page, /×/)).toHaveCount(0);
    });
  }

  await test.step("a visual opens full screen with a tap on its title, or two fingers", async () => {
    await tile(page, "Given each month").getByRole("button", { name: "Given each month: full screen" }).tap();
    const full = sheet(page, "Given each month");
    await expect(full.locator("canvas")).toBeVisible();
    expect(await full.boundingBox()).toEqual({ x: 0, y: 0, ...page.viewportSize()! });
    await full.getByLabel("Group dates by").selectOption({ label: "Quarter" });
    await tapAt(page, full.locator("canvas"), 0.5, 0.5);
    await expect(full.locator(".opsis-tip")).toContainText(/Q\d/);
    await picture(page, "08-full-screen");
    expect(await smallTargets(full)).toEqual([]);
    await full.getByRole("button", { name: "Table", exact: true }).tap();
    await expect(full.getByRole("row")).not.toHaveCount(0);
    await full.getByRole("button", { name: "Close full screen" }).tap();
    await expect(full).toHaveCount(0);
    if (swipes) {
      const canvas = tile(page, "By channel").locator("canvas");
      await fingers(page, [await within(canvas, 0.45, 0.5), await within(canvas, 0.15, 0.3)], [await within(canvas, 0.55, 0.5), await within(canvas, 0.85, 0.7)]);
      await expect(sheet(page, "By channel").locator("canvas")).toBeVisible();
      await sheet(page, "By channel").getByRole("button", { name: "Close full screen" }).tap();
    }
  });

  await test.step("a table: its rows filter, in the page and full screen", async () => {
    await tile(page, "By state").getByRole("button", { name: "By state: full screen" }).tap();
    const full = sheet(page, "By state");
    await expect(full.getByRole("row")).toHaveCount(9);
    await expectToFit(page, "The table");
    await full.getByRole("button", { name: "Gifts" }).tap();
    await expect(full.getByRole("columnheader", { name: "Gifts" })).toHaveAttribute("aria-sort", "ascending");
    await full.getByRole("button", { name: "Queensland" }).tap();
    await expect(full.getByRole("button", { name: "Filtering by Queensland" })).toBeVisible();
    await picture(page, "09-table");
    await full.getByRole("button", { name: "Close full screen" }).tap();
    await expect(chip(page, "State: Queensland")).toBeVisible();
    await tile(page, "Gifts").scrollIntoViewIfNeeded();
    await expectGifts(await gifts({ field: "demo_regions.state", op: "eq", values: ["Queensland"] }));
    await pill(page, "Reset filters").tap();
    await expectGifts(all);
  });

  await test.step("everything on it is large enough for a finger", async () => {
    expect(await smallTargets(page.locator("main"))).toEqual([]);
  });
  expect(problems).toEqual([]);
});

const GIFTS = [
  "id,fund,amount,gift_date",
  "1,Library,100,2026-01-15",
  "2,Sport,200,2026-02-15",
  "3,Library,300,2026-03-15",
  "4,Sport,400,2026-04-15",
  "5,Arts,500,2026-05-15",
].join("\n");

test("a phone layout, pages, a slicer that is out of sight, and what loads first", async ({ page }) => {
  const problems = watchPage(page);
  const dashboards: string[] = [];
  let gifts: Fixture | undefined;
  await page.goto("dashboards");
  try {
    gifts = await createDataset(page, GIFTS);
    const { dataset } = gifts;
    const total = `${dataset}.total_amount`;
    const item = (title: string, visual: string, y: number, h: number, extra: object) => ({
      id: title.replace(" ", "_"), title, page: "one", visual, position: { x: 0, y, w: 6, h }, dataset, ...extra,
    });
    const bars = { category: [`${dataset}.fund`], value: [total] };
    const slicer = (id: string, field: string, x: number, extra: object) => ({
      id, title: id, page: "one", visual: "slicer", position: { x, y: 0, w: 3, h: 3 }, bindings: { field: [`${dataset}.${field}`] }, ...extra,
    });
    const spec = {
      specVersion: 2,
      title: `Phone ${gifts.stamp}`,
      layout: { columns: 12, rowHeight: 40 },
      pages: [{ id: "one", title: "Overview" }, { id: "two", title: "More of it" }],
      items: [
        // Filters from the start, and not on phones: the phone has to say so.
        slicer("Fund", "fund", 0, { slicer: { type: "list", default: ["Library", "Arts"] }, phone: { hidden: true } }),
        slicer("When", "gift_date", 3, { slicer: { type: "date" } }),
        item("Total", "kpi", 3, 3, { bindings: { value: [total] } }),
        item("Words", "text", 6, 3, { dataset: undefined, config: { markdown: "Left out on phones" }, phone: { hidden: true } }),
        ...[1, 2, 3, 4, 5, 6].map((n) => item(`Bars ${n}`, "bar", 9 + 8 * n, 8, { bindings: bars, ...(n === 3 ? { phone: { order: 0, h: 5 } } : {}) })),
        { ...item("Second", "kpi", 0, 3, { bindings: { value: [total] } }), page: "two" },
      ],
      interactions: { crossFilter: true },
    };
    const made = await api(page, "POST", "api/dashboards", { title: spec.title, spec });
    dashboards.push(made.id);

    // Every answer is held back until it is let go, to see what is asked for first.
    let letGo = () => {};
    const gate = new Promise<void>((resolve) => (letGo = resolve));
    const asked: string[] = [];
    await page.route(/\/api\/dashboards\/[^/]+\/data$/, async (route) => {
      asked.push(route.request().postDataJSON().itemId);
      await gate;
      await route.continue();
    });

    await test.step("the order, the heights and what is hidden are as they were arranged", async () => {
      await page.goto(`dashboards/${made.id}`);
      await expect(page.locator("[data-item]")).toHaveCount(7);
      expect(await page.locator("[data-item]").evaluateAll((all) => all.map((tile) => (tile as HTMLElement).dataset.item))).toEqual([
        "Bars_3", "Total", "Bars_1", "Bars_2", "Bars_4", "Bars_5", "Bars_6",
      ]);
      expect((await tile(page, "Bars 3").boundingBox())!.height).toBe(5 * 40 + 4 * 12);
    });

    await test.step("what is on the screen loads first, and then the rest", async () => {
      await expect.poll(() => asked.length).toBeGreaterThan(1);
      await page.waitForTimeout(1_000); // nothing more is asked for while these are on their way
      expect(asked).toEqual(expect.arrayContaining(["Bars_3", "Total", "Bars_1"]));
      for (const far of ["Bars_4", "Bars_5", "Bars_6"]) expect(asked).not.toContain(far);
      letGo();
      await expect.poll(() => [...new Set(asked)].length).toBe(7);
      // It has the data of all of them, and a picture only of those near the screen.
      await expect(tile(page, "Bars 3").locator("canvas")).toBeVisible();
      await expect(tile(page, "Bars 6").locator("canvas")).toHaveCount(0);
      await tile(page, "Bars 6").scrollIntoViewIfNeeded();
      await expect(tile(page, "Bars 6").locator("canvas")).toBeVisible();
    });

    await test.step("a slicer that is hidden on phones says what it filters, and can be cleared", async () => {
      await expect(filters(page).getByRole("button")).toHaveText([/^Fund: Library, Arts×: remove$/, /^When: All/]);
      await expect(tile(page, "Total")).toContainText("900");
      await pill(page, /^Fund/).tap();
      await expect(tile(page, "Total")).toContainText("1,500");
      await expect(filters(page).getByRole("button")).toHaveText([/^When: All/, "Reset filters"]);
      await pill(page, "Reset filters").tap();
      await expect(tile(page, "Total")).toContainText("900");
    });

    await test.step("another page starts at its top", async () => {
      await tile(page, "Bars 6").scrollIntoViewIfNeeded();
      const tabs = page.getByRole("tablist", { name: "Pages" });
      await expect(tabs).toBeInViewport();
      await tabs.getByRole("tab", { name: "More of it" }).tap();
      await expect(tile(page, "Second")).toContainText("1,500"); // that slicer is on the first page only
      expect(await page.evaluate(() => scrollY)).toBe(0);
      expect(await smallTargets(tabs)).toEqual([]);
      await tabs.getByRole("tab", { name: "Overview" }).tap();
      await expect(tile(page, "Total")).toContainText("900");
    });

    await test.step("a sheet stays above the keyboard, and a date can be typed", async () => {
      await pill(page, /^When/).tap();
      const when = sheet(page, "When");
      await when.getByLabel("When: from", { exact: true }).fill("2026-03-01");
      await expect(pill(page, /^When: From 1 Mar 2026/)).toHaveCount(1);
      const low = async () => {
        const box = (await when.boundingBox())!;
        return Math.round(box.y + box.height);
      };
      expect(await low()).toBe(page.viewportSize()!.height);
      await page.evaluate(() => {
        Object.defineProperty(visualViewport, "height", { configurable: true, value: 500 }); // a keyboard opens
        visualViewport!.dispatchEvent(new Event("resize"));
      });
      await expect.poll(low).toBe(500);
      await done(page, "When");
      await expect(tile(page, "Total")).toContainText("800");
    });
    expect(problems).toEqual([]);
  } finally {
    await removeFixture(page, gifts, dashboards);
  }
});

test("an imported visual: a tap shows, a second one selects, also in full screen", async ({ page }) => {
  const problems = watchPage(page);
  const dashboards: string[] = [];
  let gifts: Fixture | undefined;
  await page.goto("dashboards");
  const visual = `phone_dots_${Date.now().toString(36)}`;
  try {
    gifts = await createDataset(page);
    const { dataset } = gifts;
    const files: Map<string, Buffer | object> = await kitFiles("template");
    files.set("manifest.json", { ...JSON.parse(String(files.get("manifest.json"))), id: visual });
    await installPackage(page, await makePackage(files));
    const total = `${dataset}.total_amount`;
    const item = (id: string, h: number, extra: object) => ({ id, title: id, position: { x: 0, y: h, w: 12, h }, dataset, ...extra });
    const spec = {
      specVersion: 2,
      title: `Dots ${gifts.stamp}`,
      layout: { columns: 12, rowHeight: 40 },
      items: [
        item("Total", 3, { visual: "kpi", bindings: { value: [total] } }),
        item("Dots", 6, { visual, bindings: { category: [`${dataset}.fund`], value: [total] } }),
        item("Rows", 20, { visual: "table", bindings: { columns: [`${dataset}.fund`, total] } }), // so that it can scroll
      ],
      interactions: { crossFilter: true },
    };
    const made = await api(page, "POST", "api/dashboards", { title: spec.title, spec });
    dashboards.push(made.id);
    await page.goto(`dashboards/${made.id}`);
    const line = (where: Locator, name: string) => where.frameLocator("iframe").getByRole("button", { name });
    const tip = page.getByRole("tooltip");

    await test.step("the first tap on a mark shows its tooltip, and the second selects it", async () => {
      await line(tile(page, "Dots"), "Library").tap();
      await expect(tip).toContainText("Library");
      await expect(tip).toContainText("Tap again to filter by it");
      await line(tile(page, "Dots"), "Sport").tap();
      await expect(tip).toContainText("Sport");
      await expect(tile(page, "Total")).toContainText("1,000");
      await picture(page, "17-imported-visual");
      await line(tile(page, "Dots"), "Sport").tap();
      await expect(tile(page, "Total")).toContainText("700");
      await expect(chip(page, "Fund: Sport")).toBeVisible();
      await expect(line(tile(page, "Dots"), "Sport")).toHaveAttribute("aria-pressed", "true");
    });

    await test.step("the tooltip goes when something else is tapped, and when the page scrolls", async () => {
      await tapAt(page, tile(page, "Total"), 0.9, 0.5);
      await expect(tip).toHaveCount(0);
      await line(tile(page, "Dots"), "Library").tap();
      await expect(tip).toContainText("Library");
      await page.evaluate(() => scrollBy(0, 60));
      await expect(tip).toHaveCount(0);
      await expect(tile(page, "Total")).toContainText("700"); // and nothing else was selected
    });

    await test.step("full screen has it too, over the page", async () => {
      await tile(page, "Dots").getByRole("button", { name: "Dots: full screen" }).tap();
      await line(sheet(page, "Dots"), "Library").tap();
      await expect(sheet(page, "Dots").getByRole("tooltip")).toContainText("Library");
      await line(sheet(page, "Dots"), "Library").tap();
      await page.getByRole("button", { name: "Close full screen" }).tap();
      await expect(tile(page, "Total")).toContainText("300");
    });
    expect(problems).toEqual([]);
  } finally {
    await removeFixture(page, gifts, dashboards);
    await removeVisual(page, visual);
  }
});

test("the menu, the list of dashboards, and every other page fit a phone", async ({ page }) => {
  const problems = watchPage(page);
  const dashboards: string[] = [];
  await page.goto("dashboards");
  try {
    const title = `On a phone ${Date.now().toString(36)}`;
    const made = await api(page, "POST", "api/dashboards", { title });
    dashboards.push(made.id);
    const menu = page.getByRole("dialog", { name: "Menu" });
    const openMenu = async () => {
      await page.getByRole("button", { name: "Menu", exact: true }).tap();
      await expect(menu).toBeVisible();
    };

    await test.step("the menu opens from the left, and closes when it has led somewhere", async () => {
      await page.goto("");
      await expect(page.getByRole("navigation", { name: "Main" })).toHaveCount(0);
      await openMenu();
      await picture(page, "10-menu");
      expect(await smallTargets(menu)).toEqual([]);
      await menu.getByRole("link", { name: "Dashboards" }).tap();
      await expect(menu).toHaveCount(0);
      await expect(page.getByRole("heading", { name: "Dashboards" })).toBeVisible();
      await openMenu();
      await menu.getByRole("link", { name: "Dashboards" }).tap(); // it is there already
      await expect(menu).toHaveCount(0);
      await openMenu();
      await page.touchscreen.tap(page.viewportSize()!.width - 10, 400); // the page beside it
      await expect(menu).toHaveCount(0);
    });

    await test.step("a dashboard opens from anywhere on its row, and is not edited here", async () => {
      await page.goto("dashboards");
      await picture(page, "11-dashboards");
      await expect(page.getByLabel("Name of the new dashboard")).toHaveCount(0);
      await tapAt(page, page.getByRole("row").filter({ hasText: title }), 0.9, 0.8);
      await expect(page.getByRole("heading", { name: title })).toBeVisible();
      await expect(page.getByRole("link", { name: "Edit" })).toHaveCount(0);
      await page.getByRole("button", { name: "More" }).tap();
      await expect(sheet(page, "More")).toContainText("open it on a computer or a tablet");
      await done(page, "More");
      await page.goto(`dashboards/${made.id}/edit`);
      await expect(page.getByRole("heading", { name: "Editing needs a wider screen" })).toBeVisible();
      await page.getByRole("link", { name: "View the dashboard" }).tap();
      await expect(page.getByRole("heading", { name: title })).toBeVisible();
    });

    await test.step("no page is wider than the screen", async () => {
      await page.goto("");
      await openMenu();
      const links = await menu.getByRole("link").evaluateAll((all) => all.map((link) => (link as HTMLAnchorElement).href));
      expect(links.length).toBeGreaterThan(12);
      const datasets = (await api(page, "GET", "api/datasets")) as { id: string }[];
      for (const path of [...links, ...datasets.slice(0, 1).map(({ id }) => `datasets/${id}`), "docs/guide/06-dashboards"]) {
        await page.goto(path, { waitUntil: "networkidle" });
        await expect(page.getByRole("heading").first()).toBeVisible();
        await expectToFit(page, path);
      }
    });
    expect(problems).toEqual([]);
  } finally {
    await removeFixture(page, undefined, dashboards);
  }
});

const NOBODY = { cookies: [], origins: [] };
const PASSWORD = "Smoke-Test-Pass-2026";

/** A phone that nobody is signed in on. */
const freshPhone = async (browser: Browser): Promise<Page> => (await browser.newContext({ storageState: NOBODY })).newPage();

test("signing in, an invitation, sharing and a share link, on a phone", async ({ page, browser }) => {
  test.skip(!serverMode, "Needs the server-mode stack: npm run smoke runs it.");
  await page.goto("dashboards");
  const id = await demoDashboard(page);
  const stamp = Date.now().toString(36);
  const email = `phone-${test.info().project.name}-${stamp}@smoke.test`;
  const shareTitle = "Giving overview (demo)";

  await test.step("an invitation is accepted on the phone", async () => {
    await api(page, "POST", "api/users", { email, displayName: "Phone Smoke", role: "viewer" });
    const mailbox = await request.newContext({ storageState: NOBODY });
    let link: string | undefined;
    await expect
      .poll(async () => {
        const messages = await (await mailbox.get(`${fakeMailURL}/messages?to=${encodeURIComponent(email)}`)).json();
        return (link = SET_PASSWORD_LINK.exec(messages.at(-1)?.text ?? "")?.[0]);
      }, { timeout: 30_000 })
      .toBeTruthy();
    await mailbox.dispose();
    const person = await freshPhone(browser);
    await person.goto(link!);
    await person.getByLabel("New password").fill(PASSWORD);
    await person.getByLabel("Repeat the password").fill(PASSWORD);
    await expectToFit(person, "Setting a password");
    expect(await smallTargets(person.locator("main"))).toEqual([]);
    expect(await tooWide(person.locator("main"))).toEqual([]);
    await picture(person, "12-invitation");
    await person.getByRole("button", { name: "Set password and sign in" }).tap();
    await expect(person.getByRole("button", { name: "Menu", exact: true })).toBeVisible();
    await person.context().close();
  });

  await test.step("an admin shares the dashboard with that person, and with a link, from the phone", async () => {
    await page.goto(`dashboards/${id}`);
    await page.getByRole("button", { name: "More" }).tap();
    const more = sheet(page, "More");
    await expect(more.getByRole("heading", { name: "Public links" })).toBeVisible();
    await expect(more.getByLabel("View as")).toBeVisible();
    await more.getByLabel("Share with", { exact: true }).selectOption({ label: `Phone Smoke (${email})` });
    await more.getByRole("button", { name: "Add", exact: true }).tap();
    await more.getByRole("button", { name: "Save sharing" }).tap();
    await expect(more.getByText("Not saved yet.")).toHaveCount(0);
    await expect(more.getByText(email)).toBeVisible();
    await more.getByLabel("View as").scrollIntoViewIfNeeded();
    await picture(page, "13-more");
    await more.getByLabel("Password (optional)").fill(PASSWORD);
    await more.getByRole("button", { name: "Create link" }).tap();
    await expect(more.getByText(/\/s\//)).toBeVisible();
    await expect(more.getByRole("row")).not.toHaveCount(0);
    expect(await tooWide(more)).toEqual([]);
    expect(await smallTargets(more)).toEqual([]);
    await more.getByRole("button", { name: "Done" }).first().tap(); // the link, which is shown once
    await done(page, "More");
  });

  await test.step("the person signs in, finds the dashboard and signs out", async () => {
    const person = await freshPhone(browser);
    const trouble = watchPage(person);
    await person.goto("dashboards");
    await expect(person.getByRole("heading", { name: "Sign in" })).toBeVisible();
    await expectToFit(person, "Signing in");
    expect(await smallTargets(person.locator("main"))).toEqual([]);
    await picture(person, "14-sign-in");
    await person.getByLabel("Email").fill(email);
    await person.getByLabel("Password").fill(PASSWORD);
    await person.getByRole("button", { name: "Sign in", exact: true }).tap();
    await person.getByRole("link", { name: shareTitle }).tap();
    await expect(tile(person, "Gifts")).toContainText(/Gifts[\d,]+/);
    // A viewer can have it emailed, and change nothing.
    await person.getByRole("button", { name: "More" }).tap();
    await expect(sheet(person, "More")).toContainText("Email me this dashboard");
    await expect(sheet(person, "More")).not.toContainText("To edit this dashboard");
    await done(person, "More");
    await person.getByRole("button", { name: "Menu", exact: true }).tap();
    await person.getByRole("dialog", { name: "Menu" }).getByRole("button", { name: "Sign out" }).tap();
    await expect(person.getByRole("heading", { name: "Sign in" })).toBeVisible();
    expect(trouble).toEqual([]);
    await person.context().close();
  });

  await test.step("a share link with a password, without signing in", async () => {
    const link = await api(page, "POST", `api/dashboards/${id}/links`, { name: "Phone", password: PASSWORD });
    const visitor = await freshPhone(browser);
    const trouble = watchPage(visitor);
    await visitor.goto(link.url);
    await expect(visitor.getByRole("heading", { name: "This dashboard needs a password" })).toBeVisible();
    await picture(visitor, "15-share-link-password");
    await visitor.getByLabel("Password").fill(PASSWORD);
    await visitor.getByRole("button", { name: "Open" }).tap();
    await expect(tile(visitor, "Gifts")).toContainText(/Gifts[\d,]+/);
    await expectToFit(visitor, "A shared dashboard");
    const before = (await tile(visitor, "Gifts").textContent())!;
    await pill(visitor, /^State/).tap();
    await sheet(visitor, "State").getByText("Tasmania", { exact: true }).tap();
    await done(visitor, "State");
    await expect(tile(visitor, "Gifts")).not.toHaveText(before);
    await expect(pill(visitor, /^State: Tasmania/)).toBeVisible();
    await picture(visitor, "16-share-link");
    await tile(visitor, "By fund").getByRole("button", { name: "By fund: full screen" }).tap();
    await expect(sheet(visitor, "By fund").locator("canvas")).toBeVisible();
    expect(trouble).toEqual([]);
    await visitor.context().close();
  });
});
