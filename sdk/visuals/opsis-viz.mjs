#!/usr/bin/env node
// Checks Opsis visual packages (.opsisviz) and makes them:
//
//   npx opsis-viz validate my-visual.opsisviz     (or a folder)
//   npx opsis-viz pack my-visual/
//
// Needs Node 18 or later and nothing else. The checks are those Opsis makes when a package
// is uploaded (backend/opsis/visuals/package.py), from the same rules: the files in spec/
// beside this one. tests/cases.json holds both to the same answers.
import { existsSync, readFileSync, readdirSync, realpathSync, statSync, writeFileSync } from "node:fs";
import { basename, dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { deflateRawSync, inflateRawSync } from "node:zlib";

const HERE = dirname(fileURLToPath(import.meta.url));
const spec = (name) => JSON.parse(readFileSync(join(HERE, "spec", name), "utf8"));
const SCHEMAS = Object.fromEntries(
  ["visual-manifest.schema.json", "visual-package.schema.json", "visual-data.schema.json"].map((name) => [name, spec(name)]),
);
const RULES = spec("visual-package.rules.json");
const { limits: LIMITS } = RULES;

const MANIFEST = "manifest.json";
// The files a manifest names, and the key it names each one under.
const NAMED = ["entry", "style", "icon", "sampleData"];
const NUMBERS = ["integer", "float", "decimal"];

const quoted = (value) => `'${value}'`;
const size = (bytes) => (bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${Math.round(bytes / 1024)} kB`);

/** Something so wrong that there is nothing more to check. */
class Unreadable extends Error {
  constructor(path, message) {
    super(message);
    this.problem = { path, message };
  }
}

// ---- zip files ------------------------------------------------------------------------------

const TABLE = Uint32Array.from({ length: 256 }, (_, index) => {
  let value = index;
  for (let bit = 0; bit < 8; bit += 1) value = value & 1 ? (value >>> 1) ^ 0xedb88320 : value >>> 1;
  return value;
});
const crc32 = (data) => {
  let value = 0xffffffff;
  for (const byte of data) value = TABLE[(value ^ byte) & 0xff] ^ (value >>> 8);
  return (value ^ 0xffffffff) >>> 0;
};

/** A zip file with these files in it: a Map of names and contents. */
export function zip(files) {
  const local = [];
  const central = [];
  let offset = 0;
  for (const [name, content] of files) {
    const title = Buffer.from(name, "utf8");
    const packed = deflateRawSync(content, { level: 9 });
    const about = Buffer.alloc(26);
    about.writeUInt16LE(20, 0); // the version that can read it
    about.writeUInt16LE(0x0800, 2); // names are UTF-8
    about.writeUInt16LE(8, 4); // deflate
    about.writeUInt16LE(0, 6); // no time and a fixed day, so the same files make the same zip
    about.writeUInt16LE(0x21, 8);
    about.writeUInt32LE(crc32(content), 10);
    about.writeUInt32LE(packed.length, 14);
    about.writeUInt32LE(content.length, 18);
    about.writeUInt16LE(title.length, 22);
    local.push(Buffer.from("PK\x03\x04", "latin1"), about, title, packed);
    const rest = Buffer.alloc(14);
    rest.writeUInt32LE(offset, 10);
    central.push(Buffer.from("PK\x01\x02\x14\x00", "latin1"), about, rest, title);
    offset += 30 + title.length + packed.length;
  }
  const directory = Buffer.concat(central);
  const end = Buffer.alloc(22);
  end.write("PK\x05\x06", "latin1");
  end.writeUInt16LE(files.size, 8);
  end.writeUInt16LE(files.size, 10);
  end.writeUInt32LE(directory.length, 12);
  end.writeUInt32LE(offset, 16);
  return Buffer.concat([...local, directory, end]);
}

/** The entries a zip lists at its end. */
function entriesOf(data) {
  const end = data.lastIndexOf("PK\x05\x06", undefined, "latin1");
  if (end < 0) throw new Error("no end");
  const count = data.readUInt16LE(end + 10);
  // Something may come before the zip: then every place in it is further on.
  const start = end - data.readUInt32LE(end + 12);
  const shift = start - data.readUInt32LE(end + 16);
  const entries = [];
  for (let index = 0, at = start; index < count; index += 1) {
    if (data.readUInt32LE(at) !== 0x02014b50) throw new Error("no entry");
    const [nameLength, extraLength, noteLength] = [28, 30, 32].map((place) => data.readUInt16LE(at + place));
    entries.push({
      name: data.toString(data.readUInt16LE(at + 8) & 0x800 ? "utf8" : "latin1", at + 46, at + 46 + nameLength),
      encrypted: Boolean(data.readUInt16LE(at + 8) & 1),
      method: data.readUInt16LE(at + 10),
      crc: data.readUInt32LE(at + 16),
      packed: data.readUInt32LE(at + 20),
      place: data.readUInt32LE(at + 42) + shift,
    });
    at += 46 + nameLength + extraLength + noteLength;
  }
  return entries;
}

/** The files of a package by their own names. They lie side by side, or together in one
 * folder, as some programs pack them. */
function named(entries) {
  let found = entries
    .filter(({ name }) => !name.endsWith("/"))
    .map((entry) => ({ entry, parts: entry.name.replaceAll("\\", "/").split("/") }))
    .filter(({ parts }) => !parts.some((part) => RULES.ignored.includes(part)));
  if (found.length > LIMITS.files) {
    throw new Unreadable("", `The package has ${found.length} files. The most is ${LIMITS.files}: put the code in one file.`);
  }
  const folders = new Set(found.filter(({ parts }) => parts.length > 1).map(({ parts }) => parts[0]));
  if (folders.size === 1 && found.every(({ parts }) => parts.length > 1)) {
    found = found.map(({ entry, parts }) => ({ entry, parts: parts.slice(1) }));
  }
  const files = new Map();
  for (const { entry, parts } of found) {
    const name = parts.join("/");
    if (parts.length > 1) throw new Unreadable(name, "The file is in a folder. Put every file at the top of the zip.");
    if (!new RegExp(RULES.fileName).test(name)) {
      throw new Unreadable(name, "Use only letters, digits, dots, dashes and underscores in file names.");
    }
    if ([...files.keys()].some((other) => other.toLowerCase() === name.toLowerCase())) {
      throw new Unreadable(name, "The zip has two files of this name.");
    }
    files.set(name, entry);
  }
  return files;
}

function unzip(data) {
  if (data.length > LIMITS.zipBytes) {
    throw new Unreadable("", `The package is ${size(data.length)}. The most is ${size(LIMITS.zipBytes)}.`);
  }
  try {
    const files = new Map();
    let left = LIMITS.unpackedBytes;
    for (const [name, { encrypted, method, crc, packed, place }] of named(entriesOf(data))) {
      if (encrypted) throw new Unreadable(name, "The file is encrypted. Make the zip without one.");
      if (method !== 0 && method !== 8) {
        throw new Unreadable(name, "The file is packed in a way Opsis does not read. Use an ordinary zip.");
      }
      if (data.readUInt32LE(place) !== 0x04034b50) throw new Error("no file");
      const start = place + 30 + data.readUInt16LE(place + 26) + data.readUInt16LE(place + 28);
      const raw = data.subarray(start, start + packed);
      let content = raw;
      if (method === 8) {
        try {
          content = inflateRawSync(raw, { maxOutputLength: left + 1 });
        } catch (error) {
          if (error.code !== "ERR_BUFFER_TOO_LARGE") throw error;
          content = { length: Infinity };
        }
      }
      left -= content.length;
      if (left < 0) throw new Unreadable("", `Unpacked, the files come to more than ${size(LIMITS.unpackedBytes)}.`);
      if (crc32(content) !== crc) throw new Error("damaged");
      files.set(name, content);
    }
    return files;
  } catch (error) {
    if (error instanceof Unreadable) throw error;
    throw new Unreadable("", "This is not a package: the file is not a zip, or it is damaged.");
  }
}

// ---- schemas ------------------------------------------------------------------------------

const isObject = (value) => typeof value === "object" && value !== null && !Array.isArray(value);
const TYPES = {
  object: isObject,
  array: Array.isArray,
  string: (value) => typeof value === "string",
  number: (value) => typeof value === "number",
  integer: (value) => Number.isInteger(value),
  boolean: (value) => typeof value === "boolean",
  null: (value) => value === null,
};
const canonical = (value) =>
  JSON.stringify(value, (_, part) => (isObject(part) ? Object.fromEntries(Object.entries(part).sort(([a], [b]) => (a < b ? -1 : 1))) : part));
const short = (value) => {
  const text = JSON.stringify(value);
  return text.length > 80 ? `${text.slice(0, 80)}...` : text;
};

/** What is wrong with a value, by a JSON Schema: the keywords that the files in spec/ and
 * the options of a visual use. `root` has what "#/..." points into. */
function problemsOf(schema, value, { root = schema, path = "", colours = false } = {}) {
  const found = [];
  const wrong = (message) => found.push({ path: path || "/", message });
  const into = (part, next, key, top = root) => found.push(...problemsOf(part, next, { root: top, path: key === undefined ? path : `${path}/${key}`, colours }));
  if (schema.$ref !== undefined) {
    if (schema.$ref.startsWith("#/")) {
      into(schema.$ref.slice(2).split("/").reduce((part, name) => part[name], root), value);
    } else {
      into(SCHEMAS[schema.$ref], value, undefined, SCHEMAS[schema.$ref]);
    }
  }
  for (const part of schema.allOf ?? []) into(part, value);
  if (schema.if && problemsOf(schema.if, value, { root }).length === 0) into(schema.then ?? {}, value);
  if (schema.not && problemsOf(schema.not, value, { root }).length === 0) wrong(`${quoted(path.split("/").at(-1))} is not something that can be here.`);

  const types = [schema.type ?? []].flat();
  if (types.length > 0 && !types.some((type) => TYPES[type](value))) wrong(`${short(value)} is not ${types.map((type) => (/^[aeio]/.test(type) ? `an ${type}` : `a ${type}`)).join(" or ")}.`);
  if (schema.enum && !schema.enum.some((one) => canonical(one) === canonical(value))) wrong(`${short(value)} is not one of: ${schema.enum.map(short).join(", ")}.`);
  if ("const" in schema && canonical(schema.const) !== canonical(value)) wrong(`It must be ${short(schema.const)}.`);

  if (typeof value === "string") {
    const length = [...value].length;
    if (length < (schema.minLength ?? 0)) wrong("It is too short.");
    if (length > (schema.maxLength ?? Infinity)) wrong(`It has ${length} characters. The most is ${schema.maxLength}.`);
    if (schema.pattern && !new RegExp(schema.pattern).test(value)) wrong(`${short(value)} does not match ${schema.pattern}`);
    if (colours && schema.format === "color" && !/^#[0-9A-Fa-f]{6}$/.test(value)) wrong(`${short(value)} is not a colour written as #rrggbb.`);
  }
  if (typeof value === "number") {
    if (value < (schema.minimum ?? -Infinity)) wrong(`${value} is less than the least, ${schema.minimum}.`);
    if (value > (schema.maximum ?? Infinity)) wrong(`${value} is more than the most, ${schema.maximum}.`);
    if (value <= (schema.exclusiveMinimum ?? -Infinity)) wrong(`${value} must be more than ${schema.exclusiveMinimum}.`);
    if (value >= (schema.exclusiveMaximum ?? Infinity)) wrong(`${value} must be less than ${schema.exclusiveMaximum}.`);
    const times = value / (schema.multipleOf ?? value);
    if (schema.multipleOf && Math.abs(times - Math.round(times)) > 1e-9) wrong(`${value} is not a multiple of ${schema.multipleOf}.`);
  }
  if (Array.isArray(value)) {
    if (value.length < (schema.minItems ?? 0)) wrong(`It has ${value.length} entries. The least is ${schema.minItems}.`);
    if (value.length > (schema.maxItems ?? Infinity)) wrong(`It has ${value.length} entries. The most is ${schema.maxItems}.`);
    if (schema.uniqueItems && new Set(value.map(canonical)).size < value.length) wrong("An entry is there twice.");
    if (schema.items) value.forEach((entry, index) => into(schema.items, entry, index));
  }
  if (isObject(value)) {
    const names = Object.keys(value);
    const { properties = {}, additionalProperties: others = true } = schema;
    for (const name of schema.required ?? []) if (!Object.hasOwn(value, name)) wrong(`${quoted(name)} is required, and is not there.`);
    if (names.length > (schema.maxProperties ?? Infinity)) wrong(`It has ${names.length} entries. The most is ${schema.maxProperties}.`);
    for (const name of names) {
      if (schema.propertyNames) for (const { message } of problemsOf(schema.propertyNames, name, { root })) wrong(`The name ${message}`);
      if (Object.hasOwn(properties, name)) into(properties[name], value[name], name);
      else if (others === false) wrong(`${quoted(name)} is not something that can be here.`);
      else if (isObject(others)) into(others, value[name], name);
    }
  }
  return found;
}

