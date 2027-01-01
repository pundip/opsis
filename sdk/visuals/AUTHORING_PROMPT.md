# Make a visual for Opsis

You are going to write a visual for Opsis, a dashboard tool: a chart, or anything else that
shows data. What I want is described at the end. Give me a complete package that works as it
is: nobody will edit your code, and there is no build step.

## What to give me

- **If you can make files:** one zip file named after the id and the version, with the ending
  `.opsisviz`, for example `acme_dots-1.0.0.opsisviz`. The files are side by side in it, in no
  folder.
- **If you cannot:** every file in a code block of its own. The first line of the block has the
  language and then the file's name, and the file begins on the next line, as shown below. I
  paste your whole answer into Opsis, which reads the files out of it. So give every file
  complete, and put nothing else into code blocks.

````
```json manifest.json
{
  "id": "my_dots",
  ...
}
```

```js visual.js
export function create(host) {
  ...
}
```
````

If I come back with a problem, give me every file again, each one complete.

The files:

1. `manifest.json`: what the visual is, the fields it takes, its options.
2. `visual.js`: the code. One ES module in plain JavaScript that runs in a current browser as
   it is: no TypeScript, no JSX, no `import`.
3. `sample.json`: sample data, so that the visual can be seen at once.
4. Only if they help: `style.css` and `icon.svg` (simple, square, at most 50 kB).

## manifest.json

| Key | |
|---|---|
| `id` | Lower-case letters, digits and underscores, at most 32. Start with a short prefix, such as `my_`. |
| `name`, `description` | For people: at most 60 and 300 characters. |
| `version` | `"1.0.0"`. When I ask for a change, raise it. |
| `author` | A name. |
| `sdkVersion` | `"1.0"` |
| `entry`, `sampleData`, `style`, `icon` | The names of the files. Leave out the keys of files that are not there. |
| `roles` | The fields it takes. |
| `configSchema` | Its options. |
| `capabilities` | A list of what it does of `"crossFilter"`, `"highlight"`, `"drill"` and `"resize"`. |
| `libraries` | `["echarts@6"]` or `["d3@7"]`, only when the code uses one. |
| `aiHints` | For an AI that builds dashboards: when to choose this visual, which fields it needs, how many rows are good. At most 600 characters. |
| `defaultSize`, `minSize` | `{ "w": 6, "h": 6 }`, in cells of a grid that is 12 wide. A cell is about 90 by 40 pixels. |

No other keys are allowed.

**Roles.** Each is a place for fields, filled in by whoever makes the dashboard:
`"date": { "kind": "dimension", "min": 1, "max": 1, "types": ["time"], "label": "Date" }`.
`kind` is `"dimension"` (something to group by: text, a date, a yes or no), `"measure"` (a
number worked out from many rows) or `"any"`. `types` limits a dimension to some of `"string"`,
`"number"`, `"boolean"` and `"time"`. With `"min": 0` a role may stay empty, and the code must
work without it. Role names are letters, digits and `_`, and begin with a lower-case letter.

**Options.** `configSchema` is a JSON Schema, and only these forms are allowed. Each option
needs `title` and `default`, and may have a `description`.

```
{ "type": "object", "additionalProperties": false, "properties": {
  "note":    { "type": "string", "title": "Note", "default": "", "maxLength": 200 },
  "place":   { "type": "string", "enum": ["left", "right"], "title": "Place", "default": "left" },
  "colour":  { "type": "string", "format": "color", "title": "Colour", "default": "#2a78d6" },
  "gap":     { "type": "number", "minimum": 0, "maximum": 1, "title": "Gap", "default": 0.2 },
  "count":   { "type": "integer", "minimum": 1, "maximum": 50, "title": "How many", "default": 10 },
  "labels":  { "type": "boolean", "title": "Labels", "default": true },
  "periods": { "type": "array", "items": { "type": "integer", "minimum": 2 }, "maxItems": 4, "title": "Periods", "default": [20] }
} }
```

## visual.js

```
export function create(host) {
  // Once: make what stays.
  return {
    update(data, config, context) { /* Each time anything changes: draw all of it. */ },
    destroy() { /* The tile goes away. */ },
  };
}
```

Draw in `document.body`. It has exactly the size in `context.size`, no margin, and the right
background, text colour and font. Use `context.size`, not the window's. `update` is called first
with everything, and then again with everything whenever the rows, an option, the theme, the
size or the selection changes: dragging the tile's corner calls it many times a second. It may
be async. It has 5 seconds, and should take far less than a tenth of one.

**`data`**

