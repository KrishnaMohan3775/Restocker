import { Moon, Sun } from "lucide-react";

import { useTheme } from "@/theme/ThemeProvider";
import { cn } from "@/lib/utils";

export function ThemeToggle({ className }: { className?: string }) {
  const { theme, toggleTheme } = useTheme();
  const next = theme === "dark" ? "light" : "dark";
  return (
    <button
      type="button"
      onClick={toggleTheme}
      aria-label={`Switch to ${next} mode`}
      title={`Switch to ${next} mode`}
      data-testid="theme-toggle"
      data-theme={theme}
      className={cn(
        "inline-flex size-10 cursor-pointer items-center justify-center rounded-xl border border-border bg-surface text-foreground",
        "transition-colors hover:bg-surface-muted",
        className,
      )}
    >
      {theme === "dark" ? <Sun className="size-[18px] text-orange" aria-hidden /> : <Moon className="size-[18px]" aria-hidden />}
    </button>
  );
}
