import { AlertTriangle, CheckCircle2, FlaskConical, Info, Inbox, Loader2, X, type LucideIcon } from "lucide-react";
import { useEffect, useRef, type ReactNode, type SelectHTMLAttributes } from "react";

import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import type { ApiError } from "@/lib/api";
import { cn } from "@/lib/utils";

// ------------------------------------------------------------------ status badges

type Tone = "neutral" | "success" | "warning" | "danger" | "info" | "accent";
const TONES: Record<Tone, string> = {
  neutral: "bg-surface-muted text-foreground",
  success: "bg-success-soft text-success",
  warning: "bg-warning-soft text-warning",
  danger: "bg-danger-soft text-danger",
  info: "bg-cyan/50 text-navy dark:bg-teal/15 dark:text-teal",
  accent: "bg-lavender/40 text-navy dark:bg-lavender/15 dark:text-lavender",
};

export function Badge({ tone = "neutral", children, className }: { tone?: Tone; children: ReactNode; className?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-1 whitespace-nowrap rounded-lg px-2 py-0.5 text-xs font-semibold", TONES[tone], className)}>
      {children}
    </span>
  );
}

const STATUS_TONE: Record<string, Tone> = {
  ACTIVE: "success", LOW_STOCK: "warning", EXPIRED: "danger", DEPLETED: "neutral", DONATED: "accent",
  PENDING_APPROVAL: "warning", OFFERED: "info", ACCEPTED: "accent", PICKED_UP: "success",
  REJECTED: "danger", CANCELLED: "neutral", EXPIRED_DONATION: "danger",
  FLAG_OPEN: "warning", FLAG_RESOLVED: "success",
};
const STATUS_LABEL: Record<string, string> = {
  PENDING_APPROVAL: "Pending approval", OFFERED: "Offered", ACCEPTED: "Accepted", PICKED_UP: "Picked up",
  REJECTED: "Rejected", CANCELLED: "Cancelled", EXPIRED: "Expired", ACTIVE: "Active", LOW_STOCK: "Low stock",
  DEPLETED: "Depleted", DONATED: "Donated", FLAG_OPEN: "Open", FLAG_RESOLVED: "Resolved",
};
export function StatusBadge({ status }: { status: string }) {
  return <Badge tone={STATUS_TONE[status] ?? "neutral"}>{STATUS_LABEL[status] ?? status}</Badge>;
}

/** Marks data from the synthetic ML pipeline (never operational values). */
export function SyntheticBadge({ label = "Synthetic ML · advisory" }: { label?: string }) {
  return (
    <Badge tone="accent" className="uppercase tracking-wide">
      <FlaskConical className="size-3.5" aria-hidden /> {label}
    </Badge>
  );
}

// ------------------------------------------------------------------ KPI card

export function KpiCard({
  label, value, hint, icon: Icon, tone = "info", loading, unavailable, testId,
}: {
  label: string; value: ReactNode; hint?: ReactNode; icon: LucideIcon; tone?: "info" | "warning" | "danger" | "success" | "accent";
  loading?: boolean; unavailable?: string | null; testId?: string;
}) {
  const iconTone = { info: "bg-cyan/60 text-navy dark:bg-teal/15 dark:text-teal", warning: "bg-warning-soft text-warning",
    danger: "bg-danger-soft text-danger", success: "bg-success-soft text-success", accent: "bg-lavender/40 text-navy dark:bg-lavender/15 dark:text-lavender" }[tone];
  return (
    <Card className="flex flex-col items-start gap-3 p-4 sm:flex-row sm:gap-4 sm:p-5" data-testid={testId}>
      <span className={cn("flex size-9 shrink-0 items-center justify-center rounded-xl sm:size-11", iconTone)}>
        <Icon className="size-5" aria-hidden />
      </span>
      <div className="min-w-0">
        <p className="text-sm font-medium text-muted-foreground">{label}</p>
        {loading ? (
          <span className="mt-2 block h-7 w-24 animate-pulse rounded-lg bg-surface-muted" aria-label="Loading" />
        ) : unavailable ? (
          <p className="mt-1 text-sm font-semibold text-danger" data-testid={testId ? `${testId}-unavailable` : undefined}>Unavailable · {unavailable}</p>
        ) : (
          <p className="mt-0.5 text-xl font-extrabold tracking-tight text-foreground sm:text-2xl" data-testid={testId ? `${testId}-value` : undefined}>{value}</p>
        )}
        {hint && !loading && !unavailable && <p className="mt-0.5 text-xs text-muted-foreground">{hint}</p>}
      </div>
    </Card>
  );
}

