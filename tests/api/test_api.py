"""Phase 3 backend API tests (Flask test client + NEW scratch database).

Usage (repository root, backend virtualenv):

    backend/.venv/Scripts/python.exe -I tests/api/test_api.py restocker_test_3x [-k pattern]

* Creates the named scratch database (must start with `restocker_test`
  and must not exist; it is never dropped) using the Phase 2 harness,
  builds it from the working SQL files, then points the Flask app at it
  by setting MYSQL_URL before the app is imported.
* Aborts if the app's engine is not bound to the scratch database.
* Uses only the standard library (unittest).
"""
import os
import re
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(REPO / "tests" / "database"))

import test_phase2a as harness  # noqa: E402  (safety-checked ScratchDB)

SCRATCH = None   # harness.ScratchDB, set in main
client = None    # Flask test client


def today(offset=0):
    return (date.today() + timedelta(days=offset)).isoformat()


def setup_database(name):
    global SCRATCH
    SCRATCH = harness.ScratchDB(name)        # refuses existing DBs, never drops
    for rel in harness.BUILD_ORDER:
        SCRATCH.run_file(rel)
    q = SCRATCH.q
    q("ALTER EVENT ev_daily_expiry_check DISABLE")
    # Fixtures: 900 = 1 kg units (matchable), 901/902 = no weight.
    for pid, w in [(900, "1.000"), (901, None), (902, None)]:
        q("INSERT INTO product (product_id, name, base_price, unit_cost, reorder_level, category_id, "
          "supplier_id, unit_weight_kg) VALUES (%s, %s, 10.00, 6.00, 0, 1, 1, %s)", pid, f"TEST product {pid}", w)
    q("INSERT INTO ngo (ngo_id, name, capacity_kg_per_day, is_verified, accepts_categories) VALUES "
      "(800, 'TEST NGO A', 10, 1, NULL), (801, 'TEST NGO B', 5, 1, JSON_ARRAY('Dairy')), "
      "(802, 'TEST NGO unverified', 50, 0, NULL)")


def build_app(name):
    global client
    url = os.environ.get("MYSQL_URL")
    if not url:
        from dotenv import dotenv_values
        url = dotenv_values(REPO / "backend" / ".env").get("MYSQL_URL")
    from sqlalchemy.engine.url import make_url
    scratch_url = make_url(url).set(database=name).render_as_string(hide_password=False)
    os.environ["MYSQL_URL"] = scratch_url
    import config                              # may already be imported by the harness
    config.Config.SQLALCHEMY_DATABASE_URI = scratch_url

    # Scratch MongoDB auth database: <mysql scratch name>_auth, must be new.
    global AUTH_DB_NAME
    AUTH_DB_NAME = f"{name}_auth"
    from pymongo import MongoClient
    probe = MongoClient(config.Config.MONGO_URI, serverSelectionTimeoutMS=5000)
    try:
        if AUTH_DB_NAME in probe.list_database_names():
            raise harness.SafetyStop(f"MongoDB database {AUTH_DB_NAME} already exists; not reusing it")
    finally:
        probe.close()
    config.Config.MONGO_AUTH_DB_NAME = AUTH_DB_NAME

    import app as app_module   # create_app() runs with the scratch URL / auth DB
    flask_app = app_module.app
    from extensions import db
    with flask_app.app_context():
        bound = db.engine.url.database
        current = db.session.execute(db.text("SELECT DATABASE()")).scalar()
    if bound != name or current != name:
        raise harness.SafetyStop(f"app bound to {bound!r}/{current!r}, expected {name!r}")
    if flask_app.config["MONGO_AUTH_DB_NAME"] != AUTH_DB_NAME or not AUTH_DB_NAME.startswith("restocker_test"):
        raise harness.SafetyStop("app not bound to the scratch auth database")
    flask_app.testing = True
    global FLASK_APP
    FLASK_APP = flask_app
    setup_accounts(flask_app)
    client = AuthClient(flask_app.test_client(), TOKENS["manager"])


# ----------------------------------------------------------------- auth fixtures
AUTH_DB_NAME = None
FLASK_APP = None
TOKENS = {}
PASSWORD = "Correct-Horse-9"
EMAILS = {"manager": "manager@test.local", "staff": "staff@test.local",
          "ngo800": "ngo800@test.local", "ngo801": "ngo801@test.local"}


def auth_mongo():
    import extensions
    return extensions.mongo_client[AUTH_DB_NAME]


def setup_accounts(flask_app):
    """Manager via the bootstrap code path; others like a manager would."""
    import auth
    database = auth_mongo()
    auth.ensure_indexes(database)
    auth.create_user(database, EMAILS["manager"], PASSWORD, auth.MANAGER, name="Test Manager",
                     created_by="bootstrap:test")
    auth.create_user(database, EMAILS["staff"], PASSWORD, auth.STAFF, name="Test Staff")
    auth.create_user(database, EMAILS["ngo800"], PASSWORD, auth.NGO, ngo_id=800)
    auth.create_user(database, EMAILS["ngo801"], PASSWORD, auth.NGO, ngo_id=801)
    raw = flask_app.test_client()
    for key, email in EMAILS.items():
        resp = raw.post("/api/auth/login", json={"email": email, "password": PASSWORD})
        assert resp.status_code == 200, resp.get_data(as_text=True)
        TOKENS[key] = resp.get_json()["data"]["access_token"]


class AuthClient:
    """Test client that sends a bearer token (manager by default).

    token=None sends no Authorization header; headers= overrides it.
    """
    _default = object()

    def __init__(self, raw, token):
        self.raw, self.token = raw, token

    def _call(self, method, path, token=_default, headers=None, **kw):
        token = self.token if token is AuthClient._default else token
        hdrs = {} if token is None else {"Authorization": f"Bearer {token}"}
        hdrs.update(headers or {})
        return getattr(self.raw, method)(path, headers=hdrs, **kw)

    def get(self, path, **kw):
        return self._call("get", path, **kw)

    def post(self, path, **kw):
        return self._call("post", path, **kw)

    def patch(self, path, **kw):
        return self._call("patch", path, **kw)


# ----------------------------------------------------------------- helpers
def sql(query, *args):
    return SCRATCH.q(query, *args)


def make_batch(batch_id, product_id, qty, expiry=3, received=-5, risk=0.80, price=10.00):
    sql("""INSERT INTO inventory_batch (batch_id, product_id, qty_received, qty_remaining,
               received_date, expiry_date, current_price, original_price, risk_score, status)
           VALUES (%s, %s, %s, %s, DATE_ADD(CURDATE(), INTERVAL %s DAY),
                   DATE_ADD(CURDATE(), INTERVAL %s DAY), %s, %s, %s, 'ACTIVE')""",
        batch_id, product_id, qty, qty, received, expiry, price, price, risk)


