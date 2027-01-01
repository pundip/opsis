// The command finds in each shared case what Opsis itself finds
// (backend/tests/test_visual_package.py has the same cases), and makes zips that both read.
// Run with `npm run test:scripts`.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { check, folder, zip } from "./opsis-viz.mjs";

const here = (path) => fileURLToPath(new URL(path, import.meta.url));
const { base, cases } = JSON.parse(readFileSync(here("tests/cases.json"), "utf8"));

const content = (value) => {
  if (typeof value === "string") return Buffer.from(value);
  if (value.repeat && value.times) return Buffer.from(value.repeat.repeat(value.times));
  return Buffer.from(JSON.stringify(value));
};
function filesOf({ manifest = {}, files = {}, folder: inside }) {
  const about = Object.fromEntries(Object.entries({ ...base["manifest.json"], ...manifest }).filter(([, value]) => value !== null));
  const all = Object.entries({ ...base, "manifest.json": about, ...files }).filter(([, value]) => value !== null);
  return new Map(all.map(([name, value]) => [inside ? `${inside}/${name}` : name, content(value)]));
}
const places = (found) => [...new Set(found.map(({ path }) => path))].sort();

for (const example of cases) {
  test(`case: ${example.name}`, () => {
    const { problems, warnings } = check(zip(filesOf(example)));
    const all = JSON.stringify([problems, warnings], null, 1);
    assert.deepEqual(places(problems), [...new Set(example.problems ?? [])].sort(), all);
    assert.deepEqual(places(warnings), [...new Set(example.warnings ?? [])].sort(), all);
    for (const words of example.says ?? []) assert.ok([...problems, ...warnings].some(({ message }) => message.includes(words)), `${words}: ${all}`);
  });
}

test("zips that are damaged or odd are refused", () => {
  const good = zip(filesOf({}));
  const changed = (offset, value, signature) => {
    const made = Buffer.from(good);
    for (let at = made.indexOf(signature, 0, "latin1"); at >= 0; at = made.indexOf(signature, at + 4, "latin1")) made.writeUInt16LE(value, at + offset);
    return made;
  };
  const broken = Buffer.from(good);
  broken[30 + "manifest.json".length + 20] ^= 0xff; // in the contents of the first file
  for (const [data, words] of [
    [Buffer.from("hello"), "not a zip"],
    [Buffer.alloc(0), "not a zip"],
    [good.subarray(0, -40), "not a zip"],
    [broken, "damaged"],
    [zip(new Map()), "no manifest.json"],
    [changed(8, 1, "PK\x01\x02"), "encrypted"],
    [changed(10, 12, "PK\x01\x02"), "ordinary zip"],
    [Buffer.concat([good, Buffer.alloc(5 * 1024 * 1024)]), "The most is 5.0 MB"],
    [zip(new Map([...filesOf({}), ["../evil.js", Buffer.from("x")]])), "in a folder"],
    [zip(new Map([...filesOf({}), [".env", Buffer.from("x")]])), "letters, digits"],
  ]) {
    const { problems } = check(data);
    assert.equal(problems.length, 1, words);
    assert.ok(problems[0].message.includes(words), `${words}: ${problems[0].message}`);
  }
  // Something before the zip, as in a file that unpacks itself, does no harm.
  assert.deepEqual(check(Buffer.concat([Buffer.from("before"), good])).problems, []);
});

test("the same files make the same zip", () => {
  assert.deepEqual(zip(filesOf({})), zip(filesOf({})));
});

test("the command checks and packs", () => {
  const command = (...args) => {
    const { status, stdout, stderr } = spawnSync(process.execPath, [here("opsis-viz.mjs"), ...args], { encoding: "utf8" });
    return { status, said: stdout + stderr };
  };
  const place = mkdtempSync(join(tmpdir(), "opsis-viz-"));
  try {
    for (const [name, data] of filesOf({})) writeFileSync(join(place, name), data);
    assert.match(command("validate", place).said, /Test bars 1\.0\.0 \(test_bars\) is a package that Opsis takes\./);
    const made = join(place, "made.opsisviz");
    const packed = command("pack", place, made);
    assert.equal(packed.status, 0, packed.said);
    assert.equal(command("validate", made).status, 0);
    writeFileSync(join(place, "helpers.js"), "x");
    const refused = command("validate", place);
    assert.equal(refused.status, 1);
    assert.match(refused.said, /helpers\.js: A package has one file of code/);
    assert.equal(command("validate", join(place, "nothing")).status, 2);
    assert.match(command().said, /opsis-viz validate/);
    assert.equal(command("pack", made).status, 2);
  } finally {
    rmSync(place, { recursive: true });
  }
});

test("the kit has the schemas and the rules that Opsis has", () => {
  for (const name of readdirSync(here("spec"))) {
    const [ours, theirs] = [here(`spec/${name}`), here(`../../spec/${name}`)].map((path) => readFileSync(path, "utf8").replaceAll("\r\n", "\n"));
    assert.equal(ours, theirs, `Copy spec/${name} to sdk/visuals/spec/.`);
  }
});

test("no visual that Opsis has built in can be replaced", () => {
  const { reservedIds } = JSON.parse(readFileSync(here("spec/visual-package.rules.json"), "utf8"));
  const builtIn = readdirSync(here("../../frontend/src/visuals"), { withFileTypes: true })
    .filter((entry) => entry.isDirectory() && entry.name !== "sandbox")
    .map(({ name }) => name);
  assert.deepEqual(reservedIds, [...builtIn, "slicer"].sort());
});

test("every example is a package that Opsis takes, and its file has what its folder has", () => {
  const names = readdirSync(here("examples"), { withFileTypes: true }).filter((entry) => entry.isDirectory());
  for (const path of [...names.map(({ name }) => `examples/${name}`), "template"]) {
    const { problems, warnings, manifest, files } = check(folder(here(path)));
    assert.deepEqual([problems, warnings], [[], []], path);
    if (path === "template") continue;
    const packed = check(readFileSync(here(`${path}-${manifest.version}.opsisviz`)));
    const same = ([name, data]) => [name, data.toString("latin1").replaceAll("\r\n", "\n")];
    assert.deepEqual([...packed.files].map(same), [...files].map(same), `Run: npx opsis-viz pack sdk/visuals/${path} sdk/visuals/${path}-${manifest.version}.opsisviz`);
  }
});

test("the prompt has the template in it, word for word, and one line to replace", () => {
  const text = (path) => readFileSync(here(path), "utf8").replaceAll("\r\n", "\n");
  const prompt = text("AUTHORING_PROMPT.md");
  for (const [kind, name] of [["json", "manifest.json"], ["js", "visual.js"], ["json", "sample.json"]]) {
    const block = `\n\`\`\`${kind} ${name}\n${text(`template/${name}`).trimEnd()}\n\`\`\`\n`;
    assert.ok(prompt.includes(block), `Copy template/${name} to its code block in AUTHORING_PROMPT.md.`);
  }
  assert.equal(prompt.match(/^\(Replace this line.*\)$/gm)?.length, 1);
});
