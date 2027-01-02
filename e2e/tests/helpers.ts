// Shared set-up for the smoke tests: a small CSV dataset created through the
// REST API, and removal of everything a test made.
import { expect, request, type APIResponse, type Browser, type Page } from "@playwright/test";
import { fileURLToPath } from "node:url";
import { SET_PASSWORD_LINK, fakeMailURL } from "../playwright.config";

export const CSV = [
  "id,fund,channel,amount,gift_date",
  "1,Library,Online,100,2026-01-15",
  "2,Library,Mail,200,2026-02-15",
  "3,Sport,Online,300,2026-03-15",
  "4,Sport,Event,400,2026-04-15",
].join("\n");

export interface Fixture {
  stamp: string;
  dataset: string;
  datasetId: string;
  connectionId: string;
}

/** Problems the page reported: script errors and Content Security Policy violations. */
/** What WebKit says of a request that was under way when its page was left. Opsis asks
 * nobody but itself, so it cannot be about anybody else's rules. */
const CUT_OFF = / due to access control checks\.$/;

export function watchPage(page: Page): string[] {
  const problems: string[] = [];
  page.on("pageerror", (error) => {
    if (!CUT_OFF.test(error.message)) problems.push(`page error: ${error.message}`);
  });
  page.on("console", (message) => {
    if (message.type() === "error" && /content security policy/i.test(message.text())) {
      problems.push(`csp: ${message.text()}`);
    }
  });
  return problems;
}

/** Whether a tab is drawn at all. Playwright's WebKit for Windows does not draw its first
 * tab or two after about one start in ten, whatever page is in them: scripts run on, but
 * no frame comes for 15 seconds. The tabs after them are fine. */
export const draws = (page: Page): Promise<boolean> =>
  page.evaluate(() =>
    Promise.race([
      new Promise<boolean>((yes) => requestAnimationFrame(() => yes(true))),
      new Promise<boolean>((no) => setTimeout(() => no(false), 2000)),
    ]),
  );

async function csrf(page: Page): Promise<Record<string, string>> {
  let token: string | undefined;
  // The built app sends it with the page. With the dev server the first call to the API does.
  await expect
    .poll(async () => (token = (await page.context().cookies()).find((cookie) => cookie.name === "opsis_csrf")?.value), {
      message: "No opsis_csrf cookie. Open a page of the app first.",
      timeout: 5_000,
    })
    .toBeTruthy();
  return { "X-CSRF-Token": decodeURIComponent(token!) };
}

async function body(response: APIResponse, what: string): Promise<any> {
  if (!response.ok()) throw new Error(`${what} failed: ${response.status()} ${await response.text()}`);
  return response.status() === 204 ? null : response.json();
}

export async function api(page: Page, method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE", path: string, data?: unknown): Promise<any> {
  const headers = method === "GET" ? {} : await csrf(page);
  const response = await page.request.fetch(path, { method, headers, data });
  return body(response, `${method} ${path}`);
}

/** Send a file to the API, as the form field `field`. */
async function sendFile(page: Page, path: string, field: string, name: string, content: Buffer | string): Promise<any> {
  const response = await page.request.post(path, {
    headers: await csrf(page),
    multipart: { [field]: { name, mimeType: "application/octet-stream", buffer: Buffer.from(content) } },
  });
  return body(response, `POST ${path} (${name})`);
}

/** Upload a CSV file. The answer's `file` goes in a file connection's settings. */
export const uploadCsv = (page: Page, name: string, csv: string): Promise<{ file: string }> => sendFile(page, "api/uploads", "file", name, csv);

/** Import a model file. It says which table it is for. */
export const importModel = (page: Page, yaml: string): Promise<any> => sendFile(page, "api/model-files?dryRun=false", "files", "model.yml", yaml);

// ---- imported visuals ---------------------------------------------------------------------

