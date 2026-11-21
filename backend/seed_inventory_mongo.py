
"""
seed_inventory_mongo.py

Synchronizes inventory batch records from MySQL into MongoDB.

Source:
    MySQL: restocker.inventory_batch

Destination:
    MongoDB: restocker_analytics.inventory_snapshots

Run from the backend directory:
    python seed_inventory_mongo.py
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


def fetch_inventory_batches(mysql_cfg):
    """Fetch inventory batches from MySQL."""

    connection = pymysql.connect(
        **mysql_cfg,
        cursorclass=pymysql.cursors.DictCursor,
    )

    try:
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT
                    batch_id,
                    product_id,
                    qty_received,
                    qty_remaining,
                    received_date,
                    expiry_date,
                    current_price,
                    risk_score,
                    status
                FROM inventory_batch
            """)

            batches = cursor.fetchall()

    finally:
        connection.close()

    # Convert MySQL values into MongoDB-compatible BSON values.
    for batch in batches:
        for key, value in batch.items():

            # Decimal values must be converted before BSON encoding.
            if isinstance(value, Decimal):
                batch[key] = float(value)

            # Convert Python date values to datetime.
            elif isinstance(value, date) and not isinstance(value, datetime):
                batch[key] = datetime.combine(
                    value,
                    datetime.min.time()
                )

    return batches


def sync_inventory_batches(batches, mongo_uri, database_name):
    """Upsert inventory batches into MongoDB."""

    client = MongoClient(
        mongo_uri,
        serverSelectionTimeoutMS=5000,
    )

    try:
        # Verify MongoDB connectivity.
        client.admin.command("ping")

        database = client[database_name]
        collection = database["inventory_snapshots"]

        # Enforce one document per batch_id.
        collection.create_index(
            "batch_id",
            unique=True,
        )

        synced_count = 0

        for batch in batches:
            result = collection.update_one(
                {"batch_id": batch["batch_id"]},
                {"$set": batch},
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

    # Step 1: Fetch batches from MySQL.
    try:
        mysql_cfg = parse_mysql_url(
            Config.SQLALCHEMY_DATABASE_URI
        )

        batches = fetch_inventory_batches(mysql_cfg)

        print(
            f"Fetched {len(batches)} inventory batch(es) from MySQL."
        )

    except pymysql.MySQLError as error:
        print(f"MySQL error: {error}")
        sys.exit(1)

    except Exception as error:
        print(f"Configuration or MySQL error: {error}")
        sys.exit(1)

    if not batches:
        print("No inventory batches found. Nothing to synchronize.")
        return

    # Step 2: Synchronize batches into MongoDB.
    try:
        synced = sync_inventory_batches(
            batches,
            Config.MONGO_URI,
            database_name,
        )

        print(
            f"Successfully synchronized {synced} "
            "inventory batch(es) to MongoDB."
        )

    except PyMongoError as error:
        print(f"MongoDB error: {error}")
        sys.exit(1)


if __name__ == "__main__":
    main()
