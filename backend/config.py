
import os

from dotenv import load_dotenv
from sqlalchemy.engine.url import make_url

from deployment import read_settings

load_dotenv()

# ---------------------------------------------------------------------------
# Database profile (explicit; never inferred):
#   RESTOCKER_PROFILE=operational (default) -> MySQL from MYSQL_URL, auth DB restocker_auth
#   RESTOCKER_PROFILE=demo                  -> MySQL database DEMO_MYSQL_DATABASE (default
#       restocker_demo) on the MYSQL_URL server (or DEMO_MYSQL_URL), auth DB restocker_demo_auth.
# The demo profile refuses to start if its URL does not name a demo database: it never
# falls back to the operational database.
# ---------------------------------------------------------------------------
PROFILES = ("operational", "demo")
DEMO_DB_PREFIXES = ("restocker_demo", "restocker_test_demo")


def _demo_mysql_url():
    name = os.getenv("DEMO_MYSQL_DATABASE", "restocker_demo")
    if not name.startswith(DEMO_DB_PREFIXES):
        raise RuntimeError(f"DEMO_MYSQL_DATABASE must start with {DEMO_DB_PREFIXES}, got {name!r}")
    explicit = os.getenv("DEMO_MYSQL_URL")
    if explicit:
        url = make_url(explicit)
    else:
        base = os.getenv("MYSQL_URL")
        if not base:
            raise RuntimeError("demo profile needs DEMO_MYSQL_URL or MYSQL_URL (for the server and credentials)")
        url = make_url(base).set(database=name)
    if url.database != name:
        raise RuntimeError(f"demo profile: URL database {url.database!r} is not {name!r}")
    return url.render_as_string(hide_password=False), name


PROFILE = os.getenv("RESTOCKER_PROFILE", "operational").strip().lower()
if PROFILE not in PROFILES:
    raise RuntimeError(f"RESTOCKER_PROFILE must be one of {PROFILES}, got {PROFILE!r}")

if PROFILE == "demo":
    _MYSQL_URL, EXPECTED_MYSQL_DATABASE = _demo_mysql_url()
    _AUTH_DB = os.getenv("DEMO_MONGO_AUTH_DB_NAME", "restocker_demo_auth")   # never MONGO_AUTH_DB_NAME
    if not _AUTH_DB.startswith(DEMO_DB_PREFIXES):
        raise RuntimeError(f"DEMO_MONGO_AUTH_DB_NAME must start with {DEMO_DB_PREFIXES}, got {_AUTH_DB!r}")
else:
    _MYSQL_URL, EXPECTED_MYSQL_DATABASE = os.getenv("MYSQL_URL"), None
    _AUTH_DB = os.getenv("MONGO_AUTH_DB_NAME", "restocker_auth")


_DEPLOY = read_settings()          # RESTOCKER_DEPLOYMENT, CORS, debug, demo quick-login flag, rate limits


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY")

    PROFILE = PROFILE
    EXPECTED_MYSQL_DATABASE = EXPECTED_MYSQL_DATABASE    # checked at startup in the demo profile
    SQLALCHEMY_DATABASE_URI = _MYSQL_URL
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    # Drop dead pooled connections (MySQL closes idle ones after wait_timeout).
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True, "pool_recycle": 280,
                                 # Managed MySQL over TLS: MYSQL_SSL_CA = path to the provider CA certificate.
                                 **({"connect_args": {"ssl": {"ca": _DEPLOY["MYSQL_SSL_CA"]}}} if _DEPLOY["MYSQL_SSL_CA"] else {})}

    MONGO_URI = os.getenv("MONGO_URI")
    MONGO_DB_NAME = "restocker_analytics"

    # Synthetic ML outputs (read-only for the API; written only by ml/forecasting and ml/risk)
    FORECAST_DB_NAME = os.getenv("FORECAST_DB_NAME", "restocker_synthetic_forecasts")
    RISK_DB_NAME = os.getenv("RISK_DB_NAME", "restocker_synthetic_risk")

    # Authentication (users and login sessions live in MongoDB)
    MONGO_AUTH_DB_NAME = _AUTH_DB
    AUTH_TOKEN_TTL_MINUTES = int(os.getenv("AUTH_TOKEN_TTL_MINUTES", "480"))

    # Deployment (backend/deployment.py). RESTOCKER_DEBUG is separate from Flask's DEBUG on purpose.
    DEPLOYMENT_SETTINGS = _DEPLOY
    DEPLOYMENT = _DEPLOY["DEPLOYMENT"]
    RESTOCKER_DEBUG = _DEPLOY["DEBUG"]
    DEMO_QUICK_LOGIN = _DEPLOY["DEMO_QUICK_LOGIN"]       # explicit flag; honoured only in the demo profile
    CORS_ORIGINS = _DEPLOY["CORS_ORIGINS"]
    TRUST_PROXY = _DEPLOY["TRUST_PROXY"]
    LOGIN_RATE_WINDOW_SECONDS = _DEPLOY["LOGIN_RATE_WINDOW_SECONDS"]
    LOGIN_ATTEMPTS_PER_IP = _DEPLOY["LOGIN_ATTEMPTS_PER_IP"]
    LOGIN_FAILURES_PER_ACCOUNT_IP = _DEPLOY["LOGIN_FAILURES_PER_ACCOUNT_IP"]
    DEMO_LOGIN_ATTEMPTS_PER_IP = _DEPLOY["DEMO_LOGIN_ATTEMPTS_PER_IP"]
    DEMO_LOGIN_WINDOW_SECONDS = _DEPLOY["DEMO_LOGIN_WINDOW_SECONDS"]
