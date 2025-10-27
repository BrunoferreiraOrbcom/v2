# Fleet Forecasting Pipeline

This document explains the end-to-end monthly fuel forecasting process implemented in this repository, including data flow, features, models, outputs, and how to run and troubleshoot it.

[This file was moved from `Python/FORECASTING.md`.]

## Overview

- **Target**: Monthly costs per vehicle across multiple cost types: Fuel, Tolls, Maintenance, Inspect, Accident, Others, and Taxes; outputs are probabilistic (p10, p50, p90) with a 3–12 month horizon.
- **Algorithms**: LightGBM Quantile Regression (primary for rich series like Fuel/Tolls) with ETS fallback; per-type models for sparse series: discrete spikes for Inspect/Accident/Taxes, ETS-only with guardrails for Others.
- **Data source**: SQL Server DWH tables
  - `dbo.fact_cost_line_daily` (daily cost lines)
  - `dbo.dim_date` (calendar; `date_id` as `YYYYMMDD`)
  - `dbo.dim_cost_type` and `dbo.dim_vehicle`
  - Fleet mileage and tolls expense tables for enriched features
- **Output table** (created under `Sql/Schema/`):
  - `dbo.forecast_cost_monthly`
    - Columns: `date_id (YYYYMM)`, `vehicle_id`, `cost_type_id`, `p10_amount`, `p50_amount`, `p90_amount`, `horizon_months`, `model_version`, `generated_at`, `source_model`
    - Unique index: `(vehicle_id, date_id, cost_type_id, horizon_months, model_version)`
    - Supports both fuel (cost_type_id=1) and tolls (cost_type_id=2) forecasts

## Data flow

1. Load daily fact rows for the requested cost type and date range, enriched with calendar and vehicle attributes.
  - Calendar: `day_in_month`, `workdays_in_month` (Mon–Fri count per month)
  - Vehicle/usage: `avg_monthly_kms`, `car_age` (in months), `fuel` (diesel/gasoline), plus static descriptors (vehicle_type, brand, model)
  - Mileage is sourced from the fleet mileage table/view and joined by vehicle and date.
2. Aggregate to monthly per vehicle (sum of `amount`) and roll corresponding feature values to month-level. The month key is the first day of month, stored internally as `date_key = YYYYMMDD`.
3. Train model(s) per vehicle using monthly history and forecast `h` months ahead.
4. Store per-vehicle forecasts to `dbo.forecast_cost_monthly` with `date_id = YYYYMM` and metadata.

## Algorithms and why we use them

### Core algorithm: LightGBM Quantile Regression (Fuel/Tolls)

**Objective**: Instead of predicting a single point estimate, we directly model the quantiles (p10, p50, p90) of the cost distribution using quantile regression.

**Mathematical Foundation**:
- For quantile τ ∈ {0.1, 0.5, 0.9}, we minimize the asymmetric loss function:
  ```
  L_τ(y, ŷ) = Σ ρ_τ(y_i - ŷ_i)
  where ρ_τ(u) = u(τ - I(u < 0))
  ```
- This gives us native uncertainty quantification without assumptions about error distributions
- Each quantile model learns different aspects: p10 captures pessimistic scenarios, p50 is the median forecast, p90 represents optimistic scenarios

**Sequential Future Generation**:
1. **Lag Feature Updates**: For each forecast step h, we update lag features with previously predicted p50 values
2. **Exogenous Feature Projection**: Calendar features computed deterministically, usage features carried forward or incremented
3. **Iterative Forecasting**: Each month's prediction becomes input for the next month's lag features

Why: Fuel and Tolls have more observations and richer exogenous features (usage, calendar, route patterns), where gradient-boosted trees capture non-linear interactions and provide robust quantile estimates.

### Fallback algorithm: ETS (Error, Trend, Seasonality)

**When Used**: When insufficient data for LightGBM (< min_months_history) or LightGBM training fails

**Mathematical Model**:
- **Additive Model**: `y_t = l_t + s_t + ε_t`
- **Seasonal Component**: Period = 12 months (yearly seasonality)
- **State Space Form**:
  ```
  l_t = l_{t-1} + α·ε_t
  s_t = s_{t-12} + γ·ε_t
  ŷ_{t+h} = l_t + s_{t+h-12}
  ```