// ---- the checks -----------------------------------------------------------------------------

const text = (content) => new TextDecoder("utf-8", { fatal: true }).decode(content);

function json(files, name) {
  let source;
  try {
    source = text(files.get(name));
  } catch {
    throw new Unreadable(name, "The file is not UTF-8 text.");
  }
  try {
    const found = JSON.parse(source);
    // Half a character, or a zero one, could be neither stored nor shown.
    JSON.stringify(found, (key, value) => {
      for (const part of [key, value]) {
        if (typeof part === "string" && /\p{Surrogate}/u.test(part)) throw new Error("it has half a character in it");
        if (typeof part === "string" && part.includes("\u0000")) throw new Error("it has a zero character in it");
      }
      return value;
    });
    return found;
  } catch (error) {
    throw new Unreadable(name, `The file is not valid JSON: ${error.message}.`);
  }
}

/** Check a package: the bytes of a zip, or a Map of names and contents (a folder). Without
 * problems Opsis takes it. Warnings are for a person to look at. */
export function check(source) {
  const problems = [];
  const warnings = [];
  const wrong = (path, message) => void problems.push({ path, message });
  const look = (path, message) => void warnings.push({ path, message });
  let manifest = null;
  let files = new Map();
  try {
    files = source instanceof Map ? source : unzip(source);
    if (!files.has(MANIFEST)) throw new Unreadable(MANIFEST, "The package has no manifest.json, which describes the visual.");
    if (files.get(MANIFEST).length > LIMITS.manifestBytes) throw new Unreadable(MANIFEST, `The file is larger than ${size(LIMITS.manifestBytes)}.`);
    manifest = json(files, MANIFEST);
  } catch (error) {
    if (!(error instanceof Unreadable)) throw error;
    return { manifest, files, problems: [error.problem], warnings };
  }
  for (const { path, message } of problemsOf(SCHEMAS["visual-package.schema.json"], manifest)) wrong(`${MANIFEST}#${path}`, message);
  // The checks below take a manifest that is right.
  if (problems.length > 0) return { manifest, files, problems, warnings };

  if (RULES.reservedIds.includes(manifest.id)) {
    wrong(`${MANIFEST}#/id`, `${quoted(manifest.id)} is a visual that Opsis has built in. Use another id, for example ${quoted(`my_${manifest.id}`)}.`);
  }
  if (!RULES.sdkVersions.includes(manifest.sdkVersion)) {
    wrong(`${MANIFEST}#/sdkVersion`, `The package is written for SDK ${manifest.sdkVersion}. This Opsis has SDK ${RULES.sdkVersions.join(" and ")}.`);
  }
  for (const [name, option] of Object.entries(manifest.configSchema.properties)) {
    for (const { message } of problemsOf(option, option.default, { colours: true })) {
      wrong(`${MANIFEST}#/configSchema/properties/${name}/default`, `The default does not fit the option: ${message}`);
    }
  }
  for (const key of NAMED) {
    if (key in manifest && !files.has(manifest[key])) wrong(`${MANIFEST}#/${key}`, `There is no file ${quoted(manifest[key])} in the package.`);
  }
  for (const name of files.keys()) {
    if (name === MANIFEST || NAMED.some((key) => manifest[key] === name)) continue;
    const kind = name.includes(".") ? name.split(".").at(-1).toLowerCase() : "txt";
    if (RULES.scripts.includes(kind)) wrong(name, `A package has one file of code, its \`entry\`: put this code in ${manifest.entry}.`);
    else if (!RULES.expected.includes(kind)) look(name, "Opsis does not use this file.");
  }
  if (problems.length === 0) checkNamed(manifest, files, wrong, look);
  return { manifest, files, problems, warnings };
}

