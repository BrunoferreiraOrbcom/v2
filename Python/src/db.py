"""
Database engine and session helpers for SQL Server using SQLAlchemy + pyodbc.
"""
from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from urllib.parse import quote_plus

import config
from config import AppConfig


def build_connection_string(cfg: AppConfig) -> str:
    params = {
        "DRIVER": cfg.odbc_driver,
        "SERVER": cfg.sql_server,
        "DATABASE": cfg.sql_database,
        "TrustServerCertificate": "yes" if cfg.trust_server_certificate else "no",
    }

    if cfg.sql_username and cfg.sql_password:
        params.update({"UID": cfg.sql_username, "PWD": cfg.sql_password})
    else:
        # Use Windows auth if no username/password provided
        params.update({"Trusted_Connection": "yes"})

    odbc_str = ";".join(f"{k}={v}" for k, v in params.items())
    return f"mssql+pyodbc:///?odbc_connect={quote_plus(odbc_str)}"


def get_engine(cfg: AppConfig) -> Engine:
    conn = build_connection_string(cfg)
    engine = create_engine(conn, fast_executemany=True, pool_pre_ping=True)
    return engine
