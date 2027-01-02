import { useMemo } from "react";
import { EChart } from "../../components/EChart";
import { pieOption } from "../../lib/chartOptions";
import { choicesOf } from "../choices";
import type { RenderProps } from "../types";

export default function Render(props: RenderProps) {
  const { data, item, config, theme, calendar } = props;
  const result = useMemo(
    () => pieOption({ data, item, config, theme, calendar }),
    [data, item, config, theme, calendar],
  );
  return <EChart option={result.fit ?? result.option} label={`${item.title ?? "Pie"} chart`} choiceAt={choicesOf(result, props)} />;
}
