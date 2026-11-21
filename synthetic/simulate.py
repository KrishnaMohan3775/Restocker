"""Day-by-day store simulation executed through the RESTOCKER database logic.

Every operation runs with the session clock set to the simulated moment
(SET TIMESTAMP), so CURDATE()/CURRENT_TIMESTAMP inside procedures and
triggers see simulated time:

  06:00  expiry maintenance  (sp_expire_donations + the daily event's batch updates)
  06:30  list-price revisions (every 120 days)
  07:00  deliveries          (new inventory_batch rows)
  07:45  risk estimate       (causal heuristic from information known today)
  08:00  markdowns           (sp_apply_markdowns -> trg_log_price_change)
  08:15  NGO responses       (sp_accept_donation / sp_reject_donation; 25% no reply today)
  08:30  pickups             (sp_complete_donation_pickup; 8% of NGOs never collect)
  08:55  batch snapshot      (synthetic_batch_daily_snapshot: point-in-time state)
  09-21  sales               (sp_place_sale: FEFO, reserved stock excluded)
  21:00  donation matching   (sp_match_donations)
  21:30  manager review      (sp_approve_donation / sp_cancel_donation; 15% deferred)
  22:00  replenishment orders (arrive after the supplier lead time)
"""

import math
from collections import defaultdict, deque
from datetime import datetime, time, timedelta

import pymysql

from demand import DemandModel, poisson

COVER_DAYS = {1: 3, 2: 2, 3: 3, 6: 20}          # perishable categories
NONPERISHABLE_COVER_DAYS = 21
CASE_SIZE = {1: 6, 2: 6, 3: 5, 6: 6}
DEFAULT_CASE = 12
SELLABLE = ("status IN ('ACTIVE', 'LOW_STOCK') AND qty_remaining > qty_reserved "
            "AND (expiry_date IS NULL OR expiry_date >= CURDATE())")
FEFO_ORDER = "CASE WHEN expiry_date IS NULL THEN 1 ELSE 0 END, expiry_date, received_date, batch_id"
REJECT_REASONS = ("No storage space today", "Volunteer pickup unavailable", "Category not needed this week")
MANAGER = "synthetic-manager"
# Donation behaviour (v1.1). Each probability applies per eligible day.
REVIEW_PROB = 0.85      # manager reviews a pending match this evening
RESPOND_PROB = 0.75     # NGO replies to an offer this morning (else it may lapse)
PICKUP_PROB = 0.70      # accepted donation collected this morning
NO_SHOW_PROB = 0.08     # accepted donation is never collected (fixed per donation)


