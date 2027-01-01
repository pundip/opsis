// What Opsis itself runs in the frame of an imported visual (ADR-042).
//
// The visual's code runs in this same document, so nothing here protects Opsis from it:
// the browser does, by the sandbox and the policy the frame is served with. This script
// loads the libraries and the bundle, turns the page's messages into create, update and
// destroy, and gives the visual its `host`. The page checks whatever comes out of here.
//
// It is served inline and allowed by its hash, so the text of a closing script tag must
// not be in it.
(() => {
  "use strict";

  const block = document.getElementById("opsis-package");
  const pack = JSON.parse(block.textContent);
  block.remove();

  // ---- what no browser's content policy covers -----------------------------------------
  //
  // WebRTC, and what makes a browser look up a server, or connect to it, before anything is
  // asked of that server: hints, and in Firefox any link the mouse is over. A host name can
  // carry data too. Chrome and Edge refuse all of it, by the Connection-Allowlist header. For
  // the other browsers it is taken away here, before any other code runs. The built-in
  // functions are used through `apply`, and no lookup goes through a prototype, because the
  // visual may change those.
  const { apply } = Reflect;
  const { indexOf, slice, toLowerCase } = String.prototype;
  const find = (text, what, from) => apply(indexOf, text, [what, from]);
  const cut = (text, from, to) => apply(slice, text, [from, to]);

  // Not for a visual: hints, links, and other documents, which would have all of this
  // untouched. In Firefox every part of a formula can be a link, so there is no MathML.
  const REFUSED = { __proto__: null, link: 1, meta: 1, a: 1, area: 1, math: 1, iframe: 1, frame: 1, object: 1, embed: 1 };
  const MATHML = "http://www.w3.org/1998/Math/MathML";
  const HTML = "http://www.w3.org/1999/xhtml";
  // The rest of HTML as it is today. Browsers get new elements, and what those load may not
  // be covered by the policy: in Safari, what <model> loads is not. So an element that the
  // browser has a class of its own for, and that is not in this list, is refused as well.
  const KNOWN = { __proto__: null };
  for (const name of (
    "abbr acronym address article aside audio b bdi bdo big blockquote body br button canvas caption center cite code col " +
    "colgroup data datalist dd del details dfn dialog dir div dl dt em fieldset figcaption figure font footer form h1 h2 h3 " +
    "h4 h5 h6 head header hgroup hr html i img input ins kbd label legend li listing main map mark marquee menu meter nav " +
    "nobr noscript ol optgroup option output p picture pre progress q rp rt ruby s samp script search section select " +
    "selectedcontent slot small source span strike strong style sub summary sup table tbody td template textarea tfoot th " +
    "thead time title tr track tt u ul var video wbr xmp"
  ).split(" ")) KNOWN[name] = 1;
  const { createElement } = Document.prototype;
  const { getPrototypeOf } = Reflect;
  const PLAIN_ELEMENT = HTMLElement.prototype;
  const UNKNOWN_ELEMENT = HTMLUnknownElement.prototype;
  const isNew = (name) => {
    if (find(name, "-", 0) !== -1) return false; // one that the visual defines itself
    try {
      const kind = getPrototypeOf(apply(createElement, document, [name]));
      return kind !== PLAIN_ELEMENT && kind !== UNKNOWN_ELEMENT;
    } catch {
      return false; // not a name
    }
  };
  const judged = { __proto__: null };
  /** Whether a visual may not have this element of HTML. */
  const isRefused = (name) => {
    if (judged[name] === undefined) {
      const lower = apply(toLowerCase, name, []);
      judged[name] = !!REFUSED[lower] || (!KNOWN[lower] && isNew(lower));
    }
    return judged[name];
  };
  const refusal = (name) => new Error(`A visual cannot use <${name}>: it has no links, no frames and no network access.`);

  const told = { __proto__: null };
  /** HTML with the tags that are refused made into text. */
  function clean(html) {
    const text = html === null ? "" : `${html}`;
    let out = "";
    let from = 0;
    for (let at = find(text, "<", 0); at !== -1; at = find(text, "<", at + 1)) {
      let start = at + 1;
      let end = start;
      for (let next; (next = cut(text, end, end + 1)) && find(" \t\n\f\r/><", next, 0) === -1; end += 1) {
        if (next === ":") start = end + 1; // the prefix of a name in XML
      }
      const name = apply(toLowerCase, cut(text, start, end), []);
      if (!isRefused(name)) continue;
      if (!told[name]) log("warn", `<${name}> was made into text: a visual has no links, no frames and no network access.`);
      told[name] = true;
      out += `${cut(text, from, at)}&lt;`;
      from = at + 1;
    }
    return out + cut(text, from);
  }

  (function lock() {
    const getter = (owner, name) => Object.getOwnPropertyDescriptor(owner.prototype, name).get;
    const nameOf = getter(Element, "localName");
    const spaceOf = getter(Element, "namespaceURI");
    const check = (element) => {
      const name = apply(nameOf, element, []);
      const space = apply(spaceOf, element, []);
      if (space === HTML ? isRefused(name) : REFUSED[name] || space === MATHML) throw refusal(name);
    };

    // Elements made by name.
    for (const method of ["createElement", "createElementNS"]) {
      const original = Document.prototype[method];
      Document.prototype[method] = function () {
        const made = apply(original, this, arguments);
        check(made);
        return made;
      };
    }
    const define = CustomElementRegistry.prototype.define;
    CustomElementRegistry.prototype.define = function (name, constructor, options) {
      const extended = options ? options.extends : undefined;
      if (extended === undefined) return apply(define, this, [name, constructor]);
      const base = `${extended}`;
      if (isRefused(base)) throw refusal(base);
      return apply(define, this, [name, constructor, { extends: base }]);
    };

    // Elements made from text: by the five functions below and no other. The others are taken
    // away from every class, so that one that is new in a browser is gone too. Trusted Types,
    // where there are any, let only text in that has gone through `trusted`, but they do not
    // cover the functions that clean the text themselves (`setHTML`), and those leave links in.
    const policy = self.trustedTypes?.createPolicy("opsis", { createHTML: (text) => text });
    const sign = policy?.createHTML;
    const trusted = (text) => (policy ? apply(sign, policy, [text]) : text);
    delete self.trustedTypes; // so that libraries use plain text
    const KEPT = ["innerHTML", "outerHTML", "insertAdjacentHTML", "getHTML", "createHTMLDocument"];
    for (const name of Object.getOwnPropertyNames(self)) {
      const made = Object.getOwnPropertyDescriptor(self, name)?.value;
      for (const owner of typeof made === "function" ? [made, made.prototype] : []) {
        for (const each of owner ? Object.getOwnPropertyNames(owner) : []) {
          if (each.includes("HTML") && !KEPT.includes(each)) delete owner[each];
        }
      }
    }
    for (const name of ["open", "write", "writeln", "execCommand"]) delete Document.prototype[name];

    // In all of them first the text is made and then the place is looked at, because making text
    // of a value can run the visual's code, which could move the place into XML.
    const documentOf = getter(Node, "ownerDocument");
    const typeOf = getter(Document, "contentType");
    /** Not in XML: it has more ways to write the name of an element. */
    const mustBeHtml = (place) => {
      if (apply(typeOf, apply(documentOf, place, []) ?? place, []) === "text/html") return;
      throw new Error("A visual can make elements from text only in an HTML document.");
    };
    for (const [owner, name] of [[Element, "innerHTML"], [Element, "outerHTML"], [ShadowRoot, "innerHTML"]]) {
      const { get, set } = Object.getOwnPropertyDescriptor(owner.prototype, name);
      const given = function (text) {
        const safe = clean(text);
        mustBeHtml(this);
        apply(set, this, [trusted(safe)]);
      };
      Object.defineProperty(owner.prototype, name, { get, set: given, configurable: true, enumerable: true });
    }
    const { insertAdjacentHTML } = Element.prototype;
    Element.prototype.insertAdjacentHTML = function (where, text) {
      const side = `${where}`;
      const safe = clean(text);
      mustBeHtml(this);
      apply(insertAdjacentHTML, this, [side, trusted(safe)]);
    };
    const withinOf = getter(Range, "commonAncestorContainer");
    const { createContextualFragment } = Range.prototype;
    Range.prototype.createContextualFragment = function (text) {
      const safe = clean(text);
      mustBeHtml(apply(withinOf, this, []));
      return apply(createContextualFragment, this, [trusted(safe)]);
    };

    // XML, which SVG files are. A name in it can have a prefix or come from an entity, so each
    // element is looked at once it is there. Then it goes into an HTML document, which has
    // none of that.
    const { implementation } = document;
    const { createHTMLDocument } = DOMImplementation.prototype;
    const { querySelectorAll, replaceChildren } = Document.prototype;
    const rootOf = getter(Document, "documentElement");
    const { parseFromString } = DOMParser.prototype;
    DOMParser.prototype.parseFromString = function (text, type) {
      const kind = `${type}`;
      if (kind === "text/html") return apply(parseFromString, this, [trusted(clean(text)), kind]);
      const parsed = apply(parseFromString, this, [trusted(`${text}`), kind]);
      const all = apply(querySelectorAll, parsed, ["*"]);
      for (let at = 0; all[at]; at += 1) {
        check(all[at]);
        if (apply(nameOf, all[at], []) === "template") throw refusal("template"); // has more inside
      }
      const made = apply(createHTMLDocument, implementation, [""]);
      apply(replaceChildren, made, []);
      apply(replaceChildren, made, [apply(rootOf, parsed, [])]);
      return made;
    };
    delete DOMImplementation.prototype.createDocument;

    // What the browser itself puts into text that can be edited, when the person pastes or
    // drops something: HTML too, and the visual may have said what is copied or dragged. All
    // of that comes with a `dataTransfer`, so `contenteditable` takes only what is typed. An
    // `<input>` or a `<textarea>` gets plain text, which comes without one.
    const kindOf = getter(InputEvent, "inputType");
    const transferOf = getter(InputEvent, "dataTransfer");
    const { preventDefault } = Event.prototype;
    const PLAIN = { __proto__: null, insertText: 1, insertLineBreak: 1, insertParagraph: 1, insertCompositionText: 1, insertFromComposition: 1, insertReplacementText: 1, insertFromPaste: 1, insertFromDrop: 1, historyUndo: 1, historyRedo: 1 };
    addEventListener("beforeinput", (event) => {
      const kind = apply(kindOf, event, []);
      const plain = PLAIN[kind] || cut(kind, 0, 6) === "delete";
      if (!plain || apply(transferOf, event, [])) apply(preventDefault, event, []);
    }, true);

    // What connects by itself. Of `navigator` only plain facts about the browser stay: the
    // rest asks the person for something, or has the browser do something for the page, such
    // as fetching a picture for the sound that is playing.
    for (const name of Object.getOwnPropertyNames(self)) {
      if (/^(webkit|moz)?RTC|^XSLTProcessor$/.test(name)) delete self[name];
    }
    const FACTS = /^(constructor|app.*|product.*|vendor.*|platform|userAgent|languages?|hardwareConcurrency|maxTouchPoints|onLine)$/;
    for (const name of Object.getOwnPropertyNames(Navigator.prototype)) {
      if (!FACTS.test(name)) delete Navigator.prototype[name];
    }
  })();

  // ---- messages -------------------------------------------------------------------------

  const LOGS_A_SECOND = 50;
  const LONGEST = 2000;
  let port = null;
  /** To the page: over the port once there is one, which only this document holds. */
  const send = (type, payload) => {
    const message = { opsis: 1, type, payload };
    if (port) port.postMessage(message);
    else parent.postMessage(message, "*");
  };
  // Firefox has exceptions that are no `Error`: their message comes from the prototype.
  const isError = (value) => value instanceof Error || (typeof value?.message === "string" && !Object.hasOwn(value, "message"));
  const lineOf = (error) => `${!error.name || error.name === "Error" ? "" : `${error.name}: `}${error.message}`;
  /** Where it happened. Only Chromium's has the message in it too. */
  const stackOf = (error) => {
    const stack = typeof error.stack === "string" ? error.stack : "";
    return stack.includes(error.message) ? stack : `${lineOf(error)}\n${stack}`;
  };
  const textOf = (value) => {
    if (typeof value === "string") return value;
    if (isError(value)) return stackOf(value);
    try {
      return JSON.stringify(value) ?? String(value);
    } catch {
      return String(value);
    }
  };
  const describe = (error) => ({
    message: (isError(error) ? lineOf(error) : textOf(error)).slice(0, LONGEST),
    stack: (isError(error) ? stackOf(error) : "").slice(0, LONGEST),
  });

  let second = 0;
  let logged = 0;
  const log = (level, text) => {
    const now = Math.floor(performance.now() / 1000);
    if (now !== second) [second, logged] = [now, 0];
    logged += 1;
    if (logged < LOGS_A_SECOND) send("log", { level, message: text.slice(0, LONGEST) });
    else if (logged === LOGS_A_SECOND) send("log", { level: "warn", message: "More than 50 messages in a second: the rest are left out." });
  };

  // ---- what the visual is given --------------------------------------------------------

  const libraries = {};
  let tip; // the tooltip to show, at most once for each frame drawn
  let last = null; // what the visual said last of its tooltip
  let asked = 0; // the height asked for last
  const linesOf = (shown) => Array.from(shown?.items ?? [], (item) => ({ label: textOf(item.label ?? ""), value: textOf(item.value ?? "") }));
  const host = Object.freeze({
    select(selection) {
      send("select", selection ? { field: selection.field, values: Array.from(selection.values ?? []) } : null);
    },
    drill(grain) {
      send("drill", { grain });
    },
    tooltip(next) {
      const waiting = tip !== undefined;
      last = tip = next ?? null;
      if (waiting) return;
      requestAnimationFrame(() => {
        const shown = tip;
        tip = undefined;
        send("tooltip", shown && { x: shown.x, y: shown.y, items: linesOf(shown) });
      });
    },
    requestResize(height) {
      const wanted = Math.ceil(Number(height));
      if (wanted === asked) return;
      asked = wanted;
      send("resize", { height: wanted });
    },
    log(level, ...rest) {
      const known = level === "info" || level === "warn" || level === "error";
      log(known ? level : "info", (known ? rest : [level, ...rest]).map(textOf).join(" "));
    },
    lib(name) {
      if (!Object.hasOwn(libraries, name)) {
        throw new Error(`host.lib("${name}"): the manifest does not ask for it. Add "echarts@6" or "d3@7" to its "libraries".`);
      }
      return libraries[name];
    },
  });

  // ---- fingers -------------------------------------------------------------------------
  //
  // Visuals are written for a mouse: they show a tooltip for the mark that it is over, and hide
  // it when it leaves. A finger is over nothing until it touches, and leaves when it lifts. So
  // here a tap brings the pointer to its place, where it stays until the next one. A tap that
  // brings up a tooltip does no more than that, as in the charts of Opsis itself
  // (frontend/src/lib/fingers.ts): to the visual it is a press that came to nothing, like one
  // that turns into scrolling. The next tap on the same mark is a click.
  let down = false; // a finger is on the visual
  let lifted = false; // it was, and nothing has pointed at anything since
  let looked = false; // and that brought up a tooltip
  let resting = null; // the element that was tapped last
  let before = ""; // what the tooltip said as the finger came down
  const words = () => {
    const lines = linesOf(last);
    return lines.length > 0 ? JSON.stringify(lines) : "";
  };
  const isNews = () => words() !== "" && words() !== before;
  const isFinger = (event) => event.isTrusted && event.pointerType === "touch" && event.isPrimary;
  const tell = (element, type, { clientX, clientY, pointerId }, more) =>
    element.dispatchEvent(new PointerEvent(type, { bubbles: true, composed: true, clientX, clientY, pointerId, pointerType: "touch", isPrimary: true, ...more }));
  const stop = (event) => {
    event.preventDefault();
    event.stopImmediatePropagation();
  };
  // In the browser's order. It starts with this one, for a mouse as well.
  addEventListener("pointerover", (event) => {
    if (!event.isTrusted || down) return;
    lifted = false;
    if (resting && resting !== event.target) {
      const left = resting;
      tell(left, "pointerout", event, { relatedTarget: event.target });
      for (let each = left; each && !each.contains(event.target); each = each.parentElement) tell(each, "pointerleave", event, { bubbles: false });
    }
    resting = null;
    down = isFinger(event);
    before = words();
  }, true);
  addEventListener("pointerdown", (event) => {
    if (!isFinger(event)) lifted = false; // a mouse where the finger was
  }, true);
  addEventListener("pointercancel", (event) => {
    if (isFinger(event)) down = false; // it scrolls
  }, true);
  addEventListener("pointerup", (event) => {
    if (!isFinger(event) || !down) return;
    [down, lifted, resting] = [false, true, event.target];
    tell(resting, "pointermove", event);
    looked = isNews();
    if (!looked) return;
    stop(event);
    tell(event.target, "pointercancel", event);
  }, true);
  for (const type of ["pointerout", "pointerleave"]) {
    addEventListener(type, (event) => {
      if (lifted && isFinger(event)) stop(event);
    }, true);
  }
  // Also for a visual that hears only of a mouse: the browser moves one there after a tap. A
  // click with a key has no count.
  addEventListener("click", (event) => {
    if (event.isTrusted && event.detail > 0 && lifted && (looked || isNews())) stop(event);
  }, true);

  // ---- the visual ----------------------------------------------------------------------

  let create = null;
  let visual = null;
  let state = { data: null, config: {}, context: {} };
  let wanted = 0; // the newest update asked for, and not drawn yet
  let busy = false;
  let over = false;

  const fail = (error) => {
    if (over) return;
    over = true;
    send("error", describe(error));
  };

  /** The theme as CSS variables, and a body of exactly the size the visual is told. */
  const dress = ({ theme, mode, size }) => {
    const { style } = document.documentElement;
    style.colorScheme = mode;
    for (const [name, value] of Object.entries(theme)) {
      if (typeof value === "string") style.setProperty(`--opsis-${name.replace(/[A-Z]/g, (letter) => `-${letter.toLowerCase()}`)}`, value);
    }
    theme.palette.forEach((colour, index) => style.setProperty(`--opsis-palette-${index + 1}`, colour));
    document.body.style.width = `${size.width}px`;
    document.body.style.height = `${size.height}px`;
  };

  /** One update at a time, and then only the newest of those that came meanwhile. */
  const draw = async () => {
    if (busy || over) return;
    busy = true;
    try {
      while (wanted && !over) {
        const id = wanted;
        wanted = 0;
        dress(state.context);
        if (!visual) {
          visual = await create(host);
          if (typeof visual?.update !== "function") throw new Error("create(host) must return an object with update(data, config, context) and destroy().");
        }
        // Its own copy each time: a visual may sort what it is given.
        const { data, config, context } = structuredClone(state);
        await visual.update(data, config, context);
        send("rendered", { id });
      }
    } catch (error) {
      fail(error);
    } finally {
      busy = false;
    }
  };

  const receive = ({ data: message }) => {
    if (message?.opsis !== 1) return;
    if (message.type === "update") {
      const { id, data, config, context } = message.payload;
      // A part that is missing has not changed.
      state = { data: data ?? state.data, config: config ?? state.config, context: { ...state.context, ...context } };
      wanted = id;
      void draw();
    } else if (message.type === "destroy") {
      over = true;
      visual?.destroy?.();
    }
  };

  addEventListener("message", (event) => {
    if (event.source !== parent || port || event.data?.opsis !== 1 || event.data.type !== "init") return;
    port = event.ports[0];
    port.onmessage = receive;
  });

  // An error nobody caught: with nothing drawn the visual has failed. Otherwise it carries
  // on, and the playground shows the error.
  const uncaught = (error) => {
    if (port && document.body.childElementCount > 0) log("error", textOf(error));
    else fail(error);
  };
  addEventListener("error", (event) => uncaught(event.error ?? event.message));
  addEventListener("unhandledrejection", (event) => uncaught(event.reason));
  // For the person who tries the package out: what it attempted, and the browser refused.
  addEventListener("securitypolicyviolation", (event) => {
    log("warn", `Refused by the sandbox (${event.effectiveDirective}): ${event.blockedURI || "an address"}`);
  });

  const load = async (code, name) => {
    const address = URL.createObjectURL(new Blob([code, `\n//# sourceURL=${name}`], { type: "text/javascript" }));
    try {
      return await import(address);
    } finally {
      URL.revokeObjectURL(address);
    }
  };

  (async () => {
    if (self.origin !== "null") throw new Error("This page only runs in the sandbox of an Opsis dashboard.");
    for (const [name, code] of Object.entries(pack.libraries)) {
      await load(code, name);
      libraries[name] = self[name]; // both are written to put themselves there
      delete self[name];
    }
    const module = await load(pack.code, pack.entry);
    if (typeof module.create !== "function") throw new Error(`${pack.entry} must export a function called create.`);
    create = module.create;
    send("ready", null);
  })().catch(fail);
})();
