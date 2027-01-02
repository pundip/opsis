// Makes a PDF or a PNG of a dashboard (ADR-044). The api hands it an exported page over a
// Unix socket, in a small volume that only the two share, and gets the file back.
//
//   POST /render?format=pdf|png&width=<pixels>&seconds=<at most>   the page is the body
//   GET  /healthz
//
// A page can have the code of imported visuals in it, so the browser is not trusted:
//   - The container has no network, no secrets, a read-only disk and next to no rights
//     (compose.yml).
//   - The browser runs as another user than this service. It cannot touch the service, nor
//     ask it for anything.
//   - Each page gets a browser of its own. When it is done, everything that user still runs
//     or keeps is removed, so nothing of one person's dashboard is there for the next.
//   - Chromium's own sandbox needs rights that containers do not have, so it is off. The
//     container is the sandbox.
//
// It talks to Chromium directly, in its own protocol, and needs no packages.
import { spawn, spawnSync } from "node:child_process";
import { chmodSync, createWriteStream, readFileSync, readdirSync, rmSync } from "node:fs";
import { createServer, get } from "node:http";
import { pipeline } from "node:stream/promises";
import { setTimeout as sleep } from "node:timers/promises";

const SOCKET = "/run/renderer/render.sock";
const PAGE = "/page/page.html";
const CHROMIUM = "/usr/bin/chromium-headless-shell";
const BROWSER_USER = { uid: 10002, gid: 10002 };
/** Of the page that is sent, and of the file that comes of it. */
const MAX_BYTES = 200_000_000;
/** Of one thing the browser says. A picture is said in one go, as text, which is a third longer. */
const MAX_SAID = 300_000_000;
/** How many may wait while one is made. */
const MAX_WAITING = 3;
const HEIGHTS = { 390: 844 }; // a phone's; anything wider is a computer's
/** Two pixels for each one of the page, as on most screens now. */
const SHARPNESS = 2;
/** Chromium draws no larger picture, in pixels. A longer page gets a less sharp one. */
const LONGEST = 16_384;

class Refused extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

/** One browser, and what is said to it: JSON with a zero byte after it, over two pipes. */
class Browser {
  #waiting = new Map();
  #last = 0;
  #fail;

  constructor() {
    const flags = [
      "--remote-debugging-pipe", "--no-sandbox", "--user-data-dir=/tmp/browser",
      "--disable-gpu", "--force-color-profile=srgb", "--hide-scrollbars", "--mute-audio",
      "--disable-background-networking", "--disable-component-update", "--disable-sync",
      "--no-first-run", "--no-default-browser-check", "--disable-extensions",
      "--font-render-hinting=none",
    ]; // prettier-ignore
    this.process = spawn(CHROMIUM, flags, {
      ...BROWSER_USER,
      env: { HOME: "/tmp", PATH: "/usr/bin:/bin", LANG: "C.UTF-8", TZ: "UTC" },
      cwd: "/tmp",
      stdio: ["ignore", "ignore", "ignore", "pipe", "pipe"],
    });
    /** Fails when the browser ends by itself, or a page in it does. */
    this.ended = new Promise((_, fail) => {
      this.process.once("error", fail);
      this.process.once("exit", (code, signal) => fail(new Error(`The browser stopped (${signal ?? code}).`)));
      this.#fail = (reason) => fail(new Error(reason));
    });
    this.ended.catch(() => undefined);
    const [, , , asked, said] = this.process.stdio;
    for (const pipe of [asked, said]) pipe.on("error", () => undefined); // it says so itself, above
    let rest = [];
    let size = 0;
    said.on("data", (chunk) => {
      // A page that got the better of the browser can say anything here. That ends its own
      // turn, and not this service.
      try {
        for (let end; (end = chunk.indexOf(0)) !== -1; chunk = chunk.subarray(end + 1)) {
          this.#said(JSON.parse(Buffer.concat([...rest, chunk.subarray(0, end)]).toString()));
          rest = [];
          size = 0;
        }
        rest.push(chunk);
        if ((size += chunk.length) > MAX_SAID) throw new Error("There is no end to it.");
      } catch {
        said.destroy();
        this.#fail("The browser no longer made sense.");
      }
    });
  }

