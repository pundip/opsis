// One imported visual in its frame, from loading to the end (ADR-042): hands it what to
// draw, passes on what it may ask for, and gives up on it when it fails, hangs or floods
// the page with messages. Without React or the DOM, so it is tested with a clock of its
// own (session.test.ts). SandboxedVisual.tsx has the frame.
import { type Context, type LogEntry, type Selection, type Tip, type VisualData, readFrameMessage } from "./messages";

/** How long each step may take, in milliseconds, while the tile can be seen. */
export const PATIENCE = { load: 30_000, ready: 5_000, draw: 5_000 };
const TOO_LATE = {
  load: "The visual did not load.",
  ready: "The visual did not start within 5 seconds.",
  draw: "The visual took more than 5 seconds to draw.",
};
export const MOST_MESSAGES = 1_000; // in a second
export const MOST_HEIGHT = 5_000;
const HEIGHT_EVERY = 250;

export interface Update {
  data: VisualData;
  config: Record<string, unknown>;
  context: Context;
}

/** What the visual may do here, by its manifest and by the dashboard. */
export interface Allowed {
  /** The fields a value can be selected of, or why none can. */
  select: string[] | string;
  /** The periods its date can be grouped by, or why it cannot. */
  drill: string[] | string;
  resize: boolean;
}

export interface Failure {
  message: string;
  detail?: string;
}

export interface Handlers {
  onFail: (failure: Failure) => void;
  /** Something has been drawn: how long it took, in milliseconds. */
  onDrawn: (elapsed: number) => void;
  onSelect: (selection: Selection | null) => void;
  onDrill: (grain: string) => void;
  onTooltip: (tip: Tip | null) => void;
  onHeight: (height: number) => void;
  onLog: (entry: LogEntry) => void;
  /** It has something to draw, or no longer does: it has drawn it, or it was given up. */
  onDrawing: (drawing: boolean) => void;
}

/** The page's end of the channel: a MessagePort. */
export interface Port {
  postMessage: (message: unknown) => void;
  close: () => void;
  onmessage: ((event: MessageEvent) => void) | null;
}

export class Session {
  private port: Port | null = null;
  private allowed: Allowed = { select: [], drill: [], resize: false };
  private wanted: Update | null = null;
  private sent: { data?: VisualData; config?: string; context: Record<string, string> } = { context: {} };
  private id = 0; // of the last update sent
  private drawn = 0; // and of the last one drawn
  private since = new Map<number, number>();
  private waiting: keyof typeof PATIENCE | null = null;
  private timer: ReturnType<typeof setTimeout> | undefined;
  private visible = true;
  private over = false;
  private second = 0;
  private heard = 0;
  private height = 0;
  private heightTimer: ReturnType<typeof setTimeout> | undefined;
  private values: { data: VisualData | undefined; field: string; known: Set<unknown> } | null = null;

  constructor(private readonly handlers: Handlers) {
    this.wait("load");
  }

  /** What to draw now. Only what differs from the last time is sent. */
  update(wanted: Update, allowed: Allowed): void {
    this.wanted = wanted;
    this.allowed = allowed;
    this.flush();
  }

  /** The frame's page is there. Its script may have said so already. */
  loaded(): void {
    if (!this.port) this.wait("ready");
  }

  /** A browser draws nothing in a page or a tile that is out of sight, so neither does a
   * visual that waits for it: that is not its fault. */
  setVisible(visible: boolean): void {
    if (visible === this.visible) return;
    this.visible = visible;
    clearTimeout(this.timer);
    if (visible && this.waiting) this.wait(this.waiting);
  }

  /** A message to the window from this very frame. Once it is ready, `connect` hands it its
   * end of a channel, and everything else goes over that. */
  hear(data: unknown, connect: () => Port): void {
    if (this.over || !this.counted()) return;
    const message = readFrameMessage(data);
    if (message?.type === "error") this.fail({ message: message.message, detail: message.stack });
    if (message?.type !== "ready" || this.port) return;
    this.port = connect();
    this.port.onmessage = (event) => this.receive(event.data);
    this.rest();
    this.flush();
  }

  /** The tile goes away. */
  close(): void {
    if (this.over) return;
    this.port?.postMessage({ opsis: 1, type: "destroy", payload: null });
    this.end();
  }

  private end(): void {
    this.over = true;
    this.rest();
    clearTimeout(this.heightTimer);
    if (this.port) this.port.onmessage = null;
    this.port?.close();
  }

  private fail(failure: Failure): void {
    if (this.over) return;
    this.end();
    this.handlers.onFail(failure);
  }

  private wait(what: keyof typeof PATIENCE): void {
    if (this.over) return;
    clearTimeout(this.timer);
    this.waiting = what;
    if (what === "draw") this.handlers.onDrawing(true);
    if (this.visible) this.timer = setTimeout(() => this.fail({ message: TOO_LATE[what] }), PATIENCE[what]);
  }

