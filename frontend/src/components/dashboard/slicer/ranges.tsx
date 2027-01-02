// Slicers that select a range: two numbers, or dates. What is dragged or typed shows at
// once, and is selected when it rests, so a drag is one query and not a hundred.
import { type CSSProperties, type PointerEvent, useContext, useEffect, useRef, useState } from "react";
import { periodLabel } from "../../../lib/calendar";
import { Printed } from "../../../lib/printed";
import {
  type Between,
  type Dates,
  RELATIVE_CHOICES,
  RELATIVE_UNITS,
  type Scale,
  dayScale,
  isDay,
  lastN,
  modeOf,
  numberScale,
  readBetween,
  readDates,
  relativeLabel,
} from "../../../lib/slicers";
import type { ChartTheme } from "../../../lib/theme";
import { CONTROL, type SlicerProps, controlStyle } from "./shared";

interface Draft<T> {
  shown: T;
  /** Show this, and select it once nothing newer comes. */
  hold: (next: T) => void;
  /** Select this now, or what is held. */
  settle: (next?: T) => void;
}

function useDraft<T>(value: T, commit: (value: T) => void, rest = 350): Draft<T> {
  const [draft, setDraft] = useState<{ value: T; sent: boolean } | null>(null);
  const latest = useRef(commit);
  useEffect(() => {
    latest.current = commit;
  });
  useEffect(() => {
    if (!draft || draft.sent) return;
    const timer = setTimeout(() => {
      latest.current(draft.value);
      setDraft({ value: draft.value, sent: true });
    }, rest);
    return () => clearTimeout(timer);
  }, [draft, rest]);
  // Once it is the selection, what is selected shows, and can be changed elsewhere (Clear).
  const key = JSON.stringify(value);
  useEffect(() => setDraft((now) => (now?.sent ? null : now)), [key]);
  return {
    shown: draft ? draft.value : value,
    hold: (next) => setDraft({ value: next, sent: false }),
    settle: (...given) => {
      if (given.length === 0 && (!draft || draft.sent)) return;
      const next = given.length > 0 ? given[0]! : draft!.value;
      commit(next);
      setDraft({ value: next, sent: true });
    },
  };
}

interface SliderProps<T> {
  scale: Scale<T>;
  /** The ends of the range. One that is not given is open: its handle is at the end. */
  low?: T;
  high?: T;
  labels: [string, string];
  text: (value: T) => string;
  theme: ChartTheme;
  onSlide: (end: "low" | "high", value: T | undefined) => void;
  onSettle: () => void;
}

/** As near as a finger can aim, in pixels. */
const REACH = 22;

/** Two handles on one line, each a slider of its own for the keyboard and screen readers.
 * A mouse takes the handles themselves. A press on the line, and any finger, takes the
 * nearest one, and where both are in reach, the one that is on the way it goes. */
function Slider<T>({ scale, low, high, labels, text, theme, onSlide, onSettle }: SliderProps<T>) {
  const { stops } = scale;
  const from = low === undefined ? 0 : scale.stopOf(low);
  const to = high === undefined ? stops : scale.stopOf(high);
  const line = useRef<HTMLDivElement>(null);
  const press = useRef<{ x: number; end: "low" | "high" | null; moved: boolean } | null>(null);
  const colors = { "--range-handle": theme.palette[0], "--range-surface": theme.surface } as CSSProperties;
  const shared = { type: "range", className: "opsis-range", min: 0, max: stops, step: 1, onBlur: onSettle } as const;

  const slide = (end: "low" | "high", stop: number) => {
    if (end === "low") {
      const at = Math.min(stop, to);
      onSlide("low", at === 0 ? undefined : scale.valueAt(at));
    } else {
      const at = Math.max(stop, from);
      onSlide("high", at === stops ? undefined : scale.valueAt(at));
    }
  };
  const down = (event: PointerEvent<HTMLDivElement>) => {
    if (event.target instanceof HTMLInputElement || !event.isPrimary || event.button !== 0) return;
    const { left, width } = line.current!.getBoundingClientRect();
    const [toLow, toHigh] = [from, to].map((stop) => Math.abs(event.clientX - left - (stop / stops) * width)) as [number, number];
    press.current = { x: event.clientX, end: toLow < REACH && toHigh < REACH ? null : toLow < toHigh ? "low" : "high", moved: false };
    event.currentTarget.setPointerCapture(event.pointerId);
  };
  const move = (event: PointerEvent<HTMLDivElement>) => {
    const pressed = press.current;
    if (!pressed || (!pressed.moved && Math.abs(event.clientX - pressed.x) < 3)) return;
    pressed.moved = true;
    pressed.end ??= event.clientX < pressed.x ? "low" : "high";
    const { left, width } = line.current!.getBoundingClientRect();
    slide(pressed.end, Math.round((Math.min(Math.max(event.clientX - left, 0), width) / width) * stops));
  };
  const up = (event: PointerEvent<HTMLDivElement>) => {
    const pressed = press.current;
    if (!pressed) return;
    press.current = null;
    if (pressed.moved) return onSettle();
    if (!pressed.end) return;
    // A tap on the line brings the handle there. It is selected like a drag, once it rests.
    const { left, width } = line.current!.getBoundingClientRect();
    slide(pressed.end, Math.round((Math.min(Math.max(event.clientX - left, 0), width) / width) * stops));
  };

  return (
    <div
      className="relative mx-0.5 h-5 shrink-0 touch-pan-y touch:h-11"
      style={colors}
      onPointerDown={down}
      onPointerMove={move}
      onPointerUp={up}
      // The browser scrolls with this finger after all.
      onPointerCancel={() => (press.current = null)}
    >
      <div ref={line} className="absolute inset-x-2 top-2 h-1 rounded-full touch:inset-x-3.5 touch:top-5" style={{ background: theme.grid }}>
        <div
          className="absolute h-full rounded-full"
          style={{ background: theme.palette[0], left: `${(100 * from) / stops}%`, right: `${(100 * (stops - to)) / stops}%` }}
        />
      </div>
      <input
        {...shared}
        aria-label={labels[0]}
        aria-valuetext={text(scale.valueAt(from))}
        // Where the two meet at the far end, this one has to be the one on top.
        style={{ zIndex: from > stops / 2 ? 2 : 1 }}
        value={from}
        onChange={(event) => slide("low", Number(event.target.value))}
      />
      <input
        {...shared}
        aria-label={labels[1]}
        aria-valuetext={text(scale.valueAt(to))}
        style={{ zIndex: 1 }}
        value={to}
        onChange={(event) => slide("high", Number(event.target.value))}
      />
    </div>
  );
}

