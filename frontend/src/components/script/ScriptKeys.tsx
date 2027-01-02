// The keys of a script: their names, and boxes to set them. A saved value is never shown.
import { useState } from "react";
import { Badge, Button, Input } from "../ui";

interface Props {
  saved: string[];
  /** Changes that are not saved yet. Null removes a key. */
  changes: Record<string, string | null>;
  onChange: (changes: Record<string, string | null>) => void;
}

const NAME = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/;

export function ScriptKeys({ saved, changes, onChange }: Props) {
  const [name, setName] = useState("");
  const [value, setValue] = useState("");
  const names = [...new Set([...saved, ...Object.keys(changes)])].sort();
  const problem =
    name && !NAME.test(name) ? "Use letters, digits and underscores, such as API_KEY." : value && value.trim().length < 4 ? "A key has at least 4 characters." : "";

  const undo = (key: string) => onChange(Object.fromEntries(Object.entries(changes).filter(([other]) => other !== key)));

  return (
    <div>
      {names.length > 0 && (
        <ul className="mb-3 divide-y divide-zinc-200 dark:divide-zinc-800">
          {names.map((key) => {
            const change = changes[key];
            return (
              <li key={key} className="flex flex-wrap items-center gap-2 py-1.5 text-sm">
                <span className={`font-mono text-xs ${change === null ? "line-through" : ""}`}>{key}</span>
                {change === undefined ? null : <Badge tone="busy">{change === null ? "Removed when saved" : "Not saved yet"}</Badge>}
                <span className="ml-auto flex gap-1">
                  {change === undefined ? (
                    <>
                      <Button variant="ghost" aria-label={`Replace ${key}`} onClick={() => setName(key)}>
                        Replace
                      </Button>
                      <Button variant="ghost" aria-label={`Remove ${key}`} onClick={() => onChange({ ...changes, [key]: null })}>
                        Remove
                      </Button>
                    </>
                  ) : (
                    <Button variant="ghost" aria-label={`Undo the change to ${key}`} onClick={() => undo(key)}>
                      Undo
                    </Button>
                  )}
                </span>
              </li>
            );
          })}
        </ul>
      )}
      <form
        className="grid gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          if (!name || !value || problem) return;
          onChange({ ...changes, [name]: value.trim() });
          setName("");
          setValue("");
        }}
      >
        <Input aria-label="Name of the key" placeholder="API_KEY" className="font-mono" value={name} onChange={(event) => setName(event.target.value)} />
        <Input
          aria-label="Value of the key"
          type="password"
          autoComplete="new-password"
          placeholder="Its value"
          value={value}
          onChange={(event) => setValue(event.target.value)}
        />
        {problem && <p className="text-xs text-red-700 dark:text-red-400">{problem}</p>}
        <Button type="submit" disabled={!name || !value || Boolean(problem)}>
          {saved.includes(name) ? "Replace key" : "Add key"}
        </Button>
      </form>
    </div>
  );
}
