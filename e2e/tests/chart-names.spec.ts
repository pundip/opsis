// The names in a chart can be read however wide it is: beside the slices of a donut or in a
// list, and under bars in a line, in two or turned (ADR-043). What a chart writes is read
// from its canvas. This runs on a computer, and on a phone in both browsers.
import { type Locator, type Page, expect } from "@playwright/test";
import { type Fixture, api, createDataset, removeFixture, watchPage } from "./helpers";
import { picture, tapAt, test } from "./touch";

interface Written {
  text: string;
  /** Its left end and its middle, in pixels from the top left of the chart. */
  x: number;
  y: number;
}

/** From now on, each canvas knows what was written on it since it was last cleared. */
async function watchCharts(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const written = new WeakMap<object, Written[]>();
    const { clearRect, fillText } = CanvasRenderingContext2D.prototype;
    CanvasRenderingContext2D.prototype.clearRect = function (...area) {
      written.set(this.canvas, []);
      clearRect.apply(this, area);
    };
    CanvasRenderingContext2D.prototype.fillText = function (text, x, y, ...rest) {
      const { width } = this.measureText(text);
      const left = { right: width, end: width, center: width / 2 }[this.textAlign as string] ?? 0;
      const up = { top: 1, bottom: -1, alphabetic: -0.7 }[this.textBaseline as string] ?? 0;
      const at = this.getTransform().transformPoint({ x: x - left, y: y + (up * parseFloat(/([\d.]+)px/.exec(this.font)![1]!)) / 2 });
      written.get(this.canvas)?.push({ text, x: at.x / devicePixelRatio, y: at.y / devicePixelRatio });
      fillText.call(this, text, x, y, ...rest);
    };
    Object.assign(window, { writtenOn: (canvas: object) => written.get(canvas) ?? [] });
  });
}
const writtenOn = (canvas: Locator): Promise<Written[]> =>
  canvas.evaluate((element) => (window as unknown as { writtenOn: (canvas: object) => Written[] }).writtenOn(element));

const FUNDS = { Scholarships: 41, "Where most needed": 22, "Medical research": 13, "Student hardship": 10, Library: 8, Sport: 6 };
const GIFTS = ["fund,amount", ...Object.entries(FUNDS).map(([fund, amount]) => `${fund},${amount}`)].join("\n");
const LONG = "What each fund was given in the year, with a title that is longer than one line on a phone";

