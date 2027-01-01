// The files of a visual package, made into the one file that is uploaded: files chosen one
// by one, or the answer of an AI, which has each file in a code block. Tested in
// packageFiles.test.ts.

const NAME = /[A-Za-z0-9][\w.-]*\.(?:json|m?js|css|svg|md|txt)(?![\w.-])/;
/** A line with a file's name and nothing else, such as "// visual.js" or "**visual.js**". */
const TITLE = new RegExp(String.raw`^(?:\W|file(?:name)?\W)*(${NAME.source})\W*$`, "i");

interface Fence {
  mark: string;
  /** What follows on the line: a block's language, and the file's name. Only a first line has it. */
  about: string;
}

/** A line that begins or ends a code block. */
function fenceIn(line: string): Fence | null {
  const [, mark, about] = /^\s*(`{3,}|~{3,})\s*(.*)$/.exec(line) ?? [];
  if (!mark || (mark.startsWith("`") && about!.includes("`"))) return null;
  return { mark, about: about!.trim() };
}

export interface Answer {
  files: Map<string, string>;
  /** The file the answer stops in the middle of. */
  unfinished: string | null;
}

/** The files in an AI's answer. Each is in a code block, and its name is on the block's
 * first line (```json manifest.json), on the line after that, or in the line above the
 * block. Of a name that is there twice the last one counts: that is the corrected one.
 *
 * Small models also put the name into a block of its own, and then the file into the next
 * one, or right below with only a line that ends the block. */
export function filesInAnswer(answer: string): Answer {
  const files = new Map<string, string>();
  const lines = answer.split(/\r?\n/);
  const fences = lines.map(fenceIn);
  const next = (from: number, which: (fence: Fence) => boolean = () => true) =>
    fences.findIndex((fence, at) => at >= from && fence !== null && which(fence));
  const textIn = (from: number, to: number) => lines.slice(from, to).filter((line) => line.trim());
  const keep = (name: string, from: number, to: number) => files.set(name, `${lines.slice(from, to).join("\n")}\n`);
  let above = "";
  let alone: string | undefined; // the name that was all there was in the block before
  for (let at = 0; at < lines.length; at += 1) {
    const first = fences[at];
    if (!first) {
      if (lines[at]!.trim()) above = lines[at]!;
      continue;
    }
    let { about } = first;
    let from = at + 1;
    for (let second = fences[from]; second?.about && second.mark.startsWith(first.mark); second = fences[from]) {
      about += ` ${second.about}`;
      from += 1;
    }
    const title = TITLE.exec(lines[from] ?? "")?.[1];
    const name = NAME.exec(about)?.[0] ?? title ?? NAME.exec(above)?.[0] ?? alone;
    const end = next(from, (fence) => !fence.about && fence.mark.startsWith(first.mark));
    if (end < 0) return { files, unfinished: name ?? null };
    const inside = textIn(from, end);
    [above, alone, at] = ["", undefined, end];
    if (!name || (inside.length > 1 && inside.every((line) => TITLE.test(line)))) continue; // a list of files
    if (title) from += 1;
    if (textIn(from, end).length > 0) {
      keep(name, from, end);
      continue;
    }
    // Only the name. Right below is the file, when the next line of the kind ends a block.
    const stop = next(end + 1);
    const after = stop < 0 ? -1 : next(stop + 1);
    const begins = (place: number) => place >= 0 && fences[place]!.about !== "";
    const isBelow = textIn(end + 1, stop < 0 ? lines.length : stop).length > 0 && !begins(stop) && (after < 0 || begins(after));
    if (!isBelow) alone = name;
    else if (stop < 0) return { files, unfinished: files.has(name) ? null : name };
    else {
      keep(name, end + 1, stop);
      at = stop;
    }
  }
  return { files, unfinished: null };
}

const TABLE = Uint32Array.from({ length: 256 }, (_, index) => {
  let value = index;
  for (let bit = 0; bit < 8; bit += 1) value = value & 1 ? (value >>> 1) ^ 0xedb88320 : value >>> 1;
  return value;
});

function crc32(data: Uint8Array): number {
  let value = 0xffffffff;
  for (const byte of data) value = TABLE[(value ^ byte) & 0xff]! ^ (value >>> 8);
  return (value ^ 0xffffffff) >>> 0;
}

type Place = [at: number, bytes: 2 | 4, value: number];

function record(signature: number, length: number, places: Place[]): Uint8Array<ArrayBuffer> {
  const view = new DataView(new ArrayBuffer(length));
  view.setUint32(0, signature, true);
  for (const [at, bytes, value] of places) {
    if (bytes === 2) view.setUint16(at, value, true);
    else view.setUint32(at, value, true);
  }
  return new Uint8Array(view.buffer);
}

/** A zip file with these files in it, as they are: the server unpacks it at once. */
export function zipOf(files: Map<string, Uint8Array<ArrayBuffer>>): Blob {
  const local: Uint8Array<ArrayBuffer>[] = [];
  const central: Uint8Array<ArrayBuffer>[] = [];
  let offset = 0;
  for (const [name, content] of files) {
    const title = new TextEncoder().encode(name);
    const crc = crc32(content);
    // The same in both lists, two bytes further on in the second: the version that can read
    // it, names in UTF-8, a fixed day, and the sizes.
    const about = (shift: number): Place[] => [
      [4 + shift, 2, 20],
      [6 + shift, 2, 0x0800],
      [12 + shift, 2, 0x21],
      [14 + shift, 4, crc],
      [18 + shift, 4, content.length],
      [22 + shift, 4, content.length],
      [26 + shift, 2, title.length],
    ];
    local.push(record(0x04034b50, 30, about(0)), title, content);
    central.push(record(0x02014b50, 46, [[4, 2, 20], ...about(2), [42, 4, offset]]), title);
    offset += 30 + title.length + content.length;
  }
  const size = central.reduce((total, part) => total + part.length, 0);
  const end = record(0x06054b50, 22, [[8, 2, files.size], [10, 2, files.size], [12, 4, size], [16, 4, offset]]);
  return new Blob([...local, ...central, end], { type: "application/zip" });
}
