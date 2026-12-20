"""Phase 7 API hardening, authorization and performance checks (DEMO PROFILE, restocker_test_demo_* clone).

State-independent: only GET requests and requests that must be refused (400/401/403/404/405) are sent,
so it can run on any migrated test clone. Login sessions are written to the clone's own auth database.

Run (repository root, backend virtualenv):
    (env) RESTOCKER_PROFILE=demo DEMO_MYSQL_DATABASE=restocker_test_demo_<x>
          DEMO_MONGO_AUTH_DB_NAME=restocker_test_demo_<x>_auth + DEMO_*_PASSWORD
    backend/.venv/Scripts/python.exe -I tests/demo/test_phase7_api_security.py
Writes a timing/query-count report to $PHASE7_PERF_OUT when set.
"""
import json
import os
import re
import sys
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))

DB = os.environ.get("DEMO_MYSQL_DATABASE", "")
if os.environ.get("RESTOCKER_PROFILE") != "demo" or not re.fullmatch(r"restocker_test_demo_[a-z0-9_]+", DB):
    sys.exit("run in the demo profile against a restocker_test_demo_* clone")

from sqlalchemy import event  # noqa: E402

import app as app_module  # noqa: E402
from extensions import db  # noqa: E402

APP = app_module.app
CLIENT = APP.test_client()
EMAILS = {"MANAGER": "manager@restocker.demo", "STAFF": "staff@restocker.demo", "NGO": "ngo@restocker.demo"}
PW = {"MANAGER": "DEMO_MANAGER_PASSWORD", "STAFF": "DEMO_STAFF_PASSWORD", "NGO": "DEMO_NGO_PASSWORD"}
TOKENS = {}
S = {}
PUBLIC = {"/api/health", "/api/auth/login", "/api/auth/demo-login"}   # demo-login exists only in the demo profile


def headers(role):
    return {"Authorization": f"Bearer {TOKENS[role]}"} if role else {}


def setUpModule():
    for role, email in EMAILS.items():
        r = CLIENT.post("/api/auth/login", json={"email": email, "password": os.environ[PW[role]]})
        assert r.status_code == 200, r.get_data(as_text=True)
        TOKENS[role] = r.get_json()["data"]["access_token"]
    r = CLIENT.get("/api/batches?limit=1", headers=headers("MANAGER")).get_json()
    S["batch_id"] = r["data"][0]["batch_id"]
    d = CLIENT.get("/api/donations?limit=1", headers=headers("MANAGER")).get_json()["data"]
    S["donation_id"] = d[0]["donation_id"] if d else 1


def routes():
    """(rule, methods, allowed_roles) for every /api route, from the live route table."""
    out = []
    for rule in APP.url_map.iter_rules():
        if not rule.rule.startswith("/api/"):
            continue
        view = APP.view_functions[rule.endpoint]
        roles = getattr(view, "allowed_roles", None)
        out.append((rule, sorted(rule.methods - {"HEAD", "OPTIONS"}), set(roles or [])))
    return out


def concrete(rule):
    path = rule.rule
    for name in rule.arguments:
        value = {"batch_id": S["batch_id"], "donation_id": S["donation_id"], "ngo_id": 6, "product_id": 1,
                 "flag_id": 1, "sale_id": "1", "user_id": "000000000000000000000000"}.get(name, 1)
        path = re.sub(rf"<(?:[^:>]+:)?{name}>", str(value), path)
    return path


class A_Authorization(unittest.TestCase):
    def test_every_route_declares_roles_or_is_public(self):
        for rule, _, roles in routes():
            if rule.rule in PUBLIC:
                continue
            self.assertTrue(roles, f"{rule.rule} has no role declaration")

    def test_anonymous_and_forged_tokens_are_401_everywhere(self):
        for rule, methods, _ in routes():
            if rule.rule in PUBLIC:
                continue
            path = concrete(rule)
            for m in methods:
                for h in ({}, {"Authorization": "Bearer not-a-real-token"}, {"Authorization": "Bearer"},
                          {"Authorization": "Basic YWJjOmRlZg=="}, {"Authorization": f"Bearer {TOKENS['MANAGER']}x"}):
                    r = CLIENT.open(path, method=m, headers=h, json={} if m != "GET" else None)
                    self.assertEqual(r.status_code, 401, f"{m} {path} with {list(h.values())[:1]}")

    def test_role_matrix_disallowed_roles_get_403(self):
        checked = 0
        for rule, methods, roles in routes():
            if rule.rule in PUBLIC:
                continue
            path = concrete(rule)
            for role in ("MANAGER", "STAFF", "NGO"):
                if role in roles:
                    continue
                for m in methods:
                    r = CLIENT.open(path, method=m, headers=headers(role), json={} if m != "GET" else None)
                    self.assertEqual(r.status_code, 403, f"{role} {m} {path}")
                    checked += 1
        self.assertGreater(checked, 50)

    def test_allowed_roles_can_read(self):
        ok_codes = {200, 400, 404}             # 400: required filter missing; 404: id outside the caller's scope
        for rule, methods, roles in routes():
            if "GET" not in methods or rule.rule in PUBLIC:
                continue
            for role in roles:
                r = CLIENT.get(concrete(rule), headers=headers(role))
                self.assertIn(r.status_code, ok_codes, f"{role} GET {rule.rule}: {r.status_code} {r.get_data(as_text=True)[:120]}")
                self.assertNotEqual(r.status_code, 500)


