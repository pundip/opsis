// The renderer as it runs, in its own container, with the rights and limits of compose.yml:
//   docker compose exec renderer node --test server.test.mjs
// `npm run smoke` does that in each of its test stacks.
import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { existsSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { request } from "node:http";
import { networkInterfaces } from "node:os";
import { test } from "node:test";
import { setTimeout as sleep } from "node:timers/promises";
import { inflateSync } from "node:zlib";

const SOCKET = "/run/renderer/render.sock";
const BROWSER_USER = { uid: 10002, gid: 10002 };
const READY = "<script>document.documentElement.dataset.ready = ''</script>";
const page = (body, style = "") => `<!doctype html><title>A page</title><style>body { margin: 0 } ${style}</style>${body}`;

/** What comes back for a page. `late` is the end of the page, which comes a second too late. */
function render(content, { format = "pdf", width = 1280, seconds = 30, signal, socket = SOCKET, late } = {}) {
  return new Promise((done, fail) => {
    const path = `/render?format=${format}&width=${width}&seconds=${seconds}`;
    const asked = request({ socketPath: socket, method: "POST", path, signal }, async (answer) => {
      const parts = [];
      for await (const part of answer) parts.push(part);
      const body = Buffer.concat(parts);
      const message = answer.statusCode === 200 ? undefined : JSON.parse(body.toString()).message;
      done({ status: answer.statusCode, body, message });
    }).on("error", fail);
    if (late === undefined) asked.end(content);
    else asked.write(content, () => setTimeout(() => asked.end(late), (seconds + 1) * 1000));
  });
}

async function file(content, asked) {
  const { status, body, message } = await render(content, asked);
  assert.equal(status, 200, message);
  return body;
}

/** Run as the browser's user, as code in a page would if it got the better of the browser. */
const asBrowser = (code) => spawnSync(process.execPath, ["-e", code], { ...BROWSER_USER, cwd: "/tmp", encoding: "utf8", timeout: 20_000 });

/** The processes of the browser's user, or those of them that do this. */
const running = (what = "") =>
  readdirSync("/proc")
    .filter((name) => /^\d+$/.test(name))
    .filter((id) => {
      try {
        const status = readFileSync(`/proc/${id}/status`, "utf8");
        return /^Uid:\s+10002\b/m.test(status) && !/^State:\s+[ZX]/m.test(status) && readFileSync(`/proc/${id}/cmdline`, "latin1").includes(what);
      } catch {
        return false; // it has just ended
      }
    });

/** Wait until it is so. */
async function until(so) {
  for (let tries = 0; !so(); tries += 1) {
    assert.ok(tries < 500, `Waited in vain: ${so}`);
    await sleep(20);
  }
}

/** The colour of a pixel of a PNG, of 8 bits in 3 or 4 channels. */
function pixel(png, x, y) {
  const channels = { 2: 3, 6: 4 }[png[25]];
  const parts = [];
  for (let at = 8; at < png.length; at += png.readUInt32BE(at) + 12) {
    if (png.toString("latin1", at + 4, at + 8) === "IDAT") parts.push(png.subarray(at + 8, at + 8 + png.readUInt32BE(at)));
  }
  const data = inflateSync(Buffer.concat(parts));
  const length = png.readUInt32BE(16) * channels;
  let above = new Uint8Array(length);
  for (let line = 0; ; line += 1) {
    const start = line * (length + 1);
    const row = new Uint8Array(length);
    for (let i = 0; i < length; i += 1) {
      const [left, up, corner] = [i < channels ? 0 : row[i - channels], above[i], i < channels ? 0 : above[i - channels]];
      const near = [left, up, corner].map((value) => Math.abs(left + up - corner - value));
      const paeth = near[0] <= near[1] && near[0] <= near[2] ? left : near[1] <= near[2] ? up : corner;
      row[i] = data[start + 1 + i] + [0, left, up, (left + up) >> 1, paeth][data[start]];
    }
    if (line === y) return [...row.subarray(x * channels, x * channels + 3)];
    above = row;
  }
}

test("a PDF has one page for each section, as large as that is", async () => {
  const style = `@page one { size: 1280px 700px; margin: 0 } @page two { size: 1280px 2345px; margin: 0 }
    section { break-after: page; box-sizing: border-box } section:last-child { break-after: auto }
    #one { page: one; height: 700px } #two { page: two; height: 2345px }`;
  const body = await file(page(`<section id="one">One</section><section id="two">Two</section>${READY}`, style));
  assert.equal(body.toString("latin1", 0, 5), "%PDF-");
  const boxes = [...body.toString("latin1").matchAll(/\/MediaBox\s*\[([^\]]+)\]/g)].map((box) => box[1].trim().split(/\s+/).map((point) => Math.round(Number(point) / 0.75)));
  assert.deepEqual(boxes, [[0, 0, 1280, 700], [0, 0, 1280, 2345]]);
});

