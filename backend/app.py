"""
RESTOCKER Flask API.

Run from the backend directory:
    python app.py
"""

import logging
from datetime import date, datetime
from decimal import Decimal

import pymysql
from flask import Flask, jsonify, request
from flask.json.provider import DefaultJSONProvider
from flask_cors import CORS
from pymongo import MongoClient
from pymongo.errors import PyMongoError
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

import deployment

import extensions
from auth import register_auth
from config import Config
from db_utils import ApiError
from extensions import db
from routes import api
from routes_auth import auth_api, demo_auth_api
from routes_donations import donation_api
from routes_escalation import escalation_api
from routes_flags import flag_api
from routes_workflow import workflow_api
from routes_markdowns import markdown_api
from routes_ml import ml_api
from routes_reports import reports_api
from routes_sales import sales_api


class RestockerJSONProvider(DefaultJSONProvider):
    """Serialize MySQL DECIMAL as numbers and dates as ISO-8601."""

    @staticmethod
    def default(o):
        if isinstance(o, Decimal):
            return float(o)
        if isinstance(o, (datetime, date)):
            return o.isoformat()
        return DefaultJSONProvider.default(o)


def error_response(status, message, details=None):
    error = {"status": status, "message": message}
    if details:
        error["details"] = details
    return jsonify({"error": error}), status


# MySQL error numbers -> (HTTP status, client message).
# None as message = pass through the procedure's own MESSAGE_TEXT, which
# is written for clients (SIGNAL in procedures/triggers).
MYSQL_ERROR_MAP = {
    5400: (400, None),          # procedure: invalid input
    5404: (404, None),          # procedure: not found
    5409: (409, None),          # procedure: invalid state / conflict
    1644: (409, None),          # plain SIGNAL SQLSTATE '45000'
    3819: (400, "Request violates a data constraint"),
    1452: (400, "Referenced record does not exist"),
    1451: (409, "Record is referenced by other records"),
    1062: (409, "Duplicate record"),
    1406: (400, "Value too long"),
    1264: (400, "Value out of range"),
    1292: (400, "Invalid value"),
    1366: (400, "Invalid value"),
    1205: (503, "Database is busy; please retry"),
    1213: (503, "Database is busy; please retry"),
}


def mysql_error_response(app, error):
    errno = error.args[0] if error.args else None
    message = error.args[1] if len(error.args) > 1 else ""
    if errno in MYSQL_ERROR_MAP:
        status, safe = MYSQL_ERROR_MAP[errno]
        if status >= 500:
            app.logger.warning("MySQL error %s: %s", errno, message)
        return error_response(status, safe or message)
    app.logger.error("Unmapped MySQL error %s: %s", errno, message)
    return error_response(500, "Database error")


def register_error_handlers(app):
    @app.errorhandler(ApiError)
    def handle_api_error(error):
        response, status = error_response(error.status, error.message, error.details)
        if getattr(error, "retry_after", None):          # rate limiting (429)
            response.headers["Retry-After"] = str(error.retry_after)
        return response, status

    @app.errorhandler(HTTPException)
    def handle_http_error(error):
        return error_response(error.code, error.description)

    @app.errorhandler(pymysql.err.MySQLError)
    def handle_mysql_error(error):
        db.session.rollback()
        return mysql_error_response(app, error)

    @app.errorhandler(PyMongoError)
    def handle_mongo_error(error):
        # MongoDB holds auth sessions and the ML outputs: an outage is a 503, not a 500.
        app.logger.warning("MongoDB error: %s", type(error).__name__)
        return error_response(503, "Database is unavailable; please retry")

    @app.errorhandler(SQLAlchemyError)
    def handle_db_error(error):
        db.session.rollback()
        original = getattr(error, "orig", None)
        if isinstance(original, pymysql.err.MySQLError):
            return mysql_error_response(app, original)
        app.logger.exception("Database error: %s", error)
        return error_response(500, "Database error")

    @app.errorhandler(Exception)
    def handle_unexpected_error(error):
        app.logger.exception("Unhandled error: %s", error)
        return error_response(500, "Internal server error")


