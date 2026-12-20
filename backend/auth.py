"""Authentication and role-based authorization.

Storage (MongoDB, database Config.MONGO_AUTH_DB_NAME, default restocker_auth):
  users          {email (unique, lower-case), name, role, ngo_id, password_hash,
                  is_active, created_at, created_by, updated_at}
  auth_sessions  {token_hash (unique), user_id, created_at, expires_at (TTL),
                  revoked_at}

Passwords: werkzeug scrypt hashes; plaintext is never stored or logged.
Tokens: opaque random bearer tokens (secrets.token_urlsafe(32)). Only their
SHA-256 hash is stored, so a database leak does not expose usable tokens.
Each token expires (Config.AUTH_TOKEN_TTL_MINUTES) and can be revoked.

Authorization is deny-by-default: every /api endpoint must declare its
roles with @roles(...) or @public; undeclared endpoints return 403.
"""

import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone

from bson import ObjectId
from bson.errors import InvalidId
from flask import current_app, g, request
from pymongo import ASCENDING
from pymongo.errors import DuplicateKeyError
from werkzeug.security import check_password_hash, generate_password_hash

import extensions
from db_utils import ApiError, fetch_one

MANAGER, STAFF, NGO = "MANAGER", "STAFF", "NGO"
ROLES = (MANAGER, STAFF, NGO)
MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 128
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Compared against when the e-mail is unknown, so login timing does not
# reveal whether an account exists.
_DUMMY_HASH = generate_password_hash("restocker-dummy-password")
_indexes_ready = set()


# ---------------------------------------------------------------
# Storage
# ---------------------------------------------------------------

def auth_database_name():
    """The single source of the auth database name (used by auth_db() and by GET /api/health)."""
    return current_app.config["MONGO_AUTH_DB_NAME"]


def auth_db():
    name = auth_database_name()
    database = extensions.mongo_client[name]
    if name not in _indexes_ready:
        ensure_indexes(database)
        _indexes_ready.add(name)
    return database


def ensure_indexes(database):
    database.users.create_index([("email", ASCENDING)], unique=True, name="uniq_email")
    database.auth_sessions.create_index([("token_hash", ASCENDING)], unique=True, name="uniq_token_hash")
    database.auth_sessions.create_index([("user_id", ASCENDING)], name="by_user")
    # MongoDB deletes expired sessions automatically (validation does not
    # rely on this: expiry is also checked on every request).
    database.auth_sessions.create_index([("expires_at", ASCENDING)], expireAfterSeconds=0, name="ttl_expires_at")


def utcnow():
    return datetime.now(timezone.utc)


def public_user(user):
    return {
        "user_id": str(user["_id"]),
        "email": user["email"],
        "name": user.get("name"),
        "role": user["role"],
        "ngo_id": user.get("ngo_id"),
        "is_active": user.get("is_active", True),
        "created_at": user.get("created_at"),
    }


# ---------------------------------------------------------------
# Users
# ---------------------------------------------------------------

def normalize_email(value):
    if not isinstance(value, str) or not value.strip():
        raise ApiError(400, "email is required")
    email = value.strip().lower()
    if len(email) > 100 or not EMAIL_RE.match(email):
        raise ApiError(400, "email must be a valid address (max 100 characters)")
    return email


def validate_password(password):
    if not isinstance(password, str) or not password:
        raise ApiError(400, "password is required")
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise ApiError(400, f"password must be {MIN_PASSWORD_LENGTH}-{MAX_PASSWORD_LENGTH} characters")
    return password


def create_user(database, email, password, role, name=None, ngo_id=None, created_by=None):
    """Create a user. Callers decide which roles they may create."""
    email = normalize_email(email)
    validate_password(password)
    if role not in ROLES:
        raise ApiError(400, f"role must be one of: {', '.join(ROLES)}")
    if name is not None and (not isinstance(name, str) or len(name.strip()) > 100):
        raise ApiError(400, "name must be a string of at most 100 characters")
    if role == NGO:
        if ngo_id is None:
            raise ApiError(400, "ngo_id is required for NGO accounts")
    elif ngo_id is not None:
        raise ApiError(400, "ngo_id is only allowed for NGO accounts")
    now = utcnow()
    doc = {
        "email": email,
        "name": name.strip() if isinstance(name, str) else None,
        "role": role,
        "ngo_id": ngo_id,
        "password_hash": generate_password_hash(password),
        "is_active": True,
        "created_at": now,
        "updated_at": now,
        "created_by": created_by,
    }
    try:
        doc["_id"] = database.users.insert_one(doc).inserted_id
    except DuplicateKeyError:
        raise ApiError(409, "An account with this email already exists") from None
    return doc


def find_user(database, user_id):
    try:
        oid = ObjectId(user_id)
    except (InvalidId, TypeError):
        return None
    return database.users.find_one({"_id": oid})


# ---------------------------------------------------------------
# Sessions / tokens
# ---------------------------------------------------------------

def _token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def login(email, password):
    database = auth_db()
    try:
        email = normalize_email(email)
    except ApiError:
        email = None
    if not isinstance(password, str) or not password or len(password) > MAX_PASSWORD_LENGTH:
        password = None
    user = database.users.find_one({"email": email}) if email else None
    hashed = user["password_hash"] if user else _DUMMY_HASH
    valid = check_password_hash(hashed, password or "")
    if not (user and password and valid and user.get("is_active", True)):
        raise ApiError(401, "Invalid email or password")
    token, expires_at = _issue_session(database, user)
    return token, expires_at, user


