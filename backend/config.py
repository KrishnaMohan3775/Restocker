
import os
from dotenv import load_dotenv

load_dotenv()

class Config:
    SECRET_KEY = os.getenv("SECRET_KEY")

    SQLALCHEMY_DATABASE_URI = os.getenv("MYSQL_URL")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    # Drop dead pooled connections (MySQL closes idle ones after wait_timeout).
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True, "pool_recycle": 280}

    MONGO_URI = os.getenv("MONGO_URI")
    MONGO_DB_NAME = "restocker_analytics"

    # Authentication (users and login sessions live in MongoDB)
    MONGO_AUTH_DB_NAME = os.getenv("MONGO_AUTH_DB_NAME", "restocker_auth")
    AUTH_TOKEN_TTL_MINUTES = int(os.getenv("AUTH_TOKEN_TTL_MINUTES", "480"))