class Simulator:
    def __init__(self, db, cfg, products, log=print):
        self.db, self.cfg, self.log = db, cfg, log
        self.products = {p["product_id"]: p for p in products}
        self.model = DemandModel(products, cfg)
        self.rng_orders = cfg.rng("orders")
        self.rng_sales = cfg.rng("sales")
        self.rng_demand = cfg.rng("demand-draws")
        self.rng_donations = cfg.rng("donations")
        self.rng_prices = cfg.rng("list-prices")
        self.rng_expiry = cfg.rng("expiry")
        self.history = {pid: deque(maxlen=14) for pid in self.products}   # fulfilled sales
        self.arrivals = defaultdict(list)                                   # day index -> [(pid, qty)]
        self.on_order = defaultdict(int)
        self.list_price = {pid: float(p["base_price"]) for pid, p in self.products.items()}
        self.stats = defaultdict(int)

    # ---------------------------------------------------------------- helpers
    def at(self, day, hour, minute=0, second=0):
        self.db.clock(datetime.combine(day, time(hour, minute, second)))

    def rate(self, pid):
        """Store's demand estimate: recent fulfilled sales, planning prior until 7 days exist."""
        hist = self.history[pid]
        if len(hist) >= 7:
            return sum(hist) / len(hist)
        prior = self.model.planning_rate(pid)
        return (sum(hist) + prior * (7 - len(hist))) / 7 if hist else prior

    def risk_rate(self, pid):
        """Responsive sales speed for the risk estimate (past sales only)."""
        hist = list(self.history[pid])
        if len(hist) < 7:
            return self.rate(pid)
        return 0.5 * sum(hist[-3:]) / 3 + 0.5 * sum(hist[-7:]) / 7

    def try_call(self, proc, *args):
        try:
            return True, self.db.call(proc, *args)
        except pymysql.err.MySQLError as error:
            if error.args and error.args[0] in (5400, 5404, 5409, 1644):
                return False, error.args
            raise

    # ---------------------------------------------------------------- daily steps
    def expiry_maintenance(self, day):
        self.at(day, 6)
        self.db.call("sp_expire_donations")
        self.db.q("""UPDATE inventory_batch SET status = 'EXPIRED'
                     WHERE expiry_date < CURDATE() AND qty_remaining > 0
                       AND status IN ('ACTIVE', 'LOW_STOCK')""")
        self.db.q("""UPDATE inventory_batch SET status = 'DEPLETED'
                     WHERE qty_remaining = 0 AND status IN ('ACTIVE', 'LOW_STOCK')""")

    def list_price_revisions(self, day, index):
        if index == 0 or index % 120:
            return
        self.at(day, 6, 30)
        for pid in sorted(self.products):
            factor = 1 + self.rng_prices.uniform(-0.05, 0.08)
            price = round(self.list_price[pid] * factor, 2)
            self.list_price[pid] = price
            self.db.q("UPDATE product SET base_price = %s WHERE product_id = %s", (price, pid))
            self.db.q("INSERT INTO synthetic_base_price_history VALUES (%s, %s, %s)", (pid, day, price))

    def receive(self, day, index, pid, qty):
        p = self.products[pid]
        expiry = None
        if p["is_perishable"]:
            shelf = p["shelf_life_days"] - (1 if self.rng_expiry.random() < 0.25 else 0)
            expiry = day + timedelta(days=max(2, shelf))
        price = self.list_price[pid]
        self.db.q("""INSERT INTO inventory_batch (product_id, qty_received, qty_remaining, received_date,
                         expiry_date, current_price, original_price, risk_score, status, qty_reserved)
                     VALUES (%s, %s, %s, %s, %s, %s, %s, 0, 'ACTIVE', 0)""",
                  (pid, qty, qty, day, expiry, price, price))
        self.stats["batches"] += 1

    def deliveries(self, day, index):
        self.at(day, 7)
        if index == 0:
            for pid, p in sorted(self.products.items()):
                cover = COVER_DAYS.get(p["category_id"], NONPERISHABLE_COVER_DAYS)
                self.receive(day, index, pid, self.round_case(pid, self.rate(pid) * (cover + p["lead_time_days"])))
        for pid, ordered, delivered in self.arrivals.pop(index, []):
            self.on_order[pid] -= ordered
            self.receive(day, index, pid, delivered)

    def update_risk(self, day):
        """Causal heuristic: share of a batch that recent sales speed will not clear
        before expiry, given the stock ahead of it in FEFO order. Uses only data
        known this morning. Feeds the markdown/donation procedures; it is NOT a label.

        Runs at 07:45 for SELLABLE batches only: a fully reserved batch keeps its
        previous score, and stock released later this morning (08:15 NGO
        rejections) is not reflected until tomorrow's update. The 08:55 snapshot
        copies this 07:45 value."""
        self.at(day, 7, 45)
        rows = self.db.q(f"""SELECT batch_id, product_id, expiry_date, qty_remaining - qty_reserved
                             FROM inventory_batch
                             WHERE {SELLABLE} AND expiry_date IS NOT NULL
                             ORDER BY product_id, {FEFO_ORDER}""")
        cumulative, updates = defaultdict(int), []
        for batch_id, pid, expiry, avail in rows:
            if pid not in self.products:
                continue
            cumulative[pid] += avail
            selling_days = (expiry - day).days + 1
            projected_unsold = cumulative[pid] - self.risk_rate(pid) * selling_days
            risk = min(1.0, max(0.0, projected_unsold / avail))
            updates.append((round(risk, 4), batch_id))
        self.db.many("UPDATE inventory_batch SET risk_score = %s WHERE batch_id = %s", updates)

    def markdowns(self, day):
        self.at(day, 8)
        self.db.call("sp_apply_markdowns")

    def ngo_responses(self, day):
        rows = self.db.q("SELECT donation_id FROM donation WHERE status = 'OFFERED' "
                         "AND offered_at < %s ORDER BY donation_id", (datetime.combine(day, time(8)),))
        for k, (donation_id,) in enumerate(rows):
            self.at(day, 8, 15, k % 60)
            if self.rng_donations.random() >= RESPOND_PROB:
                continue        # no reply today; the offer may lapse at pickup_by (-> EXPIRED)
            if self.rng_donations.random() < 0.85:
                self.try_call("sp_accept_donation", donation_id)
            else:
                reason = REJECT_REASONS[self.rng_donations.randrange(len(REJECT_REASONS))]
                self.try_call("sp_reject_donation", donation_id, reason)

    def pickups(self, day):
        rows = self.db.q("SELECT donation_id, qty FROM donation WHERE status = 'ACCEPTED' "
                         "AND responded_at < %s ORDER BY donation_id", (datetime.combine(day, time(8, 30)),))
        for k, (donation_id, qty) in enumerate(rows):
            self.at(day, 8, 30, k % 60)
            if self.no_show(donation_id):
                continue        # NGO never collects; reservation released at expiry (-> EXPIRED)
            if self.rng_donations.random() < PICKUP_PROB:
                self.try_call("sp_complete_donation_pickup", donation_id, qty)

    def no_show(self, donation_id):
        """Fixed per donation (deterministic), independent of call order."""
        return self.cfg.rng(f"no-show:{donation_id}").random() < NO_SHOW_PROB

    def snapshot(self, day):
        """Point-in-time state of every batch with stock (08:55, before sales).
        risk_score is copied as last computed (07:45 today, or earlier for a
        batch that was not sellable at 07:45); it is not recomputed here."""
        self.at(day, 8, 55)
        self.db.q("""
            INSERT INTO synthetic_batch_daily_snapshot
            SELECT CURDATE(), b.batch_id, b.product_id, NOW(), b.received_date, b.expiry_date,
                   DATEDIFF(CURDATE(), b.received_date),
                   CASE WHEN b.expiry_date IS NULL THEN NULL ELSE DATEDIFF(b.expiry_date, CURDATE()) END,
                   b.qty_received, b.qty_received - b.qty_remaining - COALESCE(d.q, 0), COALESCE(d.q, 0),
                   b.qty_remaining, b.qty_reserved, b.qty_remaining - b.qty_reserved,
                   b.original_price, b.current_price, b.risk_score, b.status
            FROM inventory_batch b
            LEFT JOIN (SELECT batch_id, SUM(picked_up_qty) AS q FROM donation
                       WHERE status = 'PICKED_UP' GROUP BY batch_id) d ON d.batch_id = b.batch_id
            WHERE b.status IN ('ACTIVE', 'LOW_STOCK') AND b.qty_remaining > 0""")

    def sales(self, day, index):
        self.at(day, 8, 59)
        available = dict(self.db.q(f"""SELECT product_id, CAST(SUM(qty_remaining - qty_reserved) AS SIGNED)
                                        FROM inventory_batch WHERE {SELLABLE} GROUP BY product_id"""))
        first_price = {r[0]: (r[1], r[2]) for r in self.db.q(f"""
            SELECT product_id, current_price, original_price FROM (
                SELECT product_id, current_price, original_price,
                       ROW_NUMBER() OVER (PARTITION BY product_id ORDER BY {FEFO_ORDER}) AS rn
                FROM inventory_batch WHERE {SELLABLE}) x
            WHERE rn = 1""")}
        demand_rows = []
        for pid in sorted(self.products):
            avail = int(available.get(pid, 0))
            price, list_price = first_price.get(pid, (None, None))
            lam = self.model.expected(pid, index, day, price, list_price)
            latent = poisson(lam, self.rng_demand)
            fulfilled = min(latent, avail)
            parts = self.split(fulfilled)
            minutes = sorted(self.rng_sales.randint(0, 12 * 60 - 1) for _ in parts)
            for qty, minute in zip(parts, minutes):
                self.at(day, 9 + minute // 60, minute % 60, self.rng_sales.randint(0, 59))
                channel = "ONLINE" if self.rng_sales.random() < 0.22 else "IN_STORE"
                self.db.call("sp_place_sale", pid, qty, channel)
                self.stats["sale_calls"] += 1
            self.history[pid].append(fulfilled)
            demand_rows.append((pid, day, latent, fulfilled, latent - fulfilled, avail,
                                1 if latent > fulfilled else 0, price, list_price, len(parts)))
        self.db.many("INSERT INTO synthetic_daily_demand VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                     demand_rows)

    def split(self, units):
        if units <= 0:
            return []
        n = min(units, 1 + min(5, units // 6 + (1 if self.rng_sales.random() < 0.5 else 0)))
        cuts = sorted(self.rng_sales.sample(range(1, units), n - 1)) if n > 1 else []
        bounds = [0] + cuts + [units]
        return [bounds[i + 1] - bounds[i] for i in range(n)]

    def donations_evening(self, day):
        self.at(day, 21)
        self.db.call("sp_match_donations")
        rows = self.db.q("SELECT donation_id FROM donation WHERE status = 'PENDING_APPROVAL' ORDER BY donation_id")
        for k, (donation_id,) in enumerate(rows):
            self.at(day, 21, 30, k % 60)
            if self.rng_donations.random() >= REVIEW_PROB:
                continue        # not reviewed today; may be approved later, cancelled, or expire
            approved = False
            if self.rng_donations.random() < 0.9:
                approved, _ = self.try_call("sp_approve_donation", donation_id, MANAGER)
            if not approved:
                self.try_call("sp_cancel_donation", donation_id, MANAGER)

    def round_case(self, pid, units):
        case = CASE_SIZE.get(self.products[pid]["category_id"], DEFAULT_CASE)
        return max(case, int(math.ceil(units / case)) * case)

    def replenish(self, day, index):
        self.at(day, 22)
        stock = dict(self.db.q("""SELECT product_id, CAST(SUM(qty_remaining - qty_reserved) AS SIGNED)
                                  FROM inventory_batch
                                  WHERE status IN ('ACTIVE', 'LOW_STOCK') AND qty_remaining > qty_reserved
                                    AND (expiry_date IS NULL OR expiry_date > CURDATE())
                                  GROUP BY product_id"""))
        for pid, p in sorted(self.products.items()):
            lead = p["lead_time_days"]
            cover = COVER_DAYS.get(p["category_id"], NONPERISHABLE_COVER_DAYS)
            safety = 0.5 if p["is_perishable"] and p["shelf_life_days"] < 30 else 2
            rate = self.rate(pid)
            position = int(stock.get(pid, 0)) + self.on_order[pid]
            if position >= rate * (lead + 1):
                continue
            target = rate * (lead + cover + safety)
            qty = (target - position) * self.rng_orders.lognormvariate(0, 0.18)
            if self.rng_orders.random() < 0.05:
                qty *= self.rng_orders.uniform(1.8, 3.0)      # bulk deal / minimum-order over-buy
            qty = self.round_case(pid, qty)
            # Supplier reliability: late deliveries and short shipments.
            arrival, delivered = index + lead, qty
            r = self.rng_orders.random()
            if r < 0.04:
                arrival += self.rng_orders.randint(1, 3)
            elif r < 0.08:
                delivered = max(1, int(qty * self.rng_orders.uniform(0.5, 0.8)))
            self.arrivals[arrival].append((pid, qty, delivered))
            self.on_order[pid] += qty

    # ---------------------------------------------------------------- run
    def run(self):
        start = self.cfg.start_date
        for pid, p in sorted(self.products.items()):
            self.db.q("INSERT INTO synthetic_base_price_history VALUES (%s, %s, %s)",
                      (pid, start, p["base_price"]))
        for index in range(self.cfg.days):
            day = start + timedelta(days=index)
            if index % 30 == 0:
                self.db.assert_bound()
                self.log(f"  simulating {day} (day {index + 1}/{self.cfg.days})")
            self.expiry_maintenance(day)
            self.list_price_revisions(day, index)
            self.deliveries(day, index)
            self.update_risk(day)
            self.markdowns(day)
            self.ngo_responses(day)
            self.pickups(day)
            self.snapshot(day)
            self.sales(day, index)
            self.donations_evening(day)
            self.replenish(day, index)
        self.db.clock_reset()
        return dict(self.stats)