  #said({ id, method, result, error }) {
    if (method === "Inspector.targetCrashed") this.#fail("The page stopped, perhaps because it needs too much memory.");
    const waiting = this.#waiting.get(id);
    this.#waiting.delete(id);
    if (error) waiting?.fail(new Error(error.message));
    else waiting?.done(result);
  }

  ask(method, params = {}, sessionId = undefined) {
    const id = ++this.#last;
    return new Promise((done, fail) => {
      this.#waiting.set(id, { done, fail });
      this.process.stdio[3].write(`${JSON.stringify({ id, method, params, sessionId })}\0`);
    });
  }

  /** A new page, and the way to ask it for something. */
  async page(width, height) {
    const { targetId } = await this.ask("Target.createTarget", { url: "about:blank" });
    const { sessionId } = await this.ask("Target.attachToTarget", { targetId, flatten: true });
    const page = (method, params) => this.ask(method, params, sessionId);
    await page("Inspector.enable"); // says when the page crashes
    await page("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: SHARPNESS, mobile: false });
    await page("Emulation.setLocaleOverride", { locale: "en-AU" }); // as everywhere in Opsis
    await page("Emulation.setEmulatedMedia", {
      media: "print",
      features: [
        { name: "prefers-color-scheme", value: "light" },
        { name: "prefers-reduced-motion", value: "reduce" },
      ],
    });
    return page;
  }
}

/** The page says on its <html> when all of it is drawn, or that it cannot be. */
async function drawn(page) {
  const expression = "document.URL.startsWith('file:') ? Object.keys(document.documentElement?.dataset ?? {}).join() : ''";
  for (;;) {
    const { result } = await page("Runtime.evaluate", { expression });
    const said = String(result.value).split(",");
    if (said.includes("ready")) return;
    if (said.includes("failed")) throw new Refused(500, "The dashboard could not be drawn.");
    await sleep(50);
  }
}

async function pdf(page) {
  const { stream } = await page("Page.printToPDF", {
    preferCSSPageSize: true,
    printBackground: true,
    transferMode: "ReturnAsStream",
  });
  const parts = [];
  for (let size = 0; ; ) {
    const { data, base64Encoded, eof } = await page("IO.read", { handle: stream, size: 1_000_000 });
    const part = Buffer.from(data, base64Encoded ? "base64" : "utf8");
    parts.push(part);
    if ((size += part.length) > MAX_BYTES) throw new Refused(500, "The file would be too large.");
    if (eof) return Buffer.concat(parts);
  }
}

async function png(page) {
  const { cssContentSize } = await page("Page.getLayoutMetrics");
  // That is as high as the window at least, and a page can be lower.
  const { result } = await page("Runtime.evaluate", { expression: "document.body.getBoundingClientRect().bottom" });
  const width = Math.ceil(cssContentSize.width);
  const height = Math.ceil(Math.min(cssContentSize.height, Number(result.value) || Infinity));
  const scale = Math.min(1, LONGEST / (Math.max(width, height) * SHARPNESS));
  const clip = { x: 0, y: 0, width, height, scale };
  const { data } = await page("Page.captureScreenshot", { format: "png", captureBeyondViewport: true, clip });
  return Buffer.from(data, "base64");
}

const MAKERS = { pdf: [pdf, "application/pdf"], png: [png, "image/png"] };

/** Whether anything still runs as the browser's user. */
const running = () =>
  readdirSync("/proc").some((name) => {
    try {
      const status = readFileSync(`/proc/${name}/status`, "utf8");
      return Number(/^Uid:\s+(\d+)/m.exec(status)[1]) === BROWSER_USER.uid && !/^State:\s+[ZX]/m.test(status);
    } catch {
      return false; // no process, or one that has just ended
    }
  });

/** End all that runs as the browser's user, and remove all that it has left. */
async function clear() {
  const asBrowser = (script) => spawnSync("/bin/sh", ["-c", script], { ...BROWSER_USER, stdio: "ignore", timeout: 10_000 });
  asBrowser("kill -9 -1");
  // What is killed can still be in the middle of writing something, so first it has to be gone.
  for (let tries = 0; running(); tries += 1) {
    if (tries === 2000) {
      console.error("The browser cannot be ended, so the service starts again."); // with nothing left
      process.exit(1);
    }
    await sleep(5);
  }
  asBrowser("ipcrm --all=shm --all=msg --all=sem; find /tmp /dev/shm /dev/mqueue -mindepth 1 -delete");
  rmSync(PAGE, { force: true });
}

