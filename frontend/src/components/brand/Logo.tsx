import { cn } from "@/lib/utils";

/** RESTOCKER mark: a shelf with two stock boxes and an up-arrow (restock). */
export function LogoMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 64 64" className={cn("size-9", className)} aria-hidden>
      <rect width="64" height="64" rx="16" fill="#193B5A" />
      <rect x="12" y="48" width="40" height="4" rx="2" fill="#BCEEF0" opacity="0.9" />
      <rect x="14" y="30" width="16" height="16" rx="3.5" fill="#55BEC5" />
      <rect x="34" y="22" width="16" height="24" rx="3.5" fill="#C4A7F5" />
      <path d="M17 22l5-7 5 7" stroke="#F4773D" strokeWidth="4" fill="none" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function Logo({ className, collapsed = false, onDark = false }: { className?: string; collapsed?: boolean; onDark?: boolean }) {
  return (
    <span className={cn("inline-flex items-center gap-2.5", className)}>
      <LogoMark className={onDark ? "rounded-[10px] ring-1 ring-white/25" : undefined} />
      {!collapsed && (
        <span className={cn("text-lg font-extrabold tracking-[0.12em]", onDark ? "text-white" : "text-navy dark:text-white")}>
          RESTOCKER
        </span>
      )}
    </span>
  );
}
