// Tables for other tools (v3 L4, ADR-048): the text that reads a table from Python, Power BI,
// Excel or Google Sheets. An access token is never in a text or an address: each tool has a
// place of its own for it. Tested in tables.test.ts.
import { useQuery } from "@tanstack/react-query";
import { apiGet } from "./api";

export interface OpenColumn {
  name: string;
  type: "string" | "integer" | "float" | "decimal" | "boolean" | "date" | "timestamp" | "json";
  /** A time that is an instant, and the zone that it is given in. */
  timezone?: string;
}

export interface OpenTable {
  id: string;
  name: string;
  label: string;
  columns: OpenColumn[];
  dataAsOf: string;
  addresses: Record<"csv" | "json" | "parquet", string>;
}

/** One table with data, as other tools may read it. `version` is its snapshot. */
export function useOpenTable(name: string, version: string | undefined) {
  return useQuery({
    queryKey: ["open-table", name, version],
    queryFn: () => apiGet<OpenTable>(`/api/tables/${name}`),
    enabled: version !== undefined,
    retry: false,
  });
}

/** Every table that you may read from other tools. */
export function useOpenTables(enabled: boolean) {
  return useQuery({
    queryKey: ["open-tables"],
    queryFn: () => apiGet<{ tables: OpenTable[] }>("/api/tables"),
    enabled,
    retry: false,
  });
}

export const TOOLS = { python: "Python", powerbi: "Power BI", excel: "Excel", sheets: "Google Sheets" } as const;
export type Tool = keyof typeof TOOLS;

/** Whether only this computer or its own network knows an address, so that Google does not. */
export function onlyNearby(address: string): boolean {
  const host = new URL(address).hostname.replace(/^\[|\]$/g, "");
  return (
    !/[.:]/.test(host) ||
    /^(127\.|10\.|192\.168\.|169\.254\.|172\.(1[6-9]|2\d|3[01])\.|::1$|f[cd][0-9a-f]{2}:|fe80:)/i.test(host) ||
    /\.(localhost|local|lan|home|internal|test|home\.arpa)$/i.test(host)
  );
}

// ---- Python ---------------------------------------------------------------------------

const PYTHON_WORDS = new Set(
  ("and as assert async await break class continue def del elif else except finally for from global if import in io is " +
    "lambda match nonlocal not or os pass pd raise requests return try while with yield").split(" "),
);

export function pythonText(table: OpenTable, signIn: boolean): string {
  const variable = PYTHON_WORDS.has(table.name) ? `${table.name}_` : table.name;
  const some = JSON.stringify(table.columns.slice(0, 2).map((column) => column.name)).replaceAll(",", ", ");
  return `# Needs: pip install pandas pyarrow requests
import io
${signIn ? "import os\n" : ""}
import pandas as pd
import requests

answer = requests.get(
    ${JSON.stringify(table.addresses.parquet)},
${signIn ? '    headers={"Authorization": "Bearer " + os.environ["OPSIS_TOKEN"]},\n' : ""}    # To read less: params={"columns": ${some}, "limit": 1000},
    timeout=600,
)
answer.raise_for_status()
${variable} = pd.read_parquet(io.BytesIO(answer.content), dtype_backend="pyarrow")
print(${variable})
`;
}

// ---- Power BI and Excel (Power Query) ---------------------------------------------------

/** A text in Power Query's language, M. */
export function mText(text: string): string {
  const marks: Record<string, string> = { "\r": "#(cr)", "\n": "#(lf)", "\t": "#(tab)" };
  const safe = text.replaceAll("#(", "#(#)(").replaceAll('"', '""').replace(/[\r\n\t]/g, (c) => marks[c]!);
  return `"${safe}"`;
}

function mType(column: OpenColumn): string {
  switch (column.type) {
    case "integer":
      return "Int64.Type";
    case "float":
    case "decimal":
      return "type number";
    case "boolean":
      return "type logical";
    case "date":
      return "type date";
    case "timestamp":
      return column.timezone ? "type datetimezone" : "type datetime";
    default:
      return "type text";
  }
}

