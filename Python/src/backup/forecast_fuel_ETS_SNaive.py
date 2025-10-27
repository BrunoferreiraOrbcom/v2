# src/fuel_forecast.py
import os
import argparse
import pandas as pd
import numpy as np
from sqlalchemy import text

from statsmodels.tsa.holtwinters import ExponentialSmoothing

from db import read_df, to_sql, get_engine
from _common_cost_fc import ensure_fact_table, delete_existing, FACT_TABLE

COST_TYPE_CODE = "FUEL"

SQL_PANEL = """
WITH fuel_type AS (
  SELECT cost_type_id
  FROM dbo.dim_cost_type
  WHERE cost_type_code = 'FUEL' AND is_active = 1
)
SELECT
  dd.year        AS year_num,
  dd.month       AS month_num,
  (dd.year*100 + dd.month) AS month_key,
  f.vehicle_id,
  SUM(f.amount)  AS fuel_amount_eur
FROM dbo.fact_cost_line_daily f
JOIN dbo.dim_date dd     ON dd.date_id = f.date_id
JOIN fuel_type ft        ON ft.cost_type_id = f.cost_type_id
GROUP BY dd.year, dd.month, f.vehicle_id
ORDER BY f.vehicle_id, dd.year, dd.month;
"""

def load_panel() -> pd.DataFrame:
    df = read_df(SQL_PANEL)
    print(f"[INFO] Loaded {len(df):,} rows")
    if df.empty:
        return df
    df["date"] = pd.to_datetime(df["year_num"].astype(str) + "-" + df["month_num"].astype(str) + "-01")
    return df

def complete_months(g: pd.DataFrame) -> pd.Series:
    idx = pd.date_range(g["date"].min(), g["date"].max(), freq="MS")
    s = g.set_index("date")["fuel_amount_eur"].reindex(idx).fillna(0.0)
    s.name = "fuel_amount_eur"
    return s

def smape(y_true, y_pred):
    return np.mean(200 * np.abs(y_true - y_pred) / (np.abs(y_true) + np.abs(y_pred) + 1e-8))

def seasonal_naive_forecast(series: pd.Series, horizon: int) -> pd.Series:
    m = 12
    hist = series.values
    out = []
    for h in range(1, horizon + 1):
        if len(hist) >= m:
            out.append(hist[-m + ((h - 1) % m)])
        else:
            out.append(hist[-1] if len(hist) else 0.0)
    idx = pd.date_range(series.index[-1] + pd.offsets.MonthBegin(1), periods=horizon, freq="MS")
    return pd.Series(out, index=idx)

def backtest_one_step(series: pd.Series, min_obs_bt: int) -> str:
    if len(series) < min_obs_bt:
        return "SNAIVE"
    preds_ets, preds_sn, trues = [], [], []
    for t in range(min_obs_bt, len(series)):
        train = series.iloc[:t].asfreq("MS")
        true = series.iloc[t]
        # ETS
        try:
            ets = ExponentialSmoothing(train, trend="add", seasonal="add", seasonal_periods=12).fit(optimized=True)
            p_ets = ets.forecast(1).iloc[0]
        except Exception:
            p_ets = np.nan
        # Seasonal Naive
        p_sn = seasonal_naive_forecast(train, 1).iloc[0]
        preds_ets.append(p_ets)
        preds_sn.append(p_sn)
        trues.append(true)
    trues = pd.Series(trues)
    s1 = smape(trues, pd.Series(preds_ets))
    s2 = smape(trues, pd.Series(preds_sn))
    return "ETS" if s1 < s2 else "SNAIVE"

def fit_and_forecast(series: pd.Series, horizon: int, model_choice: str, min_obs_bt: int):
    series = series.asfreq("MS")
    if model_choice.upper() == "AUTO":
        model_choice = backtest_one_step(series, min_obs_bt=min_obs_bt)
    if model_choice == "ETS":
        model = ExponentialSmoothing(series, trend="add", seasonal="add", seasonal_periods=12).fit(optimized=True)
        p50 = model.forecast(horizon)
        resid = (series - model.fittedvalues.reindex(series.index)).dropna()
        sigma = float(resid.std(ddof=1)) if len(resid) > 1 else 0.0
    else:
        p50 = seasonal_naive_forecast(series, horizon)
        resid = (series.diff(12) if len(series) > 12 else series.diff()).dropna()
        sigma = float(resid.std(ddof=1)) if len(resid) > 1 else 0.0

    z10, z90 = -1.28155, 1.28155
    p10 = np.maximum(0.0, p50 + z10 * sigma)
    p90 = np.maximum(0.0, p50 + z90 * sigma)
    out = pd.DataFrame({"yhat_p10": p10, "yhat_p50": p50, "yhat_p90": p90})
    return out, model_choice

def main():
    parser = argparse.ArgumentParser(description="Forecast FUEL (€) per vehicle×month and write to fact table.")
    parser.add_argument("--horizon", type=int, default=int(os.getenv("FUEL_FC_HORIZON", "6")))
    parser.add_argument("--min-obs", type=int, default=int(os.getenv("FUEL_MIN_OBS", "6")))
    parser.add_argument("--min-obs-bt", type=int, default=int(os.getenv("FUEL_MIN_OBS_BT", "12")))
    parser.add_argument("--model", type=str, default=os.getenv("FUEL_MODEL", "AUTO"), choices=["AUTO","ETS","SNAIVE"])
    args = parser.parse_args()

    ensure_fact_table()

    df = load_panel()
    if df.empty:
        print("[STOP] No FUEL rows found.")
        return 0

    results = []
    for veh, g in df.groupby("vehicle_id"):
        s = complete_months(g.sort_values("date"))
        if s.notna().sum() < args.min_obs:
            print(f"[WARN] Skipping vehicle {veh}: only {int(s.notna().sum())} months (min={args.min_obs})")
            continue
        fc, chosen = fit_and_forecast(s, horizon=args.horizon, model_choice=args.model, min_obs_bt=args.min_obs_bt)
        for dt, row in fc.iterrows():
            results.append({
                "month_key": dt.year * 100 + dt.month,
                "vehicle_id": int(veh),
                "cost_type_code": COST_TYPE_CODE,
                "horizon_m": int(args.horizon),
                "yhat_p10": float(round(row.yhat_p10, 2)),
                "yhat_p50": float(round(row.yhat_p50, 2)),
                "yhat_p90": float(round(row.yhat_p90, 2)),
                "model_name": chosen
            })

    out = pd.DataFrame(results, columns=[
        "month_key","vehicle_id","cost_type_code","horizon_m","yhat_p10","yhat_p50","yhat_p90","model_name"
    ])
    print(f"[INFO] Forecast rows to write: {len(out):,}")
    if out.empty:
        print("[STOP] Nothing to write.")
        return 0

    # Clear existing rows for these months to avoid PK conflicts, then append
    delete_existing(out["month_key"].unique().tolist(), COST_TYPE_CODE)
    written = to_sql(out, FACT_TABLE)
    print(f"[INFO] Wrote {written} rows to dbo.{FACT_TABLE}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
