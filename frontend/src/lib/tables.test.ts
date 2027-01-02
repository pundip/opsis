import { describe, expect, it } from "vitest";
import { type OpenTable, appsScriptText, mText, onlyNearby, powerQueryText, pythonText, textFor } from "./tables";

const table: OpenTable = {
  id: "1",
  name: "gifts",
  label: "Gifts",
  columns: [
    { name: "id", type: "integer" },
    { name: 'the "code"', type: "string" },
    { name: "amount", type: "decimal" },
    { name: "day", type: "date" },
    { name: "at", type: "timestamp" },
    { name: "seen", type: "timestamp", timezone: "UTC" },
    { name: "yes", type: "boolean" },
  ],
  dataAsOf: "2026-07-01T00:00:00Z",
  addresses: {
    csv: "https://bi.example.org/opsis/api/tables/gifts.csv",
    json: "https://bi.example.org/opsis/api/tables/gifts.json",
    parquet: "https://bi.example.org/opsis/api/tables/gifts.parquet",
  },
};

describe("the texts for other tools", () => {
  it("never has a token, and says where it goes", () => {
    expect(pythonText(table, true)).toContain('"Bearer " + os.environ["OPSIS_TOKEN"]');
    expect(appsScriptText(table)).toContain('getProperty("OPSIS_TOKEN")');
    for (const tool of ["python", "powerbi", "excel", "sheets"] as const) {
      expect(textFor(tool, table, true)).not.toMatch(/opsis_pat_|[?&]token=/);
    }
    // Without a sign-in there is nothing to send.
    expect(pythonText(table, false)).not.toMatch(/Authorization|import os/);
  });

  it("is Python that can be run", () => {
    const text = pythonText(table, true);
    expect(text).toContain('    "https://bi.example.org/opsis/api/tables/gifts.parquet",\n    headers=');
    expect(text).toContain('params={"columns": ["id", "the \\"code\\""], "limit": 1000}');
    expect(text).toContain("\ngifts = pd.read_parquet(");
    expect(pythonText({ ...table, name: "class" }, true)).toContain("\nclass_ = pd.read_parquet(");
  });

  it("gives Power Query every column's type", () => {
    const text = powerQueryText(table);
    expect(text).toContain('Web.Contents("https://bi.example.org/opsis", [RelativePath = "api/tables/gifts.csv"');
    expect(text).toContain(`        {"id", Int64.Type},
        {"the ""code""", type text},
        {"amount", type number},
        {"day", type date},
        {"at", type datetime},
        {"seen", type datetimezone},
        {"yes", type logical}
    }, "en-US")`);
    expect(mText('a "b" #(lf)\nc')).toBe('"a ""b"" #(#)(lf)#(lf)c"');
  });

  it("knows which addresses Google cannot reach", () => {
    for (const host of ["localhost:8080", "127.0.0.1", "192.168.1.20:8080", "172.20.0.3", "opsis", "opsis.local", "[::1]", "nas.home.arpa"]) {
      expect(onlyNearby(`http://${host}/api/tables/gifts.csv`), host).toBe(true);
    }
    for (const host of ["bi.example.org", "172.32.0.1", "8.8.8.8", "localhost.example.org"]) {
      expect(onlyNearby(`https://${host}/opsis/api/tables/gifts.csv`), host).toBe(false);
    }
  });
});

/** Runs the Apps Script against stand-ins for Google's services, and returns the sheet. */
function run(text: string, all: Record<string, unknown>[], size = [1000, 26], version: (request: number) => string = () => "v1") {
  const sheet = { rows: size[0]!, columns: size[1]!, cells: [] as unknown[][], formats: {} as Record<number, string> };
  const asked: string[] = [];
  const page = {
    getMaxRows: () => sheet.rows,
    getMaxColumns: () => sheet.columns,
    insertRowsAfter: (_: number, more: number) => (sheet.rows += more),
    insertColumnsAfter: (_: number, more: number) => (sheet.columns += more),
    clearContents: () => (sheet.cells = []),
    getRange: (row: number, column: number, rows = 1, columns = 1) => {
      if (row + rows - 1 > sheet.rows || column + columns - 1 > sheet.columns) throw new Error("outside the sheet");
      return {
        setNumberFormat: (format: string) => (sheet.formats[column] = format),
        setValues: (values: unknown[][]) => {
          if (values.length !== rows || values.some((v) => v.length !== columns)) throw new Error("another size");
          sheet.cells = values;
        },
      };
    },
  };
  const services = {
    PropertiesService: { getScriptProperties: () => ({ getProperty: () => "secret" }) },
    SpreadsheetApp: { getActive: () => ({ getSheetByName: () => null, insertSheet: () => page }) },
    UrlFetchApp: {
      fetch: (address: string, options: { headers: Record<string, string> }) => {
        expect(options.headers.Authorization).toBe("Bearer secret");
        asked.push(address);
        const query = new URL(address).searchParams;
        const now = version(asked.length);
        if (query.get("version") && query.get("version") !== now) throw new Error("409");
        const from = Number(query.get("offset"));
        const part = all.slice(from, from + Number(query.get("limit")));
        return { getHeaders: () => ({ "opsis-version": now }), getContentText: () => JSON.stringify(part) };
      },
    },
  };
  new Function(...Object.keys(services), `${text}\nread_gifts();`)(...Object.values(services));
  return { sheet, asked };
}

describe("the Apps Script", () => {
  const row = (id: number) => ({
    id, 'the "code"': "0800", amount: 12.5, day: "2026-07-01", at: "2026-07-01 09:30:00", seen: "2026-06-30 23:30:00.5Z", yes: null,
  });
  const text = appsScriptText(table);
  const part = Number(/PART = (\d+)/.exec(text)![1]);

  it("puts every row on the sheet, in parts that belong together", () => {
    const { sheet, asked } = run(text, Array.from({ length: part + 3 }, (_, i) => row(i)), [5, 3]);
    expect(asked.map((a) => new URL(a).search)).toEqual([
      `?limit=${part}&offset=0&version=`,
      `?limit=${part}&offset=${part}&version=v1`,
    ]);
    expect(sheet.cells.length).toBe(part + 4);
    expect(sheet.cells[0]).toEqual(table.columns.map((column) => column.name));
    const instant = new Date(Date.UTC(2026, 5, 30, 23, 30, 0, 500));
    expect(sheet.cells[1]).toEqual([0, "0800", 12.5, "2026-07-01", "2026-07-01 09:30:00", instant, ""]);
    expect(sheet.formats).toEqual({ 2: "@" }); // text only
  });

  it("leaves the sheet as it was when the table changes on the way", () => {
    const rows = Array.from({ length: part + 3 }, (_, i) => row(i));
    expect(() => run(text, rows, undefined, (n) => `v${n}`)).toThrow("409");
  });

  it("works for a table without rows, and asks for smaller parts of a wide one", () => {
    expect(run(text, []).sheet.cells).toEqual([table.columns.map((column) => column.name)]);
    const wide = { ...table, columns: Array.from({ length: 100 }, (_, i) => ({ name: `c${i}`, type: "string" as const })) };
    expect(appsScriptText(wide)).toContain("const PART = 1000;");
  });
});
