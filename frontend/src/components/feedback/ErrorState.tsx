import { AlertTriangle, RefreshCw } from "lucide-react";
import type { ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

interface ErrorStateProps {
  title?: string;
  message: string;
  onRetry?: () => void;
  action?: ReactNode;
  compact?: boolean;
  className?: string;
}

/** Inline alert (compact) or a full empty-state style error block. */
export function ErrorState({ title = "Something went wrong", message, onRetry, action, compact = false, className }: ErrorStateProps) {
  if (compact) {
    return (
      <div role="alert" className={cn("flex items-start gap-2.5 rounded-xl bg-danger-soft px-3.5 py-3 text-sm text-danger", className)}>
        <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden />
        <span>{message}</span>
      </div>
    );
  }
  return (
    <div role="alert" className={cn("flex flex-col items-center gap-3 py-16 text-center", className)}>
      <span className="flex size-12 items-center justify-center rounded-full bg-danger-soft text-danger">
        <AlertTriangle className="size-6" aria-hidden />
      </span>
      <div>
        <p className="font-semibold text-foreground">{title}</p>
        <p className="mt-1 max-w-md text-sm text-muted-foreground">{message}</p>
      </div>
      <div className="flex gap-2">
        {onRetry && (
          <Button variant="outline" size="sm" onClick={onRetry}>
            <RefreshCw /> Try again
          </Button>
        )}
        {action}
      </div>
    </div>
  );
}
