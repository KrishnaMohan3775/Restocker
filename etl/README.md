# RESTOCKER ETL — synthetic MySQL → MongoDB (ETL 1.1.0; Phase 4C.1 + 4C corrections)

Loads the synthetic operational dataset into MongoDB for analytics and the
later ML phases. **All data is synthetic** (see `synthetic/README.md`).
Nothing here establishes real-world retail performance.

| | Database | Access |
|---|---|---|
| Source (MySQL) | `restocker_synthetic_v2` (default; any `restocker_synthetic*` except the operational DB) | read-only |
| Target (MongoDB) | `restocker_synthetic_analytics` (default; or `restocker_synthetic_analytics*` / `restocker_test_etl_*`) | written |
| Never written | live `restocker`, `restocker_analytics`, `restocker_auth`, `admin`, `config`, `local`, every other database | — |

Connection strings come from `MYSQL_URL` / `MONGO_URI` (environment or
`backend/.env`). They are never printed or logged.

## Architecture

| Module | Responsibility |
|---|---|
| `settings.py` | names, defaults, guards (`check_source`, `check_target`, protected databases) |
| `extract.py` | `SourceReader`: one read-only, consistent-snapshot MySQL transaction; batched streaming; source counts and fingerprint |
| `transform.py` | row → document functions; type normalisation; leakage separation |
| `collections_spec.py` | target collections, their source, **safety class** and indexes |
| `load.py` | `TargetStore`: ownership, lock, versioned collections, single-write promotion, rollback, retention, collection hashes |
| `reader.py` | **shared consumer helper**: resolves logical → physical collection names of the active (or previous) dataset |
| `checks.py` | validation of the loaded (not yet promoted) data |
| `run_etl.py` | orchestration, run log, CLI (`--rollback`) |

## Reading the data (consumers)

Collections are stored under versioned physical names
(`ds_<run_id>__<logical>`). **Never read them by name; always go through
`etl/reader.py`:**

```python
import sys; sys.path.insert(0, "etl")
from reader import open_dataset
ds = open_dataset(mongo_client, "restocker_synthetic_analytics")   # pins ONE dataset
ds["sales_lines"].find({"sold_at": {"$lt": t}})                     # or ds.sales_lines
ds.safety("batch_outcomes")      # "outcome_label"
ds.is_current()                  # False once a newer dataset was promoted
open_dataset(mongo_client, "restocker_synthetic_analytics", "previous")   # rollback target
```

`open_dataset` reads `etl_state` once. Every read through the returned object
sees the same, complete dataset, even if a newer run is promoted meanwhile:
promoted physical collections are never modified, and the previous dataset is
kept. A target still in the 1.0.0 layout (unversioned collections, such as
the current `restocker_synthetic_analytics`) is resolved as a
`legacy-unversioned` dataset.

## Execution flow (full load)

1. **Guards.** The source and target names are checked, and the two must
   differ.
2. **Ownership.** The target must be empty or hold `etl_state {_id:"state",
   owner:"restocker-etl"}`. An unowned non-empty database is refused.
3. **Lock.** The run inserts `etl_lock {_id:"lock"}` (a unique `_id`, with a
   TTL on `expires_at` of 6 h). A second concurrent run is refused.
4. **Run record.** `etl_runs` gets a `RUNNING` document.
5. **Extract.** `START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY`, and
   the session time zone is set to `+00:00`. The source must be a `COMPLETE`
   generator database. The run takes a source fingerprint (`CHECKSUM TABLE`
   of every base table) and the source row counts.
6. **Transform and load,** in dependency order: reference data → batches →
   sales, price changes, snapshots, outcomes → donations, donation events and
   NGO analytics → daily demand. Rows are streamed in batches of 5,000 into
   this run's own versioned collections, `ds_<run_id>__<collection>`, and
   indexes are created on them. Nothing references them yet.
7. **Validate** them (`checks.py`, 9 checks). Any failure aborts the run.
8. **Re-fingerprint the source.** If it changed during extraction, the run
   aborts.
9. **Hash** every collection: SHA-256 over the documents sorted by `_id`, as
   canonical JSON. Then compute the dataset hash over all the collection
   hashes.
10. **Promote with ONE write.** One `update_one` on `etl_state` sets
    `status: COMPLETE`, `current_run_id`, and `current` (the complete map
    from logical to physical names, plus the per-collection manifest), and
    moves the old `current` to `previous`. It is a compare-and-set: it only
    applies if `current_run_id` is still the value read when this run took
    the lock. Before that write, readers resolve only the old dataset; after
    it, only the new one. There is no intermediate state and no renaming.
