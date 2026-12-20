"""Validation of the staged dataset before promotion.

Every check returns a list of violations (empty = pass). Expected values come
from the source (separate SQL counts) or from cross-collection reconciliation,
not from the transformation code being checked.
"""

from datetime import datetime, time

from collections_spec import (CLOSING_FIELDS, COLLECTIONS, FEATURE_SAFE_CLASSES, FORBIDDEN_IN_BATCHES,
                              FORBIDDEN_IN_SAFE, OPENING_FIELDS)

ONE_TO_ONE = {"categories": "categories", "suppliers": "suppliers", "products": "products", "ngos": "ngos",
              "product_final_state": "products",
              "list_price_history": "list_price_history", "batches": "batches", "batch_final_state": "batches",
              "sales_lines": "sales_lines", "price_changes": "price_changes", "donations": "donations",
              "demand_observed": "daily_demand", "demand_ground_truth": "daily_demand",
              "batch_daily_snapshots": "snapshots", "batch_outcomes": "outcomes"}


def _keys(doc, prefix=""):
    for k, v in doc.items():
        yield k
        if isinstance(v, dict):
            yield from _keys(v, f"{prefix}{k}.")


def expected_donation_events(reader):
    r = reader.rows("""SELECT SUM(approved_at IS NOT NULL) a, SUM(responded_at IS NOT NULL) r,
                              SUM(status = 'PICKED_UP') p, SUM(status = 'CANCELLED') c, SUM(status = 'EXPIRED') e
                       FROM donation""")[0]
    return int(sum(v or 0 for v in r.values()))


