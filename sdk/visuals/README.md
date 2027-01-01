# Opsis visual SDK 1.0

How to make a visual for Opsis outside Opsis: by hand, or by giving an AI a prompt. A visual
comes as one file, a **package** (`.opsisviz`). An admin imports it under **Visuals**, tries it
out, and installs it. Nothing in Opsis is changed or rebuilt for it.

| In this folder | |
|---|---|
| [`AUTHORING_PROMPT.md`](AUTHORING_PROMPT.md) | The prompt for an AI. It stands on its own: nothing else has to go with it. |
| [`template/`](template/) | A small, complete visual to start from. |
| [`examples/candlestick/`](examples/candlestick/) | A candlestick chart, as a folder and as a package, with [made-up share prices](#the-candlestick-example) to use it with. |
| [`opsis-visual.d.ts`](opsis-visual.d.ts) | The TypeScript types. |
| [`opsis-viz.mjs`](opsis-viz.mjs) | The command `npx opsis-viz`, which checks a package and makes one. |
| [`spec/`](spec/) | The JSON Schemas, the limits, and what the check looks for in the code. |

## Making one

**With an AI.** In Opsis, open **Visuals**, describe the visual and press **Copy the prompt**
(or take `AUTHORING_PROMPT.md` and put your description at its end). Give it to any AI. Back
in Opsis, import what it makes: a package, the separate files, or its whole answer, pasted.
Opsis says what is wrong in words the AI can act on, and **Copy for the AI** copies them.

**By hand.** Copy `template/`, change it, and from the Opsis repository:

```
npx opsis-viz validate path/to/your-folder
npx opsis-viz pack path/to/your-folder
```

This needs Node 18 or later, and nothing to install. Anywhere else, run
`node path/to/sdk/visuals/opsis-viz.mjs` instead. `validate` also takes a package.

Either way, the **playground** comes next: the visual with its sample data or your own, in any
size, light and dark, with its options, with things selected in it and elsewhere, and with a
list of what it says and what the sandbox refused. Installing is a button there.

## The package

A zip file with these files side by side, in no folder (or all of them in one):

| File | |
|---|---|
| `manifest.json` | Required. Says what the visual is, and names the other files. |
| The entry, such as `visual.js` | Required. The code: one ES module, with everything it needs in it. |
| A style sheet | Optional. Works inside the visual only. |
| An icon | Optional. SVG or PNG. |
| Sample data | Optional, and worth having: the playground shows it at once. |
| `README.md`, a licence | Optional. The playground shows the first. |

| Limit | |
|---|---|
| The package | 5 MB, and 15 MB unpacked |
| Files | 20 |
| `manifest.json` | 200 kB |
| Sample data | 1 MB |
| Icon | 50 kB |

## The manifest

```json
{
  "id": "acme_dots",
  "name": "Dots",
  "version": "1.0.0",
  "author": "Acme",
  "description": "A dot for each value.",
  "sdkVersion": "1.0",
  "entry": "visual.js",
  "roles": { "category": { "kind": "dimension", "min": 1, "max": 1, "label": "Category" } },
  "configSchema": { "type": "object", "additionalProperties": false, "properties": {} },
  "capabilities": ["crossFilter"]
}
```

| Key | |
|---|---|
| `id` | Required. Lower-case letters, digits and underscores, at most 32. Start it with a short name of your own, and never change it: it is how a new version is known to be one. |
| `name`, `description` | Required. What people see in the editor: at most 60 and 300 characters. |
| `version` | Required. Three numbers, `1.4.0`. An installed version never changes, so each change needs a higher one. |
| `author` | Required. |
| `sdkVersion` | Required. `1.0`. |
| `entry` | Required. The name of the code file, `.js` or `.mjs`. |
| `roles` | Required. What fields it takes: see below. `{}` for a visual without data. |
| `configSchema` | Required. Its options: see below. |
| `style`, `icon`, `sampleData` | The names of those files. |
| `licence` | For example `MIT`. |
| `libraries` | `"echarts@6"`, `"d3@7"`: Opsis has these, so the package need not. |
| `capabilities` | What it can do with the rest of the dashboard: see below. |
| `aiHints` | For the assistant: when to choose this visual, and its limits. At most 600 characters. |
| `defaultSize`, `minSize` | `{ "w": 6, "h": 6 }`, in cells of the page's grid: 12 across, each 40 pixels high. |

### Roles

A role is a place for fields. The editor shows one well for each, in this order, and the
visual gets no data before every role has its `min`.

```json
"roles": {
  "date": { "kind": "dimension", "min": 1, "max": 1, "types": ["time"], "label": "Date" },
  "amount": { "kind": "measure", "min": 1, "max": 3, "label": "Amounts" }
}
```

`kind` is `dimension` (something to group by: text, a date, a yes or no), `measure` (a number
worked out from many rows) or `any`. `types` limits a dimension to `string`, `number`,
`boolean` or `time`. Names begin with a lower-case letter and have letters, digits and `_`; a label
has at most 40 characters.

### Options

`configSchema` is a JSON Schema, limited to what the options panel shows. Every option needs
a `title` and a `default`, so the visual always gets a value.

| Option | Schema |
|---|---|
| Text | `{ "type": "string", "title": "...", "default": "" }`, perhaps with `minLength` and `maxLength` |
| A choice | `{ "type": "string", "enum": ["left", "right"], "title": "...", "default": "left" }` |
| A colour | `{ "type": "string", "format": "color", "title": "...", "default": "#2a78d6" }` |
| A number | `{ "type": "number", "title": "...", "default": 1 }` or `"integer"`, perhaps with `minimum`, `maximum`, `exclusiveMinimum`, `exclusiveMaximum`, `multipleOf` or `enum` |
| Yes or no | `{ "type": "boolean", "title": "...", "default": true }` |
| A list | `{ "type": "array", "items": { "type": "integer", "minimum": 2 }, "maxItems": 4, "title": "...", "default": [20] }`, perhaps with `minItems` and `uniqueItems` |

The entries of a list are text, numbers, yes or no, or small objects of those (`"type":
"object"`, `"additionalProperties": false` and `properties`). Any option may have a
`description`. Nothing else of JSON Schema can be used.

### Capabilities

| | |
|---|---|
| `crossFilter` | It calls `host.select`, which filters the rest of the dashboard. |
| `highlight` | It shows `data.highlight`: what is selected elsewhere, as a part of each mark. Without this, a selection elsewhere filters its rows. |
| `drill` | The reader can group its date by another period, above the visual or through `host.drill`. |
| `resize` | It calls `host.requestResize`, for a visual that can be taller than its tile. |

## The code

```js
/** @type {import("./opsis-visual").Create} */
export function create(host) {
  // Once: make what stays.
  return {
    update(data, config, context) {
      // Each time something changes: draw.
    },
    destroy() {
      // The tile goes away.
    },
  };
}
```

- It is one ES module that exports `create`. What it needs of other modules is bundled into
  it, or comes from `host.lib`.
- It draws in `document.body`, which has exactly the size in `context.size` and no margin.
- **`update` gets everything each time**, and draws all of it again. What it is given is its
  own to change.
- It may return a promise. Opsis waits for it, and never calls `update` again meanwhile: of
  the changes that come, the visual gets only the last.
- Each drawing has **5 seconds**. So does starting.

### `data`

```json
{
  "fields": [
    { "name": "gifts.fund", "label": "Fund", "type": "string", "role": "category" },
    { "name": "gifts.total", "label": "Total", "type": "decimal", "role": "value", "format": "currency_aud" }
  ],
  "columns": [["Library", "Sport", null], [1200.5, 300, 75]],
  "rowCount": 3,
  "truncated": false,
  "highlight": null
}
```

- `fields` has one entry for each field that is bound, in the order of the roles. Find a field
  by its `role`: a role can have several, and one that is not required may have none.
- `columns[i][row]` is the value of `fields[i]` in a row. Any value may be `null`.
- There is at least one row. When a filter leaves none, Opsis says so in the tile itself, and
  does not call `update`. Only a visual without roles gets no fields and no rows.
- `type` is `string`, `integer`, `float`, `decimal`, `boolean`, `date` (`"2026-03-31"`) or
  `timestamp` (`"2026-03-31T14:30:00"`).
- `format` says how to show a number: `currency_aud` (or another currency), `percent` (0.25 is
  25%), or a name of the model's own. Without one, it is a plain number.
- `grain` is there for a date grouped by period: `day`, `week`, `month`, `quarter`, `year`,
  `fiscal_month`, `fiscal_quarter` or `fiscal_year`. The value is then the period's first day.
- **Rows are in the order of the item**, which may be none. When the order matters, sort.
- `truncated`: there were more rows than the item's limit, 1,000 unless someone raises it, and
  10,000 at most. Say so in the visual when it would mislead.
- `highlight`: see [Selections](#selections).

Sample data has this shape too, and may leave out `rowCount`, `truncated` and `highlight`.

### `config`

The options, one value for each in `configSchema`.

### `context`

| | |
|---|---|
| `theme` | The colours: `palette` (for series, to be used in order), `other`, `surface` (behind the visual), `ink`, `inkSecondary` and `muted` (text), `grid` and `axis` (lines), `good` and `bad`, and `font`. Each is a CSS variable too: `--opsis-ink-secondary`, `--opsis-palette-1`. |
| `mode` | `light` or `dark`. The theme has the right colours already. |
| `size` | `{ width, height }`, in pixels. |
| `locale` | For `Intl`, such as `en-AU`. |
| `calendar` | `timezone`, `weekStart`, `fiscalYearStartMonth` (7 is July) and `fiscalYearLabel`: `fy_end_year` calls the year to June 2026 FY2026, `year_span` calls it 2025-26. |
| `selection` | What is selected in this visual: `{ field, values }`, or `null`. |
| `canSelect` | Whether selecting does anything here. The dashboard may have it off. |

### `host`

| | |
|---|---|
| `select({ field, values })` | Select values of one field, by its `name`. `select(null)` selects nothing. |
| `drill(grain)` | Group the date by another period. |
| `tooltip({ x, y, items })` | Show a tooltip at a place in the visual: at most 20 lines of `{ label, value }`, text only. `tooltip(null)` hides it. Opsis draws it, so the edge of the tile does not cut it off. |
| `requestResize(height)` | Ask for a height. The tile scrolls when it has less. |
| `log(level, ...values)` | Say something in the playground: `info`, `warn` or `error`. |
| `lib(name)` | `echarts` or `d3`, when the manifest asks for it in `libraries`. |

### On a phone

A visual that is written for a mouse works with fingers too:

- **A tap** brings the pointer to its place, and it stays there until the next one: the visual
  gets a `pointermove`, and a `pointerleave` only when something else is tapped.
- **The first tap shows, the second selects**, as in the charts of Opsis itself. When a tap brings
  up a tooltip through `host.tooltip`, that is all it does: the visual gets a `pointercancel`
  and no click. The next tap on the same mark is a click.
- **Sliding** a finger scrolls the page. A visual that should follow it sets `touch-action: pan-y`
  on its element, and then gets each `pointermove`.

A tile on a phone is about 340 pixels wide. Fingers need more room than a mouse: about 40 pixels
for something to tap. `matchMedia("(pointer: coarse)").matches` is true when they are used.

### Selections

- `select` changes nothing by itself. What is selected comes back in `context.selection` with
  the next `update`: draw from that, or the visual and the dashboard will disagree.
- Only dimensions can be selected, with values that are in the data, and at most 1,000 of
  them. Not `null`, and not a date that is grouped by period.
- A click on what is selected already should let it go: `select(null)`.
- With `highlight`, a selection elsewhere leaves the rows as they are, and `data.highlight` has
  the same columns again with the selected part of each measure: `data.highlight[i][row]` is 300
  of the 1,200 in `data.columns[i][row]`. `null` is none. Draw the whole in `theme.other` and
  the part in its colour.

## The sandbox

Every tile runs its visual in an iframe of its own, with `sandbox="allow-scripts"` and
nothing more. The browser refuses, whatever the code tries:

- **the network**: `fetch`, images, fonts, styles and scripts from an address, sockets, WebRTC,
  beacons. Images and fonts must be in the package, as `data:` addresses;
- **links**, and other elements that make a browser connect to a server by themselves: `<a>`,
  `<area>`, `<link>`, `<meta>`, `<iframe>`, `<frame>`, `<object>`, `<embed>` and MathML, and
  elements that browsers have only begun to get, such as `<model>` and `<fencedframe>`. Making
  one is an error, and in HTML that is made from text its tag becomes text. For something to
  click, use a `<button>`;
- **Opsis around it**: the page, its cookies, and storage of any kind;
- **more code**: `eval`, `new Function`, workers, other frames, `import()` of an address.

What is refused is listed in the playground. The visual gets the rows of its own fields, after
row-level security, and can send them nowhere.

Elements can be made from text with `innerHTML`, `outerHTML`, `insertAdjacentHTML`,
`createContextualFragment` and `DOMParser` (for SVG too), and by nothing else: there is no
`document.write`, `execCommand` or `setHTML`. Put data into `textContent`. An element with
`contenteditable` takes only what is typed, and nothing that is pasted or dropped: use an
`<input>` or a `<textarea>`. Of `navigator` only facts about the browser are there, such as
`language`.

## When it goes wrong

A visual that throws, takes more than 5 seconds, leaves its page or sends more than 1,000
messages in a second is replaced by a message with **Reload** in its tile. The rest of the
dashboard carries on. An error in an event handler only goes to the log.

**An endless loop** is the one thing that not every browser can contain. Chrome and Edge, on a
computer, run each visual in a process of its own, and only its tile stops. Firefox and Safari
run it together with the page, which then freezes until the reader stops or closes it. Opsis
remembers that in the browser, and does not draw the visual by itself the next time. So look
at every loop whose step comes from the data: when all values are equal, the step of a scale
can be 0. An admin can switch a visual off under **Visuals**, where none is drawn.

## Versions

Versions are installed side by side, and a dashboard keeps the one it was made with. Installing
a newer one changes no dashboard: in the editor, **Use version 1.1.0** moves a visual to it,
with the fields and options that are still there. So keep the names of roles and options, and
give a new option a default that looks like before.

A version that a dashboard uses cannot be removed. It can be switched off, and its tiles then
say so.

## The candlestick example

[`examples/candlestick-1.0.0.opsisviz`](examples/candlestick-1.0.0.opsisviz) is ready to import,
and [`examples/candlestick/`](examples/candlestick/) is what is in it. It has nothing that your
own visual could not have.

To use it on a dashboard:

1. Upload [`stock-prices.csv`](examples/stock-prices.csv) under **Datasets**, as
   `stock_prices`: the daily prices of four made-up companies, from July 2025 to December 2026.
2. Import [`stock-prices.yml`](examples/stock-prices.yml) under **Model files**. It names the
   measures and shows them as money.
3. Import and install the package under **Visuals**.
4. On a new dashboard, add the candlestick chart. Its fields are Date (each value, no
   grouping), Open, High, Low, Close and Volume.
5. Add a slicer on Company, and choose one.

Click a candle, or drag over several, and the rest of the dashboard is filtered to those days.

## Changing the SDK

`npm run test:sdk` tests the command, the template and every example, and checks their types.
The command and Opsis itself are held to the same cases, in [`tests/cases.json`](tests/cases.json).
`spec/` here is a copy of four files in the repository's own [`spec/`](../../spec/), and the
prompt has the files of `template/` in it: the tests say when one of these has changed without
the other.
