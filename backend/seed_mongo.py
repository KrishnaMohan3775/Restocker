
"""
seed_mongo.py

Synchronizes product records from MySQL into MongoDB.

MySQL source:
    restocker.product

MongoDB destination:
    restocker_analytics.product_details

Run from the backend directory:
    python seed_mongo.py
"""

import sys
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


def fetch_products(mysql_cfg):
    """Fetch all products from MySQL."""
    connection = pymysql.connect(
        **mysql_cfg,
        cursorclass=pymysql.cursors.DictCursor,
    )

    try:
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT
                    product_id,
                    name,
                    base_price,
                    unit_cost,
                    reorder_level,
                    category_id,
                    supplier_id
                FROM product
            """)

            products = cursor.fetchall()

    finally:
        connection.close()

    # Convert Decimal values into BSON-compatible floats.
    for product in products:
        for key, value in product.items():
            if isinstance(value, Decimal):
                product[key] = float(value)

    return products


def sync_products(products, mongo_uri, database_name):
    """Upsert MySQL products into MongoDB."""
    client = MongoClient(
        mongo_uri,
        serverSelectionTimeoutMS=5000,
    )

    try:
        # Verify MongoDB connectivity.
        client.admin.command("ping")

        database = client[database_name]
        collection = database["product_details"]

        # Enforce one document per product_id.
        collection.create_index(
            "product_id",
            unique=True,
        )

        synced_count = 0

        for product in products:
            result = collection.update_one(
                {"product_id": product["product_id"]},
                {"$set": product},
                upsert=True,
            )

            # Count inserted, updated, and already-existing records.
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

    # Step 1: Fetch products from MySQL.
    try:
        mysql_cfg = parse_mysql_url(
            Config.SQLALCHEMY_DATABASE_URI
        )

        products = fetch_products(mysql_cfg)

        print(
            f"Fetched {len(products)} product(s) from MySQL."
        )

    except pymysql.MySQLError as error:
        print(f"MySQL error: {error}")
        sys.exit(1)

    except Exception as error:
        print(f"Configuration or MySQL error: {error}")
        sys.exit(1)

    if not products:
        print("No products found. Nothing to synchronize.")
        return

    # Step 2: Synchronize products into MongoDB.
    try:
        synced = sync_products(
            products,
            Config.MONGO_URI,
            database_name,
        )

        print(
            f"Successfully synchronized {synced} "
            "product(s) to MongoDB."
        )

    except PyMongoError as error:
        print(f"MongoDB error: {error}")
        sys.exit(1)


if __name__ == "__main__":
    main()