test("a picture has two pixels for each of the page, all the way down", async () => {
  const tall = (height) => page(`<div style="height:${height - 50}px;background:#00f"></div><div style="height:50px;background:#f00"></div>${READY}`);
  const size = (png) => [png.readUInt32BE(16), png.readUInt32BE(20)];
  const picture = await file(tall(1000), { format: "png" });
  assert.deepEqual(size(picture), [2560, 2000]);
  assert.deepEqual(size(await file(tall(300), { format: "png" })), [2560, 600]); // no empty rest of a window
  const phone = await file(tall(3000), { format: "png", width: 390 });
  assert.deepEqual(size(phone), [780, 6000]);
  // Longer than Chromium can draw: whole all the same, with fewer pixels.
  const longest = await file(tall(20_000), { format: "png", width: 390 });
  const [width, height] = size(longest);
  assert.ok(height <= 16_384 && height > 16_000 && width > 300, `${width} x ${height}`);
  assert.deepEqual(pixel(longest, 10, height - 5), [255, 0, 0]);
  assert.deepEqual(pixel(longest, 10, height - 60), [0, 0, 255]);
});

test("there are letters for every language, and emoji", async () => {
  const samples = ["A", "é", "Ж", "Ω", "中", "あ", "한", "ع", "א", "ไ", "अ", "த", "😀"];
  // A letter with no font looks like one that does not exist.
  const script = `
    const canvas = document.createElement("canvas");
    const context = canvas.getContext("2d", { willReadFrequently: true });
    const look = (text) => {
      canvas.width = canvas.height = 60;
      context.font = "30px ui-sans-serif, system-ui, sans-serif";
      context.fillText(text, 10, 40);
      return context.getImageData(0, 0, 60, 60).data.join();
    };
    const missing = new Set([look("\\u{10FFFD}"), look("\\u{0378}"), look(" ")]);
    document.documentElement.dataset[${JSON.stringify(samples)}.some((text) => missing.has(look(text))) ? "failed" : "ready"] = "";`;
  await file(page(`<script>${script}</script>`));
});

test("a page that fails, never ends or takes the browser down is given up, and the next is made", async () => {
  const [failed, endless, silent] = await Promise.all([
    render(page("<script>document.documentElement.dataset.failed = ''</script>")),
    render(page("<script>for (;;);</script>"), { seconds: 3 }),
    render(page("Nothing"), { seconds: 6 }),
  ]);
  assert.deepEqual([failed.status, failed.message], [500, "The dashboard could not be drawn."]);
  assert.deepEqual([endless.status, silent.status], [504, 504]);
  const stopped = render(page("Nothing"));
  await until(() => running("--type=renderer").length > 0);
  asBrowser("process.kill(-1, 'SIGKILL')");
  assert.deepEqual([(await stopped).status, (await stopped).message], [500, "The browser stopped (SIGKILL)."]);
  const crashed = render(page("<script>document.title = 'x'</script>"));
  await until(() => running("--type=renderer").length > 0);
  await sleep(300); // it has the page by then
  asBrowser(`[${running("--type=renderer")}].forEach((id) => process.kill(id, 'SIGKILL'))`);
  assert.match((await crashed).message, /^The page stopped/);
  await file(page(READY));
});

test("a page that comes too late is not opened in the turn of the next", async () => {
  const { status, message } = await render(page("The beginning"), { late: " and the end", seconds: 1 });
  assert.deepEqual([status, message], [504, "It took too long."]);
  for (let tries = 0; tries < 20; tries += 1) {
    assert.deepEqual([running(), readdirSync("/page")], [[], []]);
    await sleep(100);
  }
  await file(page(READY));
});

test("only a few may wait", async () => {
  const all = await Promise.all([1, 2, 3, 4, 5, 6].map((number) => sleep(number * 30).then(() => render(page("Nothing"), { seconds: 2 }))));
  assert.deepEqual(all.map(({ status }) => status).slice(4), [503, 503]);
  assert.ok(all.slice(0, 4).every(({ status }) => status === 504 || status === 503));
});