```
{
  fields: [
    { name: "gifts.fund", label: "Fund", type: "string", role: "category" },
    { name: "gifts.total", label: "Total", type: "decimal", role: "value", format: "currency_aud" },
  ],
  columns: [["Library", "Sport", null], [1200.5, 300, 75]], // columns[i][row] belongs to fields[i]
  rowCount: 3,
  truncated: false, // true: there were more rows than the limit
  highlight: null,
}
```

- Find a field by its `role`. There is one entry for each bound field, in the order of the
  roles: a role with `"max": 3` has up to three, and an empty one has none.
- `data.columns` is a list of columns, not of rows. To sort or pick rows, work with their numbers:
  `const rows = Array.from({ length: data.rowCount }, (_, row) => row)`, then for example
  `rows.sort((a, b) => (amounts[b] ?? 0) - (amounts[a] ?? 0))`, and for each `names[row]` and
  `amounts[row]`, where `names` and `amounts` are two of the columns.
- `type` is `string`, `integer`, `float`, `decimal`, `boolean`, `date` (the text
  `"2026-03-31"`) or `timestamp` (`"2026-03-31T14:30:00"`). Numbers are numbers.
- A `date` has no time of day. `new Date("2026-03-31")` is midnight in UTC, which is the day before
  in some places: use `getUTCDay()` and the like, and `timeZone: "UTC"` with `Intl`.
- Any value can be `null`. A measure can be negative.
- There is at least one row: without any, Opsis says so itself and does not call `update`.
  (A visual with no roles gets no fields and no rows.)
- The rows come in any order. Sort them yourself when the order matters, as along a time axis.
- There are 1,000 rows at most, unless someone raises that, and then up to 10,000. For more
  than a few thousand marks use a canvas.
- `grain` is there on a date that is grouped: `day`, `week`, `month`, `quarter`, `year`,
  `fiscal_month`, `fiscal_quarter` or `fiscal_year`. The value is the period's first day.
- `format` is `currency_aud` (or another currency), `percent` (0.25 is 25%), a name you may
  ignore, or missing.

**`config`** has a value for every option.

**`context`**

- `theme`: colours as `#rrggbb`: `palette` (a list, for series, to be used in order), `other`
  (what is left over, and marks in the background), `surface` (behind the visual), `ink`,
  `inkSecondary` and `muted` (text, from strong to weak), `grid` and `axis` (lines), `good` and
  `bad` (only for good and bad), and `font`. In CSS: `var(--opsis-ink-secondary)`,
  `var(--opsis-palette-1)`.
- `mode`: `"light"` or `"dark"`. The theme has the right colours for it already.
- `size`: `{ width, height }` in pixels.
- `locale`, for `Intl`.
- `calendar`: `timezone`, `weekStart` (`"monday"` or `"sunday"`), `fiscalYearStartMonth` (7 is
  July) and `fiscalYearLabel`.
- `selection`: what is selected in this visual, `{ field, values }`, or `null`.
- `canSelect`: whether selecting does anything on this dashboard.

**`host`**

- `host.select({ field, values })` selects values of a dimension, by the field's `name`, and the
  rest of the dashboard is filtered to them. `host.select(null)` selects nothing. Needs
  `"crossFilter"`.
- `host.tooltip({ x, y, items: [{ label, value }] })` shows a tooltip at a place in the visual,
  and `host.tooltip(null)` hides it. It is text only. Use this, and no tooltip of your own or of
  a library: the edge of the tile would cut that off.
- `host.requestResize(height)` asks for a height in pixels, and the tile scrolls when it has
  less. Needs `"resize"`.
- `host.drill(grain)` groups the date by another period. Needs `"drill"`. You rarely need it:
  with `"drill"` the tile has a list for this already.
- `host.log("info" | "warn" | "error", ...values)` says something to whoever tries it out.
- `host.lib("echarts")` or `host.lib("d3")`: that library, when `libraries` asks for it.

## Rules

1. **It runs in a sandbox.** There is no network at all: no `fetch`, no images, fonts, styles or
   scripts from an address. No cookies and no storage. No `eval`, workers or iframes. No links:
   for something to click, use a `<button>`, not an `<a>`. No way to the page around it.
   Anything of the kind fails.
2. **Selecting.** With `"crossFilter"`, a click on a mark selects it, and a click on what is
   selected already lets it go with `host.select(null)`. Do not remember the selection: what is
   selected comes back in `context.selection` with the next update, so draw from that, for
   example with the other marks faded. Only values of dimensions can be selected, exactly as
   they are in `columns` (the text of a date, not a `Date` made of it), at most 1,000, and neither
   `null` nor a date that has a `grain`. When `context.canSelect` is false, marks should not look
   as if they could be clicked.
