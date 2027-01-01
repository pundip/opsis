import { type ReactNode, useState } from "react";
import { Button } from "./ui";

async function copy(text: string): Promise<void> {
  if (navigator.clipboard) return navigator.clipboard.writeText(text);
  // A page that came over plain http from another computer has no clipboard: the old way.
  const box = document.createElement("textarea");
  box.value = text;
  document.body.append(box);
  box.select();
  const done = document.execCommand("copy");
  box.remove();
  if (!done) throw new Error("not copied");
}

export function CopyButton({ text, children, variant, disabled }: { text: () => string; children: ReactNode; variant?: "primary" | "secondary"; disabled?: boolean }) {
  const [state, setState] = useState<"" | "Copied" | "Could not copy">("");
  return (
    <Button
      variant={variant}
      disabled={disabled}
      onClick={() => {
        void copy(text()).then(
          () => setState("Copied"),
          () => setState("Could not copy"),
        );
        window.setTimeout(() => setState(""), 2_500);
      }}
    >
      {state || children}
    </Button>
  );
}
