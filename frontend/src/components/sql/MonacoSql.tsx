// Monaco for SQL (SQL Lab and the transform editor) and for Python scripts, bundled locally
// like the JSON and YAML editors. In SQL it suggests the tables you may read, their columns
// (after "alias." too) and the columns of `prev`, in Python what `opsis` offers. It marks
// where an error is.
import * as monaco from "monaco-editor/editor";
import "monaco-editor/editor/browser/coreCommands";
import "monaco-editor/editor/contrib/bracketMatching/browser/bracketMatching";
import "monaco-editor/editor/contrib/clipboard/browser/clipboard";
import "monaco-editor/editor/contrib/comment/browser/comment";
import "monaco-editor/editor/contrib/contextmenu/browser/contextmenu";
import "monaco-editor/editor/contrib/cursorUndo/browser/cursorUndo";
import "monaco-editor/editor/contrib/find/browser/findController";
import "monaco-editor/editor/contrib/gotoError/browser/gotoError";
import "monaco-editor/editor/contrib/hover/browser/hoverContribution";
import "monaco-editor/editor/contrib/indentation/browser/indentation";
import "monaco-editor/editor/contrib/linesOperations/browser/linesOperations";
import "monaco-editor/editor/contrib/multicursor/browser/multicursor";
import "monaco-editor/editor/contrib/suggest/browser/suggestController";
import "monaco-editor/editor/contrib/wordOperations/browser/wordOperations";
import "monaco-editor/languages/definitions/python/register";
import "monaco-editor/languages/definitions/sql/register";
import EditorWorker from "monaco-editor/editor/editor.worker?worker";
import { useEffect, useRef } from "react";
import { OFFERED } from "../../lib/scripts";
import { type SchemaTable, suggestionsAt } from "../../lib/transforms";

const scope = globalThis as { MonacoEnvironment?: monaco.Environment };
scope.MonacoEnvironment ??= { getWorker: () => new EditorWorker() };

interface Context {
  schema: SchemaTable[];
  prevColumns: { name: string; type: string }[];
}

// What each open editor may suggest, by its model. One provider serves them all.
const contexts = new Map<string, Context>();
let registered = false;

function register() {
  if (registered) return;
  registered = true;
  monaco.languages.registerCompletionItemProvider("sql", {
    triggerCharacters: ["."],
    provideCompletionItems(model, position) {
      const context = contexts.get(model.uri.toString());
      if (!context) return { suggestions: [] };
      const word = model.getWordUntilPosition(position);
      const range = new monaco.Range(position.lineNumber, word.startColumn, position.lineNumber, word.endColumn);
      const before = model.getValueInRange(new monaco.Range(1, 1, position.lineNumber, position.column));
      const found = suggestionsAt(before, model.getValue(), context.schema, context.prevColumns);
      const kinds = {
        table: monaco.languages.CompletionItemKind.Struct,
        column: monaco.languages.CompletionItemKind.Field,
        keyword: monaco.languages.CompletionItemKind.Keyword,
      };
      const order = { column: "0", table: "1", keyword: "2" };
      return {
        suggestions: found.map((item) => ({
          label: item.label,
          kind: kinds[item.kind],
          detail: item.detail,
          insertText: item.insert,
          sortText: `${order[item.kind]}${item.label}`,
          range,
        })),
      };
    },
  });
  monaco.languages.registerCompletionItemProvider("python", {
    triggerCharacters: ["."],
    provideCompletionItems(model, position) {
      const word = model.getWordUntilPosition(position);
      const before = model.getLineContent(position.lineNumber).slice(0, word.startColumn - 1);
      if (!/\bopsis\.$/.test(before)) return { suggestions: [] };
      const range = new monaco.Range(position.lineNumber, word.startColumn, position.lineNumber, word.endColumn);
      return {
        suggestions: OFFERED.map((item) => ({
          label: item.name,
          kind: monaco.languages.CompletionItemKind.Function,
          documentation: item.says,
          insertText: item.insert,
          insertTextRules: monaco.languages.CompletionItemInsertTextRule.InsertAsSnippet,
          range,
        })),
      };
    },
  });
}

const NO_TABLES: SchemaTable[] = [];

export interface SqlMarker {
  line: number | null;
  column: number | null;
  message: string;
}

interface Props {
  value: string;
  onChange: (value: string) => void;
  dark: boolean;
  label: string;
  language?: "sql" | "python";
  schema?: SchemaTable[];
  prevColumns?: { name: string; type: string }[];
  /** Where the last run failed, marked in the text. */
  marker?: SqlMarker | null;
  /** Ctrl+Enter (Cmd+Enter on a Mac). */
  onRun?: () => void;
  height?: number;
  readOnly?: boolean;
}

export default function MonacoSql({
  value, onChange, dark, label, language = "sql", schema = NO_TABLES, prevColumns, marker, onRun, height = 220, readOnly,
}: Props) {
  const element = useRef<HTMLDivElement>(null);
  const editor = useRef<monaco.editor.IStandaloneCodeEditor | null>(null);
  const changed = useRef(onChange);
  changed.current = onChange;
  const run = useRef(onRun);
  run.current = onRun;
  const applying = useRef(false);

  useEffect(() => {
    register();
    const instance = monaco.editor.create(element.current!, {
      value,
      language,
      automaticLayout: true,
      minimap: { enabled: false },
      scrollBeyondLastLine: false,
      fontSize: 13,
      tabSize: language === "python" ? 4 : 2,
      wordWrap: "on",
      readOnly,
      ariaLabel: label,
      fixedOverflowWidgets: true,
    });
    editor.current = instance;
    instance.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.Enter, () => run.current?.());
    const subscription = instance.onDidChangeModelContent(() => {
      if (!applying.current) changed.current(instance.getValue());
    });
    return () => {
      const model = instance.getModel();
      if (model) contexts.delete(model.uri.toString());
      subscription.dispose();
      instance.dispose();
      editor.current = null;
    };
    // The editor is created once; later changes are applied below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const model = editor.current?.getModel();
    if (model) contexts.set(model.uri.toString(), { schema, prevColumns: prevColumns ?? [] });
  }, [schema, prevColumns]);

  useEffect(() => {
    const instance = editor.current;
    if (instance && instance.getValue() !== value) {
      applying.current = true;
      instance.setValue(value);
      applying.current = false;
    }
  }, [value]);

  useEffect(() => {
    editor.current?.updateOptions({ readOnly });
  }, [readOnly]);

  useEffect(() => {
    const model = editor.current?.getModel();
    if (!model) return;
    if (!marker) {
      monaco.editor.setModelMarkers(model, "opsis", []);
      return;
    }
    const line = Math.min(Math.max(marker.line ?? 1, 1), model.getLineCount());
    const start = marker.column ? Math.max(marker.column, 1) : 1;
    const end = marker.column ? start + Math.max(model.getWordAtPosition({ lineNumber: line, column: start })?.word.length ?? 1, 1) : model.getLineMaxColumn(line);
    monaco.editor.setModelMarkers(model, "opsis", [
      { severity: monaco.MarkerSeverity.Error, message: marker.message, startLineNumber: line, startColumn: start, endLineNumber: line, endColumn: end },
    ]);
  }, [marker]);

  useEffect(() => {
    monaco.editor.setTheme(dark ? "vs-dark" : "vs");
  }, [dark]);

  return (
    <div
      ref={element}
      data-testid={`${language}-editor`}
      style={{ height }}
      className="w-full overflow-hidden rounded-md border border-zinc-300 dark:border-zinc-700"
    />
  );
}
