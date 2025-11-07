from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Iterable

import pandas as pd
import logging
from sqlalchemy import text
from sqlalchemy.engine import Engine


@dataclass
class FuelDataRequest:
    cost_type_id: int
    start_date: str  # ISO date
    end_date: str    # ISO date
    schema: str = "forecast"


class CostsRepository:
    def __init__(
        self,
        engine: Engine,
        schema: str = "forecast",
        forecast_table: str | None = None,
        scenario_table: str | None = None,
    ) -> None:
        self.engine = engine
        self.schema = schema
        self.forecast_table = forecast_table or "forecast_cost_monthly"
        self.scenario_table = scenario_table or "forecast_cost_monthly_scenario"
        self.logger = logging.getLogger("costs_repository")

    # ---- helpers ----
    def _get_table_columns(self, table_name: str) -> set[str]:
        """Return a set of column names for the given table in the configured schema."""
        sql = text(
            """
            SELECT COLUMN_NAME
            FROM INFORMATION_SCHEMA.COLUMNS
            WHERE TABLE_SCHEMA = :schema AND TABLE_NAME = :table
            """
        )
        with self.engine.begin() as con:
            rows = con.execute(sql, {"schema": self.schema, "table": table_name}).fetchall()
        return {str(r[0]) for r in rows}

    def resolve_fuel_cost_type_id(self, fuel_codes_upper: Iterable[str]) -> Optional[int]:
        with self.engine.begin() as con:
            codes_list = list({c.strip().upper() for c in fuel_codes_upper})
            if not codes_list:
                return None
            in_params = ",".join([f":c{i}" for i in range(len(codes_list))])
            sql_dyn = text(
                f"""
                SELECT cost_type_id
                FROM {self.schema}.dim_cost_type
                WHERE UPPER(cost_type_code) IN ({in_params})
                   OR UPPER(cost_type_name) IN ({in_params})
                ORDER BY cost_type_id
                LIMIT 1
                """
            )
            bind = {f"c{i}": v for i, v in enumerate(codes_list)}
            row = con.execute(sql_dyn, bind).fetchone()
            return int(row[0]) if row else None

    def load_daily_fuel(self, req: FuelDataRequest) -> pd.DataFrame:
        sql = text(
            f"""
             WITH mileage AS (
                SELECT
                        fleet_milage_fleet_key AS fleet_key,
                        EXTRACT(YEAR FROM fleet_milage_date)::int  AS year,
                        EXTRACT(MONTH FROM fleet_milage_date)::int AS month,
                        SUM(fleet_milage_kmsfromlast) AS total_kms
                    FROM forecast.dim_fleet_mileage
                    GROUP BY
                        fleet_milage_fleet_key,
                        EXTRACT(YEAR FROM fleet_milage_date),
                        EXTRACT(MONTH FROM fleet_milage_date)
                    ORDER BY
                        fleet_milage_fleet_key,
                        year,
                        month
                )
                SELECT d.date AS dt,
                    f.date_id AS date_key,
                    f.vehicle_id,
                    v.vehicle_key,
                    CAST(f.amount AS double precision) AS amount,
                    d.day_in_month,
                    d.workdays_in_month,
                    (
                            SELECT AVG(total_kms) 
                            FROM mileage
                            WHERE mileage.Year = d.year
                                AND mileage.Month = d.Month
                                AND mileage.fleet_key = v.vehicle_key
                    ) AS avg_monthly_kms,
                    (d.year - v.manufacture_year) car_age,
                    v.vehicle_type,
                    v.brand,
                    v.model,
                    v.Fuel
                FROM {self.schema}.fact_cost_line_daily f
                INNER JOIN {self.schema}.dim_date d ON d.date_id = f.date_id
                INNER JOIN {self.schema}.dim_vehicle v ON v.vehicle_id = f.vehicle_id
                INNER JOIN {self.schema}.dim_cost_type dim_cost_type ON f.cost_type_id = dim_cost_type.cost_type_id
            WHERE f.cost_type_id = :cost_type_id
              AND d.date BETWEEN :start_date AND :end_date
            ORDER BY d.date, f.vehicle_id
            """
        )
        with self.engine.begin() as con:
            df = pd.read_sql(sql, con, params={
                "cost_type_id": req.cost_type_id,
                "start_date": req.start_date,
                "end_date": req.end_date,
            })
        self.logger.info(
            "load_daily_fuel: rows=%s vehicles=%s dates=[%s..%s]",
            len(df),
            df["vehicle_id"].nunique() if not df.empty else 0,
            df["dt"].min() if not df.empty else None,
            df["dt"].max() if not df.empty else None,
        )
        return df

    def upsert_fuel_forecast(
        self,
        forecasts: pd.DataFrame,
        model_version: str,
        horizon_months: int,
        cost_type_id: int,
        forecast_date_column: str = "date_id",
    ) -> int:
        """
        Upsert monthly forecasts into the configured forecast table.
        forecasts must contain columns: [date_key or date_id], vehicle_id, p50_amount; p10/p90 optional.
        If forecast_date_column == 'date_id', caller should provide forecasts['date_id'] as YYYYMM.
        """
        if forecasts.empty:
            return 0

        tbl = f"{self.schema}.{self.forecast_table}"
        horizon_col = "horizon_months" if self.forecast_table.endswith("_monthly") else "horizon_days"

        df = forecasts.copy()
        df["cost_type_id"] = cost_type_id
        df["model_version"] = model_version
        if horizon_col not in df.columns:
            df[horizon_col] = int(horizon_months if horizon_col == "horizon_months" else horizon_months * 30)

        # Ensure the date column exists according to target
        if forecast_date_column != "date_key" and forecast_date_column not in df.columns:
            if "date_key" in df.columns:
                df[forecast_date_column] = df["date_key"]
                df.drop(columns=["date_key"], inplace=True)
            else:
                raise ValueError(f"Missing required date column '{forecast_date_column}' in forecasts dataframe")

        required = {forecast_date_column, "vehicle_id", "p50_amount", horizon_col, "model_version", "cost_type_id"}
        missing = required - set(df.columns)
        if missing:
            raise ValueError(f"Forecasts dataframe missing required columns: {missing}")

        # Defaults for optional columns
        for c in ["p10_amount", "p90_amount", "source_model"]:
            if c not in df.columns:
                df[c] = None

        with self.engine.begin() as con:
            min_date = int(df[forecast_date_column].min())
            max_date = int(df[forecast_date_column].max())

            del_sql = text(
                f"""
                DELETE FROM {tbl}
                WHERE cost_type_id = :cost_type_id
                  AND {horizon_col} = :horizon_val
                  AND model_version = :model_version
                  AND {forecast_date_column} BETWEEN :min_date AND :max_date
                """
            )
            con.execute(
                del_sql,
                {
                    "cost_type_id": cost_type_id,
                    "horizon_val": int(df[horizon_col].iloc[0]),
                    "model_version": model_version,
                    "min_date": min_date,
                    "max_date": max_date,
                },
            )
            self.logger.info(
                "Deleted existing rows for range [%s..%s], cost_type_id=%s, model_version=%s, horizon=%s",
                min_date,
                max_date,
                cost_type_id,
                model_version,
                int(df[horizon_col].iloc[0]),
            )

            insert_cols = [
                forecast_date_column,
                "vehicle_id",
                "cost_type_id",
                "p10_amount",
                "p50_amount",
                "p90_amount",
                horizon_col,
                "model_version",
                "source_model",
            ]
            df[insert_cols].to_sql(
                name=self.forecast_table,
                con=con,
                schema=self.schema,
                if_exists="append",
                index=False,
                method=None,
            )
            self.logger.info("Inserted %s rows into %s.%s", len(df), self.schema, self.forecast_table)

        return len(df)

    def upsert_scenario_deltas(
        self,
        deltas: pd.DataFrame,
        *,
        scenario_name: str,
        model_version: str,
        horizon_months: int,
        cost_type_id: int,
        forecast_date_column: str = "date_id",
    ) -> int:
        """
        Upsert scenario delta rows into the dedicated scenario table.
        Expects columns: date_id/date_key, vehicle_id (nullable), cost_type_id, scenario_name,
                         delta_p10, delta_p50, delta_p90, horizon_months, model_version, source_model
        """
        if deltas.empty:
            return 0

        tbl = f"{self.schema}.{self.scenario_table}"
        df = deltas.copy()

        # Discover scenario table schema to adapt to existing deployments
        cols = self._get_table_columns(self.scenario_table)

        # Ensure schema
        if forecast_date_column != "date_key" and forecast_date_column not in df.columns:
            if "date_key" in df.columns:
                df[forecast_date_column] = df["date_key"]
                df.drop(columns=["date_key"], inplace=True)
            else:
                raise ValueError(f"Missing required date column '{forecast_date_column}' in scenario deltas")

        # Fill required metadata (only keep columns that exist later)
        df["scenario_name"] = scenario_name
        df["model_version"] = model_version
        df["horizon_months"] = int(horizon_months)
        df["cost_type_id"] = int(cost_type_id)

        # Defaults for optional columns
        for c in ["delta_p10", "delta_p90", "source_model"]:
            if c not in df.columns:
                df[c] = None

        # Map delta columns to legacy schema if needed
        # If table has p50_amount (legacy), rename our delta_* to p*_amount
        if "p50_amount" in cols and "delta_p50" in df.columns:
            rename_map = {
                "delta_p10": "p10_amount",
                "delta_p50": "p50_amount",
                "delta_p90": "p90_amount",
            }
            df = df.rename(columns={k: v for k, v in rename_map.items() if k in df.columns})

        # Prepare required columns dynamically based on actual table columns
        # Minimal required expected by legacy schema: date_id, cost_type_id, p50_amount, scenario_name
        # Our newer schema includes horizon_months, model_version, vehicle_id, delta_* columns
        required_min = {forecast_date_column, "scenario_name", "cost_type_id"}
        # Determine the value column name present in the table
        value_required = None
        if {"delta_p50"}.issubset(cols):
            value_required = "delta_p50"
        elif {"p50_amount"}.issubset(cols):
            value_required = "p50_amount"
        else:
            # Pick the first matching from df
            if "delta_p50" in df.columns:
                value_required = "delta_p50"
            elif "p50_amount" in df.columns:
                value_required = "p50_amount"
        if value_required is None:
            raise ValueError("Scenario table lacks a recognized p50 column (delta_p50 or p50_amount)")

        for c in [forecast_date_column, "scenario_name", "cost_type_id", value_required]:
            if c not in df.columns:
                raise ValueError(f"Scenario deltas dataframe missing required column: {c}")

        with self.engine.begin() as con:
            min_date = int(df[forecast_date_column].min())
            max_date = int(df[forecast_date_column].max())

            # Build a deletion statement compatible with both schemas
            where_parts = ["cost_type_id = :cost_type_id", "scenario_name = :scenario_name", f"{forecast_date_column} BETWEEN :min_date AND :max_date"]
            params = {
                "cost_type_id": int(cost_type_id),
                "scenario_name": scenario_name,
                "min_date": min_date,
                "max_date": max_date,
            }
            # Only include model_version/horizon filters if those columns exist
            if "model_version" in cols:
                where_parts.append("model_version = :model_version")
                params["model_version"] = model_version
            if "horizon_months" in cols:
                where_parts.append("horizon_months = :horizon_months")
                params["horizon_months"] = int(horizon_months)

            del_sql = text(f"DELETE FROM {tbl} WHERE " + " AND ".join(where_parts))
            con.execute(del_sql, params)

            # Determine final insertable columns = intersection of df and table columns
            # Prefer to include value columns present (delta_* or p*_amount)
            candidate_cols = [
                forecast_date_column,
                "vehicle_id",
                "cost_type_id",
                "scenario_name",
                # value columns (either delta_* or p*_amount)
                "delta_p10", "delta_p50", "delta_p90",
                "p10_amount", "p50_amount", "p90_amount",
                # metadata if exists
                "horizon_months", "model_version", "source_model",
            ]
            final_cols = [c for c in candidate_cols if c in df.columns and c in cols]
            # Ensure date and keys are present
            if forecast_date_column not in final_cols:
                final_cols = [forecast_date_column] + final_cols
            if "cost_type_id" not in final_cols:
                final_cols = [forecast_date_column, "cost_type_id", "scenario_name"]

            df[final_cols].to_sql(
                name=self.scenario_table,
                con=con,
                schema=self.schema,
                if_exists="append",
                index=False,
                method=None,
            )
            self.logger.info("Inserted %s scenario rows into %s.%s (scenario=%s)", len(df), self.schema, self.scenario_table, scenario_name)

        return len(df)

    def purge_scenario(
        self,
        *,
        scenario_name: Optional[str] = None,
        model_version: Optional[str] = None,
        cost_type_id: Optional[int] = None,
        date_id_min: Optional[int] = None,
        date_id_max: Optional[int] = None,
        forecast_date_column: str = "date_id",
    ) -> int:
        tbl = f"{self.schema}.{self.scenario_table}"
        cols = self._get_table_columns(self.scenario_table)
        where = ["1=1"]
        params: dict[str, int | str] = {}
        if scenario_name is not None:
            where.append("scenario_name = :scenario_name")
            params["scenario_name"] = scenario_name
        if cost_type_id is not None:
            where.append("cost_type_id = :cost_type_id")
            params["cost_type_id"] = int(cost_type_id)
        # Only include model_version if column exists
        if model_version is not None and "model_version" in cols:
            where.append("model_version = :model_version")
            params["model_version"] = model_version
        if date_id_min is not None:
            where.append(f"{forecast_date_column} >= :min_date")
            params["min_date"] = int(date_id_min)
        if date_id_max is not None:
            where.append(f"{forecast_date_column} <= :max_date")
            params["max_date"] = int(date_id_max)

        sql = text(f"DELETE FROM {tbl} WHERE " + " AND ".join(where))
        with self.engine.begin() as con:
            res = con.execute(sql, params)
            deleted = int(res.rowcount or 0)
            self.logger.info("purge_scenario: deleted=%s filters=%s", deleted, params)
            return deleted

    def purge_forecasts(
        self,
        *,
        model_version: str | None = None,
        cost_type_id: int | None = None,
        horizon_months: int | None = None,
        date_id_min: int | None = None,
        date_id_max: int | None = None,
        forecast_date_column: str = "date_id",
    ) -> int:
        """
        Delete existing forecast rows from the configured forecast table using optional filters.
        Returns the number of rows deleted.
        """
        tbl = f"{self.schema}.{self.forecast_table}"
        horizon_col = "horizon_months" if self.forecast_table.endswith("_monthly") else "horizon_days"
        where = ["1=1"]
        params: dict[str, int | str] = {}
        if model_version is not None:
            where.append("model_version = :model_version")
            params["model_version"] = model_version
        if cost_type_id is not None:
            where.append("cost_type_id = :cost_type_id")
            params["cost_type_id"] = int(cost_type_id)
        if horizon_months is not None:
            where.append(f"{horizon_col} = :horizon_val")
            params["horizon_val"] = int(horizon_months if horizon_col == "horizon_months" else horizon_months * 30)
        if date_id_min is not None:
            where.append(f"{forecast_date_column} >= :min_date")
            params["min_date"] = int(date_id_min)
        if date_id_max is not None:
            where.append(f"{forecast_date_column} <= :max_date")
            params["max_date"] = int(date_id_max)

        sql = text(
            f"DELETE FROM {tbl} WHERE " + " AND ".join(where)
        )

        with self.engine.begin() as con:
            res = con.execute(sql, params)
            deleted = int(res.rowcount or 0)
            self.logger.info("purge_forecasts: deleted=%s with filters=%s", deleted, params)
            return deleted
