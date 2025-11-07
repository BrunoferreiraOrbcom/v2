# Migration from SQL Server to PostgreSQL

This document describes the changes made to migrate the Fleet Forecast application from SQL Server to PostgreSQL.

## Summary

All database connections and SQL queries have been updated to work with PostgreSQL instead of SQL Server. The migration includes:

1. **Database Driver**: Changed from `pyodbc` to `psycopg2-binary`
2. **Connection Strings**: Updated from SQL Server format to PostgreSQL format
3. **SQL Syntax**: Converted SQL Server-specific syntax to PostgreSQL equivalents
4. **Configuration**: Updated all environment variables and configuration files

## Files Modified

### 1. Dependencies (`requirements.txt`)
- **Removed**: `pyodbc>=5.0.0`
- **Added**: `psycopg2-binary>=2.9.0`

### 2. Database Connection (`src/db.py`)
- Changed connection string format from `mssql+pyodbc://...` to `postgresql+psycopg2://...`
- Updated connection parameters:
  - Removed: ODBC driver, TrustServerCertificate
  - Added: PostgreSQL host, port, sslmode
- Connection string now follows format: `postgresql+psycopg2://username:password@host:port/database?sslmode=...`

### 3. Configuration (`src/config.py`)
**Old Environment Variables** (SQL Server):
- `SQL_SERVER`
- `SQL_DATABASE`
- `SQL_USERNAME`
- `SQL_PASSWORD`
- `SQL_ODBC_DRIVER`
- `SQL_TRUST_SERVER_CERTIFICATE`

**New Environment Variables** (PostgreSQL):
- `PG_HOST` (or `POSTGRES_HOST`)
- `PG_PORT` (default: 5432)
- `PG_DATABASE` (or `POSTGRES_DB`)
- `PG_USERNAME` (or `POSTGRES_USER`)
- `PG_PASSWORD` (or `POSTGRES_PASSWORD`)
- `PG_SSLMODE` (default: "prefer", options: disable, allow, prefer, require, verify-ca, verify-full)

**Schema Default**: Changed from `dbo` to `public`

### 4. Multi-Tenant Configuration (`src/tenant_config.py`)
- Updated tenant detection from `*_SQL_SERVER` to `*_PG_HOST`
- Changed connection string format to PostgreSQL libpq format
- Updated SQLAlchemy URL generation for PostgreSQL

**Tenant Environment Variables Format**:
- `{TENANT}_PG_HOST`
- `{TENANT}_PG_PORT`
- `{TENANT}_PG_DATABASE`
- `{TENANT}_PG_USERNAME`
- `{TENANT}_PG_PASSWORD`
- `{TENANT}_PG_SSLMODE`

### 5. Repository Files (SQL Syntax Updates)

All repository files have been updated with PostgreSQL-compatible SQL syntax:

- `src/repos/tolls_repository.py`
- `src/repos/accident_repository.py`
- `src/repos/inspect_repository.py`
- `src/repos/maintenance_repository.py`
- `src/repos/others_repository.py`
- `src/repos/taxes_repository.py`
- `src/repos/costs_repository.py`

**SQL Syntax Changes**:

| SQL Server Syntax | PostgreSQL Syntax |
|-------------------|-------------------|
| `SELECT TOP n` | `SELECT ... LIMIT n` |
| `IIF(condition, true_val, false_val)` | `CASE WHEN condition THEN true_val ELSE false_val END` |
| `CAST(x AS FLOAT)` | `CAST(x AS DOUBLE PRECISION)` |
| `SYSUTCDATETIME()` | `NOW() AT TIME ZONE 'UTC'` |
| `YEAR([column])` | `EXTRACT(YEAR FROM column)` |
| `MONTH([column])` | `EXTRACT(MONTH FROM column)` |
| `[column_name]` | `column_name` (no brackets) |
| `CAST(x AS DATE)` | `x::date` |

### 6. Test Files
- `test_fuel_forecasts.py`: Removed pyodbc, now uses SQLAlchemy
- `analyze_fuel_results.py`: Updated imports and SQL queries

## Environment Setup

### Required PostgreSQL Database Setup

Before running the application, ensure:

