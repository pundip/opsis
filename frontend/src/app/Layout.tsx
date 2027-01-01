// The frame around every page: the menu beside it, or on a screen with no room for that, a
// compact header whose button opens the same menu (ADR-043).
import { useId, useState } from "react";
import { NavLink, useLocation } from "react-router-dom";
import { Modal } from "../components/Sheet";
import { CloseIcon, MenuIcon } from "../components/icons";
import { useSignOut } from "../lib/access";
import type { AppConfig, Me } from "../lib/config";
import type { NavItem } from "../lib/nav";
import { useCompact } from "../lib/screen";

interface MenuProps {
  config: AppConfig;
  me: Me;
  items: NavItem[];
}

interface Props extends MenuProps {
  children: React.ReactNode;
}

const linkClass = ({ isActive }: { isActive: boolean }) =>
  [
    "block rounded-md px-3 py-1.5 text-sm compact:py-3",
    isActive
      ? "bg-zinc-200/70 font-medium text-zinc-950 dark:bg-zinc-800 dark:text-white"
      : "text-zinc-600 hover:bg-zinc-200/50 dark:text-zinc-400 dark:hover:bg-zinc-800/60",
  ].join(" ");

function Brand({ config, className }: { config: AppConfig; className: string }) {
  return (
    <NavLink to="/" className={`flex items-center gap-2 px-2 ${className}`}>
      <span className="grid size-7 shrink-0 place-items-center rounded-md bg-brand text-sm font-bold text-white dark:text-zinc-950">
        {config.appName.slice(0, 1)}
      </span>
      <span className="truncate text-base font-semibold">{config.appName}</span>
    </NavLink>
  );
}

/** The links, and under them who is signed in. */
function Menu({ config, me, items }: MenuProps) {
  const groups = ["Build", "Admin"] as const;
  const signOut = useSignOut();
  const own = "text-brand underline compact:flex compact:min-h-11 compact:items-center compact:text-sm";
  return (
    <>
      <nav aria-label="Main" className="flex-1 space-y-5">
        <NavLink to="/" end className={linkClass}>
          Home
        </NavLink>
        {groups.map((group) => {
          const links = items.filter((item) => item.group === group);
          if (links.length === 0) return null;
          return (
            <div key={group}>
              <p className="px-3 pb-1 text-xs font-medium uppercase tracking-wide text-zinc-500">{group}</p>
              {links.map((item) => (
                <NavLink key={item.path} to={item.path} className={linkClass}>
                  {item.label}
                </NavLink>
              ))}
            </div>
          );
        })}
        <NavLink to="/docs/guide" className={linkClass}>
          Help
        </NavLink>
      </nav>
      <div className="border-t border-zinc-200 px-2 pt-3 text-xs text-zinc-500 compact:mt-5 dark:border-zinc-800">
        <p className="truncate font-medium text-zinc-700 dark:text-zinc-300">{me.displayName}</p>
        <p className="truncate">
          {me.role} · v{config.version}
        </p>
        <nav aria-label="Your account" className="mt-2 flex flex-wrap gap-x-3 gap-y-1 compact:gap-x-5">
          <NavLink to="/account" className={own}>
            Account
          </NavLink>
          <NavLink to="/tokens" className={own}>
            Access tokens
          </NavLink>
          {config.authMode !== "none" && (
            <button type="button" className={own} onClick={() => signOut.mutate()}>
              Sign out
            </button>
          )}
        </nav>
      </div>
    </>
  );
}

function CompactHeader(props: MenuProps) {
  // On the page where it was opened: a link in it leads away, and the menu is done.
  const { pathname } = useLocation();
  const [openAt, setOpenAt] = useState<string | null>(null);
  const heading = useId();
  const close = () => setOpenAt(null);
  return (
    <header className="flex h-14 items-center border-b border-zinc-200 bg-white px-1 dark:border-zinc-800 dark:bg-zinc-900">
      <button type="button" aria-haspopup="dialog" aria-label="Menu" className="grid size-12 shrink-0 place-items-center" onClick={() => setOpenAt(pathname)}>
        <MenuIcon />
      </button>
      <Brand config={props.config} className="min-h-11 min-w-0" />
      {openAt === pathname && (
        <Modal labelledBy={heading} onClose={close} className="opsis-drawer">
          <div className="flex min-h-full flex-col px-3 pb-4" onClick={(event) => (event.target as Element).closest("a") && close()}>
            <div className="mb-2 flex h-14 items-center justify-between">
              <h2 id={heading} className="px-3 text-base font-semibold">
                Menu
              </h2>
              <button type="button" aria-label="Close the menu" className="grid size-11 place-items-center" onClick={close}>
                <CloseIcon />
              </button>
            </div>
            <Menu {...props} />
          </div>
        </Modal>
      )}
    </header>
  );
}

export function Layout({ children, ...menu }: Props) {
  const { config } = menu;
  const compact = useCompact();
  return (
    <div className="flex min-h-screen compact:flex-col">
      {compact ? (
        <CompactHeader {...menu} />
      ) : (
        <aside className="flex w-56 shrink-0 flex-col border-r border-zinc-200 bg-white px-3 py-4 dark:border-zinc-800 dark:bg-zinc-900">
          <Brand config={config} className="mb-5" />
          <Menu {...menu} />
        </aside>
      )}
      <div className="flex min-w-0 flex-1 flex-col">
        {!compact && (
          <header className="flex h-12 items-center justify-end gap-2 border-b border-zinc-200 bg-white px-5 dark:border-zinc-800 dark:bg-zinc-900">
            <span className="rounded-full border border-zinc-300 px-2.5 py-0.5 text-xs text-zinc-600 dark:border-zinc-700 dark:text-zinc-400">
              {config.deployMode} mode
            </span>
          </header>
        )}
        <main className="min-w-0 flex-1 p-6 phone:p-3">{children}</main>
      </div>
    </div>
  );
}
