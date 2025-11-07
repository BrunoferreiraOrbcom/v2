"""
Maintenance forecasting module using LightGBM quantile regression.
Leverages event metadata (codes, status, suppliers) and standard calendar/usage features.
Falls back to ETS additive (seasonal when sufficient history).
"""

import calendar
import logging
import random
from dataclasses import dataclass
from typing import Dict, List, Optional

import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from statsmodels.tsa.exponential_smoothing.ets import ETSModel

logger = logging.getLogger(__name__)


@dataclass
class MaintForecastParams:
    horizon_months: int = 6
    min_months_history: int = 12
    seasonal_min_months: int = 18
    ets_min_months: int = 3
    # Guardrails and behavior
    damped_trend_fallback: bool = True
    growth_cap_per_month: float = 0.5  # 50% up/down cap per month for ETS p50
    floor_pct_last_nonzero: float = 0.05  # 5% of last non-zero spend as minimum p50
    align_start_to_global_last_actual: bool = False
    ramp_in_months: int = 0  # Blend-in period for first N months
    # LightGBM tuning for small datasets
    n_estimators: int = 100
    max_depth: int = 6
    num_leaves: int = 31
    min_child_samples: int = 5
    subsample: float = 0.8
    colsample_bytree: float = 0.8
    random_state: int = 42


