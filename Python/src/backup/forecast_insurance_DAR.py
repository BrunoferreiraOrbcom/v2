# src/insurance_forecast.py
import os, argparse
import pandas as pd, numpy as np
from db import read_df, to_sql
from _common_cost_fc import ensure_fact_table, delete_existing, FACT_TABLE

COST = "INSURANCE"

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

def annual_recurrence(series: pd.Series, horizon: int):
    """Detects most common payment month and typical amount; forecasts that month with amount, others zero."""
    s = series.asfreq("MS").fillna(0.0)
    nonzero = s[s > 0]
    if nonzero.empty:
        # nothing observed: forecast zeros
        idx = pd.date_range(s.index[-1] + pd.offsets.MonthBegin(1), periods=horizon, freq="MS")
        z = pd.Series([0.0]*horizon, index=idx)
        return pd.DataFrame({"yhat_p10": z, "yhat_p50": z, "yhat_p90": z}), "ANNUAL_CONST"
    # month-of-year mode
    moy = nonzero.index.month
    pay_month = int(moy.mode().iloc[0])
    # typical amount = mean of nonzero
    amt = float(nonzero.mean())
    # dispersion
    sigma = float(nonzero.std(ddof=1)) if len(nonzero) > 1 else 0.0
    z10, z90 = -1.28155, 1.28155
    idx = pd.date_range(s.index[-1] + pd.offsets.MonthBegin(1), periods=horizon, freq="MS")
    p50 = pd.Series([amt if d.month == pay_month else 0.0 for d in idx], index=idx)
    p10 = np.maximum(0.0, p50 + z10*sigma)
    p90 = np.maximum(0.0, p50 + z90*sigma)
    return pd.DataFrame({"yhat_p10": p10, "yhat_p50": p50, "yhat_p90": p90}), "ANNUAL_CONST"

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--horizon", type=int, default=int(os.getenv("FC_HORIZON", "12")))
    ap.add_argument("--min-obs", type=int, default=int(os.getenv("FC_MIN_OBS", "1")))
    args = ap.parse_args()

    ensure_fact_table()
    df = read_df(SQL_PANEL)
    if df.empty:
        print("[STOP] No data."); return 0
    df["date"] = pd.to_datetime(df["year_num"].astype(str)+"-"+df["month_num"].astype(str)+"-01")

    rows=[]
    for veh, g in df.groupby("vehicle_id"):
        s = g.set_index("date")["total_amount"]
        fc, model = annual_recurrence(s, args.horizon)
        for dt, r in fc.iterrows():
            rows.append({
                "month_key": dt.year*100+dt.month, "vehicle_id": int(veh),
                "cost_type_code": COST, "horizon_m": args.horizon,
                "yhat_p10": float(round(r.yhat_p10,2)), "yhat_p50": float(round(r.yhat_p50,2)),
                "yhat_p90": float(round(r.yhat_p90,2)), "model_name": model
            })
    out = pd.DataFrame(rows)
    if out.empty: print("[STOP] Nothing to write."); return 0
    delete_existing(out["month_key"].tolist(), COST)
    print(f"[INFO] Wrote {to_sql(out, FACT_TABLE)} rows to {FACT_TABLE} ({COST})"); return 0

if __name__ == "__main__":
    raise SystemExit(main())
