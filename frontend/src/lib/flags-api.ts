/**
 * Staff -> manager batch review flags (backend/routes_flags.py, Phase 5.3) and the other
 * staff-readable activity sources. Eligibility (sellable, unexpired, unreserved stock, one open
 * flag per batch) is decided by the backend; the UI only shows its answer.
 */

import { request } from "@/lib/api";
import type { BatchStatus, DonationStatus, ListResponse } from "@/lib/manager-api";

function qs(params: Record<string, string | number | boolean | null | undefined>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
}

export type FlagReason = "NEAR_EXPIRY" | "SLOW_MOVING" | "HIGH_RISK" | "OVERSTOCK" | "OTHER";
export type FlagStatus = "OPEN" | "RESOLVED";

/** Labels for the reason codes accepted by the backend (chk_flag_reason). */
export const FLAG_REASONS: { value: FlagReason; label: string; hint: string }[] = [
  { value: "NEAR_EXPIRY", label: "Near expiry", hint: "Will not sell before the expiry date" },
  { value: "SLOW_MOVING", label: "Slow moving", hint: "Selling slower than expected" },
  { value: "HIGH_RISK", label: "High risk", hint: "High operational risk score" },
  { value: "OVERSTOCK", label: "Overstock", hint: "More stock on the shelf than demand" },
  { value: "OTHER", label: "Other", hint: "Explain in the note (required)" },
];
export const reasonLabel = (r: FlagReason) => FLAG_REASONS.find((x) => x.value === r)?.label ?? r;

export interface ReviewFlag {
  flag_id: number; batch_id: number; product_id: number; product_name: string; category_name: string;
  reason: FlagReason; note: string | null; status: FlagStatus;
  flagged_by: string; flagged_at: string; resolved_by: string | null; resolved_at: string | null; resolution_note: string | null;
  batch_status: BatchStatus; expiry_date: string | null; days_to_expiry: number | null;
  qty_remaining: number; qty_reserved: number; qty_available: number;
  current_price: number; original_price: number; risk_score: number;
  /** Price changes logged for the batch at or after flagged_at (read only). */
  price_changes_since_flag: number;
  /** Latest donation recorded for the batch (any time), with its current status. */
  latest_donation_id: number | null; latest_donation_status: DonationStatus | null; latest_donation_qty: number | null;
  /** Phase 5.5 (from the FLAG_RESOLVED workflow event; null without the migration). */
  resolution_outcome: FlagOutcome | null; resolution_donation_id: number | null;
}

export type FlagOutcome = "DONATION_OFFERED" | "MARKED_DOWN" | "NOT_ELIGIBLE" | "NO_ACTION";
export const FLAG_OUTCOMES: { value: FlagOutcome; label: string }[] = [
  { value: "DONATION_OFFERED", label: "Donation offered" },
  { value: "MARKED_DOWN", label: "Marked down" },
  { value: "NOT_ELIGIBLE", label: "Not eligible for donation" },
  { value: "NO_ACTION", label: "No action needed" },
];
export const outcomeLabel = (o: FlagOutcome | null) => FLAG_OUTCOMES.find((x) => x.value === o)?.label ?? null;

export const getFlags = (f: { status?: FlagStatus; batch_id?: number; mine?: boolean; limit?: number; offset?: number }, signal?: AbortSignal) =>
  request<ListResponse<ReviewFlag>>(`/api/flags${qs(f)}`, { signal });
export const getFlag = (id: number, signal?: AbortSignal) => request<{ data: ReviewFlag }>(`/api/flags/${id}`, { signal });
/** STAFF only. 201 with the stored flag; 409 if the batch is not eligible or already flagged. */
export const createFlag = (batchId: number, body: { reason: FlagReason; note?: string }) =>
  request<{ data: ReviewFlag }>(`/api/batches/${batchId}/flags`, { method: "POST", body });
/** MANAGER only. 409 if already resolved. outcome / donation_id need the Phase 5.5 migration (503 otherwise). */
export const resolveFlag = (id: number, body: { note?: string; outcome?: FlagOutcome; donation_id?: number } = {}) =>
  request<{ data: ReviewFlag }>(`/api/flags/${id}/resolve`, { method: "POST", body: Object.fromEntries(Object.entries(body).filter(([, v]) => v !== undefined && v !== "")) });

// ------------------------------------------------------------------ other persisted activity readable by staff

export interface SaleSummary {
  sale_id: string; sale_date: string; channel: "IN_STORE" | "ONLINE"; product_id: number; product_name: string;
  total_quantity: number; total_amount: number; line_count: number;
}
export const getSales = (f: { limit?: number; offset?: number; date_from?: string; date_to?: string }, signal?: AbortSignal) =>
  request<ListResponse<SaleSummary>>(`/api/sales${qs(f)}`, { signal });
