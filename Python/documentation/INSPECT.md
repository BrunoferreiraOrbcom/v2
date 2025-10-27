# INSPECT Forecasting (Annual, Discrete)

This guide documents how INSPECT costs are ingested and forecasted.

## ETL and source mapping

INSPECT is sourced from FM_EVENTS where the event type code is `IPO`.

- In `Sql/Data/fact_cost_line_daily.sql`, INSPECT rows are built via a dedicated UNION that:
  - Filters `et.Code = 'IPO'`
  - Aggregates by vehicle and year, selecting `MIN(dd.date_id)` as the row date to ensure at most one inspection row per vehicle-year
  - Maps the cost code to `'INSPECT'`
- All other event types map via a CASE expression; note specifically:
  - `PINS` maps to `ACCIDENT`
  - `IPO` (INSPECT) is excluded from the first SELECT and handled in the special UNION

This guarantees a single annual INSPECT record per vehicle when it occurs.

## Data characteristics

- One inspection per year per vehicle (some years may be skipped)
- Strong month-of-year regularity by vehicle (e.g., Mar, Jul, Aug, Sep depending on vehicle)
- Amount is fairly stable per vehicle-month across years (robust medians)

## Forecasting algorithm (discrete spikes)

We use a discrete, event-based forecaster that emits spikes only in the expected inspection month(s):

- Module: `src/forecasting/inspect_forecaster.py`
- Expected month-of-year per vehicle is inferred from history:
  - Mode (most frequent) of past non-zero inspection months
  - Fallback: most recent observed inspection month when history is short
- Amount baseline:
  - p50 = median of past non-zero amounts for that month-of-year (fallback: median of all non-zero amounts)
  - p10/p90 = ±15% around p50 (configurable via `band_pct`)
- Alignment:
  - Forecasts start strictly after the global last actual month in the dataset
- Output:
  - Only months matching the expected month-of-year within the horizon receive a forecast row (≈ one spike per vehicle-year)

Why discrete instead of ETS:
- ETS produces smooth monthly accruals, which is not faithful to the operational reality of inspections
- A rule-based discrete approach is transparent, robust with sparse histories, and aligns with planning needs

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
WHERE ct.cost_type_code = 'INSPECT'
  AND f.model_version = 'v1'
  AND f.horizon_months = 12
  AND f.date_id BETWEEN 202601 AND 202612
ORDER BY f.date_id, f.vehicle_id;
```

You should see ~1 row per vehicle inside the horizon at the expected month-of-year with `source_model = 'inspect_annual_rule'`.

## CLI usage

```powershell
python .\src\cli_forecast_inspect.py --purge --start-date 2022-01-01 --horizon-months 12 --verbose
```

Notes:
- Guardrail flags (growth-cap, floor, ramp-in) are ignored for INSPECT (kept for CLI compatibility only)
- Increase `--horizon-months` if the next expected inspection month lies beyond the default horizon

## Troubleshooting

- “No forecasts generated” for a vehicle: the next expected month may be outside the chosen horizon; increase `--horizon-months`
- Amount looks off: median is computed over that vehicle’s month-of-year; verify facts and outliers
- Wrong month: history may be too short; the forecaster falls back to the most recent observed month if the mode is not reliable
