// Shared renderer for the bar, line, area and combo visuals.
import { useMemo } from "react";
import { EChart } from "../components/EChart";
import { cartesianOption } from "../lib/chartOptions";
import { choicesOf } from "./choices";
import type { RenderProps } from "./types";

export function Cartesian({ kind, ...props }: RenderProps & { kind: "bar" | "line" | "area" | "combo" }) {
  const { data, item, config, theme, calendar } = props;
  const result = useMemo(
    () => cartesianOption(kind, { data, item, config, theme, calendar }),
    [kind, data, item, config, theme, calendar],
  );
  return <EChart option={result.fit ?? result.option} label={`${item.title ?? kind} chart`} choiceAt={choicesOf(result, props)} />;
}
