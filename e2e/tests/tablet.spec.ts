// V6: a tablet keeps the grid and the editor of a computer, with a compact header and
// controls that a finger can use (ADR-043).
import { type Locator, type Page, expect, test } from "@playwright/test";
import { type Fixture, api, createDataset, removeFixture, watchPage } from "./helpers";
import { expectToFit, fingers, picture, smallTargets, tapAt, within } from "./touch";

const tile = (page: Page, title: string): Locator =>
  page.locator("[data-item]").filter({ has: page.getByRole("heading", { name: title, exact: true }) });

test("a dashboard is viewed and edited on a tablet, with fingers", async ({ page }) => {
  const problems = watchPage(page);
  const dashboards: string[] = [];
  let gifts: Fixture | undefined;
  await page.goto("dashboards");
  try {
    gifts = await createDataset(page);
    const { dataset } = gifts;
    const total = `${dataset}.total_amount`;
    const spec = {
      specVersion: 2,
      title: `Tablet ${gifts.stamp}`,
      layout: { columns: 12, rowHeight: 40 },
      filters: [{ id: "fund", type: "select", field: `${dataset}.fund`, label: "Fund" }],
      items: [
        { id: "amount", visual: "slicer", title: "Amount", position: { x: 0, y: 0, w: 6, h: 3 }, bindings: { field: [`${dataset}.amount`] }, slicer: { type: "between" } },
        { id: "total", visual: "kpi", title: "Total", position: { x: 6, y: 0, w: 6, h: 3 }, dataset, bindings: { value: [total] } },
        {
          id: "bars", visual: "bar", title: "Bars", position: { x: 0, y: 3, w: 12, h: 8 }, dataset,
          bindings: { category: [`${dataset}.channel`], value: [total] },
        },
        { id: "rows", visual: "table", title: "Rows", position: { x: 0, y: 11, w: 12, h: 6 }, dataset, bindings: { columns: [`${dataset}.fund`, total] } },
      ],
      interactions: { crossFilter: true },
    };
    const made = await api(page, "POST", "api/dashboards", { title: spec.title, spec });
    dashboards.push(made.id);

    await test.step("the grid, with a menu that opens", async () => {
      await page.goto(`dashboards/${made.id}`);
      await expect(tile(page, "Total")).toContainText("1,000");
      await expect(page.locator(".react-grid-item")).toHaveCount(4);
      const [slicer, kpi] = [(await tile(page, "Amount").boundingBox())!, (await tile(page, "Total").boundingBox())!];
      expect(Math.round(kpi.y)).toBe(Math.round(slicer.y)); // side by side
      await expectToFit(page, "The dashboard");
      await page.getByRole("button", { name: "Menu", exact: true }).tap();
      await expect(page.getByRole("dialog", { name: "Menu" }).getByRole("link", { name: "Dashboards" })).toBeVisible();
      await page.getByRole("button", { name: "Close the menu" }).tap();
      await picture(page, "01-dashboard");
    });

    await test.step("a range is dragged, a chart is tapped, and a visual opens full screen", async () => {
      const line = tile(page, "Amount").locator("div:has(> input[type=range])");
      await fingers(page, [await within(line, 0.03, 0.5), await within(line, 0.5, 0.5)]);
      await expect(tile(page, "Total")).toContainText("700"); // 300 and 400
      await page.getByRole("button", { name: "Reset filters" }).tap();
      await expect(tile(page, "Total")).toContainText("1,000");

      const canvas = tile(page, "Bars").locator("canvas");
      await tapAt(page, canvas, 0.5, 0.6);
      await expect(tile(page, "Bars").locator(".opsis-tip")).toBeVisible();
      await expect(tile(page, "Total")).toContainText("1,000");
      await tapAt(page, canvas, 0.5, 0.6);
      await expect(page.getByRole("group", { name: "Filters" })).toContainText(/Channel: (Online|Mail|Event)/);
      await expect(tile(page, "Total")).not.toContainText("1,000");
      await page.getByRole("button", { name: "Reset filters" }).tap();
      await tile(page, "Rows").getByRole("button", { name: "Rows: full screen" }).tap();
      await expect(page.getByRole("dialog", { name: "Rows" }).getByRole("row")).toHaveCount(3);
      await page.getByRole("button", { name: "Close full screen" }).tap();
      expect(await smallTargets(page.locator("main"))).toEqual([]);
    });

    await test.step("the editor: tiles move and the phone layout is arranged with fingers", async () => {
      await page.goto(`dashboards/${made.id}/edit`);
      await expect(tile(page, "Total")).toContainText("1,000");
      await expectToFit(page, "The editor");
      const before = (await tile(page, "Rows").boundingBox())!;
      const from = await within(tile(page, "Rows").getByRole("heading"), 0.5, 0.5);
      await fingers(page, [from, [from[0], from[1] - 420]]);
      await expect(page.getByText("Unsaved changes")).toBeVisible();
      await tile(page, "Rows").scrollIntoViewIfNeeded();
      await expect.poll(async () => (await tile(page, "Rows").boundingBox())!.y + (await page.evaluate(() => scrollY))).toBeLessThan(before.y);

      await page.getByRole("button", { name: "Phone layout" }).tap();
      const arranged = page.locator("[data-arranged] [data-item]");
      const order = () => arranged.evaluateAll((all) => all.map((one) => (one as HTMLElement).dataset.item));
      const first = await order();
      const [low, high] = [page.locator("[data-arranged]").nth(1), page.locator("[data-arranged]").nth(0)];
      await fingers(page, [await within(low.getByTitle("Drag to move"), 0.5, 0.5), await within(high.getByTitle("Drag to move"), 0.5, 0.5)]);
      await expect.poll(order).toEqual([first[1], first[0], ...first.slice(2)]);
      await picture(page, "02-phone-layout");
    });
    expect(problems).toEqual([]);
  } finally {
    await removeFixture(page, gifts, dashboards);
  }
});
