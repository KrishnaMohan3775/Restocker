import { ArrowLeft, ClipboardList, HeartHandshake, LineChart } from "lucide-react";
import { Link } from "react-router-dom";

import { RoleCard } from "@/components/auth/RoleCard";
import { OnboardingFrame } from "@/components/layout/OnboardingFrame";

const ROLES = [
  {
    slug: "manager",
    title: "Manager",
    description: "Manage inventory, forecasts, markdowns and donations.",
    icon: LineChart,
    accent: "bg-cyan",
    iconColor: "text-navy",
  },
  {
    slug: "staff",
    title: "Staff",
    description: "Manage stock, batches and sales operations.",
    icon: ClipboardList,
    accent: "bg-lavender/60",
    iconColor: "text-navy",
  },
  {
    slug: "ngo",
    title: "NGO",
    description: "Discover donation offers and manage pickups.",
    icon: HeartHandshake,
    accent: "bg-orange/20",
    iconColor: "text-[#C2531F]",
  },
] as const;

export function RoleSelectPage() {
  return (
    <OnboardingFrame>
      <div className="mx-auto w-full max-w-5xl px-4 pb-16 sm:px-6">
        <Link
          to="/"
          className="inline-flex items-center gap-2 rounded-lg px-1 py-1 text-sm font-semibold text-navy/80 hover:text-navy dark:text-white/80 dark:hover:text-white"
        >
          <ArrowLeft className="size-4" aria-hidden /> Back
        </Link>
        <div className="mt-4 text-center">
          <h1 className="text-3xl font-extrabold text-navy sm:text-4xl dark:text-white">Welcome to RESTOCKER</h1>
          <p className="mt-2 text-base text-navy/75 dark:text-white/75">Choose your role to continue.</p>
        </div>
        <div className="mt-10 grid gap-6 md:grid-cols-3">
          {ROLES.map((r, i) => (
            <div key={r.slug} className="rs-rise" style={{ animationDelay: `${80 + i * 90}ms` }}>
              <RoleCard
                title={r.title}
                description={r.description}
                to={`/login/${r.slug}`}
                icon={r.icon}
                accent={r.accent}
                iconColor={r.iconColor}
                testId={`role-${r.slug}`}
              />
            </div>
          ))}
        </div>
      </div>
    </OnboardingFrame>
  );
}
