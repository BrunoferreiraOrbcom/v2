from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple
import datetime as dt
import logging

import numpy as np
import pandas as pd
from statsmodels.tsa.holtwinters import ExponentialSmoothing
from lightgbm import LGBMRegressor

from utils.dates import to_date_key


@dataclass
class ForecastParams:
    horizon_months: int = 6
    min_months_history: int = 12
    seed: int = 42
    # Enable ETS seasonality once we have at least this many months
    seasonal_min_months: int = 18
    # Alignment: start forecasts after global last actual month
    align_start_to_global_last_actual: bool = True
    # Algorithm strategy: try ETS first (better for seasonal data), fallback to LightGBM
    try_ets_first: bool = True
    # Growth constraints
    max_growth_per_month: float = 0.15  # max 15% month-over-month growth
    damped_trend: bool = True  # use damped trend in ETS to prevent runaway growth
    # LightGBM tuning for small monthly datasets
    lgbm_n_estimators: int = 150
    lgbm_learning_rate: float = 0.05
    lgbm_num_leaves: int = 15
    lgbm_min_child_samples: int = 2  # allow splits on tiny datasets
    lgbm_min_split_gain: float = 0.0
    lgbm_subsample: float = 0.9
    lgbm_colsample_bytree: float = 0.9
    lgbm_verbosity: int = -1  # silence split warnings


