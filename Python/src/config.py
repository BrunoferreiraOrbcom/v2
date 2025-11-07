"""
Configuration loader for database connections and forecasting parameters.

Reads from environment variables and .env file (if present).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from dotenv import load_dotenv


load_dotenv()


@dataclass
class AppConfig:
    # PostgreSQL connection
    pg_host: str
    pg_port: int
    pg_database: str
    pg_username: str
    pg_password: str
    pg_sslmode: str = "prefer"
    schema: str = "forecast"

    # Forecast target table and parameters
    forecast_table: str = os.getenv("FORECAST_TABLE", "forecast_cost_monthly")
    model_version: str = os.getenv("MODEL_VERSION", "v1")
    source_model: str = os.getenv("SOURCE_MODEL", "ets_monthly")
    horizon_months: int = int(os.getenv("HORIZON_MONTHS", "6"))
    min_months_history: int = int(os.getenv("MIN_MONTHS_HISTORY", "12"))
    forecast_date_column: str = os.getenv("FORECAST_DATE_COLUMN", "date_id")

    # Fuel cost type identification (overrides auto-detection if set)
    fuel_cost_type_id: int | None = (
        int(os.getenv("FUEL_COST_TYPE_ID")) if os.getenv("FUEL_COST_TYPE_ID") else None
    )
    fuel_cost_type_codes: tuple[str, ...] = (
        tuple(
            code.strip().upper()
            for code in os.getenv("FUEL_COST_TYPE_CODES", "FUEL, FUEL_COST, COMBUSTIVEL").split(",")
        )
        if os.getenv("FUEL_COST_TYPE_CODES")
        else ("FUEL", "FUEL_COST", "COMBUSTIVEL")
    )

    # Tolls cost type identification (overrides auto-detection if set)
    tolls_cost_type_id: int | None = (
        int(os.getenv("TOLLS_COST_TYPE_ID")) if os.getenv("TOLLS_COST_TYPE_ID") else None
    )
    tolls_cost_type_codes: tuple[str, ...] = (
        tuple(
            code.strip().upper()
            for code in os.getenv("TOLLS_COST_TYPE_CODES", "TOLLS, TOLL, PORTAGENS").split(",")
        )
        if os.getenv("TOLLS_COST_TYPE_CODES")
        else ("TOLLS", "TOLL", "PORTAGENS")
    )

    # Maintenance cost type identification
    maint_cost_type_id: int | None = (
        int(os.getenv("MAINT_COST_TYPE_ID")) if os.getenv("MAINT_COST_TYPE_ID") else None
    )
    maint_cost_type_codes: tuple[str, ...] = (
        tuple(
            code.strip().upper()
            for code in os.getenv("MAINT_COST_TYPE_CODES", "MAINT, MANUTENCAO, MAINTENANCE").split(",")
        )
        if os.getenv("MAINT_COST_TYPE_CODES")
        else ("MAINT", "MANUTENCAO", "MAINTENANCE")
    )
    # Tolls cost type identification (overrides auto-detection if set)
    tolls_cost_type_id: int | None = (
        int(os.getenv("TOLLS_COST_TYPE_ID")) if os.getenv("TOLLS_COST_TYPE_ID") else None
    )
    tolls_cost_type_codes: tuple[str, ...] = (
        tuple(
            code.strip().upper()
            for code in os.getenv("TOLLS_COST_TYPE_CODES", "TOLLS, TOLL, PORTAGENS").split(",")
        )
        if os.getenv("TOLLS_COST_TYPE_CODES")
        else ("TOLLS", "TOLL", "PORTAGENS")
    )


def get_config(tenant_name: str | None = None) -> AppConfig:
    """
    Get application configuration.
    
    Args:
        tenant_name: Optional tenant name for multi-tenant support.
                    If provided, uses tenant-specific environment variables.
                    If None, falls back to legacy PG_* variables.
    
    Returns:
        AppConfig instance with database connection details.
    """
    if tenant_name:
        # Multi-tenant mode: use tenant-specific variables
        tenant_name = tenant_name.upper()
        prefix = f"{tenant_name}_"
        
        host = os.getenv(f"{prefix}PG_HOST")
        port = os.getenv(f"{prefix}PG_PORT", "5432")
        database = os.getenv(f"{prefix}PG_DATABASE")
        username = os.getenv(f"{prefix}PG_USERNAME")
        password = os.getenv(f"{prefix}PG_PASSWORD")
        sslmode = os.getenv(f"{prefix}PG_SSLMODE", "prefer")
        
        if not all([host, database, username, password]):
            raise ValueError(
                f"Missing configuration for tenant: {tenant_name}\n"
                f"Required: {prefix}PG_HOST, {prefix}PG_DATABASE, "
                f"{prefix}PG_USERNAME, {prefix}PG_PASSWORD"
            )
    else:
        # Legacy mode: use standard PG_* variables
        host = os.getenv("PG_HOST") or os.getenv("POSTGRES_HOST")
        port = os.getenv("PG_PORT") or os.getenv("POSTGRES_PORT", "5432")
        database = os.getenv("PG_DATABASE") or os.getenv("POSTGRES_DB")
        username = os.getenv("PG_USERNAME") or os.getenv("POSTGRES_USER")
        password = os.getenv("PG_PASSWORD") or os.getenv("POSTGRES_PASSWORD")
        sslmode = os.getenv("PG_SSLMODE", "prefer")
        
        if not all([host, database, username, password]):
            raise ValueError(
                "Missing PostgreSQL configuration. Required environment variables:\n"
                "PG_HOST (or POSTGRES_HOST), PG_DATABASE (or POSTGRES_DB),\n"
                "PG_USERNAME (or POSTGRES_USER), PG_PASSWORD (or POSTGRES_PASSWORD)\n"
                "Configure a .env file or set environment variables."
            )
    
    return AppConfig(
        pg_host=host,
        pg_port=int(port),
        pg_database=database,
        pg_username=username,
        pg_password=password,
        pg_sslmode=sslmode,
    )