1. **PostgreSQL Server** is installed and running
2. **Database** is created
3. **Schema and Tables** are created (you may need to convert the SQL Server schema)
4. **User Credentials** are configured with appropriate permissions

### Environment Variables

Create a `.env` file with the following variables:

```env
# PostgreSQL Connection
PG_HOST=localhost
PG_PORT=5432
PG_DATABASE=fleet_forecast
PG_USERNAME=your_username
PG_PASSWORD=your_password
PG_SSLMODE=prefer

# Or use alternative names
POSTGRES_HOST=localhost
POSTGRES_PORT=5432
POSTGRES_DB=fleet_forecast
POSTGRES_USER=your_username
POSTGRES_PASSWORD=your_password

# Application Settings (unchanged)
FORECAST_TABLE=forecast_cost_monthly
MODEL_VERSION=v1
HORIZON_MONTHS=6
```

### Multi-Tenant Setup

For multi-tenant configurations, use tenant-prefixed variables:

```env
# Tenant A
TENANTA_PG_HOST=tenanta.example.com
TENANTA_PG_PORT=5432
TENANTA_PG_DATABASE=fleet_db_a
TENANTA_PG_USERNAME=user_a
TENANTA_PG_PASSWORD=password_a
TENANTA_PG_SSLMODE=require

# Tenant B
TENANTB_PG_HOST=tenantb.example.com
TENANTB_PG_PORT=5432
TENANTB_PG_DATABASE=fleet_db_b
TENANTB_PG_USERNAME=user_b
TENANTB_PG_PASSWORD=password_b
TENANTB_PG_SSLMODE=require
```

## Installation

Install the updated dependencies:

```bash
pip install -r requirements.txt
```

Or install individually:

```bash
pip install psycopg2-binary>=2.9.0
```

## Database Schema Conversion

You'll need to convert your SQL Server schema to PostgreSQL. Key differences:

1. **Data Types**:
   - `DATETIME2` → `TIMESTAMP`
   - `VARCHAR(MAX)` → `TEXT`
   - `BIT` → `BOOLEAN`
   - `INT` → `INTEGER`

2. **Identity Columns**:
   - SQL Server: `IDENTITY(1,1)`
   - PostgreSQL: `SERIAL` or `BIGSERIAL`

3. **Default Values**:
   - SQL Server: `DEFAULT SYSUTCDATETIME()`
   - PostgreSQL: `DEFAULT NOW() AT TIME ZONE 'UTC'`

4. **Schema Names**:
   - SQL Server default: `dbo`
   - PostgreSQL default: `public`

5. **Functions**:
   - Review and convert any SQL Server-specific functions to PostgreSQL equivalents

## Testing

After migration:

1. **Test Connection**:
   ```bash
   python -c "from src.config import get_config; from src.db import get_engine; engine = get_engine(get_config()); print('Connection successful!')"
   ```

2. **Run Test Script**:
   ```bash
   python test_fuel_forecasts.py
   ```

3. **Test Forecasting**:
   ```bash
   python src/cli_forecast_fuel.py --start-date 2024-01-01 --end-date 2024-12-31
   ```

## Compatibility Notes

### Advantages of PostgreSQL
- Better performance for analytical queries
- More robust transaction handling
- Better support for JSON data types
- Open source and no licensing costs
- Better compliance with SQL standards

### Breaking Changes
- All SQL Server-specific syntax has been removed
- Connection strings and environment variables have completely changed
- Windows Integrated Authentication is not supported (must use username/password)

## Rollback Plan

If you need to rollback to SQL Server:

1. Restore from the git commit before this migration
2. Or manually revert the changes listed in this document
3. Restore the original `.env` file with SQL Server credentials

## Support

For issues or questions about the migration:
- Check PostgreSQL logs: Usually in `/var/log/postgresql/` or via `docker logs` if using containers
- Verify environment variables are correctly set
- Ensure PostgreSQL server is accessible and credentials are correct
- Check that the database schema has been properly converted

## Future Improvements

Consider these enhancements:
1. Add connection pooling configuration
2. Implement connection retry logic
3. Add database migration scripts (e.g., using Alembic)
4. Create automated schema conversion tools
5. Add PostgreSQL-specific performance optimizations
