/**
 * Manager-facing backend endpoints (contracts from backend/README.md and the Flask routes).
 * Every function goes through `request` (auth header, error parsing, 401 -> session end).
 * Nothing here computes business rules: eligibility, markdown tiers, matching and the
 * donation lifecycle are decided by the database procedures behind these endpoints.
 */

import { request } from "@/lib/api";

export interface ListResponse<T> {
  data: T[];
  count: number;
  pagination?: { limit: number; offset: number; total: number };
}

function qs(params: Record<string, string | number | boolean | null | undefined>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
}

// ------------------------------------------------------------------ master data / inventory

export interface Category { category_id: number; name: string; is_perishable: number | boolean; shelf_life_days: number | null }
export interface Product {
  product_id: number; name: string; base_price: number; unit_cost: number; reorder_level: number;
  category_id: number; category_name: string; supplier_id: number; supplier_name: string; unit_weight_kg: number | null;
}
export type BatchStatus = "ACTIVE" | "LOW_STOCK" | "EXPIRED" | "DEPLETED" | "DONATED";
export interface Batch {
  batch_id: number; product_id: number; product_name: string; qty_received: number; qty_remaining: number;
  received_date: string; expiry_date: string | null; current_price: number; risk_score: number; status: BatchStatus;
  original_price: number; qty_reserved: number; qty_available: number;
}

export const getCategories = (signal?: AbortSignal) => request<ListResponse<Category>>("/api/categories", { signal });
export const getProducts = (signal?: AbortSignal) => request<ListResponse<Product>>("/api/products", { signal });
export const getBatches = (
  f: { product_id?: number; status?: BatchStatus; expiring_within_days?: number; limit?: number; offset?: number },
  signal?: AbortSignal,
) => request<ListResponse<Batch>>(`/api/batches${qs(f)}`, { signal });
export const getBatch = (id: number, signal?: AbortSignal) => request<{ data: Batch }>(`/api/batches/${id}`, { signal });

// ------------------------------------------------------------------ reports (operational MySQL)

export interface ExpiringRow {
  batch_id: number; product_id: number; product_name: string; category_name: string; qty_remaining: number;
  expiry_date: string; days_to_expiry: number; current_price: number; risk_score: number; status: BatchStatus;
}
export interface LowStockRow { product_id: number; product_name: string; category_name: string; reorder_level: number; total_available_stock: number }
export interface InventoryCategoryRow {
  category_id: number; category_name: string; batches: number; units_remaining: number; units_reserved: number;
  units_available: number; units_expiring_7d: number; units_expired: number; retail_value: number; cost_value: number;
}
export interface InventorySummary {
  data: InventoryCategoryRow[]; count: number;
  summary: Omit<InventoryCategoryRow, "category_id" | "category_name">;
}
export interface SalesRow {
  sale_day?: string; product_id?: number; product_name?: string; category_id?: number; category_name?: string; channel?: string;
  transactions: number; units_sold: number; revenue: number; markdown_amount: number; gross_margin: number;
}
export interface SalesReport { data: SalesRow[]; count: number; group_by: string; summary: { transactions: number; units_sold: number; revenue: number } }
export interface WasteRow {
  batch_id: number; product_id: number; product_name: string; category_name: string; qty_received: number;
  wasted_quantity: number; received_date: string; expiry_date: string; current_price: number; estimated_waste_cost: number;
}
export interface Impact { total_units_donated: number; completed_donations: number; total_expired_units: number; expired_batches: number }
export interface DonationsReport {
  data: {
    by_status: { status: DonationStatus; donations: number; units: number; units_picked_up: number; weight_kg: number }[];
    by_ngo: { ngo_id: number; ngo_name: string; donations: number; open_donations: number; completed_donations: number; units_donated: number }[];
    summary: { donations: number; units_picked_up: number; open_donations: number };
  };
}

export const getExpiringSoon = (signal?: AbortSignal) => request<ListResponse<ExpiringRow>>("/api/reports/expiring-soon", { signal });
export const getLowStock = (signal?: AbortSignal) => request<ListResponse<LowStockRow>>("/api/reports/low-stock", { signal });
export const getInventorySummary = (signal?: AbortSignal) => request<InventorySummary>("/api/reports/inventory-summary", { signal });
export const getSalesReport = (f: { group_by: "day" | "product" | "category" | "channel"; date_from?: string; date_to?: string }, signal?: AbortSignal) =>
  request<SalesReport>(`/api/reports/sales${qs(f)}`, { signal });
export const getWaste = (signal?: AbortSignal) =>
  request<ListResponse<WasteRow> & { summary: { total_wasted_quantity: number; total_estimated_waste_cost: number } }>("/api/reports/waste", { signal });
export const getImpact = (signal?: AbortSignal) => request<{ data: Impact }>("/api/reports/impact", { signal });
export const getDonationsReport = (signal?: AbortSignal) => request<DonationsReport>("/api/reports/donations", { signal });

