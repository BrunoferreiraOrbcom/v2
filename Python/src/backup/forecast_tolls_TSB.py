# src/forecast_tolls_tsb.py
# TOLLS forecasting with TSB (Teunter–Syntetos–Babai) for intermittent demand - MONTHLY VERSION
# Core idea: expected €/month = p_t (occurrence prob) * z_t (mean size when occurs).
# Adapted to forecast monthly aggregated tolls instead of daily.
from __future__ import annotations

import argparse
import warnings
warnings.filterwarnings("ignore", category=UserWarning)

import numpy as np
import pandas as pd

from db import read_df, to_sql
from _common_cost_fc import ensure_fact_table, delete_existing, FACT_TABLE

# ---------------- CLI ----------------
def parse_args():
    p = argparse.ArgumentParser(description="TSB intermittent forecaster for TOLLS (monthly aggregation)")
    p.add_argument("--horizon", type=int, default=6, help="Months to forecast (e.g., 6/12/24)")
    p.add_argument("--alpha-prob", type=float, default=0.15, help="TSB alpha for occurrence prob (0..1)")
    p.add_argument("--alpha-size", type=float, default=0.15, help="TSB alpha for amount when occurs (0..1)")
    p.add_argument("--from-date", type=str, default="2018-01-01")
    p.add_argument("--to-date", type=str, default=None, help="YYYY-MM-DD; default = today")
    p.add_argument("--model-version", type=str, default=None, help="Override model_version")
    return p.parse_args()

# -------------- SQL ----------------
COST_TYPE_CODE = "TOLLS"

SQL_TOLLS_HISTORY = """
SELECT d.[date], f.vehicle_id, CAST(f.amount AS DECIMAL(12,2)) AS amount
FROM dbo.fact_cost_line_daily f
JOIN dbo.dim_date d       ON d.date_id = f.date_id
JOIN dbo.dim_cost_type ct ON ct.cost_type_id = f.cost_type_id
WHERE ct.cost_type_code = 'TOLLS'
  AND f.amount IS NOT NULL
  AND d.[date] BETWEEN :from_date AND :to_date
ORDER BY f.vehicle_id, d.[date];
"""

# -------------- Helpers ----------------
def aggregate_to_monthly(events_df: pd.DataFrame) -> pd.DataFrame:
    """
    Input: (date, vehicle_id, amount) daily events.
    Output: monthly aggregated (year_month, vehicle_id, amount).
    """
    events_df = events_df.copy()
    if events_df.empty:
        return events_df
    events_df["date"] = pd.to_datetime(events_df["date"]).dt.normalize()
    events_df["year_month"] = events_df["date"].dt.to_period('M').dt.to_timestamp()
    
    monthly = (events_df.groupby(["vehicle_id", "year_month"], as_index=False)["amount"]
                        .sum())
    return monthly

def build_dense_monthly(monthly_df: pd.DataFrame) -> pd.DataFrame:
    """
    Input: (year_month, vehicle_id, amount) only on months with data.
    Output: dense monthly with zeros for missing months.
    """
    monthly_df = monthly_df.copy()
    if monthly_df.empty:
        return monthly_df
    monthly_df["year_month"] = pd.to_datetime(monthly_df["year_month"])

    frames = []
    for vid, g in monthly_df.groupby("vehicle_id"):
        g = g.sort_values("year_month")
        start = g["year_month"].min()
        end = g["year_month"].max()
        idx = pd.date_range(start, end, freq="MS")  # Month Start
        s = pd.Series(0.0, index=idx)
        monthly_sum = g.set_index("year_month")["amount"]
        s.loc[monthly_sum.index] = monthly_sum.values
        frames.append(pd.DataFrame({"year_month": s.index, "vehicle_id": int(vid), "amount": s.values}))
    return pd.concat(frames, ignore_index=True)

