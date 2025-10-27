# src/db.py
import os
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
import pandas as pd

load_dotenv()

def get_engine():
    driver = os.getenv("SQL_DRIVER", "ODBC Driver 17 for SQL Server").replace(" ", "+")
    server = os.getenv("SQL_SERVER")
    db = os.getenv("SQL_DATABASE")
    uid = os.getenv("SQL_USERNAME")
    pwd = os.getenv("SQL_PASSWORD")
    url = f"mssql+pyodbc://{uid}:{pwd}@{server}/{db}?driver={driver}&TrustServerCertificate=yes"
    return create_engine(url, fast_executemany=True, pool_pre_ping=True)

def read_df(sql: str, params: dict | None = None) -> pd.DataFrame:
    eng = get_engine()
    with eng.connect() as con:
        return pd.read_sql(text(sql), con, params=params or {})

def to_sql(df: pd.DataFrame, table: str):
    if df.empty:
        return 0
    eng = get_engine()
    with eng.begin() as con:
        df.to_sql(table, con, schema="dbo", if_exists="append", index=False)
    return len(df)