3. **Highlighting.** With `"highlight"`, `data.highlight` is `null`, or has the same columns
   once more, with the part of each measure that is selected in another visual:
   `data.highlight[i][row]` is the part of `data.columns[i][row]`, and `null` is none. Draw the
   whole in `theme.other`, and the part on top in its own colour. Without this capability the
   rows are filtered instead, which is often the better choice.
4. **Any size.** A tile can be 200 by 120 pixels or 1,200 by 800. Leave things out when there is
   no room: a legend first, then the labels of an axis. Cut long text off with an ellipsis.
   Nothing may overlap or be cut in half. Phones are used too, where a tap is a `pointermove`
   that shows your tooltip, and a second tap on the same mark is the click: you need nothing
   for that. When `matchMedia("(pointer: coarse)").matches`, what can be tapped is 40 pixels high.
5. **Light and dark.** Every colour comes from `context.theme` or from an option.
6. **Data is text.** Use `textContent`, never `innerHTML` with a value from the data.
7. **Everyone can read it.** Colour is never the only sign. What can be clicked can be reached
   with the keyboard (a `<button>` is the easiest way) and shows its focus. A drawing has
   `role="img"` and an `aria-label` that says what it shows.
8. **Good charts.** Thin lines and marks, and faint grid lines. Text in the ink colours, never in
   the colour of a series. A bar starts at zero. One scale for the values, not two. A legend
   as soon as there are two series. Numbers as their `format` says, and round numbers on an
   axis. No title: the tile has one.
9. **Say what is odd.** When `data.truncated` would mislead, or rows had to be left out, say so
   in small text in the visual.
10. **Every loop ends.** A step worked out from the data is 0 when all values are equal, and
    `NaN` when they are missing: check it before the loop. In some browsers an endless loop
    freezes the whole dashboard, not only your visual.

With ECharts: `const chart = host.lib("echarts").init(element)` once, then
`chart.setOption(option, true)` and `chart.resize()` in `update`, with `animation: false`,
`tooltip: { show: false }` and the theme's colours for text, axes and grid lines. Show
`host.tooltip` from `chart.on("mousemove", ...)` and hide it on `"mouseout"`.

## sample.json

Data as `visual.js` gets it, with only `fields` and `columns`: `format` and `grain` as needed,
every required role, field names written `table.field`, and 10 to 30 rows (more only if the
visual shows nothing with so few) that look real and show what the visual can do, with one
`null` among the values of a dimension if the visual should cope with it. Dates are text,
numbers are not in quotes. Every column has exactly as many values as the others: count them.

## An example

A complete package, and a good place to start from.

```json manifest.json
{
  "id": "my_dot_list",
  "name": "Dot list",
  "version": "1.0.0",
  "author": "Your name",
  "description": "One line for each value of a category, with a dot at its amount.",
  "sdkVersion": "1.0",
  "entry": "visual.js",
  "sampleData": "sample.json",
  "roles": {
    "category": { "kind": "dimension", "min": 1, "max": 1, "label": "Category" },
    "value": { "kind": "measure", "min": 1, "max": 1, "label": "Value" }
  },
  "configSchema": {
    "type": "object",
    "additionalProperties": false,
    "properties": {
      "colour": { "title": "Colour", "type": "string", "format": "color", "default": "#2a78d6" },
      "showValues": { "title": "Show the amounts", "type": "boolean", "default": true }
    }
  },
  "aiHints": "For comparing one amount over the values of a category, such as gifts by fund. Best with 3 to 30 values: sort by the measure, high to low.",
  "defaultSize": { "w": 6, "h": 6 },
  "minSize": { "w": 3, "h": 3 },
  "capabilities": ["crossFilter", "highlight", "resize"]
}
```

