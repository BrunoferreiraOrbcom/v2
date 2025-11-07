# PostgreSQL Migration Checklist

Use this checklist to ensure a smooth migration from SQL Server to PostgreSQL.

## Pre-Migration

- [ ] **Backup SQL Server database** - Create a complete backup before starting
- [ ] **Review current database schema** - Document all tables, views, procedures, functions
- [ ] **Export data** - Export all data from SQL Server (if needed for migration)
- [ ] **Document custom SQL** - Review any stored procedures or complex queries
- [ ] **Note dependencies** - List all external systems that connect to the database

## PostgreSQL Setup

- [ ] **Install PostgreSQL** - Version 12+ recommended
  ```bash
  # Ubuntu/Debian
  sudo apt-get install postgresql postgresql-contrib
  
  # Windows
  # Download from https://www.postgresql.org/download/windows/
  
  # macOS
  brew install postgresql
  ```

- [ ] **Start PostgreSQL service**
  ```bash
  # Ubuntu/Debian
  sudo systemctl start postgresql
  
  # macOS
  brew services start postgresql
  ```

- [ ] **Create database**
  ```sql
  CREATE DATABASE fleet_forecast;
  ```

- [ ] **Create user** (if needed)
  ```sql
  CREATE USER your_username WITH PASSWORD 'your_password';
  GRANT ALL PRIVILEGES ON DATABASE fleet_forecast TO your_username;
  ```

## Schema Migration

- [ ] **Convert SQL Server DDL to PostgreSQL**
  - Replace `IDENTITY(1,1)` with `SERIAL` or `BIGSERIAL`
  - Convert `DATETIME2` to `TIMESTAMP`
  - Convert `VARCHAR(MAX)` to `TEXT`
  - Convert `BIT` to `BOOLEAN`
  - Update default values: `SYSUTCDATETIME()` → `NOW() AT TIME ZONE 'UTC'`
  - Remove square brackets from identifiers: `[column]` → `column`

- [ ] **Create tables in PostgreSQL**
  ```sql
  -- Example conversion
  -- SQL Server:
  -- CREATE TABLE dim_vehicle (
  --     vehicle_id INT IDENTITY(1,1) PRIMARY KEY,
  --     vehicle_key VARCHAR(50),
  --     brand VARCHAR(100),
  --     created_at DATETIME2 DEFAULT SYSUTCDATETIME()
  -- )
  
  -- PostgreSQL:
  CREATE TABLE dim_vehicle (
      vehicle_id SERIAL PRIMARY KEY,
      vehicle_key VARCHAR(50),
      brand VARCHAR(100),
      created_at TIMESTAMP DEFAULT NOW() AT TIME ZONE 'UTC'
  );
  ```

- [ ] **Create indexes** - Recreate all indexes from SQL Server
- [ ] **Create constraints** - Foreign keys, unique constraints, check constraints
- [ ] **Set up schemas** - Create necessary schemas (default is `public`)

## Data Migration

- [ ] **Export data from SQL Server**
  ```bash
  # Option 1: Using bcp utility
  bcp database.dbo.table_name out data.csv -c -t, -S server_name -U username -P password
  
  # Option 2: Using SQL Server Management Studio
  # Right-click database → Tasks → Export Data
  ```

- [ ] **Import data to PostgreSQL**
  ```bash
  # Using COPY command
  psql -U username -d fleet_forecast -c "\COPY table_name FROM 'data.csv' DELIMITER ',' CSV HEADER"
  
  # Or using psql with SQL
  \copy table_name FROM 'data.csv' WITH (FORMAT csv, HEADER true)
  ```

- [ ] **Verify row counts** - Compare SQL Server and PostgreSQL counts
  ```sql
  -- SQL Server
  SELECT COUNT(*) FROM dim_vehicle;
  
  -- PostgreSQL
  SELECT COUNT(*) FROM dim_vehicle;
  ```

- [ ] **Update sequences** (for SERIAL columns after manual inserts)
  ```sql
  SELECT setval('table_name_id_seq', (SELECT MAX(id) FROM table_name));
  ```

## Application Configuration

- [ ] **Install psycopg2**
  ```bash
  pip install psycopg2-binary>=2.9.0
  ```

- [ ] **Update environment variables** - Copy `.env.example` to `.env` and configure
  ```env
  PG_HOST=localhost
  PG_PORT=5432
  PG_DATABASE=fleet_forecast
  PG_USERNAME=your_username
  PG_PASSWORD=your_password
  PG_SSLMODE=prefer
  ```

- [ ] **Update code** - All SQL queries have been converted in this migration
- [ ] **Remove pyodbc references** - Already done in this migration

## Testing

- [ ] **Test database connection**
  ```bash
  python -c "from src.config import get_config; from src.db import get_engine; engine = get_engine(get_config()); conn = engine.connect(); print('✅ Connection successful!'); conn.close(); engine.dispose()"
  ```

- [ ] **Test data retrieval**
  ```bash
  python -c "from src.config import get_config; from src.db import get_engine; from sqlalchemy import text; engine = get_engine(get_config()); conn = engine.connect(); result = conn.execute(text('SELECT COUNT(*) FROM dim_vehicle')); print(f'Vehicles: {result.fetchone()[0]}'); conn.close(); engine.dispose()"
  ```