- **Quantile Derivation**: From ETS point forecast ŷ, derive p10 = 0.85·ŷ, p50 = ŷ, p90 = 1.15·ŷ

Why: ETS is simple, robust, and works with little data. We use it whenever history is short, boosting fails, or patterns are mostly level/seasonal.

## Enhanced Fuel Forecasting (v2)

### Multi-Method Approach with Intelligent Selection

The fuel forecasting system has been enhanced with a sophisticated **volatility-aware model selection** that automatically chooses the most appropriate algorithm based on data characteristics.

#### Volatility Assessment
- **Coefficient of Variation (CV)** = standard deviation / mean
- **High Volatility (CV > 0.4)**: Robust Trend Method
- **Normal Volatility (CV ≤ 0.4)**: ETS Method with seasonal detection

#### Enhanced ETS Method
**Improvements over basic ETS**:
- **Missing Month Handling**: Automatically fills gaps using interpolation
- **Adaptive Seasonal Detection**: Statistical analysis of monthly patterns
  - Requires 24+ months for full seasonal modeling
  - 15-23 months: Trend-only modeling  
  - <15 months: Conservative approach
- **Growth Constraints**: 15% maximum monthly growth (configurable)
- **API Compatibility**: Handles different statsmodels versions

**Seasonal Detection Logic**:
```python
if data_length >= 24:
    seasonal_strength = monthly_variance / total_variance
    if seasonal_strength > 0.15:  # Strong seasonality
        use_additive_seasonal_model()
    elif seasonal_strength > 0.05:  # Weak seasonality  
        use_weak_seasonal_model()
else:
    use_trend_only_model()
```

#### Robust Trend Method (New)
**For Volatile Series (CV > 0.4)**:
- **Rolling Median Smoothing**: Reduces impact of outliers
- **Short-Term Trend Analysis**: Uses recent 6-8 months vs 12+ months
- **Conservative Slope Constraints**: 5% maximum monthly growth
- **Dampening Factor**: 30% reduction in trend strength for long-term forecasts

**Mathematical Approach**:
```python
# Step 1: Smooth volatile data
y_smooth = y.rolling(window=6).median()

# Step 2: Linear regression on recent data
recent_data = y_smooth.tail(8)  # Last 8 months
slope, intercept = linear_regression(recent_data)

# Step 3: Apply constraints
max_change = recent_mean * 0.05  # 5% cap
slope = clip(slope, -max_change, max_change) * 0.7  # Dampen by 30%

# Step 4: Generate forecasts
forecasts = [max(0, intercept + slope * h) for h in range(1, horizon+1)]
```

#### Fleet Impact Considerations
**Key Insight**: Total fuel costs can increase due to fleet expansion rather than fuel price inflation.

**Per-Vehicle Analysis**:
- Monitor **per-vehicle trends** for underlying fuel cost changes
- **Fleet size changes** create step-function increases in total costs
- **Forecast interpretation** should consider fleet planning context

**Example Analysis**:
```
Month     Vehicles  Total Cost  Per-Vehicle  Analysis
2025-09      24       4,181        174      Baseline
2025-10      28       4,706        168      +4 vehicles, stable per-vehicle cost
2026-01      28       4,858        173      Fleet stable, slight per-vehicle increase
```

#### Model Selection Logic
```python
# Enhanced selection logic in fuel_forecaster.py
def select_forecasting_method(y_series):
    cv = y_series.std() / y_series.mean()
    
    if cv > 0.4:  # High volatility
        return robust_trend_method(y_series)
    else:  # Normal volatility
        try:
            return ets_method_with_seasonality(y_series)
        except SeasonalError:
            return ets_method_trend_only(y_series)
        except APIError:
            return naive_fallback(y_series)
```

#### Performance Improvements
- **Reduced API Errors**: Handles statsmodels version differences
- **No More Naive Fallbacks**: Robust methods prevent flat forecasts  
- **Faster Processing**: Optimized preprocessing and model selection
- **Better Accuracy**: Volatility-aware approach improves forecast quality

### Per-type models for small/sparse series
For cost types with few points per vehicle and limited exogenous signal, we use per-type models:
- Damped trend to avoid runaway growth
- Per-step growth caps and a floor based on last non-zero
- Optional ramp-in months to smooth the handoff from actuals
- Optional alignment so forecasts start strictly after the global last actual month