```js visual.js
// A list with a dot for each amount. It is small, and does everything a visual should: it
// takes its colours from the theme, fits any size, shows values as the model formats them,
// selects on a click or a key, and shows what is selected elsewhere.

const ROW = matchMedia("(pointer: coarse)").matches ? 40 : 26; // the height of a line, in pixels
const NO_VALUE = "(blank)";

/** A number as its field says: money, a percentage, or plain. */
function formatNumber(value, format, locale) {
  if (value === null) return "";
  if (format?.startsWith("currency_")) {
    return new Intl.NumberFormat(locale, { style: "currency", currency: format.slice(9).toUpperCase() }).format(value);
  }
  if (format === "percent") {
    return new Intl.NumberFormat(locale, { style: "percent", maximumFractionDigits: 1 }).format(value);
  }
  return new Intl.NumberFormat(locale, { maximumFractionDigits: 2 }).format(value);
}

/** An element with a style, and text in it. Never put data into innerHTML. */
function element(name, style, text = "") {
  const made = document.createElement(name);
  made.style.cssText = style;
  made.textContent = text;
  return made;
}

/** @type {import("../opsis-visual").Create} */
export function create(host) {
  const list = document.body.appendChild(document.createElement("div"));

  return {
    update(data, config, context) {
      const { theme, locale, selection, canSelect } = context;
      const column = (role) => data.fields.findIndex((field) => field.role === role);
      const [category, value] = [column("category"), column("value")];
      const names = data.columns[category];
      const amounts = data.columns[value];
      // The selected part of each amount, when something is selected in another visual.
      const parts = data.highlight?.[value];
      const most = amounts.reduce((high, amount) => Math.max(high, Math.abs(amount ?? 0)), 0) || 1;
      const show = (amount) => formatNumber(amount, data.fields[value].format, locale);
      const field = data.fields[category].name;

      list.replaceChildren(
        ...names.map((name, row) => {
          const chosen = selection?.values.includes(name) ?? false;
          const text = name === null ? NO_VALUE : String(name);
          // A button, so that the keyboard and screen readers work too.
          const line = element(
            "button",
            `display:flex; align-items:center; gap:8px; width:100%; height:${ROW}px; padding:0 4px; border:0;
             background:none; color:${theme.ink}; font:inherit; text-align:left;
             cursor:${canSelect ? "pointer" : "default"}; opacity:${selection && !chosen ? 0.35 : 1}`,
          );
          const track = element("span", `position:relative; flex:1; height:1px; background:${theme.grid}`);
          const dot = (amount, colour) => {
            const left = (Math.abs(amount ?? 0) / most) * 100;
            track.append(
              element("span", `position:absolute; top:-1px; left:0; width:${left}%; height:2px; background:${colour}`),
              element("span", `position:absolute; top:-5px; left:calc(${left}% - 5px); width:10px; height:10px; border-radius:5px; background:${colour}`),
            );
          };
          dot(amounts[row], parts ? theme.other : config.colour);
          if (parts) dot(parts[row], config.colour);
          line.append(
            element("span", "width:35%; overflow:hidden; white-space:nowrap; text-overflow:ellipsis", text),
            track,
            element("span", `min-width:5em; text-align:right; color:${theme.inkSecondary}`, config.showValues ? show(amounts[row]) : ""),
          );
          line.setAttribute("aria-pressed", String(chosen));
          line.onclick = () => host.select(chosen || name === null ? null : { field, values: [name] });
          line.onpointermove = ({ clientX, clientY }) =>
            host.tooltip({
              x: clientX,
              y: clientY,
              items: [
                { label: data.fields[category].label, value: text },
                { label: data.fields[value].label, value: show(amounts[row]) },
                ...(parts ? [{ label: "Selected", value: show(parts[row]) || "none" }] : []),
              ],
            });
          line.onpointerleave = () => host.tooltip(null);
          return line;
        }),
      );
      // The tile scrolls when it has less than this.
      host.requestResize(data.rowCount * ROW);
    },

    destroy() {
      list.remove();
    },
  };
}
```

```json sample.json
{
  "fields": [
    { "name": "gifts.fund", "label": "Fund", "type": "string", "role": "category" },
    { "name": "gifts.total_amount", "label": "Total amount", "type": "decimal", "role": "value", "format": "currency_aud" }
  ],
  "columns": [
    ["Scholarships", "Library", "Medical research", "Sport", "Student hardship and wellbeing fund", "Arts", null],
    [184250, 121900.5, 97340, 64120, 41875.25, 18300, 2450]
  ]
}
```

## Before you answer

Go through this list, and correct what does not hold:

- `manifest.json` and `sample.json` are valid JSON, without comments. Every option has a `title`
  and a `default` that fits it. No key is there that this text does not have.
- `visual.js` exports `create`, imports nothing, and uses nothing that is not defined in it.
- The roles in the code, the manifest and the sample data have the same names. Every option that
  the code reads is in `configSchema`.
- Follow one row of the sample data through the code: its mark gets a place, a size and a colour,
  and nothing that was set is overwritten later.
- Every column in `sample.json` has the same number of values.
- It works with one row and with a thousand; with `null` in any column, and in all of them;
  with values that are all equal; with an empty optional role; when `update` is called a
  hundred times.
- It is right in dark mode, in a small tile and in a large one.
- A click selects, a second click lets go, and the selected mark stands out because
  `context.selection` says so.

## The visual I want

(Replace this line with what it should show, which fields it takes, which options it has, and what a click does.)
