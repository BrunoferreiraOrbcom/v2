import logging
from dataclasses import dataclass
from typing import Dict, List, Optional

import pandas as pd

logger = logging.getLogger(__name__)


@dataclass
class AccidentForecastParams:
    # Core
    horizon_months: int = 6
    align_start_to_global_last_actual: bool = True
    # Discrete settings
    band_pct: float = 0.15  # p10/p90 bands around p50
    min_events_for_pattern: int = 2  # require at least N events to trust a month pattern
    max_spikes_per_horizon: int = 1  # emit at most N accidents within the horizon


class AccidentForecaster:
    """
    Discrete rare-event forecaster for ACCIDENT.
    - Emits at most `max_spikes_per_horizon` spikes within the horizon (default 1).
    - Chooses the most frequent accident month-of-year per vehicle (mode). Fallback: most recent event month.
    - Amount p50 = median historical accident amount (by month-of-year if available, else overall median).
    - p10/p90 bands = ±band_pct around p50.
    - Ignores smooth guardrail flags (growth/floor/ramp);
      aligns forecasts to start strictly after the global last actual month.
    """

    def __init__(self, params: AccidentForecastParams):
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

    def _expected_month(self, veh_monthly: pd.DataFrame) -> Optional[int]:
        nonzero = veh_monthly[veh_monthly['amount'] > 0]
        if nonzero.empty:
            return None
        # Mode month-of-year across history
        month_counts = nonzero['month_num'].value_counts().sort_values(ascending=False)
        if not month_counts.empty and (len(nonzero) >= self.params.min_events_for_pattern or month_counts.iloc[0] > 1):
            return int(month_counts.index[0])
        return int(nonzero.iloc[-1]['month_num'])

    def _amount_baseline(self, veh_monthly: pd.DataFrame, month_of_year: Optional[int]) -> float:
        nonzero = veh_monthly[veh_monthly['amount'] > 0]
        if nonzero.empty:
            return 0.0
        if month_of_year is not None:
            by_month = nonzero[nonzero['month_num'] == month_of_year]['amount']
            if len(by_month) > 0:
                return float(by_month.median())
        return float(nonzero['amount'].median())

    def forecast(self, daily_df: pd.DataFrame) -> pd.DataFrame:
        if daily_df.empty:
            return pd.DataFrame()
        monthly = self._aggregate_to_monthly(daily_df)
        if monthly.empty:
            return pd.DataFrame()

        global_last_month: Optional[pd.Timestamp] = None
        if self.params.align_start_to_global_last_actual:
            global_last_month = pd.to_datetime(monthly['month_date'].max())

        rows: List[Dict] = []
        for vid in monthly['vehicle_id'].unique():
            veh = monthly[monthly['vehicle_id'] == vid]
            if veh.empty:
                continue
            exp_month = self._expected_month(veh)
            if exp_month is None:
                logger.info(f"ACCIDENT: vehicle_id={vid} has no historical accidents; skipping forecast")
                continue
            last_date = pd.to_datetime(veh['month_date'].iloc[-1])
            band = self.params.band_pct
            spikes = 0
            h = 1
            while h <= self.params.horizon_months and spikes < self.params.max_spikes_per_horizon:
                fdate = last_date + pd.DateOffset(months=h)
                if global_last_month is not None and fdate <= global_last_month:
                    h += 1
                    continue
                if fdate.month == exp_month:
                    base = self._amount_baseline(veh, exp_month)
                    p50 = max(0.0, base)
                    p10 = max(0.0, p50 * (1 - band))
                    p90 = p50 * (1 + band)
                    logger.info(
                        "ACCIDENT: vehicle_id=%s expected_month=%02d forecast_month=%s p50=%.2f (band %.0f%%)",
                        vid,
                        exp_month,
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
                        'source_model': 'accident_rare_event_rule'
                    })
                    spikes += 1
                h += 1

        return pd.DataFrame(rows)
