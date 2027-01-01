// A candlestick chart: a candle for each row of prices, moving averages over them, and the
// volume underneath. It needs no library: the chart is one SVG, drawn anew by each update.
//
// Rising candles are hollow and falling ones are filled, so colour is not the only sign.

const SVG = "http://www.w3.org/2000/svg";
const ROLES = ["date", "open", "high", "low", "close", "volume"];
const NARROWEST = 3; // pixels for a candle and its gap: with less, neighbours go together
const MARGINS = 50; // about what the prices at the left take, in pixels
const MOST_SELECTED = 1000; // as many values as host.select takes
// Of the theme's palette, those that are not like the usual red and green of a candle.
const LINES = [0, 3, 6, 4];

/** About how wide a text is, in pixels. */
const widthOf = (text) => text.length * 6;

/** An SVG element. Text goes in as text. */
function element(name, attributes, text) {
  const made = document.createElementNS(SVG, name);
  for (const [key, value] of Object.entries(attributes)) made.setAttribute(key, String(value));
  if (text !== undefined) made.textContent = text;
  return made;
}

// ---- the numbers ------------------------------------------------------------------------

/** The rows by date. Those without a price are left out. */
function readRows({ fields, columns, rowCount }) {
  const places = ROLES.map((role) => fields.findIndex((field) => field.role === role));
  return Array.from({ length: rowCount }, (_, row) => {
    const [date, open, high, low, close, volume] = places.map((at) => (at < 0 ? null : columns[at][row]));
    return { dates: [date], open, high, low, close, volume };
  })
    .filter(({ dates, open, high, low, close }) => ![dates[0], open, high, low, close].includes(null))
    .sort((a, b) => (a.dates[0] < b.dates[0] ? -1 : 1));
}

/** The average close of each row and those before it, or null while there are too few. */
function movingAverage(rows, period) {
  let sum = 0;
  return rows.map(({ close }, at) => {
    sum += close - (at >= period ? rows[at - period].close : 0);
    return at >= period - 1 ? sum / period : null;
  });
}

/** Neighbours put together, `size` at a time: the first open, the last close. */
function merge(rows, size) {
  if (size === 1) return rows;
  const groups = [];
  for (let at = 0; at < rows.length; at += size) {
    const group = rows.slice(at, at + size);
    const volumes = group.map(({ volume }) => volume).filter((volume) => volume !== null);
    groups.push({
      dates: group.flatMap(({ dates }) => dates),
      open: group[0].open,
      high: Math.max(...group.map(({ high }) => high)),
      low: Math.min(...group.map(({ low }) => low)),
      close: group.at(-1).close,
      volume: volumes.length > 0 ? volumes.reduce((total, volume) => total + volume, 0) : null,
    });
  }
  return groups;
}

/** Round numbers from low to high, about `count` of them. */
function roundSteps(low, high, count) {
  const rough = (high - low) / Math.max(count, 1) || 1;
  const size = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 5, 10].map((times) => times * size).find((candidate) => candidate >= rough);
  const steps = [];
  for (let value = Math.ceil(low / step) * step; value <= high + step * 1e-9; value += step) steps.push(value);
  return { step, steps };
}

// ---- the words ------------------------------------------------------------------------------

/** A number as its field says: money, or plain. `more` are options of Intl.NumberFormat. */
function formatNumber(value, { format }, locale, more) {
  const money = format?.startsWith("currency_") ? { style: "currency", currency: format.slice(9).toUpperCase() } : { maximumFractionDigits: 2 };
  return new Intl.NumberFormat(locale, { ...money, ...more }).format(value);
}

/** A price: with two decimals, and more when it is under 2. */
function formatPrice(value, field, locale) {
  const small = value !== 0 && Math.abs(value) < 2;
  const most = small ? Math.min(3 - Math.floor(Math.log10(Math.abs(value))), 12) : 2;
  return formatNumber(value, field, locale, { minimumFractionDigits: 2, maximumFractionDigits: most });
}

/** Dates have no time zone of their own: read and written in UTC they stay as they are. */
const dayOf = (date) => new Date(`${date.slice(0, 10)}T00:00:00Z`);
const formatDay = (date, locale, options) => new Intl.DateTimeFormat(locale, { timeZone: "UTC", ...options }).format(dayOf(date));
const FULL = { day: "numeric", month: "short", year: "numeric" };
const formatDate = (date, { type }, locale) => formatDay(date, locale, FULL) + (type === "timestamp" ? ` ${date.slice(11, 16)}` : "");

