// Fingers on a chart (ADR-043). A mouse shows what is under it as it moves, and selects that
// with a click. A finger cannot point without touching, so its first tap shows what is there
// and a second one selects it. Sliding along the chart moves what is shown; up and down
// scrolls the page, as anywhere (the chart has touch-action: pan-y).
import type { ECharts } from "echarts/core";

/** What a click on a mark selects. */
export interface Choice {
  /** The same for every mark of one value. */
  key: string;
  /** What a second tap does, in words. */
  hint: string;
  choose: () => void;
}

/** How far a finger may move, in pixels, and still tap. */
const STILL = 10;

/** A browser makes a click of a tap, a moment after it. What the tap selected may have moved
 * the page by then (the first selection can add the row of filters), and the click would
 * press what has come under the finger. */
function noClickAt({ clientX, clientY }: PointerEvent): void {
  const over = new AbortController();
  const ignore = (event: MouseEvent) => {
    if (Math.hypot(event.clientX - clientX, event.clientY - clientY) > STILL) return;
    event.preventDefault();
    event.stopPropagation();
  };
  for (const type of ["mousedown", "click"] as const) document.addEventListener(type, ignore, { capture: true, signal: over.signal });
  setTimeout(() => over.abort(), 500);
}

export function followFingers(root: HTMLElement, chart: ECharts, choiceAt: (index: number) => Choice | undefined) {
  const stopping = new AbortController();
  const options = { capture: true, passive: true, signal: stopping.signal };
  /** The last pointer here was a finger, or a pen. */
  let finger = false;
  let down: { x: number; y: number; slid: boolean } | null = null;
  /** The mark whose tooltip shows: its index in the chart, and what it selects. */
  const shown: { index: number | null; key?: string } = { index: null };
  /** Where in the chart a finger brought it up. */
  let at: { x: number; y: number } | null = null;
  let redrawn = false;

  // The chart says what it shows: a category of its axis, or a slice.
  chart.on("updateAxisPointer", (event) => {
    const axis = (event as { axesInfo?: { value: number }[] }).axesInfo?.[0];
    if (axis) shown.index = axis.value;
  });
  chart.on("showTip", (event) => {
    shown.index ??= (event as { dataIndex?: number }).dataIndex ?? null;
  });

  // The chart library takes a finger for a mouse: a tooltip for every scroll that begins on
  // the chart, and a click with the first tap. It hears of mice only, and of these.
  const mouse = (type: "mousemove" | "mouseout", x: number, y: number) => chart.getZr().handler.dispatch(type, { zrX: x, zrY: y });
  const say = (choice: Choice | undefined) => root.style.setProperty("--tap-hint", choice ? JSON.stringify(choice.hint) : "none");
  const look = () => (shown.index === null ? undefined : choiceAt(shown.index));
  const showAt = (x: number, y: number): Choice | undefined => {
    shown.index = null;
    mouse("mousemove", x, y);
    const choice = look();
    say(choice);
    // Again, because the tooltip's place depends on its size.
    mouse("mousemove", x, y);
    return choice;
  };
  const show = ({ clientX, clientY }: PointerEvent): Choice | undefined => {
    const { left, top } = root.getBoundingClientRect();
    const place = { x: clientX - left, y: clientY - top };
    const choice = showAt(place.x, place.y);
    at = shown.index === null ? null : place;
    return choice;
  };
  const leave = () => {
    at = null;
    shown.index = null;
    shown.key = undefined;
    mouse("mouseout", -1, -1);
  };
  // The slices of a pie have to arrive before one of them is found.
  chart.on("finished", () => {
    if (!redrawn) return;
    redrawn = false;
    if (at && shown.index === null) shown.key = showAt(at.x, at.y)?.key;
  });
  const onTooltip = ({ clientX, clientY }: PointerEvent) => {
    const at = shown.key === undefined ? undefined : root.querySelector(".opsis-tip")?.getBoundingClientRect();
    return at !== undefined && clientX >= at.left && clientX <= at.right && clientY >= at.top && clientY <= at.bottom;
  };

  for (const type of ["touchstart", "touchmove", "touchend"]) root.addEventListener(type, (event) => event.stopPropagation(), options);
  root.addEventListener(
    "pointerdown",
    (event) => {
      finger = event.pointerType !== "mouse";
      down = finger && event.isPrimary ? { x: event.clientX, y: event.clientY, slid: false } : null;
    },
    options,
  );
  root.addEventListener(
    "pointermove",
    (event) => {
      if (event.pointerType === "mouse") {
        finger = false;
        at = null;
        root.style.removeProperty("--tap-hint");
      } else if (down && event.isPrimary && (down.slid || Math.hypot(event.clientX - down.x, event.clientY - down.y) > STILL)) {
        down.slid = true;
        shown.key = show(event)?.key;
      }
    },
    options,
  );
  root.addEventListener(
    "pointerup",
    (event) => {
      if (!down || !event.isPrimary) return;
      const tapped = !down.slid;
      down = null;
      if (!tapped) return;
      const choose = (choice: Choice | undefined) => {
        noClickAt(event);
        choice?.choose();
      };
      if (onTooltip(event)) return choose(look()); // it says "Tap again", so it may be tapped
      const choice = show(event);
      if (choice && choice.key === shown.key) choose(choice);
      shown.key = choice?.key;
    },
    options,
  );
  // The browser scrolls the page with this finger.
  root.addEventListener(
    "pointercancel",
    () => {
      down = null;
      leave();
    },
    options,
  );
  document.addEventListener(
    "pointerdown",
    (event) => {
      if (finger && shown.index !== null && !root.contains(event.target as Node)) leave();
    },
    options,
  );

  return {
    /** Whether a click comes from a finger, whose taps are told apart here. */
    used: () => finger,
    /** A chart that is drawn anew, for new numbers, loses its tooltip. They often come just
     * after a tap, so it is brought back, with what is there now. */
    redrawn: () => {
      if (!at) return;
      redrawn = true;
      shown.key = showAt(at.x, at.y)?.key;
    },
    /** What a tap selects may have changed: with the selection itself, for one. */
    refresh: () => {
      if (finger) say(look());
    },
    stop: () => stopping.abort(),
  };
}

/** Two fingers moving apart. Returns what stops listening. */
export function onSpread(element: HTMLElement, run: () => void): () => void {
  const stopping = new AbortController();
  const options = { capture: true, passive: true, signal: stopping.signal };
  let start: number | null = null;
  const apart = ({ touches: [a, b] }: TouchEvent) => Math.hypot(a!.clientX - b!.clientX, a!.clientY - b!.clientY);
  element.addEventListener("touchstart", (event) => (start = event.touches.length === 2 ? apart(event) : null), options);
  element.addEventListener(
    "touchmove",
    (event) => {
      if (start === null || event.touches.length !== 2 || apart(event) < Math.max(start * 1.25, start + 40)) return;
      start = null;
      run();
    },
    options,
  );
  return () => stopping.abort();
}
