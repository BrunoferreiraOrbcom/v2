import os, argparse, math
import pandas as pd, numpy as np
from db import read_df, to_sql
from _common_cost_fc import ensure_fact_table, delete_existing, FACT_TABLE
from scipy.stats import norm

COST = "ACCIDENT"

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

def fit_month_probs(s: pd.Series, alpha: float = 0.5):
    """
    Estimate month-of-year accident probability per vehicle with Laplace smoothing.
    s: monthly series indexed by Timestamp (MS), values = monthly accident € (0 means no accident)
    Returns: dict {month -> p_m}, and number of seasons (years seen)
    """
    s = s.asfreq("MS").fillna(0.0)
    if s.empty:
        return {m: 0.0 for m in range(1,13)}, 0

    # years of coverage (approx)
    n_years = max(1, round(len(s) / 12))

    counts = {m: 0 for m in range(1,13)}
    for ts, val in s.items():
        if val > 0:
            counts[ts.month] += 1

    p = {}
    # Laplace smoothing: (count + alpha) / (n_years + 12*alpha)
    denom = n_years + 12*alpha
    for m in range(1,13):
        p[m] = (counts[m] + alpha) / denom
    return p, n_years

def fit_lognormal(amounts: pd.Series):
    """
    Fit lognormal to positive accident amounts; returns (mu, sigma) of log(amount).
    If not enough points, fallback to a conservative sigma.
    """
    x = np.array([v for v in amounts if v > 0], dtype=float)
    if x.size == 0:
        return None  # no accidents observed
    if x.size == 1:
        mu = math.log(max(1e-6, x[0]))
        sigma = 0.25  # small dispersion fallback
        return (mu, sigma)
    logs = np.log(np.clip(x, 1e-6, None))
    mu = float(np.mean(logs))
    sigma = float(np.std(logs, ddof=1))
    # guardrails
    if not np.isfinite(sigma) or sigma < 1e-6:
        sigma = 0.25
    return (mu, sigma)

def ziln_quantiles_for_month(p_m: float, mu_sigma, tau_list):
    """
    Zero-Inflated LogNormal quantiles for a given month’s accident probability p_m.
    For quantile τ:
        if τ <= (1-p): qτ = 0
        else qτ = exp( mu + sigma * Φ^{-1}( (τ - (1-p)) / p ) )
    """
    if mu_sigma is None or p_m <= 0.0:
        return {tau: 0.0 for tau in tau_list}
    mu, sigma = mu_sigma
    out = {}
    for tau in tau_list:
        if tau <= (1.0 - p_m):
            out[tau] = 0.0
        else:
            u = (tau - (1.0 - p_m)) / p_m
            z = norm.ppf(np.clip(u, 1e-9, 1 - 1e-9))
            out[tau] = float(np.exp(mu + sigma * z))
    return out

def forecast_vehicle(s: pd.Series, horizon: int):
    """
    s: monthly accident € series per vehicle (index = MS Timestamp)
    Returns DataFrame with yhat_p10/p50/p90 for next horizon months using ZILN(month-of-year).
    """
    s = s.asfreq("MS").fillna(0.0)
    if s.empty:
        idx = pd.date_range(pd.Timestamp.today().to_period("M").to_timestamp("MS") + pd.offsets.MonthBegin(1),
                            periods=horizon, freq="MS")
        z = pd.DataFrame({"yhat_p10": 0.0, "yhat_p50": 0.0, "yhat_p90": 0.0}, index=idx)
        return z, "ZILN(MoY)"
    # Fit components
    p_by_month, _ = fit_month_probs(s, alpha=0.5)
    mu_sigma = fit_lognormal(s[s > 0.0])

    # Future index
    start = s.index[-1] + pd.offsets.MonthBegin(1)
    idx = pd.date_range(start, periods=horizon, freq="MS")

    rows = []
    for d in idx:
        p_m = p_by_month.get(d.month, 0.0)
        qs = ziln_quantiles_for_month(p_m, mu_sigma, tau_list=[0.10, 0.50, 0.90])
        rows.append([qs[0.10], qs[0.50], qs[0.90]])

    out = pd.DataFrame(rows, index=idx, columns=["yhat_p10", "yhat_p50", "yhat_p90"])
    # non-negativity guard
    out = out.clip(lower=0.0)
    return out, "ZILN(MoY)"

def main():
    ap = argparse.ArgumentParser(description="ACCIDENT forecast using Zero-Inflated Lognormal with MoY probabilities.")
    ap.add_argument("--horizon", type=int, default=int(os.getenv("FC_HORIZON", "12")))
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
        s = g.set_index("date")["total_amount"]
        if s.notna().sum() < args.min_obs:
            print(f"[WARN] Skipping vehicle {veh}: only {int(s.notna().sum())} months (min={args.min_obs})")
            continue
        fc, model_name = forecast_vehicle(s, args.horizon)
        for dt, r in fc.iterrows():
            rows.append({
                "month_key": dt.year * 100 + dt.month,
                "vehicle_id": int(veh),
                "cost_type_code": COST,
                "horizon_m": int(args.horizon),
                "yhat_p10": float(round(r.yhat_p10, 2)),
                "yhat_p50": float(round(r.yhat_p50, 2)),
                "yhat_p90": float(round(r.yhat_p90, 2)),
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
    # Requires scipy for norm.ppf. If you prefer no scipy dependency,
    # we can use a small rational approximation for Φ⁻¹.
    raise SystemExit(main())