def run_checks(store, reader, source_counts):
    s = store.staging
    results = []

    def check(name, violations):
        results.append({"check": name, "passed": not violations, "violations": violations[:10],
                        "violation_count": len(violations)})

    # 1. counts vs the source
    counts = {c: s(c).count_documents({}) for c in COLLECTIONS}
    v = [f"{c}: {counts[c]} != source {source_counts[ds]}" for c, ds in ONE_TO_ONE.items() if counts[c] != source_counts[ds]]
    exp_events = expected_donation_events(reader)
    if counts["donation_events"] != exp_events:
        v.append(f"donation_events: {counts['donation_events']} != expected {exp_events}")
    n_ngos = reader.rows("SELECT COUNT(DISTINCT ngo_id) n FROM donation")[0]["n"]
    if counts["ngo_donation_analytics"] != n_ngos:
        v.append(f"ngo_donation_analytics: {counts['ngo_donation_analytics']} != {n_ngos}")
    check("counts match the source", v)

    # 2. referential integrity
    ids = {c: set(d["_id"] for d in s(c).find({}, {"_id": 1})) for c in
           ("products", "categories", "suppliers", "ngos", "batches", "donations")}
    batch_product = {d["_id"]: d["product_id"] for d in s("batches").find({}, {"product_id": 1})}
    v = []
    for d in s("products").find({}, {"category_id": 1, "supplier_id": 1}):
        if d["category_id"] not in ids["categories"] or d["supplier_id"] not in ids["suppliers"]:
            v.append(f"product {d['_id']}")
    for coll in ("sales_lines", "price_changes", "donations", "batch_daily_snapshots", "donation_events"):
        for d in s(coll).find({}, {"batch_id": 1, "product_id": 1}):
            if batch_product.get(d["batch_id"]) != d["product_id"]:
                v.append(f"{coll} {d['_id']}: batch/product mismatch")
    for coll in ("batch_final_state", "batch_outcomes"):
        if set(d["_id"] for d in s(coll).find({}, {"_id": 1})) != ids["batches"]:
            v.append(f"{coll}: batch id set differs from batches")
    if set(d["_id"] for d in s("product_final_state").find({}, {"_id": 1})) != ids["products"]:
        v.append("product_final_state: product id set differs from products")
    for coll in ("demand_observed", "demand_ground_truth", "list_price_history", "batches"):
        v += [f"{coll} {d['_id']}" for d in s(coll).find({}, {"product_id": 1}) if d["product_id"] not in ids["products"]]
    v += [f"donation {d['_id']} ngo" for d in s("donations").find({}, {"ngo_id": 1}) if d["ngo_id"] not in ids["ngos"]]
    v += [f"event {d['_id']}" for d in s("donation_events").find({}, {"donation_id": 1}) if d["donation_id"] not in ids["donations"]]
    check("referential integrity (products, batches, sales, donations, NGOs)", v)

    # 3. NULL expiry preserved (never zero-filled)
    src_null = reader.rows("SELECT COUNT(*) n FROM inventory_batch WHERE expiry_date IS NULL")[0]["n"]
    v = []
    if s("batches").count_documents({"expiry_date": None}) != src_null:
        v.append("batches expiry_date null count differs from source")
    v += [f"batch {d['_id']} null expiry but perishable" for d in s("batches").find({"expiry_date": None, "is_perishable": True})]
    v += [f"snapshot {d['_id']}" for d in s("batch_daily_snapshots").find(
        {"$or": [{"state.expiry_date": None, "state.days_to_expiry": {"$ne": None}},
                 {"state.expiry_date": {"$ne": None}, "state.days_to_expiry": None}]})]
    check("NULL expiry dates preserved for non-perishables", v)

    # 4. leakage separation (feature-safe collections carry no outcome/end-state fields)
    v = []
    for coll, spec in COLLECTIONS.items():
        if spec["safety"] in FEATURE_SAFE_CLASSES:
            for d in s(coll).find({}):
                bad = set(_keys(d)) & FORBIDDEN_IN_SAFE
                if bad:
                    v.append(f"{coll} {d['_id']}: {sorted(bad)}")
                    break
    for d in s("batches").find({}):
        bad = set(d) & FORBIDDEN_IN_BATCHES
        if bad:
            v.append(f"batches {d['_id']}: {sorted(bad)}")
            break
    check("feature-safe collections contain no outcome, end-state or ground-truth fields", v)

    # 5. snapshot timing semantics
    v = [d["_id"] for d in s("batch_daily_snapshots").find({}, {"snapshot_date": 1, "state_at": 1, "risk": 1})
         if d["state_at"] != datetime.combine(d["snapshot_date"].date(), time(8, 55))
         or d["risk"]["known_at"] != datetime.combine(d["snapshot_date"].date(), time(7, 45))
         or d["risk"].get("timestamp_source") != "rule"]
    check("snapshot state_at is 08:55 and risk.known_at is 07:45 of snapshot_date (rule-derived)", v)

    # 5b. demand availability: opening fields known 09:00, closing fields 21:00, nothing at top level
    v = []
    for d in s("demand_observed").find({}):
        day0 = d["date"].date()
        if set(d) != {"_id", "product_id", "date", "opening", "closing"}:
            v.append(f"{d['_id']}: unexpected top-level fields {sorted(set(d) - {'_id', 'product_id', 'date'})}")
        elif (set(d["opening"]) != OPENING_FIELDS | {"known_at", "timestamp_source"}
              or set(d["closing"]) != CLOSING_FIELDS | {"known_at", "timestamp_source"}
              or d["opening"]["known_at"] != datetime.combine(day0, time(9))
              or d["closing"]["known_at"] != datetime.combine(day0, time(21))):
            v.append(f"{d['_id']}: availability groups wrong")
    check("demand_observed opening fields known at 09:00, closing fields at 21:00", v)

    # 6. outcome quantity reconciliation and sales totals
    sold = {}
    for d in s("sales_lines").find({}, {"batch_id": 1, "qty": 1}):
        sold[d["batch_id"]] = sold.get(d["batch_id"], 0) + d["qty"]
    picked = {}
    for d in s("donations").find({"status_final": "PICKED_UP"}, {"batch_id": 1, "picked_up_qty": 1}):
        picked[d["batch_id"]] = picked.get(d["batch_id"], 0) + d["picked_up_qty"]
    final = {d["_id"]: d for d in s("batch_final_state").find({})}
    v = []
    for d in s("batch_outcomes").find({}):
        q = d["quantities"]
        if q["received"] != q["sold"] + q["donated"] + q["expired_unsold"] + q["remaining_end"]:
            v.append(f"outcome {d['_id']}: received != sold + donated + expired_unsold + remaining_end")
        if q["not_sold"] != q["received"] - q["sold"] or q["reserved_end"] > q["remaining_end"]:
            v.append(f"outcome {d['_id']}: not_sold/reserved")
        if q["sold"] != sold.get(d["_id"], 0) or q["donated"] != picked.get(d["_id"], 0):
            v.append(f"outcome {d['_id']}: sold/donated differ from sales_lines/donations")
        if q["expired_unsold"] + q["remaining_end"] != final[d["_id"]]["qty_remaining"]:
            v.append(f"outcome {d['_id']}: remaining differs from batch_final_state")
    check("outcome quantities reconcile with sales, donations and final state", v)

    # 7. donation events rebuild each batch's final reservation
    delta = {}
    for d in s("donation_events").find({}, {"batch_id": 1, "reservation_delta": 1}):
        delta[d["batch_id"]] = delta.get(d["batch_id"], 0) + d["reservation_delta"]
    v = [f"batch {b}: events {delta.get(b, 0)} != final reserved {f['qty_reserved']}"
         for b, f in final.items() if delta.get(b, 0) != f["qty_reserved"]]
    check("donation events reconcile with final reservations", v)

    # 8. replaying donation events up to each 08:55 state reproduces the snapshot reservation
    events = {}
    for d in s("donation_events").find({}, {"batch_id": 1, "event_at": 1, "reservation_delta": 1}):
        events.setdefault(d["batch_id"], []).append((d["event_at"], d["reservation_delta"]))
    v = []
    for d in s("batch_daily_snapshots").find({}, {"batch_id": 1, "state_at": 1, "state.qty_reserved": 1}):
        replay = sum(delta for at, delta in events.get(d["batch_id"], []) if at < d["state_at"])
        if replay != d["state"]["qty_reserved"]:
            v.append(f"snapshot {d['_id']}: replay {replay} != {d['state']['qty_reserved']}")
    check("donation-event replay reproduces every snapshot reservation", v)
    return results
