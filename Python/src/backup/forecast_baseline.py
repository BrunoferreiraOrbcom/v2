# src/forecast_baseline.py
from datetime import timedelta
import pandas as pd
from Python.src.db import read_df, to_sql  # adjust if your path differs

HORIZON_DAYS = 7
BAND = 0.20
HIGH_FREQ = {'FUEL','TOLLS','MAINT','FINES'}
LOW_FREQ  = {'INSURANCE','TAXES','INSPECT','ACCIDENT'}

SQL_HISTORY = """
SELECT
  f.date_id,
  d.[date],
  f.vehicle_id,
  ct.cost_type_code,
  CAST(f.amount AS DECIMAL(12,2)) AS amount
FROM dbo.fact_cost_line_daily f
JOIN dbo.dim_date d       ON d.date_id = f.date_id
JOIN dbo.dim_cost_type ct ON ct.cost_type_id = f.cost_type_id
WHERE f.amount IS NOT NULL;
"""

SQL_DIM_DATE = "SELECT date_id, [date] FROM dbo.dim_date;"
SQL_COST_TYPES = "SELECT cost_type_id, cost_type_code FROM dbo.dim_cost_type WHERE is_active=1;"

def _daily_series_with_zeros(df: pd.DataFrame, start, end) -> pd.DataFrame:
    """Reindex to daily dates and fill missing days with 0 amount."""
    if df.empty:
        idx = pd.date_range(start, end, freq='D')
        return pd.DataFrame({'date': idx, 'amount': 0.0})
    s = df.set_index('date').sort_index()['amount']
    s = s.reindex(pd.date_range(start, end, freq='D'), fill_value=0.0)
    # Compatibility with pandas <2.3
    out = s.reset_index()
    out.columns = ['date', 'amount']
    return out


def main():
    hist = read_df(SQL_HISTORY)
    if hist.empty:
        print("No history in fact_cost_line_daily.")
        return

    hist['date'] = pd.to_datetime(hist['date'])
    cutoff = hist['date'].max().normalize()
    start_yr = cutoff - pd.Timedelta(days=365)

    # limit to last 365d for speed and relevance
    hist = hist[(hist['date'] >= start_yr) & (hist['date'] <= cutoff)].copy()

    # Fleet-level fallback averages by cost_type over 365d
    fleet_avg = (hist.groupby('cost_type_code', as_index=False)['amount']
                    .mean().rename(columns={'amount':'fleet_avg'}))

    rows = []
    # iterate each (vehicle, cost)
    for (vid, ccode), g in hist.groupby(['vehicle_id','cost_type_code']):
        # daily series with zeros for the last year
        daily = _daily_series_with_zeros(g[['date','amount']], start_yr, cutoff)

        if ccode in HIGH_FREQ:
            # 56-day rolling mean (with zeros included)
            daily['ma56'] = daily['amount'].rolling(56, min_periods=7).mean()
            p50 = daily['ma56'].iloc[-1]
            # fallback to 180d mean, then 365d mean, then fleet avg, else 0
            if pd.isna(p50) or p50 == 0:
                m180 = daily['amount'][-180:].mean() if len(daily) >= 7 else float('nan')
                m365 = daily['amount'].mean() if len(daily) >= 7 else float('nan')
                fa = float(fleet_avg.loc[fleet_avg['cost_type_code']==ccode, 'fleet_avg'].fillna(0).iloc[0]) if not fleet_avg.empty else 0.0
                for cand in [m180, m365, fa, 0.0]:
                    if pd.notna(cand) and cand > 0:
                        p50 = float(cand); break
                if pd.isna(p50): p50 = 0.0
        else:
            # low-frequency: annualized daily accrual
            p50 = daily['amount'].mean()  # 365d mean; sparse spikes become small daily accrual
            if pd.isna(p50) or p50 == 0:
                fa = float(fleet_avg.loc[fleet_avg['cost_type_code']==ccode, 'fleet_avg'].fillna(0).iloc[0]) if not fleet_avg.empty else 0.0
                p50 = fa if fa > 0 else 0.0

        # future 7 days with the same baseline p50
        future_dates = [ (cutoff + pd.Timedelta(days=i)).date() for i in range(1, HORIZON_DAYS+1) ]
        for d in future_dates:
            rows.append({
                'date': d,
                'vehicle_id': int(vid),
                'cost_type_code': ccode,
                'p50_amount': round(float(p50), 2),
                'p10_amount': round(float(p50)*(1-BAND), 2),
                'p90_amount': round(float(p50)*(1+BAND), 2),
                'horizon_days': HORIZON_DAYS,
                'model_version': 'baseline_sparse_v1',
                'source_model': 'daily_zero_fill_ma56_or_365d'
            })

    if not rows:
        print("No pairs found to forecast.")
        return
    out = pd.DataFrame(rows)

    # map cost_type_code -> id
    ct = read_df(SQL_COST_TYPES)
    out = out.merge(ct, on='cost_type_code', how='left')

    # date -> date_id
    dd = read_df(SQL_DIM_DATE)
    dd['date'] = pd.to_datetime(dd['date']).dt.date
    out = out.merge(dd, left_on='date', right_on='date', how='left')

    missing_dates = out['date_id'].isna().sum()
    if missing_dates:
        print(f"⚠️ {missing_dates} future dates missing in dim_date. Extend dim_date forward.")
        out = out.dropna(subset=['date_id'])

    payload = out[['date_id','vehicle_id','cost_type_id',
                   'p10_amount','p50_amount','p90_amount',
                   'horizon_days','model_version','source_model']].copy()
    written = to_sql(payload, 'forecast_cost_line_daily')
    print(f"✅ wrote {written} forecast rows with model_version=baseline_sparse_v1")

if __name__ == "__main__":
    main()
