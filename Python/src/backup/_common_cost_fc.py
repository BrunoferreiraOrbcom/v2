# src/_common_cost_fc.py
from sqlalchemy import text
from db import get_engine

FACT_TABLE = "fact_forecast_cost_monthly"

def ensure_fact_table():
    ddl = f"""
    IF NOT EXISTS (
      SELECT 1 FROM sys.tables t
      JOIN sys.schemas s ON s.schema_id = t.schema_id
      WHERE t.name = '{FACT_TABLE}' AND s.name = 'dbo'
    )
    BEGIN
      CREATE TABLE dbo.{FACT_TABLE} (
        month_key      INT           NOT NULL,
        vehicle_id     BIGINT        NOT NULL,
        cost_type_code VARCHAR(50)   NOT NULL,
        horizon_m      INT           NOT NULL,
        yhat_p10       DECIMAL(18,2) NULL,
        yhat_p50       DECIMAL(18,2) NOT NULL,
        yhat_p90       DECIMAL(18,2) NULL,
        model_name     NVARCHAR(50)  NOT NULL,
        trained_at_utc DATETIME2(0)  NOT NULL DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_{FACT_TABLE} PRIMARY KEY (month_key, vehicle_id, cost_type_code, model_name)
      );
    END
    """
    eng = get_engine()
    with eng.begin() as con:
        con.execute(text(ddl))

def delete_existing(month_keys: list[int], cost_type_code: str):
    if not month_keys:
        return
    eng = get_engine()
    keys = sorted(set(int(k) for k in month_keys))
    chunk = 500
    with eng.begin() as con:
        for i in range(0, len(keys), chunk):
            ks = keys[i:i+chunk]
            placeholders = ",".join([f":k{j}" for j in range(len(ks))])
            con.execute(
                text(f"""
                    DELETE FROM dbo.{FACT_TABLE}
                    WHERE cost_type_code = :ct AND month_key IN ({placeholders})
                """),
                {"ct": cost_type_code, **{f"k{j}": ks[j] for j in range(len(ks))}}
            )
