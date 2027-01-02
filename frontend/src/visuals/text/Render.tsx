import { Markdown } from "../../lib/markdown";
import { useWhole } from "../../lib/printed";
import type { RenderProps } from "../types";

export default function Render({ config, theme }: RenderProps) {
  const [box, more] = useWhole();
  return (
    <div className="flex h-full flex-col" style={{ color: theme.ink }}>
      <div ref={box} className="min-h-0 flex-1 overflow-auto">
        <div>
          <Markdown source={typeof config.markdown === "string" ? config.markdown : ""} />
        </div>
      </div>
      {more && (
        <p className="pt-1 text-xs" style={{ color: theme.inkSecondary }}>
          There is more of this text than fits here.
        </p>
      )}
    </div>
  );
}
