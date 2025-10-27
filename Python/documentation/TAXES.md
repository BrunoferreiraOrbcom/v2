# TAXES Forecasting (Discrete Annual)

This guide documents how TAXES costs are ingested and forecasted.

## Data characteristics

- Taxes typically occur once per year per vehicle
- Amounts can vary by vehicle and year; some years may be missing for certain vehicles

## Repository query

The TAXES repository uses this enriched query to load monthly data with context:

- Mileage deltas (avg monthly kms by year/month)
- Event context (event code/description/date, supplier, status)

```sql
WITH MileageDiff AS (
    SELECT
        FleetId,
        YEAR([Data]) AS [Year],
        MONTH([Data]) AS [Month],
        IIF(Kms - LAG(Kms) OVER (PARTITION BY FleetId ORDER BY [Data]) <= 0, NULL, Kms - LAG(Kms) OVER (PARTITION BY FleetId ORDER BY [Data])) AS KmsDiff
    FROM
        JAT_FM_ORBCOM_AI.dbo.FM_FLEET_MILEAGE
), EventsData AS (
    SELECT 
        FleetId,
        evt.Code AS event_code,
        ev.Description AS event_description,
        EventDate AS event_date,
        s.Name AS supplier_name,
        stat.Code AS event_status
    FROM JAT_FM_ORBCOM_AI.dbo.FM_EVENTS ev
    INNER JOIN JAT_FM_ORBCOM_AI.dbo.FM_EVENT_TYPE evt 
        ON evt.ID = ev.EventTypeId
    LEFT JOIN JAT_FM_ORBCOM_AI.dbo.FM_SUPPLIERS s 
        ON s.ID = ev.SupplierId
    LEFT JOIN JAT_FM_ORBCOM_AI.dbo.FM_STATUS stat
        ON stat.ID = ev.StatusId
) 
SELECT d.[date] AS dt,
       f.date_id AS date_key,
       f.vehicle_id,
       v.vehicle_key,
       CAST(f.amount AS FLOAT) AS amount,
       d.day_in_month,
       d.workdays_in_month,
       (
            SELECT AVG(KmsDiff)
            FROM MileageDiff
            WHERE MileageDiff.Year = d.year
                AND MileageDiff.Month = d.Month
                AND MileageDiff.FleetId = v.vehicle_key
       ) AS avg_monthly_kms,
       (d.year - v.manufacture_year) car_age,
       v.vehicle_type,
       v.brand,
       v.model,
       v.Fuel,
       t.event_code,
       t.event_date,
       t.event_description,
       t.event_status,
       t.supplier_name
FROM fact_cost_line_daily f
LEFT JOIN dim_date d ON d.date_id = f.date_id
LEFT JOIN dim_vehicle v ON v.vehicle_id = f.vehicle_id
LEFT JOIN dim_cost_type dim_cost_type ON f.cost_type_id = dim_cost_type.cost_type_id
LEFT JOIN EventsData t ON t.FleetId = v.vehicle_key AND CAST(t.event_date AS DATE) = d.[date]
where dim_cost_type.cost_type_code = 'TAXES'
ORDER BY f.vehicle_id, d.[date]
```

## Forecasting algorithm (discrete annual)

We use a discrete annual forecaster that emits spikes in the expected month-of-year:

- Module: `src/forecasting/taxes_forecaster.py`
- Expected month-of-year per vehicle:
  - Mode (most frequent) of historical non-zero months; fallback last observed non-zero month
- Amount baseline:
  - p50 = median of historical non-zero amounts for that month-of-year; fallback overall median
  - p10/p90 = ±15% around p50 (config via `band_pct`)
- Alignment:
  - Forecasts start strictly after the global last actual month in the dataset
- Output:
  - One spike per matching month inside the horizon (typical yearly)
- Source model tag: `taxes_annual_rule`

Why discrete instead of ETS:
- ETS creates smooth monthly values and doesn’t reflect annual tax behavior
- Discrete spikes better match real payment cadence and reporting

## Validation SQL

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
WHERE ct.cost_type_code = 'TAXES'
  AND f.model_version = 'v1'
  AND f.horizon_months = 12
ORDER BY f.date_id, f.vehicle_id;
```

You should see at most one row per vehicle in the horizon months matching the expected month-of-year with `source_model = 'taxes_annual_rule'`.

## CLI usage

```powershell
python .\src\cli_forecast_taxes.py --purge --start-date 2022-01-01 --horizon-months 12 --verbose
```

Notes:
- Guardrail flags (growth-cap, floor, ramp-in) are ignored by the discrete model; they apply to smooth monthly models only.
- If a vehicle has no historical taxes, it will be skipped with an INFO log.