def tsb_fit_series(y: pd.Series, alpha_prob=0.15, alpha_size=0.15) -> tuple[float, float]:
    """
    TSB smoothing on a single vehicle's monthly series y (zeros for no event, >0 for event amount).
    Returns (p_hat, z_hat).
    """
    y = y.astype(float).values
    if len(y) == 0:
        return 0.0, 0.0

    I = (y > 0).astype(float)
    nz = np.flatnonzero(y > 0)
    if len(nz) == 0:
        return 0.0, 0.0

    # Initialize from first event
    p_hat = I[nz[0]]  # 1.0
    z_hat = y[nz[0]]

    for t in range(1, len(y)):
        p_hat = alpha_prob * I[t] + (1 - alpha_prob) * p_hat
        if y[t] > 0:
            z_hat = alpha_size * y[t] + (1 - alpha_size) * z_hat

    return float(p_hat), float(z_hat)

def enforce_monotonic(p10: float, p50: float, p90: float) -> tuple[float, float, float]:
    """Ensure p10 <= p50 <= p90 for a single forecast."""
    if p50 < p10:
        p50 = p10
    if p90 < p50:
        p90 = p50
    return p10, p50, p90

# -------------- Main ----------------
def main():
    args = parse_args()
    H = int(args.horizon)  # Months to forecast
    to_date = args.to_date or pd.Timestamp.today().strftime("%Y-%m-%d")
    model_version = args.model_version or f"tsb_monthly_v1"

    # Ensure fact table exists
    ensure_fact_table()

    # Load toll events
    ev = read_df(SQL_TOLLS_HISTORY, {"from_date": args.from_date, "to_date": to_date})
    if ev.empty:
        print("No TOLLS history found in fact_cost_line_daily.")
        return
    ev["date"] = pd.to_datetime(ev["date"]).dt.tz_localize(None)

    # Aggregate to monthly
    monthly = aggregate_to_monthly(ev[["date", "vehicle_id", "amount"]])
    if monthly.empty:
        print("Monthly aggregation produced no rows.")
        return

    # Build dense monthly (zeros on no-event months)
    dense = build_dense_monthly(monthly)
    if dense.empty:
        print("Dense monthly produced no rows.")
        return

    last_month = dense["year_month"].max()
    print(f"TSB input: vehicles={dense['vehicle_id'].nunique()} | rows={len(dense)} | last month={last_month.strftime('%Y-%m')}")

    all_rows = []

    for vid, g in dense.groupby("vehicle_id"):
        g = g.sort_values("year_month").copy()
        
        # TSB fit (flat level)
        p_hat, z_hat = tsb_fit_series(g["amount"], alpha_prob=args.alpha_prob, alpha_size=args.alpha_size)
        yhat = p_hat * z_hat  # expected €/month

        # Forecast H months ahead with uncertainty bands
        scale = (H / 6.0) ** 0.5  # widen bands with horizon (normalized to 6 months)
        
        for i in range(1, H + 1):
            future_month = last_month + pd.DateOffset(months=i)
            month_key = future_month.year * 100 + future_month.month
            
            p50 = float(yhat)
            p10 = max(0.0, p50 * (1 - 0.30 * scale))  # 30% band at baseline
            p90 = p50 * (1 + 0.30 * scale)
            
            # Enforce monotonicity
            p10, p50, p90 = enforce_monotonic(p10, p50, p90)
            
            all_rows.append({
                "month_key": month_key,
                "vehicle_id": int(vid),
                "cost_type_code": COST_TYPE_CODE,
                "horizon_m": H,
                "yhat_p10": round(p10, 2),
                "yhat_p50": round(p50, 2),
                "yhat_p90": round(p90, 2),
                "model_name": model_version
            })

    if not all_rows:
        print("Nothing to write.")
        return

    out = pd.DataFrame(all_rows)
    
    # Delete existing forecasts for these month_keys
    month_keys = out["month_key"].unique().tolist()
    delete_existing(month_keys, COST_TYPE_CODE)
    
    # Write to fact_forecast_cost_monthly
    written = to_sql(out, FACT_TABLE)
    print(f"✅ Wrote {written} TOLLS TSB monthly forecast rows | model_version={model_version}")

if __name__ == "__main__":
    main()
