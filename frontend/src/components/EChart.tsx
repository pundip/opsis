// A thin React wrapper around ECharts (canvas renderer, only the chart types we use).
import { BarChart, LineChart, PieChart, ScatterChart } from "echarts/charts";
import { AriaComponent, GridComponent, LegendComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { useEffect, useRef } from "react";
import { type Choice, followFingers } from "../lib/fingers";

echarts.use([
  BarChart, LineChart, PieChart, ScatterChart,
  GridComponent, TooltipComponent, LegendComponent, AriaComponent, CanvasRenderer,
]);

interface Props {
  option: echarts.EChartsCoreOption;
  label: string;
  /** What a click on a mark selects, by its index in the chart. */
  choiceAt?: (index: number) => Choice | undefined;
}

export function EChart({ option, label, choiceAt }: Props) {
  const element = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const fingers = useRef<ReturnType<typeof followFingers> | null>(null);
  const choices = useRef(choiceAt);
  choices.current = choiceAt;

  useEffect(() => {
    const instance = echarts.init(element.current!);
    const touch = followFingers(element.current!, instance, (index) => choices.current?.(index));
    chart.current = instance;
    fingers.current = touch;
    instance.on("click", (event) => {
      if (!touch.used()) choices.current?.((event as { dataIndex: number }).dataIndex)?.choose();
    });
    const observer = new ResizeObserver(() => instance.resize());
    observer.observe(element.current!);
    return () => {
      observer.disconnect();
      touch.stop();
      instance.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    chart.current?.setOption(option, true);
    fingers.current?.redrawn();
  }, [option]);
  useEffect(() => fingers.current?.refresh());

  return (
    <div
      ref={element}
      role="img"
      aria-label={label}
      className={`h-full w-full touch-pan-y ${choiceAt ? "cursor-pointer" : ""}`}
    />
  );
}
