// L1 (v3): a Python script as a source, from an empty page to a dataset. It pulls pages from
// an API with a key (e2e/fake-api.mjs), is tried out, saved, run twice and scheduled; each row
// is loaded once, and the key is nowhere to be read. And what a script cannot reach, in the
// stack as it is installed.
import { type Page, expect, test } from "@playwright/test";
import { api, watchPage } from "./helpers";

const KEY = "smoke-key-Zw9/x+47";
const CODE = `import opsis
import requests

since, page = opsis.state.get("since", 0), 1
while True:
    answer = requests.get(
        "http://fake-api:9800/orders",
        params={"since": since, "page": page},
        headers={"Authorization": "Bearer " + opsis.secret("API_KEY")},
        timeout=30,
    )
    answer.raise_for_status()
    rows = answer.json()
    if not rows:
        break
    opsis.save("orders", rows)
    opsis.state["since"] = max(opsis.state.get("since", 0), *[row["changed"] for row in rows])
    page += 1
print("pages:", page - 1, "key:", opsis.secret("API_KEY"))
`;

/** Replace all the code in the editor, as pasting does. */
async function pasteCode(page: Page, text: string): Promise<void> {
  const editor = page.getByTestId("python-editor").locator(".monaco-editor");
  await expect(editor).toBeVisible({ timeout: 30_000 });
  await editor.click();
  await page.keyboard.press("ControlOrMeta+A");
  await page.evaluate((value) => {
    const data = new DataTransfer();
    data.setData("text/plain", value);
    document.activeElement?.dispatchEvent(new ClipboardEvent("paste", { clipboardData: data, bubbles: true, cancelable: true }));
  }, text);
}

/** Runs the saved script with the button, and waits for the newest run to end. */
async function runNow(page: Page, runs: number): Promise<void> {
  await page.getByRole("button", { name: "Run now" }).click();
  const table = page.getByRole("table").filter({ hasText: "Version" });
  await expect(table.getByText("Succeeded")).toHaveCount(runs, { timeout: 60_000 });
}

