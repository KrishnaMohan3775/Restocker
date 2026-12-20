"""Create (or reset) the three demo accounts in the demo auth database.

Usage (repository root, backend virtualenv):
    set DEMO_MANAGER_PASSWORD / DEMO_STAFF_PASSWORD / DEMO_NGO_PASSWORD   (10-128 characters each)
    backend/.venv/Scripts/python.exe -I demo/setup_demo_accounts.py [--ngo-id N] [--reset-passwords]
        [--mysql-database restocker_demo] [--auth-db restocker_demo_auth] [--prompt]

Accounts: manager@restocker.demo (MANAGER), staff@restocker.demo (STAFF),
ngo@restocker.demo (NGO, linked to a REAL ngo_id of the demo MySQL database).
* Reuses backend/auth.py (create_user, scrypt hashing, session revocation).
* Passwords come only from the environment or a hidden prompt (--prompt); never stored in
  plain text, printed, or written to any file.
* --ngo-id defaults to the verified NGO with the most donations in the demo database.
* Idempotent: existing accounts are left unchanged unless --reset-passwords (which also
  revokes their sessions). Only restocker_demo* / restocker_test_demo* databases are used.
"""

import argparse
import getpass
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(REPO / "demo"))

from pymongo import MongoClient  # noqa: E402

import auth  # noqa: E402  (backend: create_user, hashing, revocation)
from build_demo_db import connect  # noqa: E402
from config import Config  # noqa: E402

DEMO_PREFIXES = ("restocker_demo", "restocker_test_demo")
ACCOUNTS = (("manager@restocker.demo", auth.MANAGER, "Demo Manager", "DEMO_MANAGER_PASSWORD"),
            ("staff@restocker.demo", auth.STAFF, "Demo Staff", "DEMO_STAFF_PASSWORD"),
            ("ngo@restocker.demo", auth.NGO, "Demo NGO", "DEMO_NGO_PASSWORD"))


def demo_ngo(mysql_db, requested):
    conn = connect()
    cur = conn.cursor()
    try:
        if requested is not None:
            cur.execute(f"SELECT ngo_id, name, is_verified FROM `{mysql_db}`.ngo WHERE ngo_id = %s", (requested,))
            row = cur.fetchone()
            if row is None:
                sys.exit(f"ERROR: ngo_id {requested} does not exist in {mysql_db}")
            return row
        cur.execute(f"""SELECT n.ngo_id, n.name, n.is_verified FROM `{mysql_db}`.ngo n
                        LEFT JOIN `{mysql_db}`.donation d ON d.ngo_id = n.ngo_id
                        WHERE n.is_verified = 1 GROUP BY n.ngo_id, n.name, n.is_verified
                        ORDER BY COUNT(d.donation_id) DESC, n.ngo_id LIMIT 1""")
        return cur.fetchone()
    finally:
        conn.close()


def main():
    p = argparse.ArgumentParser(description="Create the RESTOCKER demo accounts")
    p.add_argument("--mysql-database", default=os.getenv("DEMO_MYSQL_DATABASE", "restocker_demo"))
    p.add_argument("--auth-db", default=os.getenv("DEMO_MONGO_AUTH_DB_NAME", "restocker_demo_auth"))
    p.add_argument("--ngo-id", type=int, default=int(os.environ["DEMO_NGO_ID"]) if os.getenv("DEMO_NGO_ID") else None)
    p.add_argument("--reset-passwords", action="store_true")
    p.add_argument("--prompt", action="store_true", help="read passwords with a hidden prompt instead of the environment")
    a = p.parse_args()
    for name in (a.mysql_database, a.auth_db):
        if not name.startswith(DEMO_PREFIXES):
            sys.exit(f"ERROR: {name!r} is not a demo database (must start with {DEMO_PREFIXES})")
    ngo_id, ngo_name, verified = demo_ngo(a.mysql_database, a.ngo_id)
    passwords = {}
    for email, _role, _name, var in ACCOUNTS:
        pw = getpass.getpass(f"Password for {email}: ") if a.prompt else os.getenv(var)
        if not pw:
            sys.exit(f"ERROR: set {var} (10-128 characters) or use --prompt")
        auth.validate_password(pw)
        passwords[email] = pw
    client = MongoClient(Config.MONGO_URI, serverSelectionTimeoutMS=5000)
    try:
        db = client[a.auth_db]
        auth.ensure_indexes(db)
        for email, role, name, _var in ACCOUNTS:
            existing = db.users.find_one({"email": email})
            link = ngo_id if role == auth.NGO else None
            if existing is None:
                auth.create_user(db, email, passwords[email], role, name=name, ngo_id=link,
                                 created_by="bootstrap:demo/setup_demo_accounts.py")
                print(f"created {email:<24} {role:<8}" + (f" ngo_id={ngo_id} ({ngo_name})" if link else ""))
                continue
            if existing["role"] != role or existing.get("ngo_id") != link:
                print(f"WARNING {email}: existing role/ngo_id {existing['role']}/{existing.get('ngo_id')} kept unchanged")
            if a.reset_passwords:
                from werkzeug.security import generate_password_hash
                db.users.update_one({"_id": existing["_id"]}, {"$set": {"password_hash": generate_password_hash(passwords[email]),
                                                                        "updated_at": auth.utcnow()}})
                auth.revoke_user_sessions(db, existing["_id"])
                print(f"password reset {email} (sessions revoked)")
            else:
                print(f"exists  {email} (unchanged)")
    except auth.ApiError as error:
        sys.exit(f"ERROR: {error.message}")
    finally:
        client.close()
    print(f"auth database: {a.auth_db} | demo MySQL: {a.mysql_database} | NGO account linked to ngo_id {ngo_id} "
          f"({ngo_name}, verified={bool(verified)})")


if __name__ == "__main__":
    main()
