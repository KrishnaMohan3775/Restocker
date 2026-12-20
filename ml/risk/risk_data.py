"""Load batch-risk inputs from an ETL 1.1.0 dataset (read-only, via etl/reader.py).

Reuses the Phase 4D gate (ml/forecasting/dataset.py): the dataset must be the
1.1.0 versioned layout with the expected safety classes. Latent demand
(demand_ground_truth), which that loader also returns, is discarded at once and
never used by the risk module.

Returned separately:
  inputs  - feature sources only: batches (receipt attributes), batch_daily_snapshots
            (08:55 state; risk.score NOT loaded), price_changes (events),
            demand_observed (with known_at) and products (static)
  labels  - batch_outcomes: target + separate quantities, used only as labels
"""

import sys
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ml" / "forecasting"))
sys.path.insert(0, str(ROOT / "etl"))
import dataset as fc_dataset  # noqa: E402  (Phase 4D loader and safety gate)
from reader import open_dataset  # noqa: E402

REQUIRED_SAFETY = {"batches": "time_indexed", "batch_daily_snapshots": "point_in_time", "price_changes": "event",
                   "demand_observed": "point_in_time", "products": "reference", "batch_outcomes": "outcome_label"}
UnsafeDataset = fc_dataset.UnsafeDataset


@dataclass
class Inputs:
    batches: pd.DataFrame
    snapshots: pd.DataFrame
    price_changes: pd.DataFrame
    observed: pd.DataFrame
    products: pd.DataFrame


def load(client, etl_db):
    observed, truth, products, prov = fc_dataset.load(client, etl_db)   # gate: 1.1.0 + safety classes
    del truth                                                             # latent demand: never used here
    ds = open_dataset(client, etl_db)
    for coll, safety in REQUIRED_SAFETY.items():
        if ds.safety(coll) != safety:
            raise UnsafeDataset(f"{coll} has safety class {ds.safety(coll)!r}, expected {safety!r}")
    batches = pd.DataFrame([{k: d[k] for k in ("batch_id", "product_id", "category_id", "is_perishable",
                                                "received_date", "expiry_date", "qty_received", "original_price")}
                            for d in ds.batches.find()])
    snapshots = pd.DataFrame([{"batch_id": d["batch_id"], "product_id": d["product_id"],
                               "snapshot_date": d["snapshot_date"], "state_at": d["state_at"],
                               "expiry_date": d["state"]["expiry_date"], "qty_available": d["state"]["qty_available"],
                               "qty_remaining": d["state"]["qty_remaining"],
                               "current_price": d["state"]["current_price"]}             # risk.score excluded
                              for d in ds.batch_daily_snapshots.find({}, {"risk": 0})])
    price_changes = pd.DataFrame([{k: d[k] for k in ("batch_id", "product_id", "changed_at", "discount_percent")}
                                  for d in ds.price_changes.find()])
    labels = pd.DataFrame([{"batch_id": d["batch_id"], "is_perishable": d["is_perishable"], "is_final": d["is_final"],
                            "expiry_date": d["expiry_date"], "outcome": d["outcome"], "outcome_date": d["outcome_date"],
                            "unsold_risk_label": d["labels"]["unsold_risk_label"],
                            "waste_label": d["labels"]["waste_label"], "qty_received": d["quantities"]["received"],
                            "qty_sold": d["quantities"]["sold"], "qty_donated": d["quantities"]["donated"],
                            "qty_expired_unsold": d["quantities"]["expired_unsold"],
                            "qty_not_sold": d["quantities"]["not_sold"]}
                           for d in ds.batch_outcomes.find()])
    for frame, cols in ((batches, ("received_date", "expiry_date")), (snapshots, ("snapshot_date", "state_at", "expiry_date")),
                        (price_changes, ("changed_at",)), (labels, ("expiry_date", "outcome_date"))):
        for col in cols:
            frame[col] = pd.to_datetime(frame[col])
    end_date = pd.Timestamp(prov["generator"]["end_date"])
    return Inputs(batches, snapshots, price_changes, observed, products), labels, prov, end_date