class B_InputValidation(unittest.TestCase):
    INJECTION = ["' OR '1'='1", "1; DROP TABLE donation; --", "1 UNION SELECT password_hash FROM users",
                 "<script>alert(1)</script>", "%00", "../../etc/passwd", "9" * 40, "-1", "1.5", "NaN", ""]

    def test_query_parameters_reject_malformed_values(self):
        cases = [("/api/batches", "status"), ("/api/batches", "product_id"), ("/api/batches", "limit"),
                 ("/api/batches", "offset"), ("/api/donations", "status"), ("/api/donations", "batch_id"),
                 ("/api/sales", "date_from"), ("/api/flags", "status"), ("/api/prices", "discounted"),
                 ("/api/reports/sales", "group_by"), ("/api/risk/batches", "set"), ("/api/forecasts/demand", "model")]
        for path, param in cases:
            for value in self.INJECTION:
                if value == "":
                    continue                                   # empty = filter not given (documented behaviour)
                r = CLIENT.get(path, query_string={param: value}, headers=headers("MANAGER"))
                self.assertIn(r.status_code, (200, 400), f"{path}?{param}={value!r}: {r.status_code}")
                if r.status_code == 200:                         # accepted only when it is genuinely valid
                    self.assertTrue(value.lstrip("-").isdigit() or param in ("date_from",), f"{path}?{param}={value!r} accepted")
        for value in ("0", "-5", "201", "100000"):
            self.assertEqual(CLIENT.get(f"/api/batches?limit={value}", headers=headers("MANAGER")).status_code, 400, value)
        self.assertEqual(CLIENT.get("/api/batches?offset=5", headers=headers("MANAGER")).status_code, 400)  # offset needs limit

    def test_invalid_and_unknown_ids(self):
        h = headers("MANAGER")
        for path in ("/api/batches/999999999", "/api/donations/999999999", "/api/ngos/999999999",
                     "/api/products/999999999", "/api/flags/999999999"):
            self.assertEqual(CLIENT.get(path, headers=h).status_code, 404, path)
        for path in ("/api/batches/abc", "/api/batches/1'OR'1", "/api/batches/-1", "/api/nope"):
            r = CLIENT.get(path, headers=h)
            self.assertEqual(r.status_code, 404, path)
            self.assertIn("error", r.get_json() or {}, f"{path}: error responses must be JSON")

    def test_malformed_bodies(self):
        h = headers("MANAGER")
        for path in ("/api/auth/login", "/api/sales", "/api/batches", f"/api/donations/{S['donation_id']}/pickup"):
            for body, ctype in (("{not json", "application/json"), ("[]", "application/json"), ('"text"', "application/json"),
                                ("a=b", "application/x-www-form-urlencoded")):
                r = CLIENT.post(path, data=body, content_type=ctype, headers=h if path != "/api/auth/login" else {})
                self.assertEqual(r.status_code, 400, f"{path} {body!r} -> {r.status_code}")
        bad_values = [{"product_id": "1; DROP TABLE sale", "quantity": 1, "channel": "IN_STORE"},
                      {"product_id": 1, "quantity": -3, "channel": "IN_STORE"},
                      {"product_id": 1, "quantity": 1, "channel": "TELEPORT"},
                      {"product_id": 1, "quantity": True, "channel": "IN_STORE"},
                      {"product_id": 1, "quantity": 10 ** 12, "channel": "IN_STORE"}]
        for body in bad_values:
            self.assertEqual(CLIENT.post("/api/sales", json=body, headers=headers("STAFF")).status_code, 400, body)

    def test_login_is_not_injectable_and_fails_uniformly(self):
        msgs = set()
        for email, pw in (("' OR '1'='1", "x"), ({"$ne": None}, {"$ne": None}), ("manager@restocker.demo", "wrong-password-x"),
                          ("nobody@restocker.demo", "wrong-password-x")):
            r = CLIENT.post("/api/auth/login", json={"email": email, "password": pw})
            self.assertIn(r.status_code, (400, 401), f"login with {email!r}")
            if r.status_code == 401:
                msgs.add(r.get_json()["error"]["message"])
        self.assertEqual(len(msgs), 1, f"unknown user and wrong password must look identical: {msgs}")

    def test_error_responses_do_not_leak_internals(self):
        for r in (CLIENT.get("/api/batches?status=x'--", headers=headers("MANAGER")),
                  CLIENT.post("/api/sales", data="{bad", content_type="application/json", headers=headers("STAFF")),
                  CLIENT.get("/api/nope", headers=headers("MANAGER"))):
            text = r.get_data(as_text=True)
            for leak in ("Traceback", "sqlalchemy", "pymysql", "SELECT ", "mysql+", "mongodb://", "File \""):
                self.assertNotIn(leak, text)


