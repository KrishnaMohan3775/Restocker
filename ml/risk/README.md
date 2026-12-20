# Batch-level unsold-risk prediction (Phase 4E.1), synthetic data only

> **Every result here comes from synthetic data.** Labels come from the
> simulated store policy, in which markdowns and donations are triggered by a
> heuristic. Nothing here has been validated on real retail data.

## Run

```bash
# repository root, backend virtualenv; the ETL target must be an ETL 1.1.0 dataset
backend/.venv/Scripts/python.exe -I ml/risk/run_risk.py --etl-target restocker_test_etl_4d1 \
        [--risk-db restocker_synthetic_risk] [--test-days 90] [--val-days 90] [--seed 20241101]
backend/.venv/Scripts/python.exe -I tests/risk/test_risk.py restocker_test_risk_<new_name> [--etl-target restocker_test_etl_4d1]
```

| Module | Role |
|---|---|
| `risk_data.py` | applies the Phase 4D gate (a 1.1.0 dataset with the expected safety classes; the legacy target is refused) and checks the classes of the risk inputs; feature sources and labels come back separately; latent demand is discarded; snapshot `risk.score` is not loaded |
| `risk_features.py` | point-in-time features at the prediction timestamp; computes an audit column `info_max_at` and fails if it is later than `prediction_at` |
| `risk_models.py` | category-prior baseline; `HistGradientBoostingClassifier` |
| `risk_metrics.py` | precision, recall, F1, ROC-AUC, PR-AUC (average precision), Brier score, confusion matrix; undefined values are `None` |
| `risk_pipeline.py` | eligibility, chronological split, threshold selection, evaluation, scoring of open batches |
| `risk_store.py` | MongoDB persistence: owner marker, unique key, insert-if-absent, re-run verification |
| `run_risk.py` | CLI and orchestration |

## Target (unchanged source definition, `synthetic/outcomes.py`)

`batch_outcomes.labels.unsold_risk_label` is **1 if `qty_not_sold = qty_received − qty_sold > 0`**:
the batch did not sell fully to customers. **Donated units count as not
sold**, so this is **not** the waste label.

| Quantity | Definition (source field) |
|---|---|
| unsold quantity | `quantities.not_sold` = donated + expired unsold (for final batches) |
| wasted quantity | `quantities.expired_unsold`; `waste_label` is a **separate** target and is not used here |
| donated quantity | `quantities.donated` (sum of `picked_up_qty` of PICKED_UP donations) |

* **Outcome endpoint:** a batch is final when it sells out, or when its
  expiry date is on or before the last simulated day. Labels exist only for
  final, perishable batches. `outcome_date` is the sell-out or pickup day, or
  the expiry date when units expired.
* **Eligible population** (2,922 batches in v2): perishable, final,
  `expiry_date` ≤ the last simulated day.
  * **Excluded: batches expiring after the end.** They are final only because
    they already sold out, so their label is always 0 (17 batches in v2).
    Including them would bias the newest data toward "sold".
  * **Excluded: open batches** (no label yet) and non-perishables (no label).
* **Unsold is a superset of waste:** in v2, 5 eligible batches are unsold but
  not wasted, because the units were donated. Tests check that the three
  quantities stay separate.

## Prediction timestamp and features

**t = 08:55 on `received_date`.** This is the receipt-day snapshot, taken
after the 07:00 delivery and the 08:00 markdown run and before the store opens
at 09:00. There is one prediction per batch.

| Feature group | Features | Availability rule |
|---|---|---|
| product / category | `category_id`, `unit_cost`, `unit_weight_kg`, `supplier_lead_time_days`, `reorder_level` | static reference data |
| batch | `qty_received`, `original_price`, `shelf_life_days` (expiry − received) | fixed at receipt, ≤ t |
| price at t | `price_at_prediction`, `discount_at_prediction`, `price_to_cost` | receipt-day snapshot, `state_at` = t |
| competing stock | `qty_available_at_prediction`, `competing_qty_total`, `competing_qty_ahead` (same product, expiry ≤ own expiry), `competing_batches` | same-product snapshots with `state_at` = t |
| markdown history | `product_markdowns_28d`, `product_markdown_mean_pct_28d`, `days_since_product_markdown` | price changes with `changed_at` < t |
| demand history | `d_mean_7`, `d_mean_28`, `d_std_28`, `d_stockout_rate_28`, `d_uncensored_mean_28`, `d_same_dow_mean_4w`, `d_history_days`, `d_list_price_last` | Phase 4D `features.build` at origin `received_date` 00:00: only days fully known before that midnight |
| derived | `expected_demand_over_shelf_life`, `cover_ratio` = (qty + stock ahead) / expected demand (NaN if expected demand is 0 or unknown) | from the features above |
| calendar | `receipt_dow`, `receipt_month` | t |

**Not used:**
* the snapshot `risk.score`: the 07:45 heuristic that drives the simulated
  markdowns and donations, so it is coupled to the outcome;
* final batch state and final product price;
* outcomes and labels;
* any later snapshot, sale, markdown or donation;
* latent demand.

