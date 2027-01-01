import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { forget, frozeBefore, noteOf } from "./frozen";

const FRAME = "/visual-frames/dots/1.0.0?v=abc";
/** Time goes by, and nothing in the page can run. */
const freeze = (ms: number) => vi.setSystemTime(Date.now() + ms);

beforeEach(() => {
  vi.useFakeTimers();
  const kept = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    get length() {
      return kept.size;
    },
    key: (index: number) => [...kept.keys()][index] ?? null,
    getItem: (key: string) => kept.get(key) ?? null,
    setItem: (key: string, value: string) => void kept.set(key, value),
    removeItem: (key: string) => void kept.delete(key),
  });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("a visual that froze the page", () => {
  it("is known at the next visit, until somebody asks for it again", () => {
    noteOf(FRAME)(true); // and its page is never seen again
    expect(frozeBefore(FRAME)).toBe(false); // it may be another tab, where it draws right now
    freeze(5_000);
    expect(frozeBefore(FRAME)).toBe(true);
    expect(frozeBefore("/visual-frames/dots/1.0.1?v=abc")).toBe(false);
    forget(FRAME);
    expect(frozeBefore(FRAME)).toBe(false);
  });

  it("is also known when the browser stopped it, and the page went on", () => {
    const note = noteOf(FRAME);
    note(true);
    freeze(12_000);
    note(false);
    vi.advanceTimersByTime(1_000);
    expect(frozeBefore(FRAME)).toBe(true);
  });

  it("is not one that has drawn, or that waits while the page goes on", () => {
    const [quick, waiting] = [noteOf(FRAME), noteOf(FRAME)];
    quick(true);
    freeze(3_000); // slow, but not too slow
    quick(false);
    waiting(true);
    vi.advanceTimersByTime(60_000); // out of sight, say
    expect(frozeBefore(FRAME)).toBe(false);
    waiting(false);
    vi.advanceTimersByTime(60_000);
    expect(frozeBefore(FRAME)).toBe(false);
    expect(localStorage.length).toBe(0);
  });

  it("is not looked for in a browser that keeps nothing", () => {
    vi.stubGlobal("localStorage", undefined);
    noteOf(FRAME)(true);
    expect(frozeBefore(FRAME)).toBe(false);
    forget(FRAME);
  });
});
