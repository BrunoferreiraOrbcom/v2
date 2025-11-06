# Multi-Tenant Quick Reference

## Common Commands

### List All Tenants
```powershell
python run_multi_tenant.py --list-tenants
```

### Run Single Forecast for One Tenant
```powershell
python src/cli_forecast_fuel.py --tenant ORBCOM
python src/cli_forecast_tolls.py --tenant JAT
python src/cli_forecast_maintenance.py --tenant CLIENT_A
```

### Run All Forecasts for All Tenants
```powershell
python run_multi_tenant.py
```

### Run Specific Forecast for All Tenants
```powershell
python run_multi_tenant.py --scripts cli_forecast_fuel.py
```

### Run All Forecasts for Specific Tenants
```powershell
python run_multi_tenant.py --tenants ORBCOM JAT
```

### Test Database Connection
```powershell
# Edit TENANT_NAME in src/backup/test_db.py first
python src/backup/test_db.py
```

## Available Scripts

- `cli_forecast_fuel.py` - Fuel forecasts
- `cli_forecast_tolls.py` - Tolls forecasts
- `cli_forecast_maintenance.py` - Maintenance forecasts
- `cli_forecast_taxes.py` - Tax forecasts
- `cli_forecast_inspect.py` - Inspection forecasts
- `cli_forecast_accident.py` - Accident forecasts
- `cli_forecast_others.py` - Other costs forecasts

## Configuration (.env format)

```bash
# Tenant Name: ORBCOM
ORBCOM_SQL_SERVER=192.168.252.10\v2019
ORBCOM_SQL_DATABASE=JAT_FM_ORBCOM_FORECAST
ORBCOM_SQL_USERNAME=sa_dev
ORBCOM_SQL_PASSWORD=Qwe123456
ORBCOM_SQL_DRIVER=ODBC Driver 17 for SQL Server
```

## Common Options

| Option | Description | Example |
|--------|-------------|---------|
| `--tenant` | Tenant name | `--tenant ORBCOM` |
| `--verbose` | Verbose logging | `--verbose` |
| `--debug` | Debug logging | `--debug` |
| `--horizon-months` | Forecast horizon | `--horizon-months 12` |
| `--purge` | Delete existing forecasts | `--purge` |
| `--purge-only` | Only delete (no forecast) | `--purge-only` |

## Examples

### Fuel Forecast with Purge
```powershell
python src/cli_forecast_fuel.py --tenant ORBCOM --purge --verbose
```

### Tolls Forecast for 12 Months
```powershell
python src/cli_forecast_tolls.py --tenant JAT --horizon-months 12
```

### Run Fuel + Tolls for ORBCOM and JAT
```powershell
python run_multi_tenant.py --tenants ORBCOM JAT --scripts cli_forecast_fuel.py cli_forecast_tolls.py
```

## Troubleshooting

| Error | Solution |
|-------|----------|
| "Missing configuration for tenant" | Add tenant variables to `.env` |
| "No tenants configured" | Check `.env` has `TENANTNAME_SQL_*` variables |
| ODBC Driver not found | Install ODBC Driver 17/18 for SQL Server |
| Connection timeout | Verify server address and network connectivity |
