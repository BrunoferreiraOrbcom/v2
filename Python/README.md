# Fleet Cost Forecast Pipeline

This module implements production-friendly cost forecasting for your fleet using **advanced machine learning algorithms**. Currently supports **Fuel** and **Tolls** cost types with intelligent feature engineering.

**Core Algorithms**: 
- **Fuel**: LightGBM Quantile Regression with ETS seasonal fallback
- **Tolls**: Enhanced volatility-aware model selection with fleet calibration (v2.0)

**Key Innovation**: Fleet-level calibration system ensures realistic forecasts by correcting systematic over-estimation while preserving relative patterns.

The system reads historical daily amounts from SQL Server, enriches with calendar and usage features, aggregates to monthly per-vehicle, fits quantile models with sequential future generation, and writes monthly forecasts into `dbo.forecast_cost_monthly` (one row per month, using date_id=YYYYMM).

## Documentation

See the full guide in `documentation/FORECASTING.md`.

## Files

- `src/config.py` – Loads environment variables for DB connection and algorithm parameters
- `src/db.py` – SQLAlchemy + pyodbc engine setup  
- `src/repos/costs_repository.py` – Fuel data access (enriched features: calendar, mileage, vehicle attributes)
- `src/repos/tolls_repository.py` – Tolls data access (route patterns, usage classification, timing analysis)
- `src/utils/dates.py` – Date helpers
- `src/forecasting/fuel_forecaster.py` – Fuel LightGBM quantiles + ETS seasonal fallback
- `src/forecasting/tolls_forecaster.py` – Tolls LightGBM with route intelligence and usage pattern analysis
- `src/cli_forecast_fuel.py` & `cli_forecast_tolls.py` – CLI entry points

## Environment

Create a `.env` file next to `Python/requirements.txt` or export env vars.

Example `.env`:
# The forecast table date column to use (date_id expects YYYYMM in your setup)
FORECAST_DATE_COLUMN=date_id
FORECAST_TABLE=forecast_cost_monthly

```
SQL_SERVER=YOUR_SQL_HOST_OR_INSTANCE
SQL_DATABASE=YOUR_DB
# Either Windows auth (omit below) or SQL auth:
# SQL_USERNAME=sa
# SQL_PASSWORD=yourStrong(!)Password
SQL_ODBC_DRIVER=ODBC Driver 17 for SQL Server
SQL_TRUST_SERVER_CERTIFICATE=true

# Optional overrides
MODEL_VERSION=v1
SOURCE_MODEL=lgbm_quantile
HORIZON_MONTHS=6
MIN_MONTHS_HISTORY=12

# Fuel identification (optional if names exist in dim)
# FUEL_COST_TYPE_ID=5
FUEL_COST_TYPE_CODES=FUEL, FUEL_COST, COMBUSTIVEL
```

## Run (PowerShell)

From the `Python` folder (after installing requirements into your active environment):

```powershell
# Fuel forecasting (6-month horizon)
python .\cli_forecast_fuel.py --horizon-months 6 --verbose

# Tolls forecasting (12-month horizon)
python .\cli_forecast_tolls.py --horizon-months 12 --verbose
```

Optional arguments:

- `--start-date YYYY-MM-DD`
- `--end-date YYYY-MM-DD`
- `--horizon-months N`
- `--min-months-history N`
- `--verbose` (INFO logs) or `--debug` (per-vehicle logs)
- Purge controls: `--purge`, `--purge-only`, `--purge-from YYYYMM`, `--purge-to YYYYMM`

## Output

Inserts rows into `dbo.forecast_cost_monthly` with monthly p10/p50/p90 amounts per vehicle and metadata (`horizon_months`, `model_version`, `source_model`).

## Recent Enhancements (v2.0)

### 🎯 **Tolls Forecasting Breakthrough (October 2025)**
- **Fleet Calibration**: Automatic correction of systematic over-estimation (typically 70-80% reduction)
- **Reality Anchoring**: Hard calibration to actual recent performance vs database aggregation discrepancies
- **Tolls-Optimized Models**: Specialized algorithms for sparse usage patterns and route variability
- **Production Validation**: €1,350-1,465 monthly totals (realistic vs previous €5,000+ over-estimates)

### **Command for Calibrated Forecasts**
```powershell
# Recommended production command
python src\cli_forecast_tolls.py --purge --verbose --horizon 12
```

## Algorithm Notes

- **Fuel**: LightGBM Quantile Regression with ETS seasonal fallback
- **Tolls**: Volatility-aware model selection (tolls_specific → enhanced_ets → tolls_trend → seasonal_naive) 
- **Fleet Calibration**: Proportional scaling to match real fleet totals while preserving relative patterns
- **Global Date Alignment**: Ensures all forecasts start from current month forward (no past-date errors)  
- **Sequential Future Generation**: Each forecast step updates lag features with previous predictions, maintaining temporal consistency
- **Enriched Feature Engineering**: Calendar effects, vehicle usage patterns, route intelligence (tolls), and usage classification
- **Two-Tier Model Selection**: Automatic fallback from LightGBM to ETS based on data sufficiency and training success
- The CLI logs monthly fleet totals (p10/p50/p90) and model selection statistics for transparency