/** The kit for writing visuals, whose own command makes the packages here. */
export const KIT = new URL("../../sdk/visuals/", import.meta.url);
type Files = Iterable<[string, Buffer]>;

/** The files of a visual of the kit, such as "template" or "examples/candlestick". */
export async function kitFiles(folder: string): Promise<Map<string, Buffer>> {
  const kit = (await import(new URL("opsis-viz.mjs", KIT).href)) as { folder: (path: string) => Files };
  return new Map(kit.folder(fileURLToPath(new URL(folder, KIT))));
}

/** A package with these files. An object is written as JSON. */
export async function makePackage(files: Iterable<[string, Buffer | string | object]>): Promise<Buffer> {
  const kit = (await import(new URL("opsis-viz.mjs", KIT).href)) as { zip: (files: Files) => Buffer };
  const made = [...files].map(([name, content]): [string, Buffer] => [
    name,
    Buffer.isBuffer(content) ? content : Buffer.from(typeof content === "string" ? content : JSON.stringify(content)),
  ]);
  return kit.zip(new Map(made));
}

export const uploadPackage = (page: Page, file: Buffer): Promise<any> => sendFile(page, "api/visual-packages/uploads", "file", "v.opsisviz", file);

export async function installPackage(page: Page, file: Buffer): Promise<any> {
  return api(page, "POST", `api/visual-packages/uploads/${(await uploadPackage(page, file)).id}/install`);
}

/** Remove every version of a visual, and uploads of it. The dashboards with it go first. */
export async function removeVisual(page: Page, visual: string): Promise<void> {
  const { installed, uploads } = await api(page, "GET", "api/visual-packages");
  const mine = (made: { visual: string }) => made.visual === visual;
  for (const { version } of installed.filter(mine)) {
    await api(page, "DELETE", `api/visual-packages/installed/${visual}/${version}`).catch(() => undefined);
  }
  for (const { id } of uploads.filter(mine)) await api(page, "DELETE", `api/visual-packages/uploads/${id}`).catch(() => undefined);
}

// ---- datasets and dashboards ------------------------------------------------------------------

/** Queue a refresh of a dataset and wait until it has succeeded. */
export async function refreshDataset(page: Page, datasetId: string): Promise<void> {
  const job = await api(page, "POST", `api/datasets/${datasetId}/refresh`, {});
  await expect
    .poll(async () => (await api(page, "GET", `api/jobs/${job.id}`)).status, { timeout: 60_000 })
    .toBe("succeeded");
}

/** Upload a CSV (the one above unless given), create a connection and a dataset, and wait for the first refresh. */
export async function createDataset(page: Page, csv: string = CSV): Promise<Fixture> {
  const stamp = Date.now().toString(36);
  const uploaded = await uploadCsv(page, `smoke_${stamp}.csv`, csv);
  const connection = await api(page, "POST", "api/connections", {
    name: `Smoke test ${stamp}`,
    connectorId: "file",
    config: { file: uploaded.file },
  });
  const streams = await api(page, "GET", `api/connections/${connection.id}/streams`);
  const dataset = await api(page, "POST", "api/datasets", {
    name: `smoke_${stamp}`,
    connectionId: connection.id,
    stream: streams[0].name,
  });
  await api(page, "POST", `api/datasets/${dataset.id}/refresh`, {});
  await expect
    .poll(async () => (await api(page, "GET", `api/datasets/${dataset.id}`)).lastJob?.status, { timeout: 60_000 })
    .toBe("succeeded");
  return { stamp, dataset: dataset.name, datasetId: dataset.id, connectionId: connection.id };
}

export async function removeFixture(page: Page, fixture: Fixture | undefined, dashboardIds: string[]): Promise<void> {
  for (const id of dashboardIds) await api(page, "DELETE", `api/dashboards/${id}`).catch(() => undefined);
  if (!fixture) return;
  await api(page, "DELETE", `api/datasets/${fixture.datasetId}`).catch(() => undefined);
  await api(page, "DELETE", `api/connections/${fixture.connectionId}`).catch(() => undefined);
}

