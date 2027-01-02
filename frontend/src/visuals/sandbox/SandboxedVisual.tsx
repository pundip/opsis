// An imported visual, in a frame of its own (ADR-042). The browser keeps the code in it
// away from everything: the frame has no origin, no network and no way out (the page it
// loads says the rest, backend/opsis/visuals/frame.py). What it may do here goes through
// a Session, by messages. When it fails, this tile says so, and the dashboard carries on.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { AppConfig } from "../../lib/config";
import type { Manifest } from "../../lib/dashboard";
import { url } from "../../lib/runtime";
import { useTouch } from "../../lib/screen";
import type { ChartTheme } from "../../lib/theme";
import { TAP_AGAIN } from "../choices";
import { themeFor } from "./data";
import { forget, frozeBefore, noteOf } from "./frozen";
import type { LogEntry, Selection, Tip, VisualData } from "./messages";
import { type Allowed, type Failure, Session } from "./session";

/** Loading its page again is the visual's own doing. More often than this, it has failed. */
const MOST_LOADS = 3;

interface Props {
  /** Of an imported visual: it says where its page is. */
  manifest: Manifest;
  /** What the frame shows, for a screen reader. */
  title: string;
  data: VisualData;
  config: Record<string, unknown>;
  theme: ChartTheme;
  calendar: AppConfig["calendar"];
  /** What is selected in this visual. */
  selection: Selection | null;
  allowed: Allowed;
  onSelect: (selection: Selection | null) => void;
  onDrill: (grain: string) => void;
  /** What it says, and why something it asked for was not done: for the playground. */
  onLog?: (entry: LogEntry) => void;
  onDrawn?: (elapsed: number) => void;
  /** In the editor a click on a tile selects it: only then does the visual get any. */
  covered?: boolean;
}

export default function SandboxedVisual(props: Props) {
  // Another version, or another try of an upload, starts from nothing.
  return <Tries key={props.manifest.package?.frame} {...props} />;
}

function Tries(props: Props) {
  const { manifest, onLog } = props;
  const address = manifest.package!.frame;
  const [attempt, setAttempt] = useState(0);
  const [failure, setFailure] = useState<Failure | null>(() =>
    frozeBefore(address) ? { message: "It froze the whole page the last time, so it is not drawn by itself." } : null,
  );
  const [reloads, setReloads] = useState(0);
  if (failure) {
    return (
      <div role="alert" className="grid h-full place-items-center overflow-auto p-2 text-center text-xs text-red-700 dark:text-red-400">
        <div className="max-w-full">
          <p className="font-medium">{manifest.name} has stopped.</p>
          <p className="mt-1 line-clamp-4 break-words">{failure.message}</p>
          <button
            type="button"
            className="mt-2 rounded border border-current px-2 py-0.5"
            onClick={() => {
              forget(address);
              setFailure(null);
              setReloads(0);
              setAttempt(attempt + 1);
            }}
          >
            Reload
          </button>
        </div>
      </div>
    );
  }
  const fail = (next: Failure) => {
    onLog?.({ level: "error", message: next.detail && next.detail !== next.message ? `${next.message}\n${next.detail}` : next.message });
    setFailure(next);
  };
  return (
    <Frame
      key={attempt}
      {...props}
      onFail={fail}
      onReloaded={() => {
        // Moving a tile in the page reloads its frame, and so can the visual itself.
        if (reloads >= MOST_LOADS) return fail({ message: "The visual keeps leaving its page." });
        setReloads(reloads + 1);
        setAttempt(attempt + 1);
      }}
    />
  );
}

interface FrameProps extends Props {
  onFail: (failure: Failure) => void;
  onReloaded: () => void;
}

