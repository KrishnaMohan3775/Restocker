"""
RESTOCKER Flask API.

Run from the backend directory:
    python app.py
"""

import logging
from datetime import date, datetime
from decimal import Decimal

import pymysql
from flask import Flask, jsonify
from flask.json.provider import DefaultJSONProvider
from flask_cors import CORS
from pymongo import MongoClient
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import HTTPException

import extensions
from auth import register_auth
from config import Config
from db_utils import ApiError
from extensions import db
from routes import api
from routes_auth import auth_api
from routes_donations import donation_api
from routes_markdowns import markdown_api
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
        return error_response(error.status, error.message, error.details)

    @app.errorhandler(HTTPException)
    def handle_http_error(error):
        return error_response(error.code, error.description)

    @app.errorhandler(pymysql.err.MySQLError)
    def handle_mysql_error(error):
        db.session.rollback()
        return mysql_error_response(app, error)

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


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)
    app.json = RestockerJSONProvider(app)
    app.json.sort_keys = False

    # MySQL
    db.init_app(app)

    # MongoDB (connects lazily; health check verifies reachability)
    extensions.mongo_client = MongoClient(
        Config.MONGO_URI,
        serverSelectionTimeoutMS=5000,
    )
    extensions.mongo_db = extensions.mongo_client[Config.MONGO_DB_NAME]

    CORS(app, resources={r"/api/*": {"origins": "*"}})

    register_error_handlers(app)
    register_auth(app)          # deny-by-default auth for /api/*
    app.register_blueprint(auth_api)
    app.register_blueprint(api)
    app.register_blueprint(sales_api)
    app.register_blueprint(markdown_api)
    app.register_blueprint(donation_api)
    app.register_blueprint(reports_api)

    return app


app = create_app()

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    app.run(debug=True)
