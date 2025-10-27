# OTHERS Forecasting (Flat Baseline)

This guide documents how OTHERS costs are forecasted when there is no clear temporal pattern.

## Data characteristics

- Generally low, stable monthly amounts without seasonality or trend
- Example (vehicle 56): values around ~1.00 across months/years

## Forecasting algorithm (flat baseline + modes)

- Module: `src/forecasting/others_forecaster.py`
- Baseline p50 per vehicle:
  - Median of the last N months (default N=6) of amounts; fallback overall median if shorter history
- Uncertainty bands:
  - p10/p90 derived by a dynamic percentage based on recent variability (coefficient of variation),
    clamped to [10%, 30%]; fallback 15% when insufficient history
- Alignment:
  - Forecasts start strictly after the global last actual month in the dataset
- Output:
  - flat: constant monthly values over the horizon
  - annual: one spike per year in the expected month-of-year (mode of non-zero months; fallback last non-zero month)
  - historical: only emit months-of-year that occurred historically as non-zero
- Source model: `others_flat_rule`

## CLI usage

```powershell
python .\src\cli_forecast_others.py --purge --start-date 2022-01-01 --horizon-months 12 --verbose

# Annual spike mode (emit once per year, e.g., if OTHERS behaves like a yearly fee)
python .\src\cli_forecast_others.py --purge --start-date 2022-01-01 --horizon-months 12 --mode annual --verbose

# Historical months only (emit only the months-of-year that had non-zero historically)
python .\src\cli_forecast_others.py --purge --start-date 2022-01-01 --horizon-months 12 --mode historical --verbose
```

Notes:
- Guardrail flags (growth-cap, floor, ramp-in) are ignored for this flat model.
- Per-vehicle INFO logs show the baseline p50 and band used.

## Validation SQL

```sql
SELECT
  f.date_id,
  f.vehicle_id,
  v.vehicle_key,
  f.p10_amount,
  f.p50_amount,
  f.p90_amount,
  f.source_model
FROM JAT_FM_ORBCOM_FORECAST.dbo.forecast_cost_monthly f
JOIN JAT_FM_ORBCOM_FORECAST.dbo.dim_vehicle v ON v.vehicle_id = f.vehicle_id
JOIN JAT_FM_ORBCOM_FORECAST.dbo.dim_cost_type ct ON ct.cost_type_id = f.cost_type_id
WHERE ct.cost_type_code = 'OTHERS'
  AND f.model_version = 'v1'
  AND f.horizon_months = 12
ORDER BY f.vehicle_id, f.date_id;
```

Expected: one row per vehicle for each horizon month with `source_model = 'others_flat_rule'` and near-constant p50.
