"""Shared database handles, initialized in app.create_app()."""

from flask_sqlalchemy import SQLAlchemy

# MySQL (restocker) via Flask-SQLAlchemy
db = SQLAlchemy()

# MongoDB handles, set by create_app()
mongo_client = None
mongo_db = None
