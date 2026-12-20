# RESTOCKER backend: configuration, integration and API contract

This is a Flask REST API over the operational MySQL database, with MongoDB for
authentication and for **read-only, synthetic** ML outputs. It was written
during the Phase 4F integration-readiness pass and reflects the implementation
as tested.

## 1. Integration map

```
                          +---------------------- Flask app (backend/app.py) ----------------------+
 browser / frontend ----> | auth.before_request: bearer token -> MongoDB restocker_auth (sessions)  |
   (Bearer token)         | deny-by-default roles: @roles(...) / @public on every /api route        |
                          |                                                                          |
                          |  routes.py, routes_sales.py, routes_markdowns.py,                        |
                          |  routes_donations.py, routes_reports.py ---------------------------------+--> MySQL `restocker`
                          |     (reads: parameterized SQL; writes: stored procedures only, plus      |     (operational: tables,
                          |      POST /api/batches as one INSERT)                                    |      views, procedures,
                          |                                                                          |      triggers, daily event)
                          |  routes_ml.py (read-only) ------------------------------------------------+--> MongoDB restocker_synthetic_forecasts
                          |     product names via etl/reader.py ------------------------------------+--> MongoDB <ETL 1.1.0 target> (synthetic)
                          |                                                                          +--> MongoDB restocker_synthetic_risk
                          +--------------------------------------------------------------------------+
 offline, never run by the API:
   synthetic/generate.py -> MySQL restocker_synthetic_v2 -> etl/run_etl.py -> MongoDB ETL target
   ml/forecasting/run_forecast.py -> restocker_synthetic_forecasts
   ml/risk/run_risk.py -> restocker_synthetic_risk
```

**Database separation** (all names come from configuration):

| Store | Default name | Written by | The API |
|---|---|---|---|
| Operational MySQL | `restocker` (from `MYSQL_URL`) | the API (procedures), the daily event | reads and writes |
| Synthetic MySQL source | `restocker_synthetic_v2` | `synthetic/` generator | **never accessed** |
| MongoDB auth | `restocker_auth` (`MONGO_AUTH_DB_NAME`) | the API (login, logout, accounts), `create_manager.py` | reads and writes |
| Synthetic ETL target | e.g. `restocker_test_etl_4d1`, recorded in each forecast run | `etl/run_etl.py` | reads product names only |
| Forecasts | `restocker_synthetic_forecasts` (`FORECAST_DB_NAME`) | `ml/forecasting` | read-only |
| Batch risk | `restocker_synthetic_risk` (`RISK_DB_NAME`) | `ml/risk` | read-only |
| Legacy analytics | `restocker_analytics` | Phase 1 seed scripts | not used by any endpoint |

**Synthetic IDs are not operational IDs.** The `product_id` and `batch_id`
values in forecast and risk responses belong to the synthetic dataset. The API
never joins them to operational inventory, never writes predictions into
`inventory_batch.risk_score`, and never changes prices, status or donation
eligibility because of them. No request runs the generator, the ETL or model
training.

## 2. Configuration and running

Environment variables, from `backend/.env` or the process environment (never
commit real values):

| Variable | Required | Meaning |
|---|---|---|
| `MYSQL_URL` | yes | SQLAlchemy URL of the operational database, e.g. `mysql+pymysql://<user>:<password>@localhost:3306/restocker` |
| `MONGO_URI` | yes | MongoDB connection URI |
| `SECRET_KEY` | yes | Flask secret |
| `MONGO_AUTH_DB_NAME` | no | default `restocker_auth` |
| `AUTH_TOKEN_TTL_MINUTES` | no | default `480` |
| `FORECAST_DB_NAME` | no | default `restocker_synthetic_forecasts` |
| `RISK_DB_NAME` | no | default `restocker_synthetic_risk` |

**Database profile.** `RESTOCKER_PROFILE` chooses which database set the API
uses:

| Value | MySQL database | Auth database |
|---|---|---|
| `operational` (default) | from `MYSQL_URL` | `MONGO_AUTH_DB_NAME`, default `restocker_auth` |
| `demo` | `DEMO_MYSQL_DATABASE`, default `restocker_demo`; same server and credentials as `MYSQL_URL`, or `DEMO_MYSQL_URL` | `DEMO_MONGO_AUTH_DB_NAME`, default `restocker_demo_auth` |