// What the date axis can have a label for, the finest first.
const DAY = { day: "numeric", month: "short" };
const PERIODS = [
  { of: (date) => date.slice(0, 10), options: DAY },
  { of: (date) => Math.floor((dayOf(date).getTime() / 86_400_000 + 3) / 7), options: DAY }, // weeks from Monday
  { of: (date) => date.slice(0, 7), options: { month: "short" } },
  { of: (date) => `${date.slice(0, 4)} ${Math.floor((Number(date.slice(5, 7)) - 1) / 3)}`, options: { month: "short" } },
  { of: (date) => date.slice(0, 4), options: {} },
];

/** Where the date axis has labels: at each new day, week, month, quarter or year, whichever
 * is the finest that has room. The year is there where it changes. */
function dateLabels(candles, x, left, right, locale) {
  const starts = candles.map(({ dates }) => dates[0]);
  for (const { of, options } of PERIODS) {
    // The first candle starts a day, but seldom a month.
    const starting = (date, index) => (index === 0 ? options === DAY : of(date) !== of(starts[index - 1]));
    const at = starts.flatMap((date, index) => (starting(date, index) ? [index] : []));
    if (at.length * 62 > right - left) continue;
    let year = "";
    return at
      .filter((index) => x(index) > left + 16 && x(index) < right - 16)
      .map((index) => {
        const same = year === starts[index].slice(0, 4);
        year = starts[index].slice(0, 4);
        return { x: x(index), text: formatDay(starts[index], locale, same ? options : { ...options, year: "numeric" }) };
      });
  }
  return [];
}

// ---- the chart --------------------------------------------------------------------------------

