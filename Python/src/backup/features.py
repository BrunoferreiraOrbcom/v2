import pandas as pd
from ..db import read_df

WIDE_SQL = """
WITH base AS (
  SELECT
    f.date_id,
    d.[date],
    f.vehicle_id,
    ct.cost_type_code,
    SUM(f.amount) AS amount
  FROM dbo.fact_cost_line_daily f
  JOIN dbo.dim_cost_type ct ON ct.cost_type_id = f.cost_type_id
  JOIN dbo.dim_date d       ON d.date_id = f.date_id
  WHERE d.[date] BETWEEN :from_date AND :to_date
  GROUP BY f.date_id, d.[date], f.vehicle_id, ct.cost_type_code
),
p AS (
  SELECT
    date_id, [date], vehicle_id,
    ISNULL([FUEL],0)      AS fuel_cost,
    ISNULL([TOLLS],0)     AS toll_cost,
    ISNULL([INSURANCE],0) AS insurance_cost,
    ISNULL([FINES],0)     AS fines_cost,
    ISNULL([MAINT],0)     AS maintenance_cost,
    ISNULL([TAXES],0)     AS taxes_cost,
    ISNULL([INSPECT],0)   AS inspections_cost,
    ISNULL([ACCIDENT],0)  AS accidents_cost
  FROM base
  PIVOT (SUM(amount) FOR cost_type_code IN
    ([FUEL],[TOLLS],[INSURANCE],[FINES],[MAINT],[TAXES],[INSPECT],[ACCIDENT])
  ) q
)
SELECT p.*, dv.vehicle_key
FROM p
JOIN dbo.dim_vehicle dv ON dv.vehicle_id = p.vehicle_id
;
"""

def build_features(from_date: str, to_date: str) -> pd.DataFrame:
    df = read_df(WIDE_SQL, {"from_date": from_date, "to_date": to_date})
    df = df.sort_values(["vehicle_id", "date"])
    # Lags e médias móveis por veículo para cada custo + drivers que tiver (ex.: km, preço combustível…)
    cost_cols = [c for c in df.columns if c.endswith("_cost")]
    for col in cost_cols:
        g = df.groupby("vehicle_id")[col]
        df[f"{col}_lag1"] = g.shift(1)
        df[f"{col}_lag7"] = g.shift(7)
        df[f"{col}_ma7"]  = g.rolling(7).mean().reset_index(level=0, drop=True)
        df[f"{col}_ma28"] = g.rolling(28).mean().reset_index(level=0, drop=True)
    # Features de calendário
    df["dow"] = pd.to_datetime(df["date"]).dt.weekday
    df["month"] = pd.to_datetime(df["date"]).dt.month
    df["is_weekend"] = df["dow"].isin([5,6]).astype(int)
    return df