The demo profile **refuses to start** if any of these hold:
* the database is not `restocker_demo*` or `restocker_test_demo*`;
* the connected database differs from the configured one;
* the database has no `demo_provenance` row (an incomplete build);
* the auth database is not a demo database.

It never falls back to the operational database. `GET /api/health` reports
`"profile"`. Building the demo database and its accounts is described in
`demo/DEMO_GUIDE.md`.

```bash
cd backend
.venv/Scripts/python.exe create_manager.py --email manager@example.com --name "Store Manager"   # first manager (hidden prompt)
.venv/Scripts/python.exe app.py                                                               # http://127.0.0.1:5000
RESTOCKER_PROFILE=demo .venv/Scripts/python.exe app.py                                       # demo database set
```

**Before the first login,** run `create_manager.py` once. Managers can be
created **only** with this script; STAFF and NGO accounts are then created by
a manager through `POST /api/users`.

## 3. Conventions for every endpoint

* **Authentication:** `Authorization: Bearer <access_token>` from
  `POST /api/auth/login`.
  * Missing, invalid, expired or revoked token: **401**.
  * Wrong role: **403**.
  * An NGO user's `ngo_id` always comes from the token.
  * Body fields `approved_by`, `cancelled_by`, `actor`, `user` or `user_id`
    are rejected (**400**); the acting user is always taken from the token.
* **Success:**
  * list: `{"data": [...], "count": n}`;
  * single object: `{"data": {...}}`;
  * creation: **201**.
* **Error:** `{"error": {"status": 404, "message": "Batch 999 not found"}}`.

  | Status | Meaning |
  |---|---|
  | 400 | validation error, or procedure errno 5400 |
  | 401 | authentication |
  | 403 | role |
  | 404 | not found (also used for records an NGO user may not see) |
  | 405 | method not allowed |
  | 409 | lifecycle state conflict, or procedure errno 5409 |
  | 500 | unexpected error; the message is generic and leaks no internals |
  | 503 | MySQL busy, or MongoDB unavailable |

* **Pagination:** opt-in on `/api/products`, `/api/batches`, `/api/sales`,
  `/api/donations`, `/api/prices`, `/api/price-changes` and
  `/api/batches/<id>/price-history`.
  * Send `?limit=` (1–200) and `&offset=`; the response then adds
    `"pagination": {"limit", "offset", "total"}`.
  * Without `limit`, all rows are returned.
* **Formats:**
  * Dates: `YYYY-MM-DD`.
  * Operational datetimes: ISO-8601 without a time zone, in the **server's
    local time**, because MySQL `DATETIME` is naive.
  * Synthetic prediction datetimes: ISO-8601 on the **simulation clock (UTC)**.
  * Token `expires_at`: UTC.
* **Units:**
  * Quantities are item units.
  * Prices are in the store currency as stored (2 decimals).
  * Weights and NGO capacity are in **kg**; capacity is kg per pickup day.
  * Booked kg = `qty × product.unit_weight_kg`.
  * Discounts are percentages.
  * Risk and probabilities are 0–1.
* **Booleans in query strings:** `true` or `false`. `/api/prices?discounted=`
  also accepts `1`/`0` and `yes`/`no`.

## 4. Endpoint contracts

### Authentication and accounts

| Method & path | Role | Request | Response `data` |
|---|---|---|---|
| `POST /api/auth/login` | public | `{"email", "password"}` | `{"access_token", "token_type": "Bearer", "expires_at", "user": {user_id, email, name, role, ngo_id, is_active, created_at}}`; 401 "Invalid email or password" |
| `POST /api/auth/logout` | any | — | `{"logged_out": true}`; the token is revoked |
| `GET /api/auth/me` | any | — | the current user |
| `POST /api/auth/change-password` | any | `{"current_password", "new_password"}` | `{"password_changed": true, "logged_out": true}`; all sessions are revoked |
| `POST /api/users` | MANAGER | `{"email", "password", "role": "STAFF"\|"NGO", "name"?, "ngo_id"?}` (NGO needs an existing `ngo_id`) | the new user (201) |
| `GET /api/users` | MANAGER | — | the users list |
| `PATCH /api/users/<user_id>` | MANAGER | `{"is_active": true\|false}` only | the updated user; deactivation revokes sessions |

### Health and master data