def _issue_session(database, user):
    """Create a server-side session (random bearer token, stored hashed, TTL, revocable)."""
    token = secrets.token_urlsafe(32)
    now = utcnow()
    expires_at = now + timedelta(minutes=current_app.config["AUTH_TOKEN_TTL_MINUTES"])
    database.auth_sessions.insert_one({
        "token_hash": _token_hash(token),
        "user_id": user["_id"],
        "created_at": now,
        "expires_at": expires_at,
        "revoked_at": None,
    })
    return token, expires_at


# ---------------------------------------------------------------
# Demo auto-login (demo profile only)
# ---------------------------------------------------------------

# The fixed demo accounts created by demo/setup_demo_accounts.py (public identifiers, no passwords).
DEMO_ACCOUNTS = {MANAGER: "manager@restocker.demo", STAFF: "staff@restocker.demo", NGO: "ngo@restocker.demo"}
DEMO_DB_PREFIXES = ("restocker_demo", "restocker_test_demo")


def demo_login_enabled():
    """True only with the explicit RESTOCKER_DEMO_QUICK_LOGIN flag, in the demo profile, with demo/test-demo
    databases. The demo profile is verified at startup to be connected to the configured demo MySQL
    database (verify_profile_database), so a demo login can never reach the operational databases."""
    cfg = current_app.config
    return (bool(cfg.get("DEMO_QUICK_LOGIN")) and cfg.get("PROFILE") == "demo"
            and str(cfg.get("EXPECTED_MYSQL_DATABASE") or "").startswith(DEMO_DB_PREFIXES)
            and str(cfg.get("MONGO_AUTH_DB_NAME") or "").startswith(DEMO_DB_PREFIXES))


def demo_login(role):
    """Sign in as the fixed demo account of `role` without a password (demo profile only).
    Uses the normal session mechanism; the stored account must exist, be active and carry that role."""
    if not demo_login_enabled():
        raise ApiError(404, "Not found")
    if role not in DEMO_ACCOUNTS:
        raise ApiError(400, f"role must be one of: {', '.join(DEMO_ACCOUNTS)}")
    database = auth_db()
    user = database.users.find_one({"email": DEMO_ACCOUNTS[role]})
    if (not user or not user.get("is_active", True) or user.get("role") != role
            or (role == NGO and not user.get("ngo_id"))):
        raise ApiError(503, "The demo account for this role is not set up (run demo/setup_demo_accounts.py)")
    token, expires_at = _issue_session(database, user)
    return token, expires_at, user


def revoke_token(token):
    auth_db().auth_sessions.update_one(
        {"token_hash": _token_hash(token), "revoked_at": None},
        {"$set": {"revoked_at": utcnow()}},
    )


def revoke_user_sessions(database, user_id):
    database.auth_sessions.update_many(
        {"user_id": user_id, "revoked_at": None},
        {"$set": {"revoked_at": utcnow()}},
    )


def bearer_token():
    header = request.headers.get("Authorization", "")
    if not header:
        raise ApiError(401, "Authentication required")
    parts = header.split(" ")
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1] or len(parts[1]) > 200:
        raise ApiError(401, "Malformed Authorization header")
    return parts[1]


def authenticate():
    """Resolve the bearer token into g.user or raise 401."""
    token = bearer_token()
    database = auth_db()
    session = database.auth_sessions.find_one({
        "token_hash": _token_hash(token),
        "revoked_at": None,
        "expires_at": {"$gt": utcnow()},
    })
    if session is None:
        raise ApiError(401, "Invalid or expired token")
    user = database.users.find_one({"_id": session["user_id"]})
    if user is None or not user.get("is_active", True) or user.get("role") not in ROLES:
        raise ApiError(401, "Invalid or expired token")
    g.token = token
    g.user = public_user(user)
    return g.user


# ---------------------------------------------------------------
# Authorization
# ---------------------------------------------------------------

def roles(*allowed):
    """Declare which roles may call an endpoint (place under @bp.get/post)."""
    for role in allowed:
        if role not in ROLES:
            raise ValueError(f"unknown role {role}")

    def decorator(view):
        view.allowed_roles = frozenset(allowed)
        return view
    return decorator


def public(view):
    """Mark an endpoint as callable without authentication."""
    view.allowed_roles = None
    view.is_public = True
    return view


def current_user():
    return g.user


def actor_name():
    """Audit identity of the authenticated user (stored in approved_by etc.)."""
    return g.user["email"]


def register_auth(app):
    @app.before_request
    def enforce_authentication():
        if request.method == "OPTIONS" or not request.path.startswith("/api/"):
            return None
        view = app.view_functions.get(request.endpoint)
        if view is None:
            return None                      # unknown route -> normal JSON 404
        if getattr(view, "is_public", False):
            return None
        authenticate()                       # 401 if missing / invalid
        allowed = getattr(view, "allowed_roles", None)
        if not allowed:
            app.logger.error("Endpoint %s has no role declaration; denied", request.endpoint)
            raise ApiError(403, "Insufficient permissions")
        if g.user["role"] not in allowed:
            raise ApiError(403, "Insufficient permissions")
        return None


def ngo_exists(ngo_id):
    return fetch_one("SELECT ngo_id FROM ngo WHERE ngo_id = :n", n=ngo_id) is not None