function checkNamed(manifest, files, wrong, look) {
  for (const key of ["entry", "style"]) {
    const name = manifest[key];
    if (name === undefined) continue;
    let code;
    try {
      code = text(files.get(name));
    } catch {
      wrong(name, "The file is not UTF-8 text.");
      continue;
    }
    for (const { find, what, why } of RULES.scan[key]) {
      const [first, ...more] = code.matchAll(new RegExp(find, "g"));
      if (!first) continue;
      // Where the code begins, not the line break before it.
      const at = first.index + first[0].length - first[0].trimStart().length;
      const line = code.slice(0, at).split("\n").length;
      look(`${name}:${line}`, `It uses ${what}${more.length > 0 ? ` (${more.length + 1} times)` : ""}: ${why}.`);
    }
    if (key === "entry" && !new RegExp(RULES.exportsCreate).test(code)) look(name, "No `export function create(host)` was found, which Opsis calls.");
  }
  const { icon, sampleData: sample } = manifest;
  if (icon !== undefined) {
    const image = files.get(icon);
    if (image.length > LIMITS.iconBytes) wrong(icon, `The icon is ${size(image.length)}. The most is ${size(LIMITS.iconBytes)}.`);
    else if (icon.endsWith(".png") && image.toString("latin1", 0, 8) !== "\x89PNG\r\n\x1a\n") wrong(icon, "The icon is not a PNG image.");
    else if (icon.endsWith(".svg") && !image.includes("<svg")) wrong(icon, "The icon is not an SVG image.");
  }
  if (sample !== undefined) {
    const bytes = files.get(sample).length;
    if (bytes > LIMITS.sampleBytes) wrong(sample, `The sample data is ${size(bytes)}. The most is ${size(LIMITS.sampleBytes)}.`);
    else checkSample(manifest, files, wrong, look);
  }
}