class MaintenanceForecaster:
    """Monthly maintenance forecaster with event-aware features."""

    def __init__(self, params: MaintForecastParams):
        self.params = params

    def _aggregate_to_monthly(self, df: pd.DataFrame) -> pd.DataFrame:
        if df.empty:
            return df
        
        df['year_month'] = df['dt'].dt.to_period('M')
        
        # Build event-level features
        if 'event_date' in df.columns:
            df['has_event'] = (~df['event_date'].isna()).astype(int)
        else:
            df['has_event'] = 0
        
        # Hash encodings for top categorical event attributes
        def top_mode(series: pd.Series) -> str:
            try:
                m = series.mode()
                return m.iloc[0] if len(m) > 0 else 'unknown'
            except Exception:
                return 'unknown'
        
        # Compute per (vehicle, year_month) aggregates
        grouped = df.groupby(['vehicle_id', 'year_month'])
        monthly = grouped.agg({
            'amount': 'sum',
            'day_in_month': 'first',
            'workdays_in_month': 'first',
            'avg_monthly_kms': 'mean',
            'car_age': 'mean',
            'vehicle_type': 'first',
            'brand': 'first',
            'model': 'first',
            'fuel': 'first',
            'has_event': 'sum'
        }).reset_index()
        monthly = monthly.rename(columns={'has_event': 'event_count'})
        
        # Distinct counts
        if 'event_code' in df.columns:
            distinct_event_codes = grouped['event_code'].nunique().reset_index(name='distinct_event_codes')
            monthly = monthly.merge(distinct_event_codes, on=['vehicle_id', 'year_month'], how='left')
            top_code = grouped['event_code'].agg(top_mode).reset_index(name='top_event_code')
            monthly = monthly.merge(top_code, on=['vehicle_id', 'year_month'], how='left')
            monthly['top_event_code_hash'] = monthly['top_event_code'].astype(str).apply(hash).abs() % 1000
        else:
            monthly['distinct_event_codes'] = 0
            monthly['top_event_code_hash'] = 0
        
        if 'supplier_name' in df.columns:
            distinct_suppliers = grouped['supplier_name'].nunique().reset_index(name='distinct_suppliers')
            monthly = monthly.merge(distinct_suppliers, on=['vehicle_id', 'year_month'], how='left')
        else:
            monthly['distinct_suppliers'] = 0
        
        if 'event_status' in df.columns:
            top_status = grouped['event_status'].agg(top_mode).reset_index(name='top_event_status')
            monthly = monthly.merge(top_status, on=['vehicle_id', 'year_month'], how='left')
            monthly['top_event_status_hash'] = monthly['top_event_status'].astype(str).apply(hash).abs() % 1000
        else:
            monthly['top_event_status_hash'] = 0
        
        # Keys
        monthly['date_key'] = monthly['year_month'].astype(str).str.replace('-', '') + '01'
        monthly['date_key'] = monthly['date_key'].astype(int)
        monthly['month_date'] = monthly['year_month'].dt.start_time
        monthly = monthly.sort_values(['vehicle_id', 'month_date']).reset_index(drop=True)
        
        logger.debug(f"Maint aggregated to {len(monthly)} rows across {monthly['vehicle_id'].nunique()} vehicles")
        return monthly

    def _fit_ets(self, ts: pd.Series, seasonal: bool) -> Optional[ETSModel]:
        try:
            if seasonal and len(ts) >= self.params.seasonal_min_months:
                model = ETSModel(
                    ts,
                    error='add',
                    trend='add',
                    damped_trend=self.params.damped_trend_fallback,
                    seasonal='add',
                    seasonal_periods=12,
                )
            else:
                model = ETSModel(
                    ts,
                    error='add',
                    trend='add',
                    damped_trend=self.params.damped_trend_fallback,
                    seasonal=None,
                )
            return model.fit()
        except Exception as e:
            logger.debug(f"ETS fitting failed: {e}")
            return None

    def _fit_lgbm_quantiles(self, monthly_df: pd.DataFrame, vehicle_id: int) -> Optional[Dict]:
        data = monthly_df[monthly_df['vehicle_id'] == vehicle_id].copy()
        if len(data) < self.params.min_months_history:
            return None
        data = data.sort_values('month_date').reset_index(drop=True)
        for lag in range(1, 7):
            data[f'lag{lag}'] = data['amount'].shift(lag)
        data['month_of_year'] = data['month_date'].dt.month
        
        exog = ['day_in_month', 'workdays_in_month', 'avg_monthly_kms', 'car_age',
                'event_count', 'distinct_event_codes', 'distinct_suppliers',
                'top_event_code_hash', 'top_event_status_hash']
        
        # Fuel encoding
        if 'Fuel' in data.columns:
            data['fuel_diesel'] = (data['Fuel'] == 'Diesel').astype(int)
            exog.append('fuel_diesel')
        
        feature_cols = ['month_of_year'] + [f'lag{i}' for i in range(1, 7)] + exog
        train = data.dropna(subset=feature_cols)
        if len(train) < 6:
            return None
        X = train[feature_cols].values
        y = train['amount'].values
        models = {}
        for q in [0.1, 0.5, 0.9]:
            try:
                m = LGBMRegressor(
                    objective='quantile',
                    alpha=q,
                    n_estimators=self.params.n_estimators,
                    max_depth=self.params.max_depth,
                    num_leaves=self.params.num_leaves,
                    min_child_samples=self.params.min_child_samples,
                    subsample=self.params.subsample,
                    colsample_bytree=self.params.colsample_bytree,
                    random_state=self.params.random_state,
                    verbosity=-1,
                    force_row_wise=True
                )
                m.fit(X, y)
                models[f'p{int(q*100)}'] = m
            except Exception as e:
                logger.debug(f"LightGBM quantile {q} failed for vehicle {vehicle_id}: {e}")
                return None
        return {'models': models, 'feature_cols': feature_cols, 'last_row': data.iloc[-1].to_dict()}

    def forecast(self, daily_df: pd.DataFrame) -> pd.DataFrame:
        """
        Generate maintenance forecasts with enhanced pattern recognition and fleet calibration.
        """
        if daily_df.empty:
            logger.warning("Empty input data for maintenance forecasting")
            return pd.DataFrame()
            
        monthly_df = self._aggregate_to_monthly(daily_df)
        if monthly_df.empty:
            return pd.DataFrame()
        
        # CRITICAL: Determine forecast start date (next month from latest data)
        max_data_date = monthly_df['month_date'].max()
        forecast_start_date = max_data_date + pd.DateOffset(months=1)
        forecast_start_date = pd.Timestamp(forecast_start_date.year, forecast_start_date.month, 1)
        
        logger.info(f"Maintenance forecast alignment: starting from {forecast_start_date.strftime('%Y-%m')}")
        
        forecasts: List[Dict] = []
        vehicles = monthly_df['vehicle_id'].unique()
        
        logger.info(f"Generating maintenance forecasts for {len(vehicles)} vehicles")
        
        # Track model usage for summary
        model_summary = {'lgbm_quantile': 0, 'maintenance_pattern': 0, 'insufficient_data': 0}
        
        for vehicle_id in vehicles:
            veh_monthly = monthly_df[monthly_df['vehicle_id'] == vehicle_id].copy()
            
            if len(veh_monthly) < 3:  # Minimum viable history
                logger.debug(f"Vehicle {vehicle_id}: insufficient history ({len(veh_monthly)} months)")
                model_summary['insufficient_data'] += 1
                continue
            
            # Prepare time series
            veh_monthly = veh_monthly.sort_values('month_date')
            amounts = veh_monthly['amount']
            
            # Assess maintenance patterns
            sparsity_ratio, pattern_type = self._assess_maintenance_patterns(amounts)
            
            logger.info(f"Vehicle {vehicle_id}: {len(amounts)} months, {pattern_type} pattern (sparsity={sparsity_ratio:.3f}), total={amounts.sum():.2f}")
            
            vehicle_forecasts = None
            selected_method = None
            
            # Try LightGBM for vehicles with sufficient history
            if len(veh_monthly) >= self.params.min_months_history:
                lgbm = self._fit_lgbm_quantiles(monthly_df, vehicle_id)
                if lgbm is not None:
                    vehicle_forecasts = self._generate_maintenance_lgbm_forecasts(lgbm, veh_monthly, forecast_start_date)
                    selected_method = 'lgbm_quantile_maint'
                    model_summary['lgbm_quantile'] += 1
            
            # Fallback to maintenance-specific pattern forecasting
            if vehicle_forecasts is None:
                logger.info(f"Vehicle {vehicle_id}: Using maintenance pattern forecasting")
                vehicle_forecasts = self._generate_maintenance_pattern_forecasts(
                    amounts, vehicle_id, forecast_start_date, sparsity_ratio, pattern_type
                )
                selected_method = 'maintenance_pattern'
                model_summary['maintenance_pattern'] += 1
            
            if vehicle_forecasts is not None:
                # Add metadata to each forecast
                for forecast in vehicle_forecasts:
                    forecast['vehicle_id'] = vehicle_id
                    forecast['source_model'] = selected_method
                
                forecasts.extend(vehicle_forecasts)
        
        logger.info(f"Model selection summary: {model_summary}")
        
        if not forecasts:
            return pd.DataFrame()
        
        # Convert to DataFrame and apply fleet calibration
        result_df = pd.DataFrame(forecasts)
        result_df = self._apply_maintenance_fleet_calibration(result_df, monthly_df)
        
        logger.info(f"Generated {len(result_df)} maintenance forecast records after calibration")
        
        return result_df

    def _generate_lgbm_forecasts(self, lgbm: Dict, veh_monthly: pd.DataFrame) -> List[Dict]:
        models = lgbm['models']
        feature_cols = lgbm['feature_cols']
        last_row = lgbm['last_row']
        forecasts: List[Dict] = []
        recent = veh_monthly['amount'].tail(6).tolist()
        while len(recent) < 6:
            recent.insert(0, 0)
        last_date = pd.to_datetime(veh_monthly['month_date'].iloc[-1])

        for h in range(1, self.params.horizon_months + 1):
            fdate = last_date + pd.DateOffset(months=h)
            year, month = fdate.year, fdate.month
            days_in_month = calendar.monthrange(year, month)[1]
            workdays = len([d for d in range(1, days_in_month + 1) if calendar.weekday(year, month, d) < 5])
            current = dict(last_row)
            current['month_of_year'] = month
            current['day_in_month'] = days_in_month
            current['workdays_in_month'] = workdays
            if 'car_age' in current:
                current['car_age'] = last_row.get('car_age', 0) + h
            # Carry-forward exogenous
            for feat in ['avg_monthly_kms', 'event_count', 'distinct_event_codes', 'distinct_suppliers',
                         'top_event_code_hash', 'top_event_status_hash', 'fuel_diesel']:
                if feat in current and feat in last_row:
                    current[feat] = last_row[feat]
            # Lags
            for lag in range(1, 7):
                current[f'lag{lag}'] = recent[-lag] if lag <= len(recent) else 0
            vec = np.array([[current.get(c, 0) for c in feature_cols]])
            preds = {name: max(0, float(model.predict(vec)[0])) for name, model in models.items()}
            date_key = int(f"{year}{month:02d}01")
            forecasts.append({'date_key': date_key, 'p10_amount': preds['p10'], 'p50_amount': preds['p50'], 'p90_amount': preds['p90']})
            recent.append(preds['p50'])
            recent = recent[-6:]
        return forecasts

    def _generate_ets_forecasts(self, ets_model, veh_monthly: pd.DataFrame) -> List[Dict]:
        out: List[Dict] = []
        try:
            fc = ets_model.forecast(steps=self.params.horizon_months)
            last_date = pd.to_datetime(veh_monthly['month_date'].iloc[-1])
            # Determine floor based on last non-zero spend
            past_amounts = veh_monthly['amount']
            nonzero = past_amounts[past_amounts > 0]
            floor_val = 0.0
            if self.params.floor_pct_last_nonzero > 0 and len(nonzero) > 0:
                floor_val = float(nonzero.iloc[-1]) * self.params.floor_pct_last_nonzero
            # Growth cap setup (applied multiplicatively around previous p50)
            prev_p50 = float(past_amounts.iloc[-1]) if len(past_amounts) > 0 else 0.0
            last_actual = prev_p50
            for h in range(1, self.params.horizon_months + 1):
                fdate = last_date + pd.DateOffset(months=h)
                date_key = int(f"{fdate.year}{fdate.month:02d}01")
                raw_p50 = float(fc.iloc[h-1])
                # Apply non-negative, floor, and growth cap
                p50 = max(0.0, raw_p50)
                if floor_val > 0:
                    p50 = max(p50, floor_val)
                if self.params.growth_cap_per_month is not None and prev_p50 > 0:
                    up_cap = prev_p50 * (1 + self.params.growth_cap_per_month)
                    dn_cap = max(0.0, prev_p50 * (1 - self.params.growth_cap_per_month))
                    p50 = min(max(p50, dn_cap), up_cap)
                # Ramp-in smoothing: blend from last actual towards ETS p50 over N months
                if self.params.ramp_in_months and h <= self.params.ramp_in_months:
                    w = h / float(self.params.ramp_in_months)
                    p50 = (1 - w) * last_actual + w * p50
                # Derive bands
                out.append({'date_key': date_key, 'p10_amount': p50 * 0.85, 'p50_amount': p50, 'p90_amount': p50 * 1.15})
                prev_p50 = p50
        except Exception as e:
            logger.debug(f"ETS forecast generation failed: {e}")
        return out
    
    def _assess_maintenance_patterns(self, amounts: pd.Series) -> tuple[float, str]:
        """
        Assess maintenance-specific patterns: sparsity and regularity.
        Returns (sparsity_ratio, pattern_type).
        """
        if len(amounts) < 3:
            return 1.0, "insufficient_data"
        
        # Calculate sparsity (zero months / total months)
        zero_months = (amounts == 0).sum()
        sparsity_ratio = zero_months / len(amounts)
        
        # Maintenance pattern classification (different thresholds than tolls)
        if sparsity_ratio >= 0.9:
            pattern_type = "very_sparse"     # 90%+ zero months (annual maintenance)
        elif sparsity_ratio >= 0.7:
            pattern_type = "sparse"          # 70-90% zero months (quarterly maintenance)
        elif sparsity_ratio >= 0.4:
            pattern_type = "irregular"       # 40-70% zero months (mixed patterns)
        else:
            pattern_type = "regular"         # < 40% zero months (frequent maintenance)
        
        return sparsity_ratio, pattern_type
    
    def _generate_maintenance_pattern_forecasts(self, amounts: pd.Series, vehicle_id: int, 
                                               forecast_start_date: pd.Timestamp, sparsity_ratio: float, 
                                               pattern_type: str) -> List[Dict]:
        """
        Generate maintenance-specific forecasts based on pattern analysis.
        """
        try:
            forecasts = []
            
            # Calculate base maintenance level (conservative approach)
            non_zero = amounts[amounts > 0]
            if len(non_zero) == 0:
                # No maintenance history - use minimal forecast
                base_level = 50.0  # Minimum expected maintenance per month
                avg_when_used = base_level
            else:
                avg_when_used = non_zero.mean()
                recent_non_zero = amounts.tail(12)
                recent_non_zero = recent_non_zero[recent_non_zero > 0]
                
                if len(recent_non_zero) > 0:
                    # Weight recent maintenance more heavily
                    base_level = (recent_non_zero.mean() * 0.7 + avg_when_used * 0.3)
                else:
                    base_level = avg_when_used * 0.8  # More conservative if no recent activity
            
            # Pattern-specific forecasting logic
            if pattern_type == "very_sparse":
                # Annual/semi-annual maintenance: predict occasional spikes
                monthly_probability = 0.1  # 10% chance per month
                expected_monthly = monthly_probability * base_level
            elif pattern_type == "sparse":
                # Quarterly maintenance: more frequent but still irregular  
                monthly_probability = 0.25  # 25% chance per month
                expected_monthly = monthly_probability * base_level
            elif pattern_type == "irregular":
                # Mixed patterns: moderate regularity
                monthly_probability = 0.5   # 50% chance per month
                expected_monthly = monthly_probability * base_level
            else:
                # Regular maintenance: consistent monthly spending
                expected_monthly = base_level * 0.8  # Slightly conservative
            
            print(f"    Vehicle {vehicle_id}: pattern={pattern_type}, base_level={base_level:.2f}, expected_monthly={expected_monthly:.2f}")
            
            # Calculate maintenance probability based on pattern type and recent trends
            # Based on real data: 2025 shows declining frequency
            if pattern_type == "annual":
                monthly_probability = 0.06   # 6% chance per month (declining trend)
            elif pattern_type == "sparse":
                monthly_probability = 0.12   # 12% chance per month (declining)
            elif pattern_type == "irregular":
                monthly_probability = 0.25   # 25% chance per month (declining)
            else:  # regular
                monthly_probability = 0.35   # 35% chance per month (declining from historical)

            # Generate forecasts for each month (sporadic pattern)
            for month_idx in range(self.params.horizon_months):
                forecast_date = forecast_start_date + pd.DateOffset(months=month_idx)
                date_key = int(f"{forecast_date.year}{forecast_date.month:02d}01")
                
                # Determine if this vehicle has maintenance this month
                import random
                random.seed(int(vehicle_id) * month_idx + forecast_date.month)  # Consistent randomness
                
                # Seasonal probability adjustments (based on real data patterns)
                seasonal_factors = {
                    1: 0.6, 2: 0.5, 3: 1.6,  # Q1: Very low Jan/Feb, March peak
                    4: 1.4, 5: 1.2, 6: 0.8,  # Q2: April high, May/June lower but not extreme
                    7: 0.6, 8: 0.7, 9: 0.8,  # Q3: Summer moderate low (not extreme)
                    10: 1.3, 11: 1.1, 12: 0.7 # Q4: October peak, Nov moderate, Dec low
                }
                seasonal_prob_factor = seasonal_factors.get(forecast_date.month, 1.0)
                adjusted_probability = min(0.8, monthly_probability * seasonal_prob_factor)
                
                # Random decision: does this vehicle have maintenance this month?
                if random.random() > adjusted_probability:
                    continue  # Skip this month for this vehicle
                
                # Calculate forecast value for months WITH maintenance  
                seasonal_cost_factor = seasonal_factors.get(forecast_date.month, 1.0)
                forecast_value = expected_monthly * seasonal_cost_factor * 0.8  # Apply decline trend
                
                # Add high variation for maintenance unpredictability (matching real data range 20-834)
                variation = random.uniform(0.2, 3.5)  # Extreme variation like real data
                forecast_value *= variation
                
                # Ensure reasonable bounds (based on real data: 20.66 to 834.66)
                min_maintenance = 20.0    # Minimum like real data
                max_maintenance = base_level * 5.0   # Allow for major repairs like real data
                forecast_value = max(min_maintenance, min(max_maintenance, forecast_value))
                
                # Create forecast record with high uncertainty bands
                p50 = forecast_value
                p10 = p50 * 0.4   # 60% below (maintenance very variable)
                p90 = p50 * 2.5   # 150% above (unexpected major repairs)
                
                forecasts.append({
                    'date_key': date_key,
                    'p10_amount': p10,
                    'p50_amount': p50,
                    'p90_amount': p90
                })
            
            return forecasts
            
        except Exception as e:
            logger.warning(f"Maintenance pattern forecasting failed for vehicle {vehicle_id}: {e}")
            return []
    
    def _generate_maintenance_lgbm_forecasts(self, lgbm: Dict, veh_monthly: pd.DataFrame, 
                                           forecast_start_date: pd.Timestamp) -> List[Dict]:
        """
        Generate LightGBM forecasts with proper date alignment for maintenance.
        """
        try:
            models = lgbm['models']
            feature_cols = lgbm['feature_cols']
            last_row = lgbm['last_row']
            forecasts = []
            
            # Track recent amounts for lag features
            recent_amounts = veh_monthly['amount'].tail(6).tolist()
            
            for month_idx in range(self.params.horizon_months):
                forecast_date = forecast_start_date + pd.DateOffset(months=month_idx)
                date_key = int(f"{forecast_date.year}{forecast_date.month:02d}01")
                
                # Prepare features (simplified)
                current_features = {
                    'month_of_year': forecast_date.month,
                    'days_in_month': calendar.monthrange(forecast_date.year, forecast_date.month)[1],
                }
                
                # Add lag features
                for lag in range(1, 7):
                    if lag <= len(recent_amounts):
                        current_features[f'lag{lag}'] = recent_amounts[-lag]
                    else:
                        current_features[f'lag{lag}'] = 0
                
                # Generate predictions for each quantile
                feature_vector = np.array([[current_features.get(col, 0) for col in feature_cols]])
                predictions = {}
                
                for quantile_name, model in models.items():
                    pred = model.predict(feature_vector)[0]
                    predictions[quantile_name] = max(0, pred)  # Ensure non-negative
                
                forecasts.append({
                    'date_key': date_key,
                    'p10_amount': predictions.get('p10', 0),
                    'p50_amount': predictions.get('p50', 0),
                    'p90_amount': predictions.get('p90', 0)
                })
                
                # Update recent amounts for next iteration
                recent_amounts.append(predictions.get('p50', 0))
                recent_amounts = recent_amounts[-6:]  # Keep only last 6
            
            return forecasts
            
        except Exception as e:
            logger.warning(f"LightGBM maintenance forecasting failed: {e}")
            return []
    
    def _apply_maintenance_fleet_calibration(self, forecasts_df: pd.DataFrame, monthly_df: pd.DataFrame) -> pd.DataFrame:
        """
        Apply fleet-level calibration for maintenance forecasts to ensure realistic totals.
        """
        try:
            # Calculate recent fleet maintenance totals
            recent_months = monthly_df.groupby('month_date')['amount'].sum()
            
            # Use last 6 months for maintenance calibration (longer cycle than tolls)
            if len(recent_months) >= 6:
                recent_6m = recent_months.tail(6)
                recent_avg = recent_6m.mean()
            elif len(recent_months) >= 3:
                recent_avg = recent_months.tail(3).mean()
            else:
                recent_avg = recent_months.mean()
            
            # Get most recent month for comparison
            most_recent = recent_months.iloc[-1] if len(recent_months) > 0 else recent_avg
            
            logger.info(f"Maintenance calibration - Recent average: {recent_avg:.2f}, Most recent: {most_recent:.2f}")
            
            # Calculate current forecast totals
            forecast_totals = forecasts_df.groupby('date_key')['p50_amount'].sum()
            
            if len(forecast_totals) > 0:
                first_forecast_total = forecast_totals.iloc[0]
                
                # Target: Use recent average with conservative growth (maintenance is predictable)
                target_total = recent_avg * 1.05  # Only 5% growth for maintenance
                
                # Calculate calibration factor
                if first_forecast_total > 0:
                    calibration_factor = target_total / first_forecast_total
                    # Bound calibration to reasonable range (maintenance shouldn't vary wildly)
                    calibration_factor = max(0.2, min(2.0, calibration_factor))
                else:
                    calibration_factor = 1.0
                
                logger.info(f"Maintenance calibration - First forecast: {first_forecast_total:.2f}, Target: {target_total:.2f}")
                logger.info(f"Maintenance calibration - Applying factor: {calibration_factor:.3f}")
                
                # Apply calibration
                forecasts_df['p10_amount'] *= calibration_factor
                forecasts_df['p50_amount'] *= calibration_factor
                forecasts_df['p90_amount'] *= calibration_factor
                
                # Verify calibration
                calibrated_total = (forecasts_df[forecasts_df['date_key'] == forecast_totals.index[0]]['p50_amount'].sum())
                logger.info(f"Maintenance calibration - Calibrated first month: {calibrated_total:.2f}")
            
            return forecasts_df
            
        except Exception as e:
            logger.warning(f"Maintenance fleet calibration failed: {e}")
            return forecasts_df
