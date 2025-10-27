# Scenario Uplifts (v1)

This module lets you apply fleet-level “what-if” uplifts on top of base forecasts, e.g., “+5 new vehicles next year, each doing 2,500 km/month”. The uplifts are stored in a dedicated table and combined via a view at the fleet (aggregate) level.

## How it works

- Base forecasts are written to `dbo.forecast_cost_monthly` per vehicle per month.
- Scenario uplifts are computed from a YAML file and written to `dbo.forecast_cost_monthly_scenario` as monthly deltas (delta_p10/p50/p90).
- The fleet-level view `dbo.v_forecast_cost_monthly_fleet` sums base + scenario deltas for quick reporting.

This first iteration supports fuel uplifts. Other cost types can be added with the same pattern.

## CLI usage (fuel)

Add these flags when running the fuel CLI:

- `--scenario-file <path>`: YAML file with the scenario definition
- `--scenario-name <name>`: optional override of the scenario name from YAML
- `--scenario-purge`: purge existing rows for the same scenario/model_version/cost_type before inserting

Example (PowerShell):

```
python src/cli_forecast_fuel.py --verbose --purge --scenario-file .\scenario\plus5.yaml --scenario-name "+5 vehicles 2025" --scenario-purge
```

## YAML schema

Minimal:

```yaml
name: "+5 vehicles 2025"
start_month: 2025-01 # or 202501
months: 12
uplift:
  new_vehicles: 5
  monthly_kms_per_vehicle: 2500
  # optional: group_keys help estimate cost-per-km by cohort
  group_keys: ["vehicle_type", "fuel"]
```

Per-vehicle overrides (optional):

```yaml
name: "Specific adds"
start_month: 2025-04
months: 9
uplift:
  vehicles:
    - monthly_kms: 2200
      vehicle_type: "LCV"
      fuel: "DIESEL"
    - monthly_kms: 1800
      vehicle_type: "SUV"
      fuel: "GASOLINA"
```

Notes:
- If historical monthly kms are available, the scenario service estimates fuel cost per km by cohort (median over recent 6 months) and applies it to the new kms.
- If kms are missing, it falls back to a conservative fleet-level estimate.
- Scenario rows are stored with `vehicle_id = NULL` to indicate fleet-level impacts.

## Database objects

- Table: `dbo.forecast_cost_monthly_scenario`
- View: `dbo.v_forecast_cost_monthly_fleet` (base + scenario, aggregated by date_id, cost_type_id, model_version, horizon)

See `Sql/Schema/forecast_scenarios.sql` for the DDL. Apply it once to your forecast database before using scenarios.