// ------------------------------------------------------------------ section card

export function Section({
  title, description, actions, children, className, testId, badge,
}: { title: string; description?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; testId?: string; badge?: ReactNode }) {
  return (
    <Card className={cn("min-w-0", className)} data-testid={testId}>
      <div className="flex flex-col gap-3 border-b border-border p-5 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <h3 className="flex flex-wrap items-center gap-2 text-base font-bold text-foreground">{title} {badge}</h3>
          {description && <p className="mt-1 text-sm text-muted-foreground">{description}</p>}
        </div>
        {actions && <div className="flex shrink-0 flex-wrap gap-2">{actions}</div>}
      </div>
      <div className="p-5">{children}</div>
    </Card>
  );
}

// ------------------------------------------------------------------ states

export function EmptyState({ title, message, icon: Icon = Inbox }: { title: string; message?: ReactNode; icon?: LucideIcon }) {
  return (
    <div className="flex flex-col items-center gap-2 py-10 text-center" data-testid="empty-state">
      <span className="flex size-11 items-center justify-center rounded-full bg-surface-muted text-muted-foreground">
        <Icon className="size-5" aria-hidden />
      </span>
      <p className="font-semibold text-foreground">{title}</p>
      {message && <p className="max-w-md text-sm text-muted-foreground">{message}</p>}
    </div>
  );
}

export function InlineLoading({ label = "Loading…" }: { label?: string }) {
  return (
    <div role="status" className="flex items-center justify-center gap-2 py-10 text-sm text-muted-foreground">
      <Loader2 className="size-4 animate-spin text-teal" aria-hidden /> {label}
    </div>
  );
}

export function InlineError({ error, onRetry }: { error: ApiError | null; onRetry?: () => void }) {
  if (!error) return null;
  const msg = error.kind === "network" ? "Cannot reach the RESTOCKER server." : error.message;
  return (
    <div role="alert" className="flex flex-wrap items-center gap-3 rounded-xl bg-danger-soft px-4 py-3 text-sm text-danger">
      <AlertTriangle className="size-4 shrink-0" aria-hidden />
      <span className="flex-1">Unavailable · {msg}</span>
      {onRetry && (
        <Button size="sm" variant="outline" onClick={onRetry}>
          Retry
        </Button>
      )}
    </div>
  );
}

