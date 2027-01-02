import { describe, expect, it } from "vitest";
import { overlapText, type ResultColumn } from "./semantic";

const column = (name: string, label: string | null): ResultColumn => ({ name, label, type: "string", role: "dimension", format: null, grain: null });

describe("what is said where a row counts for several values", () => {
  const columns = [column("tags.tag", "Tag"), column("programs.name", null), column("gifts.total", "Total")];

  it("names the field by its label", () => {
    expect(overlapText(columns, ["tags.tag"])).toBe("One row can count for more than one Tag, so these numbers add up to more than the total.");
  });

  it("names each of several, and one without a label by its name", () => {
    expect(overlapText(columns, ["tags.tag", "programs.name"])).toContain("for more than one Tag and more than one programs.name, so");
  });
});