def make_pending(donation_id, batch_id, qty, ngo_id=800, pickup=3):
    sql("""INSERT INTO donation (donation_id, batch_id, ngo_id, qty, status, pickup_by)
           VALUES (%s, %s, %s, %s, 'PENDING_APPROVAL', DATE_ADD(CURDATE(), INTERVAL %s DAY))""",
        donation_id, batch_id, ngo_id, qty, pickup)


def batch_state(batch_id):
    return sql("SELECT qty_remaining, qty_reserved, status FROM inventory_batch WHERE batch_id=%s", batch_id)[0]


class ApiTestCase(unittest.TestCase):
    def assertError(self, resp, status, message_part=None):
        self.assertEqual(resp.status_code, status, resp.get_data(as_text=True))
        body = resp.get_json()
        self.assertIn("error", body)
        self.assertEqual(body["error"]["status"], status)
        if message_part:
            self.assertIn(message_part.lower(), body["error"]["message"].lower())
        return body


# ================================================================ A
class TestA_Inventory(ApiTestCase):
    LEGACY_BATCH_KEYS = ["batch_id", "product_id", "product_name", "qty_received", "qty_remaining",
                         "received_date", "expiry_date", "current_price", "risk_score", "status"]

    def test_health_mysql_ok(self):
        resp = client.get("/api/health")
        self.assertEqual(resp.get_json()["data"]["mysql"], "ok")

    def test_master_data(self):
        self.assertEqual(client.get("/api/categories").get_json()["count"], 10)
        self.assertEqual(client.get("/api/suppliers").get_json()["count"], 15)

    def test_products_list_detail_and_404(self):
        body = client.get("/api/products").get_json()
        self.assertEqual(body["count"], 33)
        self.assertNotIn("pagination", body)
        one = client.get("/api/products/1").get_json()["data"]
        for key in ["product_id", "name", "base_price", "unit_cost", "reorder_level", "category_id",
                    "category_name", "supplier_id", "supplier_name", "unit_weight_kg"]:
            self.assertIn(key, one)
        self.assertError(client.get("/api/products/999999"), 404, "not found")

    def test_products_filter_and_pagination(self):
        rows = client.get("/api/products?category_id=1").get_json()["data"]
        self.assertTrue(rows and all(r["category_id"] == 1 for r in rows))
        body = client.get("/api/products?limit=5&offset=2").get_json()
        self.assertEqual(body["count"], 5)
        self.assertEqual(body["pagination"], {"limit": 5, "offset": 2, "total": 33})
        self.assertEqual(body["data"][0]["product_id"], 3)
        self.assertError(client.get("/api/products?limit=0"), 400, "limit")
        self.assertError(client.get("/api/products?limit=abc"), 400, "integer")
        self.assertError(client.get("/api/products?offset=5"), 400, "offset requires limit")

    def test_batches_list_keys_filters_and_404(self):
        body = client.get("/api/batches").get_json()
        self.assertGreaterEqual(body["count"], 90)
        row = body["data"][0]
        for key in self.LEGACY_BATCH_KEYS + ["original_price", "qty_reserved", "qty_available"]:
            self.assertIn(key, row)
        rows = client.get("/api/batches?product_id=1").get_json()["data"]
        self.assertTrue(rows and all(r["product_id"] == 1 for r in rows))
        rows = client.get("/api/batches?status=active").get_json()["data"]
        self.assertTrue(rows and all(r["status"] == "ACTIVE" for r in rows))
        self.assertError(client.get("/api/batches?status=FOO"), 400, "status")
        self.assertEqual(client.get("/api/batches/1011").get_json()["data"]["batch_id"], 1011)
        self.assertError(client.get("/api/batches/999999"), 404, "not found")

    def test_create_batch_defaults(self):
        resp = client.post("/api/batches", json={"product_id": 1, "qty_received": 25})
        self.assertEqual(resp.status_code, 201, resp.get_data(as_text=True))
        b = resp.get_json()["data"]
        self.assertEqual((b["qty_received"], b["qty_remaining"], b["qty_reserved"], b["status"]), (25, 25, 0, "ACTIVE"))
        self.assertEqual(b["original_price"], b["current_price"])
        self.assertEqual(b["current_price"], 30.0)                 # Milk base price
        self.assertEqual(b["received_date"], today())
        self.assertEqual(b["expiry_date"], today(7))               # Dairy shelf life 7 days
        self.assertEqual(client.get(f"/api/batches/{b['batch_id']}").status_code, 200)

    def test_create_batch_explicit_and_non_perishable(self):
        resp = client.post("/api/batches", json={"product_id": 2, "qty_received": 10, "received_date": today(-1),
                                                 "expiry_date": today(5), "current_price": 33.5, "risk_score": 0.4})
        self.assertEqual(resp.status_code, 201, resp.get_data(as_text=True))
        b = resp.get_json()["data"]
        self.assertEqual((b["current_price"], b["original_price"], b["risk_score"]), (33.5, 33.5, 0.4))
        pid = sql("SELECT product_id FROM product WHERE category_id = 4 ORDER BY product_id LIMIT 1")[0][0]
        b = client.post("/api/batches", json={"product_id": pid, "qty_received": 5}).get_json()["data"]
        self.assertIsNone(b["expiry_date"])

    def test_create_batch_validation(self):
        cases = [
            ({}, "product_id is required"),
            ({"product_id": 1}, "qty_received is required"),
            ({"product_id": 999999, "qty_received": 5}, "does not exist"),
            ({"product_id": 1, "qty_received": 0}, "qty_received"),
            ({"product_id": 1, "qty_received": "abc"}, "integer"),
            ({"product_id": 1, "qty_received": True}, "integer"),
            ({"product_id": 1, "qty_received": 2.5}, "integer"),
            ({"product_id": 1, "qty_received": 5, "expiry_date": "2026-13-01"}, "date"),
            ({"product_id": 1, "qty_received": 5, "received_date": today(-2), "expiry_date": today(-3)}, "before received_date"),
            ({"product_id": 1, "qty_received": 5, "received_date": today(-9), "expiry_date": today(-1)}, "in the past"),
            ({"product_id": 1, "qty_received": 5, "received_date": today(1)}, "future"),
            ({"product_id": 1, "qty_received": 5, "risk_score": 1.5}, "risk_score"),
            ({"product_id": 1, "qty_received": 5, "current_price": -1}, "current_price"),
        ]
        before = sql("SELECT COUNT(*) FROM inventory_batch")[0][0]
        for body, msg in cases:
            with self.subTest(body=body):
                self.assertError(client.post("/api/batches", json=body), 400, msg)
        self.assertError(client.post("/api/batches", data="not json", content_type="text/plain"), 400, "JSON")
        self.assertEqual(sql("SELECT COUNT(*) FROM inventory_batch")[0][0], before)

    def test_reports_core(self):
        rows = client.get("/api/reports/expiring-soon").get_json()["data"]
        self.assertTrue(all(0 <= r["days_to_expiry"] <= 7 for r in rows))
        rows = client.get("/api/reports/expiring-soon?days=2").get_json()["data"]
        self.assertTrue(rows and all(r["days_to_expiry"] <= 2 for r in rows))
        self.assertError(client.get("/api/reports/expiring-soon?days=9"), 400, "days")
        self.assertEqual(client.get("/api/reports/low-stock").status_code, 200)
        waste = client.get("/api/reports/waste").get_json()
        self.assertIn("estimated_waste_cost", waste["data"][0])
        self.assertAlmostEqual(waste["summary"]["total_estimated_waste_cost"],
                               sum(r["estimated_waste_cost"] for r in waste["data"]), places=2)
        impact = client.get("/api/reports/impact").get_json()["data"]
        self.assertEqual(impact["total_expired_units"], waste["summary"]["total_wasted_quantity"])

    def test_database_error_is_generic(self):
        import pymysql
        from sqlalchemy.exc import OperationalError
        from extensions import db
        err = OperationalError("SELECT secret_column FROM secret_table", {},
                               pymysql.err.OperationalError(1146, "Table 'secret_table' doesn't exist"))
        with mock.patch.object(db.session, "execute", side_effect=err):
            resp = client.get("/api/categories")
        body = self.assertError(resp, 500, "Database error")
        self.assertNotIn("secret", resp.get_data(as_text=True))
        self.assertEqual(set(body["error"]), {"status", "message"})

    def test_unknown_route_json_404(self):
        self.assertError(client.get("/api/does-not-exist"), 404)