/** A dashboard as an interactive file, from the API. */
export async function exportDashboard(page: Page, id: string): Promise<Buffer> {
  const response = await page.request.post(`api/dashboards/${id}/export`, { headers: await csrf(page), data: { format: "html", source: "draft" } });
  if (!response.ok()) throw new Error(`The export failed: ${response.status()} ${await response.text()}`);
  return response.body();
}

export const tiles = (page: Page) => page.locator("[data-item]");

/** Add a visual from the toolbar, choose its dataset, and bind the first offered field to each named role. */
export async function addVisual(page: Page, visual: string, dataset: string, roles: string[]): Promise<void> {
  // A tile has a button called Table too.
  await page.getByRole("toolbar", { name: "Add a visual" }).getByRole("button", { name: visual, exact: true }).click();
  await page.getByLabel("Dataset", { exact: true }).selectOption(dataset);
  for (const role of roles) {
    await page.getByLabel(`Add a field to ${role}`, { exact: true }).selectOption({ index: 1 });
  }
}

export function dashboardIdFrom(url: string): string {
  const match = /dashboards\/([0-9a-f-]{36})/.exec(url);
  if (!match) throw new Error(`No dashboard id in ${url}`);
  return match[1]!;
}

/** What the fake model says when it has built a dashboard, naming whose key answered. */
export const BUILT = /Added a KPI card and a bar chart \((no key|key ending .{4})\)\./;

/** Ask the open editor's assistant to build a dashboard from a dataset; returns the reply.
 * A new provider starts a new conversation, so the newest reply is the last one shown. */
export async function askToBuild(page: Page, dataset: string): Promise<string> {
  const log = page.getByRole("log", { name: "Conversation with the assistant" });
  await page.getByLabel("Message to the assistant").fill(`Build a dashboard from ${dataset}`);
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page.getByRole("button", { name: "Stop" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Send", exact: true })).toBeVisible({ timeout: 60_000 });
  await expect(log.getByText(BUILT).last()).toBeVisible();
  return (await log.getByText(BUILT).last().textContent()) ?? "";
}

const NOBODY = { cookies: [], origins: [] };
export const PERSON_PASSWORD = "Smoke-Test-Pass-2026";

interface Email {
  to: string;
  subject: string;
  text: string;
}

/** Server mode: invite someone (the invitation is emailed to the fake mail server),
 * then set their password from the link in a browser of their own, signed in. */
export async function invitePerson(
  page: Page,
  browser: Browser,
  name: string,
  role: "editor" | "viewer" = "editor",
): Promise<{ page: Page; id: string; email: string }> {
  const email = `${name.toLowerCase()}-${Date.now().toString(36)}@smoke.test`;
  const made = await api(page, "POST", "api/users", { email, displayName: `${name} Smoke`, role });
  let link: string | null = made.link;
  if (!link) {
    const mailbox = await request.newContext({ storageState: NOBODY });
    try {
      await expect
        .poll(
          async () => {
            const messages = (await (await mailbox.get(`${fakeMailURL}/messages?to=${encodeURIComponent(email)}`)).json()) as Email[];
            link = SET_PASSWORD_LINK.exec(messages.at(-1)?.text ?? "")?.[0] ?? null;
            return link !== null;
          },
          { timeout: 30_000 },
        )
        .toBe(true);
    } finally {
      await mailbox.dispose();
    }
  }
  const context = await browser.newContext({ storageState: NOBODY }); // on the same screen
  const person = await context.newPage();
  await person.goto(link!);
  await person.getByLabel("New password").fill(PERSON_PASSWORD);
  await person.getByLabel("Repeat the password").fill(PERSON_PASSWORD);
  await person.getByRole("button", { name: "Set password and sign in" }).click();
  await expect(person.getByRole("banner")).toBeVisible();
  return { page: person, id: made.user.id, email };
}