/** Sample data as Opsis would give it: the right shape, each role filled as the manifest
 * asks, and values of each field's type. */
function checkSample(manifest, files, wrong, look) {
  const name = manifest.sampleData;
  let data;
  try {
    data = json(files, name);
  } catch (error) {
    return wrong(error.problem.path, error.problem.message);
  }
  const shape = problemsOf(SCHEMAS["visual-data.schema.json"], data);
  for (const { path, message } of shape.slice(0, 20)) wrong(`${name}#${path}`, message);
  if (shape.length > 0) return undefined;
  const { fields, columns } = data;
  const all = [...columns, ...(data.highlight ?? [])];
  const rows = all.length > 0 ? Math.min(...all.map((values) => values.length)) : 0;
  for (const part of ["columns", "highlight"]) {
    if (!data[part]) continue;
    const sizes = data[part].map((values) => values.length);
    if (sizes.length !== fields.length) {
      return wrong(`${name}#/${part}`, `There are ${fields.length} fields and ${sizes.length} columns. Each field needs one.`);
    }
    if (sizes.some((size) => size !== rows)) {
      look(`${name}#/${part}`, `All columns should have the same number of values, and they have ${sizes.join(", ")}. Opsis uses the first ${rows} of each.`);
    }
  }
  if ((data.rowCount ?? rows) !== rows) look(`${name}#/rowCount`, `It says ${data.rowCount}, and there are ${rows} rows.`);
  const roles = new Map(Object.entries(manifest.roles));
  for (const role of new Set(fields.map((field) => field.role))) {
    if (!roles.has(role)) wrong(`${name}#/fields`, `The manifest has no role ${quoted(role)}. Its roles: ${[...roles.keys()].join(", ") || "none"}.`);
  }
  for (const [role, { min, max }] of roles) {
    const count = fields.filter((field) => field.role === role).length;
    if (count < min || count > max) wrong(`${name}#/fields`, `The role ${quoted(role)} takes ${min} to ${max} field(s), and has ${count}.`);
  }
  fields.forEach(({ role, type }, index) => {
    const rule = roles.get(role);
    if (!rule) return;
    const kind = NUMBERS.includes(type) ? "number" : type === "date" || type === "timestamp" ? "time" : type;
    if (rule.kind === "measure" && kind !== "number") wrong(`${name}#/fields/${index}/type`, "A measure is an integer, a float or a decimal.");
    if (rule.kind !== "measure" && rule.types?.length > 0 && !rule.types.includes(kind)) {
      wrong(`${name}#/fields/${index}/type`, `The role ${quoted(role)} takes ${rule.types.join(" or ")}.`);
    }
    const row = columns[index].findIndex((value) => value !== null && !fits(value, type));
    if (row >= 0) {
      wrong(
        `${name}#/columns/${index}/${row}`,
        `${short(columns[index][row])} is not a value of the type ${type}${type === "date" ? ": write a day as 2026-03-31." : "."}${kind === "number" ? " Numbers are not in quotes." : ""}`,
      );
    }
  });
  return undefined;
}

