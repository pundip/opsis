import { describe, expect, it } from "vitest";
import { filesInAnswer, zipOf } from "./packageFiles";

const answer = `Here is the visual. First the manifest:

\`\`\`json manifest.json
{ "id": "acme_dots" }
\`\`\`

**visual.js**

\`\`\`javascript
export function create(host) {
  const text = \`a \${1}\`;

  return { update() {}, destroy() {} };
}
\`\`\`

### \`sample.json\`:
~~~
{ "fields": [] }
~~~

To try it, run:
\`\`\`
npx opsis-viz validate .
\`\`\`
`;

describe("filesInAnswer", () => {
  it("finds the files by the name beside the block or above it", () => {
    const { files, unfinished } = filesInAnswer(answer.replaceAll("\n", "\r\n"));
    expect([...files.keys()]).toEqual(["manifest.json", "visual.js", "sample.json"]);
    expect(files.get("manifest.json")).toBe('{ "id": "acme_dots" }\n');
    expect(files.get("visual.js")).toBe(
      "export function create(host) {\n  const text = `a ${1}`;\n\n  return { update() {}, destroy() {} };\n}\n",
    );
    expect(unfinished).toBeNull();
  });

  it("takes the last of two with one name, and a longer fence around a shorter one", () => {
    const { files } = filesInAnswer("```js visual.js\nold\n```\nCorrected:\n```js visual.js\nnew\n```\n````md README.md\n```js\ncode\n```\n````");
    expect(files.get("visual.js")).toBe("new\n");
    expect(files.get("README.md")).toBe("```js\ncode\n```\n");
  });

  it("says which file an answer stops in", () => {
    const { files, unfinished } = filesInAnswer("```json manifest.json\n{}\n```\n```js visual.js\nexport function");
    expect([...files.keys()]).toEqual(["manifest.json"]);
    expect(unfinished).toBe("visual.js");
  });

  it("finds a name that is in a block of its own, as small models write it", () => {
    // Both in one answer, as Gemma 4 gave it.
    const { files, unfinished } = filesInAnswer(
      "```json\nmanifest.json\n```\n```json\n{}\n```\n\n```javascript\n```visual.js\n```\nexport function create() {\n}\n```\n\n```json\nsample.json\n```\nSome rows:\n```json\n[]\n```",
    );
    expect(Object.fromEntries(files)).toEqual({ "manifest.json": "{}\n", "visual.js": "export function create() {\n}\n", "sample.json": "[]\n" });
    expect(unfinished).toBeNull();
    const cut = filesInAnswer("```json manifest.json\n{}\n```\n```js\nvisual.js\n```\nexport function");
    expect([[...cut.files.keys()], cut.unfinished]).toEqual([["manifest.json"], "visual.js"]);
  });

  it("finds a name in the first line of the block, and on a second line that begins one", () => {
    const { files } = filesInAnswer("```json\n// manifest.json\n{}\n```\n```css\n/* style.css */\np {}\n```\n```visual.js\n```js\nlet a;\n```\n```svg\n<!-- File: icon.svg -->\n<svg/>\n```");
    expect(Object.fromEntries(files)).toEqual({ "manifest.json": "{}\n", "style.css": "p {}\n", "visual.js": "let a;\n", "icon.svg": "<svg/>\n" });
  });

  it("is not misled by a list of files, or by a name in the text", () => {
    const { files, unfinished } = filesInAnswer(
      "The package has ```manifest.json``` and two more:\n```\nmanifest.json\nvisual.js\nsample.json\n```\n```json manifest.json\n{}\n```\nPut `manifest.json` and the rest side by side:\n```\n├── manifest.json\n└── visual.js\n```\nThe entry is\n```\nmanifest.json\n```\nThat is all.",
    );
    expect(Object.fromEntries(files)).toEqual({ "manifest.json": "{}\n" });
    expect(unfinished).toBeNull();
  });

  it("finds nothing in plain text", () => {
    expect(filesInAnswer("Sorry, I cannot do that.").files.size).toBe(0);
    expect(filesInAnswer("```\ncode without a name\n```").files.size).toBe(0);
  });
});

it("makes a zip that the kit's command reads, and so Opsis", async () => {
  const kit = new URL("../../../sdk/visuals/opsis-viz.mjs", import.meta.url).href;
  const { check } = (await import(/* @vite-ignore */ kit)) as { check: (zip: Uint8Array) => { files: Map<string, Uint8Array>; problems: { message: string }[] } };
  const contents = { "manifest.json": '{"id": "ünï"}', "empty.txt": "", "visual.js": "x".repeat(70_000) };
  const files = new Map(Object.entries(contents).map(([name, text]) => [name, new TextEncoder().encode(text)]));
  const { Buffer } = await import("node:buffer");
  const read = check(Buffer.from(await zipOf(files).arrayBuffer()));
  expect(Object.fromEntries([...read.files].map(([name, content]) => [name, new TextDecoder().decode(content)]))).toEqual(contents);
  // It is a zip, and no package: what is missing is in the manifest.
  expect(read.problems.length).toBeGreaterThan(0);
  expect(read.problems.every(({ message }) => !message.includes("zip"))).toBe(true);
});
