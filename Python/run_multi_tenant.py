"""
Multi-tenant forecast runner.
Runs forecast CLI scripts for multiple tenants sequentially.
"""
import subprocess
import sys
import argparse
from pathlib import Path
from typing import List, Optional
from src.tenant_config import TenantConfig


def run_forecast_for_tenant(tenant_name: str, script_name: str, extra_args: Optional[List[str]] = None) -> int:
    """
    Run forecast script for a specific tenant.
    
    Args:
        tenant_name: Name of the tenant.
        script_name: Name of the CLI script to run (e.g., 'cli_forecast_fuel.py').
        extra_args: Additional command-line arguments to pass to the script.
        
    Returns:
        Return code from the subprocess (0 = success).
    """
    print(f"\n{'='*70}")
    print(f"Running {script_name} for Tenant: {tenant_name}")
    print(f"{'='*70}\n")
    
    script_path = Path("src") / script_name
    if not script_path.exists():
        print(f"✗ Error: Script not found: {script_path}")
        return 1
    
    # Build command
    cmd = [sys.executable, str(script_path), "--tenant", tenant_name]
    if extra_args:
        cmd.extend(extra_args)
    
    # Run the script
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True
    )
    
    if result.returncode == 0:
        print(f"✓ Success for {tenant_name}")
        if result.stdout:
            print(result.stdout)
    else:
        print(f"✗ Error for {tenant_name}")
        if result.stderr:
            print(result.stderr)
        if result.stdout:
            print(result.stdout)
    
    return result.returncode


def main():
    parser = argparse.ArgumentParser(
        description="Run forecast scripts for multiple tenants",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Run all scripts for all tenants
  python run_multi_tenant.py
  
  # Run specific script for all tenants
  python run_multi_tenant.py --scripts cli_forecast_fuel.py
  
  # Run all scripts for specific tenants
  python run_multi_tenant.py --tenants ORBCOM JAT
  
  # Run specific script for specific tenant
  python run_multi_tenant.py --tenants ORBCOM --scripts cli_forecast_fuel.py
        """
    )
    
    parser.add_argument(
        "--tenants",
        nargs="+",
        help="Specific tenant names to run (default: all configured tenants)"
    )
    
    parser.add_argument(
        "--scripts",
        nargs="+",
        help="Specific CLI scripts to run (default: all cli_forecast_*.py)"
    )
    
    parser.add_argument(
        "--list-tenants",
        action="store_true",
        help="List all available tenants and exit"
    )
    
    args = parser.parse_args()
    
    # List tenants if requested
    if args.list_tenants:
        TenantConfig.print_available_tenants()
        return
    
    # Determine tenants to process
    if args.tenants:
        tenants = [t.upper() for t in args.tenants]
        # Validate tenants
        for tenant in tenants:
            if not TenantConfig.validate_tenant(tenant):
                print(f"Error: Tenant '{tenant}' is not properly configured")
                TenantConfig.print_available_tenants()
                sys.exit(1)
    else:
        tenants = TenantConfig.get_available_tenants()
        if not tenants:
            print("Error: No tenants configured in .env file")
            sys.exit(1)
    
    # Determine scripts to run
    if args.scripts:
        scripts = args.scripts
    else:
        # Find all cli_forecast_*.py scripts
        src_dir = Path("src")
        scripts = [f.name for f in src_dir.glob("cli_forecast_*.py")]
        if not scripts:
            print("Error: No cli_forecast_*.py scripts found in src/ directory")
            sys.exit(1)
    
    print(f"\n{'#'*70}")
    print(f"Multi-Tenant Forecast Runner")
    print(f"{'#'*70}")
    print(f"Tenants: {', '.join(tenants)}")
    print(f"Scripts: {', '.join(scripts)}")
    print(f"{'#'*70}\n")
    
    # Track results
    total_runs = 0
    successful_runs = 0
    failed_runs = 0
    
    # Run each script for each tenant
    for script in scripts:
        for tenant_name in tenants:
            total_runs += 1
            return_code = run_forecast_for_tenant(tenant_name, script)
            if return_code == 0:
                successful_runs += 1
            else:
                failed_runs += 1
    
    # Print summary
    print(f"\n{'='*70}")
    print(f"Summary")
    print(f"{'='*70}")
    print(f"Total runs:       {total_runs}")
    print(f"Successful:       {successful_runs}")
    print(f"Failed:           {failed_runs}")
    print(f"{'='*70}\n")
    
    if failed_runs > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
