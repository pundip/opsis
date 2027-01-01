// What the parts of a slicer share.
import { type CSSProperties, useEffect, useState } from "react";
import type { SlicerOffer } from "../../../lib/dashboard";
import type { ChartTheme } from "../../../lib/theme";
import type { TileProps } from "../ItemFrame";

/** What every kind of slicer is given. */
export interface SlicerProps extends TileProps {
  name: string;
  /** What its field offers, narrowed by the other filters. */
  offer: SlicerOffer;
  selected: unknown;
  /** Null clears it. */
  select: (next: unknown) => void;
}

/** A control in the dashboard's colours. They can differ from the app's. */
export const CONTROL = "min-w-0 rounded-md border px-2 py-1 text-sm touch:min-h-11";
export const controlStyle = (theme: ChartTheme): CSSProperties => ({
  background: theme.surface,
  color: theme.ink,
  borderColor: theme.axis,
  colorScheme: theme.mode,
});

/** A value once it has stayed the same for a moment: when typing pauses. */
export function useRested<T>(value: T, delay = 250): T {
  const [rested, setRested] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setRested(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return rested;
}
