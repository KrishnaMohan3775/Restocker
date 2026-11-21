"""
RESTOCKER Flask API.

Run from the backend directory:
    python app.py
"""

import logging
from datetime import date, datetime
from decimal import Decimal

from flask import Flask, jsonify
from flask.json.provider import DefaultJSONProvider
from flask_cors import CORS
from pymongo import MongoClient
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import HTTPException

import extensions
from config import Config
from extensions import db
from routes import api


class RestockerJSONProvider(DefaultJSONProvider):
    """Serialize MySQL DECIMAL as numbers and dates as ISO-8601."""

    @staticmethod
    def default(o):
        if isinstance(o, Decimal):
            return float(o)
        if isinstance(o, (datetime, date)):
            return o.isoformat()
        return DefaultJSONProvider.default(o)


def error_response(status, message):
    return jsonify({"error": {"status": status, "message": message}}), status


def register_error_handlers(app):
    @app.errorhandler(HTTPException)
    def handle_http_error(error):
        return error_response(error.code, error.description)

    @app.errorhandler(SQLAlchemyError)
    def handle_db_error(error):
        app.logger.exception("Database error: %s", error)
        db.session.rollback()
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
    app.register_blueprint(api)

    return app


app = create_app()

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    app.run(debug=True)