| Method & path | Role | Parameters | Response |
|---|---|---|---|
| `GET /api/health` | public | — | `{"data": {"mysql": "ok", "mongodb": "ok"}}`; 503 if either is down |
| `GET /api/categories` | MANAGER, STAFF | — | `category_id, name, is_perishable, shelf_life_days` |
| `GET /api/suppliers` | MANAGER, STAFF | — | `supplier_id, name, lead_time_days` |
| `GET /api/products` | MANAGER, STAFF | `category_id`, `supplier_id`, pagination | `product_id, name, base_price, unit_cost, reorder_level, category_id, category_name, supplier_id, supplier_name, unit_weight_kg` |
| `GET /api/products/<id>` | MANAGER, STAFF | — | one product; 404 |

### Inventory

| Method & path | Role | Parameters / body | Response |
|---|---|---|---|
| `GET /api/batches` | MANAGER, STAFF | `product_id`, `status` (ACTIVE, LOW_STOCK, EXPIRED, DEPLETED, DONATED), `expiring_within_days` (0–365), pagination | `batch_id, product_id, product_name, qty_received, qty_remaining, received_date, expiry_date, current_price, risk_score, status, original_price, qty_reserved, qty_available` |
| `GET /api/batches/<id>` | MANAGER, STAFF | — | one batch; 404 |
| `POST /api/batches` | MANAGER, STAFF | `{"product_id", "qty_received", "received_date"?, "expiry_date"?, "current_price"?, "risk_score"?}` | 201 with the batch. Status ACTIVE, `original_price = current_price` (default `base_price`); perishables default expiry to received + shelf life |

**Stock fields:** `qty_remaining` is on hand. `qty_reserved` is held for
approved (OFFERED or ACCEPTED) donations. **`qty_available = qty_remaining −
qty_reserved`** is what can be sold, marked down or matched.
`risk_score` is the operational heuristic, not the ML model.

### Sales (FEFO)

| Method & path | Role | Parameters / body | Response |
|---|---|---|---|
| `POST /api/sales` | MANAGER, STAFF | `{"product_id", "quantity", "channel": "IN_STORE"\|"ONLINE"}` | 201: `{sale_id (string), sale_date, channel, product_id, product_name, total_quantity, total_amount, line_count, lines: [{sale_line_id, batch_id, expiry_date, qty, unit_price, discount, line_total}]}` |
| `GET /api/sales` | MANAGER, STAFF | `product_id`, `channel`, `date_from`, `date_to`, pagination | sale summaries, newest first |
| `GET /api/sales/<sale_id>` | MANAGER, STAFF | — | a sale with its lines; 400 if the id is not numeric, 404 if missing |

**Sales workflow:**
* `sp_place_sale` allocates the quantity in **one transaction** across
  unreserved stock of sellable, unexpired batches, **earliest expiry first**.
* Each line is priced at the batch's `current_price`.
* Triggers set the batch status (for example DEPLETED).
* Insufficient unreserved stock gives **409** and writes nothing; stock never
  goes negative.
* `sale_id` is a string, because it is a 64-bit value.

### Markdowns

| Method & path | Role | Parameters | Response |
|---|---|---|---|
| `POST /api/markdowns/run` | MANAGER | — | `{"batches_marked_down": n}` |
| `GET /api/prices` | MANAGER, STAFF | `product_id`, `discounted`, pagination | sellable batches: `batch_id, product_id, product_name, original_price, current_price, discount_percent, expiry_date, days_to_expiry, risk_score, status, qty_available` |
| `GET /api/price-changes` | MANAGER, STAFF | `batch_id`, `product_id`, pagination | `change_id, batch_id, product_id, product_name, old_price, new_price, discount_percent, changed_at, reason` |
| `GET /api/batches/<id>/price-history` | MANAGER, STAFF | pagination | price changes of one batch; 404 |

**Markdown rules** (`sp_apply_markdowns`; prices are computed from
`original_price` and never compounded):

| Days to expiry | Risk score | New price |
|---|---|---|
| ≤ 1 | ≥ 0.60 | 50% of original |
| ≤ 2 | ≥ 0.50 | 65% of original |
| ≤ 3 | ≥ 0.40 | 80% of original |

Skipped: batches with reserved stock, batches with an open donation, expired
batches and non-sellable batches. Each change is logged by a trigger in
`price_change`.