// ------------------------------------------------------------------ markdowns (sp_apply_markdowns)

export interface PriceRow {
  batch_id: number; product_id: number; product_name: string; original_price: number; current_price: number;
  discount_percent: number; expiry_date: string | null; days_to_expiry: number | null; risk_score: number; status: BatchStatus; qty_available: number;
}
export interface PriceChange {
  change_id: number; batch_id: number; product_id: number; product_name: string; old_price: number; new_price: number;
  discount_percent: number; changed_at: string; reason: string;
}
export const getPrices = (f: { product_id?: number; discounted?: boolean }, signal?: AbortSignal) =>
  request<ListResponse<PriceRow>>(`/api/prices${qs(f)}`, { signal });
export const getPriceChanges = (f: { batch_id?: number; product_id?: number; limit?: number; offset?: number }, signal?: AbortSignal) =>
  request<ListResponse<PriceChange>>(`/api/price-changes${qs(f)}`, { signal });
export const runMarkdowns = () => request<{ data: { batches_marked_down: number } }>("/api/markdowns/run", { method: "POST" });

// ------------------------------------------------------------------ donations (stored procedures)

export type DonationStatus = "PENDING_APPROVAL" | "OFFERED" | "ACCEPTED" | "REJECTED" | "PICKED_UP" | "CANCELLED" | "EXPIRED";
export interface Donation {
  donation_id: number; batch_id: number; product_id: number; product_name: string; ngo_id: number; ngo_name: string;
  qty: number; weight_kg: number | null; status: DonationStatus; pickup_by: string; offer_unit_price: number;
  offered_at: string | null; approved_by: string | null; approved_at: string | null; responded_at: string | null;
  picked_up_qty: number; picked_up_at: string | null; rejection_reason: string | null; cancelled_by: string | null; cancelled_at: string | null;
  /** Phase 8 offer rounds (absent on databases without the migration; null = terms not recorded). */
  offer_original_price?: number | null; offer_discount_percent?: number | null; offer_round?: number;
  /** Round number of the offer that replaced this one (null = not replaced). */
  superseded_by_round?: number | null;
  /** Manager responses only: the linked rounds. */
  previous_donation_id?: number | null; superseded_by_donation_id?: number | null;
}
export interface TimelineEvent { event: string; at: string | null; by: string | null }
export interface Recommendation {
  donation_id: number; ngo_id: number; ngo_name: string; qty: number; weight_kg: number | null; pickup_by: string; offer_unit_price: number;
  ngo: { lat: number | null; lng: number | null; has_valid_coordinates: boolean; accepts_categories: string[] | null; capacity_kg_per_day: number; is_verified: boolean };
  next_action: string;
}
export interface BatchRecommendations {
  batch: {
    batch_id: number; product_id: number; product_name: string; category: string; qty_remaining: number; qty_reserved: number;
    qty_unreserved: number; expiry_date: string | null; days_to_expiry: number | null; original_price: number; current_price: number;
    risk_score: number; status: BatchStatus;
  };
  recommendations: Recommendation[];
  open_donations: Donation[];
  matched: boolean;
  decided_by: string;
  offer_price_rule: string;
}

export const getDonations = (f: { status?: DonationStatus; ngo_id?: number; batch_id?: number; limit?: number; offset?: number }, signal?: AbortSignal) =>
  request<ListResponse<Donation>>(`/api/donations${qs(f)}`, { signal });
export const getDonation = (id: number, signal?: AbortSignal) =>
  request<{ data: Donation & { timeline: TimelineEvent[] } }>(`/api/donations/${id}`, { signal });
export const getBatchRecommendations = (batchId: number, signal?: AbortSignal) =>
  request<{ data: BatchRecommendations; message?: string | null }>(`/api/batches/${batchId}/donation-recommendations`, { signal });
export const runMatching = () => request<{ data: { donations_created: number } }>("/api/donations/match", { method: "POST" });
export interface ExpireResult { expired_donations: number; batches_released: number; units_released: number; inconsistent_batches: number }
export const expireDonations = () => request<{ data: ExpireResult }>("/api/donations/expire", { method: "POST" });
export const approveDonation = (id: number) => request<{ data: Donation; message: string | null }>(`/api/donations/${id}/approve`, { method: "POST" });
/** Manager "reject" of a recommendation = cancellation (sp_cancel_donation); NGO rejection is an NGO action. */
export const cancelDonation = (id: number) => request<{ data: Donation; message: string | null }>(`/api/donations/${id}/cancel`, { method: "POST" });
export const confirmPickup = (id: number, picked_up_qty: number) =>
  request<{ data: Donation; message: string | null }>(`/api/donations/${id}/pickup`, { method: "POST", body: { picked_up_qty } });

// ------------------------------------------------------------------ discount escalation (sp_escalate_donation_offer)

