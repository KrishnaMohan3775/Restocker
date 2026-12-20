import type { CSSProperties, ReactNode } from "react";

import { cn } from "@/lib/utils";

/** A stylised browser window panel used by the onboarding composition. */
export function BrowserWindow({
  children,
  className,
  bar = "bg-navy",
  url,
  style,
}: {
  children: ReactNode;
  className?: string;
  bar?: string;
  url?: string;
  style?: CSSProperties;
}) {
  return (
    <div className={cn("overflow-hidden rounded-2xl border-[3px] border-navy bg-white shadow-float", className)} style={style}>
      <div className={cn("flex h-9 items-center gap-1.5 px-3.5", bar)}>
        <span className="size-2.5 rounded-full bg-orange" />
        <span className="size-2.5 rounded-full bg-lavender" />
        <span className="size-2.5 rounded-full bg-teal" />
        {url && (
          <span className="ml-3 hidden h-5 flex-1 items-center rounded-md bg-white/15 px-2 text-[11px] font-medium text-white/80 sm:flex">
            {url}
          </span>
        )}
      </div>
      {children}
    </div>
  );
}
