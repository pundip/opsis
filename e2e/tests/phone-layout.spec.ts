// V6: the Phone layout of the editor (ADR-043). On a computer, what a phone shows of a
// page is chosen: which visuals, in what order, how high. Then a phone shows it, and the
// grid of the computer has not changed.
import { type Page, expect, test } from "@playwright/test";
import { serverMode } from "../playwright.config";
import { type Fixture, api, createDataset, removeFixture, watchPage } from "./helpers";

test("what a phone shows is arranged in the editor, and a phone shows it", async ({ page, browser }) => {
  const problems = watchPage(page);
  const dashboards: string[] = [];
  let gifts: Fixture | undefined;
  await page.goto("dashboards");
  try {
    gifts = await createDataset(page);
    const { dataset } = gifts;
    const item = (id: string, visual: string, x: number, y: number, extra: object) => ({ id, title: id, visual, position: { x, y, w: 6, h: 6 }, ...extra });
    const bars = { dataset, bindings: { category: [`${dataset}.fund`], value: [`${dataset}.total_amount`] } };
    const spec = {
      specVersion: 2,
      title: `Arranged ${gifts.stamp}`,
      layout: { columns: 12, rowHeight: 40 },
      items: [
        item("Fund", "slicer", 0, 0, { bindings: { field: [`${dataset}.fund`] }, slicer: { type: "list" } }),
        item("Channel", "slicer", 6, 0, { bindings: { field: [`${dataset}.channel`] }, slicer: { type: "list" } }),
        item("Total", "kpi", 0, 6, { dataset, bindings: { value: [`${dataset}.total_amount`] } }),
        item("First", "bar", 6, 6, bars),
        item("Second", "bar", 0, 12, bars),
        item("Third", "bar", 6, 12, bars),
      ],
    };
    const made = await api(page, "POST", "api/dashboards", { title: spec.title, spec });
    dashboards.push(made.id);
    const saved = async () => (await api(page, "GET", `api/dashboards/${made.id}`)).spec;
    const before = (await saved()).items.map((one: any) => one.position);

    const phone = page.getByRole("region", { name: "This page on a phone" });
    const order = (on: Page = page) => on.locator("[data-item]").evaluateAll((all) => all.map((tile) => (tile as HTMLElement).dataset.item));
    const height = (on: Page, id: string) => on.locator(`[data-item="${id}"]`).evaluate((tile) => (tile as HTMLElement).offsetHeight);

    await test.step("it starts in the order the page is read, with the slicers as buttons at the top", async () => {
      await page.goto(`dashboards/${made.id}/edit`);
      await expect(page.locator("[data-item]")).toHaveCount(6);
      await page.getByRole("button", { name: "Phone layout" }).click();
      await expect(phone.locator("[data-item]")).toHaveCount(4);
      expect(await order()).toEqual(["Total", "First", "Second", "Third"]);
      await expect(phone.getByText("Fund: All")).toBeVisible();
      await expect(page.getByRole("button", { name: "Back to automatic" })).toBeDisabled();
      await expect(phone.locator('[data-item="First"] canvas')).toBeVisible();
    });

    await test.step("dragging by the bar moves a visual, and by its lower edge makes it taller", async () => {
      const bar = (id: string) => phone.getByRole("group", { name: `${id}, on a phone` }).getByTitle("Drag to move");
      const [from, to] = [(await bar("First").boundingBox())!, (await bar("Total").boundingBox())!];
      await page.mouse.move(from.x + 40, from.y + 10);
      await page.mouse.down();
      await page.mouse.move(to.x + 40, to.y + 5, { steps: 5 });
      await page.mouse.up();
      expect(await order()).toEqual(["First", "Total", "Second", "Third"]);

      const was = await height(page, "First");
      const edge = (await phone.getByTitle("Drag to change the height").first().boundingBox())!;
      await page.mouse.move(edge.x + 20, edge.y + 3);
      await page.mouse.down();
      await page.mouse.move(edge.x + 20, edge.y + 3 - 104, { steps: 5 });
      await page.mouse.up();
      expect(await height(page, "First")).toBe(was - 104); // two rows, with the gaps between them
      await page.keyboard.press("ControlOrMeta+Z");
      expect(await height(page, "First")).toBe(was); // one drag is one step
      await page.keyboard.press("ControlOrMeta+Shift+Z");
      expect(await height(page, "First")).toBe(was - 104);
    });

    await test.step("a window made narrow, and wide again, keeps what is not saved", async () => {
      const wide = page.viewportSize()!;
      await page.setViewportSize({ width: 390, height: 844 });
      await expect(page.getByRole("heading", { name: "Editing needs a wider screen" })).toBeVisible();
      await expect(phone).toBeHidden();
      await page.setViewportSize(wide);
      await expect(phone).toBeVisible();
      await expect(page.getByText("Unsaved changes")).toBeVisible();
      expect(await order()).toEqual(["First", "Total", "Second", "Third"]);
    });

    await test.step("buttons do the same, and hide and show", async () => {
      await phone.getByRole("button", { name: "Move Second down" }).click();
      expect(await order()).toEqual(["First", "Total", "Third", "Second"]);
      await phone.getByRole("button", { name: "Make Third taller" }).click();
      await phone.getByRole("button", { name: "Hide Total on phones" }).click();
      await phone.getByRole("button", { name: "Hide Second on phones" }).click();
      expect(await order()).toEqual(["First", "Third"]);
      const aside = page.getByRole("region", { name: "Not on phones" });
      await expect(aside.getByRole("listitem")).toHaveCount(2);
      await aside.getByRole("button", { name: "Show Total on phones" }).click();
      expect(await order()).toEqual(["First", "Total", "Third"]);
      const slicers = page.getByRole("region", { name: "Slicers" });
      await slicers.getByRole("button", { name: "Move Channel (slicer) up" }).click();
      await expect(slicers.getByRole("listitem").first()).toContainText("Channel");
      await page.getByRole("button", { name: "Done", exact: true }).click();
      await expect(phone).toHaveCount(0);
      await page.getByRole("button", { name: "Save", exact: true }).click();
      await expect(page.getByRole("status").filter({ hasText: /Saved as version/ })).toHaveText("Saved as version 2");
      const now = await saved();
      expect(now.items.map((one: any) => one.position)).toEqual(before); // the grid is as it was
      expect(now.items.find((one: any) => one.id === "First").phone).toMatchObject({ h: 4 });
      expect(now.items.find((one: any) => one.id === "Second").phone).toMatchObject({ hidden: true });
    });

    await test.step(serverMode ? "a phone with a share link shows it" : "a phone shows it", async () => {
      const screen = { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true };
      let address = `dashboards/${made.id}`;
      if (serverMode) {
        await api(page, "POST", `api/dashboards/${made.id}/publish`);
        address = (await api(page, "POST", `api/dashboards/${made.id}/links`, { name: "Phone" })).url;
      }
      const context = await browser.newContext({ ...screen, ...(serverMode ? { storageState: { cookies: [], origins: [] } } : {}) });
      const visitor = await context.newPage();
      await visitor.goto(address);
      await expect(visitor.locator("[data-item]")).toHaveCount(3);
      expect(await order(visitor)).toEqual(["First", "Total", "Third"]);
      expect(await height(visitor, "First")).toBe(4 * 40 + 3 * 12);
      expect(await height(visitor, "Third")).toBe(7 * 40 + 6 * 12);
      await expect(visitor.getByRole("group", { name: "Filters" }).getByRole("button")).toHaveText([/^Channel: All/, /^Fund: All/]);
      await context.close();
    });

    await test.step("Back to automatic forgets it", async () => {
      await page.getByRole("button", { name: "Phone layout" }).click();
      await page.getByRole("button", { name: "Back to automatic" }).click();
      expect(await order()).toEqual(["Total", "First", "Second", "Third"]);
      await page.getByRole("button", { name: "Save", exact: true }).click();
      await expect(page.getByRole("status").filter({ hasText: /Saved as version/ })).toHaveText("Saved as version 3");
      expect((await saved()).items.filter((one: any) => one.phone)).toEqual([]);
    });
    expect(problems).toEqual([]);
  } finally {
    await removeFixture(page, gifts, dashboards);
  }
});