- [ ] **Run test scripts**
  ```bash
  python test_fuel_forecasts.py
  python analyze_fuel_results.py
  ```

- [ ] **Test each forecast type**
  ```bash
  python src/cli_forecast_fuel.py --start-date 2024-01-01 --end-date 2024-12-31
  python src/cli_forecast_tolls.py --start-date 2024-01-01 --end-date 2024-12-31
  python src/cli_forecast_maintenance.py --start-date 2024-01-01 --end-date 2024-12-31
  # ... etc
  ```

## Validation

- [ ] **Compare results** - Run same queries on both databases and compare
- [ ] **Check data integrity** - Verify foreign keys, constraints work correctly
- [ ] **Performance testing** - Compare query execution times
- [ ] **Load testing** - Test with concurrent connections
- [ ] **Backup testing** - Verify backup and restore procedures work

## Performance Optimization

- [ ] **Analyze tables**
  ```sql
  ANALYZE table_name;
  -- Or all tables
  ANALYZE;
  ```

- [ ] **Create indexes** for frequently queried columns
  ```sql
  CREATE INDEX idx_vehicle_brand ON dim_vehicle(brand);
  CREATE INDEX idx_cost_date ON fact_cost_line_daily(date_id);
  ```

- [ ] **Configure PostgreSQL** - Edit postgresql.conf for performance
  ```conf
  shared_buffers = 256MB
  effective_cache_size = 1GB
  maintenance_work_mem = 64MB
  checkpoint_completion_target = 0.9
  wal_buffers = 16MB
  default_statistics_target = 100
  random_page_cost = 1.1
  effective_io_concurrency = 200
  work_mem = 4MB
  ```

- [ ] **Set up vacuuming** - Configure autovacuum
  ```sql
  ALTER TABLE table_name SET (autovacuum_vacuum_scale_factor = 0.1);
  ```

## Multi-Tenant Configuration

- [ ] **Set up tenant databases** (if using separate databases per tenant)
- [ ] **Configure tenant environment variables**
  ```env
  TENANT1_PG_HOST=...
  TENANT1_PG_DATABASE=...
  # etc.
  ```
- [ ] **Test tenant switching** - Verify application can switch between tenants

## Monitoring

- [ ] **Set up monitoring** - Use tools like pgAdmin, DataGrip, or DBeaver
- [ ] **Configure logging** - Enable query logging for debugging
  ```conf
  # In postgresql.conf
  logging_collector = on
  log_directory = 'pg_log'
  log_filename = 'postgresql-%Y-%m-%d_%H%M%S.log'
  log_statement = 'all'  # For debugging only
  ```

- [ ] **Monitor performance**
  ```sql
  -- Check slow queries
  SELECT * FROM pg_stat_statements ORDER BY total_time DESC LIMIT 10;
  
  -- Check table sizes
  SELECT schemaname, tablename, pg_size_pretty(pg_total_relation_size(schemaname||'.'||tablename)) 
  FROM pg_tables 
  ORDER BY pg_total_relation_size(schemaname||'.'||tablename) DESC;
  ```

## Deployment

- [ ] **Update deployment scripts** - Modify CI/CD pipelines
- [ ] **Update documentation** - Document new connection procedures
- [ ] **Train team** - Brief team on PostgreSQL differences
- [ ] **Plan rollback** - Document rollback procedure if needed
- [ ] **Schedule maintenance window** - Notify users of migration

## Post-Migration

- [ ] **Monitor error logs** - Check for unexpected issues
- [ ] **Validate all features** - Test all application functionality
- [ ] **User acceptance testing** - Get confirmation from users
- [ ] **Performance monitoring** - Track metrics for the first week
- [ ] **Optimize queries** - Tune any slow queries identified
- [ ] **Document lessons learned** - Note any issues for future reference
- [ ] **Decommission SQL Server** - Only after everything is stable!

## Troubleshooting

### Connection Issues
```bash
# Test PostgreSQL is running
pg_isready -h localhost -p 5432

# Check PostgreSQL logs
tail -f /var/log/postgresql/postgresql-*.log

# Test connection manually
psql -h localhost -p 5432 -U username -d fleet_forecast
```

### Common Errors

**Error**: "psycopg2.OperationalError: could not connect"
- Check PostgreSQL is running
- Verify host, port, username, password
- Check firewall rules
- Check pg_hba.conf for authentication settings

**Error**: "relation does not exist"
- Schema might not be set correctly (use `public.table_name` or set search_path)
- Table might not be created yet
- Case sensitivity issue (PostgreSQL is case-sensitive)

**Error**: "permission denied"
- User needs GRANT permissions on tables
- Check database ownership

## Resources

- PostgreSQL Documentation: https://www.postgresql.org/docs/
- SQL Server to PostgreSQL Migration Guide: https://wiki.postgresql.org/wiki/Converting_from_other_Databases_to_PostgreSQL
- psycopg2 Documentation: https://www.psycopg.org/docs/
- SQLAlchemy PostgreSQL Dialect: https://docs.sqlalchemy.org/en/14/dialects/postgresql.html
