import { deadlinePassed, type NgoDonation } from "@/lib/ngo-api";

/**
 * Counts and sums over the NGO's own donation rows as returned by the backend (display only).
 * "Accepted" (committed, not collected) and "picked up" (stock handed over, recorded by the store)
 * are kept apart: only PICKED_UP rows count as received.
 */
export function ngoStats(rows: NgoDonation[]) {
  const by = (s: NgoDonation["status"]) => rows.filter((d) => d.status === s);
  const picked = by("PICKED_UP");
  const accepted = by("ACCEPTED");
  const offered = by("OFFERED");
  return {
    total: rows.length,
    offered: offered.length,
    available: offered.filter((d) => !deadlinePassed(d)).length,
    accepted: accepted.length,
    acceptedUnits: accepted.reduce((t, d) => t + d.qty, 0),
    rejected: by("REJECTED").length,
    cancelled: by("CANCELLED").length,
    expired: by("EXPIRED").length,
    pickedUp: picked.length,
    unitsReceived: picked.reduce((t, d) => t + d.picked_up_qty, 0),
    kgReceived: picked.reduce((t, d) => t + (d.weight_kg ?? 0), 0),
    retailValueReceived: picked.reduce((t, d) => t + d.picked_up_qty * d.original_price, 0),
  };
}
