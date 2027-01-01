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
