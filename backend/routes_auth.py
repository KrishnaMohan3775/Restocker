"""Login / logout / account endpoints.

There is no public registration. Managers are created only with
backend/create_manager.py; managers create STAFF and NGO accounts here.
"""

from flask import Blueprint, current_app, g, jsonify

from auth import (
    MANAGER,
    NGO,
    ROLES,
    STAFF,
    auth_db,
    create_user,
    demo_login,
    find_user,
    login,
    ngo_exists,
    public,
    public_user,
    revoke_token,
    revoke_user_sessions,
    roles,
    utcnow,
    validate_password,
)
from db_utils import ApiError, body_int, json_body
from rate_limit import check_demo_login, check_login, record_login_failure
from werkzeug.security import check_password_hash, generate_password_hash

auth_api = Blueprint("auth_api", __name__, url_prefix="/api")


@auth_api.post("/auth/login")
@public
def auth_login():
    """Body: email, password. Returns a bearer token. Rate limited per client IP and per (IP, e-mail)."""
    body = json_body()
    email = body.get("email") if isinstance(body.get("email"), str) else ""
    check_login(email)                                  # 429 before any credential check
    try:
        token, expires_at, user = login(body.get("email"), body.get("password"))
    except ApiError as error:
        if error.status == 401:
            record_login_failure(email)
        raise
    return jsonify({"data": {
        "access_token": token,
        "token_type": "Bearer",
        "expires_at": expires_at,
        "user": public_user(user),
    }})


@auth_api.post("/auth/logout")
@roles(MANAGER, STAFF, NGO)
def auth_logout():
    revoke_token(g.token)
    return jsonify({"data": {"logged_out": True}})


@auth_api.get("/auth/me")
@roles(MANAGER, STAFF, NGO)
def auth_me():
    return jsonify({"data": g.user})


@auth_api.post("/auth/change-password")
@roles(MANAGER, STAFF, NGO)
def change_password():
    """Body: current_password, new_password. Revokes all of the user's tokens."""
    body = json_body()
    database = auth_db()
    user = find_user(database, g.user["user_id"])
    current = body.get("current_password")
    if not isinstance(current, str) or not check_password_hash(user["password_hash"], current):
        raise ApiError(401, "Current password is incorrect")
    new_password = validate_password(body.get("new_password"))
    database.users.update_one({"_id": user["_id"]}, {"$set": {
        "password_hash": generate_password_hash(new_password), "updated_at": utcnow()}})
    revoke_user_sessions(database, user["_id"])
    return jsonify({"data": {"password_changed": True, "logged_out": True}})


@auth_api.post("/users")
@roles(MANAGER)
def create_account():
    """Create a STAFF or NGO account. Body: email, password, role, name, ngo_id (NGO)."""
    body = json_body()
    role = body.get("role")
    role = role.strip().upper() if isinstance(role, str) else role
    if role == MANAGER:
        raise ApiError(403, "Manager accounts can only be created with the bootstrap script")
    if role not in (STAFF, NGO):
        raise ApiError(400, "role must be STAFF or NGO")
    ngo_id = body_int(body, "ngo_id", required=False, minimum=1)
    if role == NGO and ngo_id is not None and not ngo_exists(ngo_id):
        raise ApiError(400, f"ngo_id {ngo_id} does not exist")
    user = create_user(auth_db(), body.get("email"), body.get("password"), role,
                       name=body.get("name"), ngo_id=ngo_id, created_by=g.user["email"])
    return jsonify({"data": public_user(user)}), 201


@auth_api.get("/users")
@roles(MANAGER)
def list_accounts():
    users = [public_user(u) for u in auth_db().users.find({}, {"password_hash": 0}).sort("email", 1)]
    return jsonify({"data": users, "count": len(users)})


@auth_api.patch("/users/<user_id>")
@roles(MANAGER)
def update_account(user_id):
    """Activate / deactivate an account. Body: is_active (bool).

    Deactivation revokes the user's tokens. Managers cannot deactivate
    themselves or other managers' roles through this endpoint.
    """
    body = json_body()
    is_active = body.get("is_active")
    if not isinstance(is_active, bool):
        raise ApiError(400, "is_active must be true or false")
    if set(body) - {"is_active"}:
        raise ApiError(400, "Only is_active can be changed")
    database = auth_db()
    user = find_user(database, user_id)
    if user is None:
        raise ApiError(404, "User not found")
    if str(user["_id"]) == g.user["user_id"]:
        raise ApiError(409, "You cannot change your own account status")
    database.users.update_one({"_id": user["_id"]}, {"$set": {"is_active": is_active, "updated_at": utcnow()}})
    if not is_active:
        revoke_user_sessions(database, user["_id"])
    return jsonify({"data": public_user(find_user(database, user_id))})


assert set(ROLES) == {MANAGER, STAFF, NGO}


# ---------------------------------------------------------------
# Demo auto-login (registered ONLY in the demo profile; see app.py)
# ---------------------------------------------------------------

demo_auth_api = Blueprint("demo_auth_api", __name__, url_prefix="/api")


@demo_auth_api.post("/auth/demo-login")
@public
def auth_demo_login():
    """Body: role (MANAGER | STAFF | NGO). Signs in the fixed demo account of that role without a
    password, through the normal session mechanism. Absent outside the demo profile (404)."""
    check_demo_login()                                  # 429 when a client IP sends too many
    body = json_body()
    role = body.get("role")
    token, expires_at, user = demo_login(role if isinstance(role, str) else None)
    current_app.logger.info("Demo auto-login as %s", user["role"])
    return jsonify({"data": {
        "access_token": token,
        "token_type": "Bearer",
        "expires_at": expires_at,
        "user": public_user(user),
    }})
