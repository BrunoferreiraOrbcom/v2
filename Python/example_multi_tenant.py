"""
Example: Using the multi-tenant configuration system.

This script demonstrates how to use the TenantConfig class
to work with multiple tenants programmatically.
"""
import sys
from pathlib import Path

# Add src to path for imports
sys.path.insert(0, str(Path(__file__).parent / "src"))

from tenant_config import TenantConfig
from config import get_config
from db import get_engine


def example_1_list_tenants():
    """Example 1: List all available tenants."""
    print("=" * 70)
    print("Example 1: List All Tenants")
    print("=" * 70)
    
    tenants = TenantConfig.get_available_tenants()
    print(f"Found {len(tenants)} tenant(s):")
    for tenant in tenants:
        print(f"  - {tenant}")
    print()


def example_2_get_tenant_config():
    """Example 2: Get configuration for a specific tenant."""
    print("=" * 70)
    print("Example 2: Get Tenant Configuration")
    print("=" * 70)
    
    tenant_name = "ORBCOM"  # Change this to your tenant name
    
    try:
        config = TenantConfig.get_config(tenant_name)
        print(f"Configuration for tenant '{tenant_name}':")
        print(f"  Server:   {config['server']}")
        print(f"  Database: {config['database']}")
        print(f"  Driver:   {config['driver']}")
        print()
    except ValueError as e:
        print(f"Error: {e}")
        print()


def example_3_get_connection_string():
    """Example 3: Get connection string for SQLAlchemy."""
    print("=" * 70)
    print("Example 3: Get SQLAlchemy Connection String")
    print("=" * 70)
    
    tenant_name = "ORBCOM"  # Change this to your tenant name
    
    try:
        conn_str = TenantConfig.get_sqlalchemy_url(tenant_name)
        # Mask password in output
        masked_str = conn_str.split('@')[0].split(':')[0] + ":****@" + conn_str.split('@')[1]
        print(f"Connection string for '{tenant_name}':")
        print(f"  {masked_str}")
        print()
    except ValueError as e:
        print(f"Error: {e}")
        print()


def example_4_validate_tenant():
    """Example 4: Validate if a tenant is properly configured."""
    print("=" * 70)
    print("Example 4: Validate Tenant Configuration")
    print("=" * 70)
    
    test_tenants = ["ORBCOM", "JAT", "INVALID_TENANT"]
    
    for tenant in test_tenants:
        is_valid = TenantConfig.validate_tenant(tenant)
        status = "✓ Valid" if is_valid else "✗ Invalid"
        print(f"  {tenant:20s} - {status}")
    print()


def example_5_create_engine():
    """Example 5: Create database engine for a tenant."""
    print("=" * 70)
    print("Example 5: Create Database Engine")
    print("=" * 70)
    
    tenant_name = "ORBCOM"  # Change this to your tenant name
    
    try:
        # Get configuration using the updated get_config function
        cfg = get_config(tenant_name)
        
        # Create database engine
        engine = get_engine(cfg)
        
        print(f"Created database engine for tenant '{tenant_name}':")
        print(f"  Engine: {engine}")
        print(f"  URL:    {engine.url} (password hidden)")
        print()
        
        # Note: Don't forget to dispose of the engine when done
        engine.dispose()
        
    except ValueError as e:
        print(f"Error: {e}")
        print()
    except Exception as e:
        print(f"Unexpected error: {e}")
        print()


def example_6_iterate_tenants():
    """Example 6: Iterate through all tenants and process."""
    print("=" * 70)
    print("Example 6: Process All Tenants")
    print("=" * 70)
    
    tenants = TenantConfig.get_available_tenants()
    
    for tenant_name in tenants:
        print(f"\nProcessing tenant: {tenant_name}")
        print("-" * 70)
        
        try:
            config = TenantConfig.get_config(tenant_name)
            print(f"  Database: {config['database']}")
            print(f"  Server:   {config['server']}")
            
            # Here you would perform your forecast operations
            # For example:
            # cfg = get_config(tenant_name)
            # engine = get_engine(cfg)
            # run_forecast(engine, cfg)
            
            print(f"  Status:   ✓ Ready to process")
            
        except Exception as e:
            print(f"  Status:   ✗ Error: {e}")
    
    print()


def main():
    """Run all examples."""
    print("\n")
    print("╔" + "═" * 68 + "╗")
    print("║" + " " * 15 + "MULTI-TENANT CONFIGURATION EXAMPLES" + " " * 18 + "║")
    print("╚" + "═" * 68 + "╝")
    print()
    
    # Run all examples
    example_1_list_tenants()
    example_2_get_tenant_config()
    example_3_get_connection_string()
    example_4_validate_tenant()
    example_5_create_engine()
    example_6_iterate_tenants()
    
    print("=" * 70)
    print("Examples completed!")
    print("=" * 70)
    print()
    print("For more information, see:")
    print("  - MULTI_TENANT_GUIDE.md")
    print("  - QUICK_REFERENCE.md")
    print()


if __name__ == "__main__":
    main()