test("who does not wait for the answer stops the work", async () => {
  const given = new AbortController();
  const left = render(page("Nothing"), { signal: given.signal });
  await until(() => running().length > 0);
  given.abort();
  await assert.rejects(left);
  await until(() => running().length === 0);
});

test("nothing of a page is there for the next", async () => {
  const stay = "require('fs').writeFileSync('/tmp/left', 'x'); require('fs').writeFileSync('/dev/shm/left', 'x'); setInterval(() => {}, 1000)";
  spawn(process.execPath, ["-e", stay], { ...BROWSER_USER, cwd: "/tmp", stdio: "ignore", detached: true }).unref();
  await until(() => readdirSync("/tmp").includes("left"));
  await file(page(READY));
  assert.deepEqual([running(), readdirSync("/tmp"), readdirSync("/dev/shm"), readdirSync("/page")], [[], [], [], []]);
});

test("a browser that says what no browser would say stops its own page, and nothing else", async () => {
  // The same service, with a program in place of its browser that does what the page says.
  const socket = "/run/renderer/other.sock";
  const browser = `const fs = require("fs");
    const out = fs.createWriteStream(null, { fd: 4 });
    const say = (what) => out.write(what + "\\0");
    fs.createReadStream(null, { fd: 3 }).on("data", (asked) => {
      const { id, method } = JSON.parse(asked.toString().split("\\0")[0]);
      if (method === "Browser.getVersion") say(JSON.stringify({ id, result: { product: "Another browser" } }));
      else eval(fs.readFileSync("/page/page.html", "utf8"));
    });`;
  const code = readFileSync("server.mjs", "utf8")
    .replace("/run/renderer/render.sock", socket)
    .replace("spawn(CHROMIUM, flags,", `spawn(process.execPath, ["-e", ${JSON.stringify(browser)}],`);
  writeFileSync("/tmp/other.mjs", code);
  const other = spawn(process.execPath, ["/tmp/other.mjs"], { stdio: "inherit" });
  try {
    await until(() => existsSync(socket));
    for (const does of [
      `say("{ not JSON")`,
      `say("null")`,
      `say(JSON.stringify({ id }))`,
      `say(JSON.stringify({ id, error: 1 }))`,
      `out.end()`,
      `const more = () => { while (out.write("x".repeat(1e6))); out.once("drain", more) }; more()`,
    ]) {
      const silent = does === "out.end()";
      const { status } = await render(does, { socket, seconds: silent ? 1 : 20 });
      assert.equal(status, silent ? 504 : 500, does);
    }
    assert.equal(other.exitCode, null, "The service stopped.");
  } finally {
    other.kill("SIGKILL");
    for (const left of ["/tmp/other.mjs", socket]) rmSync(left, { force: true });
  }
});

test("there is no network, and the browser's user can touch nothing", () => {
  assert.deepEqual(Object.keys(networkInterfaces()).filter((name) => name !== "lo"), []);
  const service = readdirSync("/proc").find((id) => /^\d+$/.test(id) && /^node\0server\.mjs\0$/.test(readFileSync(`/proc/${id}/cmdline`, "latin1")));
  assert.ok(service, "The service is not running.");
  const attempts = {
    "ask the service": `require("http").get({ socketPath: "${SOCKET}", path: "/healthz" }, () => done("done")).on("error", (error) => done(error.code))`,
    "replace its socket": `done(tried(() => fs.writeFileSync("/run/renderer/x", "")))`,
    "change the page": `done(tried(() => fs.writeFileSync("/page/x", "")))`,
    "change the service": `done(tried(() => fs.writeFileSync("/app/server.mjs", "")))`,
    "stop the service": `done(tried(() => process.kill(${service})))`,
    "read its memory": `done(tried(() => fs.openSync("/proc/${service}/mem")))`,
    "become someone else": `done(tried(() => process.setuid(0)))`,
  };
  for (const [what, code] of Object.entries(attempts)) {
    const made = asBrowser(`const fs = require("fs");
      const done = (said) => { console.log(said); process.exit() };
      const tried = (act) => { try { act(); return "done" } catch (error) { return error.code } };
      ${code}`);
    assert.match(made.stdout.trim(), /^(EACCES|EPERM|EROFS)$/, `${what}: ${made.stdout}${made.stderr}`);
  }
});
