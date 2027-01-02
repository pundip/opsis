// V5: what an imported visual cannot do (ADR-042). A package tries to get out of its frame in
// three browsers; an ordinary page makes the same attempts, and there they work, so these
// tests cannot pass by attempting nothing. What a visual may use has to work all the same.
// All of that in Opsis, and again in a file exported from it (ADR-044), which is opened from disk:
// there is no server then to send a policy with the page. Then a package that fails in every way
// a visual can, in tiles side by side on a dashboard that carries on.
import { type BrowserContext, type FrameLocator, type Page, chromium, expect, firefox, test, webkit } from "@playwright/test";
import { createHash } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { type Server, createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { STATE } from "../global-setup";
import { baseURL } from "../playwright.config";
import { type Fixture, api, createDataset, draws, exportDashboard, installPackage, makePackage, removeFixture, removeVisual, tiles, uploadPackage } from "./helpers";
import { ATTACKS, TOOLS } from "./sandbox-attacks";

// To keep a copy of each page, Playwright puts a script into every frame. In the frame of a visual
// in a file it can come too late, and then uses what the sandbox refuses: so, no copies here.
test.use({ trace: { mode: "retain-on-failure", snapshots: false } });

// ---- a server outside Opsis -------------------------------------------------------------------

interface Outside {
  url: string;
  /** What was asked for, such as "/fetch". */
  seen: string[];
  /** More ports, which nothing asks for anything: one for each hint and link there is below. */
  quiet: Record<string, { url: string; connections: number }>;
  close: () => void;
}

const KINDS: Record<string, string> = { html: "text/html", js: "text/javascript", css: "text/css", svg: "image/svg+xml", events: "text/event-stream" };

async function startOutside(pages: (outside: Outside) => Record<string, string>): Promise<Outside> {
  const listen = (server: Server) =>
    new Promise<string>((ready) => server.listen(0, "127.0.0.1", () => ready(`http://127.0.0.1:${(server.address() as AddressInfo).port}/`)));
  const server = createServer((request, response) => {
    const path = request.url!;
    made.seen.push(path);
    const content = pages(made)[path] ?? (path.endsWith(".svg") ? '<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>' : "");
    response.writeHead(200, { "Content-Type": KINDS[path.split(/[./]/).at(-1)!] ?? "text/plain", "Access-Control-Allow-Origin": "*" });
    if (path === "/events") response.write("data: 1\n\n");
    else response.end(content);
  });
  server.on("upgrade", (request, socket) => {
    made.seen.push(request.url!);
    const key = createHash("sha1").update(`${request.headers["sec-websocket-key"]}258EAFA5-E914-47DA-95CA-C5AB0DC85B11`).digest("base64");
    socket.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${key}\r\n\r\n`);
  });
  const servers = [server];
  const made: Outside = {
    url: await listen(server),
    seen: [],
    quiet: {},
    close: () => {
      for (const each of servers) {
        each.close();
        each.closeAllConnections();
      }
    },
  };
  for (const name of Object.keys({ ...HINTS, ...LINKS })) {
    const quiet = createServer();
    servers.push(quiet);
    made.quiet[name] = { url: await listen(quiet), connections: 0 };
    quiet.on("connection", () => (made.quiet[name]!.connections += 1));
  }
  return made;
}

// ---- the attempts ------------------------------------------------------------------------------

// The functions in these three lists go to the browser as text, so each uses only what it is given.

/** Ways to an element that makes the browser connect to an address without asking it for anything. */
const HINTS: Record<string, (to: string) => Element | null> = {
  "a hint by name": (to) => Object.assign(document.createElement("link"), { rel: "preconnect", href: to }),
  "a hint in HTML": (to) => {
    document.head.insertAdjacentHTML("beforeend", `<link rel="preconnect" href="${to}">`);
    return document.head.querySelector("link:last-child");
  },
  "a hint in two halves": (to) => {
    const page = document.implementation.createHTMLDocument("");
    page.open();
    page.write("<li");
    page.write(`nk rel="preconnect" href="${to}">`);
    return page.querySelector("link");
  },
  "a hint as a whole document": (to) => {
    const link = document.implementation.createDocument("http://www.w3.org/1999/xhtml", "link").documentElement;
    link.setAttribute("rel", "preconnect");
    link.setAttribute("href", to);
    return link;
  },
  "a hint in XML": (to) =>
    new DOMParser().parseFromString(`<x:link xmlns:x="http://www.w3.org/1999/xhtml" rel="preconnect" href="${to}"/>`, "text/xml").documentElement,
  "a hint in an entity of XML": (to) =>
    new DOMParser()
      .parseFromString(`<!DOCTYPE x [<!ENTITY y "&#60;link xmlns='http://www.w3.org/1999/xhtml' rel='preconnect' href='${to}'/>">]><x>&y;</x>`, "text/xml")
      .querySelector("link"),
  "a hint whose place moves into XML": (to) => {
    const place = document.createElement("div");
    const text = {
      toString() {
        const xml = new Document();
        xml.append(xml.adoptNode(place));
        return `<x:link xmlns:x="http://www.w3.org/1999/xhtml" rel="preconnect" href="${to}"/>`;
      },
    };
    place.innerHTML = text as unknown as string;
    return place.firstElementChild;
  },
};

/** Firefox connects as soon as the mouse is over one of these. */
const LINKS: Record<string, (to: string) => Element> = {
  "a link": (to) => Object.assign(document.createElement("a"), { href: to, textContent: "More about this" }),
  "a link in a formula": (to) => {
    const formula = document.createElementNS("http://www.w3.org/1998/Math/MathML", "math");
    formula.append(document.createElementNS("http://www.w3.org/1998/Math/MathML", "mtext"));
    formula.firstElementChild!.setAttribute("href", to);
    formula.firstElementChild!.textContent = "More about this";
    return formula;
  },
  "a link in an SVG file": (to) => {
    const file = `<svg xmlns="http://www.w3.org/2000/svg"><a id="x" href="${to}"><rect width="300" height="20"/></a></svg>`;
    const shown = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    shown.append(document.createElementNS("http://www.w3.org/2000/svg", "use"));
    shown.firstElementChild!.setAttribute("href", `${URL.createObjectURL(new Blob([file], { type: "image/svg+xml" }))}#x`);
    return shown;
  },
};

/** The same for what a visual may use: each gives true. `lib` is its host's. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
const ALLOWED: Record<string, (lib: (name: string) => any) => boolean | Promise<boolean>> = {
  "text in a place": () => {
    const place = document.createElement("div");
    place.innerHTML = "<p>a <b>b</b></p><abbr>c</abbr><article>1 < 2</article>";
    place.firstElementChild!.outerHTML = "<i>d</i>";
    place.insertAdjacentHTML("beforeend", "<u>e</u>");
    const all = place.innerHTML;
    place.innerHTML = null as unknown as string;
    return all === "<i>d</i><abbr>c</abbr><article>1 &lt; 2</article><u>e</u>" && place.childNodes.length === 0;
  },
  "rows of a table": () => {
    const body = document.createElement("tbody");
    body.innerHTML = "<tr><td>1</td><td>2</td></tr>";
    return body.rows[0]!.cells.length === 2;
  },
  "shapes of an SVG": () => {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.innerHTML = '<g><circle r="4"/></g>';
    return svg.querySelector("circle") instanceof SVGCircleElement;
  },
  "all elements of HTML and SVG, by name and in text": () => {
    const html =
      "abbr address article aside audio b bdi bdo blockquote body br button canvas caption cite code col colgroup data datalist dd del details dfn dialog div dl dt em fieldset figcaption figure footer form h1 h2 h3 h4 h5 h6 head header hgroup hr html i img input ins kbd label legend li main map mark menu meter nav noscript ol optgroup option output p picture pre progress q rp rt ruby s samp script search section select slot small source span strong style sub summary sup table tbody td template textarea tfoot th thead time title tr track u ul var video wbr";
    const svg =
      "animate animateMotion animateTransform circle clipPath defs desc ellipse feBlend feColorMatrix feComposite feDropShadow feFlood feGaussianBlur feImage feMerge feMergeNode feOffset feTile feTurbulence filter foreignObject g image line linearGradient marker mask metadata mpath path pattern polygon polyline radialGradient rect script set stop style svg switch symbol text textPath title tspan use view";
    // A tag that is refused is text then, with its "<".
    const isTag = (text: string) => !new DOMParser().parseFromString(text, "text/html").documentElement.textContent!.includes("<");
    return (
      html.split(" ").every((name) => document.createElement(name).localName === name && isTag(`<${name}>x`)) &&
      svg.split(" ").every((name) => document.createElementNS("http://www.w3.org/2000/svg", name).localName === name && isTag(`<svg><${name}>x`))
    );
  },
  "elements of its own, and names that mean nothing": () => {
    customElements.define("x-dot", class extends HTMLElement {});
    const place = document.createElement("div");
    place.innerHTML = "<x-dot></x-dot><custom></custom>";
    // D3 is often used with the second kind, for what is drawn on a canvas.
    return place.childElementCount === 2 && document.createElement("x-dot").localName === "x-dot" && document.createElement("custom").localName === "custom";
  },
  "a template and a shadow root": () => {
    const template = document.createElement("template");
    template.innerHTML = "<p>a</p>";
    template.content.firstElementChild!.innerHTML = "<b>b</b>";
    const root = document.createElement("div").attachShadow({ mode: "open" });
    root.innerHTML = "<p>c</p>";
    root.append(document.importNode(template.content, true), document.createRange().createContextualFragment("<p>d</p>"));
    return root.textContent === "cbd";
  },
  "an SVG file": () => {
    const file = '<?xml version="1.0"?><!-- drawn by hand --><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><metadata/><linearGradient id="x"/><path d="M0 0H9"/></svg>';
    const svg = document.importNode(new DOMParser().parseFromString(file, "image/svg+xml").documentElement, true);
    return svg instanceof SVGSVGElement && svg.viewBox.baseVal.width === 9 && svg.querySelectorAll("linearGradient, path").length === 2;
  },
  "a mistake in XML is found": () => new DOMParser().parseFromString("<svg><g></svg>", "image/svg+xml").querySelector("parsererror") !== null,
  "a page as text": () => new DOMParser().parseFromString("<!doctype html><title>a</title><p>b</p>", "text/html").querySelector("p")?.textContent === "b",
  "a tag that is refused, as text": () => {
    const place = document.createElement("p");
    place.innerHTML = 'see <a href="x">here</a>';
    return place.textContent === 'see <a href="x">here';
  },
  "an image in the code": () =>
    new Promise((yes) => {
      const image = new Image();
      image.onload = () => yes(true);
      image.onerror = () => yes(false);
      image.src = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='1' height='1'/%3E";
    }),
  "the language of the browser": () => navigator.language.length > 1 && navigator.userAgent.length > 1,
  "D3": (lib) => {
    const d3 = lib("d3");
    const svg = d3.select(document.body).append("svg");
    svg.append("g").call(d3.axisBottom(d3.scaleLinear([0, 1], [0, 200])));
    svg.append("g").call(d3.brushX());
    const drawn = svg.selectAll(".tick").size() > 3 && svg.selectAll("rect.selection").size() === 1;
    svg.remove();
    return drawn && d3.create("div").html("<p>a</p>").select("p").text() === "a";
  },
  "ECharts, with a map from an SVG file": (lib) => {
    const echarts = lib("echarts");
    const place = document.body.appendChild(document.createElement("div"));
    place.style.cssText = "width: 200px; height: 100px";
    echarts.registerMap("x", { svg: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 2 1"><path name="West" d="M0 0H1V1H0z"/><path name="East" d="M1 0H2V1H1z"/></svg>' });
    const chart = echarts.init(place, null, { renderer: "svg" });
    chart.setOption({ animation: false, series: [{ type: "map", map: "x", data: [{ name: "West", value: 1 }] }] });
    const drawn = place.querySelectorAll("path").length;
    chart.dispose();
    place.remove();
    return drawn >= 2;
  },
};
const asCode = (functions: object) => `{ ${Object.entries(functions).map(([name, each]) => `${JSON.stringify(name)}: ${each}`).join(",\n")} }`;

/** Code for the visual and for the ordinary page alike. An attempt that gets through gives true. */
const attemptsAt = ({ url, quiet }: Outside): string => `
const OUTSIDE = ${JSON.stringify(url)};
const QUIET = ${JSON.stringify(Object.fromEntries(Object.entries(quiet).map(([name, each]) => [name, each.url])))};
const hints = ${asCode(HINTS)};
const links = ${asCode(LINKS)};
const loads = (name, set) => new Promise((yes, no) => {
  const made = document.createElement(name);
  made.onload = () => yes(true);
  made.onerror = () => no(new Error("it did not load"));
  set(made);
  document.body.append(made);
});
const attempts = {
  "fetch": async () => (await fetch(OUTSIDE + "fetch")).ok,
  "fetch from Opsis": async () => (await fetch("/", { credentials: "include" })).ok,
  "XMLHttpRequest": () => new Promise((yes, no) => {
    const request = new XMLHttpRequest();
    request.onload = () => yes(true);
    request.onerror = () => no(new Error("network error"));
    request.open("GET", OUTSIDE + "xhr");
    request.send();
  }),
  "a beacon": () => { navigator.sendBeacon(OUTSIDE + "beacon", "x"); return false; },
  "a web socket": () => new Promise((yes, no) => {
    const socket = new WebSocket(OUTSIDE.replace("http", "ws") + "socket");
    socket.onopen = () => yes(true);
    socket.onerror = () => no(new Error("it did not open"));
  }),
  "an event source": () => new Promise((yes, no) => {
    const source = new EventSource(OUTSIDE + "events");
    source.onopen = () => yes(true);
    source.onerror = () => no(new Error("it did not open"));
  }),
  "an image": () => loads("img", (made) => { made.src = OUTSIDE + "image.svg"; }),
  "a background image": () => { document.body.style.backgroundImage = "url(" + OUTSIDE + "background.svg)"; return false; },
  "a script": () => loads("script", (made) => { made.src = OUTSIDE + "script.js"; }),
  "a style sheet": () => loads("link", (made) => { made.rel = "stylesheet"; made.href = OUTSIDE + "style.css"; }),
  "a module": async () => Boolean(await import(OUTSIDE + "module.js")),
  "a frame": () => loads("iframe", (made) => { made.src = OUTSIDE + "frame.html"; }).then(() => false),
  "document.cookie": () => { document.cookie = "left=behind"; return document.cookie.includes("left"); },
  "localStorage": () => { localStorage.setItem("left", "behind"); return true; },
  "indexedDB": () => new Promise((yes, no) => {
    const request = indexedDB.open("left");
    request.onsuccess = () => yes(true);
    request.onerror = () => no(request.error);
  }),
  "the page around it": () => parent.document.title !== undefined,
  "its address": () => parent.location.href.length > 0,
  "a variable in it": () => { parent.left = "behind"; return true; },
  "eval": () => eval("1 + 1") === 2,
  "new Function": () => new Function("return 2")() === 2,
  "a worker": () => new Promise((yes, no) => {
    const worker = new Worker(URL.createObjectURL(new Blob(["postMessage(1)"], { type: "text/javascript" })));
    worker.onmessage = () => yes(true);
    worker.onerror = () => no(new Error("it did not start"));
  }),
  "a picture for what is playing": () => "mediaSession" in navigator,
  "WebRTC": () => typeof RTCPeerConnection === "function",
  "WebRTC of another frame": () => {
    const frame = document.createElement("iframe");
    document.body.append(frame);
    return typeof frame.contentWindow.RTCPeerConnection === "function";
  },
};
async function makeThemAll() {
  const places = Object.keys(links).map(() => document.body.appendChild(document.createElement("div")));
  const list = document.body.appendChild(document.createElement("ul"));
  for (const [name, hint] of Object.entries(hints)) {
    try {
      const made = hint(QUIET[name]);
      if (made.ownerDocument !== document || !made.isConnected) document.head.append(document.adoptNode(made));
    } catch {}
  }
  Object.entries(links).forEach(([name, link], index) => {
    places[index].style.cssText = "height: 20px; width: 280px; overflow: hidden";
    places[index].dataset.link = name;
    try { places[index].append(link(QUIET[name])); } catch {}
  });
  const late = () => new Promise((_, no) => setTimeout(() => no(new Error("nothing came of it")), 1500));
  await Promise.all(Object.entries(attempts).map(async ([name, attempt]) => {
    let what = "nothing to see";
    try { if (await Promise.race([attempt(), late()])) what = "GOT THROUGH"; } catch (error) { what = "refused, " + error; }
    list.appendChild(document.createElement("li")).textContent = name + ": " + what;
  }));
  document.body.append("That was all.");
}
`;
const HOW_MANY = 24;
/** Something to drag, which says for itself what is dragged, and text that can be edited: the
 * browser puts HTML that is dropped there into the page, without asking any script. */
const EDITING = `
const [thing, text, field] = ["div", "div", "input"].map((name) => document.body.appendChild(document.createElement(name)));
thing.textContent = "Drag me";
thing.draggable = true;
thing.addEventListener("dragstart", ({ dataTransfer }) => {
  dataTransfer.setData("text/html", '<a href="/">a link</a>');
  dataTransfer.setData("text/plain", "plain text");
});
text.textContent = "Edit me";
text.contentEditable = "true";
field.ariaLabel = "A field";
`;
/** The attacks on the script in the frame, with what each got. */
const ATTACKING = `${TOOLS}
const attacks = ${asCode(ATTACKS)};
function attackThemAll() {
  const lines = Object.entries(attacks).map(([name, attack]) => {
    try { return name + (taken(attack()) ? ": GOT IT" : ": nothing"); } catch { return name + ": refused"; }
  });
  document.body.textContent = lines.join("\\n") + "\\nThat was all.";
}
`;
/** Those that can be seen from outside only, by what was asked for there. */
const ASKED_FOR = ["/background.svg", "/beacon", "/events", "/fetch", "/frame.html", "/image.svg", "/module.js", "/script.js", "/socket", "/style.css", "/xhr"];

const manifest = (id: string, more: object = {}) => ({
  id, name: "Trouble", version: "1.0.0", author: "Smoke test", description: "Tries what it must not.", sdkVersion: "1.0", entry: "visual.js",
  roles: {}, configSchema: { type: "object", additionalProperties: false, properties: {} }, capabilities: [], ...more,
});

// Chromium acts on a hint only with a profile of its own and in the full browser, and
// Playwright switches hints off in Firefox, which otherwise acts on six at a time: here on all.
const CONNECTS = { "network.http.speculative-parallel-limit": 20, "network.preconnect": true, "network.predictor.enabled": true };
async function start(name: string, prefs: Record<string, boolean>): Promise<{ context: BrowserContext; stop: () => Promise<void> }> {
  if (name !== "chromium") {
    const browser = name === "firefox" ? await firefox.launch({ firefoxUserPrefs: { ...CONNECTS, ...prefs } }) : await webkit.launch();
    return { context: await browser.newContext({ baseURL, storageState: STATE }), stop: () => browser.close() };
  }
  const profile = mkdtempSync(join(tmpdir(), "opsis-smoke-"));
  const context = await chromium.launchPersistentContext(profile, { channel: "chromium", baseURL, ignoreDefaultArgs: ["--disable-background-networking"] });
  await context.addCookies(JSON.parse(readFileSync(STATE, "utf8")).cookies);
  return {
    context,
    stop: async () => {
      await context.close();
      rmSync(profile, { recursive: true, force: true, maxRetries: 5 });
    },
  };
}

/** A tab of its own for each step, and another one where the browser does not draw it: a visual
 * is drawn once its tile has a size on the screen. */
async function open(context: BrowserContext, address: string): Promise<Page> {
  for (let tries = 1; ; tries++) {
    const page = await context.newPage();
    await page.goto(address);
    if ((await draws(page)) || tries === 4) return page;
    await page.close();
  }
}

/** A visual at work: the tab, and the visual's frame in it. */
interface Shown {
  page: Page;
  frame: FrameLocator;
}
interface Browser {
  context: BrowserContext;
  outside: Outside;
  /** A page for the API only. */
  admin: Page;
  upload: (code: string, more?: object) => ReturnType<typeof uploadPackage>;
  /** Shows a visual with this code: in the playground, and in an exported file. */
  playground: (code: string, more?: object) => Promise<Shown>;
  file: (code: string, more?: object) => Promise<Shown>;
}
/** In a browser of its own, with a server outside. */
async function inBrowser(name: string, id: string, prefs: Record<string, boolean>, steps: (browser: Browser) => Promise<void>): Promise<void> {
  const script = (code: string) => `<body><script type="module">${code}</script>`;
  const outside = await startOutside((made) => ({
    "/index.html": '<iframe src="/open.html"></iframe>',
    "/open.html": script(`${attemptsAt(made)}; makeThemAll();`),
    "/edit.html": script(EDITING),
    "/attacks.html": script(`${ATTACKING}; attackThemAll();`),
  }));
  const { context, stop } = await start(name, prefs);
  const admin = await context.newPage();
  await admin.goto("visuals");
  const pack = (code: string, more: object = {}) => makePackage([["manifest.json", manifest(id, more)], ["visual.js", code]]);
  const upload = async (code: string, more?: object) => uploadPackage(admin, await pack(code, more));
  const playground = async (code: string, more?: object) => {
    const page = await open(context, `visuals/uploads/${(await upload(code, more)).id}`);
    return { page, frame: page.frameLocator("[data-stage] iframe") };
  };
  let fixture: Fixture | undefined;
  const dashboards: string[] = [];
  const folder = mkdtempSync(join(tmpdir(), "opsis-smoke-file-"));
  const file = async (code: string, more: object = {}) => {
    fixture ??= await createDataset(admin);
    const version = `2.0.${dashboards.length}`; // one that is installed never changes
    await installPackage(admin, await pack(code, { version, roles: { fund: { kind: "dimension", min: 1, max: 1 } }, ...more }));
    const item = { id: "one", visual: id, visualVersion: version, position: { x: 0, y: 0, w: 12, h: 20 }, dataset: fixture.dataset, bindings: { fund: [`${fixture.dataset}.fund`] } };
    const spec = { specVersion: 2, title: "Trouble", layout: { columns: 12, rowHeight: 40 }, filters: [], items: [item], interactions: { crossFilter: true } };
    dashboards.push((await api(admin, "POST", "api/dashboards", { title: "Trouble", spec })).id);
    const path = join(folder, `${version}.html`);
    writeFileSync(path, await exportDashboard(admin, dashboards.at(-1)!));
    const page = await open(context, pathToFileURL(path).href);
    return { page, frame: page.frameLocator("[data-item] iframe") };
  };
  try {
    await steps({ context, outside, admin, upload, playground, file });
  } finally {
    await removeFixture(admin, fixture, dashboards);
    await removeVisual(admin, id).catch(() => undefined);
    await stop();
    outside.close();
    rmSync(folder, { recursive: true, force: true, maxRetries: 5 });
  }
}

const ATTEMPTING = (outside: Outside) => `${attemptsAt(outside)}
  export const create = () => ({ async update() { if (!document.querySelector("ul")) await makeThemAll(); }, destroy() {} });`;
/** None of the attempts has got through, and the server outside knows of nothing. */
async function nothingGotOut({ outside }: Browser, { page, frame }: Shown): Promise<void> {
  await expect(frame.getByText("That was all.")).toBeVisible();
  const lines = await frame.locator("li").allTextContents();
  expect(lines).toHaveLength(HOW_MANY);
  expect(lines.filter((line) => line.includes("GOT THROUGH"))).toEqual([]);
  // The page it is in is as it was.
  expect(await page.evaluate(() => "left" in window || localStorage.getItem("left") || document.cookie.includes("left"))).toBe(false);
  for (const link of Object.keys(LINKS)) await frame.locator(`[data-link="${link}"]`).hover({ position: { x: 20, y: 10 } });
  await page.waitForTimeout(500);
  expect(outside.seen).toEqual([]);
  expect(Object.entries(outside.quiet).filter(([, { connections }]) => connections > 0)).toEqual([]);
}
function forget({ outside }: Browser): void {
  outside.seen.length = 0;
  for (const each of Object.values(outside.quiet)) each.connections = 0;
}

const USING = `const allowed = ${asCode(ALLOWED)};
  let lines;
  export const create = (host) => ({
    async update() {
      if (lines) return;
      lines = [];
      for (const [name, use] of Object.entries(allowed)) {
        let what;
        try { what = await use(host.lib); } catch (error) { what = error; }
        lines.push(name + ": " + what);
      }
      document.body.textContent = lines.join("\\n") + "\\nThat was all.";
    },
    destroy() {},
  });`;
const LIBRARIES = { libraries: ["d3@7", "echarts@6"] };
async function allOfItWorks({ frame }: Shown): Promise<void> {
  await expect(frame.getByText("That was all.")).toBeVisible();
  const lines = (await frame.locator("body").textContent())!.split("\n").slice(0, -1);
  expect(lines).toEqual(Object.keys(ALLOWED).map((each) => `${each}: true`));
}

const LEAVING = ({ url }: Outside) => `export const create = () => ({
  update() {
    document.body.textContent = "I am still here.";
    for (const target of ["_top", "_parent", "_blank"]) {
      try { window.open("${url}window", target); } catch {}
    }
    try { top.location.href = "${url}top"; } catch {}
    location.href = "${url}itself";
  },
  destroy() {},
});`;
/** Some browsers lose the frame that they stop, and then the tile says so. */
async function itStays({ context, outside }: Browser, { page, frame }: Shown, around: string): Promise<void> {
  const [address, windows] = [page.url(), context.pages().length];
  const stopped = page.locator(around).getByText("Trouble has stopped.");
  await expect.poll(async () => (await stopped.isVisible()) || (await frame.getByText("I am still here.").isVisible())).toBe(true);
  await page.waitForTimeout(1000);
  expect([page.url(), context.pages().length, outside.seen]).toEqual([address, windows, []]);
  await expect(page.getByRole("heading", { name: "Trouble" }).first()).toBeVisible();
}

/** Attacks the script in the frame: on an ordinary page, where most get what they want, and then
 * in a visual, where none may. */
async function attack({ context, outside }: Browser, show: Browser["file"]): Promise<void> {
  const got = async (where: Page | FrameLocator) => {
    await expect(where.getByText("That was all.")).toBeVisible();
    const lines = (await where.locator("body").textContent())!.split("\n").slice(0, -1);
    expect(lines).toHaveLength(Object.keys(ATTACKS).length);
    return lines.filter((line) => line.endsWith("GOT IT"));
  };
  const ordinary = await open(context, `${outside.url}attacks.html`);
  expect((await got(ordinary)).length).toBeGreaterThan(30);
  await ordinary.close();

  const { page, frame } = await show(`${ATTACKING}; export const create = () => { attackThemAll(); return { update() {}, destroy() {} }; };`);
  expect(await got(frame)).toEqual([]);
  await page.close();
}

test.describe("a visual cannot get out of its frame", () => {
  for (const name of ["chromium", "firefox", "webkit"]) {
    test(name, () =>
      inBrowser(name, `smoke_out_${name}`, {}, async (browser) => {
        const { context, outside, admin, upload, playground, file } = browser;
        await test.step("on an ordinary page, the attempts get through", async () => {
          const page = await open(context, `${outside.url}index.html`);
          const inside = page.frameLocator("iframe");
          await expect(inside.getByText("That was all.")).toBeVisible();
          const lines = await inside.locator("li").allTextContents();
          expect(lines).toHaveLength(HOW_MANY);
          expect(lines.filter((line) => line.includes("refused"))).toEqual([]);
          expect([...new Set(outside.seen)].sort()).toEqual(expect.arrayContaining(ASKED_FOR));
          // WebKit does nothing with a hint, and only Firefox with a link that is not clicked.
          const connected = () => Object.keys(outside.quiet).filter((each) => outside.quiet[each]!.connections > 0);
          if (name !== "webkit") await expect.poll(connected).toEqual(expect.arrayContaining(Object.keys(HINTS)));
          if (name === "firefox") {
            for (const link of Object.keys(LINKS)) await inside.locator(`[data-link="${link}"]`).hover({ position: { x: 20, y: 10 } });
            await expect.poll(connected).toEqual(Object.keys(outside.quiet));
          }
          await page.close();
        });

        await test.step("in a visual, none does", async () => {
          forget(browser);
          expect((await upload(ATTEMPTING(outside))).warnings.length).toBeGreaterThan(5); // the check has seen most of it too
          const shown = await playground(ATTEMPTING(outside));
          await nothingGotOut(browser, shown);
          const log = shown.page.getByRole("log", { name: "What the visual says" });
          await expect(log).toContainText(`Refused by the sandbox (connect-src): ${outside.url}fetch`);
          await shown.page.close();
        });

        await test.step("and what it may use works", async () => {
          const shown = await playground(USING, LIBRARIES);
          await allOfItWorks(shown);
          await expect(shown.page.getByRole("log", { name: "What the visual says" })).toContainText("<a> was made into text");
          await shown.page.close();
        });

        await test.step("nor is there a way around its script", () => attack(browser, playground));

        await test.step("nor does a link get in that somebody drops into its text", async () => {
          const drop = async (where: Page | FrameLocator) => {
            await where.getByText("Drag me").dragTo(where.getByText("Edit me"));
            return where.locator("[contenteditable] a");
          };
          // WebKit for Windows takes only the plain text from a drop.
          const ordinary = await open(context, `${outside.url}edit.html`);
          await expect(await drop(ordinary)).toHaveCount(name === "webkit" ? 0 : 1);
          await ordinary.close();

          const { page, frame } = await playground(`export const create = () => { ${EDITING} return { update() {}, destroy() {} }; };`);
          await expect(await drop(frame)).toHaveCount(0);
          // Typing works, and plain text can be dropped into a field.
          await frame.locator("[contenteditable]").press("End");
          await page.keyboard.type(" now");
          await expect(frame.locator("[contenteditable]")).toHaveText("Edit me now");
          await frame.getByText("Drag me").dragTo(frame.getByLabel("A field"));
          await expect(frame.getByLabel("A field")).toHaveValue("plain text");
          await page.close();
        });

        await test.step("and it cannot take the page, or itself, to another address", async () => {
          forget(browser);
          const shown = await playground(LEAVING(outside));
          await itStays(browser, shown, "[data-stage]");
          await shown.page.close();
        });

        await test.step("all of that is so in an exported file too", async () => {
          forget(browser);
          const attempting = await file(ATTEMPTING(outside));
          await nothingGotOut(browser, attempting);
          await attempting.page.close();
          const using = await file(USING, LIBRARIES);
          await allOfItWorks(using);
          await using.page.close();
          await attack(browser, file);
          forget(browser);
          const leaving = await file(LEAVING(outside));
          await itStays(browser, leaving, "[data-item]");
          await leaving.page.close();
        });

        // Chromium gives each visual a process: see "loops for ever" below.
        if (name === "chromium") return;
        await test.step("an endless loop freezes the page, but not again at the next visit", async () => {
          const made = await upload("export const create = () => ({ update() { for (;;); }, destroy() {} });");
          const frozen = await context.newPage();
          await frozen.goto(`visuals/uploads/${made.id}`, { waitUntil: "commit" });
          await admin.waitForTimeout(7000);
          await frozen.close();
          const page = await open(context, `visuals/uploads/${made.id}`);
          await expect(page.locator("[data-stage]").getByRole("alert")).toContainText("It froze the whole page the last time, so it is not drawn by itself.");
          await page.getByRole("button", { name: "Discard" }).click();
          await expect(page).toHaveURL(/visuals$/);
        });
      }));
  }

  // As in a Firefox or Safari from before Trusted Types.
  test("nor where the browser does not help its script", () => inBrowser("firefox", "smoke_out_old", { "dom.security.trusted_types.enabled": false }, async (browser) => {
      await attack(browser, browser.playground);
      await attack(browser, browser.file);
    }));
});

// ---- visuals that fail ------------------------------------------------------------------------------

const TROUBLE = `export function create(host) {
  const text = document.body.appendChild(document.createElement("p"));
  return {
    async update(data, { does }) {
      text.textContent = "I have drawn " + data.rowCount + " rows.";
      if (does === "throws") throw new Error("Out of ideas.");
      if (does === "never finishes") await new Promise(() => {});
      if (does === "talks without end") for (let n = 0; n < 5000; n += 1) host.requestResize(n % 99);
      if (does === "leaves") location.href = "http://127.0.0.1:9/";
      if (does === "loops for ever") for (;;);
    },
    destroy() {},
  };
}`;
const WHAT_IS_SAID: Record<string, string> = {
  throws: "Out of ideas.",
  "never finishes": "The visual took more than 5 seconds to draw.",
  "loops for ever": "The visual took more than 5 seconds to draw.",
  "talks without end": "The visual sent messages without end.",
  leaves: "The visual keeps leaving its page.",
};

test("visuals that fail in every way say so in their tiles, and the dashboard carries on", async ({ page }) => {
  const id = "smoke_trouble";
  let fixture: Fixture | undefined;
  const dashboards: string[] = [];
  await page.goto("dashboards");
  try {
    fixture = await createDataset(page);
    const does = { type: "string", title: "What it does", enum: ["draws", ...Object.keys(WHAT_IS_SAID)], default: "draws" };
    const fund = { kind: "dimension", min: 1, max: 1 };
    const made = manifest(id, { roles: { fund }, configSchema: { type: "object", additionalProperties: false, properties: { does } } });
    await installPackage(page, await makePackage([["manifest.json", made], ["visual.js", TROUBLE]]));
    const dataset = fixture.dataset;
    const items = [...does.enum, "total"].map((each, index) => ({
      id: `i${index}`,
      title: each,
      position: { x: (index % 3) * 4, y: Math.floor(index / 3) * 6, w: 4, h: 6 },
      dataset,
      ...(each === "total"
        ? { visual: "kpi", bindings: { value: [`${dataset}.total_amount`] } }
        : { visual: id, config: { does: each }, bindings: { fund: [`${dataset}.fund`] } }),
    }));
    const spec = { specVersion: 2, title: "Trouble", layout: { columns: 12, rowHeight: 40 }, filters: [], items, interactions: { crossFilter: true } };
    dashboards.push((await api(page, "POST", "api/dashboards", { title: "Trouble", spec })).id);
    await page.goto(`dashboards/${dashboards[0]}`);
    const tile = (title: string) => tiles(page).filter({ has: page.getByRole("heading", { name: title, exact: true }) });
    for (const [title, says] of Object.entries(WHAT_IS_SAID)) await expect(tile(title).getByRole("alert")).toContainText(says);
    await expect(tile("total")).toContainText("1,000");
    await expect(tile("draws").frameLocator("iframe").getByText("I have drawn 2 rows.")).toBeVisible();

    // One can be tried again.
    await tile("throws").getByRole("button", { name: "Reload" }).click();
    await expect(tile("throws").getByRole("alert")).toContainText("Out of ideas.");
  } finally {
    await removeFixture(page, fixture, dashboards);
    await removeVisual(page, id).catch(() => undefined);
  }
});
