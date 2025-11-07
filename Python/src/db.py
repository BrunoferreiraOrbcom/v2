"""
Database engine and session helpers for PostgreSQL using SQLAlchemy + psycopg2.
"""
from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from urllib.parse import quote_plus

import config
from config import AppConfig


def build_connection_string(cfg: AppConfig) -> str:
    """
    Build PostgreSQL connection string for SQLAlchemy.
    
    Format: postgresql+psycopg2://username:password@host:port/database?sslmode=...
    """
    username = quote_plus(cfg.pg_username) if cfg.pg_username else ""
    password = quote_plus(cfg.pg_password) if cfg.pg_password else ""
    host = cfg.pg_host
    port = cfg.pg_port
    database = cfg.pg_database
    sslmode = cfg.pg_sslmode
    
    # Build base connection string
    if username and password:
        auth = f"{username}:{password}@"
    else:
        auth = ""
    
    conn_str = f"postgresql+psycopg2://{auth}{host}:{port}/{database}"
    
    # Add SSL mode if specified
    if sslmode:
        conn_str += f"?sslmode={sslmode}"
    
    return conn_str


def get_engine(cfg: AppConfig) -> Engine:
    """
    Create SQLAlchemy engine for PostgreSQL.
    
    Args:
        cfg: Application configuration with PostgreSQL connection details.
        
    Returns:
        SQLAlchemy Engine instance.
    """
    conn = build_connection_string(cfg)
    engine = create_engine(
        conn,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10
    )
    return engine