Modules:
- `src/forecasting/inspect_forecaster.py` (discrete annual spikes)
- `src/forecasting/accident_forecaster.py` (discrete rare event)
- `src/forecasting/taxes_forecaster.py` (discrete annual spikes)
- `src/forecasting/others_forecaster.py` (ETS-only with guardrails)

Note: the old shared `small_series_forecaster.py` has been removed in favor of per-type modules for clarity and future customization.

INSPECT is modeled as a discrete annual event:
- We emit spikes only in the expected inspection month-of-year per vehicle (mode of history or last observed month)
- p50 is the median historical amount for that month; p10/p90 are ±15%
- Guardrail flags (growth-cap, floor, ramp-in) are ignored for INSPECT

ACCIDENT is modeled as a discrete rare event:
- We emit at most one spike per vehicle within the horizon (configurable), not monthly accruals
- Expected month-of-year per vehicle is the mode of past accident months (fallback: last event month)
- p50 is the median historical amount for that month (fallback: overall median); p10/p90 are ±15%
- Guardrail flags (growth-cap, floor, ramp-in) are ignored for ACCIDENT

### Feature engineering pipeline

**Temporal Features**:
- **Lag Features**: `lag1` through `lag6` (previous 6 months of target variable)
- **Seasonal Features**: `month_of_year` (1-12) to capture seasonal patterns
- **Calendar Features**: `day_in_month`, `workdays_in_month` for exposure effects

**Exogenous Features**:
- **Usage Intensity**: `avg_monthly_kms` (vehicle utilization proxy)
- **Vehicle Characteristics**: `car_age` (months), fuel type, vehicle type, brand, model
- **Tolls-Specific**: Route patterns, personal vs business classification, trip timing

**Feature Preprocessing**:
- **Categorical Encoding**: One-hot encoding for fuel types, route hashing for tolls
- **Missing Value Handling**: Forward-fill for usage metrics, interpolation for calendar features
- **Normalization**: LightGBM handles this internally via tree-based splits

## Features and models

We use a **two-tier approach** per vehicle:

- **LightGBM Quantile Regression** (primary)
  - **Algorithm**: Gradient boosting with quantile loss function (τ ∈ {0.1, 0.5, 0.9})
  - **Hyperparameters**: Tuned for small monthly datasets
    - `n_estimators=100`, `max_depth=6`, `num_leaves=31`
    - `min_child_samples=5` (prevents overfitting on small datasets)
    - `subsample=0.8`, `colsample_bytree=0.8` (regularization)
    - `verbosity=-1`, `force_row_wise=True` (reduces warnings)
  - **Feature Set**:
    - **Temporal**: Month-of-year (1–12), lagged targets (`lag1..lag6`)
    - **Calendar**: `day_in_month`, `workdays_in_month` (exposure effects)
    - **Usage**: `avg_monthly_kms` (utilization proxy), `car_age` (depreciation proxy)
    - **Vehicle**: Fuel type encoding, vehicle attributes
    - **Tolls-Specific**: Route patterns, personal/business classification, trip timing
  - **Sequential Forecasting**: Each forecast step updates lag features with p50 from previous step
  - **Advantages**: Native quantile modeling, handles non-linear relationships, robust to outliers

- **ETS Seasonal Additive Fallback** (secondary)
  - **Algorithm**: Exponential smoothing state space model
  - **Model Selection**:
    - **Seasonal ETS**: Used when `history >= 18 months` (seasonal_min_months)
    - **Non-seasonal ETS**: Used for shorter histories
  - **Mathematical Form**: `y_t = l_t + s_t + ε_t` (additive components)
  - **State Equations**:
    - Level: `l_t = l_{t-1} + α·ε_t`
    - Seasonal: `s_t = s_{t-12} + γ·ε_t` (12-month period)
  - **Forecasting**: `ŷ_{t+h} = l_t + s_{t+h-12}` (seasonal naive for seasonal component)
  - **Quantile Approximation**: p10 = 0.85·ŷ, p50 = ŷ, p90 = 1.15·ŷ (±15% bands)
  - **Use Cases**: Vehicles with insufficient data, LightGBM training failures, very regular patterns

### Model Selection Strategy

