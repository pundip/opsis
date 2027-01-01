// The few icons of the small screens, drawn in the colour of the text around them. What
// they mean is said by the button they are in.
import type { ReactNode } from "react";

const Icon = ({ children }: { children: ReactNode }) => (
  <svg aria-hidden viewBox="0 0 20 20" className="size-5 shrink-0" fill="none" stroke="currentColor" strokeWidth={1.75} strokeLinecap="round" strokeLinejoin="round">
    {children}
  </svg>
);

export const MenuIcon = () => <Icon>{<path d="M3 5.5h14M3 10h14M3 14.5h14" />}</Icon>;
export const CloseIcon = () => <Icon>{<path d="m5 5 10 10M15 5 5 15" />}</Icon>;
export const ExpandIcon = () => <Icon>{<path d="M12 3.5h4.5V8M8 16.5H3.5V12M16.5 3.5 11.5 8.5M3.5 16.5l5-5" />}</Icon>;
export const MoreIcon = () => <Icon>{<path d="M4.5 10h.01M10 10h.01M15.5 10h.01" strokeWidth={3} />}</Icon>;