class C_Security(unittest.TestCase):
    def test_health_exposes_names_only(self):
        h = CLIENT.get("/api/health").get_json()["data"]
        self.assertEqual(set(h), {"mysql", "mongodb", "profile", "database", "auth_database", "demo_login"})
        self.assertNotRegex(json.dumps(h), r"://|password|@")

    def test_logout_revokes_and_token_cannot_be_reused(self):
        r = CLIENT.post("/api/auth/login", json={"email": EMAILS["STAFF"], "password": os.environ[PW["STAFF"]]})
        token = r.get_json()["data"]["access_token"]
        h = {"Authorization": f"Bearer {token}"}
        self.assertEqual(CLIENT.get("/api/auth/me", headers=h).status_code, 200)
        self.assertEqual(CLIENT.post("/api/auth/logout", headers=h).status_code, 200)
        self.assertEqual(CLIENT.get("/api/auth/me", headers=h).status_code, 401)

    def test_role_escalation_attempts_are_refused(self):
        self.assertEqual(CLIENT.post("/api/users", json={"email": "x@restocker.test", "password": "Aa1!aaaaaaaa", "role": "MANAGER"},
                                     headers=headers("STAFF")).status_code, 403)
        self.assertEqual(CLIENT.post("/api/users", json={"email": "x@restocker.test", "password": "Aa1!aaaaaaaa", "role": "MANAGER"},
                                     headers=headers("NGO")).status_code, 403)
        me = CLIENT.get("/api/auth/me", headers=headers("NGO")).get_json()["data"]
        self.assertEqual((me["role"], me["ngo_id"]), ("NGO", 6))
        self.assertEqual(CLIENT.get("/api/donations?ngo_id=1", headers=headers("NGO")).status_code, 403)
        self.assertEqual(CLIENT.post(f"/api/batches/{S['batch_id']}/flags", json={"reason": "HIGH_RISK", "flagged_by": "manager@restocker.demo"},
                                     headers=headers("STAFF")).status_code, 400)


class D_Performance(unittest.TestCase):
    def test_get_endpoints_latency_and_query_counts(self):
        counts = {"n": 0}
        with APP.app_context():
            engine = db.engine
        listener = lambda *a, **k: counts.__setitem__("n", counts["n"] + 1)  # noqa: E731
        event.listen(engine, "before_cursor_execute", listener)
        report = []
        try:
            for rule, methods, roles in routes():
                if "GET" not in methods:
                    continue
                role = "MANAGER" if "MANAGER" in roles else (sorted(roles)[0] if roles else None)
                path = concrete(rule)
                if rule.rule == "/api/workflow/events":
                    path += f"?batch_id={S['batch_id']}"
                counts["n"] = 0
                t = time.perf_counter()
                r = CLIENT.get(path, headers=headers(role))
                ms = (time.perf_counter() - t) * 1000
                report.append({"path": path, "role": role, "status": r.status_code, "ms": round(ms, 1),
                               "sql_statements": counts["n"], "bytes": len(r.get_data())})
        finally:
            event.remove(engine, "before_cursor_execute", listener)
        report.sort(key=lambda x: -x["ms"])
        if os.environ.get("PHASE7_PERF_OUT"):
            Path(os.environ["PHASE7_PERF_OUT"]).write_text(json.dumps(report, indent=2))
        slow = [r for r in report if r["ms"] > 3000]
        self.assertEqual(slow, [], "GET endpoints slower than 3 s")
        heavy = [r for r in report if r["sql_statements"] > 60]
        self.assertEqual(heavy, [], "GET endpoints issuing more than 60 SQL statements")


if __name__ == "__main__":
    unittest.main(verbosity=2)