def make_product(product_id, weight=None, category_id=1):
    sql("INSERT INTO product (product_id, name, base_price, unit_cost, reorder_level, category_id, "
        "supplier_id, unit_weight_kg) VALUES (%s, %s, 10.00, 6.00, 0, %s, 1, %s)",
        product_id, f"TEST product {product_id}", category_id, weight)


def approve_via_db(donation_id):
    sql("CALL sp_approve_donation(%s, 'mgr')", donation_id)


# ================================================================ B
class TestB_Sales(ApiTestCase):
    def test_fefo_allocation_and_detail(self):
        make_product(910)
        make_batch(59102, 910, 10, expiry=6)
        make_batch(59101, 910, 10, expiry=3)          # earliest expiry
        resp = client.post("/api/sales", json={"product_id": 910, "quantity": 12, "channel": "online"})
        self.assertEqual(resp.status_code, 201, resp.get_data(as_text=True))
        sale = resp.get_json()["data"]
        self.assertIsInstance(sale["sale_id"], str)
        self.assertEqual((sale["product_id"], sale["channel"], sale["total_quantity"], sale["line_count"]),
                         (910, "ONLINE", 12, 2))
        self.assertEqual([(l["batch_id"], l["qty"]) for l in sale["lines"]], [(59101, 10), (59102, 2)])
        self.assertEqual(sale["total_amount"], 120.0)
        self.assertEqual(batch_state(59101), (0, 0, "DEPLETED"))
        self.assertEqual(batch_state(59102), (8, 0, "ACTIVE"))
        detail = client.get(f"/api/sales/{sale['sale_id']}").get_json()["data"]
        self.assertEqual(detail, sale)
        listed = client.get("/api/sales?product_id=910").get_json()["data"]
        self.assertEqual([s["sale_id"] for s in listed], [sale["sale_id"]])

    def test_reserved_stock_never_sold(self):
        make_product(911)
        make_batch(59111, 911, 10, expiry=3)
        make_batch(59112, 911, 4, expiry=6)
        make_pending(79111, 59111, 10)
        approve_via_db(79111)                          # 59111 fully reserved
        resp = client.post("/api/sales", json={"product_id": 911, "quantity": 3, "channel": "IN_STORE"})
        self.assertEqual(resp.status_code, 201)
        self.assertEqual([l["batch_id"] for l in resp.get_json()["data"]["lines"]], [59112])
        lines_before = sql("SELECT COUNT(*) FROM sale")[0][0]
        resp = client.post("/api/sales", json={"product_id": 911, "quantity": 2, "channel": "IN_STORE"})
        self.assertError(resp, 409, "Insufficient available stock")
        self.assertEqual(sql("SELECT COUNT(*) FROM sale")[0][0], lines_before)      # rolled back, no partial lines
        self.assertEqual(batch_state(59111), (10, 10, "ACTIVE"))
        self.assertEqual(batch_state(59112), (1, 0, "ACTIVE"))

    def test_markdown_discount_recorded(self):
        make_product(912)
        make_batch(59121, 912, 5)
        sql("UPDATE inventory_batch SET current_price = 5.00 WHERE batch_id = 59121")
        sale = client.post("/api/sales", json={"product_id": 912, "quantity": 2, "channel": "IN_STORE"}).get_json()["data"]
        self.assertEqual((sale["lines"][0]["unit_price"], sale["lines"][0]["discount"]), (5.0, 50.0))

    def test_validation_and_missing(self):
        before = sql("SELECT COUNT(*) FROM sale")[0][0]
        for body, status, msg in [
            ({}, 400, "product_id is required"),
            ({"product_id": 1, "channel": "ONLINE"}, 400, "quantity is required"),
            ({"product_id": 1, "quantity": 0, "channel": "ONLINE"}, 400, "quantity"),
            ({"product_id": 1, "quantity": "2", "channel": "ONLINE"}, None, None),   # numeric string accepted
            ({"product_id": 1, "quantity": "x", "channel": "ONLINE"}, 400, "integer"),
            ({"product_id": 1, "quantity": 1}, 400, "channel is required"),
            ({"product_id": 1, "quantity": 1, "channel": "PHONE"}, 400, "channel"),
            ({"product_id": 999999, "quantity": 1, "channel": "ONLINE"}, 404, "not found"),
        ]:
            with self.subTest(body=body):
                resp = client.post("/api/sales", json=body)
                if status is None:
                    self.assertEqual(resp.status_code, 201)
                    before += len(resp.get_json()["data"]["lines"])
                else:
                    self.assertError(resp, status, msg)
        self.assertEqual(sql("SELECT COUNT(*) FROM sale")[0][0], before)

    def test_get_sale_errors_and_filters(self):
        self.assertError(client.get("/api/sales/abc"), 400, "sale_id")
        self.assertError(client.get("/api/sales/123"), 404, "not found")
        self.assertError(client.get("/api/sales?channel=FAX"), 400, "channel")
        self.assertError(client.get(f"/api/sales?date_from={today(1)}&date_to={today()}"), 400, "date_from")
        rows = client.get(f"/api/sales?channel=online&date_from={today()}&date_to={today()}").get_json()["data"]
        self.assertTrue(all(r["channel"] == "ONLINE" for r in rows))
        body = client.get("/api/sales?limit=1").get_json()
        self.assertEqual(body["count"], min(1, body["pagination"]["total"]))


