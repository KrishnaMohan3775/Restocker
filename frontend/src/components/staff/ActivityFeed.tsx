import { CheckCircle2, Flag, PackagePlus, ShoppingCart, Tag, type LucideIcon } from "lucide-react";
import { useMemo, type ReactNode } from "react";

import { EmptyState, InlineError, InlineLoading } from "@/components/data";
import { getFlags, getSales, reasonLabel } from "@/lib/flags-api";
import { fmtDate, fmtDateTime, fmtInt, fmtMoney, fmtPct } from "@/lib/format";
import { getBatches, getPriceChanges } from "@/lib/manager-api";
import { useApi } from "@/lib/useApi";
import { cn } from "@/lib/utils";

export type ActivityKind = "flag" | "resolved" | "price" | "sale" | "receipt";

export interface ActivityEvent {
  key: string; kind: ActivityKind; at: string; dateOnly?: boolean; title: string; detail: string;
  /** Who acted, when the table records it (flags only). */
  actor: string | null;
}

export const ACTIVITY_KINDS: { value: ActivityKind; label: string; icon: LucideIcon; tone: string }[] = [
  { value: "flag", label: "Flags raised", icon: Flag, tone: "bg-warning-soft text-warning" },
  { value: "resolved", label: "Flags resolved", icon: CheckCircle2, tone: "bg-success-soft text-success" },
  { value: "price", label: "Price changes", icon: Tag, tone: "bg-cyan/60 text-navy dark:bg-teal/15 dark:text-teal" },
  { value: "sale", label: "Sales", icon: ShoppingCart, tone: "bg-lavender/40 text-navy dark:bg-lavender/15 dark:text-lavender" },
  { value: "receipt", label: "Batches received", icon: PackagePlus, tone: "bg-surface-muted text-foreground" },
];

const PER_SOURCE = 25;

/**
 * Recent persisted activity, read from existing tables only:
 *   batch_review_flag (flagged_at / resolved_at, with the acting user),
 *   price_change (changed_at), sale (sale_date), inventory_batch (received_date — a date, no time).
 * Sales, receipts and price changes do not record which user acted; nothing is invented.
 */
export async function loadActivity(signal: AbortSignal): Promise<ActivityEvent[]> {
  const [flags, prices, sales, head] = await Promise.all([
    getFlags({ limit: PER_SOURCE }, signal),
    getPriceChanges({ limit: PER_SOURCE }, signal),
    getSales({ limit: PER_SOURCE }, signal),
    getBatches({ limit: 1 }, signal),
  ]);
  // /api/batches is ordered by batch_id; the newest receipts are the last page.
  const total = head.pagination?.total ?? 0;
  const receipts = total ? await getBatches({ limit: PER_SOURCE, offset: Math.max(0, total - PER_SOURCE) }, signal) : { data: [] };

  const events: ActivityEvent[] = [];
  for (const f of flags.data) {
    events.push({
      key: `flag-${f.flag_id}`, kind: "flag", at: f.flagged_at, actor: f.flagged_by,
      title: `Batch #${f.batch_id} flagged for review`,
      detail: `${f.product_name} · ${reasonLabel(f.reason)}${f.note ? ` — ${f.note}` : ""}`,
    });
    if (f.resolved_at) {
      events.push({
        key: `resolved-${f.flag_id}`, kind: "resolved", at: f.resolved_at, actor: f.resolved_by,
        title: `Flag #${f.flag_id} resolved`,
        detail: `${f.product_name} (batch #${f.batch_id})${f.resolution_note ? ` — ${f.resolution_note}` : ""}`,
      });
    }
  }
  for (const p of prices.data) {
    events.push({
      key: `price-${p.change_id}`, kind: "price", at: p.changed_at, actor: null,
      title: `Batch #${p.batch_id} re-priced ${fmtMoney(p.old_price)} → ${fmtMoney(p.new_price)}`,
      detail: `${p.product_name} · ${fmtPct(p.discount_percent, 0)} off · ${p.reason}`,
    });
  }
  for (const s of sales.data) {
    events.push({
      key: `sale-${s.sale_id}`, kind: "sale", at: s.sale_date, actor: null,
      title: `Sale ${s.sale_id} · ${fmtMoney(s.total_amount)}`,
      detail: `${fmtInt(s.total_quantity)} units · ${s.line_count > 1 ? `${s.line_count} lines, ` : ""}${s.product_name} · ${s.channel === "ONLINE" ? "online" : "in store"}`,
    });
  }
  for (const b of receipts.data) {
    events.push({
      key: `receipt-${b.batch_id}`, kind: "receipt", at: b.received_date, dateOnly: true, actor: null,
      title: `Batch #${b.batch_id} received`,
      detail: `${b.product_name} · ${fmtInt(b.qty_received)} units · expires ${fmtDate(b.expiry_date)}`,
    });
  }
  // A date-only receipt sorts at the start of its day.
  const time = (e: ActivityEvent) => new Date(e.dateOnly ? `${e.at.slice(0, 10)}T00:00:00` : e.at).getTime();
  return events.sort((a, b) => time(b) - time(a));
}

export function useActivity() {
  return useApi((s) => loadActivity(s));
}

export function ActivityList({ events, limit, testId = "activity-list" }: { events: ActivityEvent[]; limit?: number; testId?: string }) {
  const shown = useMemo(() => (limit ? events.slice(0, limit) : events), [events, limit]);
  if (!shown.length) return <EmptyState title="No activity" message="Nothing recorded for this selection." />;
  return (
    <ol className="flex flex-col" data-testid={testId}>
      {shown.map((e) => {
        const kind = ACTIVITY_KINDS.find((k) => k.value === e.kind)!;
        const Icon = kind.icon;
        return (
          <li key={e.key} data-kind={e.kind} className="flex gap-3 border-b border-border py-3 last:border-0">
            <span className={cn("mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-xl", kind.tone)}><Icon className="size-4" aria-hidden /></span>
            <div className="min-w-0 flex-1">
              <p className="text-sm font-semibold text-foreground">{e.title}</p>
              <p className="truncate text-sm text-muted-foreground" title={e.detail}>{e.detail}</p>
              <p className="mt-0.5 text-xs text-muted-foreground">
                {e.dateOnly ? `${fmtDate(e.at)} (date only)` : fmtDateTime(e.at)} · {e.actor ?? "user not recorded"}
              </p>
            </div>
          </li>
        );
      })}
    </ol>
  );
}

export function ActivityState({ state, children }: { state: ReturnType<typeof useActivity>; children: (events: ActivityEvent[]) => ReactNode }) {
  if (state.error) return <InlineError error={state.error} onRetry={state.reload} />;
  if (state.loading && !state.data) return <InlineLoading />;
  return <>{children(state.data ?? [])}</>;
}