### Reports (operational MySQL; not synthetic)

| Method & path | Role | Parameters | Response |
|---|---|---|---|
| `GET /api/reports/sales` | MANAGER | `group_by=day\|product\|category\|channel`, `date_from`, `date_to` | rows `transactions, units_sold, revenue, markdown_amount, gross_margin`, plus `summary`; an empty period gives count 0 |
| `GET /api/reports/donations` | MANAGER | — | `{by_status: [...], by_ngo: [...], summary}` |
| `GET /api/reports/inventory-summary` | MANAGER, STAFF | — | per category: units remaining, reserved, available, expiring in 7 days, expired; retail and cost value; plus `summary` |
| `GET /api/reports/expiring-soon` | MANAGER, STAFF | `days` (0–7) | batches expiring within 7 days |
| `GET /api/reports/low-stock` | MANAGER, STAFF | — | products below reorder level |
| `GET /api/reports/waste` | MANAGER | — | expired unreserved stock, with `summary` totals |
| `GET /api/reports/impact` | MANAGER | — | `{total_units_donated, completed_donations, total_expired_units, expired_batches}` |

### NGOs and map

| Method & path | Role | Parameters | Response |
|---|---|---|---|
| `GET /api/ngos` | MANAGER | `verified`, `eligible`, `category` (category name), `q` (name contains), `bbox=min_lat,min_lng,max_lat,max_lng` | NGO rows (below), plus `units` and `unavailable_fields: ["address", "contact"]` |
| `GET /api/ngos/map` | MANAGER | same filters | `data`: markers with valid coordinates; `without_coordinates: [{ngo_id, name, coordinate_issue}]`; `coordinate_source` |
| `GET /api/ngos/<id>` | MANAGER; NGO: own NGO only (others 404) | — | an NGO row plus `capacity_by_pickup_date: [{pickup_by, booked_kg, remaining_kg}]` |

**NGO row fields:** `ngo_id, name, capacity_kg_per_day, lat, lng,
accepts_categories (list, or null = every category), accepts_all_categories,
is_verified, eligible_for_matching (verified and capacity > 0),
open_donations, open_donation_kg, booked_kg_today,
remaining_capacity_kg_today, has_valid_coordinates,
coordinate_issue (null, "missing" or "out_of_range"), coordinate_source`.

* **Coordinates** come only from MySQL `ngo.lat` and `ngo.lng`; they are never
  generated. CHECK constraints keep stored values in range.
* **The category filter** uses the same rule as `sp_match_donations`. An
  unknown category returns 400.

### Donations

**Statuses:**

| Status | Meaning | Visible to the NGO? |
|---|---|---|
| `PENDING_APPROVAL` | matched by the procedure, not yet approved, **no stock reserved** | no |
| `OFFERED` | approved, **stock reserved** | yes |
| `ACCEPTED` | the NGO accepted; still reserved | yes |
| `REJECTED` | the NGO rejected; reservation released | yes |
| `PICKED_UP` | stock deducted; reservation cleared | yes |
| `CANCELLED` | cancelled by a manager; released | yes |
| `EXPIRED` | not picked up by `pickup_by`; released | yes |