**Decision Tree**:
1. **Check Data Sufficiency**: `history_length >= min_months_history` (default: 12 months)
2. **Attempt LightGBM**: Try quantile regression training
   - **Success**: Use `lgbm_quantile` or `lgbm_quantile_tolls`
   - **Failure**: Fall back to ETS
3. **ETS Model Selection**:
   - **Long History** (`>= 18 months`): Try seasonal ETS → `ets_additive_seasonal`
   - **Short History** or **Seasonal Failure**: Use simple additive ETS → `ets_additive`
   - **All Failures**: Record as `ets_fallback`

**Performance Implications**:
- **LightGBM**: Best for vehicles with rich feature diversity and complex patterns
- **Seasonal ETS**: Good for vehicles with clear yearly cycles and limited features
- **Simple ETS**: Baseline for sparse data or irregular patterns

The chosen model per row is recorded in `source_model` for traceability and performance analysis.

### Exogenous features and future value generation

### Future Feature Generation Algorithm

**Deterministic Features** (calculated exactly):
- **`day_in_month`**: `calendar.monthrange(year, month)[1]` (28–31 days)
- **`workdays_in_month`**: Count weekdays Mon–Fri using `calendar.weekday()`
  ```python
  workdays = len([d for d in range(1, days_in_month + 1) 
                 if calendar.weekday(year, month, d) < 5])
  ```
- **`car_age`**: Linear increment `last_age + horizon_months`

**Carried-Forward Features** (persistence assumption):
- **`avg_monthly_kms`**: Latest observed value (could be enhanced with trend/seasonal modeling)
- **Vehicle Attributes**: `fuel`, `vehicle_type`, `brand`, `model` (static over forecast horizon)

**Tolls-Specific Features**:
- **`route_hash`**: Most common route pattern from latest period
- **`personal_rate`**: Latest observed personal vs business ratio
- **`trip_count`**: Carried forward (could be modeled with usage patterns)
- **`trip_duration_hours`**: Average from latest period
- **`start_hour`**: Typical timing pattern maintained

**Enhancement Opportunities**:
- **KMs Forecasting**: Could use separate time series model for `avg_monthly_kms`
- **Holiday Calendar**: Integrate local holidays into `workdays_in_month` calculation
- **Dynamic Route Patterns**: Model route preference changes over time

Notes:
- If you maintain a holiday calendar, we can swap in a function that accounts for regional holidays when computing workdays.
- If you prefer a dynamic forecast for `avg_monthly_kms` (trend/seasonality), we can model this series separately and feed the projection here.

## CLI usage

Entry point: `Python/cli_forecast_fuel.py`

Common options:
- `--start-date YYYY-MM-DD` and `--end-date YYYY-MM-DD`: history window; default is last ~2 years ending today.
- `--horizon-months N`: forecast horizon (default from config; e.g., 6 or 12).
- `--min-months-history N`: minimum history needed before attempting advanced models (default from config).
- `--verbose`: enable informative logs.
- `--debug`: enable detailed per-vehicle logs.
- Purge controls:
  - `--purge`: delete existing rows for the same `(model_version, cost_type_id, horizon, date range)` before inserting.
  - `--purge-only`: just delete (no forecasting).
  - `--purge-from YYYYMM`, `--purge-to YYYYMM`: restrict purge to a date window.

Examples (PowerShell):

```powershell
# Run 12-month horizon with verbose logs
python .\cli_forecast_fuel.py --horizon-months 12 --verbose

# Deep dive logs
python .\cli_forecast_fuel.py --horizon-months 12 --debug

# Rebuild a clean set of rows for 2026 with your current model version
python .\cli_forecast_fuel.py --purge --purge-from 202601 --purge-to 202612 --horizon-months 12 --verbose

# Use a fixed early start date for stronger seasonality learning
python .\cli_forecast_fuel.py --purge --start-date 2022-01-01 --horizon-months 12 --verbose

# Tolls forecasting with route intelligence
python .\cli_forecast_tolls.py --purge --start-date 2022-01-01 --horizon-months 12 --verbose

# INSPECT (discrete annual spikes)
python .\src\cli_forecast_inspect.py --purge --start-date 2022-01-01 --horizon-months 12 --verbose
```

## Enhanced Diagnostics and Troubleshooting

### Volatility Analysis Logs
When running with `--verbose`, look for these diagnostic messages:

