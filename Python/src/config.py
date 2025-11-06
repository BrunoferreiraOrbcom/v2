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
    # SQL Server connection
    sql_server: str
    sql_database: str
    sql_username: str | None = None
    sql_password: str | None = None
    odbc_driver: str = "ODBC Driver 17 for SQL Server"
    trust_server_certificate: bool = True
    schema: str = "dbo"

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
                    If None, falls back to legacy SQL_* variables.
    
    Returns:
        AppConfig instance with database connection details.
    """
    if tenant_name:
        # Multi-tenant mode: use tenant-specific variables
        tenant_name = tenant_name.upper()
        prefix = f"{tenant_name}_"
        
        server = os.getenv(f"{prefix}SQL_SERVER")
        database = os.getenv(f"{prefix}SQL_DATABASE")
        username = os.getenv(f"{prefix}SQL_USERNAME")
        password = os.getenv(f"{prefix}SQL_PASSWORD")
        driver = os.getenv(f"{prefix}SQL_DRIVER", "ODBC Driver 17 for SQL Server")
        
        if not server or not database:
            raise ValueError(
                f"Missing configuration for tenant: {tenant_name}\n"
                f"Required: {prefix}SQL_SERVER, {prefix}SQL_DATABASE"
            )
    else:
        # Legacy mode: use standard SQL_* variables
        server = os.getenv("SQL_SERVER")
        database = os.getenv("SQL_DATABASE")
        username = os.getenv("SQL_USERNAME")
        password = os.getenv("SQL_PASSWORD")
        driver = os.getenv("SQL_ODBC_DRIVER") or os.getenv("SQL_DRIVER", "ODBC Driver 17 for SQL Server")
        
        if not server or not database:
            raise ValueError(
                "Missing SQL_SERVER or SQL_DATABASE environment variables. "
                "Configure a .env file or environment variables."
            )
    
    trust = os.getenv("SQL_TRUST_SERVER_CERTIFICATE", "true").lower() in {"1", "true", "yes"}

    return AppConfig(
        sql_server=server,
        sql_database=database,
        sql_username=username,
        sql_password=password,
        odbc_driver=driver,
        trust_server_certificate=trust,
    )
