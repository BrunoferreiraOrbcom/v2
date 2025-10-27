# src/forecast_fuel_monthly_GBDT.py
# Aggregate refueling events into MONTHLY series (€/month) by vehicle,
# then forecast next H months with LightGBM quantile models.
from __future__ import annotations
from datetime import timedelta
import warnings
warnings.filterwarnings("ignore", category=UserWarning)

import numpy as np
import pandas as pd
from sklearn.model_selection import TimeSeriesSplit
import lightgbm as lgb
import argparse

from db import read_df, to_sql
from _common_cost_fc import ensure_fact_table, delete_existing, FACT_TABLE

# ------------------------- CONFIG -------------------------
MIN_TRAIN_ROWS_PER_VEH = 12      # train per-vehicle model if we have >= this many usable months
BAND_FALLBACK = 0.25             # ±25% when using fallback baseline
FROM_DATE = "2018-01-01"
TO_DATE = None  # None = today

MODEL_VERSION = "fuel_lgbm_monthly_v1"
SOURCE_MODEL  = "lgbm_quantile_monthly"

def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--horizon", type=int, default=6, help="months to forecast")
    return p.parse_args()

# ------------------------- SQL ----------------------------
COST_TYPE_CODE = "FUEL"

SQL_FUEL_HISTORY = """
SELECT
  d.[date],
  f.vehicle_id,
  CAST(f.amount AS DECIMAL(12,2)) AS amount
FROM dbo.fact_cost_line_daily f
JOIN dbo.dim_date d       ON d.date_id = f.date_id
JOIN dbo.dim_cost_type ct ON ct.cost_type_id = f.cost_type_id
WHERE ct.cost_type_code = 'FUEL'
  AND f.amount IS NOT NULL
  AND d.[date] BETWEEN :from_date AND :to_date
ORDER BY f.vehicle_id, d.[date];
"""

