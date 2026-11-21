
"""
seed_sales_mongo.py

Synchronizes sale records from MySQL into MongoDB.

Source:
    MySQL: restocker.sale

Destination:
    MongoDB: restocker_analytics.sales_analytics

Each row in the sale table represents one sale line-item.
sale_line_id (the table's primary key) is used as the unique
identifier in MongoDB to prevent duplicate documents on re-runs.

Run from the backend directory:
    python seed_sales_mongo.py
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


def fetch_sales(mysql_cfg):
    """Fetch all sale line-items from MySQL."""

    connection = pymysql.connect(
        **mysql_cfg,
        cursorclass=pymysql.cursors.DictCursor,
    )

    try:
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT
                    sale_line_id,
                    sale_id,
                    batch_id,
                    sale_date,
                    channel,
                    qty,
                    unit_price,
                    discount
                FROM sale
            """)

            sales = cursor.fetchall()

    finally:
        connection.close()

    # Convert MySQL values into MongoDB-compatible BSON values.
    for row in sales:
        for key, value in row.items():

            # Decimal values must be converted before BSON encoding.
            if isinstance(value, Decimal):
                row[key] = float(value)

            # Convert Python date values to datetime for BSON.
            elif isinstance(value, date) and not isinstance(value, datetime):
                row[key] = datetime.combine(
                    value,
                    datetime.min.time()
                )

    return sales


def sync_sales(sales, mongo_uri, database_name):
    """Upsert sale line-items into MongoDB."""

    client = MongoClient(
        mongo_uri,
        serverSelectionTimeoutMS=5000,
    )

    try:
        # Verify MongoDB connectivity.
        client.admin.command("ping")

        database = client[database_name]
        collection = database["sales_analytics"]

        # Enforce one document per sale_line_id.
        collection.create_index(
            "sale_line_id",
            unique=True,
        )

        synced_count = 0

        for row in sales:
            result = collection.update_one(
                {"sale_line_id": row["sale_line_id"]},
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

    # Step 1: Fetch sales from MySQL.
    try:
        mysql_cfg = parse_mysql_url(
            Config.SQLALCHEMY_DATABASE_URI
        )

        sales = fetch_sales(mysql_cfg)

        print(
            f"Fetched {len(sales)} sale record(s) from MySQL."
        )

    except pymysql.MySQLError as error:
        print(f"MySQL error: {error}")
        sys.exit(1)

    except Exception as error:
        print(f"Configuration or MySQL error: {error}")
        sys.exit(1)

    if not sales:
        print("No sale records found. Nothing to synchronize.")
        return

    # Step 2: Synchronize sales into MongoDB.
    try:
        synced = sync_sales(
            sales,
            Config.MONGO_URI,
            database_name,
        )

        print(
            f"Successfully synchronized {synced} "
            "sale record(s) to MongoDB."
        )

    except PyMongoError as error:
        print(f"MongoDB error: {error}")
        sys.exit(1)


if __name__ == "__main__":
    main()