11. **Run record and retention.** `etl_runs` is set to `SUCCESS`. Then every
    `ds_*` collection that neither `current` nor `previous` references is
    dropped (older datasets, and leftovers of dead runs). Legacy unversioned
    collections are never dropped automatically.
12. **Failure before the pointer write:** `etl_runs` is set to `FAILED` with
    the error, and this run's `ds_*` collections are dropped (never one that
    `etl_state` references). **`etl_state` is not written**, so the active
    dataset is unchanged. The lock is always released.

**Rollback:** `run_etl.py --rollback` swaps `current` and `previous` in one
atomic write (under the lock). Running it again rolls forward.

MongoDB here is a standalone server, so multi-collection transactions are not
available. Consistency instead comes from immutable versioned collections and
one single-document pointer update, which is atomic in MongoDB.

## Source tables and views

Extracted (explicit columns, ordered by primary key): `category`, `supplier`,
`product`, `ngo`, `synthetic_base_price_history`, `inventory_batch`, `sale`,
`price_change`, `donation`, `synthetic_daily_demand`,
`synthetic_batch_daily_snapshot`, `synthetic_batch_outcome`, and
`synthetic_generation_meta` (provenance only).

**Not extracted:** the views `v_expiring_soon`, `v_low_stock`, `v_waste` and
`v_impact`. They are computed against the real `CURDATE()`, which is
meaningless for a simulated history; their information is available
point-in-time from the base tables. Procedures, triggers and events are
business logic, not data.

## Target collections

| Collection | Source | Safety class | `_id` |
|---|---|---|---|
| `categories` | category | reference | category_id |
| `suppliers` | supplier | reference | supplier_id |
| `products` | product + category + supplier (static attributes, **no price**) | reference | product_id |
| `product_final_state` | product.base_price (end-of-simulation list price) | final_state | product_id |
| `ngos` | ngo | reference | ngo_id |
| `list_price_history` | synthetic_base_price_history | time_indexed | `product_id:YYYY-MM-DD` |
| `batches` | inventory_batch (receipt attributes) | time_indexed | batch_id |
| `sales_lines` | sale + batch.product_id | event | sale_line_id |
| `price_changes` | price_change + batch.product_id | event | change_id |
| `donation_events` | derived from donation timestamps | event | `donation_id:EVENT` |
| `batch_daily_snapshots` | synthetic_batch_daily_snapshot | point_in_time | `batch_id:YYYY-MM-DD` |
| `demand_observed` | synthetic_daily_demand (observable columns) | point_in_time | `product_id:YYYY-MM-DD` |
| `demand_ground_truth` | synthetic_daily_demand (latent columns) | evaluation_only | `product_id:YYYY-MM-DD` |
| `donations` | donation + batch + product | final_state | donation_id |
| `batch_final_state` | inventory_batch (mutable columns) | final_state | batch_id |
| `batch_outcomes` | synthetic_batch_outcome | outcome_label | batch_id |
| `ngo_donation_analytics` | aggregated from donation | outcome_label | ngo_id |
| `etl_state`, `etl_runs`, `etl_lock` | ETL metadata (`etl_collections` exists only in 1.0.0 targets) | — | — |

These are **logical** names. Physically, each one is `ds_<run_id>__<name>`
and is resolved through `etl/reader.py`.

**Safety classes** describe how a collection may be used for a feature at
prediction time *t*:

| Class | Use |
|---|---|
| `reference` | safe (static master data) |
| `time_indexed` | safe for rows with effective or receipt date ≤ *t* |
| `event` | safe for events with event time < *t* |
| `point_in_time` | safe for rows whose state or known time ≤ *t* |
| `evaluation_only` | ground truth: an evaluation target, **never** a model input |
| `final_state` | end-of-simulation values: **unsafe** as historical features |
| `outcome_label` | outcomes, labels and full-history aggregates: **unsafe** as features |

The class of every collection is also stored in
`etl_state.current.collections.<name>.safety` (`Dataset.safety(name)`).

## Field mappings and transformation rules

* **DECIMAL → float.** Prices have 2 decimals; risk and fractions have 4.
  `NULL` stays `null` and is **never** replaced by 0. For example,
  `ngo_donation_analytics.kg_picked_up` is `null` if any product weight is
  unknown.
