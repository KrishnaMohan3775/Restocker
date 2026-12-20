import { Loader2, LogOut, Menu } from "lucide-react";
import { useState } from "react";

import { ROLE_LABEL } from "@/auth/roles";
import type { ApiUser } from "@/lib/api";
import { ThemeToggle } from "@/theme/ThemeToggle";

interface TopbarProps {
  title: string;
  user: ApiUser;
  onOpenMenu: () => void;
  onLogout: () => Promise<void>;
}

export function Topbar({ title, user, onOpenMenu, onLogout }: TopbarProps) {
  const [busy, setBusy] = useState(false);
  const display = user.name || user.email;
  const initials = display
    .split(/[\s@.]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0]?.toUpperCase())
    .join("");

  return (
    <header className="sticky top-0 z-30 flex h-16 items-center gap-3 border-b border-border bg-surface/95 px-4 backdrop-blur sm:px-6">
      <button
        type="button"
        onClick={onOpenMenu}
        aria-label="Open menu"
        data-testid="open-menu"
        className="flex size-10 cursor-pointer items-center justify-center rounded-xl text-foreground hover:bg-surface-muted lg:hidden"
      >
        <Menu className="size-5" aria-hidden />
      </button>
      <h1 className="truncate text-lg font-bold text-foreground" data-testid="page-title">{title}</h1>
      <div className="ml-auto flex items-center gap-2 sm:gap-3">
        <ThemeToggle />
        <div className="flex items-center gap-2.5 rounded-xl border border-border px-2 py-1.5" data-testid="user-profile">
          <span className="flex size-8 items-center justify-center rounded-lg bg-navy text-xs font-bold text-white dark:bg-teal dark:text-navy" aria-hidden>
            {initials || "?"}
          </span>
          <span className="hidden min-w-0 flex-col leading-tight sm:flex">
            <span className="max-w-[12rem] truncate text-sm font-semibold text-foreground">{display}</span>
            <span className="text-xs text-muted-foreground" data-testid="user-role">{ROLE_LABEL[user.role]}</span>
          </span>
        </div>
        <button
          type="button"
          data-testid="logout"
          aria-label="Log out"
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            await onLogout();
          }}
          className="inline-flex h-10 cursor-pointer items-center gap-2 rounded-xl px-3 text-sm font-semibold text-foreground hover:bg-surface-muted disabled:opacity-60"
        >
          {busy ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <LogOut className="size-4" aria-hidden />}
          <span className="hidden sm:inline">Log out</span>
        </button>
      </div>
    </header>
  );
}