# ================================================================ C
class TestC_Markdowns(ApiTestCase):
    @classmethod
    def setUpClass(cls):
        make_product(920)
        make_batch(59201, 920, 10, expiry=1, risk=0.80)    # tier 1 -> 50%
        make_batch(59202, 920, 10, expiry=2, risk=0.55)    # tier 2 -> 65%
        make_batch(59203, 920, 10, expiry=3, risk=0.45)    # tier 3 -> 80%
        make_batch(59204, 920, 10, expiry=3, risk=0.80)    # reserved -> skipped
        make_pending(79204, 59204, 4)
        approve_via_db(79204)
        sql("UPDATE inventory_batch SET expiry_date = DATE_ADD(CURDATE(), INTERVAL 1 DAY) WHERE batch_id = 59204")
        make_batch(59205, 920, 10, expiry=1, risk=0.80)    # pending donation -> skipped
        make_pending(79205, 59205, 2)
        make_batch(59206, 920, 10, expiry=30, risk=0.90)   # not close to expiry -> unchanged
        cls.first = client.post("/api/markdowns/run")
        cls.second = client.post("/api/markdowns/run")

    def price(self, batch_id):
        return sql("SELECT current_price, original_price FROM inventory_batch WHERE batch_id=%s", batch_id)[0]

    def test_run_applies_tiers_from_original_price(self):
        self.assertEqual(self.first.status_code, 200, self.first.get_data(as_text=True))
        self.assertGreaterEqual(self.first.get_json()["data"]["batches_marked_down"], 3)
        self.assertEqual(tuple(map(float, self.price(59201))), (5.0, 10.0))
        self.assertEqual(tuple(map(float, self.price(59202))), (6.5, 10.0))
        self.assertEqual(tuple(map(float, self.price(59203))), (8.0, 10.0))
        self.assertEqual(float(self.price(59206)[0]), 10.0)

    def test_reserved_and_pending_batches_skipped(self):
        self.assertEqual(float(self.price(59204)[0]), 10.0)
        self.assertEqual(float(self.price(59205)[0]), 10.0)

    def test_second_run_does_not_compound(self):
        self.assertEqual(self.second.get_json()["data"]["batches_marked_down"], 0)
        self.assertEqual(float(self.price(59201)[0]), 5.0)
        self.assertEqual(len(client.get("/api/batches/59201/price-history").get_json()["data"]), 1)

    def test_prices_endpoint(self):
        rows = {r["batch_id"]: r for r in client.get("/api/prices?product_id=920").get_json()["data"]}
        self.assertEqual((rows[59201]["current_price"], rows[59201]["original_price"], rows[59201]["discount_percent"]),
                         (5.0, 10.0, 50.0))
        discounted = {r["batch_id"] for r in client.get("/api/prices?product_id=920&discounted=true").get_json()["data"]}
        self.assertEqual(discounted, {59201, 59202, 59203})
        self.assertError(client.get("/api/prices?discounted=maybe"), 400, "true or false")

    def test_price_history(self):
        hist = client.get("/api/batches/59201/price-history").get_json()["data"]
        self.assertEqual((hist[0]["old_price"], hist[0]["new_price"], hist[0]["discount_percent"]), (10.0, 5.0, 50.0))
        rows = client.get("/api/price-changes?product_id=920").get_json()["data"]
        self.assertEqual({r["batch_id"] for r in rows}, {59201, 59202, 59203})
        self.assertError(client.get("/api/batches/999999/price-history"), 404, "not found")
        self.assertError(client.get("/api/price-changes?batch_id=x"), 400, "integer")