* **DATE → BSON datetime at 00:00 UTC** (BSON has no date-only type), for
  example `received_date`, `expiry_date`, `snapshot_date`, `date`.
  **DATETIME → BSON datetime** unchanged. The generator's clock is UTC.
* **TINYINT(1) → bool.** `sale.sale_id` (BIGINT from `UUID_SHORT()`) →
  string. `ngo.accepts_categories` JSON → a list, or `null` meaning every
  category (`accepts_all_categories: true`).
* **Renamed fields:**
  * `product.base_price` → `product_final_state.list_price_at_simulation_end`.
    It is the end value, so it is **not** in `products`. Use
    `list_price_history` (effective dates) or
    `demand_observed.opening.list_price_at_open` for the price on a date.
  * `sale.sale_date` → `sold_at` (timestamp) plus `sale_date` (day).
  * `sale.discount` → `discount_percent`.
  * `inventory_batch.risk_score` / `status` → `risk_score_final` /
    `status_final` in `batch_final_state`.
  * `donation.status` → `status_final`.
* **Derived fields:**
  * `batches.shelf_life_days = expiry_date − received_date` (`null` for
    non-perishables).
  * `donations.weight_kg = qty × unit_weight_kg`.
  * `demand_observed.closing.sales_censored = stockout`.
  * `opening.known_at`, `closing.known_at` and `risk.known_at` are
    rule-derived times from the documented daily timeline, marked
    `timestamp_source: "rule"`.
* **NULL expiry** (non-perishable batches) stays `null` in `batches`,
  `batch_outcomes` and `state.expiry_date`. In the snapshots,
  `state.days_to_expiry` is then `null`.

## Leakage prevention

* **Demand.** `demand_observed` holds what the store saw, grouped by **when
  it became known**:

  | Group | Fields | Known at |
  |---|---|---|
  | `opening` | `available_at_open`, `price_at_open`, `list_price_at_open` | `opening.known_at` = 09:00 of `date` |
  | `closing` | `fulfilled_qty`, `stockout`, `sales_censored`, `transactions` | `closing.known_at` = 21:00 of `date` |

  **Rule:** use a group only when its `known_at` ≤ the prediction time. To
  forecast day D (issued before trading), use `closing.*` of days < D only;
  `opening.*` of D only if the forecast is issued after 09:00. Never filter on
  `date` alone: it is 00:00 and does not mean the values were known then.
  The rule is also stored as `availability` metadata in the dataset manifest,
  and validation enforces the grouping. On stockout days
  (`closing.sales_censored: true`), `fulfilled_qty` is censored and **is not
  demand**. `latent_demand` and `unmet_demand` exist only in
  `demand_ground_truth`, which is evaluation-only.
* **Product price.** `products` holds static attributes only. The
  end-of-simulation list price is isolated in `product_final_state`
  (final_state).
* **Batches.** `batches` holds receipt-time attributes only. The final
  `qty_remaining`, `qty_reserved`, `current_price`, `risk_score` and
  `status` are isolated in `batch_final_state`.
* **Outcomes and labels** (`unsold_risk_label`, `waste_label`) are isolated
  in `batch_outcomes`.
* **Donations.** The final status is in `donations` (final_state). Use
  `donation_events` for history.
* **Enforced before promotion:** no feature-safe collection may contain the
  fields `latent_demand`, `unmet_demand`, `outcome`, `labels`,
  `unsold_risk_label`, `waste_label`, `qty_remaining_end`, `status_final`,
  `risk_score_final`, `qty_not_sold`, `qty_expired_unsold`, `outcome_date`
  or `list_price_at_simulation_end`. `batches` may not contain end-state
  fields. `demand_observed` must have exactly the `opening` and `closing`
  groups.

### Inventory quantity semantics (`batch_outcomes.quantities`)

| Field | Meaning |
|---|---|
| `received` | received quantity |
| `sold` | sold to customers |
| `donated` | picked up by NGOs |
| `expired_unsold` | **waste**: stock left when the batch expired |
| `remaining_end` | still on sale at the end of the simulation |
| `reserved_end` | reserved at the end (a subset of `remaining_end`) |
| `not_sold` | `received − sold` = donated + expired_unsold + remaining_end |

`received = sold + donated + expired_unsold + remaining_end` is checked for
every batch. `labels.unsold_risk_label` is the **not-sold** target, which
includes donated units. `labels.waste_label` is the **waste** target, which
counts expired unsold units only.

### Snapshot timing (`batch_daily_snapshots`)

