import os
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
import pandas as pd

load_dotenv()

driver = os.getenv("SQL_DRIVER", "ODBC Driver 18 for SQL Server")
server = os.getenv("SQL_SERVER")
db = os.getenv("SQL_DATABASE")
uid = os.getenv("SQL_USERNAME")
pwd = os.getenv("SQL_PASSWORD")

conn_str = (
    f"mssql+pyodbc://{uid}:{pwd}@{server}/{db}"
    f"?driver={driver.replace(' ', '+')}"
    f"&TrustServerCertificate=yes"
)

engine = create_engine(conn_str, fast_executemany=True, pool_pre_ping=True)

with engine.connect() as con:
    # try a simple query
    df = pd.read_sql(text("SELECT TOP 5 vehicle_id, vehicle_key, Brand, Model FROM dbo.dim_vehicle ORDER BY vehicle_id"), con)
    print(df)
