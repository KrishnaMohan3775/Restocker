import { ArrowRight, type LucideIcon } from "lucide-react";
import { Link } from "react-router-dom";

import { buttonVariants } from "@/components/ui/button";
import { cn } from "@/lib/utils";

interface RoleCardProps {
  title: string;
  description: string;
  to: string;
  icon: LucideIcon;
  accent: string; // tile background class
  iconColor: string;
  testId?: string;
}

/** A whole-card link: the entire card is one focusable target (keyboard and touch friendly). */
export function RoleCard({ title, description, to, icon: Icon, accent, iconColor, testId }: RoleCardProps) {
  return (
    <Link
      to={to}
      data-testid={testId}
      className={cn(
        "group flex h-full flex-col rounded-3xl border-[3px] border-navy bg-white p-6 text-left shadow-float transition-all duration-200",
        "hover:-translate-y-1 hover:shadow-[0_24px_56px_-16px_rgba(25,59,90,0.45)]",
        "focus-visible:-translate-y-1 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-teal",
        "motion-reduce:transition-none motion-reduce:hover:translate-y-0",
      )}
    >
      <span className={cn("flex size-16 items-center justify-center rounded-2xl", accent)}>
        <Icon className={cn("size-8", iconColor)} aria-hidden strokeWidth={2.2} />
      </span>
      <h2 className="mt-5 text-xl font-bold text-navy">{title}</h2>
      <p className="mt-2 flex-1 text-sm leading-relaxed text-slate-600">{description}</p>
      <span className={cn(buttonVariants({ variant: "navy", size: "md" }), "mt-6 w-full dark:bg-navy dark:text-white group-hover:bg-navy/90")}>
        Continue <ArrowRight className="transition-transform group-hover:translate-x-0.5" />
      </span>
    </Link>
  );
}