# ================================================================ D
class TestD_Donations(ApiTestCase):
    def post(self, path, body=None, token=AuthClient._default):
        if body is not None:
            return client.post(path, json=body, token=token)
        return client.post(path, token=token)

    def test_match_respects_capacity_and_eligibility(self):
        make_product(930, weight="1.000")
        for bid in (59301, 59302, 59303):
            make_batch(bid, 930, 8, expiry=4)
        resp = self.post("/api/donations/match")
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        self.assertEqual(resp.get_json()["data"]["donations_created"], 3)
        rows = [r for r in client.get("/api/donations?status=PENDING_APPROVAL").get_json()["data"]
                if r["product_id"] == 930]
        kg = {}
        for r in rows:
            kg[r["ngo_id"]] = kg.get(r["ngo_id"], 0) + r["weight_kg"]
        self.assertEqual(kg, {800: 10.0, 801: 5.0})          # unverified NGO 802 never used
        self.assertEqual(self.post("/api/donations/match").get_json()["data"]["donations_created"], 0)
        ngo = client.get("/api/ngos/800").get_json()["data"]
        booked = {c["pickup_by"]: (c["booked_kg"], c["remaining_kg"]) for c in ngo["capacity_by_pickup_date"]}
        self.assertEqual(booked[today(4)], (10.0, 0.0))     # other dates belong to other tests

    def test_full_lifecycle_with_reservations(self):
        make_product(931)
        make_batch(59311, 931, 20)
        make_pending(79311, 59311, 6)
        resp = self.post("/api/donations/79311/approve")
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        body = resp.get_json()
        self.assertEqual((body["data"]["status"], body["data"]["approved_by"]), ("OFFERED", EMAILS["manager"]))
        self.assertIn("reserved", body["message"])
        self.assertEqual(batch_state(59311), (20, 6, "ACTIVE"))
        self.assertError(self.post("/api/donations/79311/approve"), 409, "not pending")
        self.assertEqual(batch_state(59311), (20, 6, "ACTIVE"))                 # not doubled
        resp = self.post("/api/donations/79311/accept", token=TOKENS["ngo800"])
        self.assertEqual(resp.get_json()["data"]["status"], "ACCEPTED")
        self.assertEqual(batch_state(59311), (20, 6, "ACTIVE"))                 # accept: no deduction
        self.assertError(self.post("/api/donations/79311/pickup", {"picked_up_qty": 5}), 400, "must match")
        resp = self.post("/api/donations/79311/pickup", {"picked_up_qty": 6})
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        d = resp.get_json()["data"]
        self.assertEqual((d["status"], d["picked_up_qty"]), ("PICKED_UP", 6))
        self.assertEqual(batch_state(59311), (14, 0, "ACTIVE"))                 # only picked-up qty deducted
        self.assertError(self.post("/api/donations/79311/cancel"), 409, "cancelled")

    def test_reject_releases_reservation(self):
        make_product(932)
        make_batch(59321, 932, 10)
        make_pending(79321, 59321, 4)
        make_pending(79322, 59321, 3)
        approve_via_db(79321)
        approve_via_db(79322)
        resp = self.post("/api/donations/79321/reject", {"reason": "No space"}, token=TOKENS["ngo800"])
        d = resp.get_json()["data"]
        self.assertEqual((resp.status_code, d["status"], d["rejection_reason"]), (200, "REJECTED", "No space"))
        self.assertEqual(batch_state(59321), (10, 3, "ACTIVE"))
        resp = self.post("/api/donations/79322/reject", token=TOKENS["ngo800"])   # no body: default reason
        self.assertEqual(resp.get_json()["data"]["rejection_reason"], "Rejected by NGO")
        self.assertEqual(batch_state(59321), (10, 0, "ACTIVE"))

    def test_cancel_in_each_state(self):
        make_product(933)
        make_batch(59331, 933, 10)
        make_pending(79331, 59331, 2)
        make_pending(79332, 59331, 3)
        make_pending(79333, 59331, 4)
        approve_via_db(79332)
        approve_via_db(79333)
        sql("CALL sp_accept_donation(79333)")
        self.assertEqual(batch_state(59331), (10, 7, "ACTIVE"))
        for did, after_reserved in [(79331, 7), (79332, 4), (79333, 0)]:
            resp = self.post(f"/api/donations/{did}/cancel")
            d = resp.get_json()["data"]
            self.assertEqual((resp.status_code, d["status"], d["cancelled_by"]), (200, "CANCELLED", EMAILS["manager"]))
            self.assertIsNotNone(d["cancelled_at"])
            self.assertEqual(batch_state(59331), (10, after_reserved, "ACTIVE"))

    def test_invalid_transitions_and_inputs(self):
        make_product(934)
        make_batch(59341, 934, 10)
        make_pending(79341, 59341, 5)
        ngo = TOKENS["ngo800"]
        for path, body, token, status, msg in [
            # NGO cannot see (or act on) a match that was never offered to it
            ("/api/donations/79341/accept", None, ngo, 404, "not found"),
            ("/api/donations/79341/reject", None, ngo, 404, "not found"),
            ("/api/donations/79341/pickup", {"picked_up_qty": 5}, AuthClient._default, 409, "Only accepted"),
            ("/api/donations/79341/pickup", {"picked_up_qty": 0}, AuthClient._default, 400, "positive"),
            ("/api/donations/79341/pickup", {}, AuthClient._default, 400, "picked_up_qty is required"),
            ("/api/donations/79341/approve", {"approved_by": "someone"}, AuthClient._default, 400, "cannot be supplied"),
            ("/api/donations/79341/cancel", {"cancelled_by": "someone"}, AuthClient._default, 400, "cannot be supplied"),
            ("/api/donations/999999/approve", None, AuthClient._default, 404, "not found"),
            ("/api/donations/999999/accept", None, ngo, 404, "not found"),
            ("/api/donations/999999/reject", None, ngo, 404, "not found"),
            ("/api/donations/999999/cancel", None, AuthClient._default, 404, "not found"),
            ("/api/donations/999999/pickup", {"picked_up_qty": 1}, AuthClient._default, 404, "not found"),
        ]:
            with self.subTest(path=path, body=body):
                self.assertError(self.post(path, body, token=token), status, msg)
        self.assertError(client.post("/api/donations/79341/approve", data="x", content_type="text/plain"), 400, "JSON")
        self.assertEqual(client.get("/api/donations/79341").get_json()["data"]["status"], "PENDING_APPROVAL")
        self.assertEqual(batch_state(59341), (10, 0, "ACTIVE"))
        # once offered, NGO-side state rules come from the procedures
        approve_via_db(79341)
        sql("CALL sp_accept_donation(79341)")
        self.assertError(self.post("/api/donations/79341/accept", token=ngo), 409, "Only offered")
        self.assertError(self.post("/api/donations/79341/reject", {"reason": 5}, token=ngo), 400, "string")
        self.assertError(self.post("/api/donations/79341/reject", token=ngo), 409, "Only offered")
        self.assertEqual(batch_state(59341), (10, 5, "ACTIVE"))
        self.assertError(client.get("/api/donations/999999"), 404, "not found")
        self.assertError(client.get("/api/donations?status=LOST"), 400, "status")

    def test_expire_endpoint_releases_reservation(self):
        make_product(935)
        make_batch(59351, 935, 10)
        make_pending(79351, 59351, 4)
        approve_via_db(79351)
        sql("UPDATE donation SET pickup_by = DATE_SUB(CURDATE(), INTERVAL 1 DAY) WHERE donation_id = 79351")
        resp = self.post("/api/donations/expire")
        self.assertEqual(resp.status_code, 200)
        self.assertGreaterEqual(resp.get_json()["data"]["expired_donations"], 1)
        self.assertEqual(client.get("/api/donations/79351").get_json()["data"]["status"], "EXPIRED")
        self.assertEqual(batch_state(59351), (10, 0, "ACTIVE"))

    def test_ngos(self):
        rows = {r["ngo_id"]: r for r in client.get("/api/ngos").get_json()["data"]}
        self.assertEqual((rows[801]["accepts_categories"], rows[801]["eligible_for_matching"]), (["Dairy"], True))
        self.assertEqual((rows[802]["is_verified"], rows[802]["eligible_for_matching"]), (False, False))
        verified = {r["ngo_id"] for r in client.get("/api/ngos?verified=true").get_json()["data"]}
        self.assertNotIn(802, verified)
        self.assertError(client.get("/api/ngos/999999"), 404, "not found")