| Method & path | Role | Body | Effect / response |
|---|---|---|---|
| `POST /api/donations/match` | MANAGER | — | `sp_match_donations` creates PENDING_APPROVAL offers: `{"donations_created": n}` |
| `GET /api/batches/<id>/donation-recommendations` | MANAGER | — | `{batch: {..., qty_unreserved, days_to_expiry, risk_score}, recommendations: [{donation_id, ngo_id, ngo_name, qty, weight_kg, pickup_by, offer_unit_price, ngo: {lat, lng, has_valid_coordinates, accepts_categories, capacity_kg_per_day, is_verified}, next_action}], open_donations: [...], matched, decided_by, offer_price_rule, advisory_ml: null}`; a `message` when there is no match |
| `GET /api/donations` | MANAGER; NGO: own offers only | `status`, `ngo_id`, `batch_id`, pagination | donation rows; an NGO asking for another `ngo_id` gets 403 |
| `GET /api/donations/<id>` | MANAGER; NGO: own offers only (others 404) | — | donation row plus `timeline: [{event, at, by}]` |
| `POST /api/donations/<id>/approve` | MANAGER | none | PENDING_APPROVAL → OFFERED; reserves `qty`; `approved_by` = the token user |
| `POST /api/donations/<id>/accept` | NGO (own) | none | OFFERED → ACCEPTED |
| `POST /api/donations/<id>/reject` | NGO (own) | `{"reason"?}` | OFFERED → REJECTED; reservation released |
| `POST /api/donations/<id>/pickup` | MANAGER | `{"picked_up_qty": qty}` (must equal `qty`) | ACCEPTED → PICKED_UP; stock and reservation deducted |
| `POST /api/donations/<id>/cancel` | MANAGER | none | PENDING_APPROVAL, OFFERED or ACCEPTED → CANCELLED; released |
| `GET /api/donations/<id>/escalation` | MANAGER | — | Phase 8: current discount / price / round, `eligible` + `reasons`, `levels` (50–70% in 5% steps, priced from the original price), `next_discount_percent`; 503 without the migration |
| `POST /api/donations/<id>/escalate` | MANAGER | `{"discount_percent": <next level>, "confirm": true}` | Phase 8: a REJECTED / EXPIRED, never-accepted, latest round → new linked round, OFFERED, stock reserved (`sp_escalate_donation_offer`). 400 invalid level / skipped level / not higher / no confirm; 409 active, accepted, picked up, cancelled, superseded, at 70%, or batch no longer eligible |

Phase 8 offer rounds (`db/migrations/phase8_001_donation_offer_rounds.sql`, demo databases only): donation rows
also carry `offer_original_price`, `offer_discount_percent`, `offer_round` and `superseded_by_round`; managers
additionally get `previous_donation_id` / `superseded_by_donation_id`. Offer terms are immutable (trigger, 5409).

