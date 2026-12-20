import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import { Logo } from "@/components/brand/Logo";
import { ThemeToggle } from "@/theme/ThemeToggle";

/** Lavender onboarding background (welcome, role selection, login) with logo and theme toggle. */
export function OnboardingFrame({ children }: { children: ReactNode }) {
  return (
    <div className="rs-page min-h-screen overflow-x-hidden bg-lavender text-navy dark:bg-[#211c38] dark:text-white">
      <header className="mx-auto flex h-20 w-full max-w-6xl items-center justify-between px-4 sm:px-6">
        <Link to="/" aria-label="RESTOCKER home" className="rounded-xl">
          <Logo />
        </Link>
        <ThemeToggle className="border-navy/15 bg-white/70 text-navy hover:bg-white dark:border-white/15 dark:bg-white/10 dark:text-white dark:hover:bg-white/15" />
      </header>
      <main>{children}</main>
    </div>
  );
}