async function make(format, width) {
  const browser = new Browser();
  const made = async () => {
    const page = await browser.page(width, HEIGHTS[width] ?? 900);
    const { errorText } = await page("Page.navigate", { url: `file://${PAGE}` });
    if (errorText) throw new Error(errorText);
    await drawn(page);
    return MAKERS[format][0](page);
  };
  return Promise.race([made(), browser.ended]);
}

// ---- one after the other ---------------------------------------------------------------------

let waiting = 0;
let turn = Promise.resolve();

/** Do it when all that came before is done, and not at all when `over` comes first. */
async function inTurn(over, work) {
  if (waiting > MAX_WAITING) throw new Refused(503, "Other files are being made.");
  waiting += 1;
  const before = turn;
  let done;
  turn = new Promise((resolve) => (done = resolve));
  try {
    await before;
    if (over.aborted) throw new Refused(503, "Other files were being made all the time.");
    const stopped = new Promise((_, fail) => over.addEventListener("abort", () => fail(new Refused(504, "It took too long.")), { once: true }));
    return await Promise.race([work(), stopped]);
  } finally {
    await clear();
    waiting -= 1;
    done();
  }
}

async function render(request, response, asked) {
  const format = asked.get("format");
  const width = Number(asked.get("width"));
  const seconds = Number(asked.get("seconds"));
  if (!(format in MAKERS) || !(width >= 200 && width <= 4000) || !(seconds > 0 && seconds <= 600)) {
    throw new Refused(400, "Ask for a format (pdf or png), a width and a number of seconds.");
  }
  const gone = new AbortController();
  response.once("close", () => gone.abort());
  const over = AbortSignal.any([AbortSignal.timeout(seconds * 1000), gone.signal]);
  const started = Date.now();
  const file = await inTurn(over, async () => {
    let bytes = 0;
    await pipeline(
      request,
      async function* counted(parts) {
        for await (const part of parts) {
          if ((bytes += part.length) > MAX_BYTES) throw new Refused(413, "The page is too large.");
          yield part;
        }
      },
      createWriteStream(PAGE, { mode: 0o644 }),
      { signal: over }, // or a page that comes too late would be opened in the turn of the next
    );
    return make(format, width);
  });
  console.log(`${format} ${width} wide: ${file.length} bytes in ${Date.now() - started} ms`);
  response.writeHead(200, { "Content-Type": MAKERS[format][1], "Content-Length": file.length }).end(file);
}

const server = createServer((request, response) => {
  const { pathname, searchParams } = new URL(request.url, "http://renderer");
  const answer = (status, body) => {
    request.resume(); // who still sends the page reads the answer after it
    if (!response.destroyed) response.writeHead(status, { "Content-Type": "application/json" }).end(JSON.stringify(body));
  };
  if (request.method === "GET" && pathname === "/healthz") return answer(200, { status: "ok" });
  if (request.method !== "POST" || pathname !== "/render") return answer(404, { message: "There is no such thing here." });
  render(request, response, searchParams).catch((error) => {
    console.error(`${searchParams.get("format")}: ${error.message}`);
    answer(error.status ?? 500, { message: error.message });
  });
});

if (process.argv[2] === "healthcheck") {
  get({ socketPath: SOCKET, path: "/healthz", timeout: 3000 }, (answer) => process.exit(answer.statusCode === 200 ? 0 : 1)).on("error", () => process.exit(1));
} else {
  const stop = () => process.exit(0);
  process.on("SIGTERM", stop).on("SIGINT", stop);
  // Better to say now that Chromium does not start here than at the first export.
  const browser = new Browser();
  const { product } = await Promise.race([browser.ask("Browser.getVersion"), browser.ended, sleep(30_000, { product: null })]);
  await clear();
  if (!product) throw new Error("Chromium does not answer.");
  rmSync(SOCKET, { force: true }); // of a container that was stopped
  server.listen(SOCKET, () => {
    chmodSync(SOCKET, 0o660); // for the api's group, which this process is in, and for no other
    console.log(`${product} is ready.`);
  });
}