Donation rows also carry (Phase 5.4, read only, additive) `category_name`,
`expiry_date` and `original_price` of the batch, and `days_to_pickup_deadline`
= `DATEDIFF(pickup_by, CURDATE())`. NGO users cannot read `/api/batches`, so
these are the batch facts they see for their own offers. Accepting after the
deadline is refused by `sp_accept_donation` (409 "Donation pickup deadline has
passed"); accepting changes no inventory.
| `POST /api/donations/expire` | MANAGER (also the daily event) | none | open donations past `pickup_by` → EXPIRED; released |

**Donation row fields:** `donation_id, batch_id, product_id, product_name,
ngo_id, ngo_name, qty, weight_kg, status, pickup_by, offer_unit_price,
offered_at, approved_by, approved_at, responded_at, picked_up_qty,
picked_up_at, rejection_reason, cancelled_by, cancelled_at`.

**Matching rules** (owned by `sp_match_donations`; not re-implemented in
Python):
* risk score ≥ 0.70 (operational);
* `DATEDIFF(expiry_date, CURDATE()) ≥ 2`;
* unreserved stock > 0;
* status ACTIVE or LOW_STOCK;
* `unit_weight_kg > 0`;
* no open donation on the batch;
* the NGO is verified, has capacity > 0, accepts the category, and has free kg
  on the pickup date (pickup date = the batch's expiry date);
* quantity = `LEAST(unreserved, FLOOR(free_kg / unit_weight))`;
* `offer_unit_price = 50% of original_price`.

**Donation workflow:** `match` → manager reviews `recommendations` or
`?status=PENDING_APPROVAL` → `approve` (reserve) → NGO `accept` or `reject` →
`pickup` (deduct), or `cancel` or `expire` (release).

### Staff review flags (Phase 5.3, `routes_flags.py`)

Table `batch_review_flag` (`db/migrations/phase5_3_001_batch_review_flag.sql`,
also in `db/schema.sql`). Applied to demo databases only
(`demo/apply_review_flags.py`); **not** in the live `restocker` database, where
these endpoints answer 503 with an explanation.

| Method & path | Role | Parameters / body |
|---|---|---|
| `GET /api/flags` | MANAGER, STAFF | `status` (OPEN\|RESOLVED), `batch_id`, `mine` (true = raised by the caller), `limit`/`offset`; newest first |
| `GET /api/flags/<id>` | MANAGER, STAFF | — |
| `POST /api/batches/<id>/flags` | STAFF | `reason` (NEAR_EXPIRY\|SLOW_MOVING\|HIGH_RISK\|OVERSTOCK\|OTHER), `note` (≤255, required for OTHER) → 201 |
| `POST /api/flags/<id>/resolve` | MANAGER | optional `note` (≤255); with Phase 5.5 also `outcome` (DONATION_OFFERED\|MARKED_DOWN\|NOT_ELIGIBLE\|NO_ACTION) and `donation_id` (a donation of the flagged batch) — stored in the `FLAG_RESOLVED` workflow event; 503 without the migration |

Rules: the batch must be ACTIVE or LOW_STOCK, not past `expiry_date`
(CURDATE), with unreserved stock (409 otherwise; 404 unknown batch); at most one
OPEN flag per batch (409; also enforced by the unique index on the generated
column `open_batch_id`); resolving a RESOLVED flag is 409. `flagged_by` and
`resolved_by` come from the token (supplying them is 400). A flag changes no
inventory, price or donation. Each row also reports, read only,
`price_changes_since_flag` (price_change rows at or after `flagged_at`) and the
batch's latest donation (`latest_donation_id/_status/_qty`, any time).
Phase 5.5: rows also carry `resolution_outcome` / `resolution_donation_id` (from the
workflow event; null without the migration), and STAFF callers see `resolved_by` as
the role label `Manager`, never the manager's e-mail.

### Cross-role workflow (Phase 5.5, `routes_workflow.py`)

Migration `db/migrations/phase5_5_001_workflow_events.sql`, applied with
`demo/apply_phase5_5.py` to `restocker_demo` and `restocker_test_demo_*` clones only
(target verified; idempotent; `--dry-run`). It installs the append-only table
`workflow_event`, the view `v_donation_batch_eligibility` (from `db/views.sql`), the
procedures from `db/procedures.sql` and four triggers. **Not** applied to the live
`restocker` database or to any synthetic database; there the endpoints below answer
503 and every existing endpoint behaves as before.

| Method & path | Role | Behaviour |
|---|---|---|
| `GET /api/batches/<id>/donation-eligibility` | MANAGER | each donation rule pass/fail with its value, from `v_donation_batch_eligibility` (the rule set matching uses) |
| `POST /api/batches/<id>/match` | MANAGER | `sp_match_donations_for(<id>)`: the same procedure and rules as store-wide matching; no body accepted (400); 409 with `details.failed_rules` when not eligible or no NGO has capacity; 201 with the PENDING_APPROVAL donation |
| `GET /api/workflow/events` | MANAGER, STAFF, NGO | exactly one of `batch_id`, `donation_id`, `flag_id`; oldest first. MANAGER: everything incl. actor e-mail/user id. STAFF: batch or flag timelines, actors as role labels, no NGO id, no NGO free text. NGO: own offered donations only (others 404), from the offer onwards, role labels |
| `GET /api/workflow/summary` | MANAGER | donations and flags by status, open flags with current eligibility, last 30 events |

Rules: donation eligibility is unchanged — `risk_score >= 0.70`, at least 2 days to
expiry, unreserved stock, unit weight, ACTIVE/LOW_STOCK, no open donation — now
defined once in `v_donation_batch_eligibility`; `sp_match_donations()` keeps its
signature and calls `sp_match_donations_for(NULL)`. A staff flag is only a review
request: nothing can override the threshold or change `risk_score`.
`sp_approve_donation` now re-checks `risk_score >= 0.70` under the row lock
immediately before reserving (409 "Batch risk score is below the donation threshold
(0.70)"), in addition to its existing status, expiry and stock checks.

Audit events: donation creation and every donation STATUS change are recorded by
triggers in the same transaction as the change (`DONATION_MATCHED`, `DONATION_OFFERED`,
`DONATION_ACCEPTED`, `DONATION_REJECTED`, `DONATION_PICKED_UP`, `DONATION_CANCELLED`,
`DONATION_EXPIRED`); flag events (`FLAG_RAISED`, `FLAG_RESOLVED`) in the same ORM
transaction as the flag row. Each event stores previous/new status, batch/donation/flag
ids, actor role, user id and e-mail. The actor comes from session variables that
`db_utils.call_procedure` sets on the procedure's own connection and always clears
(a connection that cannot be cleared is discarded); with no actor (the daily expiry
event) the role is `SYSTEM`. Failed transitions write no event. The table rejects
UPDATE and DELETE.

### Synthetic ML predictions (read-only, advisory)

| Method & path | Role | Parameters |
|---|---|---|
| `GET /api/forecasts/demand` | MANAGER, STAFF | `product_id`, `date_from`, `date_to` (aliases `from`, `to`), `model=hgb_poisson` (default) \| `seasonal_naive` \| `all`, `run_id` |
| `GET /api/risk/batches` | MANAGER, STAFF | `set=current` (default) \| `evaluation`, `batch_id`, `product_id`, `predicted_unsold=true\|false` |

**Forecast runs:**
* The latest COMPLETE run is used, unless `run_id` names another.
* No run: **404**, "No completed demand forecast run is available".
* Filters match nothing: 200 with `count: 0` and a `message`.

**Forecast rows:** `product_id, product_name` (from the synthetic dataset),
`forecast_date, horizon_days, predicted_demand` (latent daily demand in units),
`target, model_id, model_version, run_id, is_synthetic: true`. The response
also has `forecast_run` (run id, origin, versions, `dataset` {etl_db,
dataset_run_id, dataset_hash, etl_version}, generator, note).

**Risk version rule:**
* The run is the latest COMPLETE `risk_runs` document with
  `open_scoring_version = "hgb-unsold-risk-1.0.1"`.
* `set=current` returns only `current_open_batches` records with
  `model_version = hgb-unsold-risk-1.0.1`. The superseded 1.0.0 open-batch
  records are never served as current; their run is listed in
  `selection.superseded_runs`.
* `set=evaluation` returns only the historical `out_of_time_evaluation`
  records (model `hgb-unsold-risk-1.0.0`).

**Risk rows:** `batch_id, product_id` (synthetic), `prediction_at,
risk_probability, decision_threshold, predicted_unsold, prediction_set,
model_id, model_version, run_id, is_synthetic, provenance {trained_on,
label_cutoff, train_rows, feature_set_version}`. They are ordered by
probability, highest first. Every response has `is_synthetic: true`,
`disclaimer` and `advisory_only`.

**How the frontend distinguishes data:**
* **Synthetic vs operational:** `is_synthetic` and the `/api/forecasts` and
  `/api/risk` paths mark synthetic data; every other endpoint is operational.
* **Map locations:** `has_valid_coordinates`, or the `data` vs
  `without_coordinates` lists.
* **Available vs reserved stock:** `qty_available` vs `qty_reserved`.
* **Donation stage:** `status`, and the `timeline` events.
* **Current vs historical risk:** `prediction_set` and the `set` parameter.

## 5. Tests

These are run from the repository root. Each suite creates **new** scratch
databases, whose names must not exist yet, and never drops anything.

```bash
P=backend/.venv/Scripts/python.exe
$P -I tests/api/test_api.py               restocker_test_<new>   # Phase 3 API regression (48)
$P -I tests/api/test_phase4f.py           restocker_test_<new>   # ML, NGO and recommendation APIs (20)
$P -I tests/integration/test_workflows.py restocker_test_<new>   # cross-module workflows (12)
$P -I tests/database/test_phase2a.py      restocker_test_<new>   # donation procedures (26 checks)
$P -I tests/synthetic/test_donation_lifecycle.py restocker_test_<new>   # (8)
$P -I tests/etl/test_etl.py               restocker_test_etl_<new>      # (19)
$P -I tests/forecasting/test_forecasting.py restocker_test_fc_<new>     # (12)
$P -I tests/risk/test_risk.py             restocker_test_risk_<new>     # (11)
```

## 6. Incomplete features and environment prerequisites

* **No accounts in the live environment.** The live auth database
  `restocker_auth` does not exist yet. Run `create_manager.py` once before
  using the website.
* **Live data cannot exercise donation matching.** Only 1 of 31 products has
  `unit_weight_kg`, and only 1 of 54 NGOs is verified. The matching procedure
  requires a unit weight, so automatic matching will rarely create offers on
  the live database. Fixing this needs a data decision (seed weights and
  verification); the code is unaffected.
* **NGO address and contact** are not in the schema and cannot be served
  without an authorised migration.
* **Recommendations are not a ranking.** They are the output of
  `sp_match_donations`; there is no read-only "candidate NGOs" ranking for a
  batch.
* **Predictions cover the synthetic catalogue only.** ML predictions are
  synthetic and are not linked to operational batches (`advisory_ml` is
  null).