  private rest(): void {
    clearTimeout(this.timer);
    if (this.waiting === "draw") this.handlers.onDrawing(false);
    this.waiting = null;
  }

  private flush(): void {
    const { port, wanted } = this;
    if (!port || !wanted || this.over) return;
    const payload: Record<string, unknown> = {};
    if (wanted.data !== this.sent.data) payload.data = this.sent.data = wanted.data;
    const config = JSON.stringify(wanted.config);
    if (config !== this.sent.config) {
      this.sent.config = config;
      payload.config = wanted.config;
    }
    const context: Record<string, unknown> = {};
    for (const [key, value] of Object.entries(wanted.context)) {
      const text = JSON.stringify(value);
      if (text === this.sent.context[key]) continue;
      this.sent.context[key] = text;
      context[key] = value;
    }
    if (Object.keys(context).length > 0) payload.context = context;
    if (Object.keys(payload).length === 0) return;
    this.id += 1;
    this.since.set(this.id, performance.now());
    port.postMessage({ opsis: 1, type: "update", payload: { id: this.id, ...payload } });
    // One that is being drawn keeps its own time.
    if (this.waiting !== "draw") this.wait("draw");
  }

  /** Whether the frame still keeps to a reasonable number of messages. */
  private counted(): boolean {
    const second = Math.floor(performance.now() / 1000);
    if (second !== this.second) [this.second, this.heard] = [second, 0];
    this.heard += 1;
    if (this.heard <= MOST_MESSAGES) return true;
    this.fail({ message: "The visual sent messages without end." });
    return false;
  }

  private note(message: string): void {
    this.handlers.onLog({ level: "warn", message });
  }

  private receive(data: unknown): void {
    if (this.over || !this.counted()) return;
    const message = readFrameMessage(data);
    if (!message) return this.note("A message was ignored: it is not one that a visual can send, or it is too long.");
    switch (message.type) {
      case "rendered":
        return this.rendered(message.id);
      case "select":
        return this.select(message.selection);
      case "drill":
        return this.drill(message.grain);
      case "tooltip":
        return this.handlers.onTooltip(message.tip);
      case "resize":
        return this.resize(message.height);
      case "log":
        return this.handlers.onLog(message.entry);
      case "error":
        return this.fail({ message: message.message, detail: message.stack });
      case "ready":
    }
  }

  private rendered(id: number): void {
    const since = this.since.get(id);
    if (since === undefined) return;
    for (const older of this.since.keys()) if (older <= id) this.since.delete(older);
    this.drawn = id;
    // It draws only the newest of several updates that came while it was busy, and that one
    // gets its full time.
    if (this.drawn === this.id) this.rest();
    else this.wait("draw");
    this.handlers.onDrawn(performance.now() - since);
  }

  private select(selection: Selection | null): void {
    const { select } = this.allowed;
    if (typeof select === "string") return this.note(`host.select was ignored: ${select}`);
    if (!selection || selection.values.length === 0) return this.handlers.onSelect(null);
    const { field, values } = selection;
    if (!select.includes(field)) {
      return this.note(
        `host.select was ignored: no value of "${field}" can be selected. ` +
          (select.length > 0 ? `Use ${select.join(" or ")}.` : "The data has no dimension, or only a date grouped by period."),
      );
    }
    // Only what the visual was given: it cannot filter a dashboard by something it made up.
    const known = this.valuesOf(field);
    const given = values.filter((value) => known.has(value));
    if (given.length < values.length) this.note(`host.select: ${values.length - given.length} value(s) left out, which are not in the data.`);
    if (given.length > 0) this.handlers.onSelect({ field, values: given });
  }

  private valuesOf(field: string): Set<unknown> {
    const data = this.wanted?.data;
    if (!this.values || this.values.data !== data || this.values.field !== field) {
      const at = data ? data.fields.findIndex((entry) => entry.name === field) : -1;
      this.values = { data, field, known: new Set(data?.columns[at]) };
    }
    return this.values.known;
  }

  private drill(grain: string): void {
    const { drill } = this.allowed;
    if (typeof drill === "string") this.note(`host.drill was ignored: ${drill}`);
    else if (!drill.includes(grain)) this.note(`host.drill was ignored: "${grain}" is not one of ${drill.join(", ")}.`);
    else this.handlers.onDrill(grain);
  }

  private resize(height: number): void {
    if (!this.allowed.resize) return this.note('host.requestResize was ignored: "resize" is not in the capabilities of the manifest.');
    this.height = Math.min(Math.max(Math.ceil(height), 0), MOST_HEIGHT);
    // A visual whose height depends on its height could go on for ever: a few times a second
    // is enough.
    if (this.heightTimer !== undefined) return;
    const given = this.height;
    this.handlers.onHeight(given);
    this.heightTimer = setTimeout(() => {
      this.heightTimer = undefined;
      if (this.height !== given) this.resize(this.height);
    }, HEIGHT_EVERY);
  }
}
