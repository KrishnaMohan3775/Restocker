import { Eye, EyeOff, Loader2, LogIn } from "lucide-react";
import { useState, type FormEvent } from "react";

import { ErrorState } from "@/components/feedback/ErrorState";
import { Button } from "@/components/ui/button";
import { Input, Label } from "@/components/ui/input";
import { ApiError } from "@/lib/api";

interface LoginFormProps {
  defaultEmail: string;
  onSubmit: (email: string, password: string) => Promise<void>;
  disabled?: boolean;
}

function messageFor(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.kind === "unauthorized") return "Invalid email or password.";
    if (error.kind === "network") return "Cannot reach the RESTOCKER server. Make sure the backend is running (RESTOCKER_PROFILE=demo).";
    if (error.kind === "config") return error.message;
    if (error.status === 503) return "The server's database is unavailable. Please try again shortly.";
    return error.message;
  }
  return "Unexpected error while signing in.";
}

export function LoginForm({ defaultEmail, onSubmit, disabled = false }: LoginFormProps) {
  const [email, setEmail] = useState(defaultEmail);
  const [password, setPassword] = useState("");
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handle(e: FormEvent) {
    e.preventDefault();
    if (!email.trim() || !password) {
      setError("Enter your email and password.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await onSubmit(email.trim(), password);
    } catch (err) {
      setError(messageFor(err));
      setPassword("");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={handle} noValidate className="flex flex-col gap-5" aria-describedby={error ? "login-error" : undefined}>
      <div className="flex flex-col gap-2">
        <Label htmlFor="email" className="text-navy">Email</Label>
        <Input
          id="email"
          type="email"
          autoComplete="username"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          disabled={busy || disabled}
          className="bg-white text-navy"
        />
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor="password" className="text-navy">Password</Label>
        <div className="relative">
          <Input
            id="password"
            type={show ? "text" : "password"}
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            disabled={busy || disabled}
            aria-invalid={error ? true : undefined}
            className="bg-white pr-12 text-navy"
            autoFocus
          />
          <button
            type="button"
            onClick={() => setShow((s) => !s)}
            aria-label={show ? "Hide password" : "Show password"}
            aria-pressed={show}
            className="absolute right-1.5 top-1/2 flex size-9 -translate-y-1/2 cursor-pointer items-center justify-center rounded-lg text-slate-500 hover:bg-slate-100 hover:text-navy"
          >
            {show ? <EyeOff className="size-[18px]" aria-hidden /> : <Eye className="size-[18px]" aria-hidden />}
          </button>
        </div>
      </div>
      {error && <ErrorState compact message={error} className="bg-red-50 text-red-700" />}
      <span id="login-error" className="sr-only">{error ?? ""}</span>
      <Button type="submit" variant="navy" size="lg" disabled={busy || disabled} className="dark:bg-navy dark:text-white dark:hover:bg-navy/90">
        {busy ? <Loader2 className="animate-spin" aria-hidden /> : <LogIn aria-hidden />}
        {busy ? "Signing in…" : "Log in"}
      </Button>
    </form>
  );
}
