import logging
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import pandas as pd

logger = logging.getLogger(__name__)


@dataclass
class OthersForecastParams:
    # Core
    horizon_months: int = 6
    align_start_to_global_last_actual: bool = True
    # Flat baseline settings
    recent_window_months: int = 6  # use last N months to compute baseline
    default_band_pct: float = 0.15
    min_band_pct: float = 0.10
    max_band_pct: float = 0.30
    # Emission mode: 'flat' (emit every month), 'annual' (one spike per year in expected month),
    # or 'historical' (emit only months-of-year seen historically as non-zero)
    mode: str = 'flat'
    min_years_for_pattern: int = 2


class OthersForecaster:
    """
    Flat baseline forecaster for OTHERS.
    - No strong temporal pattern expected; emit a constant monthly baseline per vehicle.
    - p50 = median of last `recent_window_months` amounts (fallback: overall median).
    - p10/p90 bands based on variability of recent months (CV clamp to [min_band_pct, max_band_pct])
      with a fallback to `default_band_pct` if insufficient history.
    - Align forecasts to start strictly after the global last actual month.
    """

    def __init__(self, params: OthersForecastParams):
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
        return monthly.sort_values(['vehicle_id', 'month_date']).reset_index(drop=True)

    def _expected_months_annual(self, veh_monthly: pd.DataFrame) -> List[int]:
        nonzero = veh_monthly[veh_monthly['amount'] > 0].copy()
        if nonzero.empty:
            return []
        nonzero['month_num'] = pd.to_datetime(nonzero['date_key'].astype(str)).dt.month
        nonzero['year_num'] = pd.to_datetime(nonzero['date_key'].astype(str)).dt.year
        years = nonzero['year_num'].nunique()
        month_counts = nonzero['month_num'].value_counts().sort_values(ascending=False)
        if not month_counts.empty and (years >= self.params.min_years_for_pattern or month_counts.iloc[0] > 1):
            return [int(month_counts.index[0])]
        # fallback: last non-zero month
        return [int(nonzero['month_num'].iloc[-1])]

    def _historical_months(self, veh_monthly: pd.DataFrame) -> List[int]:
        nonzero = veh_monthly[veh_monthly['amount'] > 0]
        if nonzero.empty:
            return []
        # month_num not present here; recompute
        tmp = nonzero.copy()
        tmp['month_num'] = pd.to_datetime(tmp['date_key'].astype(str)).dt.month
        return sorted(list(map(int, tmp['month_num'].unique())))

    def _compute_baseline_and_band(self, veh_monthly: pd.DataFrame) -> Tuple[float, float]:
        amounts = veh_monthly['amount']
        if amounts.empty:
            return 0.0, self.params.default_band_pct
        # recent window
        recent = amounts.iloc[-min(self.params.recent_window_months, len(amounts)) :]
        # p50 baseline
        p50 = float(recent.median()) if len(recent) > 0 else float(amounts.median())
        # variability-based band
        mean_val = float(recent.mean()) if len(recent) > 0 else float(amounts.mean())
        std_val = float(recent.std(ddof=0)) if len(recent) > 1 else 0.0
        band_pct = self.params.default_band_pct
        if mean_val > 0 and len(recent) >= 3:
            cv = std_val / mean_val  # coefficient of variation
            band_pct = max(self.params.min_band_pct, min(self.params.max_band_pct, cv))
        return max(0.0, p50), band_pct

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
            base_p50, band = self._compute_baseline_and_band(veh)
            months_filter: Optional[List[int]] = None
            mode = (self.params.mode or 'flat').lower()
            if mode == 'annual':
                months_filter = self._expected_months_annual(veh)
            elif mode == 'historical':
                months_filter = self._historical_months(veh)
            logger.info(
                "OTHERS: vehicle_id=%s mode=%s baseline_p50=%.2f band=%.0f%% (window %d months) months_filter=%s",
                vid,
                mode,
                base_p50,
                band * 100,
                min(self.params.recent_window_months, len(veh)),
                months_filter,
            )
            last_date = pd.to_datetime(veh['month_date'].iloc[-1])
            for h in range(1, self.params.horizon_months + 1):
                fdate = last_date + pd.DateOffset(months=h)
                if global_last_month is not None and fdate <= global_last_month:
                    continue
                if months_filter is not None and fdate.month not in months_filter:
                    continue
                p50 = base_p50
                p10 = max(0.0, p50 * (1 - band))
                p90 = p50 * (1 + band)
                rows.append({
                    'vehicle_id': vid,
                    'date_key': int(f"{fdate.year}{fdate.month:02d}01"),
                    'p10_amount': p10,
                    'p50_amount': p50,
                    'p90_amount': p90,
                    'source_model': 'others_flat_rule'
                })

        return pd.DataFrame(rows)