/** Without the ends that are open. Null when both are: nothing is selected. */
function range<T extends object>(ends: T): T | null {
  const given = Object.entries(ends).filter(([, value]) => value !== undefined);
  return given.length > 0 ? (Object.fromEntries(given) as T) : null;
}

function Crossed({ children, theme }: { children: string; theme: ChartTheme }) {
  return (
    <p role="alert" className="text-xs" style={{ color: theme.bad }}>
      {children}
    </p>
  );
}

export function BetweenNumbers({ slicer }: { slicer: SlicerProps }) {
  const { name, offer, selected, select, theme } = slicer;
  const { shown, hold, settle } = useDraft<Between>(readBetween(selected), (next) => select(range(next)));
  const [typed, setTyped] = useState<{ min?: string; max?: string }>({});
  const scale = numberScale(offer.min, offer.max);
  const read = (end: "min" | "max") => {
    const text = typed[end];
    if (text === undefined) return shown[end];
    return text.trim() === "" || !Number.isFinite(Number(text)) ? undefined : Number(text);
  };
  const [min, max] = [read("min"), read("max")];
  const crossed = min !== undefined && max !== undefined && min > max;
  const apply = () => {
    if (Object.keys(typed).length === 0 || crossed) return;
    settle({ min, max });
    setTyped({});
  };
  const box = (end: "min" | "max", label: string) => (
    <input
      type="number"
      step="any"
      aria-label={`${label} ${name}`}
      aria-invalid={crossed || undefined}
      className={`${CONTROL} w-0 flex-1`}
      style={controlStyle(theme)}
      placeholder={typeof offer[end] === "number" ? String(offer[end]) : undefined}
      value={typed[end] ?? shown[end] ?? ""}
      onChange={(event) => setTyped({ ...typed, [end]: event.target.value })}
      onBlur={apply}
      onKeyDown={(event) => event.key === "Enter" && apply()}
    />
  );
  return (
    <div className="flex flex-col gap-2 text-sm touch:gap-1">
      <div className="flex items-center gap-1.5">
        {box("min", "Lowest")}
        <span style={{ color: theme.inkSecondary }}>to</span>
        {box("max", "Highest")}
      </div>
      {crossed && <Crossed theme={theme}>The lowest is above the highest.</Crossed>}
      {scale && (
        <Slider
          scale={scale}
          low={shown.min}
          high={shown.max}
          labels={[`Lowest ${name}, slider`, `Highest ${name}, slider`]}
          text={(value) => String(value)}
          theme={theme}
          onSlide={(end, value) => {
            setTyped({});
            // A number typed between two stops stays while the other end moves.
            if (end === "low") hold({ min: value === undefined || shown.max === undefined ? value : Math.min(value, shown.max), max: shown.max });
            else hold({ min: shown.min, max: value === undefined || shown.min === undefined ? value : Math.max(value, shown.min) });
          }}
          onSettle={() => settle()}
        />
      )}
    </div>
  );
}

/** A year is typed one digit at a time, and 0002 is a date too. */
const finished = (day: string | undefined): day is string => isDay(day) && day >= "1000";

