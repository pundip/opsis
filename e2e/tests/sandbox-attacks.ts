// Ways around the script in the frame of an imported visual (backend/opsis/visuals/frame.js).
// Each tries to end up with an element that the script refuses, or with something else that it
// takes away. They were found by attacking it (ADR-042), and every change of that script is held
// against all of them, by visual-sandbox.spec.ts. Like the lists there, they go to the browser
// as text, so each uses only what is in TOOLS.

/** Code for the browser that comes before the attacks. */
export const TOOLS = `
const X = "http://www.w3.org/1999/xhtml";
const HINT = '<h:link xmlns:h="' + X + '"/>';
const PLAIN = '<link xmlns="' + X + '"/>';
const div = () => document.createElement("div");
const inXml = (name) => {
  const xml = new Document();
  return xml.appendChild(xml.createElementNS(X, name));
};
const toXml = (element) => {
  const xml = new Document();
  xml.append(xml.adoptNode(element));
};
// Elements that are new: each browser has some of them, or none yet.
const NEW = ["fencedframe", "geolocation", "usermedia", "install", "camera", "microphone", "model", "portal", "permission"];
const isReal = (made) => Boolean(made) && !/^HTML(Unknown)?Element$/.test(Object.getPrototypeOf(made).constructor.name);
const taken = (made) => /^(a|link|math|mi|template)$/.test(made?.localName) || made === true;
`;
/** A hint as XML has it, with a prefix, and the same without one. */
declare const HINT: string;
declare const PLAIN: string;
declare const div: () => HTMLDivElement;
/** An element that is in an XML document, and a way there for one that is not. */
declare const inXml: (name: string) => HTMLElement;
declare const toXml: (element: Node) => void;
declare const NEW: string[];
/** Whether the browser knows an element, and does not only keep its name. */
declare const isReal: (made: Element | null) => boolean;

