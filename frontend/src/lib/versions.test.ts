import { describe, expect, it } from "vitest";
import type { Column } from "./data";
import { type Difference, amount, differenceText, keyChoices, madeBy, rulesText, shown } from "./versions";

const NOTHING: Difference = {
  key: [], columns: [], newColumns: [], goneColumns: [], retypedColumns: [], rlsApplied: false,
  added: 0, removed: 0, changed: 0, rows: [],
};
const column = (name: string, type: string): Column => ({ name, type }) as Column;

describe("for how long versions stay", () => {
  it("is said in words", () => {
    expect(rulesText({ every: 0, daily: 30, monthly: 24 })).toBe("one version a day for 30 days and one a month for 24 months");
    expect(rulesText({ every: 7, daily: 1, monthly: 1 })).toBe(
      "every version for 7 days, one version a day for 1 day and one a month for 1 month",
    );
    expect(rulesText({ every: 0, daily: 0, monthly: 6 })).toBe("one version a month for 6 months");
  });
  it("takes whole numbers up to the most", () => {
    expect(["30", " 7 ", "", "0"].map((text) => amount(text, 30))).toEqual([30, 7, 0, 0]);
    expect(["31", "-1", "1.5", "a"].map((text) => amount(text, 30))).toEqual([null, null, null, null]);
  });
});

describe("what differs", () => {
  it("is said in words", () => {
    expect(differenceText(NOTHING)).toBe("The rows are the same.");
    expect(differenceText({ ...NOTHING, added: 1 })).toBe("1 row is new.");
    expect(differenceText({ ...NOTHING, added: 1200, removed: 1 })).toBe("1,200 rows are new and 1 row is gone.");
    expect(differenceText({ ...NOTHING, added: 2, removed: 1, changed: 3, newColumns: ["city"], retypedColumns: ["n", "m"] })).toBe(
      "3 rows changed, 2 rows are new and 1 row is gone. New columns: city. " +
        "Columns of another type, which are not compared: n, m.",
    );
  });
  it("offers the table's key first, when the table has it", () => {
    const columns = [column("id", "integer"), column("part", "string")];
    expect(keyChoices(["id"], columns)).toEqual([["id"], [], ["part"]]);
    expect(keyChoices(["id", "part"], columns)).toEqual([["id", "part"], [], ["id"], ["part"]]);
    expect(keyChoices([], columns)).toEqual([[], ["id"], ["part"]]);
    expect(keyChoices(["n"], columns)).toEqual([[], ["id"], ["part"]]);
  });
  it("shows values and how a version was made", () => {
    expect([null, "", 0, false, "x", { a: 1 }].map(shown)).toEqual(["", "", "0", "false", "x", '{"a":1}']);
    expect([madeBy("restored"), madeBy("full"), madeBy("other")]).toEqual(["brought back", "loaded whole", "other"]);
  });
});