class FuelForecaster:
    def __init__(self, params: ForecastParams | None = None) -> None:
        self.params = params or ForecastParams()
        self.logger = logging.getLogger("fuel_forecaster")

    def _aggregate_to_monthly(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Input df columns: dt (date), vehicle_id, amount, optional exogenous cols:
          day_in_month, workdays_in_month, avg_monthly_kms, car_age, fuel, vehicle_type, brand, model
        Returns: monthly per vehicle with month_start and aggregated features.
        """
        dfa = df.copy()
        dfa["dt"] = pd.to_datetime(dfa["dt"]).dt.tz_localize(None)
        dfa["month_start"] = dfa["dt"].dt.to_period("M").dt.start_time.dt.date
        agg_spec = {
            "amount": "sum",
            # take stable monthly-level attributes as first/mean
            "day_in_month": "max",
            "workdays_in_month": "max",
            "avg_monthly_kms": "mean",
            "car_age": "max",
            "fuel": "first",
            # We keep vehicle_type/brand/model for future use; not used by default in model
            "vehicle_type": "first",
            "brand": "first",
            "model": "first",
        }
        present_cols = [c for c in agg_spec.keys() if c in dfa.columns]
        if present_cols:
            monthly = (
                dfa.groupby(["vehicle_id", "month_start"], as_index=False)[present_cols + ["amount"]]
                .agg({**{c: agg_spec[c] for c in present_cols}, "amount": "sum"})
            )
        else:
            monthly = dfa.groupby(["vehicle_id", "month_start"], as_index=False)["amount"].sum()
        return monthly

    def _apply_growth_constraints(self, forecasts: np.ndarray, last_actual: float) -> np.ndarray:
        """Apply month-over-month growth constraints to prevent unrealistic extrapolation"""
        if len(forecasts) == 0:
            return forecasts
        
        constrained = forecasts.copy()
        prev_val = last_actual
        
        for i in range(len(constrained)):
            max_val = prev_val * (1 + self.params.max_growth_per_month)
            min_val = prev_val * (1 - self.params.max_growth_per_month)
            constrained[i] = max(min_val, min(max_val, constrained[i]))
            prev_val = constrained[i]
            
        return constrained

    def _prepare_monthly_series(self, y: pd.Series) -> pd.Series:
        """
        Prepare monthly time series for ETS by filling missing months.
        ETS models require regular time intervals.
        """
        if len(y) < 2:
            return y
        
        try:
            # Ensure the index is properly formatted
            if not isinstance(y.index, pd.DatetimeIndex):
                # Convert period index to datetime if needed
                if hasattr(y.index, 'to_timestamp'):
                    y.index = y.index.to_timestamp()
                else:
                    # Try to parse as dates
                    y.index = pd.to_datetime(y.index)
            
            # Create complete monthly range
            start_date = y.index.min()
            end_date = y.index.max()
            
            # Generate complete monthly range
            complete_range = pd.date_range(
                start=start_date.replace(day=1),
                end=end_date.replace(day=1),
                freq='MS'  # Month start
            )
            
            # Reindex to fill missing months
            y_complete = y.reindex(complete_range)
            
            # Fill missing values using interpolation for better continuity
            # Use linear interpolation, but fall back to forward/backward fill at edges
            y_filled = y_complete.interpolate(method='linear', limit_direction='both')
            
            # If still have NaNs at edges, use forward/backward fill
            y_filled = y_filled.ffill().bfill()
            
            return y_filled
            
        except Exception:
            # If preprocessing fails, return original series
            return y

    def _apply_growth_constraints(self, forecast_values: np.ndarray, last_actual: float) -> np.ndarray:
        """
        Apply month-over-month growth constraints to prevent unrealistic extrapolation.
        """
        if len(forecast_values) == 0:
            return forecast_values
            
        max_growth = self.params.max_growth_per_month
        constrained = np.copy(forecast_values)
        prev_val = last_actual
        
        for i in range(len(constrained)):
            max_val = prev_val * (1 + max_growth)
            min_val = prev_val * (1 - max_growth)
            constrained[i] = np.clip(constrained[i], min_val, max_val)
            prev_val = constrained[i]
            
        return constrained

    def _fit_ets(self, y: pd.Series) -> Tuple[np.ndarray, Dict[str, float]]:
        """
        Enhanced ETS with better seasonal detection and modeling.
        """
        hm = self.params.horizon_months
        if len(y) < max(4, self.params.min_months_history):
            last = float(y.iloc[-1]) if len(y) else 0.0
            self.logger.debug(f"ETS: insufficient data (len={len(y)} < {max(4, self.params.min_months_history)})")
            return np.full(hm, last, dtype=float), {"model": "naive"}
        
        # Log original data characteristics
        self.logger.debug(f"ETS: original data - len={len(y)}, range=[{y.min():.2f}, {y.max():.2f}], std={y.std():.2f}")
        
        # Preprocess the series to handle missing months
        y_processed = self._prepare_monthly_series(y)
        self.logger.debug(f"ETS: after preprocessing - len={len(y_processed)}, range=[{y_processed.min():.2f}, {y_processed.max():.2f}]")
        
        # Check for volatility - use robust method for moderate volatility too
        cv = y_processed.std() / y_processed.mean() if y_processed.mean() > 0 else float('inf')
        self.logger.info(f"Vehicle volatility (CV): {cv:.3f} - {'HIGH' if cv > 0.4 else 'NORMAL'}")
        
        if cv > 0.4:  # Lower threshold - use robust method for moderate volatility
            self.logger.info("Using robust trend method for volatile data")
            return self._fit_robust_trend(y_processed)
        
        try:
            # Enhanced seasonal detection
            seasonal_config = self._detect_seasonality(y_processed)
            self.logger.debug(f"ETS seasonal config: {seasonal_config}")
            
            # Use damped trend for more conservative growth
            model = ExponentialSmoothing(
                y_processed.astype(float),
                trend="add",
                damped_trend=self.params.damped_trend,
                seasonal=seasonal_config["seasonal"],
                seasonal_periods=seasonal_config["periods"],
                initialization_method="estimated",
            ).fit(optimized=True)
            
            fc = model.forecast(hm)
            model_name = f"ets_{seasonal_config['type']}_strength_{seasonal_config['strength']:.2f}"
            self.logger.info(f"ETS model success: {model_name}, forecast range=[{fc.min():.2f}, {fc.max():.2f}]")
            return np.asarray(fc, dtype=float), {"model": model_name}
            
        except Exception as e:
            self.logger.info(f"ETS seasonal failed: {str(e)[:100]}... - trying simple ETS")
            # Fallback to simple ETS without seasonality
            try:
                model = ExponentialSmoothing(
                    y_processed.astype(float),
                    trend="add",
                    damped_trend=self.params.damped_trend,
                    initialization_method="estimated",
                ).fit(optimized=True)
                fc = model.forecast(hm)
                self.logger.info(f"Simple ETS success, forecast range=[{fc.min():.2f}, {fc.max():.2f}]")
                return np.asarray(fc, dtype=float), {"model": "ets_simple_damped"}
            except Exception as e2:
                self.logger.info(f"All ETS methods failed: {str(e2)[:50]}... - using naive")
                last = float(y.iloc[-1]) if len(y) else 0.0
                return np.full(hm, last, dtype=float), {"model": "naive_fallback"}

    def _fit_robust_trend(self, y: pd.Series) -> Tuple[np.ndarray, Dict[str, float]]:
        """
        Robust trend forecasting for highly volatile data.
        Uses median-based trend estimation instead of ETS.
        """
        hm = self.params.horizon_months
        n = len(y)
        
        if n < 6:
            last = float(y.iloc[-1]) if len(y) else 0.0
            return np.full(hm, last, dtype=float), {"model": "robust_naive"}
        
        try:
            # Use rolling median to smooth out extreme volatility
            window = min(6, n // 3)  # Adaptive window size
            y_smooth = y.rolling(window=window, center=True, min_periods=1).median()
            
            # Calculate trend using robust regression on recent data
            recent_periods = min(12, n)  # Use last 12 months or available data
            recent_data = y_smooth.tail(recent_periods)
            
            # Simple linear trend on smoothed data
            x = np.arange(len(recent_data))
            if len(recent_data) >= 3:
                # Use least squares on smoothed data
                A = np.vstack([x, np.ones(len(x))]).T
                slope, intercept = np.linalg.lstsq(A, recent_data.values, rcond=None)[0]
                
                # Apply growth constraint to slope
                max_monthly_change = recent_data.mean() * self.params.max_growth_per_month
                slope = np.clip(slope, -max_monthly_change, max_monthly_change)
            else:
                slope = 0
                intercept = recent_data.mean()
            
            # Generate forecasts
            last_x = len(recent_data) - 1
            forecasts = []
            for i in range(1, hm + 1):
                pred = intercept + slope * (last_x + i)
                forecasts.append(max(0, pred))  # Ensure non-negative
            
            self.logger.info(f"Robust trend model: slope={slope:.2f}, forecast range=[{min(forecasts):.2f}, {max(forecasts):.2f}]")
            return np.array(forecasts), {"model": "robust_trend"}
            
        except Exception as e:
            self.logger.debug(f"Robust trend failed: {str(e)[:50]}...")
            last = float(y.iloc[-1]) if len(y) else 0.0
            return np.full(hm, last, dtype=float), {"model": "robust_fallback"}

    def _detect_seasonality(self, y: pd.Series) -> Dict[str, any]:
        """
        Enhanced seasonal pattern detection for fuel data.
        Handles sparse monthly data better.
        """
        n = len(y)
        
        # Reduced requirements - need at least 15 months instead of 18
        if n < 15:
            return {"seasonal": None, "periods": None, "type": "none", "strength": 0.0}
        
        # For data with less than 24 months, don't use seasonality to avoid ETS errors
        if n < 24:
            return {"seasonal": None, "periods": None, "type": "trend_only", "strength": 0.0}
        
        try:
            # Calculate seasonal strength by examining month-to-month patterns
            monthly_means = {}
            monthly_counts = {}
            
            # Group values by month
            for i, val in enumerate(y.values):
                month = (i % 12) + 1  # 1-12
                if month not in monthly_means:
                    monthly_means[month] = []
                monthly_means[month].append(val)
                monthly_counts[month] = monthly_counts.get(month, 0) + 1
            
            # Only proceed if we have data for most months
            if len(monthly_means) < 8:
                return {"seasonal": None, "periods": None, "type": "none", "strength": 0.0}
            
            # Calculate average for each month
            month_averages = {}
            for month, values in monthly_means.items():
                if len(values) >= 2:  # Need at least 2 observations per month
                    month_averages[month] = np.mean(values)
            
            if len(month_averages) < 8:
                return {"seasonal": None, "periods": None, "type": "none", "strength": 0.0}
            
            # Calculate seasonal strength
            overall_mean = np.mean(list(month_averages.values()))
            seasonal_variance = np.var(list(month_averages.values()))
            total_variance = np.var(y.values)
            
            seasonal_strength = seasonal_variance / total_variance if total_variance > 0 else 0.0
            
            # Determine if seasonality is significant
            if seasonal_strength > 0.15:  # 15% threshold for strong seasonality
                return {
                    "seasonal": "add",
                    "periods": 12,
                    "type": "additive",
                    "strength": seasonal_strength
                }
            elif seasonal_strength > 0.05:  # 5% threshold for weak seasonality
                return {
                    "seasonal": "add",
                    "periods": 12,
                    "type": "weak_additive", 
                    "strength": seasonal_strength
                }
            else:
                return {"seasonal": None, "periods": None, "type": "none", "strength": seasonal_strength}
                
        except Exception:
            # Fallback - use simple length-based rule
            if n >= self.params.seasonal_min_months:
                return {
                    "seasonal": "add",
                    "periods": 12,
                    "type": "default",
                    "strength": 0.0
                }
            return {"seasonal": None, "periods": None, "type": "none", "strength": 0.0}

    def _fit_lgbm_quantiles(self, y: pd.Series, horizon: int) -> Tuple[np.ndarray, np.ndarray, np.ndarray, str]:
        # simple autoregressive features: last 6 months lags and month-of-year
        df = y.reset_index()
        df.columns = ["month_start", "y"]
        df["month_start"] = pd.to_datetime(df["month_start"]).dt.to_period("M").dt.to_timestamp()
        df["month"] = df["month_start"].dt.month
        for lag in range(1, 7):
            df[f"lag{lag}"] = df["y"].shift(lag)
        df = df.dropna()
        if len(df) < 12:
            raise ValueError("insufficient data for LGBM")

        X = df[["month"] + [f"lag{l}" for l in range(1, 7)]]
        yv = df["y"].values

        def fit_quantile(q: float) -> LGBMRegressor:
            return LGBMRegressor(
                objective="quantile",
                alpha=q,
                n_estimators=self.params.lgbm_n_estimators,
                learning_rate=self.params.lgbm_learning_rate,
                num_leaves=self.params.lgbm_num_leaves,
                min_child_samples=self.params.lgbm_min_child_samples,
                min_split_gain=self.params.lgbm_min_split_gain,
                subsample=self.params.lgbm_subsample,
                colsample_bytree=self.params.lgbm_colsample_bytree,
                verbosity=self.params.lgbm_verbosity,
                n_jobs=-1,
                random_state=self.params.seed,
            ).fit(X, yv)

        models = {
            0.1: fit_quantile(0.1),
            0.5: fit_quantile(0.5),
            0.9: fit_quantile(0.9),
        }

        # build future sequentially, updating lags with predicted p50 each step
        last_period = y.index.max().to_period("M")
        hist_vals = list(y.values)
        lags = hist_vals[-6:]  # most recent at the end
        p10_list, p50_list, p90_list = [], [], []
        for i in range(1, horizon + 1):
            per = (last_period + i).to_timestamp()
            month = per.month
            row = {"month": month}
            for j in range(1, 7):
                # lag1 is last observed (or predicted) value
                row[f"lag{j}"] = lags[-j] if j <= len(lags) else hist_vals[-j]
            Xf = pd.DataFrame([row])
            pred10 = float(models[0.1].predict(Xf)[0])
            pred50 = float(models[0.5].predict(Xf)[0])
            pred90 = float(models[0.9].predict(Xf)[0])
            # accumulate
            p10_list.append(max(0.0, pred10))
            p50_list.append(max(0.0, pred50))
            p90_list.append(max(0.0, pred90))
            # update lags with p50 as the next most recent value
            lags.append(pred50)
            if len(lags) > 6:
                lags = lags[-6:]
        return np.array(p10_list), np.array(p50_list), np.array(p90_list), "lgbm_quantile"

    def forecast(self, daily_df: pd.DataFrame) -> pd.DataFrame:
        """
        daily_df columns: dt (datetime.date), date_key (int), vehicle_id (int), amount (float)
        Returns a dataframe with [date_key, vehicle_id, p10_amount, p50_amount, p90_amount]
        where date_key is the first day of month for each forecast month.
        """
        if daily_df.empty:
            return pd.DataFrame(columns=["date_key", "vehicle_id", "p10_amount", "p50_amount", "p90_amount", "source_model"]).astype({
                "date_key": "int64",
                "vehicle_id": "int64",
                "p10_amount": "float64",
                "p50_amount": "float64",
                "p90_amount": "float64",
                "source_model": "object",
            })

        monthly = self._aggregate_to_monthly(daily_df)
        monthly["month_start"] = pd.to_datetime(monthly["month_start"])
        monthly = monthly.sort_values(["vehicle_id", "month_start"]).reset_index(drop=True)

        # Find global last actual month for alignment
        global_last_month = None
        if self.params.align_start_to_global_last_actual and not monthly.empty:
            global_last_month = monthly["month_start"].max().to_period("M")
            self.logger.info(f"Global last actual month: {global_last_month}")

        result_rows = []
        hm = self.params.horizon_months

        for vid, grp in monthly.groupby("vehicle_id"):
            grp = grp.sort_values("month_start")
            # historical frame with possible features
            hist_df = grp.copy()
            hist_df["month_start"] = pd.to_datetime(hist_df["month_start"]).dt.to_period("M").dt.to_timestamp()
            y = hist_df.set_index("month_start")["amount"]
            self.logger.debug("Training vehicle_id=%s monthly_points=%s", vid, len(y))

            # Try ETS first (better for seasonal data), then LightGBM as fallback
            if self.params.try_ets_first:
                try:
                    fc_vals, ets_info = self._fit_ets(y)
                    p50_vals = np.maximum(0.0, fc_vals)
                    # Apply growth constraints
                    if len(y) > 0:
                        last_actual = float(y.iloc[-1])
                        p50_vals = self._apply_growth_constraints(p50_vals, last_actual)
                    p10_vals = np.maximum(0.0, p50_vals * 0.85)
                    p90_vals = np.maximum(0.0, p50_vals * 1.15)
                    model_name = ets_info.get("model", "ets_seasonal")
                    self.logger.debug("vehicle_id=%s model=%s (ETS success)", vid, model_name)
                except Exception as e:
                    self.logger.debug("vehicle_id=%s ETS failed: %s, trying LightGBM", vid, str(e))
                    # Fallback to LightGBM
                    try:
                        # Build feature matrix with lags and exogenous variables
                        df = hist_df[["month_start", "amount"]].copy()
                        df["month"] = df["month_start"].dt.month
                        for lag in range(1, 7):
                            df[f"lag{lag}"] = df["amount"].shift(lag)
                        # Optional exogenous features
                        exo_cols = []
                        if "day_in_month" in hist_df.columns:
                            df["day_in_month"] = hist_df["day_in_month"].values
                            exo_cols.append("day_in_month")
                        if "workdays_in_month" in hist_df.columns:
                            df["workdays_in_month"] = hist_df["workdays_in_month"].values
                            exo_cols.append("workdays_in_month")
                        if "avg_monthly_kms" in hist_df.columns:
                            # fill missing with per-vehicle median
                            kms = hist_df["avg_monthly_kms"].astype(float)
                            fill_val = float(kms.median()) if kms.notna().any() else 0.0
                            df["avg_monthly_kms"] = kms.fillna(fill_val).values
                            exo_cols.append("avg_monthly_kms")
                        if "car_age" in hist_df.columns:
                            df["car_age"] = hist_df["car_age"].values
                            exo_cols.append("car_age")
                        if "fuel" in hist_df.columns:
                            df["fuel_is_diesel"] = hist_df["fuel"].astype(str).str.upper().str.contains("DIESEL").astype(int)
                            exo_cols.append("fuel_is_diesel")

                        df = df.dropna()
                        if len(df) < 12:
                            raise ValueError("insufficient data for LGBM")

                        X = df[["month"] + [f"lag{l}" for l in range(1, 7)] + exo_cols]
                        yv = df["amount"].values

                        def fit_quantile(q: float) -> LGBMRegressor:
                            return LGBMRegressor(
                                objective="quantile",
                                alpha=q,
                                n_estimators=self.params.lgbm_n_estimators,
                                learning_rate=self.params.lgbm_learning_rate,
                                num_leaves=self.params.lgbm_num_leaves,
                                min_child_samples=self.params.lgbm_min_child_samples,
                                min_split_gain=self.params.lgbm_min_split_gain,
                                subsample=self.params.lgbm_subsample,
                                colsample_bytree=self.params.lgbm_colsample_bytree,
                                verbosity=self.params.lgbm_verbosity,
                                n_jobs=-1,
                                random_state=self.params.seed,
                            ).fit(X, yv)

                        models = {0.1: fit_quantile(0.1), 0.5: fit_quantile(0.5), 0.9: fit_quantile(0.9)}

                        # Prepare constants for future exogenous generation
                        last_row = hist_df.sort_values("month_start").iloc[-1]
                        last_kms = float(last_row.get("avg_monthly_kms", 0.0)) if pd.notna(last_row.get("avg_monthly_kms", pd.NA)) else 0.0
                        last_age = float(last_row.get("car_age", 0.0)) if pd.notna(last_row.get("car_age", pd.NA)) else 0.0
                        fuel_flag = int(str(last_row.get("fuel", "")).upper().find("DIESEL") >= 0)

                        # build future sequentially, updating lags with predicted p50 each step
                        last_period = y.index.max().to_period("M")
                        hist_vals = list(y.values)
                        lags = hist_vals[-6:]
                        p10_list, p50_list, p90_list = [], [], []
                        for i in range(1, hm + 1):
                            per = (last_period + i).to_timestamp()
                            month = per.month
                            # derive day_in_month
                            dim = int(pd.Period(per, freq="M").days_in_month)
                            # approximate workdays (Mon-Fri count)
                            rng = pd.date_range(per.to_period("M").start_time, per.to_period("M").end_time, freq="D")
                            wdim = int(((rng.weekday < 5).sum()))
                            row = {"month": month, "day_in_month": dim, "workdays_in_month": wdim,
                                   "avg_monthly_kms": last_kms, "car_age": last_age + i, "fuel_is_diesel": fuel_flag}
                            for j in range(1, 7):
                                row[f"lag{j}"] = lags[-j] if j <= len(lags) else hist_vals[-j]
                            Xf = pd.DataFrame([row])
                            pred10 = float(models[0.1].predict(Xf)[0])
                            pred50 = float(models[0.5].predict(Xf)[0])
                            pred90 = float(models[0.9].predict(Xf)[0])
                            p10_list.append(max(0.0, pred10))
                            p50_list.append(max(0.0, pred50))
                            p90_list.append(max(0.0, pred90))
                            lags.append(pred50)
                            if len(lags) > 6:
                                lags = lags[-6:]

                        p10_vals, p50_vals, p90_vals, model_name = np.array(p10_list), np.array(p50_list), np.array(p90_list), "lgbm_quantile"
                    except Exception as e2:
                        self.logger.debug("vehicle_id=%s LightGBM also failed: %s, using naive", vid, str(e2))
                        # Final fallback: naive forecast
                        last_val = float(y.iloc[-1]) if len(y) > 0 else 0.0
                        p50_vals = np.full(hm, last_val)
                        p10_vals = np.maximum(0.0, p50_vals * 0.85)
                        p90_vals = np.maximum(0.0, p50_vals * 1.15)
                        model_name = "naive_fallback"
            else:
                # Original LightGBM-first approach (kept for compatibility)
                try:
                    fc_vals, _ = self._fit_ets(y)
                    p50_vals = np.maximum(0.0, fc_vals)
                    p10_vals = np.maximum(0.0, p50_vals * 0.85)
                    p90_vals = np.maximum(0.0, p50_vals * 1.15)
                    model_name = "ets_fallback"
                except Exception:
                    last_val = float(y.iloc[-1]) if len(y) > 0 else 0.0
                    p50_vals = np.full(hm, last_val)
                    p10_vals = np.maximum(0.0, p50_vals * 0.85)
                    p90_vals = np.maximum(0.0, p50_vals * 1.15)
                    model_name = "naive_fallback"

            # Determine forecast start month
            last_month = y.index.max().to_period("M") if len(y) else pd.Period(dt.date.today(), freq="M")
            start_month = global_last_month if global_last_month is not None else last_month
            
            # Generate forecasts starting after the alignment month
            forecast_months = []
            for i in range(1, hm + 1):
                candidate_month = (start_month + i).to_timestamp(how="start").date()
                candidate_period = pd.Period(candidate_month, freq="M")
                # Only include if it's truly in the future
                if global_last_month is None or candidate_period > global_last_month:
                    forecast_months.append(candidate_month)
            
            # Truncate predictions to match available forecast months
            n_forecasts = len(forecast_months)
            if n_forecasts > 0:
                p50_use = p50_vals[:n_forecasts]
                p10_use = p10_vals[:n_forecasts]
                p90_use = p90_vals[:n_forecasts]
                
                for ms, m50, m10, m90 in zip(forecast_months, p50_use, p10_use, p90_use):
                    result_rows.append({
                        "date_key": to_date_key(ms),
                        "vehicle_id": int(vid),
                        "p10_amount": float(m10),
                        "p50_amount": float(m50),
                        "p90_amount": float(m90),
                        "source_model": model_name,
                    })
            else:
                self.logger.debug(f"No future months to forecast for vehicle {vid}")

        res = pd.DataFrame(result_rows)
        return res
