// The pages of a dashboard, as tabs at the bottom. In the editor they can be added,
// renamed, moved and removed here too.
import { type KeyboardEvent, useRef, useState } from "react";
import type { Page } from "../../lib/dashboard";
import { Button, Input } from "../ui";

export interface PageEditing {
  onAdd: () => void;
  onRename: (id: string, title: string) => void;
  onMove: (id: string, by: -1 | 1) => void;
  onRemove: (id: string) => void;
}

interface Props {
  pages: Page[];
  current: string | undefined;
  /** The id of the element that shows a page. Each tab's own id starts with it. */
  panel: string;
  onChange: (id: string) => void;
  editing?: PageEditing;
}

export function PageTabs({ pages, current, panel, onChange, editing }: Props) {
  const list = useRef<HTMLDivElement>(null);
  const [name, setName] = useState<string | null>(null);
  const at = pages.findIndex((page) => page.id === current);

  const byKey = (event: KeyboardEvent) => {
    const to = { ArrowLeft: at - 1, ArrowRight: at + 1, Home: 0, End: pages.length - 1 }[event.key];
    if (to === undefined) return;
    event.preventDefault();
    const next = (to + pages.length) % pages.length;
    onChange(pages[next]!.id);
    list.current?.querySelectorAll<HTMLElement>('[role="tab"]')[next]?.focus();
  };
  const rename = () => {
    if (current && name?.trim() && name.trim() !== pages[at]?.title) editing?.onRename(current, name.trim());
    setName(null);
  };

  return (
    <div className="sticky bottom-0 z-10 mt-3 flex flex-wrap items-center gap-2 border-t border-zinc-200 bg-zinc-50 py-1.5 phone:-mx-3 phone:px-3 dark:border-zinc-800 dark:bg-zinc-950">
      {pages.length > 0 && (
        <div ref={list} role="tablist" aria-label="Pages" className="flex min-w-0 gap-1 overflow-x-auto p-0.5" onKeyDown={byKey}>
          {pages.map((page) =>
            editing && name !== null && page.id === current ? (
              <Input
                key={page.id}
                aria-label="Name of the page"
                className="!w-40 !py-1"
                autoFocus
                maxLength={80}
                value={name}
                onFocus={(event) => event.target.select()}
                onChange={(event) => setName(event.target.value)}
                onBlur={rename}
                onKeyDown={(event) => {
                  event.stopPropagation();
                  if (event.key === "Enter") rename();
                  if (event.key === "Escape") setName(null);
                }}
              />
            ) : (
              <button
                key={page.id}
                id={`${panel}-${page.id}`}
                type="button"
                role="tab"
                aria-selected={page.id === current}
                aria-controls={panel}
                tabIndex={page.id === current ? 0 : -1}
                title={editing ? "Double-click to rename" : undefined}
                onClick={() => onChange(page.id)}
                onDoubleClick={editing ? () => setName(page.title) : undefined}
                className={`shrink-0 rounded-md px-3 py-1 text-sm touch:min-h-11 touch:px-4 ${
                  page.id === current
                    ? "bg-white font-medium shadow-sm ring-1 ring-zinc-300 dark:bg-zinc-800 dark:ring-zinc-700"
                    : "text-zinc-600 hover:bg-zinc-200/60 dark:text-zinc-400 dark:hover:bg-zinc-800/60"
                }`}
              >
                {page.title}
              </button>
            ),
          )}
        </div>
      )}
      {editing && (
        <div role="toolbar" aria-label="Pages" className="flex flex-wrap items-center gap-1">
          <Button variant="ghost" className="!px-2 !py-1" onClick={editing.onAdd}>
            + Add a page
          </Button>
          {current && (
            <>
              <Button variant="ghost" className="!px-2 !py-1" onClick={() => setName(pages[at]!.title)}>
                Rename
              </Button>
              <Button variant="ghost" className="!px-2 !py-1" disabled={at === 0} onClick={() => editing.onMove(current, -1)}>
                Move left
              </Button>
              <Button variant="ghost" className="!px-2 !py-1" disabled={at === pages.length - 1} onClick={() => editing.onMove(current, 1)}>
                Move right
              </Button>
              <Button
                variant="ghost"
                className="!px-2 !py-1"
                disabled={pages.length === 1}
                title="Removes the page and everything on it. Undo brings it back."
                onClick={() => editing.onRemove(current)}
              >
                Remove page
              </Button>
            </>
          )}
        </div>
      )}
    </div>
  );
}
