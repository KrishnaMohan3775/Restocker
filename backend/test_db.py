
from sqlalchemy import create_engine, text
from config import Config

engine = create_engine(Config.SQLALCHEMY_DATABASE_URI)

try:
    with engine.connect() as connection:
        result = connection.execute(
            text("SELECT VERSION(), DATABASE()")
        )
        print("MySQL connection successful!")
        print(result.fetchone())
except Exception as error:
    print("MySQL connection failed:")
    print(error)
