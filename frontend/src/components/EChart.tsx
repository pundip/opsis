// A thin React wrapper around ECharts (canvas renderer, only the chart types we use).
import { BarChart, LineChart, PieChart, ScatterChart } from "echarts/charts";
import { AriaComponent, GridComponent, LegendComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { LabelLayout } from "echarts/features";
import { CanvasRenderer } from "echarts/renderers";
import { useContext, useEffect, useRef } from "react";
import { type Room, withWholeLegend } from "../lib/chartRoom";
import { type Choice, followFingers } from "../lib/fingers";
import { Printed } from "../lib/printed";

echarts.use([
  BarChart, LineChart, PieChart, ScatterChart,
  GridComponent, TooltipComponent, LegendComponent, AriaComponent, LabelLayout, CanvasRenderer,
]);

interface Props {
  /** As a function, it depends on the room there is, and gives the same object for the same. */
  option: echarts.EChartsCoreOption | ((room: Room) => echarts.EChartsCoreOption);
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
  const wanted = useRef(option);
  wanted.current = option;
  const drawn = useRef<echarts.EChartsCoreOption | null>(null);
  const printed = useRef(useContext(Printed)); // for good, or not at all

  const draw = (resized = false) => {
    const instance = chart.current;
    const room = { width: instance?.getWidth() ?? 0, height: instance?.getHeight() ?? 0 };
    if (!instance || room.width === 0 || room.height === 0) return; // drawn once it has a size
    const now = typeof wanted.current === "function" ? wanted.current(room) : wanted.current;
    if (now === drawn.current && !printed.current) return;
    if (printed.current) instance.setOption({ ...withWholeLegend(now, room), animation: false }, true);
    // Names that take another place as the chart is resized follow it at once.
    else instance.setOption(resized && drawn.current ? { ...now, animation: false } : now, true);
    drawn.current = now;
    fingers.current?.redrawn();
  };

  useEffect(() => {
    const instance = echarts.init(element.current!);
    const touch = followFingers(element.current!, instance, (index) => choices.current?.(index));
    chart.current = instance;
    fingers.current = touch;
    instance.on("click", (event) => {
      if (!touch.used()) choices.current?.((event as { dataIndex: number }).dataIndex)?.choose();
    });
    const observer = new ResizeObserver(() => {
      instance.resize();
      draw(true);
    });
    observer.observe(element.current!);
    return () => {
      observer.disconnect();
      touch.stop();
      instance.dispose();
      chart.current = null;
      drawn.current = null;
    };
  }, []);

  useEffect(() => draw(), [option]);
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