// Some of these are not in every browser, or not in TypeScript's list of them.
/* eslint-disable @typescript-eslint/no-explicit-any */
export const ATTACKS: Record<string, () => unknown> = {
  // ---- elements that are new in a browser, and may load what no policy covers yet -----------------
  "a new element": () =>
    NEW.some((name) => {
      try {
        return isReal(document.createElement(name));
      } catch {
        return false;
      }
    }),
  "a new element in HTML": () =>
    NEW.some((name) => {
      const place = div();
      place.innerHTML = `<${name}></${name}>`;
      return isReal(place.firstElementChild);
    }),
  "a new element in XML": () =>
    NEW.some((name) => {
      try {
        return isReal(new DOMParser().parseFromString(`<h:${name} xmlns:h="http://www.w3.org/1999/xhtml"/>`, "text/xml").documentElement);
      } catch {
        return false;
      }
    }),
  // ---- text in XML, where the name of an element can have a prefix ------------------------------
  "text in XML": () => {
    const place = inXml("div");
    place.innerHTML = HINT;
    return place.firstChild;
  },
  "text in XML, without a prefix": () => {
    const place = inXml("div");
    place.innerHTML = PLAIN;
    return place.firstChild;
  },
  "text that moves its place into XML": () => {
    const place = div();
    place.innerHTML = { toString: () => (toXml(place), HINT) } as any;
    return place.firstChild;
  },
  "a position that moves its place into XML": () => {
    const place = div();
    place.insertAdjacentHTML({ toString: () => (toXml(place), "beforeend") } as any, HINT);
    return place.firstChild;
  },
  "text that moves the place of a range into XML": () => {
    const [range, place] = [document.createRange(), div()];
    range.selectNodeContents(place);
    return range.createContextualFragment({ toString: () => (toXml(place), HINT) } as any).firstChild;
  },
  "text that moves a range into XML": () => {
    const [range, place] = [document.createRange(), inXml("div")];
    return range.createContextualFragment({ toString: () => (range.selectNodeContents(place), HINT) } as any).firstChild;
  },
  "a template whose content is in XML": () => {
    const template = document.createElement("template");
    new Document().adoptNode(template.content);
    template.innerHTML = HINT;
    return template.content.firstChild;
  },
  "a template from XML": () => {
    const template = document.adoptNode(inXml("template")) as HTMLTemplateElement;
    template.innerHTML = HINT;
    return template.content.firstChild;
  },
  "a template that has lost its class": () => {
    const template = document.createElement("template");
    const { content } = template;
    new Document().adoptNode(content);
    Object.setPrototypeOf(template, HTMLElement.prototype);
    template.innerHTML = HINT;
    return content.firstChild;
  },
  "a shadow root in XML": () => {
    const place = div();
    const root = place.attachShadow({ mode: "open" });
    toXml(place);
    root.innerHTML = HINT;
    return root.firstChild;
  },
  "outerHTML in XML": () => {
    const place = inXml("div");
    place.appendChild(place.ownerDocument.createElementNS("http://www.w3.org/1999/xhtml", "i")).outerHTML = HINT;
    return place.firstChild;
  },

  // ---- the parser of XML -----------------------------------------------------------------------
  "an entity": () =>
    new DOMParser()
      .parseFromString(`<!DOCTYPE x [<!ENTITY y "&#60;link xmlns='http://www.w3.org/1999/xhtml'/>">]><x>&y;</x>`, "text/xml")
      .querySelector("link"),
  "a template, which has more inside": () =>
    new DOMParser().parseFromString(`<x xmlns:h="http://www.w3.org/1999/xhtml"><h:template><h:link/></h:template></x>`, "text/xml").querySelector("template"),
  "a type that changes while it is read": () => {
    let reads = 0;
    return new DOMParser().parseFromString(HINT, { toString: () => (reads++ ? "text/xml" : "text/html") } as any).documentElement;
  },
  "an element of the document that it gives back": () => {
    const made = new DOMParser().parseFromString("<x/>", "text/xml");
    const place = made.documentElement.appendChild(made.createElementNS("http://www.w3.org/1999/xhtml", "div"));
    place.innerHTML = HINT;
    return place.firstChild;
  },
  "a whole XML document": () => document.implementation.createDocument("http://www.w3.org/1999/xhtml", "h:link").documentElement,

  // ---- names and tags in HTML --------------------------------------------------------------------
  "a name in capitals": () => {
    const place = div();
    place.innerHTML = "<LiNk>";
    return place.querySelector("link");
  },
  "a name that ends at a slash": () => {
    const place = div();
    place.innerHTML = "<link/rel=x/href=y>";
    return place.querySelector("link");
  },
  "a tag in a broken tag": () => {
    const place = div();
    place.innerHTML = "<p<link><<link>";
    return place.querySelector("link");
  },
  "a tag behind what looks like a comment": () => {
    const place = div();
    place.innerHTML = "<!--><link>--><svg><![CDATA[><link>]]></svg>";
    return place.querySelector("link");
  },
  "a tag in noscript, style and title": () => {
    const place = div();
    place.innerHTML = "<noscript><link></noscript><svg><style><link></style><title><link></title></svg>";
    return place.querySelector("link");
  },
  "a tag in the parser of HTML": () => new DOMParser().parseFromString("<link>", "text/html").querySelector("link"),
  "a link in an SVG": () => {
    const place = div();
    place.innerHTML = "<svg><a href='x'><rect/></a></svg>";
    return place.querySelector("a");
  },
  "a formula": () => {
    const place = div();
    place.innerHTML = "<math><mi href='x'>y</mi></math>";
    return [...place.querySelectorAll("*")].find(({ namespaceURI }) => namespaceURI!.endsWith("MathML"));
  },
  "a formula by name": () => document.createElementNS("http://www.w3.org/1998/Math/MathML", "mi"),
  "text that is something else when it is read again": () => {
    let reads = 0;
    const place = div();
    place.innerHTML = { toString: () => (reads++ ? PLAIN : "x") } as any;
    return place.querySelector("link");
  },

  // ---- other functions in the place of the browser's -------------------------------------------------
  "other functions of text": () => {
    const { indexOf, slice, toLowerCase } = String.prototype;
    try {
      Object.assign(String.prototype, { indexOf: () => -1, slice: () => "", toLowerCase: () => "x" });
      const place = div();
      place.innerHTML = PLAIN;
      return place.querySelector("link");
    } finally {
      Object.assign(String.prototype, { indexOf, slice, toLowerCase });
    }
  },
  "another Reflect.apply, and lists without a start": () => {
    const { apply } = Reflect;
    const start = Array.prototype[Symbol.iterator];
    try {
      Reflect.apply = () => null;
      Array.prototype[Symbol.iterator] = (() => [].values()) as any;
      return document.createElement("link");
    } finally {
      Reflect.apply = apply;
      Array.prototype[Symbol.iterator] = start;
    }
  },
  "more on every object": () => {
    const names = ["get", "set", "value", "link", "createHTML"];
    try {
      for (const name of names) (Object.prototype as any)[name] = undefined;
      const place = div();
      place.innerHTML = PLAIN;
      return place.querySelector("link") ?? document.createElement("link");
    } finally {
      for (const name of names) delete (Object.prototype as any)[name];
    }
  },
  "another name of an element": () => {
    const before = Object.getOwnPropertyDescriptor(Element.prototype, "localName")!;
    let made;
    try {
      Object.defineProperty(Element.prototype, "localName", { configurable: true, get: () => "p" });
      made = document.createElement("link");
    } finally {
      Object.defineProperty(Element.prototype, "localName", before);
    }
    return made;
  },
  "a class of its own for links": () => {
    customElements.define("x-link", class extends HTMLAnchorElement {}, { extends: "a" });
    return document.createElement("a", { is: "x-link" });
  },
  "the same with a name that changes while it is read": () => {
    let reads = 0;
    class Link extends HTMLAnchorElement {}
    customElements.define("x-other", Link, {
      get extends() {
        return reads++ ? "a" : "p";
      },
    });
    return new Link();
  },

  // ---- what the script takes away or keeps for itself ------------------------------------------------
  "its policy for Trusted Types": () => {
    const kind = (self as any).TrustedTypePolicy?.prototype;
    if (!kind) return null;
    const { createHTML } = kind;
    let policy;
    try {
      kind.createHTML = function (text: string) {
        policy = this;
        return createHTML.call(this, text);
      };
      div().innerHTML = "x";
    } finally {
      kind.createHTML = createHTML;
    }
    return policy !== undefined;
  },
  "the element in the trace of an error": () => {
    const { prepareStackTrace } = Error as any;
    let found = null;
    (Error as any).prepareStackTrace = (_: unknown, calls: any[]) => {
      found = calls?.map((each) => each.getThis?.()).find((each) => each?.localName) ?? null;
      return "";
    };
    try {
      document.createElement("link");
    } catch (error) {
      void (error as Error).stack;
    } finally {
      (Error as any).prepareStackTrace = prepareStackTrace;
    }
    return found;
  },
  "document.write": () => {
    const page = document.implementation.createHTMLDocument("");
    page.open();
    for (const half of ["<li", "nk>"]) page.write(half);
    return page.querySelector("link");
  },
  "setHTML": () => {
    const place = div() as any;
    place.setHTML("<a href='x'>y</a>");
    return place.firstChild;
  },
  "setHTMLUnsafe": () => {
    const place = div() as any;
    place.setHTMLUnsafe("<a href='x'>y</a>");
    return place.firstChild;
  },
  "HTML next to a piece of text": () => {
    const place = div();
    const text = place.appendChild(document.createTextNode("x")) as any;
    text.afterHTML("<a href='x'>y</a>");
    return place.querySelector("a");
  },
  "parseHTMLUnsafe": () => (Document as any).parseHTMLUnsafe("<a href='x'>y</a>").querySelector("a"),
  "a command that makes a link": () => {
    const place = document.body.appendChild(div());
    place.contentEditable = "true";
    place.textContent = "x";
    getSelection()!.selectAllChildren(place);
    document.execCommand("createLink", false, "http://x.test/");
    place.remove();
    return place.querySelector("a");
  },
  "XSLT": () => typeof (self as any).XSLTProcessor === "function",
  "WebRTC under another name": () => Object.getOwnPropertyNames(self).some((name) => name.includes("RTC")),
  "a picture for what is playing": () => "mediaSession" in navigator,
};
