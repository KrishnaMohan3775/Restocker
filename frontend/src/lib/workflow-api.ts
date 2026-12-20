/**
 * Phase 5.5 cross-role workflow (backend/routes_workflow.py).
 * Eligibility is evaluated by the database view the matching procedure itself uses; the UI only
 * displays it. Matching takes no parameters — no rule (including risk_score >= 0.70) can be relaxed.
 * Without the Phase 5.5 migration these endpoints answer 503 (ApiError status 503).
 */

import { request } from "@/lib/api";
import type { Donation } from "@/lib/manager-api";

export interface EligibilityRule { rule: string; description: string; passed: boolean; value: number | string | null }
export interface Eligibility {
  batch_id: number; product_name: string; category_name: string; status: string; expiry_date: string | null;
  days_to_expiry: number | null; risk_score: number; qty_unreserved: number; eligible: boolean;
  rules: EligibilityRule[]; open_donation: Donation | null; decided_by: string; note: string;
}
export const getEligibility = (batchId: number, signal?: AbortSignal) =>
  request<{ data: Eligibility }>(`/api/batches/${batchId}/donation-eligibility`, { signal });
/** 201 with the new PENDING_APPROVAL donation; 409 (with failed rules) when not eligible or no NGO capacity. */
export const matchBatch = (batchId: number) =>
  request<{ data: { donations_created: number; donation: Donation } }>(`/api/batches/${batchId}/match`, { method: "POST" });

export interface WorkflowEvent {
  event_id: number; occurred_at: string; entity_type: "FLAG" | "DONATION"; action: string;
  from_status: string | null; to_status: string | null; batch_id: number; donation_id: number | null; flag_id: number | null;
  actor_role: "MANAGER" | "STAFF" | "NGO" | "SYSTEM"; actor_label: string; detail: string | null;
  /** Manager only. */
  actor_email?: string | null; actor_user_id?: string | null; ngo_id?: number | null;
}
export type EventQuery = { batch_id: number } | { donation_id: number } | { flag_id: number };
export const getEvents = (q: EventQuery, signal?: AbortSignal) => {
  const [k, v] = Object.entries(q)[0];
  return request<{ data: WorkflowEvent[]; count: number }>(`/api/workflow/events?${k}=${v}`, { signal });
};

export interface OpenFlagSummary {
  flag_id: number; batch_id: number; reason: string; flagged_at: string; product_name: string; category_name: string;
  risk_score: number; days_to_expiry: number | null; qty_unreserved: number; eligible: boolean; failed_rules: string[];
  latest_donation_id: number | null; latest_donation_status: string | null;
}
export interface WorkflowSummary {
  donations_by_status: Record<string, number>;
  flags_by_status: Record<string, number> | null;
  open_flags: OpenFlagSummary[];
  recent_events: (WorkflowEvent & { product_name: string })[];
}
export const getWorkflowSummary = (signal?: AbortSignal) => request<{ data: WorkflowSummary }>("/api/workflow/summary", { signal });