# ------------------------- HELPERS ------------------------
def add_time_features(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["year_month"] = pd.to_datetime(df["year_month"])
    df["month"] = df["year_month"].dt.month
    df["quarter"] = df["year_month"].dt.quarter
    df["year"] = df["year_month"].dt.year
    # cyclical encoding for month
    df["month_sin"] = np.sin(2 * np.pi * df["month"] / 12)
    df["month_cos"] = np.cos(2 * np.pi * df["month"] / 12)
    return df

def add_lags_and_rolls(df: pd.DataFrame, group_col="vehicle_id", target="amount_monthly") -> pd.DataFrame:
    df = df.sort_values(["vehicle_id", "year_month"]).copy()
    g = df.groupby(group_col)[target]
    df[f"{target}_lag1"]  = g.shift(1)   # 1 month ago
    df[f"{target}_lag3"]  = g.shift(3)   # 3 months ago
    df[f"{target}_lag6"]  = g.shift(6)   # 6 months ago
    df[f"{target}_lag12"] = g.shift(12)  # 12 months ago (seasonal)
    df[f"{target}_ma3"]   = g.rolling(3).mean().reset_index(level=0, drop=True)   # 3-month MA
    df[f"{target}_ma6"]   = g.rolling(6).mean().reset_index(level=0, drop=True)   # 6-month MA
    df[f"{target}_ma12"]  = g.rolling(12).mean().reset_index(level=0, drop=True)  # 12-month MA
    return df

def train_quantile_models(dfv: pd.DataFrame, feature_cols: list[str], target="amount_monthly") -> dict[float, lgb.LGBMRegressor]:
    """Train 3 LightGBM quantile models (p10, p50, p90) for a single vehicle frame dfv."""
    dfv = dfv.dropna(subset=feature_cols + [target]).copy()
    if len(dfv) < 8:
        return {}  # too few months; caller will fallback

    tscv = TimeSeriesSplit(n_splits=min(3, len(dfv) // 3))
    splits = list(tscv.split(dfv))
    if not splits:
        cut = int(len(dfv) * 0.8)
        train_idx, val_idx = range(cut), range(cut, len(dfv))
    else:
        train_idx, val_idx = splits[-1]

    Xtr, ytr = dfv.iloc[train_idx][feature_cols], dfv.iloc[train_idx][target]
    Xva, yva = dfv.iloc[val_idx][feature_cols], dfv.iloc[val_idx][target]

    cb = [lgb.log_evaluation(0), lgb.early_stopping(50)]  # silent + early stopping
    models = {}
    for alpha in [0.1, 0.5, 0.9]:
        params = dict(
            objective="quantile",
            alpha=alpha,
            n_estimators=800,
            learning_rate=0.05,
            num_leaves=31,
            subsample=0.8,
            colsample_bytree=0.8,
            min_child_samples=5,
            verbosity=-1,
        )
        mdl = lgb.LGBMRegressor(**params)
        mdl.fit(Xtr, ytr, eval_set=[(Xva, yva)], callbacks=cb)
        models[alpha] = mdl
    return models

def roll_forward_predict(models: dict, last_rows: pd.DataFrame, horizon: int, feature_cols: list[str], target="amount_monthly") -> pd.DataFrame:
    """Iteratively predict next H months, updating lags with p50 predictions."""
    rows = []
    hist = last_rows.sort_values("year_month").copy()
    for col in feature_cols:
        if col not in hist.columns:
            hist[col] = np.nan

    last_month = pd.to_datetime(hist["year_month"].max())
    for step in range(1, horizon+1):
        # add one month at a time
        next_month = last_month + pd.DateOffset(months=step)
        next_month = next_month.to_period('M').to_timestamp()
        
        base = hist.iloc[-1:].copy()
        base["year_month"] = next_month
        base = add_time_features(base)

        X = base[feature_cols].copy()
        p50 = float(models.get(0.5).predict(X)[0]) if 0.5 in models else np.nan
        p10 = float(models.get(0.1).predict(X)[0]) if 0.1 in models else np.nan
        p90 = float(models.get(0.9).predict(X)[0]) if 0.9 in models else np.nan

        rows.append({"year_month": next_month, "p10": p10, "p50": p50, "p90": p90})

        # append synthetic row to update lags
        synth = base.copy()
        synth[target] = p50
        tmp = pd.concat([hist, synth], ignore_index=True)
        tmp = add_lags_and_rolls(tmp, target=target)
        hist = tmp

    return pd.DataFrame(rows)

def vehicle_baseline(dfv: pd.DataFrame, target="amount_monthly") -> float:
    """Fallback: recent rolling mean."""
    dfv = dfv.sort_values("year_month")
    recent = dfv.tail(12)  # last 12 months
    return float(np.nanmean(recent[target])) if len(recent) else 0.0

def enforce_monotonic(p10, p50, p90):
    """Ensure p10 <= p50 <= p90 (avoid quantile crossing). Returns corrected tuple."""
    stacked = np.array([p10, p50, p90])
    return float(stacked.min()), float(np.median(stacked)), float(stacked.max())

# ---------- MONTHLY AGGREGATION ----------
def aggregate_events_to_monthly(hist_ev: pd.DataFrame) -> pd.DataFrame:
    """
    hist_ev: rows of (date, vehicle_id, amount) where each row is a refueling 'event'.
    Returns monthly aggregated series: (year_month, vehicle_id, amount_monthly).
    """
    hist_ev = hist_ev.copy()
    hist_ev["year_month"] = pd.to_datetime(hist_ev["date"]).dt.to_period('M').dt.to_timestamp()
    
    monthly = (hist_ev.groupby(["vehicle_id", "year_month"], as_index=False)["amount"]
               .sum()
               .rename(columns={"amount": "amount_monthly"}))
    
    return monthly

# -------------------------- MAIN --------------------------
def main():
    args = parse_args()
    HORIZON_MONTHS = args.horizon
    from_date = FROM_DATE
    to_date = pd.Timestamp.today().strftime("%Y-%m-%d") if TO_DATE is None else TO_DATE

    # 1) read discrete FUEL events
    ev = read_df(SQL_FUEL_HISTORY, {"from_date": from_date, "to_date": to_date})
    if ev.empty:
        print("No FUEL history found. Load actuals into fact_cost_line_daily first.")
        return
    ev["date"] = pd.to_datetime(ev["date"]).dt.tz_localize(None)

    last_date = ev["date"].max()
    print(f"Last FUEL event date: {last_date.date()} | vehicles: {ev['vehicle_id'].nunique()} rows: {len(ev)}")

    # 2) aggregate events into monthly (€/month)
    monthly = aggregate_events_to_monthly(ev[["date", "vehicle_id", "amount"]])
    if monthly.empty:
        print("Monthly aggregation produced no rows.")
        return

    # 3) feature engineering
    df = add_time_features(monthly)
    df = add_lags_and_rolls(df, target="amount_monthly")

    # diagnostics (optional)
    print("Monthly series stats (€/month):")
    print(df["amount_monthly"].describe())

    # feature columns
    drop_cols = {"year_month", "vehicle_id", "amount_monthly"}
    feature_cols = [c for c in df.columns if c not in drop_cols]

    # 4) Ensure monthly forecast table exists
    ensure_fact_table()

    # 5) optional global model as backup
    global_models = {}
    df_global = df.dropna(subset=feature_cols + ["amount_monthly"]).copy()
    if len(df_global) >= 36:  # at least 3 years of monthly data
        print("Training global models as backup…")
        global_models = train_quantile_models(df_global, feature_cols, target="amount_monthly")

    # 6) fit per-vehicle or fallback
    all_rows = []
    last_month = pd.to_datetime(monthly["year_month"].max())
    
    for vid, dfv in df.groupby("vehicle_id"):
        dfv = dfv.sort_values("year_month").copy()

        models = {}
        if len(dfv.dropna(subset=feature_cols + ["amount_monthly"])) >= MIN_TRAIN_ROWS_PER_VEH:
            models = train_quantile_models(dfv, feature_cols, target="amount_monthly")

        used = "vehicle"
        if not models and global_models:
            models = global_models
            used = "global"

        if not models:  # fallback baseline
            base = vehicle_baseline(dfv, target="amount_monthly")
            for i in range(1, HORIZON_MONTHS + 1):
                future_month = last_month + pd.DateOffset(months=i)
                month_key = future_month.year * 100 + future_month.month
                
                p50 = base
                p10 = p50 * (1 - BAND_FALLBACK)
                p90 = p50 * (1 + BAND_FALLBACK)
                p10, p50, p90 = enforce_monotonic(p10, p50, p90)
                
                all_rows.append({
                    "month_key": month_key,
                    "vehicle_id": int(vid),
                    "cost_type_code": COST_TYPE_CODE,
                    "horizon_m": HORIZON_MONTHS,
                    "yhat_p10": round(p10, 2),
                    "yhat_p50": round(p50, 2),
                    "yhat_p90": round(p90, 2),
                    "model_name": "baseline_fallback"
                })
            print(f"VID {vid}: fallback baseline (avg €/month={base:.2f})")
            continue

        last_rows = dfv.tail(24)  # use last 24 months for prediction
        fc = roll_forward_predict(models, last_rows, HORIZON_MONTHS, feature_cols, target="amount_monthly")

        for _, r in fc.iterrows():
            p50 = r["p50"]; p10 = r["p10"]; p90 = r["p90"]
            if not np.isfinite(p50):
                base = vehicle_baseline(dfv, target="amount_monthly")
                p50 = base; p10 = base * (1 - BAND_FALLBACK); p90 = base * (1 + BAND_FALLBACK)
            
            # Enforce monotonic quantiles
            p10, p50, p90 = enforce_monotonic(p10, p50, p90)
            
            year_month = pd.to_datetime(r["year_month"])
            month_key = year_month.year * 100 + year_month.month
            
            all_rows.append({
                "month_key": month_key,
                "vehicle_id": int(vid),
                "cost_type_code": COST_TYPE_CODE,
                "horizon_m": HORIZON_MONTHS,
                "yhat_p10": round(p10, 2),
                "yhat_p50": round(p50, 2),
                "yhat_p90": round(p90, 2),
                "model_name": f"{SOURCE_MODEL}_{used}"
            })
        print(f"VID {vid}: used {used} model; wrote {HORIZON_MONTHS} months.")

    if not all_rows:
        print("Nothing to write.")
        return

    out = pd.DataFrame(all_rows)
    
    # Delete existing forecasts for these month_keys before inserting new ones
    delete_existing(out["month_key"].tolist(), COST_TYPE_CODE)
    
    written = to_sql(out, FACT_TABLE)
    print(f"✅ wrote {written} FUEL (€/month) forecast rows to {FACT_TABLE} | model={MODEL_VERSION}")

if __name__ == "__main__":
    main()
