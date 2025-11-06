# Multi-Tenant Configuration Guide

This project now supports running forecasts for multiple tenants (clients/databases) using a single codebase.

## Quick Start

### 1. Configure Tenants in `.env`

Each tenant requires the following environment variables with a `TENANTNAME_` prefix:

```bash
# Tenant: ORBCOM
ORBCOM_SQL_SERVER=192.168.252.10\v2019
ORBCOM_SQL_DATABASE=JAT_FM_ORBCOM_FORECAST
ORBCOM_SQL_USERNAME=sa_dev
ORBCOM_SQL_PASSWORD=Qwe123456
ORBCOM_SQL_DRIVER=ODBC Driver 17 for SQL Server

# Tenant: JAT
JAT_SQL_SERVER=192.168.252.11\v2019
JAT_SQL_DATABASE=JAT_FM_JAT_FORECAST
JAT_SQL_USERNAME=sa_dev
JAT_SQL_PASSWORD=Qwe123456
JAT_SQL_DRIVER=ODBC Driver 17 for SQL Server

# Tenant: CLIENT_A
CLIENT_A_SQL_SERVER=192.168.252.12\v2019
CLIENT_A_SQL_DATABASE=JAT_FM_CLIENTA_FORECAST
CLIENT_A_SQL_USERNAME=sa_dev
CLIENT_A_SQL_PASSWORD=Qwe123456
CLIENT_A_SQL_DRIVER=ODBC Driver 17 for SQL Server
```

### 2. Run Forecasts

#### For a specific tenant:
```powershell
python src/cli_forecast_fuel.py --tenant ORBCOM
python src/cli_forecast_tolls.py --tenant JAT
python src/cli_forecast_maintenance.py --tenant CLIENT_A
```

#### For all tenants (all scripts):
```powershell
python run_multi_tenant.py
```

#### For all tenants (specific script):
```powershell
python run_multi_tenant.py --scripts cli_forecast_fuel.py
```

#### For specific tenants (specific scripts):
```powershell
python run_multi_tenant.py --tenants ORBCOM JAT --scripts cli_forecast_fuel.py cli_forecast_tolls.py
```

### 3. List Available Tenants

```powershell
python run_multi_tenant.py --list-tenants
```

Or check in Python:
```python
from src.tenant_config import TenantConfig

TenantConfig.print_available_tenants()
```

## Testing Database Connection

Test connection for a specific tenant:

```powershell
# Edit src/backup/test_db.py and change TENANT_NAME
python src/backup/test_db.py
```

Or run the tenant configuration module directly:

```powershell
python src/tenant_config.py
```

## Project Structure

```
Python/
├── .env                          # Multi-tenant configuration
├── run_multi_tenant.py           # Multi-tenant runner script
├── src/
│   ├── tenant_config.py          # Tenant configuration management
│   ├── config.py                 # Updated to support multi-tenant
│   ├── db.py                     # Database engine factory
│   ├── cli_forecast_*.py         # All CLI scripts (tenant-aware)
│   └── ...
└── ...
```

## Available CLI Scripts

All CLI scripts now support the `--tenant` argument:

- `cli_forecast_fuel.py` - Fuel cost forecasts
- `cli_forecast_tolls.py` - Tolls cost forecasts
- `cli_forecast_maintenance.py` - Maintenance cost forecasts
- `cli_forecast_taxes.py` - Tax cost forecasts
- `cli_forecast_inspect.py` - Inspection cost forecasts
- `cli_forecast_accident.py` - Accident cost forecasts
- `cli_forecast_others.py` - Other costs forecasts

## API Reference

### `TenantConfig` Class

Located in `src/tenant_config.py`

#### Methods

**`get_available_tenants() -> List[str]`**
```python
from src.tenant_config import TenantConfig

tenants = TenantConfig.get_available_tenants()
# Returns: ['CLIENT_A', 'JAT', 'ORBCOM']
```

**`get_config(tenant_name: str) -> Dict[str, str]`**
```python
config = TenantConfig.get_config("ORBCOM")
# Returns: {
#     'tenant': 'ORBCOM',
#     'server': '192.168.252.10\\v2019',
#     'database': 'JAT_FM_ORBCOM_FORECAST',
#     'username': 'sa_dev',
#     'password': 'Qwe123456',
#     'driver': 'ODBC Driver 17 for SQL Server'
# }
```