| Field | Moment |
|---|---|
| `state_at` | 08:55 of `snapshot_date`: the capture time of everything in `state` (quantities, prices, status) |
| `risk.score` | the `risk_score` value **known at 07:45** (`risk.known_at`, `risk.timestamp_source: "rule"`) of `snapshot_date`, from the daily 07:45 update, or earlier if the batch was not sellable at 07:45 |

`risk.score` is **not** recomputed at 08:55, and it is not part of `state`.
A reservation released between 07:45 and 08:55 (an 08:15 NGO rejection) can
make it describe an earlier stock state than `state`. In v2 that affects 5
rows. This is a timestamp-alignment issue, not leakage. Phase 4C must treat
`risk.score` as a **07:45 feature**, using `risk.known_at`.

### Donation events (`donation_events`)

| Event | Time | reservation_delta |
|---|---|---|
| `APPROVED_OFFERED` | `approved_at` | +qty |
| `ACCEPTED` | `responded_at` | 0 |
| `REJECTED` | `responded_at` | −qty |
| `PICKED_UP` | `picked_up_at` | −qty |
| `CANCELLED` | `cancelled_at` | −qty if it had been approved, else 0 |
| `EXPIRED` | 06:00 on `pickup_by + 1` (`timestamp_source: "rule"`) | −qty if approved, else 0 |

Not recorded in the source, so not emitted: the moment a match is created
(`PENDING_APPROVAL`). Validation shows that replaying the events up to each
`state_at` reproduces every snapshot's `qty_reserved`, and that summing them
gives each batch's final reservation.

## Full load and incremental loading

**Implemented: a full, repeatable load.** Every run rebuilds all collections
as a new versioned set, validates it and promotes it with one pointer write. Document `_id`s are
deterministic, so a re-run produces identical documents and no duplicates.
The same source always yields the same `dataset_hash`.

**Incremental loading is not implemented.** It would not be reliable here:
* `inventory_batch` and `donation` are updated in place and have no
  `updated_at` or change-tracking column, so changed rows cannot be
  detected;
* the only append-only tables are `sale`, `price_change` and the snapshots.

Each `etl_runs` document records watermarks (`MAX(sale_line_id)`,
`MAX(change_id)`, `MAX(snapshot_date)`) so incremental support can be added
for the append-only tables later. The mutable tables would still need a full
refresh, or source-side change tracking. In practice the synthetic source is
static (a generator database is never modified after `COMPLETE`).

## Running

```bash
# repository root, backend virtualenv
backend/.venv/Scripts/python.exe -I etl/run_etl.py                     # v2 -> restocker_synthetic_analytics
backend/.venv/Scripts/python.exe -I etl/run_etl.py --source restocker_synthetic_v2 --target restocker_test_etl_mine
backend/.venv/Scripts/python.exe -I etl/run_etl.py --rollback --target restocker_test_etl_mine   # previous <-> current
backend/.venv/Scripts/python.exe -I tests/etl/test_etl.py restocker_test_etl_<new_base> [--source restocker_synthetic_t3_a]
```

Exit codes: `0` success, `1` failure (run marked `FAILED`), `2` refused by a
safety guard.

## Validation (before promotion, `checks.py`)

1. Every collection's count equals its source table's count (for
   `donation_events` and `ngo_donation_analytics`, the counts are recomputed
   from the source with SQL).
2. Referential integrity: products ↔ categories and suppliers; sales, price
   changes, snapshots, donations and events ↔ batches, with matching
   `product_id`; outcomes and final state ↔ batches; demand and price history
   ↔ products; donations ↔ NGOs; events ↔ donations.
3. NULL expiry dates are preserved, and non-perishables have no
   `days_to_expiry`.
4. Feature-safe collections contain no outcome, end-state or ground-truth
   fields.
5. Snapshot `state_at` = 08:55 and `risk.known_at` = 07:45, marked
   rule-derived. `demand_observed` has exactly the `opening` group (known
   09:00) and the `closing` group (known 21:00), with no stray fields at the
   top level.
6. Outcome quantities reconcile with `sales_lines`, `donations` and
   `batch_final_state`.
7. Donation events reconcile with the final reservations.
8. Replaying the donation events reproduces every snapshot reservation.

## Results (4C corrections, ETL 1.1.0, executed)

