/**
 * NGO-facing donation endpoints (backend/routes_donations.py). The backend scopes every call to the
 * NGO linked to the signed-in account (ngo_id from the token): only offers made to that NGO are
 * listed or readable, and another NGO's donation answers 404. Lifecycle rules live in the
 * procedures: sp_accept_donation (OFFERED -> ACCEPTED, no inventory change, refused after the pickup
 * deadline) and sp_reject_donation (OFFERED -> REJECTED, reservation released).
 */

import { request } from "@/lib/api";
import type { Donation, DonationStatus, ListResponse, TimelineEvent } from "@/lib/manager-api";

export interface NgoDonation extends Donation {
  category_name: string;
  expiry_date: string | null;
  original_price: number;
  /** DATEDIFF(pickup_by, CURDATE()) from the server; negative = deadline passed. */
  days_to_pickup_deadline: number | null;
}

export const getMyDonations = (f: { status?: DonationStatus }, signal?: AbortSignal) =>
  request<ListResponse<NgoDonation>>(`/api/donations${f.status ? `?status=${f.status}` : ""}`, { signal });
export const getMyDonation = (id: number, signal?: AbortSignal) =>
  request<{ data: NgoDonation & { timeline: TimelineEvent[] } }>(`/api/donations/${id}`, { signal });
export const acceptDonation = (id: number) =>
  request<{ data: NgoDonation; message: string | null }>(`/api/donations/${id}/accept`, { method: "POST" });
export const rejectDonation = (id: number, reason?: string) =>
  request<{ data: NgoDonation; message: string | null }>(`/api/donations/${id}/reject`, { method: "POST", body: reason ? { reason } : {} });

/** Display groups over the backend statuses (labels only; no rule is applied here). */
export const isOpenOffer = (d: NgoDonation) => d.status === "OFFERED";
export const deadlinePassed = (d: NgoDonation) => d.days_to_pickup_deadline != null && d.days_to_pickup_deadline < 0;