```
INFO fuel_forecaster - Vehicle volatility (CV): 0.479 - HIGH
INFO fuel_forecaster - Using robust trend method for volatile data
INFO fuel_forecaster - Robust trend model: slope=8.44, forecast range=[254.17, 347.06]
```

**Interpretation**:
- **CV < 0.4**: Normal volatility → ETS method selected
- **CV > 0.4**: High volatility → Robust trend method selected
- **Forecast range**: Validates that forecasts show variation (not flat)

### Model Selection Monitoring
Monitor which methods are being used across your fleet:

```sql
-- Count model types in recent forecasts
SELECT source_model, COUNT(*) as vehicle_count
FROM dbo.forecast_cost_monthly 
WHERE cost_type_id = 1 AND generated_at > DATEADD(day, -1, GETDATE())
GROUP BY source_model
ORDER BY vehicle_count DESC
```

**Expected Distribution**:
- `ets_additive_strength_X.XX`: Vehicles with strong seasonal patterns
- `ets_trend_only_strength_0.00`: Vehicles with trends but no seasonality  
- `robust_trend`: Vehicles with high volatility (CV > 0.4)
- `ets_simple_damped`: ETS fallback when seasonal modeling fails

### Forecast Quality Checks

#### 1. Flat Forecast Detection
```sql
-- Identify vehicles with potentially flat forecasts
SELECT vehicle_id, 
       MIN(p50_amount) as min_forecast,
       MAX(p50_amount) as max_forecast,
       MAX(p50_amount) - MIN(p50_amount) as forecast_range
FROM dbo.forecast_cost_monthly 
WHERE cost_type_id = 1 AND model_version = 'v1'
GROUP BY vehicle_id
HAVING MAX(p50_amount) - MIN(p50_amount) < 10  -- Very little variation
ORDER BY forecast_range
```

#### 2. Per-Vehicle Growth Analysis  
```sql
-- Analyze per-vehicle vs total cost trends
WITH vehicle_costs AS (
    SELECT date_id, 
           COUNT(DISTINCT vehicle_id) as vehicle_count,
           SUM(p50_amount) as total_forecast,
           AVG(p50_amount) as avg_per_vehicle
    FROM dbo.forecast_cost_monthly 
    WHERE cost_type_id = 1 AND model_version = 'v1'
    GROUP BY date_id
)
SELECT *, 
       LAG(total_forecast) OVER (ORDER BY date_id) as prev_total,
       LAG(avg_per_vehicle) OVER (ORDER BY date_id) as prev_avg_per_vehicle,
       vehicle_count - LAG(vehicle_count) OVER (ORDER BY date_id) as fleet_change
FROM vehicle_costs
ORDER BY date_id
```

### Common Issues and Solutions

#### Issue: All forecasts are identical (flat)
**Symptoms**: All vehicles show same forecast value repeated
**Cause**: All models falling back to naive method
**Solution**: Check volatility logs and API compatibility

#### Issue: Unrealistically high growth
**Symptoms**: Forecasts 20-30% higher than recent actuals
**Investigation**: 
1. Check if fleet size increased recently
2. Calculate per-vehicle trends vs total trends  
3. Review volatility coefficients in logs

#### Issue: No seasonal patterns in forecasts  
**Symptoms**: Smooth trends without seasonal variation
**Cause**: Insufficient data for seasonal detection or high volatility
**Solution**: Verify data length (need 24+ months) and CV values

