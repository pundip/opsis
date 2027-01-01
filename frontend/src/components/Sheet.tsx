// Dialogs that suit a phone: a sheet that comes up from the bottom, and one that takes the
// whole screen. Both are modal <dialog>s, so the browser keeps the focus inside, and
// Escape, Android's Back and a tap beside them close them.
import { type CSSProperties, type ReactNode, useEffect, useId, useRef } from "react";
import type { ChartTheme } from "../lib/theme";
import { Button } from "./ui";

interface ModalProps {
  /** Its name, for screen readers: the id of its heading. */
  labelledBy: string;
  onClose: () => void;
  className: string;
  style?: CSSProperties;
  children: ReactNode;
}

/** It is open for as long as it is rendered. */
export function Modal({ labelledBy, onClose, className, style, children }: ModalProps) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current!;
    const before = document.activeElement;
    // The dialog itself gets the focus. Its first field would bring up a phone's keyboard.
    element.setAttribute("autofocus", "");
    if (!element.open) element.showModal();
    element.focus();
    return () => {
      element.close();
      // The browser gives the focus back when a dialog closes, but not when it is taken away.
      if (before instanceof HTMLElement && before.isConnected) before.focus({ preventScroll: true });
    };
  }, []);
  return (
    <dialog
      ref={dialog}
      tabIndex={-1}
      aria-labelledby={labelledBy}
      className={`opsis-modal text-zinc-900 dark:text-zinc-100 ${className}`}
      style={style}
      // Not for a dialog in it, nor for one that is open again by the time this is heard.
      onClose={(event) => event.target === event.currentTarget && !event.currentTarget.open && onClose()}
      // The dialog itself is hit only beside what is in it: on its backdrop.
      onClick={(event) => event.target === event.currentTarget && onClose()}
    >
      {children}
    </dialog>
  );
}

interface SheetProps {
  title: string;
  onClose: () => void;
  /** Beside Done, such as Clear. */
  action?: ReactNode;
  /** The colours of a dashboard, which can differ from the app's. */
  theme?: ChartTheme;
  children: ReactNode;
}

export function Sheet({ title, onClose, action, theme, children }: SheetProps) {
  const heading = useId();
  const body = useRef<HTMLDivElement>(null);

  // A phone's keyboard lies over the page without making it smaller: stay above it.
  useEffect(() => {
    const screen = window.visualViewport;
    const sheet = body.current?.closest("dialog");
    if (!screen || !sheet) return;
    const fit = () => {
      const keyboard = Math.max(0, window.innerHeight - screen.height - screen.offsetTop);
      // A few pixels are a zoomed page, or its rounding.
      sheet.style.setProperty("--keyboard", keyboard > 80 && screen.scale <= 1.01 ? `${Math.round(keyboard)}px` : "0px");
    };
    fit();
    screen.addEventListener("resize", fit);
    screen.addEventListener("scroll", fit);
    return () => {
      screen.removeEventListener("resize", fit);
      screen.removeEventListener("scroll", fit);
    };
  }, []);

  return (
    <Modal
      labelledBy={heading}
      onClose={onClose}
      className="opsis-sheet"
      style={theme && { background: theme.surface, color: theme.ink, colorScheme: theme.mode }}
    >
      <div className="flex min-h-0 flex-col">
        <h2 id={heading} className="px-4 pt-4 pb-2 text-base font-semibold break-words">
          {title}
        </h2>
        <div ref={body} className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 pb-3">
          {children}
        </div>
        <div className="flex gap-2 border-t px-4 py-2.5" style={{ borderColor: theme?.grid ?? "var(--sheet-line)" }}>
          {action}
          <Button variant="primary" className="ml-auto min-h-11 min-w-28" onClick={onClose}>
            Done
          </Button>
        </div>
      </div>
    </Modal>
  );
}
