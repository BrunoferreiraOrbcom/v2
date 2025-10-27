# src/inspect_forecast.py
import os, argparse
import pandas as pd, numpy as np
from db import read_df, to_sql
from _common_cost_fc import ensure_fact_table, delete_existing, FACT_TABLE

COST = "INSPECT"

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

def tsb_forecast(series: pd.Series, horizon: int, alpha=0.3, beta=0.3):
    """TSB for intermittent demand. Returns p50 with simple normal intervals."""
    s = series.asfreq("MS").fillna(0.0)
    # initialize
    p = 0.5
    yhat = float(s[s>0].mean()) if (s>0).any() else 0.0
    if yhat == 0.0:
        idx = pd.date_range(s.index[-1]+pd.offsets.MonthBegin(1), periods=horizon, freq="MS")
        z = pd.Series([0.0]*horizon, index=idx)
        return pd.DataFrame({"yhat_p10": z, "yhat_p50": z, "yhat_p90": z}), "TSB(alpha=0.3,beta=0.3)"
    # one-step residuals for sigma
    preds, trues = [], []
    for v in s:
        f = p * yhat
        preds.append(f); trues.append(v)
        I = 1.0 if v>0 else 0.0
        p = alpha*I + (1-alpha)*p
        if I==1.0:
            yhat = beta*v + (1-beta)*yhat
    resid = pd.Series(trues) - pd.Series(preds)
    sigma = float(resid.std(ddof=1)) if len(resid)>1 else 0.0
    # future
    idx = pd.date_range(s.index[-1]+pd.offsets.MonthBegin(1), periods=horizon, freq="MS")
    p50 = pd.Series([p*yhat]*horizon, index=idx)
    z10,z90=-1.28155,1.28155
    p10=np.maximum(0.0, p50 + z10*sigma)
    p90=np.maximum(0.0, p50 + z90*sigma)
    return pd.DataFrame({"yhat_p10": p10,"yhat_p50": p50,"yhat_p90": p90}), "TSB(alpha=0.3,beta=0.3)"

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--horizon", type=int, default=int(os.getenv("FC_HORIZON","12")))
    args=ap.parse_args()
    ensure_fact_table()
    df=read_df(SQL_PANEL)
    if df.empty: print("[STOP] No data."); return 0
    df["date"]=pd.to_datetime(df["year_num"].astype(str)+"-"+df["month_num"].astype(str)+"-01")
    rows=[]
    for veh,g in df.groupby("vehicle_id"):
        s=g.set_index("date")["total_amount"]
        fc,model=tsb_forecast(s,args.horizon)
        for dt,r in fc.iterrows():
            rows.append({"month_key":dt.year*100+dt.month,"vehicle_id":int(veh),
            "cost_type_code":COST,"horizon_m":args.horizon,
            "yhat_p10":float(round(r.yhat_p10,2)),"yhat_p50":float(round(r.yhat_p50,2)),
            "yhat_p90":float(round(r.yhat_p90,2)),"model_name":model})
    out=pd.DataFrame(rows)
    if out.empty: print("[STOP] Nothing to write."); return 0
    delete_existing(out["month_key"].tolist(), COST)
    print(f"[INFO] Wrote {to_sql(out, FACT_TABLE)} rows to {FACT_TABLE} ({COST})"); return 0

if __name__ == "__main__":
    raise SystemExit(main())