**Phase 4D forecasts are not used directly.** The persisted forecasts exist
only for the 7 days after the dataset ends. Producing point-in-time forecasts
for every historical receipt date would need rolling refits of a model trained
on latent demand, which is evaluation-only ground truth. The risk module
instead reuses Phase 4D's leakage-safe demand features, which use observed data
only.

## Model, baseline and evaluation

* **Baseline:** the category prior, i.e. the unsold rate of the batch's
  category in the training partition.
* **Model:** `HistGradientBoostingClassifier`.
  * Settings: learning rate 0.05, 200 iterations, 15 leaves, at least 20
    samples per leaf, L2 regularisation 1.0, no early stopping, seed
    20241101, `category_id` categorical.
  * **Class imbalance** (about 10% positives): `class_weight="balanced"`,
    computed from the training labels only. There is no resampling and no
    SMOTE.
* **Chronological split on the prediction date:**
  * **test:** batches predicted in the last 90 days, from 2026-08-03 on;
  * **train pool:** batches whose label was known before test start
    (`outcome_date` < 2026-08-03). 20 batches received before the test
    window but resolved after it are dropped;
  * **validation:** batches predicted in the 90 days before test start. The
    model is fitted on labels known before the validation start, and
    validation is used only to choose the decision threshold that maximises
    F1;
  * **final model:** refitted on the train pool and applied once to the test
    window. Both models are scored on identical test rows.
* **Metrics:** reported at the selected threshold and at 0.5, together with
  the class distribution of every partition.

### Results (v2 via `restocker_test_etl_4d1`, test n = 337, 34 positives = 10.1%)

| | Threshold | Precision | Recall | F1 | ROC-AUC | PR-AUC | Brier | TP / FP / TN / FN |
|---|---|---|---|---|---|---|---|---|
| **Model** | 0.388 (validation) | 0.345 | 0.588 | 0.435 | **0.866** | **0.497** | 0.0885 | 20 / 38 / 265 / 14 |
| Model | 0.5 | 0.405 | 0.500 | 0.447 | 0.866 | 0.497 | 0.0885 | 17 / 25 / 278 / 17 |
| Baseline | 0.162 (validation) | 0.220 | 0.706 | 0.336 | 0.715 | 0.189 | 0.0854 | 24 / 85 / 218 / 10 |
| Baseline | 0.5 | undefined | 0.000 | 0.000 | 0.715 | 0.189 | 0.0854 | 0 / 0 / 303 / 34 |

The model ranks batches much better than the baseline (PR-AUC 0.50 against
0.19, with a base rate of 0.10). Its probabilities are **not calibrated**,
because the balanced class weights push them upward; its Brier score is
slightly worse than the baseline's. Treat scores as rankings and risk levels,
not as frequencies.

## Persistence (`restocker_synthetic_risk`)

| Collection | Contents |
|---|---|
| `risk_state` | owner marker |
| `risk_runs` | config, features, dataset provenance, RUNNING → COMPLETE |
| `batch_risk_predictions` | `out_of_time_evaluation` (test batches) and `current_open_batches` (perishable batches still on hand at the end) |
| `risk_evaluations` | metrics, plus per-batch test predictions with labels, for audit |

* **Open-batch scoring:** open batches are scored by a model trained only on
  labels resolved **before the calendar day** of their earliest prediction
  timestamp (`outcome_date < normalize(prediction_at)`). This is version
  `hgb-unsold-risk-1.0.1`.
  * **The 1.0.0 open-batch records have a known defect.** Version 1.0.0
    compared the date-only `outcome_date` with the 08:55 timestamp, which
    admitted 5 labels resolved on the cutoff day itself.
  * **The 1.0.0 records are kept, not mutated.** The new run lists the run
    it supersedes in `supersedes_open_predictions_of_runs`.
  * **Consumers should read** `current_open_batches` records with
    `model_version = hgb-unsold-risk-1.0.1`.
  * **The out-of-time evaluation records are still version 1.0.0.** Their
    cutoffs were always midnights, so they are unaffected.
* **Prediction record fields:** `batch_id`, `product_id`, `prediction_at`,
  `risk_probability`, `decision_threshold`, `predicted_unsold`, `model_id`,
  `model_version`, `risk_run_id`, `dataset` (ETL database, run, hash,
  version), `synthetic: true`, and `provenance` (generator, feature-set
  version and hash, label cutoff, training rows, seed).
* **Keys and re-runs:** the unique key is (dataset hash, batch, prediction
  time, model id, model version). Writes are insert-if-absent; a re-run
  creates nothing new and fails if any value differs.
* **The operational `inventory_batch.risk_score` is never written.**

## Limitations

* Labels reflect the simulated policy. The risk heuristic causes the
  markdowns and donations, so this is not policy-free ground truth.
* There is one prediction per batch, made at receipt; risk is not updated
  during a batch's life.
* The test window is 90 days with 34 positives, so the metrics have wide
  uncertainty and there is only one seed.
* Probabilities are uncalibrated (see above).
* Frozen batches (90-day shelf life) are almost never unsold. Non-perishables
  are out of scope because they have no labels.
