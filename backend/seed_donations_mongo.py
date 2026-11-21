
"""
seed_donations_mongo.py

Synchronizes donation records from MySQL into MongoDB.

Source:
    MySQL: restocker.donation

Destination:
    MongoDB: restocker_analytics.donation_analytics

donation_id (the table's primary key) is used as the unique
identifier in MongoDB to prevent duplicate documents on re-runs.

Run from the backend directory:
    python seed_donations_mongo.py
"""

import sys
from datetime import date, datetime
from decimal import Decimal

import pymysql
from pymongo import MongoClient
from pymongo.errors import PyMongoError
from sqlalchemy.engine.url import make_url

from config import Config


def parse_mysql_url(sa_url):
    """Extract MySQL connection details from the SQLAlchemy URL."""
    url = make_url(sa_url)

    return {
        "host": url.host or "localhost",
        "port": url.port or 3306,
        "user": url.username or "root",
        "password": url.password or "",
        "database": url.database or "restocker",
        "charset": "utf8mb4",
    }


def fetch_donations(mysql_cfg):
    """Fetch all donation records from MySQL."""

    connection = pymysql.connect(
        **mysql_cfg,
        cursorclass=pymysql.cursors.DictCursor,
    )

    try:
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT
                    donation_id,
                    batch_id,
                    ngo_id,
                    qty,
                    status,
                    offered_at,
                    pickup_by
                FROM donation
            """)

            donations = cursor.fetchall()

    finally:
        connection.close()

    # Convert MySQL values into MongoDB-compatible BSON values.
    for row in donations:
        for key, value in row.items():

            # Decimal values must be converted before BSON encoding.
            if isinstance(value, Decimal):
                row[key] = float(value)

            # Convert Python date values to datetime for BSON.
            # pickup_by is DATE in MySQL and needs this conversion.
            elif isinstance(value, date) and not isinstance(value, datetime):
                row[key] = datetime.combine(
                    value,
                    datetime.min.time()
                )

            # NULL values pass through unchanged (None is valid BSON).

    return donations


def sync_donations(donations, mongo_uri, database_name):
    """Upsert donation records into MongoDB."""

    client = MongoClient(
        mongo_uri,
        serverSelectionTimeoutMS=5000,
    )

    try:
        # Verify MongoDB connectivity.
        client.admin.command("ping")

        database = client[database_name]
        collection = database["donation_analytics"]

        # Enforce one document per donation_id.
        collection.create_index(
            "donation_id",
            unique=True,
        )

        synced_count = 0

        for row in donations:
            result = collection.update_one(
                {"donation_id": row["donation_id"]},
                {"$set": row},
                upsert=True,
            )

            if (
                result.upserted_id is not None
                or result.matched_count > 0
            ):
                synced_count += 1

        return synced_count

    finally:
        client.close()


def main():
    """Main synchronization workflow."""

    if not Config.SQLALCHEMY_DATABASE_URI:
        print("ERROR: MYSQL_URL is missing from .env")
        sys.exit(1)

    if not Config.MONGO_URI:
        print("ERROR: MONGO_URI is missing from .env")
        sys.exit(1)

    database_name = Config.MONGO_DB_NAME

    # Step 1: Fetch donations from MySQL.
    try:
        mysql_cfg = parse_mysql_url(
            Config.SQLALCHEMY_DATABASE_URI
        )

        donations = fetch_donations(mysql_cfg)

        print(
            f"Fetched {len(donations)} donation record(s) from MySQL."
        )

    except pymysql.MySQLError as error:
        print(f"MySQL error: {error}")
        sys.exit(1)

    except Exception as error:
        print(f"Configuration or MySQL error: {error}")
        sys.exit(1)

    if not donations:
        print("No donation records found. Nothing to synchronize.")
        return

    # Step 2: Synchronize donations into MongoDB.
    try:
        synced = sync_donations(
            donations,
            Config.MONGO_URI,
            database_name,
        )

        print(
            f"Successfully synchronized {synced} "
            "donation record(s) to MongoDB."
        )

    except PyMongoError as error:
        print(f"MongoDB error: {error}")
        sys.exit(1)


if __name__ == "__main__":
    main()