export function powerQueryText(table: OpenTable): string {
  const [base, path] = table.addresses.csv.split(/\/(?=api\/tables\/)/) as [string, string];
  const types = table.columns.map((column) => `        {${mText(column.name)}, ${mType(column)}}`).join(",\n");
  return `let
    Source = Csv.Document(
        Web.Contents(${mText(base)}, [RelativePath = ${mText(path)}, Timeout = #duration(0, 0, 30, 0)]),
        [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]
    ),
    Named = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),
    Empty = Table.ReplaceValue(Named, "", null, Replacer.ReplaceValue, Table.ColumnNames(Named)),
    Typed = Table.TransformColumnTypes(Empty, {
${types}
    }, "en-US")
in
    Typed
`;
}

// ---- Google Sheets (Apps Script) ----------------------------------------------------------

/** Rows in one request: Google takes at most 50 MB, and a script has six minutes. */
const partOf = (columns: number) => Math.max(500, Math.min(10_000, Math.floor(100_000 / columns / 500) * 500));

export function appsScriptText(table: OpenTable): string {
  const list = (columns: OpenColumn[]) => JSON.stringify(columns.map((column) => column.name)).replaceAll('","', '", "');
  const text = table.columns.filter((column) => column.type === "string" || column.type === "json");
  const instants = table.columns.filter((column) => column.timezone);
  return `const ADDRESS = ${JSON.stringify(table.addresses.json)};
const SHEET = ${JSON.stringify(table.name)};
const COLUMNS = ${list(table.columns)};
const TEXT = ${list(text)}; // stays text: 0800 keeps its zero, and no text becomes a formula
const INSTANTS = ${list(instants)}; // shown in the spreadsheet's own time zone
const PART = ${partOf(table.columns.length)}; // rows in one request

function read_${table.name}() {
  const token = PropertiesService.getScriptProperties().getProperty("OPSIS_TOKEN");
  const rows = [];
  let version = "";
  let part;
  do {
    const answer = UrlFetchApp.fetch(
      ADDRESS + "?limit=" + PART + "&offset=" + rows.length + "&version=" + version,
      { headers: { Authorization: "Bearer " + token } },
    );
    const headers = answer.getHeaders();
    version = headers["Opsis-Version"] || headers["opsis-version"];
    part = JSON.parse(answer.getContentText());
    for (const row of part) {
      rows.push(COLUMNS.map((name) => {
        if (row[name] === null || row[name] === undefined) return "";
        return INSTANTS.includes(name) ? new Date(row[name]) : row[name];
      }));
    }
  } while (part.length === PART);

  const book = SpreadsheetApp.getActive();
  const sheet = book.getSheetByName(SHEET) || book.insertSheet(SHEET);
  const moreRows = rows.length + 1 - sheet.getMaxRows();
  if (moreRows > 0) sheet.insertRowsAfter(sheet.getMaxRows(), moreRows);
  const moreColumns = COLUMNS.length - sheet.getMaxColumns();
  if (moreColumns > 0) sheet.insertColumnsAfter(sheet.getMaxColumns(), moreColumns);
  sheet.clearContents();
  for (const name of TEXT) {
    sheet.getRange(1, COLUMNS.indexOf(name) + 1, sheet.getMaxRows()).setNumberFormat("@");
  }
  sheet.getRange(1, 1, rows.length + 1, COLUMNS.length).setValues([COLUMNS, ...rows]);
}
`;
}

/** The text for a tool. `signIn`: whether this Opsis asks who is there. */
export function textFor(tool: Tool, table: OpenTable, signIn: boolean): string {
  if (tool === "python") return pythonText(table, signIn);
  return tool === "sheets" ? appsScriptText(table) : powerQueryText(table);
}