/** @type {import("../../opsis-visual").Create} */
export function create(host) {
  const svg = element("svg", { tabindex: 0, role: "img" });
  document.body.append(svg);
  let shown = null; // what is on the screen, for the pointer and the keys
  let cursor = null; // the candle that the tooltip is about
  let from = null; // where a drag began

  function update(data, config, context) {
    const { theme, locale, selection, canSelect } = context;
    const { width, height } = context.size;
    const field = (role) => data.fields.find((entry) => entry.role === role);
    const rows = readRows(data);
    svg.replaceChildren();
    for (const [name, value] of Object.entries({ width, height })) svg.setAttribute(name, String(value));
    shown = null;
    if (rows.length === 0) {
      svg.append(element("text", { x: width / 2, y: height / 2, class: "middle" }, "No row has a date and all four prices."));
      return;
    }

    // An average of 50 needs 50 rows.
    const averages = config.movingAverages
      .map((period, index) => ({
        name: `Average of ${period}`,
        values: movingAverage(rows, period),
        colour: theme.palette[LINES[index]] ?? theme.muted,
      }))
      .filter(({ values }) => values.at(-1) !== null);

    // How many candles there is room for, and what a reader should know of them.
    const size = Math.max(1, Math.ceil((rows.length * NARROWEST) / Math.max(width - MARGINS, 1)));
    const candles = merge(rows, size);
    const fits = (pixels) => pixels <= width - MARGINS;
    const unit = field("date").type === "date" ? "days" : "rows";
    const notes = [...(data.truncated ? [`Not all ${unit} are shown`] : []), ...(size > 1 ? [`${size} ${unit} to a candle`] : [])];
    while (notes.length > 0 && !fits(widthOf(notes.join(". ")))) notes.pop();
    const note = height >= 110 ? notes.join(". ") : "";

    // What else there is room for. The note goes beside the names of the lines, or under them.
    const namesWidth = averages.reduce((sum, { name }) => sum + widthOf(name) + 36, 0);
    const beside = fits(namesWidth + widthOf(note));
    const hasLegend = averages.length > 0 && fits(namesWidth) && height >= (beside ? 140 : 200);
    const wordLines = Number(hasLegend) + Number(note !== "" && !(hasLegend && beside));
    const hasLabels = width >= 240;
    const hasVolume = config.showVolume && Boolean(field("volume")) && height >= 180;
    const top = 8 + wordLines * 16;
    const bottom = height - (height >= 110 ? 20 : 6);
    const volumeTop = hasVolume ? bottom - (bottom - top) * 0.2 : bottom;
    const priceBottom = hasVolume ? volumeTop - 10 : bottom;

    // Prices: up the left side, at round numbers.
    const seen = [
      ...rows.flatMap(({ high, low }) => [high, low]),
      ...averages.flatMap(({ values }) => values.filter((value) => value !== null)),
    ];
    let lowest = seen.reduce((a, b) => Math.min(a, b));
    let highest = seen.reduce((a, b) => Math.max(a, b));
    const room = (highest - lowest) * 0.04 || Math.abs(highest) * 0.01 || 1;
    lowest -= room;
    highest += room;
    const { step, steps } = roundSteps(lowest, highest, (priceBottom - top) / 45);
    const decimals = Math.max(0, -Math.floor(Math.log10(step)));
    const digits = decimals === 1 ? 2 : decimals; // $1.50 and not $1.5
    const prices = steps.map((value) => formatNumber(value, field("open"), locale, { minimumFractionDigits: digits, maximumFractionDigits: digits }));
    const left = hasLabels ? Math.max(...prices.map(widthOf), hasVolume ? 30 : 0) + 14 : 4;
    const right = width - 6;
    const y = (value) => priceBottom - ((value - lowest) / (highest - lowest)) * (priceBottom - top);
    steps.forEach((value, index) => {
      svg.append(element("line", { x1: left, x2: right, y1: y(value), y2: y(value), class: "grid" }));
      if (hasLabels) svg.append(element("text", { x: left - 6, y: y(value) + 4, class: "end" }, prices[index]));
    });

    // Candles: side by side, without gaps for days that have no prices.
    const pitch = (right - left) / candles.length;
    const x = (index) => left + (index + 0.5) * pitch;
    const body = Math.min(Math.max(pitch * 0.65, 1), 16);
    const chosen = selection && new Set(selection.values);
    const loudest = candles.reduce((most, { volume }) => Math.max(most, volume ?? 0), 0) || 1;
    const marks = candles.map(({ dates, open, high, low, close, volume }, index) => {
      const colour = close >= open ? config.upColour : config.downColour;
      const mark = element("g", { stroke: colour, class: chosen && !dates.some((date) => chosen.has(date)) ? "faded" : "" });
      const [above, below] = [y(Math.max(open, close)), y(Math.min(open, close))];
      const hollow = close >= open && body >= 5;
      mark.append(
        element("path", { d: `M${x(index)} ${y(high)}V${above}M${x(index)} ${below}V${y(low)}` }),
        element("rect", { x: x(index) - body / 2, y: above, width: body, height: Math.max(below - above, 0.5), fill: hollow ? "none" : colour }),
      );
      if (hasVolume && volume !== null) {
        const tall = (volume / loudest) * (bottom - volumeTop);
        mark.append(element("rect", { x: x(index) - body / 2, y: bottom - tall, width: body, height: tall, fill: colour, "fill-opacity": 0.5, stroke: "none" }));
      }
      return mark;
    });
    svg.append(...marks);
    if (hasVolume && hasLabels) {
      svg.append(element("text", { x: left - 6, y: volumeTop + 8, class: "end" }, formatNumber(loudest, field("volume"), locale, { notation: "compact", maximumFractionDigits: 1 })));
    }

    // Averages: worked out from every row, and drawn at the last one of each candle.
    const lasts = candles.map((_, index) => Math.min((index + 1) * size, rows.length) - 1);
    for (const { values, colour } of averages) {
      const points = lasts.flatMap((row, index) => (values[row] === null ? [] : [`${x(index)} ${y(values[row])}`]));
      if (points.length > 1) svg.append(element("path", { d: `M${points.join("L")}`, stroke: colour, class: "average" }));
    }
    if (hasLegend) {
      let place = left;
      for (const { name, colour } of averages) {
        svg.append(element("line", { x1: place, x2: place + 14, y1: 10, y2: 10, stroke: colour, "stroke-width": 2 }));
        svg.append(element("text", { x: place + 19, y: 14, class: "legend" }, name));
        place += widthOf(name) + 36;
      }
    }
    if (note) svg.append(element("text", { x: right, y: wordLines * 16 - 2, class: "end" }, note));

    svg.append(element("line", { x1: left, x2: right, y1: bottom, y2: bottom, class: "axis" }));
    if (height >= 110) {
      for (const label of dateLabels(candles, x, left, right, locale)) {
        svg.append(element("text", { x: label.x, y: bottom + 14, class: "middle" }, label.text));
      }
    }

    const first = formatDate(rows[0].dates[0], field("date"), locale);
    const last = formatDate(rows.at(-1).dates[0], field("date"), locale);
    svg.setAttribute("aria-label", `Candlestick chart from ${first} to ${last}. The last close is ${formatPrice(rows.at(-1).close, field("close"), locale)}.`);

    // Behind it all: the line at the candle that is pointed at, and a range being dragged.
    const line = element("line", { y1: top, y2: bottom, class: "axis", visibility: "hidden" });
    const range = element("rect", { y: top, height: bottom - top, class: "range", visibility: "hidden" });
    svg.prepend(range, line);
    shown = { candles, averages, lasts, field, locale, x, y, left, pitch, line, range, chosen, canSelect };
    svg.style.cursor = canSelect ? "pointer" : "default";
    if (cursor !== null) point(Math.min(cursor, candles.length - 1));
  }

  // ---- the pointer and the keys --------------------------------------------------------------

  /** The candle at a place from the left, in pixels. */
  const candleAt = (place) => Math.min(Math.max(Math.floor((place - shown.left) / shown.pitch), 0), shown.candles.length - 1);

  /** Show the line and the tooltip at a candle, or take them away. */
  function point(index) {
    cursor = index;
    if (index === null) {
      shown?.line.setAttribute("visibility", "hidden");
      return host.tooltip(null);
    }
    const { candles, averages, lasts, field, locale, x, y, line } = shown;
    const { dates, open, high, low, close, volume } = candles[index];
    line.setAttribute("x1", String(x(index)));
    line.setAttribute("x2", String(x(index)));
    line.setAttribute("visibility", "visible");
    const [first, last] = [dates[0], dates.at(-1)].map((date) => formatDate(date, field("date"), locale));
    const price = (role, value) => ({ label: field(role).label, value: formatPrice(value, field(role), locale) });
    const change = open === 0 ? 0 : (close - open) / open;
    host.tooltip({
      x: x(index),
      y: y(high),
      items: [
        { label: field("date").label, value: first === last ? first : `${first} to ${last}` },
        price("open", open),
        price("high", high),
        price("low", low),
        price("close", close),
        { label: "Change", value: new Intl.NumberFormat(locale, { style: "percent", maximumFractionDigits: 2, signDisplay: "exceptZero" }).format(change) },
        ...(volume === null ? [] : [{ label: field("volume").label, value: formatNumber(volume, field("volume"), locale) }]),
        ...averages.flatMap(({ name, values }) =>
          values[lasts[index]] === null ? [] : [{ label: name, value: formatPrice(values[lasts[index]], field("close"), locale) }],
        ),
      ],
    });
  }

  /** Select the candles from one to another. The only one selected is let go instead. */
  function select(one, other) {
    if (!shown.canSelect) return;
    const { candles, chosen, field } = shown;
    const values = candles.slice(Math.min(one, other), Math.max(one, other) + 1).flatMap(({ dates }) => dates);
    const same = chosen?.size === values.length && values.every((date) => chosen.has(date));
    host.select(same ? null : { field: field("date").name, values: values.slice(-MOST_SELECTED) });
  }

  svg.addEventListener("pointerdown", (event) => {
    if (!shown || event.button !== 0) return;
    from = candleAt(event.offsetX);
    svg.setPointerCapture(event.pointerId);
  });
  svg.addEventListener("pointermove", (event) => {
    if (!shown) return;
    const to = candleAt(event.offsetX);
    point(to);
    if (from === null || !shown.canSelect) return;
    const { range, pitch, left } = shown;
    range.setAttribute("x", String(left + Math.min(from, to) * pitch));
    range.setAttribute("width", String((Math.abs(to - from) + 1) * pitch));
    range.setAttribute("visibility", from === to ? "hidden" : "visible");
  });
  svg.addEventListener("pointerup", (event) => {
    if (shown && from !== null) {
      shown.range.setAttribute("visibility", "hidden");
      select(from, candleAt(event.offsetX));
    }
    from = null;
  });
  svg.addEventListener("pointercancel", () => {
    from = null;
    shown?.range.setAttribute("visibility", "hidden");
  });
  svg.addEventListener("pointerleave", () => point(null));
  svg.addEventListener("blur", () => point(null));
  svg.addEventListener("keydown", (event) => {
    if (!shown) return;
    const last = shown.candles.length - 1;
    const moves = { ArrowLeft: -1, ArrowRight: 1, PageUp: -20, PageDown: 20, Home: -last, End: last };
    if (event.key in moves) point(Math.min(Math.max((cursor ?? last + 1) + moves[event.key], 0), last));
    else if ((event.key === "Enter" || event.key === " ") && cursor !== null) select(cursor, cursor);
    else if (event.key === "Escape") host.select(null);
    else return;
    event.preventDefault();
  });

  return { update, destroy: () => svg.remove() };
}