* **`tests/etl/test_etl.py`: 19/19.** The original 13 now read through
  `reader.py`, plus:
  * test_14: readers see one consistent dataset across a promotion;
  * test_15: promotion is exactly one `etl_state` update, with no renames,
    and retention keeps 2 sets;
  * test_16: rollback;
  * test_17: the final product price is not a reference feature, and a load
    that leaks it is refused;
  * test_18: opening and closing availability, checked against source sale
    timestamps;
  * test_19: a legacy dataset is kept as the rollback target.

  test_09 now injects a concurrent `etl_state` change before the pointer
  write: the new dataset is not exposed and the old one stays active.
* **Full v2 load** into the new scratch target `restocker_test_etl_c2_full`:
  `SUCCESS`, 9/9 checks, about 15 s. The dataset hash is `d8c37ba9…`; it
  differs from 1.0.0's `67a2adaa…` because the document layout changed
  (`products`, `product_final_state`, `demand_observed`, `risk`).
* `restocker_synthetic_analytics` is **unchanged** (still 1.0.0 /
  `67a2adaa…`, legacy layout) and readable through `reader.py`. The next
  run against it would keep it as the `previous` (rollback) dataset.

## Results (Phase 4C.1, executed, ETL 1.0.0)

* **Full load of `restocker_synthetic_v2` → `restocker_synthetic_analytics`:**
  run twice, both `SUCCESS` with all 8 checks passing. The dataset hash was
  `67a2adaa…` both times, and the second run created no duplicates. The
  separate target `restocker_test_etl_full_repro` gives the same dataset hash
  and identical per-collection hashes.
* **Collection counts:** `sales_lines` 72,630; `batch_daily_snapshots`
  27,714; `demand_observed` and `demand_ground_truth` 21,900 each;
  `batches`, `batch_final_state` and `batch_outcomes` 3,388 each; `price_changes`
  364; `list_price_history` 210; `products` 30; `ngos` 24; `donations` 18;
  `donation_events` 44; `suppliers` 15; `categories` 10;
  `ngo_donation_analytics` 3.
* **Independent spot check:** 300 random sales lines, 300 snapshots, 300
  demand days and all 3,388 outcomes, field by field against MySQL: 0
  mismatches.
* **`tests/etl/test_etl.py`:** 13/13 tests, covering:
  * extraction counts, transformation, referential integrity, NULL expiry and
    dates/timestamps;
  * re-runs without duplicates, and reproducibility;
  * failure after staging (the previous dataset is kept, the run is FAILED
    and staging is dropped);
  * failure during promotion (`PROMOTION_FAILED`, never COMPLETE);
  * refusal by the lock;
  * preservation of the source and `restocker_analytics`;
  * target and source isolation, and leakage separation.

## Known limitations

* **Full load only** (see above). Each run rewrites about 186k documents
  (around 14 s for v2).
* **Missing timestamps:** the moment a donation match is created is not in
  the source, and an `EXPIRED` donation's time is derived from the
  generator's documented rule.
* **Final-state collections:** `product_final_state`, `batch_final_state`
  and `donations.status_final` are end-of-simulation values. They are kept
  for analytics and must not be used as historical features.
* **Availability times are rule-based:** `opening.known_at` (09:00) and
  `closing.known_at` (21:00) follow the generator's documented timeline; the
  source has no per-row timestamps for them. Other point-in-time fields
  (`list_price_history.effective_date`, `batches.received_date`,
  `sales_lines.sale_date`) are still day values at 00:00. Use `sold_at`,
  `changed_at`, `event_at`, `state_at` and the `known_at` fields for
  intra-day cut-offs.
* **Enforcement depends on consumers using `reader.py`** and the
  `known_at` / safety metadata. MongoDB cannot stop a client that reads
  physical `ds_*` collections directly or ignores `known_at`.
* **Retention:** two datasets (current and previous) are kept, so storage is
  about twice one dataset. A reader that pins a dataset can lose it after
  **two** further promotions.
* **Run interruption:** a hard kill or Ctrl-C (anything that is not an
  `Exception`) between loading and the pointer write leaves `etl_runs` at
  `RUNNING` and its `ds_*` collections behind. The active dataset is never
  affected, and the next successful run drops the leftovers.
* **Representation:** DECIMAL values are stored as floats (exact at their
  2- or 4-decimal source precision), and dates are stored as UTC-midnight
  datetimes.
* **Locks:** a crashed run leaves `etl_lock` until its TTL (6 h) expires, or
  until an operator removes it after checking that no ETL run is active.
* **1.0.0 targets:** legacy unversioned collections, and their
  `etl_collections`, are left in place, even after they stop being the
  previous dataset. Remove them manually once they are no longer needed.
* **All data is synthetic.**
