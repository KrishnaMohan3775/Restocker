import { Badge } from "@/components/data";
import { fmtDate } from "@/lib/format";

/**
 * Display filters for "at-risk" stock on the operational risk_score stored in inventory_batch.
 * The values are the thresholds the database procedures already use (sp_match_donations: 0.70;
 * sp_apply_markdowns tiers: 0.60 / 0.50 / 0.40). They only choose what to show; nothing is decided here.
 */
export const AT_RISK_DEFAULT = 0.7;
export const RISK_THRESHOLDS = [
  { value: "0.70", label: "≥ 0.70", hint: "donation-matching threshold" },
  { value: "0.50", label: "≥ 0.50", hint: "2-day markdown tier" },
  { value: "0.40", label: "≥ 0.40", hint: "lowest markdown tier" },
] as const;

/** days = DATEDIFF(expiry_date, CURDATE()) computed by the backend. */
export function ExpiryBadge({ days, date }: { days: number | null | undefined; date: string | null }) {
  if (!date) return <span className="text-muted-foreground">No expiry</span>;
  if (days == null) return <span>{fmtDate(date)}</span>;
  const tone = days < 0 ? "danger" : days <= 2 ? "danger" : days <= 7 ? "warning" : "neutral";
  const label = days < 0 ? `expired ${-days} d ago` : days === 0 ? "today" : `${days} d`;
  return <Badge tone={tone}>{label} · {fmtDate(date)}</Badge>;
}

export const LINK =
  "inline-flex h-9 items-center gap-1 rounded-xl border border-border bg-surface px-3 text-sm font-semibold text-foreground hover:bg-surface-muted";