function Frame(props: FrameProps) {
  const { manifest, title, data, config, theme, calendar, selection, allowed, covered } = props;
  const box = useRef<HTMLDivElement>(null);
  const frame = useRef<HTMLIFrameElement>(null);
  const session = useRef<Session | null>(null);
  const loads = useRef(0);
  const touch = useTouch();
  const latest = useRef(props);
  const [size, setSize] = useState<{ width: number; height: number } | null>(null);
  const [asked, setAsked] = useState(0);
  const [drawn, setDrawn] = useState(false);
  const [tip, setTip] = useState<Tip | null>(null);
  const tipped = tip !== null;
  useLayoutEffect(() => {
    latest.current = props;
  });

  useEffect(() => {
    const note = noteOf(latest.current.manifest.package!.frame);
    const made = new Session({
      onFail: (failure) => latest.current.onFail(failure),
      onDrawn: (elapsed) => {
        setDrawn(true);
        latest.current.onDrawn?.(elapsed);
      },
      onSelect: (next) => latest.current.onSelect(next),
      onDrill: (grain) => latest.current.onDrill(grain),
      onTooltip: setTip,
      onHeight: setAsked,
      onLog: (entry) => latest.current.onLog?.(entry),
      onDrawing: note,
    });
    session.current = made;
    const hear = (event: MessageEvent) => {
      const target = frame.current?.contentWindow;
      // From this tile's own frame, and from nothing that has an origin.
      if (!target || event.source !== target || event.origin !== "null") return;
      made.hear(event.data, () => {
        const { port1, port2 } = new MessageChannel();
        // A frame without an origin can only be addressed as "*". There is no data in this
        // message: that goes over the channel, whose other end only this page has.
        target.postMessage({ opsis: 1, type: "init", payload: null }, "*", [port2]);
        return port1;
      });
    };
    let onScreen = true;
    const tell = () => made.setVisible(onScreen && document.visibilityState === "visible");
    // Leaving in the middle of a drawing is not the visual's fault.
    const leave = () => note(false);
    const watcher = new IntersectionObserver((entries) => {
      onScreen = entries.at(-1)?.isIntersecting ?? true;
      tell();
    });
    watcher.observe(box.current!);
    window.addEventListener("message", hear);
    window.addEventListener("pagehide", leave);
    document.addEventListener("visibilitychange", tell);
    return () => {
      window.removeEventListener("message", hear);
      window.removeEventListener("pagehide", leave);
      document.removeEventListener("visibilitychange", tell);
      watcher.disconnect();
      made.close();
      session.current = null;
    };
  }, []);

  useEffect(() => {
    const watcher = new ResizeObserver((entries) => {
      const { width, height } = entries.at(-1)!.contentRect;
      const next = { width: Math.floor(width), height: Math.floor(height) };
      setSize((now) => (now?.width === next.width && now.height === next.height ? now : next));
    });
    watcher.observe(box.current!);
    return () => watcher.disconnect();
  }, []);

  // The visual does not hear when its tile scrolls away, or when something else is tapped.
  useEffect(() => {
    if (!tipped) return;
    const stopping = new AbortController();
    const options = { capture: true, passive: true, signal: stopping.signal };
    window.addEventListener("pointerdown", () => setTip(null), options);
    window.addEventListener("scroll", (event) => (event.target as Node).contains(box.current) && setTip(null), options);
    return () => stopping.abort();
  }, [tipped]);

  const height = Math.max(size?.height ?? 0, asked);
  // After every render: the session sends only what has changed.
  useEffect(() => {
    if (!size || size.width === 0 || height === 0) return;
    const context = {
      ...themeFor(theme),
      size: { width: size.width, height },
      locale: "en-AU",
      calendar,
      selection,
      canSelect: typeof allowed.select !== "string",
    };
    session.current?.update({ data, config, context }, allowed);
  });

  return (
    <div
      ref={box}
      className={`relative h-full overflow-x-hidden ${asked > (size?.height ?? 0) ? "overflow-y-auto" : "overflow-y-hidden"}`}
      onPointerLeave={() => setTip(null)}
    >
      <iframe
        ref={frame}
        sandbox="allow-scripts"
        {...(manifest.package!.page === undefined ? { src: url(manifest.package!.frame) } : { srcDoc: manifest.package!.page })}
        title={title}
        referrerPolicy="no-referrer"
        className={`block w-full border-0 ${drawn ? "" : "opacity-0"}`}
        style={{ height }}
        onLoad={() => {
          loads.current += 1;
          if (loads.current === 1) session.current?.loaded();
          else latest.current.onReloaded();
        }}
      />
      {!drawn && (
        <div data-waiting className="absolute inset-0 grid place-items-center text-xs text-zinc-500">
          Loading...
        </div>
      )}
      {covered && <div data-cover className="absolute inset-0" style={{ height }} />}
      {tip && tip.items.length > 0 && (
        <Tooltip
          tip={tip}
          frame={frame.current}
          theme={theme}
          hint={touch && !selection && typeof allowed.select !== "string" ? TAP_AGAIN : null}
        />
      )}
    </div>
  );
}

interface TooltipProps {
  tip: Tip;
  frame: HTMLIFrameElement | null;
  theme: ChartTheme;
  /** What a second tap does (backend/opsis/visuals/frame.js). */
  hint: string | null;
}

/** What the visual says of the mark under the pointer. Drawn here, so that the edge of
 * its frame does not cut it off, and as text only. */
function Tooltip({ tip, frame, theme, hint }: TooltipProps) {
  if (!frame) return null;
  const at = frame.getBoundingClientRect();
  const x = at.left + Math.min(Math.max(tip.x, 0), at.width);
  const y = at.top + Math.min(Math.max(tip.y, 0), at.height);
  const style = {
    ...(x < window.innerWidth / 2 ? { left: x + 14 } : { right: window.innerWidth - x + 14 }),
    ...(y < window.innerHeight / 2 ? { top: y + 14 } : { bottom: window.innerHeight - y + 14 }),
    background: theme.surface,
    color: theme.ink,
    borderColor: theme.grid,
  };
  return createPortal(
    <div role="tooltip" className="pointer-events-none fixed z-50 max-h-80 max-w-80 overflow-hidden rounded border px-2.5 py-1.5 text-xs shadow-md" style={style}>
      {tip.items.map(({ label, value }, index) => (
        <div key={index} className="flex justify-between gap-3">
          <span className="truncate" style={{ color: theme.inkSecondary }}>
            {label}
          </span>
          <strong className="truncate font-medium tabular-nums">{value}</strong>
        </div>
      ))}
      {hint && <p className="mt-1.5 font-semibold">{hint}</p>}
    </div>,
    frame.closest("dialog") ?? document.body, // a dialog lies over the page
  );
}