# Inspect/Accident/Taxes (Discrete) and Others (Flat)
python .\src\cli_forecast_inspect.py --purge --start-date 2022-01-01 --horizon-months 12 --verbose
python .\src\cli_forecast_accident.py --purge --start-date 2022-01-01 --horizon-months 12 --verbose
python .\src\cli_forecast_others.py --purge --start-date 2022-01-01 --horizon-months 12 --verbose
python .\src\cli_forecast_taxes.py --purge --start-date 2022-01-01 --horizon-months 12 --verbose
```

During a run, the CLI also logs monthly fleet totals (p10/p50/p90) to help spot anomalies at a glance.

## Configuration

The configuration is read by `src/config.py` (via environment variables or `.env`). Key settings:
- Database: server, database, username/password or integrated auth, ODBC driver, trust server certificate.
- Forecasting: `HORIZON_MONTHS`, `MIN_MONTHS_HISTORY`, `MODEL_VERSION`, `SOURCE_MODEL` label.
- Target table and date column: `FORECAST_TABLE` (default: `forecast_cost_monthly`), `FORECAST_DATE_COLUMN` (default: `date_id`).
- **Fuel mapping**: `FUEL_COST_TYPE_ID` or `FUEL_COST_TYPE_CODES` (default: `FUEL,FUEL_COST,COMBUSTIVEL`)
- **Tolls mapping**: `TOLLS_COST_TYPE_ID` or `TOLLS_COST_TYPE_CODES` (default: `TOLLS,TOLL,PORTAGENS`)

## Guardrails and validation

- Deviation warning: After forecasting, the CLI compares the first forecast month’s total p50 vs trailing 6-month actual mean and logs a warning if the deviation exceeds 15%.
- Delete-then-insert upsert: Before inserting, we delete existing rows for the same keys within the forecast date window to avoid duplicates.
- Vehicle coverage: You can cross-check vehicle counts pre/post handoff with the provided SQL in `Sql/Data/check_fuel.sql`.

## Output schema details

`dbo.forecast_cost_monthly`
- `date_id`: `YYYYMM` integer (FK to `dim_date`)
- `vehicle_id`: FK to `dim_vehicle`
- `cost_type_id`: FK to `dim_cost_type`
- `p10_amount`, `p50_amount`, `p90_amount`: non-negative floats
- `horizon_months`: integer
- `model_version`: string (e.g., `v1`)
- `generated_at`: `SYSUTCDATETIME()` default
- `source_model`: string, captures the model used for the row

## Troubleshooting

- Editor shows missing imports (pandas/numpy/etc.): Ensure your VS Code Python interpreter is the same environment where you installed dependencies. Corporate environments may require a custom CA bundle or internal index for `pip`.
- No forecast rows inserted: Check the CLI logs with `--verbose` and validate purge filters (`model_version`, `horizon_months`, date range) and `FORECAST_DATE_COLUMN`.
- Totals don’t match app: Confirm the exact `cost_type_id` or the set of IDs defining your FuelCosts. We can adjust the repo to resolve and include multiple types.
 - Sudden level shifts in first forecast month: The CLI emits a deviation warning if the first p50 differs by >15% from the trailing 6-month mean of actuals; if triggered, verify recent ETL or scope changes.

## Extensibility

- Other cost types (tolls, taxes, maintenance) can reuse the same pipeline by changing the cost_type mapping and, if needed, minor feature tweaks.
- Fleet-level baseline with allocation: For very sparse per-vehicle history, you can forecast at the fleet level and allocate by recent shares to ensure total consistency.
- Model tracking: Hook in MLflow or similar to log runs, hyperparameters, and metrics.
 - External drivers: Add a monthly fuel price index and join by `YYYYMM` to capture market effects; the repository and forecaster are structured to accept additional exogenous features.

## File map

**Core Components**:
- `src/config.py`: Configuration loader (database, forecasting parameters)
- `src/db.py`: SQLAlchemy engine and connection management
- `src/utils/dates.py`: Date/key transformation utilities

**Fuel Forecasting**:
- `src/cli_forecast_fuel.py` & `cli_forecast_fuel.py`: CLI entry points
- `src/forecasting/fuel_forecaster.py`: Fuel-specific LightGBM + ETS implementation
- `src/repos/costs_repository.py`: Fuel data access (enriched features, forecasts, purge)

**Tolls Forecasting**:
- `src/cli_forecast_tolls.py` & `cli_forecast_tolls.py`: CLI entry points
- `src/forecasting/tolls_forecaster.py`: Tolls-specific with route intelligence
- `src/repos/tolls_repository.py`: Tolls data access (route patterns, usage classification)

**Database Schema**:
- `Sql/Schema/forecast_cost_monthly.sql`: Unified forecast table schema
- `Sql/Data/check_fuel.sql`, `Sql/Data/check_tolls.sql`: Diagnostic queries

**Documentation**:
- `documentation/FORECASTING.md`: This comprehensive guide
- `documentation/TOLLS.md`: Tolls-specific features and usage

## License & ownership

This code is intended for internal use within your organization’s data platform. Ensure credentials and connection strings are handled securely. 