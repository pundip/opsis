// V7 on a phone (ADR-044): a dashboard is exported from the sheet "More", and the file is opened
// on the phone, without a network, and used with fingers. Upright and on its side: a phone on
// its side is a phone too (ADR-043). In Chromium as on Android, and in WebKit as on an iPhone.
import { type Locator, type Page, expect } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { RUN } from "../global-setup";
import { type Fixture, api, createDataset, removeFixture, watchPage } from "./helpers";
import { expectToFit, picture, smallTargets, tapAt, test } from "./touch";

const DOWNLOADS = `test-results/${RUN}-files`;
mkdirSync(DOWNLOADS, { recursive: true });

const SCREENS = [["upright", { width: 390, height: 844 }], ["on its side", { width: 844, height: 390 }]] as const;
const tile = (page: Page, id: string): Locator => page.locator(`[data-item="${id}"]`);
const pill = (page: Page, name: string | RegExp): Locator => page.getByRole("group", { name: "Filters" }).getByRole("button", { name });
const sheet = (page: Page, name: string): Locator => page.getByRole("dialog", { name, exact: true });

/** One column, nothing at the side, everything large enough to press, and the sizes of a phone. */
async function expectPhone(page: Page, what: string): Promise<void> {
  await expectToFit(page, what);
  await expect(page.locator(".react-grid-item")).toHaveCount(0);
  const { width } = page.viewportSize()!;
  const boxes = await page.locator("[data-item]").evaluateAll((tiles) => tiles.map((each) => each.getBoundingClientRect().toJSON()));
  expect(boxes.length).toBeGreaterThan(0);
  for (const box of boxes) expect([box.left, Math.round(box.right)], what).toEqual([12, width - 12]);
  // 24 pixels on a computer. Not so on its side, what comes from index.css is missing.
  await expect(page.locator("h1").last(), what).toHaveCSS("font-size", "20px");
  expect(await smallTargets(page.locator("body")), what).toEqual([]);
}

test("a dashboard is exported from a phone, and its file is used on one, upright and on its side", async ({ page }) => {
  const problems = watchPage(page);
  const dashboards: string[] = [];
  let fixture: Fixture | undefined;
  await page.goto("dashboards");
  try {
    fixture = await createDataset(page);
    const { dataset: g, stamp } = fixture;
    const money = { value: [`${g}.total_amount`] };
    const spec = {
      specVersion: 2,
      title: `Pocket ${stamp}`,
      layout: { columns: 12, rowHeight: 40 },
      filters: [{ id: "fund", type: "multiSelect", field: `${g}.fund`, label: "Fund" }],
      items: [
        { id: "channel", visual: "slicer", title: "Channel", position: { x: 0, y: 0, w: 4, h: 4 }, bindings: { field: [`${g}.channel`] }, slicer: { type: "list" } },
        { id: "total", visual: "kpi", title: "Total", position: { x: 4, y: 0, w: 8, h: 4 }, dataset: g, bindings: money },
        {
          id: "funds", visual: "bar", title: "Funds", position: { x: 0, y: 4, w: 12, h: 7 }, dataset: g,
          bindings: { category: [`${g}.fund`], ...money }, config: { orientation: "horizontal" }, sort: [{ field: `${g}.fund`, dir: "asc" }],
        },
      ],
      interactions: { crossFilter: true },
    };
    dashboards.push((await api(page, "POST", "api/dashboards", { title: spec.title, spec })).id);
    await page.goto(`dashboards/${dashboards[0]}`);
    await expect(tile(page, "total")).toContainText("1,000");

    await test.step("in Opsis, a phone on its side has the layout of a phone too", async () => {
      for (const [what, size] of SCREENS) {
        await page.setViewportSize(size);
        await expectPhone(page, `The dashboard ${what}`);
      }
      await page.setViewportSize(SCREENS[0][1]);
    });

    const path = join(DOWNLOADS, `${test.info().project.name}.html`);
    await test.step("Export is under More", async () => {
      await page.getByRole("button", { name: "More", exact: true }).tap();
      const more = sheet(page, "More");
      await more.getByRole("button", { name: "Export", exact: true }).tap();
      await expect(more).toContainText(/Size: [\d.]+ MB of at most \d+ MB, with \d+ rows of data\./);
      await more.getByText("Keep parts as they are now, for a smaller file").tap();
      await expect(more.getByRole("checkbox", { name: /^Channel/ })).toBeVisible();
      expect(await smallTargets(more)).toEqual([]);
      await more.getByText(/^Size: /).scrollIntoViewIfNeeded(); // that check goes to the end of the sheet
      await picture(page, "export");
      const download = page.waitForEvent("download");
      await more.getByRole("button", { name: "Export", exact: true }).tap();
      await (await download).saveAs(path);
      await expect(more.getByText(/^Saved as Pocket .+\.html \([\d.]+ MB\)\.$/)).toBeVisible();
    });

    await test.step("the file works with fingers, without a network", async () => {
      await page.context().setOffline(true);
      const file = await page.context().newPage();
      const wrong = watchPage(file);
      await file.goto(pathToFileURL(path).href);
      for (const [what, size] of SCREENS) {
        await file.setViewportSize(size);
        await expect(tile(file, "total")).toContainText("1,000");
        await expectPhone(file, `The file ${what}`);
        await expect(file.locator("[data-caption]")).toContainText([/^Exported from Opsis by .+ Data as at /, /^Exported from Opsis by .+ Data as at /]); // one under each tile
        await picture(file, `file-${what.replaceAll(" ", "-")}`);

        await pill(file, /^Channel/).tap();
        await sheet(file, "Channel").getByRole("checkbox", { name: "Online" }).tap();
        await sheet(file, "Channel").getByRole("button", { name: "Done" }).tap();
        await expect(tile(file, "total")).toContainText("400");
        // A tap on a bar says what is there, and a second one filters by it. This is one of two.
        const bars = tile(file, "funds").locator("canvas");
        await tapAt(file, bars, 0.4, 0.25);
        await expect(tile(file, "funds").locator(".opsis-tip")).toContainText(/^(Library|Sport)/);
        await expect(tile(file, "total")).toContainText("400");
        await tapAt(file, bars, 0.4, 0.25);
        await expect(tile(file, "total")).toContainText(/Total(100|300)$/);
        await pill(file, "Reset filters").tap();
        await expect(tile(file, "total")).toContainText("1,000");
      }
      expect(wrong).toEqual([]);
      await file.close();
      await page.context().setOffline(false);
    });
    expect(problems).toEqual([]);
  } finally {
    await page.context().setOffline(false);
    await removeFixture(page, fixture, dashboards);
  }
});
