"""
Bootstrap: create a MANAGER account (the only way to create managers).

Run on the server, from the backend directory:

    python create_manager.py --email manager@example.com --name "Store Manager"

The password is read with a hidden prompt (entered twice) and is never
echoed, logged or stored in plain text. Requires MONGO_URI (and optionally
MONGO_AUTH_DB_NAME) in the environment / .env, like the API itself.
"""

import argparse
import getpass
import sys

from pymongo import MongoClient

from auth import ApiError, MANAGER, create_user, ensure_indexes
from config import Config


def main():
    parser = argparse.ArgumentParser(description="Create a RESTOCKER manager account")
    parser.add_argument("--email", required=True)
    parser.add_argument("--name", default=None)
    args = parser.parse_args()

    if not Config.MONGO_URI:
        sys.exit("ERROR: MONGO_URI is not configured")

    password = getpass.getpass("Password (min 10 characters): ")
    if password != getpass.getpass("Repeat password: "):
        sys.exit("ERROR: passwords do not match")

    client = MongoClient(Config.MONGO_URI, serverSelectionTimeoutMS=5000)
    try:
        database = client[Config.MONGO_AUTH_DB_NAME]
        ensure_indexes(database)
        user = create_user(database, args.email, password, MANAGER,
                           name=args.name, created_by="bootstrap:create_manager.py")
    except ApiError as error:
        sys.exit(f"ERROR: {error.message}")
    finally:
        client.close()
    print(f"Manager account created: {user['email']} (database {Config.MONGO_AUTH_DB_NAME})")


if __name__ == "__main__":
    main()
