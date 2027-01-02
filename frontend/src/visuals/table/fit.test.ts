import { describe, expect, it } from "vitest";
import { fitted } from "./fit";

const ends = { columns: [150, 220, 400, 500, 560, 640], rows: [56, 84, 112, 140, 168, 196, 224, 252, 280, 308] };

describe("a table where nobody can scroll", () => {
  it("stays as it is when it fits", () => {
    expect(fitted(ends, { width: 900, height: 320 })).toEqual({ zoom: 1, columns: 6, rows: 10 });
    expect(fitted(ends, { width: 640, height: 308 })).toEqual({ zoom: 1, columns: 6, rows: 10 });
  });

  it("is drawn smaller for its columns, and says how many there are when half the size is not enough", () => {
    expect(fitted(ends, { width: 352, height: 400 })).toEqual({ zoom: 0.55, columns: 6, rows: 10 });
    expect(fitted(ends, { width: 260, height: 400 })).toEqual({ zoom: 0.5, columns: 4, rows: 10 });
  });

  it("is drawn a little smaller for its rows, and only when all of them fit then", () => {
    expect(fitted(ends, { width: 900, height: 231 })).toEqual({ zoom: 0.75, columns: 6, rows: 10 });
    expect(fitted(ends, { width: 900, height: 200 })).toEqual({ zoom: 1, columns: 6, rows: 6 });
  });

  it("has one column and one row at least", () => {
    expect(fitted(ends, { width: 20, height: 10 })).toEqual({ zoom: 0.5, columns: 1, rows: 1 });
  });
});
