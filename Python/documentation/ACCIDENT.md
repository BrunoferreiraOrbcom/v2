# ACCIDENT Forecasting (Discrete, Rare Events)

This guide documents how ACCIDENT costs are ingested and forecasted.

## ETL mapping

ACCIDENT is sourced from FM_EVENTS where event type code maps to `ACCIDENT` in the loader CASE or via aliases like `PINS`.

- In `Sql/Data/fact_cost_line_daily.sql`, the CASE includes:
  - `WHEN et.Code = '04' THEN 'ACCIDENT'`
  - `WHEN et.Code = 'PINS' THEN 'ACCIDENT'`
- Other event codes are assigned to their respective cost types.

## Data characteristics

- Rare, irregular events; not monthly recurring costs
- Amounts can vary; month-of-year patterns (if any) are weak

## Forecasting algorithm (discrete spikes)

We use a discrete rare-event forecaster that emits at most one spike per horizon per vehicle:

- Module: `src/forecasting/accident_forecaster.py`
- Expected month-of-year per vehicle:
  - Mode (most frequent) of historical accident months; fallback: last observed accident month
- Amount baseline:
  - p50 = median of historical accident amounts (by month-of-year if available, else overall median)
  - p10/p90 = ±15% around p50 (configurable via `band_pct`)
- Alignment:
  - Forecasts start strictly after the global last actual month in the dataset
- Output:
  - At most one spike within the horizon (configurable with `max_spikes_per_horizon`)

Why discrete instead of ETS:
- ETS produces smooth monthly accruals which is not realistic for accidents
- A discrete approach better matches planning needs and avoids suggesting monthly accidents

## Validation SQL

Optional to run:

```sql
SELECT
  f.date_id,
  f.vehicle_id,
  v.vehicle_key,
  v.brand,
  v.model,
  f.p10_amount,
  f.p50_amount,
  f.p90_amount,
  f.source_model
FROM JAT_FM_ORBCOM_FORECAST.dbo.forecast_cost_monthly f
JOIN JAT_FM_ORBCOM_FORECAST.dbo.dim_vehicle v
  ON v.vehicle_id = f.vehicle_id
JOIN JAT_FM_ORBCOM_FORECAST.dbo.dim_cost_type ct
  ON ct.cost_type_id = f.cost_type_id
WHERE ct.cost_type_code = 'ACCIDENT'
  AND f.model_version = 'v1'
  AND f.horizon_months = 12
  AND f.date_id BETWEEN 202601 AND 202612
ORDER BY f.date_id, f.vehicle_id;
```

You should see at most one row per vehicle inside the horizon with `source_model = 'accident_rare_event_rule'`.

## CLI usage

```powershell
python .\src\cli_forecast_accident.py --purge --start-date 2022-01-01 --horizon-months 12 --verbose
```

Notes:
- Guardrail flags (growth-cap, floor, ramp-in) are ignored; they apply to smooth monthly models only
- Increase `--horizon-months` if the next expected month is beyond the default horizon
