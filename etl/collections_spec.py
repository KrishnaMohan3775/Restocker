"""Target MongoDB collections: content, source, safety class and indexes.

Safety classes (how a collection may be used for features at prediction time t):
  reference        static master data (safe)
  time_indexed     safe for rows whose effective/receipt date <= t
  event            safe for events with event time < t
  point_in_time    safe for rows whose state/known time <= t
  evaluation_only  simulation ground truth: an evaluation target, never an input
  final_state      end-of-simulation state: UNSAFE as a historical feature
  outcome_label    outcomes / labels / full-history aggregates: UNSAFE as a feature
"""

COLLECTIONS = {
    "categories": {"safety": "reference", "source": "category",
                   "description": "Product categories and shelf life", "indexes": []},
    "suppliers": {"safety": "reference", "source": "supplier",
                  "description": "Suppliers and lead times", "indexes": []},
    "products": {"safety": "reference", "source": "product + category + supplier",
                 "description": "Static product attributes with category and supplier. No price: the list "
                                "price changes over time (list_price_history; end value in product_final_state).",
                 "indexes": [["category_id"], ["supplier_id"]]},
    "product_final_state": {"safety": "final_state", "source": "product.base_price",
                            "description": "End-of-simulation list price per product (UNSAFE as a feature; "
                                           "use list_price_history or demand_observed.opening.list_price_at_open)",
                            "indexes": []},
    "ngos": {"safety": "reference", "source": "ngo",
             "description": "NGO master data; accepts_categories null = accepts every category", "indexes": []},
    "list_price_history": {"safety": "time_indexed", "source": "synthetic_base_price_history",
                           "description": "List-price revisions per product (effective_date)",
                           "indexes": [["product_id", "effective_date"]]},
    "batches": {"safety": "time_indexed", "source": "inventory_batch (receipt attributes only)",
                "description": "Batch attributes fixed at receipt; no end-state fields",
                "indexes": [["product_id"], ["received_date"], ["expiry_date"]]},
    "sales_lines": {"safety": "event", "source": "sale + inventory_batch.product_id",
                    "description": "Fulfilled sale lines (sold_at = event time)",
                    "indexes": [["batch_id"], ["product_id", "sold_at"], ["sale_id"]]},
    "price_changes": {"safety": "event", "source": "price_change + inventory_batch.product_id",
                      "description": "Markdown history (changed_at = event time)",
                      "indexes": [["batch_id", "changed_at"], ["product_id"]]},
    "donation_events": {"safety": "event", "source": "derived from donation timestamps",
                        "description": "Donation lifecycle events with reservation deltas; EXPIRED time is "
                                       "rule-derived (timestamp_source='rule'); match creation not recorded",
                        "indexes": [["batch_id", "event_at"], ["donation_id"], ["ngo_id"]]},
    "batch_daily_snapshots": {"safety": "point_in_time", "source": "synthetic_batch_daily_snapshot",
                              "description": "08:55 batch state (state_at) with risk.score known at 07:45 "
                                             "(risk.known_at), not recomputed at 08:55",
                              "indexes": [["batch_id", "snapshot_date"], ["product_id", "snapshot_date"],
                                          ["snapshot_date"]]},
    "demand_observed": {"safety": "point_in_time", "source": "synthetic_daily_demand (observable columns)",
                        "description": "Observed demand per product-day in two groups: opening.* known at 09:00 "
                                       "(stock, prices) and closing.* known at 21:00 (fulfilled_qty, stockout, "
                                       "sales_censored, transactions). Use a group only if its known_at <= the "
                                       "prediction time: closing values of day D are never features for day D. "
                                       "closing.fulfilled_qty is censored on stockout days.",
                        "availability": {"opening": "09:00 of date (opening.known_at)",
                                         "closing": "21:00 of date (closing.known_at)"},
                        "indexes": [["product_id", "date"], ["date"]]},
    "demand_ground_truth": {"safety": "evaluation_only", "source": "synthetic_daily_demand (latent columns)",
                            "description": "Latent and unmet demand: forecasting evaluation target only",
                            "indexes": [["product_id", "date"]]},
    "donations": {"safety": "final_state", "source": "donation + inventory_batch + product",
                  "description": "Final donation records (status_final); use donation_events for history",
                  "indexes": [["batch_id"], ["ngo_id"], ["status_final"]]},
    "batch_final_state": {"safety": "final_state", "source": "inventory_batch (mutable columns)",
                          "description": "End-of-simulation remaining/reserved/price/status/risk",
                          "indexes": [["product_id"]]},
    "batch_outcomes": {"safety": "outcome_label", "source": "synthetic_batch_outcome",
                       "description": "Outcome quantities (sold, donated, expired_unsold, remaining_end, "
                                      "reserved_end, not_sold) and labels (unsold_risk_label, waste_label)",
                       "indexes": [["product_id"], ["outcome"], ["labels.unsold_risk_label"]]},
    "ngo_donation_analytics": {"safety": "outcome_label", "source": "aggregated from donation",
                               "description": "Per-NGO aggregates over the full donation history",
                               "indexes": []},
}

FEATURE_SAFE_CLASSES = {"reference", "time_indexed", "event", "point_in_time"}

# Fields that must never appear in feature-safe collections (outcome / end-state / ground truth).
FORBIDDEN_IN_SAFE = {"latent_demand", "unmet_demand", "outcome", "labels", "unsold_risk_label", "waste_label",
                     "qty_remaining_end", "status_final", "risk_score_final", "qty_not_sold",
                     "qty_expired_unsold", "outcome_date", "list_price_at_simulation_end", "base_price_final"}
# Same-day end-of-trading values must stay inside demand_observed.closing (known 21:00).
CLOSING_FIELDS = {"fulfilled_qty", "stockout", "sales_censored", "transactions"}
OPENING_FIELDS = {"available_at_open", "price_at_open", "list_price_at_open"}
# Fields that would carry end-of-simulation state into the receipt-time batches collection.
FORBIDDEN_IN_BATCHES = {"qty_remaining", "qty_reserved", "current_price", "risk_score", "status"}

ETL_META = ("etl_state", "etl_runs", "etl_lock", "etl_collections")

# Physical (versioned) collection names: ds_<run_id>__<logical name>. Consumers never use
# them directly; they resolve logical -> physical through etl/reader.py.
DATASET_PREFIX = "ds_"


def physical_name(run_id, logical):
    return f"{DATASET_PREFIX}{run_id}__{logical}"
