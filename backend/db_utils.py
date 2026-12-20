"""Shared helpers for the REST API: queries, procedure calls, validation."""

from datetime import date
from decimal import Decimal, InvalidOperation

import pymysql
from flask import jsonify, request
from sqlalchemy import text

from extensions import db

MAX_LIMIT = 200


class ApiError(Exception):
    """An error with a safe, client-facing message."""

    def __init__(self, status, message, details=None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.details = details


# ---------------------------------------------------------------
# Queries
# ---------------------------------------------------------------

def fetch_all(sql, **params):
    result = db.session.execute(text(sql), params)
    return [dict(row) for row in result.mappings()]


def fetch_one(sql, **params):
    row = db.session.execute(text(sql), params).mappings().first()
    return dict(row) if row else None


def fetch_scalar(sql, **params):
    return db.session.execute(text(sql), params).scalar()


def call_procedure(name, *args):
    """CALL a stored procedure on its own connection and return its first
    result set as a list of dicts.

    The procedures manage their own transactions (START TRANSACTION /
    COMMIT / ROLLBACK), so they run on a dedicated connection with no
    open transaction. A final COMMIT covers procedures that do not commit
    themselves. MySQL errors propagate to the central error handler.

    The request's ORM session is ended first: under REPEATABLE READ an
    open session transaction would keep an old snapshot and not see the
    procedure's committed changes in follow-up reads.
    """
    db.session.rollback()
    conn = db.engine.raw_connection()
    try:
        cur = conn.cursor(pymysql.cursors.DictCursor)
        # Phase 5.5: the acting user for the workflow_event triggers, on THIS connection only.
        cur.execute(SET_ACTOR, current_actor())
        placeholders = ", ".join(["%s"] * len(args))
        cur.execute(f"CALL {name}({placeholders})", args)
        rows = list(cur.fetchall()) if cur.description else []
        while cur.nextset():
            pass
        cur.execute("SELECT ROW_COUNT() AS affected")
        affected = cur.fetchone()["affected"]
        conn.commit()
        return rows, affected
    except Exception:
        conn.rollback()
        raise
    finally:
        _release(conn)


# Session variables read by the workflow_event triggers (db/migrations/phase5_5_001_workflow_events.sql).
SET_ACTOR = "SET @restocker_actor_user_id = %s, @restocker_actor_email = %s, @restocker_actor_role = %s"
CLEAR_ACTOR = "SET @restocker_actor_user_id = NULL, @restocker_actor_email = NULL, @restocker_actor_role = NULL"
ACTOR_ROLES = ("MANAGER", "STAFF", "NGO")


def current_actor():
    """(user_id, email, role) of the authenticated request user, or (None, None, None)
    outside a request (recorded as SYSTEM by the triggers)."""
    from flask import g, has_request_context
    user = getattr(g, "user", None) if has_request_context() else None
    if not user or user.get("role") not in ACTOR_ROLES:
        return (None, None, None)
    return (user.get("user_id"), user.get("email"), user["role"])


def _release(conn):
    """Clear the actor variables before the pooled connection is reused. A connection whose
    variables cannot be cleared is discarded (invalidated) instead of returned to the pool, so
    an actor can never leak into another request; the original error, if any, is preserved."""
    try:
        conn.cursor().execute(CLEAR_ACTOR)
    except Exception:
        conn.invalidate()
    finally:
        conn.close()


# ---------------------------------------------------------------
# Responses
# ---------------------------------------------------------------

def list_response(rows, total=None, limit=None, offset=None):
    body = {"data": rows, "count": len(rows)}
    if limit is not None:
        body["pagination"] = {"limit": limit, "offset": offset, "total": total}
    return jsonify(body)


def paginate(base_sql, order_by, params):
    """Run base_sql with optional ?limit=&offset= pagination.

    Without ?limit all rows are returned (existing behavior).
    """
    limit = query_int("limit", minimum=1, maximum=MAX_LIMIT)
    offset = query_int("offset", minimum=0)
    if limit is None:
        if offset is not None:
            raise ApiError(400, "offset requires limit")
        return list_response(fetch_all(f"{base_sql} ORDER BY {order_by}", **params))
    offset = offset or 0
    total = fetch_scalar(f"SELECT COUNT(*) FROM ({base_sql}) AS counted", **params)
    rows = fetch_all(f"{base_sql} ORDER BY {order_by} LIMIT :_limit OFFSET :_offset",
                     **params, _limit=limit, _offset=offset)
    return list_response(rows, total=total, limit=limit, offset=offset)


# ---------------------------------------------------------------
# Validation
# ---------------------------------------------------------------

def _to_int(value, name, minimum=None, maximum=None):
    if isinstance(value, bool):
        raise ApiError(400, f"{name} must be an integer")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ApiError(400, f"{name} must be an integer") from None
    if isinstance(value, float) and value != number:
        raise ApiError(400, f"{name} must be an integer")
    if minimum is not None and number < minimum:
        raise ApiError(400, f"{name} must be >= {minimum}")
    if maximum is not None and number > maximum:
        raise ApiError(400, f"{name} must be <= {maximum}")
    return number


def query_int(name, minimum=None, maximum=None):
    raw = request.args.get(name)
    if raw is None or raw == "":
        return None
    return _to_int(raw, name, minimum, maximum)


def query_choice(name, choices):
    raw = request.args.get(name)
    if raw is None or raw == "":
        return None
    value = raw.upper()
    if value not in choices:
        raise ApiError(400, f"{name} must be one of: {', '.join(choices)}")
    return value


def query_date(name):
    raw = request.args.get(name)
    if raw is None or raw == "":
        return None
    return _to_date(raw, name)


def json_body():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise ApiError(400, "Request body must be a JSON object")
    return body


def body_int(body, name, required=True, minimum=None, maximum=None):
    if body.get(name) is None:
        if required:
            raise ApiError(400, f"{name} is required")
        return None
    return _to_int(body[name], name, minimum, maximum)


def body_decimal(body, name, required=True, minimum=None, maximum=None):
    if body.get(name) is None:
        if required:
            raise ApiError(400, f"{name} is required")
        return None
    value = body[name]
    if isinstance(value, bool):
        raise ApiError(400, f"{name} must be a number")
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise ApiError(400, f"{name} must be a number") from None
    if not number.is_finite():
        raise ApiError(400, f"{name} must be a number")
    if minimum is not None and number < minimum:
        raise ApiError(400, f"{name} must be >= {minimum}")
    if maximum is not None and number > maximum:
        raise ApiError(400, f"{name} must be <= {maximum}")
    return number


def body_str(body, name, required=True, max_length=255):
    value = body.get(name)
    if value is None or (isinstance(value, str) and value.strip() == ""):
        if required:
            raise ApiError(400, f"{name} is required")
        return None
    if not isinstance(value, str):
        raise ApiError(400, f"{name} must be a string")
    value = value.strip()
    if len(value) > max_length:
        raise ApiError(400, f"{name} must be at most {max_length} characters")
    return value


def body_choice(body, name, choices, required=True):
    value = body_str(body, name, required=required, max_length=50)
    if value is None:
        return None
    value = value.upper()
    if value not in choices:
        raise ApiError(400, f"{name} must be one of: {', '.join(choices)}")
    return value


def body_date(body, name, required=True):
    if body.get(name) is None:
        if required:
            raise ApiError(400, f"{name} is required")
        return None
    return _to_date(body[name], name)


def _to_date(value, name):
    if not isinstance(value, str):
        raise ApiError(400, f"{name} must be a date (YYYY-MM-DD)")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ApiError(400, f"{name} must be a date (YYYY-MM-DD)") from None


def require_found(row, message):
    if row is None:
        raise ApiError(404, message)
    return row
