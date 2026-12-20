"""Read-only verification and data-availability report for the demo environment.

Usage (repository root, backend virtualenv; demo account passwords in the environment):
    backend/.venv/Scripts/python.exe -I demo/verify_demo.py [--json out.json]

Runs the real Flask app with RESTOCKER_PROFILE=demo (restocker_demo + restocker_demo_auth),
logs in with the three demo accounts, calls every GET endpoint, checks cross-database ID
links (forecast products and risk batches vs restocker_demo) and NGO isolation, and proves
that the demo MySQL content is unchanged afterwards (only login sessions are written, to
the demo auth database). No sales, markdowns or donation transitions are executed here;
those workflows are exercised on a fresh clone by tests/demo/test_demo_workflows.py.
"""

import argparse
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
os.environ["RESTOCKER_PROFILE"] = "demo"                      # explicit; before the backend is imported
os.environ.setdefault("DEMO_MYSQL_DATABASE", "restocker_demo")
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(REPO / "demo"))
sys.path.insert(0, str(REPO / "etl"))

import build_demo_db  # noqa: E402

PASSWORD_VARS = {"manager": "DEMO_MANAGER_PASSWORD", "staff": "DEMO_STAFF_PASSWORD", "ngo": "DEMO_NGO_PASSWORD"}
EMAILS = {"manager": "manager@restocker.demo", "staff": "staff@restocker.demo", "ngo": "ngo@restocker.demo"}


