"""
Repository for maintenance data access operations.
Loads enriched maintenance history with event metadata (codes, suppliers, statuses).
Handles forecast storage and purge operations.
"""

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional

import pandas as pd
from sqlalchemy import Engine, text

logger = logging.getLogger(__name__)


@dataclass
class MaintenanceDataRequest:
    """Request parameters for loading maintenance history."""
    cost_type_id: int
    start_date: datetime
    end_date: datetime
    vehicle_ids: Optional[List[int]] = None


class MaintenanceRepository:
    """Repository for maintenance data operations."""

    def __init__(self, engine: Engine):
        self.engine = engine

    def resolve_maint_cost_type_id(self, codes: List[str]) -> int:
        codes_str = "', '".join(codes)
        query = f"""
        SELECT TOP 1 cost_type_id 
        FROM dim_cost_type 
        WHERE UPPER(cost_type_code) IN ('{codes_str}')
        ORDER BY cost_type_id
        """
        with self.engine.connect() as conn:
            result = conn.execute(text(query)).fetchone()
            if result:
                logger.info(f"Resolved maint cost_type_id: {result[0]} from codes: {codes}")
                return result[0]
            else:
                raise ValueError(f"No cost_type_id found for codes: {codes}")

    def load_daily_maint(self, req: MaintenanceDataRequest) -> pd.DataFrame:
        """
        Load enriched daily maintenance data with event metadata.
        Returns DataFrame with core, calendar/usage, vehicle, and event fields.
        """
        vehicle_filter = ""
        if req.vehicle_ids:
            vehicle_ids_str = ", ".join(map(str, req.vehicle_ids))
            vehicle_filter = f"AND f.vehicle_id IN ({vehicle_ids_str})"

        query = f"""
        WITH MileageDiff AS (
            SELECT
                FleetId,
                YEAR([Data]) AS [Year],
                MONTH([Data]) AS [Month],
                IIF(Kms - LAG(Kms) OVER (PARTITION BY FleetId ORDER BY [Data]) <= 0, NULL, 
                    Kms - LAG(Kms) OVER (PARTITION BY FleetId ORDER BY [Data])) AS KmsDiff
            FROM JAT_FM_ORB_AI.dbo.FM_FLEET_MILEAGE
        ), EventsData AS (
            SELECT 
                FleetId,
                evt.Code AS event_code,
                ev.Description AS event_description,
                EventDate AS event_date,
                s.Name AS supplier_name,
                stat.Code AS event_status
            FROM JAT_FM_ORB_AI.dbo.FM_EVENTS ev
            INNER JOIN JAT_FM_ORB_AI.dbo.FM_EVENT_TYPE evt 
                ON evt.ID = ev.EventTypeId
            LEFT JOIN JAT_FM_ORB_AI.dbo.FM_SUPPLIERS s 
                ON s.ID = ev.SupplierId
            LEFT JOIN JAT_FM_ORB_AI.dbo.FM_STATUS stat
                ON stat.ID = ev.StatusId
        ) 
        SELECT d.[date] AS dt,
               f.date_id AS date_key,
               f.vehicle_id,
               CAST(f.amount AS FLOAT) AS amount,
               d.day_in_month,
               d.workdays_in_month,
               (
                    SELECT AVG(KmsDiff) 
                    FROM MileageDiff
                    WHERE MileageDiff.Year = d.year
                        AND MileageDiff.Month = d.Month
                        AND MileageDiff.FleetId = v.vehicle_key
               ) AS avg_monthly_kms,
               (d.year - v.manufacture_year) AS car_age,
               v.vehicle_type,
               v.brand,
               v.model,
               v.Fuel,
               t.event_code,
               t.event_date,
               t.event_description,
               t.event_status,
               t.supplier_name
        FROM fact_cost_line_daily f
        INNER JOIN dim_date d ON d.date_id = f.date_id
        INNER JOIN dim_vehicle v ON v.vehicle_id = f.vehicle_id
        LEFT JOIN EventsData t ON t.FleetId = v.vehicle_key AND CAST(t.event_date AS DATE) = d.[date]
        WHERE f.cost_type_id = {req.cost_type_id}
            AND d.[date] >= '{req.start_date.strftime('%Y-%m-%d')}'
            AND d.[date] <= '{req.end_date.strftime('%Y-%m-%d')}'
            {vehicle_filter}
        ORDER BY d.[date], f.vehicle_id
        """

        with self.engine.connect() as conn:
            df = pd.read_sql(query, conn)

        if df.empty:
            logger.warning(
                f"No maintenance data for cost_type_id={req.cost_type_id} from {req.start_date} to {req.end_date}"
            )
            return df

        # Convert columns
        df['dt'] = pd.to_datetime(df['dt'])
        for col in ['event_date']:
            if col in df.columns:
                df[col] = pd.to_datetime(df[col], errors='coerce')

        logger.info(
            f"Loaded {len(df)} maintenance records for {df['vehicle_id'].nunique()} vehicles, "
            f"date range: {df['dt'].min()} to {df['dt'].max()}"
        )

        return df

    def upsert_maint_forecast(self, df: pd.DataFrame, table: str, date_column: str,
                              cost_type_id: int, horizon_months: int, model_version: str) -> int:
        if df.empty:
            logger.warning("No forecast data to insert")
            return 0

        required_cols = ['vehicle_id', 'date_key', 'p10_amount', 'p50_amount', 'p90_amount', 'source_model']
        missing_cols = [c for c in required_cols if c not in df.columns]
        if missing_cols:
            raise ValueError(f"Missing required columns: {missing_cols}")

        df_insert = df.copy()
        if date_column == 'date_id' and 'date_key' in df_insert.columns:
            df_insert['date_id'] = df_insert['date_key'].astype(str).str[:6].astype(int)
            df_insert = df_insert.drop('date_key', axis=1)

        if date_column == 'date_id':
            min_date = df_insert['date_id'].min()
            max_date = df_insert['date_id'].max()
        else:
            min_date = df_insert['date_key'].min()
            max_date = df_insert['date_key'].max()

        with self.engine.begin() as conn:
            delete_query = f"""
            DELETE FROM {table}
            WHERE cost_type_id = {cost_type_id}
                AND {date_column} >= {min_date}
                AND {date_column} <= {max_date}
                AND horizon_months = {horizon_months}
                AND model_version = '{model_version}'
            """
            del_res = conn.execute(text(delete_query))
            logger.info(f"Deleted {del_res.rowcount} existing maintenance forecast rows")

            insert_data = []
            for _, row in df_insert.iterrows():
                insert_data.append({
                    'vehicle_id': int(row['vehicle_id']),
                    date_column: int(row[date_column]),
                    'cost_type_id': cost_type_id,
                    'p10_amount': float(row['p10_amount']),
                    'p50_amount': float(row['p50_amount']),
                    'p90_amount': float(row['p90_amount']),
                    'horizon_months': horizon_months,
                    'model_version': model_version,
                    'source_model': str(row['source_model'])
                })

            if insert_data:
                cols = list(insert_data[0].keys())
                placeholders = ', '.join([f":{c}" for c in cols])
                cols_str = ', '.join(cols)
                insert_query = f"""
                INSERT INTO {table} ({cols_str}, generated_at)
                VALUES ({placeholders}, SYSUTCDATETIME())
                """
                conn.execute(text(insert_query), insert_data)
                logger.info(f"Inserted {len(insert_data)} maintenance forecast rows")

        return len(insert_data)

    def purge_forecasts(self, table: str, date_column: str, cost_type_id: int,
                        model_version: str, horizon_months: Optional[int] = None,
                        purge_from: Optional[int] = None, purge_to: Optional[int] = None) -> int:
        conditions = [
            f"cost_type_id = {cost_type_id}",
            f"model_version = '{model_version}'"
        ]
        if horizon_months is not None:
            conditions.append(f"horizon_months = {horizon_months}")
        if purge_from is not None:
            conditions.append(f"{date_column} >= {purge_from}")
        if purge_to is not None:
            conditions.append(f"{date_column} <= {purge_to}")

        where_clause = " AND ".join(conditions)
        delete_query = f"DELETE FROM {table} WHERE {where_clause}"

        with self.engine.begin() as conn:
            res = conn.execute(text(delete_query))
            logger.info(f"Purged {res.rowcount} maintenance forecast rows with conditions: {where_clause}")
            return res.rowcount