export function Notice({ tone, children, onClose, testId }: { tone: "success" | "info" | "warning" | "danger"; children: ReactNode; onClose?: () => void; testId?: string }) {
  const Icon = tone === "success" ? CheckCircle2 : tone === "info" ? Info : AlertTriangle;
  const cls = { success: "bg-success-soft text-success", info: "bg-cyan/40 text-navy dark:bg-teal/15 dark:text-teal",
    warning: "bg-warning-soft text-warning", danger: "bg-danger-soft text-danger" }[tone];
  return (
    <div role={tone === "danger" ? "alert" : "status"} className={cn("flex items-start gap-2.5 rounded-xl px-4 py-3 text-sm", cls)} data-testid={testId}>
      <Icon className="mt-0.5 size-4 shrink-0" aria-hidden />
      <div className="flex-1">{children}</div>
      {onClose && (
        <button type="button" onClick={onClose} aria-label="Dismiss" className="cursor-pointer rounded-md p-0.5 hover:bg-black/5">
          <X className="size-4" aria-hidden />
        </button>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ table

export interface Column<T> {
  key: string;
  header: ReactNode;
  cell: (row: T) => ReactNode;
  align?: "left" | "right" | "center";
  className?: string;
}

export function DataTable<T>({
  columns, rows, rowKey, empty, testId, onRowClick, dense,
}: {
  columns: Column<T>[]; rows: T[]; rowKey: (r: T) => string | number; empty?: ReactNode; testId?: string;
  onRowClick?: (r: T) => void; dense?: boolean;
}) {
  if (!rows.length) return <>{empty ?? <EmptyState title="Nothing to show" />}</>;
  return (
    <div className="-mx-5 overflow-x-auto" data-testid={testId}>
      <table className="w-full min-w-[520px] border-collapse text-sm">
        <thead>
          <tr className="border-b border-border text-left text-xs uppercase tracking-wide text-muted-foreground">
            {columns.map((c) => (
              <th key={c.key} scope="col" className={cn("whitespace-nowrap px-5 py-2.5 font-semibold", c.align === "right" && "text-right", c.align === "center" && "text-center", c.className)}>
                {c.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr
              key={rowKey(r)}
              data-row-key={rowKey(r)}
              onClick={onRowClick ? () => onRowClick(r) : undefined}
              className={cn("border-b border-border last:border-0", onRowClick && "cursor-pointer hover:bg-surface-muted")}
            >
              {columns.map((c) => (
                <td key={c.key} className={cn("px-5 text-foreground", dense ? "py-2" : "py-3", c.align === "right" && "text-right tabular-nums", c.align === "center" && "text-center", c.className)}>
                  {c.cell(r)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// ------------------------------------------------------------------ form controls

export function Select({ label, className, children, ...props }: SelectHTMLAttributes<HTMLSelectElement> & { label: string }) {
  return (
    <label className="flex min-w-0 flex-col gap-1.5 text-xs font-semibold text-muted-foreground">
      {label}
      <select
        className={cn("h-10 min-w-0 rounded-xl border border-border bg-surface px-3 text-sm font-medium text-foreground focus-visible:outline-2 focus-visible:outline-teal", className)}
        {...props}
      >
        {children}
      </select>
    </label>
  );
}

export function Segmented<T extends string>({ value, onChange, options, label }: { value: T; onChange: (v: T) => void; options: { value: T; label: string }[]; label: string }) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex rounded-xl border border-border bg-surface-muted p-1">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          role="radio"
          aria-checked={value === o.value}
          onClick={() => onChange(o.value)}
          className={cn(
            "cursor-pointer rounded-lg px-3 py-1.5 text-sm font-semibold transition-colors",
            value === o.value ? "bg-surface text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

// ------------------------------------------------------------------ confirm dialog

export function ConfirmDialog({
  open, title, children, confirmLabel, confirmTone = "navy", busy, onConfirm, onCancel,
}: {
  open: boolean; title: string; children: ReactNode; confirmLabel: string; confirmTone?: "navy" | "danger";
  busy?: boolean; onConfirm: () => void; onCancel: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);
  return (
    <dialog
      ref={ref}
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) onCancel();
      }}
      className="m-auto w-[min(92vw,28rem)] rounded-2xl border border-border bg-surface p-0 text-foreground shadow-float backdrop:bg-black/40"
      aria-labelledby="confirm-title"
    >
      <div className="p-6">
        <h2 id="confirm-title" className="text-lg font-bold">{title}</h2>
        <div className="mt-2 text-sm text-muted-foreground">{children}</div>
        <div className="mt-6 flex justify-end gap-2">
          <Button variant="outline" onClick={onCancel} disabled={busy}>Cancel</Button>
          <Button
            variant="navy"
            onClick={onConfirm}
            disabled={busy}
            data-testid="confirm-action"
            className={confirmTone === "danger" ? "bg-[#B91C1C] text-white hover:bg-[#991B1B] dark:bg-[#DC2626] dark:text-white" : undefined}
          >
            {busy && <Loader2 className="animate-spin" aria-hidden />} {confirmLabel}
          </Button>
        </div>
      </div>
    </dialog>
  );
}