def verify_profile_database(app):
    """Demo profile: fail fast unless MySQL is really the configured demo database
    (no silent fallback to the operational database)."""
    expected = app.config.get("EXPECTED_MYSQL_DATABASE")
    if not expected:
        return
    with app.app_context():
        actual = db.session.execute(db.text("SELECT DATABASE()")).scalar()
        complete = actual == expected and db.session.execute(db.text(
            "SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() "
            "AND TABLE_NAME = 'demo_provenance'")).scalar() == 1
        db.session.remove()
    if actual != expected:
        raise RuntimeError(f"profile {app.config['PROFILE']!r}: connected to {actual!r}, expected {expected!r}")
    if not complete:
        raise RuntimeError(f"{actual} has no demo_provenance table: not a completed demo build (demo/build_demo_db.py)")
    app.logger.warning("RESTOCKER profile %s: MySQL database %s, auth database %s",
                       app.config["PROFILE"], actual, app.config["MONGO_AUTH_DB_NAME"])


def create_app():
    # Refuse unsafe deployments before touching any database (messages name settings, never values).
    errors, warnings = deployment.check(Config.DEPLOYMENT_SETTINGS, profile=Config.PROFILE,
                                        mysql_url=Config.SQLALCHEMY_DATABASE_URI, mongo_uri=Config.MONGO_URI,
                                        secret_key=Config.SECRET_KEY)
    if errors:
        raise RuntimeError(f"Refusing to start the {Config.DEPLOYMENT!r} deployment: " + "; ".join(errors))

    app = Flask(__name__)
    app.config.from_object(Config)
    for warning in warnings:
        app.logger.warning("deployment check: %s", warning)
    if Config.TRUST_PROXY:                              # behind Render's proxy: real client IP and scheme
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
    app.json = RestockerJSONProvider(app)
    app.json.sort_keys = False

    # MySQL
    db.init_app(app)
    verify_profile_database(app)

    # MongoDB (connects lazily; health check verifies reachability)
    extensions.mongo_client = MongoClient(
        Config.MONGO_URI,
        serverSelectionTimeoutMS=5000,
    )
    extensions.mongo_db = extensions.mongo_client[Config.MONGO_DB_NAME]

    # Only the configured frontend origin(s); bearer tokens in a header, no cookies.
    CORS(app, resources={r"/api/*": {"origins": Config.CORS_ORIGINS}}, allow_headers=["Authorization", "Content-Type"],
         methods=["GET", "POST", "PATCH", "OPTIONS"], max_age=600)

    @app.after_request
    def security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        if request.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        if Config.DEPLOYMENT != "local":
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response

    register_error_handlers(app)
    register_auth(app)          # deny-by-default auth for /api/*
    app.register_blueprint(auth_api)
    if Config.PROFILE == "demo" and Config.DEMO_QUICK_LOGIN:
        app.register_blueprint(demo_auth_api)  # demo quick-login: explicit flag AND demo profile only
    app.register_blueprint(api)
    app.register_blueprint(sales_api)
    app.register_blueprint(markdown_api)
    app.register_blueprint(donation_api)
    app.register_blueprint(flag_api)          # staff -> manager batch review flags (Phase 5.3)
    app.register_blueprint(workflow_api)      # cross-role workflow: eligibility, batch match, audit trail (Phase 5.5)
    app.register_blueprint(escalation_api)    # manager discount escalation of unaccepted offers (Phase 8)
    app.register_blueprint(reports_api)
    app.register_blueprint(ml_api)            # read-only synthetic ML predictions

    return app


app = create_app()

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    app.run(debug=Config.RESTOCKER_DEBUG)   # off unless RESTOCKER_DEBUG=true (local only)