**`get_sqlalchemy_url(tenant_name: str) -> str`**
```python
url = TenantConfig.get_sqlalchemy_url("ORBCOM")
# Returns: Connection string for SQLAlchemy
```

**`get_connection_string(tenant_name: str) -> str`**
```python
conn_str = TenantConfig.get_connection_string("ORBCOM")
# Returns: ODBC connection string
```

**`validate_tenant(tenant_name: str) -> bool`**
```python
is_valid = TenantConfig.validate_tenant("ORBCOM")
# Returns: True if tenant is properly configured
```

### `config.get_config()` Function

Updated to support multi-tenant mode:

```python
from src.config import get_config

# Legacy mode (uses SQL_* variables)
cfg = get_config()

# Multi-tenant mode (uses TENANT_* variables)
cfg = get_config(tenant_name="ORBCOM")
```

## Example Usage

### Running a Single Forecast

```powershell
# Run fuel forecast for ORBCOM tenant
python src/cli_forecast_fuel.py --tenant ORBCOM --verbose

# Run tolls forecast for JAT tenant with custom parameters
python src/cli_forecast_tolls.py --tenant JAT --horizon-months 12 --purge --verbose
```

### Running Multiple Forecasts

```powershell
# Run all forecast scripts for all tenants
python run_multi_tenant.py

# Run specific scripts for all tenants
python run_multi_tenant.py --scripts cli_forecast_fuel.py cli_forecast_tolls.py

# Run all scripts for specific tenants
python run_multi_tenant.py --tenants ORBCOM JAT

# Combine both
python run_multi_tenant.py --tenants ORBCOM --scripts cli_forecast_fuel.py
```

### Programmatic Usage

```python
from src.tenant_config import TenantConfig
from src.config import get_config
from src.db import get_engine

# Get configuration for a tenant
cfg = get_config("ORBCOM")

# Create database engine
engine = get_engine(cfg)

# Or use TenantConfig directly
config_dict = TenantConfig.get_config("ORBCOM")
print(f"Database: {config_dict['database']} on {config_dict['server']}")

# Get SQLAlchemy URL
url = TenantConfig.get_sqlalchemy_url("JAT")
```

## Migration from Single Tenant

If you have existing scripts that don't use the `--tenant` argument, they will still work using the legacy `SQL_*` environment variables. For backward compatibility, keep these variables in your `.env` file:

```bash
# Legacy support (keep for backward compatibility)
SQL_SERVER=192.168.252.10\v2019
SQL_DATABASE=JAT_FM_ORBCOM_FORECAST
SQL_USERNAME=sa_dev
SQL_PASSWORD=Qwe123456
SQL_DRIVER=ODBC Driver 17 for SQL Server
```

To migrate:
1. Add tenant-specific variables to `.env`
2. Add `--tenant` argument to your commands
3. Gradually phase out legacy variables once all scripts are updated

## Troubleshooting

### "Missing configuration for tenant: X"

**Cause**: Tenant environment variables are not configured in `.env`

**Solution**: Add the required `TENANTNAME_SQL_*` variables to your `.env` file

### "No tenants configured in .env file"

**Cause**: No tenant-specific variables found

**Solution**: Ensure you have at least one set of `TENANTNAME_SQL_*` variables defined

### Connection errors

**Cause**: Incorrect connection details or network issues

**Solution**: 
1. Verify connection details in `.env`
2. Test connection using `python src/backup/test_db.py`
3. Check network connectivity to SQL Server
4. Verify ODBC driver is installed

### ODBC Driver not found

**Cause**: Required ODBC driver not installed

**Solution**: Install the ODBC driver specified in your configuration:
- ODBC Driver 17 for SQL Server
- ODBC Driver 18 for SQL Server

Download from: https://learn.microsoft.com/en-us/sql/connect/odbc/download-odbc-driver-for-sql-server

## Best Practices

1. **Use meaningful tenant names**: Use names that clearly identify the client/environment (e.g., `ORBCOM`, `JAT`, `CLIENT_A`)

2. **Secure credentials**: Never commit `.env` files to version control. Add `.env` to `.gitignore`

3. **Test connections first**: Always test database connections with `test_db.py` before running forecasts

4. **Use the multi-tenant runner**: For production batch jobs, use `run_multi_tenant.py` to process all tenants consistently

5. **Log output**: Use `--verbose` or `--debug` flags to troubleshoot issues

6. **Validate tenant configuration**: Use `TenantConfig.validate_tenant()` before running forecasts

## Support

For issues or questions about multi-tenant configuration, contact the development team.
