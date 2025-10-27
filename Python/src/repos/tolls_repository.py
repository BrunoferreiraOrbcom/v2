"""
Repository for tolls data access operations.
Loads enriched tolls history with route, timing, and usage patterns.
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
class TollsDataRequest:
    """Request parameters for loading tolls history."""
    cost_type_id: int
    start_date: datetime
    end_date: datetime
    vehicle_ids: Optional[List[int]] = None


class TollsRepository:
    """Repository for tolls data operations."""

    def __init__(self, engine: Engine):
        self.engine = engine

    def resolve_tolls_cost_type_id(self, codes: List[str]) -> int:
        """
        Resolve tolls cost type ID from a list of potential codes.
        Returns the first matching cost_type_id.
        """
        codes_str = "', '".join(codes)
        query = f"""
        SELECT TOP 1 cost_type_id 
        FROM dim_cost_type 
        WHERE cost_type_code IN ('{codes_str}')
        ORDER BY cost_type_id
        """
        
        with self.engine.connect() as conn:
            result = conn.execute(text(query)).fetchone()
            if result:
                logger.info(f"Resolved tolls cost_type_id: {result[0]} from codes: {codes}")
                return result[0]
            else:
                raise ValueError(f"No cost_type_id found for codes: {codes}")

    def load_daily_tolls(self, req: TollsDataRequest) -> pd.DataFrame:
        """
        Load enriched daily tolls data with route patterns, timing, and usage flags.
        
        Returns DataFrame with columns:
        - dt, date_key, vehicle_id, amount (core)
        - day_in_month, workdays_in_month, avg_monthly_kms, car_age (calendar/usage)
        - vehicle_type, brand, model, fuel (vehicle attributes)
        - DateStart, DateEnd, PlaceStart, PlaceEnd, Service, IsPersonal (tolls-specific)
        """
        
        vehicle_filter = ""
        if req.vehicle_ids:
            vehicle_ids_str = ", ".join(map(str, req.vehicle_ids))
            vehicle_filter = f"AND f.vehicle_id IN ({vehicle_ids_str})"

        # Extended query with tolls-specific features
        query = f"""
        WITH MileageDiff AS (
            SELECT
                FleetId,
                YEAR([Data]) AS [Year],
                MONTH([Data]) AS [Month],
                IIF(Kms - LAG(Kms) OVER (PARTITION BY FleetId ORDER BY [Data]) <= 0, NULL, 
                    Kms - LAG(Kms) OVER (PARTITION BY FleetId ORDER BY [Data])) AS KmsDiff
            FROM JAT_FM_ORB_AI.dbo.FM_FLEET_MILEAGE
        ), TollsData AS (
            SELECT
                FleetId,
                DateStart,
                DateEnd,
                PlaceStart,
                PlaceEnd,
                [Service],
                IsPersonal
            FROM JAT_FM_ORB_AI.dbo.FM_TOLLS_EXPENSES
        )
        SELECT 
            d.[date] AS dt,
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
            t.DateStart,
            t.DateEnd,
            t.PlaceStart,
            t.PlaceEnd,
            t.Service,
            t.IsPersonal
        FROM fact_cost_line_daily f
        INNER JOIN dim_date d ON d.date_id = f.date_id
        INNER JOIN dim_vehicle v ON v.vehicle_id = f.vehicle_id
        LEFT JOIN TollsData t ON t.FleetId = v.vehicle_key AND CAST(t.DateStart AS DATE) = d.[date]
        WHERE f.cost_type_id = {req.cost_type_id}
            AND d.[date] >= '{req.start_date.strftime('%Y-%m-%d')}'
            AND d.[date] <= '{req.end_date.strftime('%Y-%m-%d')}'
            {vehicle_filter}
        ORDER BY d.[date], f.vehicle_id
        """

        with self.engine.connect() as conn:
            df = pd.read_sql(query, conn)
        
        if df.empty:
            logger.warning(f"No tolls data found for cost_type_id={req.cost_type_id}, "
                         f"date range {req.start_date} to {req.end_date}")
            return df

        # Convert datetime columns
        if 'dt' in df.columns:
            df['dt'] = pd.to_datetime(df['dt'])
        
        # Handle tolls-specific datetime columns
        for col in ['DateStart', 'DateEnd']:
            if col in df.columns and not df[col].isna().all():
                df[col] = pd.to_datetime(df[col], errors='coerce')

        logger.info(f"Loaded {len(df)} tolls records for {df['vehicle_id'].nunique()} vehicles, "
                   f"date range: {df['dt'].min()} to {df['dt'].max()}")
        
        # Log tolls-specific feature coverage
        if 'PlaceStart' in df.columns:
            route_coverage = (~df['PlaceStart'].isna()).mean() * 100
            logger.info(f"Route information coverage: {route_coverage:.1f}% of records")
        
        if 'IsPersonal' in df.columns:
            personal_rate = (df['IsPersonal'] == 1).mean() * 100 if not df['IsPersonal'].isna().all() else 0
            logger.info(f"Personal usage rate: {personal_rate:.1f}% of tolls")

        return df

    def upsert_tolls_forecast(self, df: pd.DataFrame, table: str, date_column: str,
                             cost_type_id: int, horizon_months: int, model_version: str) -> int:
        """
        Insert tolls forecast data with delete-then-insert pattern.
        Returns the number of rows inserted.
        """
        if df.empty:
            logger.warning("No forecast data to insert")
            return 0

        # Ensure required columns
        required_cols = ['vehicle_id', 'date_key', 'p10_amount', 'p50_amount', 'p90_amount', 'source_model']
        missing_cols = [col for col in required_cols if col not in df.columns]
        if missing_cols:
            raise ValueError(f"Missing required columns: {missing_cols}")

        # Convert date_key to date_id (YYYYMM) if needed
        df_insert = df.copy()
        if date_column == 'date_id' and 'date_key' in df_insert.columns:
            df_insert['date_id'] = df_insert['date_key'].astype(str).str[:6].astype(int)
            df_insert = df_insert.drop('date_key', axis=1)

        # Get date range for deletion
        if date_column == 'date_id':
            min_date = df_insert['date_id'].min()
            max_date = df_insert['date_id'].max()
        else:
            min_date = df_insert['date_key'].min()
            max_date = df_insert['date_key'].max()

        with self.engine.begin() as conn:
            # Delete existing forecasts in the same range
            delete_query = f"""
            DELETE FROM {table}
            WHERE cost_type_id = {cost_type_id}
                AND {date_column} >= {min_date}
                AND {date_column} <= {max_date}
                AND horizon_months = {horizon_months}
                AND model_version = '{model_version}'
            """
            delete_result = conn.execute(text(delete_query))
            deleted_count = delete_result.rowcount
            logger.info(f"Deleted {deleted_count} existing tolls forecast rows")

            # Insert new forecasts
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
                columns = list(insert_data[0].keys())
                values_placeholders = ', '.join([f":{col}" for col in columns])
                columns_str = ', '.join(columns)
                
                insert_query = f"""
                INSERT INTO {table} ({columns_str}, generated_at)
                VALUES ({values_placeholders}, SYSUTCDATETIME())
                """
                
                conn.execute(text(insert_query), insert_data)
                logger.info(f"Inserted {len(insert_data)} tolls forecast rows")

        return len(insert_data)

    def purge_forecasts(self, table: str, date_column: str, cost_type_id: int,
                       model_version: str, horizon_months: Optional[int] = None,
                       purge_from: Optional[int] = None, purge_to: Optional[int] = None) -> int:
        """
        Delete forecast records matching the specified criteria.
        Returns the number of rows deleted.
        """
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
            result = conn.execute(text(delete_query))
            deleted_count = result.rowcount
            logger.info(f"Purged {deleted_count} tolls forecast rows with conditions: {where_clause}")

        return deleted_count