function fits(value, type) {
  if (NUMBERS.includes(type)) return typeof value === "number" && (type !== "integer" || Number.isInteger(value));
  if (type === "boolean") return typeof value === "boolean";
  if (typeof value !== "string") return false;
  if (type === "date") return /^\d{4}-\d{2}-\d{2}$/.test(value);
  if (type === "timestamp") return /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(value);
  return true;
}

// ---- the command ------------------------------------------------------------------------------

/** The files of a folder, as its package would have them. */
export function folder(path) {
  const entries = readdirSync(path, { withFileTypes: true }).filter(
    ({ name }) => !name.startsWith(".") && !RULES.ignored.includes(name) && !name.endsWith(".opsisviz"),
  );
  const inside = entries.find((entry) => entry.isDirectory());
  if (inside) throw new Unreadable(inside.name, "This is a folder. A package has none: put every file beside manifest.json.");
  return new Map(entries.map(({ name }) => [name, readFileSync(join(path, name))]));
}

const USAGE = `Checks Opsis visual packages, and makes them.

  opsis-viz validate <package.opsisviz or folder>
  opsis-viz pack <folder> [package.opsisviz]
`;

function say({ manifest, problems, warnings }) {
  const list = (title, entries) => {
    if (entries.length > 0) console.log(`${title}\n${entries.map(({ path, message }) => `  ${path ? `${path}: ` : ""}${message}`).join("\n")}\n`);
  };
  list("Problems, which Opsis refuses the package for:", problems);
  list("To look at, which Opsis says too and takes the package:", warnings);
  if (problems.length === 0) console.log(`${manifest.name} ${manifest.version} (${manifest.id}) is a package that Opsis takes.`);
}

function main([command, source, target]) {
  if (!["validate", "pack"].includes(command) || !source || !existsSync(source)) {
    console.error(source && !existsSync(source) ? `There is no ${source}.\n` : USAGE);
    return 2;
  }
  const isFolder = statSync(source).isDirectory();
  if (command === "pack" && !isFolder) {
    console.error("pack takes a folder: the one with manifest.json in it.\n");
    return 2;
  }
  let result;
  try {
    result = check(isFolder ? folder(source) : readFileSync(source));
    // A folder is also held to what only a zip can be: its size, and the names in it.
    if (isFolder && result.problems.length === 0) result = check(zip(result.files));
  } catch (error) {
    if (!(error instanceof Unreadable)) throw error;
    result = { problems: [error.problem], warnings: [] };
  }
  say(result);
  if (result.problems.length > 0) return 1;
  if (command === "pack") {
    const file = target ?? `${result.manifest.id}-${result.manifest.version}.opsisviz`;
    const made = zip(result.files);
    writeFileSync(file, made);
    console.log(`Made ${basename(file)} (${size(made.length)}).`);
  }
  return 0;
}

if (process.argv[1] && realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) process.exitCode = main(process.argv.slice(2));
