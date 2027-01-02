// For the tests on a phone and a tablet: fingers, what fits the screen, what is large
// enough to press, and pictures to look at.
import { type Locator, type Page, test as base, expect } from "@playwright/test";
import { draws } from "./helpers";

/** For tests that run in WebKit as well: they get their tabs once it draws one. */
export const test = base.extend({
  browser: [
    async ({ browser, browserName }, use) => {
      for (let tries = 1; browserName === "webkit" && tries <= 5; tries++) {
        const page = await browser.newPage();
        const drawn = await draws(page);
        await page.close();
        if (drawn) break;
      }
      await use(browser);
    },
    { scope: "worker" },
  ],
});
import { RUN } from "../global-setup";

type Point = [x: number, y: number];

/** Fingers that go along a line each, at once. Chromium only: elsewhere a test can tap.
 * They take their time and rest before they lift: after a flick, a browser takes the next
 * tap for the one that stops it. */
export async function fingers(page: Page, ...lines: [from: Point, to: Point][]): Promise<void> {
  const session = await page.context().newCDPSession(page);
  const along = (share: number) => lines.map(([[x, y], [toX, toY]], id) => ({ id, x: x + (toX - x) * share, y: y + (toY - y) * share }));
  await session.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: along(0) });
  for (let step = 1; step <= 10; step++) {
    await session.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: along(step / 10) });
    await page.waitForTimeout(16);
  }
  await page.waitForTimeout(200);
  await session.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  await session.detach();
}

/** A place in an element, as shares of its width and height, where it is on the screen. */
export async function within(target: Locator, x: number, y: number): Promise<Point> {
  await target.scrollIntoViewIfNeeded();
  const box = (await target.boundingBox())!;
  return [box.x + box.width * x, box.y + box.height * y];
}

export async function tapAt(page: Page, target: Locator, x: number, y: number): Promise<void> {
  await page.touchscreen.tap(...(await within(target, x, y)));
}

/** The page is not wider than the screen, so nothing has to be looked for at the side. */
export async function expectToFit(page: Page, what: string): Promise<void> {
  const width = await page.evaluate(() => document.documentElement.scrollWidth);
  expect(width, `${what} is as wide as the screen`).toBeLessThanOrEqual(page.viewportSize()!.width);
}

/** What goes past the side of an element, which then moves sideways, apart from what is
 * meant to: the tables of the app scroll in a box of their own. */
export async function tooWide(scope: Locator): Promise<string[]> {
  return scope.evaluate((root) => {
    const { left, right } = root.getBoundingClientRect();
    return [...root.querySelectorAll<HTMLElement>("*")].flatMap((element) => {
      const box = element.getBoundingClientRect();
      if (box.width === 0 || (box.left >= left - 1 && box.right <= right + 1) || element.closest(".overflow-x-auto table, .sr-only")) return [];
      return [`${element.tagName.toLowerCase()} "${element.textContent!.trim().slice(0, 40)}" from ${Math.round(box.left)} to ${Math.round(box.right)}`];
    });
  });
}

/** What can be pressed and is missed by a finger 19 pixels above or below its middle.
 * Links in the middle of a sentence are as high as it is, and sliders are dragged. */
export async function smallTargets(scope: Locator): Promise<string[]> {
  return scope.evaluate((root) => {
    const pressed = "button:not(:disabled), select, input:not([type=range]), textarea, a[href], summary";
    return [...root.querySelectorAll<HTMLElement>(pressed)].flatMap((element) => {
      const { width, height } = element.getBoundingClientRect();
      if (!element.checkVisibility({ visibilityProperty: true }) || width === 0 || height === 0) return [];
      if (element.matches("p a, li a") && element.parentElement!.textContent !== element.textContent) return [];
      element.scrollIntoView({ block: "center", inline: "center" });
      const box = element.getBoundingClientRect();
      const label = element.closest("label");
      const hits = (off: number) => {
        const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2 + off);
        return hit !== null && (element.contains(hit) || (label !== null && hit.closest("label") === label));
      };
      if (hits(-19) && hits(19)) return [];
      return [`${element.tagName.toLowerCase()} "${element.getAttribute("aria-label") ?? element.textContent!.trim()}" is ${Math.round(box.height)} high`];
    });
  });
}

/** Whether something on the screen is still on its way. */
const busy = (page: Page): Promise<boolean> =>
  page.evaluate(() =>
    [...document.querySelectorAll("p, span")].some((element) => {
      const box = element.getBoundingClientRect();
      return /^(Updating|Loading\.\.\.)$/.test(element.textContent!) && box.height > 0 && box.bottom > 0 && box.top < innerHeight;
    }),
  );

/** A picture of the screen, in e2e/screenshots, for a person to look at: of what has
 * arrived, and when the charts have stopped moving. */
export async function picture(page: Page, name: string): Promise<void> {
  const device = test.info().project.name;
  await expect.poll(() => busy(page)).toBe(false);
  await page.waitForTimeout(400);
  await page.screenshot({ path: `screenshots/${RUN}/${device}-${name}.png`, animations: "disabled" });
}
