import logging
from dataclasses import dataclass
from typing import Dict, List, Optional

import pandas as pd

logger = logging.getLogger(__name__)


@dataclass
class InspectForecastParams:
    # Core
    horizon_months: int = 6
    # Unused for discrete annual mode but kept for CLI compatibility
    ets_min_months: int = 2
    seasonal_min_months: int = 18
    damped_trend: bool = True
    growth_cap_per_month: float = 0.4
    floor_pct_last_nonzero: float = 0.03
    align_start_to_global_last_actual: bool = True
    ramp_in_months: int = 2
    # Discrete annual settings
    band_pct: float = 0.15  # p10/p90 bands around p50
    min_years_for_pattern: int = 2  # require at least this many non-zero years


class InspectForecaster:
    """
    Discrete annual INSPECT forecaster.
    - One inspection per year (sometimes none).
    - Predicts spikes only in the expected month(s), not a smooth monthly accrual.
    - Amount p50 = median of past non-zero for that month-of-year (fallback: median of all non-zero).
      p10/p90 bands = ±band_pct around p50.
    """

    def __init__(self, params: InspectForecastParams):
        self.params = params

    def _aggregate_to_monthly(self, df: pd.DataFrame) -> pd.DataFrame:
        if df.empty:
            return df
        df = df.copy()
        df['year_month'] = pd.to_datetime(df['dt']).dt.to_period('M')
        monthly = df.groupby(['vehicle_id', 'year_month']) \
            .agg(amount=('amount', 'sum')) \
            .reset_index()
        monthly['date_key'] = monthly['year_month'].astype(str).str.replace('-', '') + '01'
        monthly['date_key'] = monthly['date_key'].astype(int)
        monthly['month_date'] = monthly['year_month'].dt.start_time
        monthly['month_num'] = monthly['month_date'].dt.month
        monthly['year_num'] = monthly['month_date'].dt.year
        return monthly.sort_values(['vehicle_id', 'month_date']).reset_index(drop=True)

    def _expected_months(self, veh_monthly: pd.DataFrame) -> List[int]:
        # Choose the most frequent observed month-of-year (mode). Fallback: last observed month.
        nonzero = veh_monthly[veh_monthly['amount'] > 0]
        if nonzero.empty:
            return []
        years = nonzero['year_num'].nunique()
        # Mode month-of-year across history
        month_counts = nonzero['month_num'].value_counts().sort_values(ascending=False)
        if not month_counts.empty and (years >= self.params.min_years_for_pattern or month_counts.iloc[0] > 1):
            mode_month = int(month_counts.index[0])
            return [mode_month]
        # Fallback: last observed month
        last_month = int(nonzero.iloc[-1]['month_num'])
        return [last_month]

    def _amount_baseline(self, veh_monthly: pd.DataFrame, month_of_year: int) -> float:
        nonzero = veh_monthly[veh_monthly['amount'] > 0]
        if nonzero.empty:
            return 0.0
        by_month = nonzero[nonzero['month_num'] == month_of_year]['amount']
        if len(by_month) > 0:
            return float(by_month.median())
        # Fallback: median of all non-zero
        return float(nonzero['amount'].median())

    def forecast(self, daily_df: pd.DataFrame) -> pd.DataFrame:
        if daily_df.empty:
            return pd.DataFrame()
        monthly = self._aggregate_to_monthly(daily_df)
        if monthly.empty:
            return pd.DataFrame()

        # Respect global last actual month to avoid overlap
        global_last_month: Optional[pd.Timestamp] = None
        if self.params.align_start_to_global_last_actual:
            global_last_month = pd.to_datetime(monthly['month_date'].max())

        rows: List[Dict] = []
        for vid in monthly['vehicle_id'].unique():
            veh = monthly[monthly['vehicle_id'] == vid]
            if veh.empty:
                continue
            expected_months = self._expected_months(veh)
            if not expected_months:
                logger.info(f"INSPECT: vehicle_id={vid} has no historical inspections; skipping forecast")
                continue
            last_date = pd.to_datetime(veh['month_date'].iloc[-1])
            band = self.params.band_pct
            # Iterate future months and emit only when month matches expected
            steps_emitted = 0
            h = 1
            while h <= self.params.horizon_months:
                fdate = last_date + pd.DateOffset(months=h)
                # Only forecast after global last actual
                if global_last_month is not None and fdate <= global_last_month:
                    h += 1
                    continue
                if fdate.month in expected_months:
                    base = self._amount_baseline(veh, fdate.month)
                    p50 = max(0.0, base)
                    p10 = max(0.0, p50 * (1 - band))
                    p90 = p50 * (1 + band)
                    logger.info(
                        "INSPECT: vehicle_id=%s expected_month=%02d forecast_month=%s p50=%.2f (band %.0f%%)",
                        vid,
                        expected_months[0],
                        fdate.strftime('%Y-%m'),
                        p50,
                        band * 100,
                    )
                    rows.append({
                        'vehicle_id': vid,
                        'date_key': int(f"{fdate.year}{fdate.month:02d}01"),
                        'p10_amount': p10,
                        'p50_amount': p50,
                        'p90_amount': p90,
                        'source_model': 'inspect_annual_rule'
                    })
                    steps_emitted += 1
                h += 1

        return pd.DataFrame(rows)