# ================================================================ E
class TestE_Reports(ApiTestCase):
    @classmethod
    def setUpClass(cls):
        make_product(950)
        make_batch(59501, 950, 10, expiry=5)
        sql("UPDATE inventory_batch SET current_price = 8.00 WHERE batch_id = 59501")   # marked down
        for qty, channel in [(3, "IN_STORE"), (2, "ONLINE")]:
            assert client.post("/api/sales", json={"product_id": 950, "quantity": qty, "channel": channel}).status_code == 201

    def test_sales_report_by_product_and_channel(self):
        rows = {r["product_id"]: r for r in client.get("/api/reports/sales?group_by=product").get_json()["data"]}
        r = rows[950]
        # 5 units at 8.00 (original 10.00, unit cost 6.00)
        self.assertEqual((r["transactions"], r["units_sold"], r["revenue"], r["markdown_amount"], r["gross_margin"]),
                         (2, 5, 40.0, 10.0, 10.0))
        body = client.get("/api/reports/sales?group_by=channel").get_json()
        totals = sql("SELECT COUNT(DISTINCT sale_id), SUM(qty), SUM(qty * unit_price) FROM sale")[0]
        self.assertEqual((body["summary"]["transactions"], body["summary"]["units_sold"]), (totals[0], int(totals[1])))
        self.assertAlmostEqual(body["summary"]["revenue"], float(totals[2]), places=2)
        day = client.get(f"/api/reports/sales?date_from={today()}&date_to={today()}").get_json()
        self.assertEqual(day["summary"]["units_sold"], int(totals[1]))
        empty = client.get(f"/api/reports/sales?date_from={today(1)}").get_json()
        self.assertEqual(empty["count"], 0)
        self.assertError(client.get("/api/reports/sales?group_by=week"), 400, "group_by")
        self.assertError(client.get("/api/reports/sales?date_from=bad"), 400, "date")

    def test_donations_report_matches_database(self):
        data = client.get("/api/reports/donations").get_json()["data"]
        db_status = {s: (c, int(q), int(p)) for s, c, q, p in
                     sql("SELECT status, COUNT(*), SUM(qty), SUM(picked_up_qty) FROM donation GROUP BY status")}
        api_status = {r["status"]: (r["donations"], r["units"], r["units_picked_up"]) for r in data["by_status"]}
        self.assertEqual(api_status, db_status)
        picked = sql("SELECT COALESCE(SUM(picked_up_qty),0) FROM donation WHERE status='PICKED_UP'")[0][0]
        self.assertEqual(data["summary"]["units_picked_up"], int(picked))
        impact = client.get("/api/reports/impact").get_json()["data"]
        self.assertEqual(impact["total_units_donated"], int(picked))
        self.assertEqual(sum(r["units_donated"] for r in data["by_ngo"]), int(picked))

    def test_inventory_summary_matches_database(self):
        body = client.get("/api/reports/inventory-summary").get_json()
        db_tot = sql("""SELECT COUNT(*), SUM(qty_remaining), SUM(qty_reserved),
                               SUM(qty_remaining * current_price)
                        FROM inventory_batch WHERE qty_remaining > 0""")[0]
        s = body["summary"]
        self.assertEqual((s["batches"], s["units_remaining"], s["units_reserved"]),
                         (db_tot[0], int(db_tot[1]), int(db_tot[2])))
        self.assertAlmostEqual(s["retail_value"], float(db_tot[3]), places=2)
        dairy = next(r for r in body["data"] if r["category_name"] == "Dairy")
        self.assertLessEqual(dairy["units_available"], dairy["units_remaining"] - 0)

    def test_existing_reports_still_work(self):
        for path in ["/api/reports/expiring-soon", "/api/reports/low-stock",
                     "/api/reports/waste", "/api/reports/impact"]:
            with self.subTest(path=path):
                self.assertEqual(client.get(path).status_code, 200)
        w = sql("SELECT COALESCE(SUM(wasted_quantity),0), COUNT(*) FROM v_waste")[0]
        impact = client.get("/api/reports/impact").get_json()["data"]
        self.assertEqual((impact["total_expired_units"], impact["expired_batches"]), (int(w[0]), w[1]))