export function DateRange({ slicer }: { slicer: SlicerProps }) {
  const { item, name, offer, selected, select, theme, calendar } = slicer;
  const mode = modeOf(item);
  const { shown, hold, settle } = useDraft<Dates>(readDates(item, selected), (next) => select(range(next)));
  const [typed, setTyped] = useState<{ from?: string; to?: string }>({});
  const printed = useContext(Printed);
  const day = (value: string) => periodLabel(value, "day", calendar);
  if (mode === "relative") return <RelativeDate slicer={slicer} />;

  const scale = mode === "between" ? dayScale(offer.min, offer.max) : null;
  const read = (end: "from" | "to") => {
    const text = typed[end];
    if (text === undefined) return shown[end];
    return isDay(text) ? text : undefined;
  };
  const [from, to] = [read("from"), read("to")];
  const crossed = from !== undefined && to !== undefined && from > to && !Object.values(typed).some((text) => text && !finished(text));
  const box = (end: "from" | "to", label: string) => {
    const bound = offer[end === "from" ? "min" : "max"];
    const value = typed[end] ?? shown[end];
    // The first or last day of the data, in a lighter ink, where nothing is selected.
    const style = { ...controlStyle(theme), ...(value ? {} : { color: theme.muted }) };
    const date = value ?? (isDay(bound) ? bound : "");
    // A browser writes dates as its own user does, and the one that prints is nobody's.
    if (printed) return <span className={`${CONTROL} flex-1`} style={style}>{date && day(date)}</span>;
    return (
      <input
        type="date"
        aria-label={`${name}: ${label}`}
        aria-invalid={crossed || undefined}
        className={`${CONTROL} !min-w-31 flex-1`}
        style={style}
        value={date}
        onChange={(event) => {
          const text = event.target.value;
          setTyped({ ...typed, [end]: text });
          const next = { from, to, [end]: text };
          if (finished(text) && !(next.from && next.to && next.from > next.to)) hold(next);
        }}
        onBlur={() => {
          if (Object.keys(typed).length === 0 || crossed) return;
          settle({ from, to });
          setTyped({});
        }}
      />
    );
  };
  return (
    <div className="flex flex-col gap-1 text-sm">
      <div className="flex flex-wrap items-center gap-x-1.5 gap-y-1">
        {mode !== "before" && (
          <>
            {mode === "after" && <span style={{ color: theme.inkSecondary }}>From</span>}
            {box("from", "from")}
          </>
        )}
        {mode !== "after" && (
          <>
            <span style={{ color: theme.inkSecondary }}>{mode === "before" ? "Up to" : "to"}</span>
            {box("to", "to")}
          </>
        )}
      </div>
      {crossed && <Crossed theme={theme}>The first day is after the last.</Crossed>}
      {scale && (
        <Slider
          scale={scale}
          low={shown.from}
          high={shown.to}
          labels={[`${name}: from, slider`, `${name}: to, slider`]}
          text={day}
          theme={theme}
          onSlide={(end, value) => {
            setTyped({});
            hold(end === "low" ? { from: value, to: shown.to } : { from: shown.from, to: value });
          }}
          onSettle={() => settle()}
        />
      )}
    </div>
  );
}

const LAST = "last_n";

function RelativeDate({ slicer }: { slicer: SlicerProps }) {
  const { item, name, selected, select, theme } = slicer;
  const chosen = readDates(item, selected).relative;
  const { shown, hold, settle } = useDraft<string | undefined>(chosen, (next) => select(next ? { relative: next } : null));
  const last = lastN(shown);
  const [count, setCount] = useState<string | null>(null);
  const style = controlStyle(theme);
  const named = last ? LAST : (shown ?? "");
  const choices = shown && !last && !RELATIVE_CHOICES.includes(shown) ? [shown, ...RELATIVE_CHOICES] : RELATIVE_CHOICES;
  return (
    <div className="flex flex-col gap-2 text-sm">
      <select
        aria-label={name}
        className={`${CONTROL} w-full`}
        style={style}
        value={named}
        onChange={(event) => {
          setCount(null);
          settle(event.target.value === LAST ? "last_30_days" : event.target.value || undefined);
        }}
      >
        <option value="">All dates</option>
        <option value={LAST}>Last ...</option>
        {choices.map((choice) => (
          <option key={choice} value={choice}>
            {relativeLabel(choice)}
          </option>
        ))}
      </select>
      {last && (
        <div className="flex items-center gap-1.5">
          <input
            type="number"
            min={1}
            max={9999}
            step={1}
            aria-label={`${name}: how many`}
            className={`${CONTROL} w-14`}
            style={style}
            value={count ?? last.count}
            onChange={(event) => {
              setCount(event.target.value);
              const next = `last_${Number(event.target.value)}_${last.unit}s`;
              if (lastN(next)) hold(next);
            }}
            onBlur={() => {
              setCount(null);
              settle();
            }}
          />
          <select
            aria-label={`${name}: of what`}
            className={`${CONTROL} flex-1`}
            style={style}
            value={last.unit}
            onChange={(event) => settle(`last_${last.count}_${event.target.value}s`)}
          >
            {RELATIVE_UNITS.map(([unit, plural]) => (
              <option key={unit} value={unit}>
                {plural}
              </option>
            ))}
          </select>
        </div>
      )}
    </div>
  );
}