def size(body):
    data = body.get("data") if isinstance(body, dict) else None
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        for key in ("by_status", "recommendations", "lines"):
            if isinstance(data.get(key), list):
                return len(data[key])
        return 1
    return 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--json")
    a = p.parse_args()
    db_name = os.environ["DEMO_MYSQL_DATABASE"]
    conn = build_demo_db.connect()
    cur = conn.cursor()
    tables = build_demo_db.base_tables(cur, db_name)
    before = {t: build_demo_db.content_hash(cur, db_name, t) for t in tables}

    import app as app_module                                     # startup guard runs here
    flask_app = app_module.app
    client = flask_app.test_client()
    assert flask_app.config["PROFILE"] == "demo" and flask_app.config["MONGO_AUTH_DB_NAME"] == "restocker_demo_auth"
    tokens = {}
    for key, email in EMAILS.items():
        r = client.post("/api/auth/login", json={"email": email, "password": os.environ[PASSWORD_VARS[key]]})
        assert r.status_code == 200, (email, r.status_code)
        tokens[key] = r.get_json()["data"]["access_token"]

    def get(path, who="manager"):
        r = client.get(path, headers={"Authorization": f"Bearer {tokens[who]}"})
        return r.status_code, (r.get_json() or {})

    _, latest = get("/api/sales?limit=1")
    sale_id = latest["data"][0]["sale_id"]
    _, dons = get("/api/donations")
    donation_id = dons["data"][0]["donation_id"]
    _, cur_risk = get("/api/risk/batches")
    risk_batch = cur_risk["data"][0]["batch_id"]
    endpoints = [
        ("Health", "/api/health", "manager"), ("Categories", "/api/categories", "manager"),
        ("Suppliers", "/api/suppliers", "manager"), ("Products", "/api/products", "manager"),
        ("Product detail", "/api/products/1", "manager"), ("Batches (all)", "/api/batches", "manager"),
        ("Batches ACTIVE", "/api/batches?status=ACTIVE", "manager"), ("Batch detail", "/api/batches/1", "manager"),
        ("Sales (paged)", "/api/sales?limit=20", "manager"), ("Sale detail", f"/api/sales/{sale_id}", "manager"),
        ("Sellable prices", "/api/prices", "manager"), ("Discounted prices", "/api/prices?discounted=true", "manager"),
        ("Price changes", "/api/price-changes?limit=20", "manager"),
        ("Batch price history", "/api/batches/35/price-history", "manager"),
        ("Sales report by category", "/api/reports/sales?group_by=category", "manager"),
        ("Sales report by day", "/api/reports/sales?group_by=day", "manager"),
        ("Donations report", "/api/reports/donations", "manager"),
        ("Inventory summary", "/api/reports/inventory-summary", "manager"),
        ("Expiring soon (7 days)", "/api/reports/expiring-soon", "manager"),
        ("Low stock", "/api/reports/low-stock", "manager"), ("Waste", "/api/reports/waste", "manager"),
        ("Impact", "/api/reports/impact", "manager"), ("NGOs", "/api/ngos", "manager"),
        ("NGO map", "/api/ngos/map", "manager"), ("NGO detail", "/api/ngos/6", "manager"),
        ("Donations", "/api/donations", "manager"), ("Donation detail", f"/api/donations/{donation_id}", "manager"),
        ("Batch recommendations", f"/api/batches/{risk_batch}/donation-recommendations", "manager"),
        ("Demand forecast (primary)", "/api/forecasts/demand", "manager"),
        ("Demand forecast (baseline)", "/api/forecasts/demand?model=seasonal_naive", "manager"),
        ("Risk (current open batches)", "/api/risk/batches", "manager"),
        ("Risk (historical evaluation)", "/api/risk/batches?set=evaluation", "manager"),
        ("Users", "/api/users", "manager"),
        ("Staff: batches", "/api/batches?status=ACTIVE", "staff"), ("Staff: forecast", "/api/forecasts/demand", "staff"),
        ("NGO: own donations", "/api/donations", "ngo"), ("NGO: own NGO", "/api/ngos/6", "ngo"),
    ]
    report = []
    for label, path, who in endpoints:
        status, body = get(path, who)
        report.append({"widget": label, "path": path, "role": who, "status": status, "items": size(body)})

    # NGO isolation on real data
    _, own = get("/api/donations", "ngo")
    other = [d for d in dons["data"] if d["ngo_id"] != 6]
    iso = {"ngo_sees_only_ngo_6": {d["ngo_id"] for d in own["data"]} == {6},
           "ngo_other_donation_status": get(f"/api/donations/{other[0]['donation_id']}", "ngo")[0],
           "ngo_other_ngo_status": get("/api/ngos/4", "ngo")[0],
           "ngo_list_other_ngo_filter_status": get("/api/donations?ngo_id=4", "ngo")[0],
           "ngo_forecast_status": get("/api/forecasts/demand", "ngo")[0],
           "staff_users_status": get("/api/users", "staff")[0]}

    # cross-database ID links
    cur.execute(f"SELECT product_id, name FROM `{db_name}`.product")
    products = dict(cur.fetchall())
    cur.execute(f"SELECT batch_id, product_id, received_date, status, qty_remaining, expiry_date FROM `{db_name}`.inventory_batch")
    batches = {r[0]: r[1:] for r in cur.fetchall()}
    _, fc = get("/api/forecasts/demand?model=all")
    _, ev = get("/api/risk/batches?set=evaluation")
    links = {
        "forecast_products_in_demo": all(r["product_id"] in products for r in fc["data"]),
        "forecast_names_equal_demo": all(products[r["product_id"]] == r["product_name"] for r in fc["data"]),
        "forecast_products": len({r["product_id"] for r in fc["data"]}),
        "risk_current_batches_in_demo": all(r["batch_id"] in batches and batches[r["batch_id"]][0] == r["product_id"]
                                            for r in cur_risk["data"]),
        "risk_current_received_on_prediction_day": all(str(batches[r["batch_id"]][1]) == r["prediction_at"][:10]
                                                       for r in cur_risk["data"]),
        "risk_current_status_now": sorted({batches[r["batch_id"]][2] for r in cur_risk["data"]}),
        "risk_eval_batches_in_demo": all(r["batch_id"] in batches and batches[r["batch_id"]][0] == r["product_id"]
                                         for r in ev["data"]),
        "forecast_dataset": fc["forecast_run"]["dataset"], "risk_dataset": cur_risk["dataset"],
    }
    cur.execute("SELECT CURDATE()")
    today = str(cur.fetchone()[0])
    links["risk_current_expired_by_today"] = sum(str(batches[r["batch_id"]][4]) < today for r in cur_risk["data"])
    cur.execute(f"SELECT source_database FROM `{db_name}`.demo_provenance")
    links["demo_source"] = cur.fetchone()[0]

    after = {t: build_demo_db.content_hash(cur, db_name, t) for t in tables}
    result = {"database": db_name, "today": today, "endpoints": report, "isolation": iso, "links": links,
              "demo_mysql_unchanged": before == after}
    for r in report:
        print(f"  {r['status']}  {r['items']:>6}  {r['role']:<8} {r['widget']:<30} {r['path']}")
    print("isolation:", iso)
    print("links:", {k: v for k, v in links.items() if not isinstance(v, dict)})
    print("demo MySQL content unchanged:", result["demo_mysql_unchanged"])
    if a.json:
        Path(a.json).write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")
    conn.close()
    ok = all(r["status"] == 200 for r in report) and result["demo_mysql_unchanged"]
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
