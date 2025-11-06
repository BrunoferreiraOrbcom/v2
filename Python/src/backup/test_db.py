import os
import sys
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
import pandas as pd

# Add parent directory to path to import tenant_config
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from tenant_config import TenantConfig

load_dotenv()

# Specify tenant name (change this to test different tenants)
TENANT_NAME = "ORBCOM"  # Options: ORBCOM, JAT, CLIENT_A, etc.

print(f"Testing connection for tenant: {TENANT_NAME}")
print("-" * 50)

try:
    # Get configuration for the tenant
    config = TenantConfig.get_config(TENANT_NAME)
    print(f"Server:   {config['server']}")
    print(f"Database: {config['database']}")
    print(f"Driver:   {config['driver']}")
    print("-" * 50)
    
    # Get SQLAlchemy URL for the tenant
    conn_str = TenantConfig.get_sqlalchemy_url(TENANT_NAME)
    
    engine = create_engine(conn_str, fast_executemany=True, pool_pre_ping=True)
    
    with engine.connect() as con:
        # Try a simple query
        df = pd.read_sql(text("SELECT TOP 5 vehicle_id, vehicle_key, Brand, Model FROM dbo.dim_vehicle ORDER BY vehicle_id"), con)
        print("\nQuery results:")
        print(df)
        print(f"\n✓ Connection successful for tenant: {TENANT_NAME}")

except ValueError as e:
    print(f"\n✗ Configuration error: {e}")
    print("\nAvailable tenants:")
    TenantConfig.print_available_tenants()
except Exception as e:
    print(f"\n✗ Connection error: {e}")
