"""
Multi-tenant configuration management.
Provides tenant-specific database connection strings and configurations.
"""
import os
from dotenv import load_dotenv
from typing import Dict, List, Optional
from urllib.parse import quote_plus

load_dotenv()


class TenantConfig:
    """Manages multi-tenant database configurations for PostgreSQL."""
    
    @staticmethod
    def get_available_tenants() -> List[str]:
        """
        Get list of configured tenant names.
        
        Returns:
            List of tenant names found in environment variables.
        """
        tenants = set()
        for key in os.environ.keys():
            if key.endswith("_PG_HOST"):
                tenant_name = key.replace("_PG_HOST", "")
                # Exclude legacy PG_HOST variable
                if tenant_name != "PG":
                    tenants.add(tenant_name)
        return sorted(list(tenants))
    
    @staticmethod
    def get_connection_string(tenant_name: str) -> str:
        """
        Get PostgreSQL connection string for a specific tenant.
        
        Args:
            tenant_name: Name of the tenant (case-insensitive).
            
        Returns:
            PostgreSQL connection string (libpq format).
            
        Raises:
            ValueError: If tenant configuration is incomplete or missing.
        """
        tenant_name = tenant_name.upper()
        prefix = f"{tenant_name}_"
        
        host = os.getenv(f"{prefix}PG_HOST")
        port = os.getenv(f"{prefix}PG_PORT", "5432")
        database = os.getenv(f"{prefix}PG_DATABASE")
        username = os.getenv(f"{prefix}PG_USERNAME")
        password = os.getenv(f"{prefix}PG_PASSWORD")
        sslmode = os.getenv(f"{prefix}PG_SSLMODE", "prefer")
        
        if not all([host, database, username, password]):
            available = TenantConfig.get_available_tenants()
            raise ValueError(
                f"Missing configuration for tenant: {tenant_name}\n"
                f"Available tenants: {', '.join(available)}"
            )
        
        return (
            f"host={host} "
            f"port={port} "
            f"dbname={database} "
            f"user={username} "
            f"password={password} "
            f"sslmode={sslmode}"
        )
    
    @staticmethod
    def get_sqlalchemy_url(tenant_name: str, sslmode: Optional[str] = None) -> str:
        """
        Get SQLAlchemy connection URL for a specific tenant.
        
        Args:
            tenant_name: Name of the tenant (case-insensitive).
            sslmode: SSL mode for connection (prefer, require, disable, etc.).
                    If None, uses environment variable or defaults to 'prefer'.
            
        Returns:
            SQLAlchemy connection URL for PostgreSQL.
            
        Raises:
            ValueError: If tenant configuration is incomplete or missing.
        """
        tenant_name = tenant_name.upper()
        prefix = f"{tenant_name}_"
        
        host = os.getenv(f"{prefix}PG_HOST")
        port = os.getenv(f"{prefix}PG_PORT", "5432")
        database = os.getenv(f"{prefix}PG_DATABASE")
        username = os.getenv(f"{prefix}PG_USERNAME")
        password = os.getenv(f"{prefix}PG_PASSWORD")
        
        if sslmode is None:
            sslmode = os.getenv(f"{prefix}PG_SSLMODE", "prefer")
        
        if not all([host, database, username, password]):
            available = TenantConfig.get_available_tenants()
            raise ValueError(
                f"Missing configuration for tenant: {tenant_name}\n"
                f"Available tenants: {', '.join(available)}"
            )
        
        # URL-encode username and password to handle special characters
        username_encoded = quote_plus(username)
        password_encoded = quote_plus(password)
        
        url = (
            f"postgresql+psycopg2://{username_encoded}:{password_encoded}"
            f"@{host}:{port}/{database}"
        )
        
        if sslmode:
            url += f"?sslmode={sslmode}"
        
        return url
    
    @staticmethod
    def get_config(tenant_name: str) -> Dict[str, str]:
        """
        Get configuration dictionary for a specific tenant.
        
        Args:
            tenant_name: Name of the tenant (case-insensitive).
            
        Returns:
            Dictionary with tenant configuration values.
            
        Raises:
            ValueError: If tenant configuration is incomplete or missing.
        """
        tenant_name = tenant_name.upper()
        prefix = f"{tenant_name}_"
        
        config = {
            "tenant": tenant_name,
            "host": os.getenv(f"{prefix}PG_HOST"),
            "port": os.getenv(f"{prefix}PG_PORT", "5432"),
            "database": os.getenv(f"{prefix}PG_DATABASE"),
            "username": os.getenv(f"{prefix}PG_USERNAME"),
            "password": os.getenv(f"{prefix}PG_PASSWORD"),
            "sslmode": os.getenv(f"{prefix}PG_SSLMODE", "prefer")
        }
        
        if not all([config["host"], config["database"], config["username"], config["password"]]):
            available = TenantConfig.get_available_tenants()
            raise ValueError(
                f"Missing configuration for tenant: {tenant_name}\n"
                f"Available tenants: {', '.join(available)}"
            )
        
        return config
    
    @staticmethod
    def validate_tenant(tenant_name: str) -> bool:
        """
        Check if a tenant is properly configured.
        
        Args:
            tenant_name: Name of the tenant to validate.
            
        Returns:
            True if tenant is configured, False otherwise.
        """
        try:
            TenantConfig.get_config(tenant_name)
            return True
        except ValueError:
            return False
    
    @staticmethod
    def print_available_tenants():
        """Print all available configured tenants."""
        tenants = TenantConfig.get_available_tenants()
        if tenants:
            print("Available tenants:")
            for tenant in tenants:
                config = TenantConfig.get_config(tenant)
                print(f"  - {tenant}: {config['database']} on {config['host']}:{config['port']}")
        else:
            print("No tenants configured in .env file")


if __name__ == "__main__":
    # Test the configuration
    TenantConfig.print_available_tenants()
