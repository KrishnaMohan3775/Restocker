import { ChevronsLeft, ChevronsRight, X } from "lucide-react";
import { NavLink } from "react-router-dom";

import { Logo } from "@/components/brand/Logo";
import type { Role } from "@/lib/api";
import { cn } from "@/lib/utils";
import { NAVIGATION } from "@/navigation";

interface SidebarProps {
  role: Role;
  collapsed: boolean;
  onToggleCollapsed: () => void;
  mobileOpen: boolean;
  onCloseMobile: () => void;
}

export function Sidebar({ role, collapsed, onToggleCollapsed, mobileOpen, onCloseMobile }: SidebarProps) {
  const items = NAVIGATION[role];
  const nav = (compact: boolean) => (
    <nav aria-label="Main" className="flex flex-1 flex-col gap-1 px-3 py-4">
      {items.map((item) => {
        const Icon = item.icon;
        const inner = (
          <>
            <Icon className="size-5 shrink-0" aria-hidden />
            {!compact && <span className="truncate">{item.label}</span>}
            {!compact && item.planned && (
              <span className="ml-auto rounded-md bg-white/10 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-sidebar-muted">
                Soon
              </span>
            )}
          </>
        );
        const base = cn("flex h-11 items-center gap-3 rounded-xl px-3 text-sm font-medium", compact && "justify-center px-0");
        if (item.planned) {
          return (
            <span key={item.path} aria-disabled="true" title={`${item.label} (coming soon)`} className={cn(base, "cursor-not-allowed text-sidebar-muted/70")}>
              {inner}
            </span>
          );
        }
        return (
          <NavLink
            key={item.path}
            to={item.path}
            end
            onClick={onCloseMobile}
            title={compact ? item.label : undefined}
            className={({ isActive }) =>
              cn(base, "transition-colors", isActive ? "bg-sidebar-active text-white ring-1 ring-teal/40" : "text-sidebar-foreground hover:bg-white/8")
            }
          >
            {inner}
          </NavLink>
        );
      })}
    </nav>
  );

  return (
    <>
      {/* desktop */}
      <aside
        data-testid="sidebar"
        data-collapsed={collapsed}
        className={cn(
          "sticky top-0 hidden h-screen shrink-0 flex-col bg-sidebar text-sidebar-foreground transition-[width] duration-200 lg:flex",
          collapsed ? "w-[76px]" : "w-64",
        )}
      >
        <div className={cn("flex h-16 items-center px-4", collapsed && "justify-center px-0")}>
          <Logo collapsed={collapsed} onDark />
        </div>
        {nav(collapsed)}
        <button
          type="button"
          onClick={onToggleCollapsed}
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          className="m-3 flex h-10 cursor-pointer items-center justify-center gap-2 rounded-xl text-sm text-sidebar-muted hover:bg-white/8 hover:text-white"
        >
          {collapsed ? <ChevronsRight className="size-5" aria-hidden /> : <><ChevronsLeft className="size-5" aria-hidden /> Collapse</>}
        </button>
      </aside>

      {/* mobile drawer */}
      <div className={cn("fixed inset-0 z-40 lg:hidden", mobileOpen ? "" : "pointer-events-none")} aria-hidden={!mobileOpen} inert={!mobileOpen}>
        <div
          className={cn("absolute inset-0 bg-black/40 transition-opacity", mobileOpen ? "opacity-100" : "opacity-0")}
          onClick={onCloseMobile}
        />
        <aside
          data-testid="mobile-sidebar"
          className={cn(
            "absolute inset-y-0 left-0 flex w-72 max-w-[85vw] flex-col bg-sidebar text-sidebar-foreground shadow-2xl transition-transform duration-200",
            mobileOpen ? "translate-x-0" : "-translate-x-full",
          )}
        >
          <div className="flex h-16 items-center justify-between px-4">
            <Logo onDark />
            <button type="button" onClick={onCloseMobile} aria-label="Close menu" className="flex size-10 cursor-pointer items-center justify-center rounded-xl hover:bg-white/10">
              <X className="size-5" aria-hidden />
            </button>
          </div>
          {nav(false)}
        </aside>
      </div>
    </>
  );
}
