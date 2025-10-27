# src/maint_forecast.py
import os, argparse
import pandas as pd, numpy as np
from sqlalchemy import text
from statsmodels.tsa.holtwinters import ExponentialSmoothing

from db import read_df, to_sql
from _common_cost_fc import ensure_fact_table, delete_existing, FACT_TABLE

COST = "MAINT"

SQL_PANEL = f"""
SELECT
  dd.year AS year_num,
  dd.month AS month_num,
  (dd.year*100 + dd.month) AS month_key,
  f.vehicle_id,
  SUM(f.amount) AS total_amount
FROM dbo.fact_cost_line_daily f
JOIN dbo.dim_date dd ON dd.date_id = f.date_id
JOIN dbo.dim_cost_type c ON c.cost_type_id = f.cost_type_id
WHERE c.cost_type_code = '{COST}' AND c.is_active = 1
GROUP BY dd.year, dd.month, f.vehicle_id
ORDER BY f.vehicle_id, dd.year, dd.month;
"""

def complete_months(g: pd.DataFrame) -> pd.Series:
    idx = pd.date_range(g["date"].min(), g["date"].max(), freq="MS")
    s = g.set_index("date")["total_amount"].reindex(idx).fillna(0.0)
    s.name = "total_amount"
    return s

def fit_ets(series: pd.Series, horizon: int):
    s = series.asfreq("MS")
    model = ExponentialSmoothing(s, trend="add", seasonal="add", seasonal_periods=12).fit(optimized=True)
    p50 = model.forecast(horizon)
    resid = (s - model.fittedvalues.reindex(s.index)).dropna()
    sigma = float(resid.std(ddof=1)) if len(resid) > 1 else 0.0
    z10, z90 = -1.28155, 1.28155
    p10 = np.maximum(0.0, p50 + z10*sigma)
    p90 = np.maximum(0.0, p50 + z90*sigma)
    return pd.DataFrame({"yhat_p10": p10, "yhat_p50": p50, "yhat_p90": p90}), "ETS(add,add,12)"

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--horizon", type=int, default=int(os.getenv("FC_HORIZON", "6")))
    ap.add_argument("--min-obs", type=int, default=int(os.getenv("FC_MIN_OBS", "6")))
    args = ap.parse_args()

    ensure_fact_table()

    df = read_df(SQL_PANEL)
    if df.empty:
        print("[STOP] No data.")
        return 0
    df["date"] = pd.to_datetime(df["year_num"].astype(str) + "-" + df["month_num"].astype(str) + "-01")

    rows = []
    for veh, g in df.groupby("vehicle_id"):
        s = complete_months(g)
        if s.notna().sum() < args.min_obs: 
            print(f"[WARN] Skip veh {veh}: only {int(s.notna().sum())} months")
            continue
        fc, model_name = fit_ets(s, args.horizon)
        for dt, r in fc.iterrows():
            rows.append({
                "month_key": dt.year*100 + dt.month,
                "vehicle_id": int(veh),
                "cost_type_code": COST,
                "horizon_m": args.horizon,
                "yhat_p10": float(round(r.yhat_p10,2)),
                "yhat_p50": float(round(r.yhat_p50,2)),
                "yhat_p90": float(round(r.yhat_p90,2)),
                "model_name": model_name
            })

    out = pd.DataFrame(rows)
    if out.empty:
        print("[STOP] Nothing to write.")
        return 0
    delete_existing(out["month_key"].tolist(), COST)
    written = to_sql(out, FACT_TABLE)
    print(f"[INFO] Wrote {written} rows to {FACT_TABLE} ({COST})")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
