"""ETL settings and safety guards (no credentials are stored or printed here).

Source  : MySQL synthetic database, default restocker_synthetic_v2 (read-only).
Target  : MongoDB database, default restocker_synthetic_analytics.

Connection strings come from the environment (MYSQL_URL, MONGO_URI) or, if
unset, from backend/.env, the same as the backend and the generator.
"""

import os
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

ETL_NAME = "restocker-etl"
ETL_VERSION = "1.1.0"
SOURCE_DEFAULT = "restocker_synthetic_v2"
TARGET_DEFAULT = "restocker_synthetic_analytics"

# Sources: generator-owned synthetic MySQL databases only.
SOURCE_RE = re.compile(r"restocker_synthetic[a-z0-9_]*")
# Targets: the synthetic analytics database (or variants) and test scratch DBs.
TARGET_RE = re.compile(r"(restocker_synthetic_analytics[a-z0-9_]*|restocker_test_etl_[a-z0-9_]+)")
# MongoDB databases the ETL must never write to.
PROTECTED_MONGO = frozenset({"restocker_analytics", "restocker_auth", "admin", "config", "local"})

BATCH_SIZE = 5000


class SafetyError(Exception):
    pass


def env(name):
    value = os.environ.get(name)
    if value:
        return value
    from dotenv import dotenv_values
    return dotenv_values(REPO / "backend" / ".env").get(name)


def mysql_url():
    from sqlalchemy.engine.url import make_url
    url = env("MYSQL_URL")
    if not url:
        raise SafetyError("MYSQL_URL is not configured")
    return make_url(url)


def mongo_uri():
    uri = env("MONGO_URI")
    if not uri:
        raise SafetyError("MONGO_URI is not configured")
    return uri


def operational_db_name():
    return mysql_url().database


def check_source(name):
    if not SOURCE_RE.fullmatch(name or ""):
        raise SafetyError(f"refusing source {name!r}: must match restocker_synthetic[a-z0-9_]*")
    if name == operational_db_name():
        raise SafetyError("refusing to use the operational MySQL database as an ETL source")
    return name


def check_target(name):
    if name in PROTECTED_MONGO:
        raise SafetyError(f"refusing protected MongoDB database {name!r}")
    if not TARGET_RE.fullmatch(name or ""):
        raise SafetyError(f"refusing target {name!r}: must be restocker_synthetic_analytics[...] "
                          f"or restocker_test_etl_<name>")
    return name
