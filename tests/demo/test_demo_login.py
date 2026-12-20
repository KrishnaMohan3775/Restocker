"""Demo one-click sign-in (POST /api/auth/demo-login) — demo profile only.

Runs in-process against an EXISTING restocker_test_demo_* clone that has the demo accounts
(demo/setup_demo_accounts.py). Writes only login sessions to that clone's auth database; no
account or operational data is changed (the missing-account case is simulated in memory).

Run (repository root, backend virtualenv):
    (env) RESTOCKER_PROFILE=demo DEMO_MYSQL_DATABASE=restocker_test_demo_<x>
          DEMO_MONGO_AUTH_DB_NAME=restocker_test_demo_<x>_auth
    backend/.venv/Scripts/python.exe -I tests/demo/test_demo_login.py
"""
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))

DB = os.environ.get("DEMO_MYSQL_DATABASE", "")
if os.environ.get("RESTOCKER_PROFILE") != "demo" or not re.fullmatch(r"restocker_test_demo_[a-z0-9_]+", DB):
    sys.exit("run in the demo profile against a restocker_test_demo_* clone")

import app as app_module  # noqa: E402
import auth  # noqa: E402

APP = app_module.app
CLIENT = APP.test_client()


def demo(role, **extra):
    return CLIENT.post("/api/auth/demo-login", json={"role": role, **extra})


class DemoLogin(unittest.TestCase):
    def test_health_advertises_demo_login(self):
        self.assertIs(CLIENT.get("/api/health").get_json()["data"]["demo_login"], True)

    def test_each_role_signs_in_with_a_real_session(self):
        for role, home_check in (("MANAGER", "/api/reports/impact"), ("STAFF", "/api/flags"), ("NGO", "/api/donations")):
            r = demo(role)
            self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
            data = r.get_json()["data"]
            self.assertEqual((data["token_type"], data["user"]["role"]), ("Bearer", role))
            self.assertNotIn("password", r.get_data(as_text=True).lower())
            h = {"Authorization": f"Bearer {data['access_token']}"}
            me = CLIENT.get("/api/auth/me", headers=h).get_json()["data"]
            self.assertEqual(me["email"], auth.DEMO_ACCOUNTS[role])
            if role == "NGO":
                self.assertEqual(me["ngo_id"], 6)
            self.assertEqual(CLIENT.get(home_check, headers=h).status_code, 200)                 # own area works
            self.assertEqual(CLIENT.get("/api/auth/me", headers=h).status_code, 200)             # session persists

    def test_roles_keep_their_permissions(self):
        staff = {"Authorization": f"Bearer {demo('STAFF').get_json()['data']['access_token']}"}
        ngo = {"Authorization": f"Bearer {demo('NGO').get_json()['data']['access_token']}"}
        self.assertEqual(CLIENT.post("/api/markdowns/run", headers=staff).status_code, 403)
        self.assertEqual(CLIENT.get("/api/donations", headers=staff).status_code, 403)
        self.assertEqual(CLIENT.get("/api/flags", headers=ngo).status_code, 403)
        self.assertEqual(CLIENT.get("/api/donations?ngo_id=1", headers=ngo).status_code, 403)

    def test_logout_revokes_a_demo_session(self):
        h = {"Authorization": f"Bearer {demo('MANAGER').get_json()['data']['access_token']}"}
        self.assertEqual(CLIENT.post("/api/auth/logout", headers=h).status_code, 200)
        self.assertEqual(CLIENT.get("/api/auth/me", headers=h).status_code, 401)

    def test_invalid_requests(self):
        for body in ({"role": "ADMIN"}, {"role": "manager"}, {"role": ""}, {}, {"role": ["MANAGER"]}, {"role": None}):
            self.assertEqual(CLIENT.post("/api/auth/demo-login", json=body).status_code, 400, body)
        self.assertEqual(CLIENT.post("/api/auth/demo-login", data="{bad", content_type="application/json").status_code, 400)
        self.assertEqual(CLIENT.get("/api/auth/demo-login").status_code, 405)
        # A supplied email/password is ignored: only the fixed demo account of the role can be used.
        r = demo("STAFF", email="manager@restocker.demo", password="x")
        self.assertEqual(r.get_json()["data"]["user"]["email"], "staff@restocker.demo")

    def test_missing_or_mismatched_demo_account_is_503(self):
        with mock.patch.dict(auth.DEMO_ACCOUNTS, {"STAFF": "no-such-account@restocker.demo"}):
            self.assertEqual(demo("STAFF").status_code, 503)
        with mock.patch.dict(auth.DEMO_ACCOUNTS, {"STAFF": "manager@restocker.demo"}):      # role mismatch
            self.assertEqual(demo("STAFF").status_code, 503)

    def test_disabled_unless_demo_databases(self):
        for key, value in (("MONGO_AUTH_DB_NAME", "restocker_auth"), ("EXPECTED_MYSQL_DATABASE", "restocker"),
                           ("PROFILE", "operational")):
            with mock.patch.dict(APP.config, {key: value}):
                self.assertEqual(demo("MANAGER").status_code, 404, key)

    def test_route_absent_in_operational_profile(self):
        """Imports the app in the operational profile in a subprocess and only inspects routing:
        the request below matches no route, so no database is contacted."""
        code = ("import sys; sys.path.insert(0, '.'); import app; "
                "print(any(r.rule == '/api/auth/demo-login' for r in app.app.url_map.iter_rules())); "
                "print(app.app.test_client().post('/api/auth/demo-login', json={'role': 'MANAGER'}).status_code)")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("RESTOCKER_PROFILE", "DEMO_"))}
        env["RESTOCKER_PROFILE"] = "operational"
        out = subprocess.run([sys.executable, "-c", code], cwd=REPO / "backend", env=env, capture_output=True, text=True, timeout=120)
        lines = [l for l in out.stdout.strip().splitlines() if l in ("True", "False") or l.isdigit()]
        self.assertEqual(lines, ["False", "404"], out.stdout + out.stderr[-500:])


if __name__ == "__main__":
    unittest.main(verbosity=2)