test("every name in a chart can be read, and a row in the list of a donut works like its slice", async ({ page, isMobile }) => {
  const problems = watchPage(page);
  const dashboards: string[] = [];
  let gifts: Fixture | undefined;
  await watchCharts(page);
  await page.goto("dashboards");
  try {
    gifts = await createDataset(page, GIFTS);
    const { dataset } = gifts;
    const bindings = { category: [`${dataset}.fund`], value: [`${dataset}.total_amount`] };
    const spec = {
      specVersion: 2,
      title: `Names ${gifts.stamp}`,
      layout: { columns: 12, rowHeight: 40 },
      pages: [{ id: "one", title: "One" }],
      items: [
        { id: "donut", title: "Shares", page: "one", visual: "pie", position: { x: 0, y: 0, w: 5, h: 7 }, dataset, bindings },
        { id: "bars", title: LONG, page: "one", visual: "bar", position: { x: 5, y: 0, w: 7, h: 7 }, dataset, bindings },
      ],
      interactions: { crossFilter: true },
    };
    const made = await api(page, "POST", "api/dashboards", { title: spec.title, spec });
    dashboards.push(made.id);
    // As an admin sees it when a dataset has rules on who sees what.
    await page.route(/\/api\/dashboards\/[^/]+\/data$/, async (route) => {
      const response = await route.fetch();
      await route.fulfill({ response, json: { ...(await response.json()), rlsBypassed: true } });
    });
    await page.goto(`dashboards/${made.id}`);
    const donut = page.locator('[data-item="donut"]').locator("canvas");
    const bars = page.locator('[data-item="bars"]').locator("canvas");
    const screen = page.viewportSize()!;

    /** All names, and the shares, whole: as they are written one after the other. */
    const all = async (canvas: Locator, shares: boolean, when: string) => {
      await canvas.scrollIntoViewIfNeeded();
      for (const [fund, amount] of Object.entries(FUNDS)) {
        const text = shares ? `${fund} ${amount}%` : fund;
        await expect.poll(async () => (await writtenOn(canvas)).map((one) => one.text).join(" "), `${text}, ${when}`).toContain(text);
      }
    };
    /** Whether the names are one below the other, and not around the donut. */
    const inList = async () => {
      const names = (await writtenOn(donut)).filter(({ text }) => text in FUNDS);
      return new Set(names.map(({ x }) => Math.round(x))).size === 1;
    };

    await test.step("at any width, also when it changes", async () => {
      // A computer's window in three widths, and a phone upright, on its side and back.
      const sizes = isMobile
        ? [screen, { width: screen.height, height: screen.width }, screen]
        : [screen, { width: 2000, height: 950 }, { width: 1100, height: 950 }, screen];
      for (const size of sizes) {
        await page.setViewportSize(size);
        const when = `in ${size.width} x ${size.height}`;
        const wide = size.width === (isMobile ? screen.height : 2000);
        await expect.poll(inList, `a list ${when}`).toBe(!wide);
        await all(donut, true, when);
        await all(bars, false, when);
        if (isMobile) await donut.scrollIntoViewIfNeeded();
        await picture(page, `names-${size.width}`);
      }
    });

    await test.step("a row shows what its slice is, and selects it", async () => {
      await donut.scrollIntoViewIfNeeded();
      const row = (await writtenOn(donut)).find(({ text }) => text === "Medical research")!;
      const box = (await donut.boundingBox())!;
      const tip = page.locator('[data-item="donut"] .opsis-tip');
      const chosen = page.getByRole("button", { name: /^Fund: Medical research/ });
      if (isMobile) {
        const tap = () => tapAt(page, donut, (row.x + 20) / box.width, row.y / box.height);
        await tap();
        await expect(tip).toContainText("Medical research");
        await expect(tip).toContainText("13");
        await expect(chosen).toHaveCount(0);
        await tap();
      } else {
        const position = { x: row.x + 20, y: row.y };
        await donut.hover({ position });
        await expect(tip).toContainText("Medical research");
        await expect(tip).toContainText("13");
        await donut.click({ position });
      }
      await expect(chosen).toBeVisible();
      await expect.poll(async () => (await writtenOn(bars)).map((one) => one.text).join(" ")).not.toContain("Scholarships");
      await all(donut, true, "after its selection");
    });

    if (isMobile)
      await test.step("a selection that moves the page does not press what comes under the finger", async () => {
        const reset = page.getByRole("button", { name: "Reset filters" });
        await reset.tap();
        // Without a filter there is no row of them, and the first selection brings it.
        await expect(reset).toHaveCount(0);
        const before = (await bars.boundingBox())!.y;
        for (const _ of ["it shows", "it selects"]) await tapAt(page, bars, 0.5, 0.12);
        await expect(reset).toBeVisible();
        await page.waitForTimeout(600);
        await expect(page.getByRole("dialog")).toHaveCount(0);
        expect((await bars.boundingBox())!.y).toBeGreaterThan(before + 20);
      });

    if (isMobile)
      await test.step("a title on a phone has room above it, and its badge in line", async () => {
        for (const [id, title] of [["donut", "Shares"], ["bars", LONG]] as const) {
          const tile = page.locator(`[data-item="${id}"]`);
          await tile.scrollIntoViewIfNeeded();
          const [outer, text, badge] = await Promise.all([tile, tile.getByText(title, { exact: true }), tile.getByText("RLS bypassed")].map(async (part) => (await part.boundingBox())!));
          expect(text!.y - outer!.y, title).toBeGreaterThanOrEqual(10);
          expect(Math.abs(text!.y + text!.height / 2 - (badge!.y + badge!.height / 2)), title).toBeLessThanOrEqual(1);
        }
      });
    expect(problems).toEqual([]);
  } finally {
    await removeFixture(page, gifts, dashboards);
  }
});