test("L1: a script pulls an API's pages, is tested, saved, run twice and scheduled", async ({ page }) => {
  test.setTimeout(240_000);
  const problems = watchPage(page);
  const name = `Orders ${Date.now().toString(36)}`;
  const dataset = `orders_${Date.now().toString(36)}`;
  let id = "";
  let datasetId = "";
  try {
    await page.goto("scripts");
    await page.getByRole("button", { name: "New script" }).click();

    await test.step("the page starts from an example, and a test shows the rows and loads nothing", async () => {
      await expect(page.getByTestId("python-editor")).toContainText("opsis.save", { timeout: 30_000 });
      await pasteCode(page, CODE);
      await page.getByLabel("Name of the key").fill("API_KEY");
      await page.getByLabel("Value of the key").fill(KEY);
      await page.getByRole("button", { name: "Add key" }).click();
      await expect(page.getByText("Not saved yet")).toBeVisible();
      await page.getByRole("button", { name: "Test", exact: true }).click();
      await expect(page.getByRole("status").filter({ hasText: "Done in" })).toBeVisible({ timeout: 60_000 });
      await expect(page.getByRole("log", { name: "Output of the test" })).toHaveText("pages: 3 key: •••");
      const grid = page.getByRole("grid", { name: "Rows of orders" });
      await expect(grid).toHaveAttribute("aria-rowcount", "6");
      await expect(grid).toContainText("2026-01-05");
      await expect(page.getByText('A run would remember {"since":5}')).toBeVisible();
    });

    await test.step("it is saved, and its table becomes a dataset with a key", async () => {
      await page.getByLabel("Name *").fill(name);
      await page.getByRole("button", { name: "Save", exact: true }).click();
      await expect(page).toHaveURL(/\/scripts\/[0-9a-f-]{36}$/);
      id = page.url().split("/").pop()!;
      await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
      // The test is still there, so its columns can be chosen from.
      await page.getByRole("button", { name: "Make a dataset" }).click();
      const form = page.getByRole("form", { name: "Dataset for orders" });
      await form.getByLabel("Dataset name").fill(dataset);
      await form.getByLabel("What a run does").selectOption("merge");
      await expect(form.getByRole("button", { name: "Create dataset" })).toBeDisabled();
      await form.getByRole("checkbox", { name: "id", exact: true }).check();
      await form.getByRole("button", { name: "Create dataset" }).click();
      await expect(page.getByText("Empty until the script runs.")).toBeVisible();
      datasetId = (await api(page, "GET", `api/scripts/${id}`)).datasets[0].id;
    });

    await test.step("two runs load each row once", async () => {
      await runNow(page, 1);
      await expect(page.getByText(`into ${dataset}: 5 saved, 5 rows now`)).toBeVisible();
      await expect(page.getByRole("log", { name: "Output of the run" })).toHaveText("pages: 3 key: •••");
      await runNow(page, 2);
      await expect(page.getByText(`into ${dataset}: 2 saved, 6 rows now`)).toBeVisible();
      const rows = (await api(page, "GET", `api/datasets/${datasetId}/preview?limit=100`)).rows as unknown[][];
      const byId = new Map(rows.map((row) => [row[0], row]));
      expect([...byId.keys()].sort()).toEqual([1, 2, 3, 4, 5, 6]);
      expect(byId.get(1)!.slice(0, 3)).toEqual([1, 7, 99.5]);
      await expect(page.getByLabel("What the script remembers")).toContainText('"since": 7');
      // The table has each row once, and its raw data has what every run brought.
      if ((await api(page, "GET", "api/config")).features.sqlLab) {
        const sql = `SELECT id, total FROM raw.${dataset} WHERE id = 1 ORDER BY total`;
        expect((await api(page, "POST", "api/sql-lab/run", { sql })).rows).toEqual([[1, 10], [1, 99.5]]);
      }
      for (const path of [`api/scripts/${id}`, `api/scripts/${id}/runs`, "api/jobs", "api/audit?limit=50"]) {
        expect(JSON.stringify(await api(page, "GET", path)), path).not.toContain(KEY);
      }
    });

    await test.step("an error is marked where it is, and unsaved code is not lost by accident", async () => {
      await pasteCode(page, 'import opsis\n\nopsis.secret("NOPE")\n');
      await page.getByRole("button", { name: "Test", exact: true }).click();
      await expect(page.getByRole("alert").filter({ hasText: "Line 3: KeyError" })).toBeVisible({ timeout: 60_000 });
      await expect(page.locator(".squiggly-error")).toBeVisible();
      await expect(page.getByRole("button", { name: "Run now" })).toBeDisabled(); // it would run the saved code
      await page.getByRole("button", { name: "Save", exact: true }).click();
      await expect(page.getByText("Version 2.")).toBeVisible();
      await page.getByRole("button", { name: "Use version 1 again" }).click();
      await expect(page.getByText("Version 3.")).toBeVisible();
      await expect(page.getByTestId("python-editor")).toContainText("fake-api");
      await page.getByLabel("Packages").fill("paramiko");
      await page.getByRole("link", { name: "Scripts" }).last().click();
      await page.getByRole("button", { name: "Stay" }).click();
      await page.getByRole("button", { name: "Save", exact: true }).click();
      await expect(page.getByRole("alert").filter({ hasText: "with its exact version" }).first()).toBeVisible();
      await page.getByLabel("Packages").fill("");
    });

    await test.step("it runs on a schedule, and the other pages know it", async () => {
      await page.getByLabel("When").selectOption("custom");
      await page.getByLabel("Cron expression").fill("*/15 * * * *");
      await page.getByRole("button", { name: "Save schedule" }).click();
      await expect(page.getByText(/Next run .* \(/)).toBeVisible();
      await page.goto("schedules");
      await expect(page.getByRole("row").filter({ hasText: name })).toContainText("*/15 * * * *");
      await page.getByRole("link", { name }).click();
      await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
      await page.goto("jobs");
      await expect(page.getByRole("row").filter({ hasText: `Run of ${name}` }).first()).toContainText(`${dataset} 6`);
      await page.goto(`datasets/${datasetId}`);
      await expect(page.getByText(`The script ${name} fills this dataset.`)).toBeVisible();
      await expect(page.getByRole("heading", { name: "Refresh schedule" })).toHaveCount(0);
      await expect(page.getByText(`raw.${dataset}`)).toBeVisible();
      // Another way of loading needs every row again, so the script from its beginning.
      await page.getByRole("button", { name: "Edit", exact: true }).click();
      const form = page.getByRole("form", { name: "Edit the dataset" });
      await expect(form.getByRole("group", { name: "Key" }).getByRole("checkbox", { name: "id", exact: true })).toBeChecked();
      await form.getByLabel("What a run does").selectOption("append");
      await form.getByRole("button", { name: "See what changes" }).click();
      await expect(form.getByRole("status")).toContainText("The script runs from the beginning");
      await form.getByRole("button", { name: "Cancel" }).click();
      // A refresh of the dataset runs the script: nothing changed, so it stays as it was.
      await page.getByRole("button", { name: "Refresh now" }).click();
      await expect.poll(async () => (await api(page, "GET", `api/scripts/${id}/runs`))[0].tables[0]?.note, { timeout: 60_000 }).toBe("missing");
      await page.goto("scripts");
      await expect(page.getByRole("row").filter({ hasText: name })).toContainText("Succeeded");
    });
    expect(problems).toEqual([]);
  } finally {
    if (datasetId) await api(page, "DELETE", `api/datasets/${datasetId}`);
    if (id) await api(page, "DELETE", `api/scripts/${id}`);
  }
});

test("L1: a script cannot reach Opsis, its database, this computer or the keys of others", async ({ page }) => {
  await page.goto("scripts");
  const port = new URL(page.url()).port;
  const code = `import os, socket, struct
def open_(host, port):
    try:
        socket.create_connection((host, port), timeout=1).close()
        return "OPEN"
    except OSError:
        return "closed"
gateway = next(
    (socket.inet_ntoa(struct.pack("<L", int(line.split()[2], 16))) for line in open("/proc/net/route").readlines()[1:]
     if line.split()[1] == "00000000"), "172.17.0.1")
own = socket.gethostbyname(socket.gethostname()).split(".")
hosts = ["postgres", "api", "worker", "host.docker.internal", "gateway.docker.internal", gateway]
hosts += [f"172.{n}.0.{last}" for n in (17, 18, 19, 20, int(own[1])) for last in (1, 2, 3, 4)]
found = [(h, p) for h in hosts for p in (5432, 8080, ${port}) if h != ".".join(own) and open_(h, p) == "OPEN"]
print("open:", found)
print("api:", open_("fake-api", 9800), "user:", os.getuid() > 0)
for path in ("/run/scripts/run.sock", "/work", "/data", "/proc/1/environ"):
    try:
        socket.socket(socket.AF_UNIX).connect(path) if path.endswith("sock") else os.listdir(path) if path != "/proc/1/environ" else open(path).read()
        print("GOT", path)
    except OSError:
        pass
print("environment:", [name for name in os.environ if "KEY" in name or "PASS" in name or "POSTGRES" in name])
`;
  const { id } = await api(page, "POST", "api/scripts/tests", { code });
  let found: any;
  await expect.poll(async () => (found = await api(page, "GET", `api/scripts/tests/${id}?wait=5`)).status, { timeout: 120_000 }).toBe("done");
  expect(found.log).toBe("open: []\napi: OPEN user: True\nenvironment: []\n");
});
