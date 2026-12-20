"""Deployment mode, security settings and startup safety checks.

RESTOCKER_DEPLOYMENT selects how strictly the backend is configured:

  local              (default) developer machine. Loopback CORS origins by default; problems are warnings.
  presentation-demo  public demo (e.g. Render + Vercel). Requires RESTOCKER_PROFILE=demo. Demo quick-login
                     is allowed only with the explicit RESTOCKER_DEMO_QUICK_LOGIN=true flag.
  production         real operational use. Requires RESTOCKER_PROFILE=operational; demo quick-login is
                     forbidden (startup refused if the flag is set).

For every non-local deployment the backend REFUSES TO START unless: debug is off, CORS_ORIGINS lists explicit
https origins (no "*", no localhost), SECRET_KEY is strong, MySQL does not use the root account, and the
MongoDB URI carries credentials. Error messages name settings, never their values.
"""

import os
from urllib.parse import urlparse

from sqlalchemy.engine.url import make_url

DEPLOYMENTS = ("local", "presentation-demo", "production")
LOCAL_DEV_ORIGINS = ("http://127.0.0.1:5173", "http://localhost:5173", "http://127.0.0.1:5174", "http://localhost:5174")
LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1", "0.0.0.0")


def flag(value):
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _int(env, name, default):
    try:
        return max(1, int(env.get(name, default)))
    except (TypeError, ValueError):
        return default


def read_settings(env=None):
    """Deployment-related settings from the environment (values are kept in memory only)."""
    env = os.environ if env is None else env
    deployment = env.get("RESTOCKER_DEPLOYMENT", "local").strip().lower()
    origins = [o.strip().rstrip("/") for o in env.get("CORS_ORIGINS", "").split(",") if o.strip()]
    return {
        "DEPLOYMENT": deployment,
        "DEBUG": flag(env.get("RESTOCKER_DEBUG")),
        "DEMO_QUICK_LOGIN": flag(env.get("RESTOCKER_DEMO_QUICK_LOGIN")),
        "CORS_ORIGINS": origins or (list(LOCAL_DEV_ORIGINS) if deployment == "local" else []),
        "TRUST_PROXY": flag(env.get("TRUST_PROXY")),
        "MYSQL_SSL_CA": env.get("MYSQL_SSL_CA") or None,
        # Login rate limiting (per process; the deployment runs a single process).
        "LOGIN_RATE_WINDOW_SECONDS": _int(env, "LOGIN_RATE_WINDOW_SECONDS", 900),
        "LOGIN_ATTEMPTS_PER_IP": _int(env, "LOGIN_ATTEMPTS_PER_IP", 60),
        "LOGIN_FAILURES_PER_ACCOUNT_IP": _int(env, "LOGIN_FAILURES_PER_ACCOUNT_IP", 10),
        "DEMO_LOGIN_ATTEMPTS_PER_IP": _int(env, "DEMO_LOGIN_ATTEMPTS_PER_IP", 60),
        "DEMO_LOGIN_WINDOW_SECONDS": _int(env, "DEMO_LOGIN_WINDOW_SECONDS", 60),
    }


def _host(url):
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def check(settings, *, profile, mysql_url, mongo_uri, secret_key):
    """Return (errors, warnings). Errors prevent startup outside the local deployment."""
    errors, warnings = [], []
    deployment = settings["DEPLOYMENT"]
    if deployment not in DEPLOYMENTS:
        return [f"RESTOCKER_DEPLOYMENT must be one of {DEPLOYMENTS}"], []

    # Rules that hold everywhere.
    if settings["DEMO_QUICK_LOGIN"] and profile != "demo":
        errors.append("RESTOCKER_DEMO_QUICK_LOGIN requires RESTOCKER_PROFILE=demo")
    if "*" in settings["CORS_ORIGINS"]:
        errors.append("CORS_ORIGINS must list explicit origins, not '*'")
    if not mysql_url:
        errors.append("the MySQL URL is not configured (MYSQL_URL / DEMO_MYSQL_URL)")
    if not mongo_uri:
        errors.append("MONGO_URI is not configured")

    if deployment == "production":
        if profile != "operational":
            errors.append("RESTOCKER_DEPLOYMENT=production requires RESTOCKER_PROFILE=operational")
        if settings["DEMO_QUICK_LOGIN"]:
            errors.append("demo quick-login can never be enabled in the production deployment")
    if deployment == "presentation-demo" and profile != "demo":
        errors.append("RESTOCKER_DEPLOYMENT=presentation-demo requires RESTOCKER_PROFILE=demo")

    strict = []
    if settings["DEBUG"]:
        strict.append("RESTOCKER_DEBUG must be off")
    if not settings["CORS_ORIGINS"]:
        strict.append("CORS_ORIGINS must list the frontend origin(s)")
    for origin in settings["CORS_ORIGINS"]:
        if origin != "*" and (not origin.startswith("https://") or _host(origin) in LOOPBACK_HOSTS):
            strict.append("CORS_ORIGINS must contain only https origins that are not localhost")
            break
    if not secret_key or len(secret_key) < 32:
        strict.append("SECRET_KEY must be set (at least 32 characters)")
    if mysql_url:
        try:
            url = make_url(mysql_url)
            if (url.username or "").lower() == "root":
                strict.append("MySQL must use a least-privilege application account, not root")
            if not url.password:
                strict.append("the MySQL account must have a password")
        except Exception:                                   # noqa: BLE001 - never echo the URL
            strict.append("the MySQL URL cannot be parsed")
    if mongo_uri:
        parsed = urlparse(mongo_uri)
        if not parsed.username or not parsed.password:
            strict.append("MONGO_URI must authenticate (user and password, e.g. a MongoDB Atlas database user)")

    if deployment == "local":
        warnings.extend(f"{w} (required outside local development)" for w in strict)
    else:
        errors.extend(strict)
    return errors, warnings
