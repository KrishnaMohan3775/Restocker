import { ArrowLeft, Compass, ShieldX } from "lucide-react";
import { Link, useLocation } from "react-router-dom";

import { useAuth } from "@/auth/AuthProvider";
import { homeFor, ROLE_LABEL } from "@/auth/roles";
import { buttonVariants } from "@/components/ui/button";
import { ThemeToggle } from "@/theme/ThemeToggle";

function Frame({ icon, title, children }: { icon: React.ReactNode; title: string; children: React.ReactNode }) {
  return (
    <div className="rs-page relative flex min-h-screen items-center justify-center bg-background px-4">
      <ThemeToggle className="absolute right-4 top-4" />
      <div className="w-full max-w-md rounded-2xl border border-border bg-surface p-8 text-center shadow-card">
        <span className="mx-auto flex size-14 items-center justify-center rounded-2xl bg-surface-muted text-foreground">{icon}</span>
        <h1 className="mt-5 text-2xl font-extrabold text-foreground">{title}</h1>
        {children}
      </div>
    </div>
  );
}

export function UnauthorizedPage() {
  const { user } = useAuth();
  const attempted = (useLocation().state as { attempted?: string } | null)?.attempted;
  return (
    <Frame icon={<ShieldX className="size-7 text-danger" aria-hidden />} title="Access denied">
      <p className="mt-2 text-sm text-muted-foreground" data-testid="unauthorized-message">
        {user
          ? `Your ${ROLE_LABEL[user.role]} account cannot open ${attempted ?? "this page"}.`
          : "You need to sign in to open this page."}
      </p>
      <Link to={user ? homeFor(user.role) : "/roles"} className={buttonVariants({ variant: "navy", className: "mt-6 w-full" })}>
        <ArrowLeft aria-hidden /> {user ? `Back to ${ROLE_LABEL[user.role]} home` : "Choose a role"}
      </Link>
    </Frame>
  );
}

export function NotFoundPage() {
  const { user } = useAuth();
  return (
    <Frame icon={<Compass className="size-7 text-teal" aria-hidden />} title="Page not found">
      <p className="mt-2 text-sm text-muted-foreground">The page you are looking for does not exist.</p>
      <Link to={user ? homeFor(user.role) : "/"} className={buttonVariants({ variant: "navy", className: "mt-6 w-full" })}>
        <ArrowLeft aria-hidden /> {user ? "Back to your home" : "Back to start"}
      </Link>
    </Frame>
  );
}
