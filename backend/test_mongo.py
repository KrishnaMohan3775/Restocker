
from pymongo import MongoClient
from config import Config

try:
    client = MongoClient(Config.MONGO_URI, serverSelectionTimeoutMS=5000)

    client.admin.command("ping")

    db = client[Config.MONGO_DB_NAME]

    print("MongoDB connection successful!")
    print("Database:", db.name)

    client.close()

except Exception as error:
    print("MongoDB connection failed:")
    print(error)
