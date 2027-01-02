// Controls that are saved at once: they show what was chosen while it is saved, and go back
// if that fails (the error is shown by who uses them).
import { type ReactNode, useState } from "react";
import { Select } from "./ui";

function useSaved<T>(value: T, save: (value: T) => Promise<unknown>): [T, (next: T) => void] {
  const [shown, setShown] = useState<{ value: T } | null>(null);
  const change = (next: T) => {
    setShown({ value: next });
    save(next)
      .catch(() => undefined)
      .finally(() => setShown(null));
  };
  return [shown ? shown.value : value, change];
}

interface CheckboxProps {
  checked: boolean;
  save: (value: boolean) => Promise<unknown>;
  label?: string;
  disabled?: boolean;
}

export function SavedCheckbox({ checked, save, label, disabled }: CheckboxProps) {
  const [shown, change] = useSaved(checked, save);
  return <input type="checkbox" aria-label={label} checked={shown} disabled={disabled} onChange={(event) => change(event.target.checked)} />;
}

interface SelectProps {
  value: string;
  save: (value: string) => Promise<unknown>;
  label: string;
  disabled?: boolean;
  className?: string;
  children: ReactNode;
}

export function SavedSelect({ value, save, label, disabled, className, children }: SelectProps) {
  const [shown, change] = useSaved(value, save);
  return (
    <Select aria-label={label} className={className} value={shown} disabled={disabled} onChange={(event) => change(event.target.value)}>
      {children}
    </Select>
  );
}