# ================================================================ F
class TestF_Auth(ApiTestCase):
    def login(self, email, password=PASSWORD):
        return client.post("/api/auth/login", json={"email": email, "password": password}, token=None)

    def new_staff(self, email):
        resp = client.post("/api/users", json={"email": email, "password": PASSWORD, "role": "STAFF"})
        self.assertEqual(resp.status_code, 201, resp.get_data(as_text=True))
        return resp.get_json()["data"]

    # ---------------------------------------------------------- login / tokens
    def test_login_success_and_password_hashing(self):
        resp = self.login(EMAILS["staff"].upper())                    # email is case-insensitive
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()["data"]
        self.assertEqual((data["token_type"], data["user"]["role"], data["user"]["email"]),
                         ("Bearer", "STAFF", EMAILS["staff"]))
        self.assertNotIn(PASSWORD, resp.get_data(as_text=True))
        self.assertNotIn("password_hash", resp.get_data(as_text=True))
        user = auth_mongo().users.find_one({"email": EMAILS["staff"]})
        self.assertTrue(user["password_hash"].startswith("scrypt:"))
        self.assertNotIn(PASSWORD, user["password_hash"])
        session = auth_mongo().auth_sessions.find_one({"token_hash": {"$exists": True}}, sort=[("_id", -1)])
        self.assertNotIn(data["access_token"], str(session))          # only the hash is stored

    def test_login_failures_are_generic(self):
        for email, password in [(EMAILS["staff"], "wrong-password-1"), ("nobody@test.local", PASSWORD),
                                (EMAILS["staff"], ""), (None, None), ("not-an-email", PASSWORD)]:
            with self.subTest(email=email):
                body = self.assertError(self.login(email, password), 401)
                self.assertEqual(body["error"]["message"], "Invalid email or password")
        self.assertError(client.post("/api/auth/login", data="x", content_type="text/plain", token=None), 400, "JSON")

    def test_missing_malformed_invalid_tokens(self):
        self.assertError(client.get("/api/products", token=None), 401, "Authentication required")
        for header in ["Token abc", "Bearer", "Bearer a b", "bearer", "Basic dXNlcjpwYXNz"]:
            with self.subTest(header=header):
                self.assertError(client.get("/api/products", token=None, headers={"Authorization": header}), 401)
        self.assertError(client.get("/api/products", token="not-a-real-token"), 401, "Invalid or expired")
        self.assertEqual(client.get("/api/health", token=None).status_code, 200)   # public

    def test_expired_token_rejected(self):
        token = self.login(EMAILS["staff"]).get_json()["data"]["access_token"]
        self.assertEqual(client.get("/api/products", token=token).status_code, 200)
        import hashlib
        from datetime import datetime, timedelta, timezone
        auth_mongo().auth_sessions.update_one(
            {"token_hash": hashlib.sha256(token.encode()).hexdigest()},
            {"$set": {"expires_at": datetime.now(timezone.utc) - timedelta(seconds=1)}})
        self.assertError(client.get("/api/products", token=token), 401, "Invalid or expired")

    def test_logout_revokes_token(self):
        token = self.login(EMAILS["staff"]).get_json()["data"]["access_token"]
        me = client.get("/api/auth/me", token=token).get_json()["data"]
        self.assertEqual((me["email"], me["role"]), (EMAILS["staff"], "STAFF"))
        self.assertEqual(client.post("/api/auth/logout", token=token).status_code, 200)
        self.assertError(client.get("/api/auth/me", token=token), 401)
        self.assertError(client.post("/api/auth/logout", token=token), 401)
        self.assertEqual(client.get("/api/products", token=TOKENS["staff"]).status_code, 200)  # other sessions unaffected

    def test_change_password(self):
        self.new_staff("pw.change@test.local")
        token = self.login("pw.change@test.local").get_json()["data"]["access_token"]
        self.assertError(client.post("/api/auth/change-password", token=token,
                                     json={"current_password": "wrong-password", "new_password": "Another-Pass-77"}), 401)
        self.assertError(client.post("/api/auth/change-password", token=token,
                                     json={"current_password": PASSWORD, "new_password": "short"}), 400, "password")
        resp = client.post("/api/auth/change-password", token=token,
                           json={"current_password": PASSWORD, "new_password": "Another-Pass-77"})
        self.assertEqual(resp.status_code, 200)
        self.assertError(client.get("/api/auth/me", token=token), 401)          # all tokens revoked
        self.assertError(self.login("pw.change@test.local"), 401)
        self.assertEqual(self.login("pw.change@test.local", "Another-Pass-77").status_code, 200)

    # ---------------------------------------------------------- accounts
    def test_account_creation_rules(self):
        user = self.new_staff("new.staff@test.local")
        self.assertEqual((user["role"], user["ngo_id"], user["is_active"]), ("STAFF", None, True))
        stored = auth_mongo().users.find_one({"email": "new.staff@test.local"})
        self.assertEqual(stored["created_by"], EMAILS["manager"])
        ngo = client.post("/api/users", json={"email": "new.ngo@test.local", "password": PASSWORD,
                                              "role": "ngo", "ngo_id": 802}).get_json()["data"]
        self.assertEqual((ngo["role"], ngo["ngo_id"]), ("NGO", 802))
        for body, status, msg in [
            ({"email": "NEW.STAFF@test.local", "password": PASSWORD, "role": "STAFF"}, 409, "already exists"),
            ({"email": "boss@test.local", "password": PASSWORD, "role": "MANAGER"}, 403, "bootstrap"),
            ({"email": "x1@test.local", "password": PASSWORD, "role": "ADMIN"}, 400, "role"),
            ({"email": "x2@test.local", "password": PASSWORD}, 400, "role"),
            ({"email": "x3@test.local", "password": PASSWORD, "role": "NGO"}, 400, "ngo_id is required"),
            ({"email": "x4@test.local", "password": PASSWORD, "role": "NGO", "ngo_id": 999999}, 400, "does not exist"),
            ({"email": "x5@test.local", "password": PASSWORD, "role": "STAFF", "ngo_id": 800}, 400, "only allowed"),
            ({"email": "x6@test.local", "password": "short", "role": "STAFF"}, 400, "password"),
            ({"email": "not-an-email", "password": PASSWORD, "role": "STAFF"}, 400, "email"),
        ]:
            with self.subTest(body=body):
                self.assertError(client.post("/api/users", json=body), status, msg)
        self.assertIsNone(auth_mongo().users.find_one({"email": "boss@test.local"}))

    def test_users_list_hides_hashes_and_is_manager_only(self):
        resp = client.get("/api/users")
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("password_hash", resp.get_data(as_text=True))
        self.assertNotIn("scrypt", resp.get_data(as_text=True))
        for who in ("staff", "ngo800"):
            self.assertError(client.get("/api/users", token=TOKENS[who]), 403)
            self.assertError(client.post("/api/users", token=TOKENS[who],
                                         json={"email": "e@test.local", "password": PASSWORD, "role": "STAFF"}), 403)
        self.assertError(client.get("/api/users", token=None), 401)

    def test_deactivate_and_reactivate(self):
        user = self.new_staff("temp.staff@test.local")
        token = self.login("temp.staff@test.local").get_json()["data"]["access_token"]
        resp = client.patch(f"/api/users/{user['user_id']}", json={"is_active": False})
        self.assertEqual(resp.get_json()["data"]["is_active"], False)
        self.assertError(client.get("/api/products", token=token), 401)          # sessions revoked
        self.assertError(self.login("temp.staff@test.local"), 401)
        client.patch(f"/api/users/{user['user_id']}", json={"is_active": True})
        self.assertEqual(self.login("temp.staff@test.local").status_code, 200)
        me = client.get("/api/auth/me").get_json()["data"]
        self.assertError(client.patch(f"/api/users/{me['user_id']}", json={"is_active": False}), 409, "own account")
        self.assertError(client.patch(f"/api/users/{user['user_id']}", json={"role": "MANAGER"}), 400)
        self.assertError(client.patch(f"/api/users/{user['user_id']}", json={"is_active": True, "role": "MANAGER"}), 400)
        self.assertError(client.patch("/api/users/not-an-id", json={"is_active": True}), 404)
        self.assertEqual(auth_mongo().users.find_one({"email": "temp.staff@test.local"})["role"], "STAFF")

    def test_no_self_registration_or_escalation(self):
        for path in ("/api/auth/register", "/api/register", "/api/users/register"):
            resp = client.post(path, token=None, json={"email": "me@test.local", "password": PASSWORD, "role": "MANAGER"})
            self.assertIn(resp.status_code, (401, 404, 405), path)
        self.assertError(client.post("/api/users", token=None, json={"email": "me@test.local",
                                                                     "password": PASSWORD, "role": "MANAGER"}), 401)
        self.assertError(client.post("/api/users", token=TOKENS["staff"], json={"email": "me@test.local",
                                                                                "password": PASSWORD, "role": "MANAGER"}), 403)
        self.assertIsNone(auth_mongo().users.find_one({"email": "me@test.local"}))

    # ---------------------------------------------------------- role matrix
    def test_staff_permissions(self):
        staff = TOKENS["staff"]
        make_product(960)
        for method, path, body in [("get", "/api/products", None), ("get", "/api/batches", None),
                                   ("get", "/api/reports/expiring-soon", None), ("get", "/api/prices", None),
                                   ("get", "/api/reports/inventory-summary", None), ("get", "/api/sales", None)]:
            with self.subTest(path=path):
                self.assertEqual(getattr(client, method)(path, token=staff).status_code, 200)
        resp = client.post("/api/batches", token=staff, json={"product_id": 960, "qty_received": 5, "expiry_date": today(9)})
        self.assertEqual(resp.status_code, 201)
        resp = client.post("/api/sales", token=staff, json={"product_id": 960, "quantity": 1, "channel": "IN_STORE"})
        self.assertEqual(resp.status_code, 201)
        for method, path in [("post", "/api/markdowns/run"), ("post", "/api/donations/match"),
                             ("post", "/api/donations/expire"), ("post", "/api/donations/1/approve"),
                             ("post", "/api/donations/1/cancel"), ("post", "/api/donations/1/pickup"),
                             ("post", "/api/donations/1/accept"), ("get", "/api/donations"),
                             ("get", "/api/ngos"), ("get", "/api/reports/sales"), ("get", "/api/reports/waste"),
                             ("get", "/api/reports/impact"), ("get", "/api/reports/donations"), ("get", "/api/users")]:
            with self.subTest(path=path):
                self.assertError(getattr(client, method)(path, token=staff), 403, "Insufficient permissions")

    def test_ngo_permissions(self):
        ngo = TOKENS["ngo800"]
        for method, path in [("get", "/api/products"), ("get", "/api/batches"), ("post", "/api/batches"),
                             ("post", "/api/sales"), ("get", "/api/sales"), ("post", "/api/markdowns/run"),
                             ("get", "/api/prices"), ("post", "/api/donations/match"), ("post", "/api/donations/expire"),
                             ("post", "/api/donations/1/approve"), ("post", "/api/donations/1/cancel"),
                             ("post", "/api/donations/1/pickup"), ("get", "/api/ngos"), ("get", "/api/reports/sales"),
                             ("get", "/api/reports/inventory-summary"), ("get", "/api/reports/impact"), ("get", "/api/users")]:
            with self.subTest(path=path):
                self.assertError(getattr(client, method)(path, token=ngo), 403)
        self.assertError(client.post("/api/donations/1/accept"), 403)              # manager cannot act as NGO
        self.assertError(client.post("/api/donations/1/reject"), 403)

    def test_ngo_isolation(self):
        make_product(961)
        make_batch(59611, 961, 10)
        make_pending(79611, 59611, 3, ngo_id=800)
        make_pending(79612, 59611, 2, ngo_id=800)            # stays PENDING (never offered)
        make_pending(79613, 59611, 1, ngo_id=801)
        approve_via_db(79611)
        approve_via_db(79613)
        own = TOKENS["ngo800"]
        other = TOKENS["ngo801"]
        ids = {d["donation_id"] for d in client.get("/api/donations", token=own).get_json()["data"]}
        self.assertIn(79611, ids)
        self.assertNotIn(79612, ids)                          # not offered yet
        self.assertNotIn(79613, ids)                          # other NGO
        self.assertTrue(all(d["ngo_id"] == 800 for d in client.get("/api/donations", token=own).get_json()["data"]))
        self.assertError(client.get("/api/donations?ngo_id=801", token=own), 403)
        self.assertEqual(client.get("/api/donations/79611", token=own).status_code, 200)
        for path in ["/api/donations/79611"]:
            self.assertError(client.get(path, token=other), 404)
        self.assertError(client.get("/api/donations/79612", token=own), 404)
        self.assertError(client.post("/api/donations/79611/accept", token=other), 404)
        self.assertError(client.post("/api/donations/79611/reject", token=other), 404)
        self.assertEqual(client.get("/api/donations/79611").get_json()["data"]["status"], "OFFERED")
        self.assertEqual(batch_state(59611), (10, 4, "ACTIVE"))
        resp = client.post("/api/donations/79611/accept", token=own)
        self.assertEqual(resp.get_json()["data"]["status"], "ACCEPTED")
        self.assertEqual(client.get("/api/ngos/800", token=own).status_code, 200)
        self.assertError(client.get("/api/ngos/801", token=own), 404)

    # ---------------------------------------------------------- actor identity
    def test_actor_identity_cannot_be_spoofed(self):
        make_product(962)
        make_batch(59621, 962, 10)
        make_pending(79621, 59621, 4)
        make_pending(79622, 59621, 2)
        resp = client.post("/api/donations/79621/approve", json={"approved_by": EMAILS["staff"]})
        self.assertError(resp, 400, "cannot be supplied")
        self.assertEqual(batch_state(59621), (10, 0, "ACTIVE"))
        self.assertEqual(client.post("/api/donations/79621/approve").status_code, 200)
        self.assertError(client.post("/api/donations/79622/cancel", json={"cancelled_by": "someone.else"}), 400, "cannot be supplied")
        self.assertEqual(client.post("/api/donations/79622/cancel", json={}).status_code, 200)
        rows = dict(((r[0], (r[1], r[2])) for r in sql(
            "SELECT donation_id, approved_by, cancelled_by FROM donation WHERE donation_id IN (79621, 79622)")))
        self.assertEqual(rows[79621], (EMAILS["manager"], None))
        self.assertEqual(rows[79622], (None, EMAILS["manager"]))

    # ---------------------------------------------------------- safety
    def test_every_api_endpoint_declares_access(self):
        undeclared = []
        for rule in FLASK_APP.url_map.iter_rules():
            if rule.rule.startswith("/api/"):
                view = FLASK_APP.view_functions[rule.endpoint]
                if not getattr(view, "is_public", False) and not getattr(view, "allowed_roles", None):
                    undeclared.append(rule.rule)
        self.assertEqual(undeclared, [])
        public = sorted(r.rule for r in FLASK_APP.url_map.iter_rules()
                        if getattr(FLASK_APP.view_functions[r.endpoint], "is_public", False))
        self.assertEqual(public, ["/api/auth/login", "/api/health"])

    def test_secrets_not_logged(self):
        import logging
        records = []
        handler = logging.Handler()
        handler.emit = lambda record: records.append(record.getMessage())
        root = logging.getLogger()
        root.addHandler(handler)
        old_level = root.level
        root.setLevel(logging.DEBUG)
        try:
            token = self.login(EMAILS["staff"]).get_json()["data"]["access_token"]
            self.login(EMAILS["staff"], "Wrong-Password-123")
            client.get("/api/products", token=token)
            client.get("/api/products", token="forged-token-value")
            from sqlalchemy.exc import OperationalError
            import pymysql
            from extensions import db
            err = OperationalError("SELECT 1", {}, pymysql.err.OperationalError(1146, "x"))
            with mock.patch.object(db.session, "execute", side_effect=err):
                client.get("/api/categories", token=token)
        finally:
            root.removeHandler(handler)
            root.setLevel(old_level)
        joined = "\n".join(records)
        for secret in (token, PASSWORD, "Wrong-Password-123", "forged-token-value"):
            self.assertNotIn(secret, joined)


# ----------------------------------------------------------------- main
def main():
    args = sys.argv[1:]
    if not args or not args[0].startswith("restocker_test"):
        sys.exit("usage: test_api.py <new scratch db name starting with restocker_test> [unittest args]")
    name, rest = args[0], args[1:]
    try:
        setup_database(name)
        build_app(name)
    except harness.SafetyStop as stop:
        print("STOP:", stop)
        sys.exit(2)
    try:
        unittest.main(module=__name__, argv=[sys.argv[0], "-v"] + rest, exit=False)
    finally:
        SCRATCH.conn.close()


if __name__ == "__main__":
    main()
