import { Loader2 } from "lucide-react";

import { cn } from "@/lib/utils";

export function LoadingState({ label = "Loading…", fullScreen = false, className }: { label?: string; fullScreen?: boolean; className?: string }) {
  return (
    <div
      role="status"
      aria-live="polite"
      className={cn("flex items-center justify-center gap-3 text-muted-foreground", fullScreen ? "min-h-screen" : "py-16", className)}
    >
      <Loader2 className="size-5 animate-spin text-teal" aria-hidden />
      <span className="text-sm font-medium">{label}</span>
    </div>
  );
}
