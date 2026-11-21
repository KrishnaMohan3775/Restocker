"""Batch outcomes derived only from recorded transactions (generator v1.1).

Per batch (end_date = last simulated day):
  qty_received        inventory_batch.qty_received
  qty_sold            SUM(sale.qty)                  (sales are blocked after expiry)
  qty_donated         SUM(donation.picked_up_qty) of PICKED_UP donations
  final               qty_remaining = 0, or expiry_date <= end_date (selling window over)
  qty_expired_unsold  qty_remaining of final batches  (stock left when it expired)
  qty_remaining_end   qty_remaining of non-final batches (still on sale at the end)
  qty_reserved_end    qty_reserved at the end (only non-final batches can hold any)
  qty_not_sold        qty_received - qty_sold = donated + expired_unsold + remaining_end

  Reconciliation (CHECK enforced):
      qty_received = qty_sold + qty_donated + qty_expired_unsold + qty_remaining_end

Outcome (final batches):
  SOLD_OUT                 donated = 0, expired_unsold = 0
  DONATED                  sold = 0,  donated > 0, expired_unsold = 0
  PARTIALLY_DONATED        sold > 0,  donated > 0, expired_unsold = 0
  UNSOLD_EXPIRED           sold = 0,  donated = 0, expired_unsold > 0
  PARTIALLY_SOLD_EXPIRED   expired_unsold > 0 and (sold > 0 or donated > 0)
  OPEN                     not final (censored, no labels)

Targets (perishable, final batches only; NULL otherwise):
  NOT-SOLD target (unchanged from v1.0, NOT a waste target):
      unsold_qty        = qty_not_sold
      unsold_fraction   = unsold_qty / qty_received
      unsold_risk_label = 1 if unsold_qty > 0 else 0
    "The batch did not sell fully to customers before expiry": donated
    units count, because they were not sold.
  WASTE target (new in v1.1):
      waste_fraction    = qty_expired_unsold / qty_received
      waste_label       = 1 if qty_expired_unsold > 0 else 0
    "Units were discarded at expiry": donated units do not count.
"""

from decimal import ROUND_HALF_UP, Decimal

OUTCOME_SQL = """
SELECT b.batch_id, b.product_id, c.category_id, c.is_perishable, b.received_date, b.expiry_date,
       b.qty_received, b.qty_remaining, b.qty_reserved,
       COALESCE(s.sold, 0), COALESCE(d.donated, 0),
       s.last_sale, d.last_pickup
FROM inventory_batch b
JOIN product p ON p.product_id = b.product_id
JOIN category c ON c.category_id = p.category_id
LEFT JOIN (SELECT batch_id, CAST(SUM(qty) AS SIGNED) AS sold, MAX(DATE(sale_date)) AS last_sale
           FROM sale GROUP BY batch_id) s ON s.batch_id = b.batch_id
LEFT JOIN (SELECT batch_id, CAST(SUM(picked_up_qty) AS SIGNED) AS donated, MAX(DATE(picked_up_at)) AS last_pickup
           FROM donation WHERE status = 'PICKED_UP' GROUP BY batch_id) d ON d.batch_id = b.batch_id
ORDER BY b.batch_id
"""


def fraction(part, whole):
    """part / whole to 4 decimals, rounding half up exactly like MySQL ROUND()."""
    return (Decimal(part) / Decimal(whole)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def classify(sold, donated, expired):
    if expired == 0:
        if donated == 0:
            return "SOLD_OUT"
        return "PARTIALLY_DONATED" if sold > 0 else "DONATED"
    if sold == 0 and donated == 0:
        return "UNSOLD_EXPIRED"
    return "PARTIALLY_SOLD_EXPIRED"


def build_outcomes(db, end_date):
    rows = []
    for (batch_id, pid, cat, perishable, received, expiry, qty_received, remaining, reserved,
         sold, donated, last_sale, last_pickup) in db.q(OUTCOME_SQL):
        final = remaining == 0 or (expiry is not None and expiry <= end_date)
        expired_unsold = remaining if final else 0
        remaining_end = 0 if final else remaining
        not_sold = qty_received - sold
        if final:
            outcome = classify(sold, donated, expired_unsold)
            outcome_date = expiry if expired_unsold > 0 else max(
                d for d in (last_sale, last_pickup) if d is not None)
        else:
            outcome, outcome_date = "OPEN", None
        labelled = final and bool(perishable)
        rows.append((
            batch_id, pid, cat, perishable, received, expiry, qty_received, sold, donated,
            expired_unsold, remaining_end, reserved, not_sold, outcome, outcome_date, 1 if final else 0,
            not_sold if labelled else None,
            fraction(not_sold, qty_received) if labelled else None,
            (1 if not_sold > 0 else 0) if labelled else None,
            fraction(expired_unsold, qty_received) if labelled else None,
            (1 if expired_unsold > 0 else 0) if labelled else None,
        ))
    db.many("INSERT INTO synthetic_batch_outcome VALUES (" + ", ".join(["%s"] * 21) + ")", rows)
    return len(rows)
