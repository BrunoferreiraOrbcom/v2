"""
Multi-tenant configuration management.
Provides tenant-specific database connection strings and configurations.
"""
import os
from dotenv import load_dotenv
from typing import Dict, List, Optional

load_dotenv()


class TenantConfig:
    """Manages multi-tenant database configurations."""
    
    @staticmethod
    def get_available_tenants() -> List[str]:
        """
        Get list of configured tenant names.
        
        Returns:
            List of tenant names found in environment variables.
        """
        tenants = set()
        for key in os.environ.keys():
            if key.endswith("_SQL_SERVER"):
                tenant_name = key.replace("_SQL_SERVER", "")
                # Exclude legacy SQL_SERVER variable
                if tenant_name != "SQL":
                    tenants.add(tenant_name)
        return sorted(list(tenants))
    
    @staticmethod
    def get_connection_string(tenant_name: str) -> str:
        """
        Get ODBC connection string for a specific tenant.
        
        Args:
            tenant_name: Name of the tenant (case-insensitive).
            
        Returns:
            ODBC connection string.
            
        Raises:
            ValueError: If tenant configuration is incomplete or missing.
        """
        tenant_name = tenant_name.upper()
        prefix = f"{tenant_name}_"
        
        server = os.getenv(f"{prefix}SQL_SERVER")
        database = os.getenv(f"{prefix}SQL_DATABASE")
        username = os.getenv(f"{prefix}SQL_USERNAME")
        password = os.getenv(f"{prefix}SQL_PASSWORD")
        driver = os.getenv(f"{prefix}SQL_DRIVER", "ODBC Driver 17 for SQL Server")
        
        if not all([server, database, username, password]):
            available = TenantConfig.get_available_tenants()
            raise ValueError(
                f"Missing configuration for tenant: {tenant_name}\n"
                f"Available tenants: {', '.join(available)}"
            )
        
        return (
            f"DRIVER={{{driver}}};"
            f"SERVER={server};"
            f"DATABASE={database};"
            f"UID={username};"
            f"PWD={password}"
        )
    
    @staticmethod
    def get_sqlalchemy_url(tenant_name: str, trust_certificate: bool = True) -> str:
        """
        Get SQLAlchemy connection URL for a specific tenant.
        
        Args:
            tenant_name: Name of the tenant (case-insensitive).
            trust_certificate: Whether to trust server certificate.
            
        Returns:
            SQLAlchemy connection URL.
            
        Raises:
            ValueError: If tenant configuration is incomplete or missing.
        """
        tenant_name = tenant_name.upper()
        prefix = f"{tenant_name}_"
        
        server = os.getenv(f"{prefix}SQL_SERVER")
        database = os.getenv(f"{prefix}SQL_DATABASE")
        username = os.getenv(f"{prefix}SQL_USERNAME")
        password = os.getenv(f"{prefix}SQL_PASSWORD")
        driver = os.getenv(f"{prefix}SQL_DRIVER", "ODBC Driver 17 for SQL Server")
        
        if not all([server, database, username, password]):
            available = TenantConfig.get_available_tenants()
            raise ValueError(
                f"Missing configuration for tenant: {tenant_name}\n"
                f"Available tenants: {', '.join(available)}"
            )
        
        url = (
            f"mssql+pyodbc://{username}:{password}@{server}/{database}"
            f"?driver={driver.replace(' ', '+')}"
        )
        
        if trust_certificate:
            url += "&TrustServerCertificate=yes"
        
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
            "server": os.getenv(f"{prefix}SQL_SERVER"),
            "database": os.getenv(f"{prefix}SQL_DATABASE"),
            "username": os.getenv(f"{prefix}SQL_USERNAME"),
            "password": os.getenv(f"{prefix}SQL_PASSWORD"),
            "driver": os.getenv(f"{prefix}SQL_DRIVER", "ODBC Driver 17 for SQL Server")
        }
        
        if not all([config["server"], config["database"], config["username"], config["password"]]):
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
                print(f"  - {tenant}: {config['database']} on {config['server']}")
        else:
            print("No tenants configured in .env file")


if __name__ == "__main__":
    # Test the configuration
    TenantConfig.print_available_tenants()