export interface EscalationLevel { discount_percent: number; offer_unit_price: number | null; is_current: boolean; selectable: boolean }
export interface BatchRule { rule: string; description: string; passed: boolean; value: number | string | null }
/** GET /api/donations/<id>/escalation. The server decides `eligible`, `reasons` and `selectable`; the
 *  procedure re-checks everything when the escalation is confirmed. */
export interface EscalationInfo {
  donation_id: number; batch_id: number; product_name: string; ngo_name: string; status: DonationStatus; offer_round: number;
  original_price: number | null; current_discount_percent: number | null; current_offer_unit_price: number;
  eligible: boolean; reasons: string[]; batch_rules: BatchRule[] | null; next_discount_percent: number | null;
  min_discount_percent: number; max_discount_percent: number; step_percent: number; allowed_discounts: number[];
  levels: EscalationLevel[]; price_basis: string; decided_by: string; note: string;
}
export const getEscalation = (id: number, signal?: AbortSignal) =>
  request<{ data: EscalationInfo }>(`/api/donations/${id}/escalation`, { signal });
export const escalateDonation = (id: number, discount_percent: number) =>
  request<{ data: { previous: Donation; donation: Donation }; message: string | null }>(
    `/api/donations/${id}/escalate`, { method: "POST", body: { discount_percent, confirm: true } });

// ------------------------------------------------------------------ NGOs

export interface Ngo {
  ngo_id: number; name: string; capacity_kg_per_day: number; lat: number | null; lng: number | null;
  accepts_categories: string[] | null; accepts_all_categories: boolean; is_verified: boolean; eligible_for_matching: boolean;
  open_donations: number; open_donation_kg: number; booked_kg_today: number; remaining_capacity_kg_today: number;
  has_valid_coordinates: boolean; coordinate_issue: "missing" | "out_of_range" | null; coordinate_source: string;
}
export interface NgoFilters { verified?: boolean; eligible?: boolean; category?: string; q?: string }
export const getNgos = (f: NgoFilters, signal?: AbortSignal) =>
  request<ListResponse<Ngo> & { unavailable_fields: string[] }>(`/api/ngos${qs({ ...f })}`, { signal });
export const getNgoMap = (f: NgoFilters, signal?: AbortSignal) =>
  request<{
    data: Pick<Ngo, "ngo_id" | "name" | "lat" | "lng" | "is_verified" | "accepts_categories" | "accepts_all_categories" | "capacity_kg_per_day" | "remaining_capacity_kg_today" | "open_donations" | "eligible_for_matching">[];
    count: number; without_coordinates: { ngo_id: number; name: string; coordinate_issue: string }[]; coordinate_source: string;
  }>(`/api/ngos/map${qs({ ...f })}`, { signal });
export const getNgo = (id: number, signal?: AbortSignal) =>
  request<{ data: Ngo & { capacity_by_pickup_date: { pickup_by: string; booked_kg: number; remaining_kg: number }[] } }>(`/api/ngos/${id}`, { signal });

// ------------------------------------------------------------------ synthetic ML predictions (read-only, advisory)

export interface ForecastRow {
  product_id: number; product_name: string | null; forecast_date: string; horizon_days: number; predicted_demand: number;
  target: string; model_id: string; model_version: string; run_id: string; is_synthetic: boolean;
}
export interface ForecastResponse {
  data: ForecastRow[]; count: number; is_synthetic: true; disclaimer: string; message?: string;
  forecast_run: { run_id: string; origin_date: string; generated_at: string; primary_model: string; model_version: string; baseline_version: string;
    dataset: { etl_db: string; dataset_run_id: string; dataset_hash: string; etl_version: string }; note: string };
}
export interface RiskRow {
  batch_id: number; product_id: number; prediction_at: string; risk_probability: number; decision_threshold: number | null;
  predicted_unsold: boolean | null; prediction_set: "current_open_batches" | "out_of_time_evaluation"; model_id: string; model_version: string;
  run_id: string; is_synthetic: boolean; provenance: { trained_on: string; label_cutoff: string; train_rows: number; feature_set_version: string };
}
export interface RiskResponse {
  data: RiskRow[]; count: number; is_synthetic: true; disclaimer: string; advisory_only: string; message?: string;
  selection: { set: string; risk_run_id: string; model_version: string; current_open_version_rule: string; superseded_runs: string[] };
  dataset: { etl_db: string; dataset_run_id: string; dataset_hash: string; etl_version: string }; target: string;
}
export const getForecasts = (f: { product_id?: number; date_from?: string; date_to?: string; model?: "hgb_poisson" | "seasonal_naive" | "all" }, signal?: AbortSignal) =>
  request<ForecastResponse>(`/api/forecasts/demand${qs(f)}`, { signal });
export const getRisk = (f: { set?: "current" | "evaluation"; batch_id?: number; product_id?: number; predicted_unsold?: boolean }, signal?: AbortSignal) =>
  request<RiskResponse>(`/api/risk/batches${qs(f)}`, { signal });
