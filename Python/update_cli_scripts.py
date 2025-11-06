"""
Script to add --tenant argument to all CLI forecast scripts.
This script updates all cli_forecast_*.py files in the src directory.
"""
import os
from pathlib import Path


def update_cli_script(script_path: Path) -> bool:
    """
    Update a CLI script to support --tenant argument.
    
    Args:
        script_path: Path to the CLI script.
        
    Returns:
        True if file was modified, False otherwise.
    """
    with open(script_path, 'r', encoding='utf-8') as f:
        content = f.read()
    
    # Check if already has --tenant argument
    if '--tenant' in content:
        print(f"  ✓ {script_path.name} already has --tenant argument")
        return False
    
    # Add --tenant to parse_args function
    # Look for the first p.add_argument line
    lines = content.split('\n')
    new_lines = []
    modified = False
    
    for i, line in enumerate(lines):
        new_lines.append(line)
        
        # Insert --tenant after the ArgumentParser description line
        if 'argparse.ArgumentParser' in line and not modified:
            # Find the next p.add_argument line
            for j in range(i + 1, len(lines)):
                if 'p.add_argument' in lines[j]:
                    # Insert --tenant argument before the first p.add_argument
                    indent = len(lines[j]) - len(lines[j].lstrip())
                    tenant_arg = ' ' * indent + 'p.add_argument("--tenant", type=str, default=None, help="Tenant name (e.g., ORBCOM, JAT, CLIENT_A)")'
                    new_lines.append(tenant_arg)
                    modified = True
                    break
    
    if not modified:
        print(f"  ✗ {script_path.name} - Could not find insertion point")
        return False
    
    # Update get_config() call to include args.tenant
    new_content = '\n'.join(new_lines)
    
    # Replace get_config() with get_config(args.tenant)
    if 'cfg = get_config()' in new_content:
        new_content = new_content.replace('cfg = get_config()', 'cfg = get_config(args.tenant)')
        modified = True
    elif 'config = get_config()' in new_content:
        new_content = new_content.replace('config = get_config()', 'config = get_config(args.tenant)')
        modified = True
    
    if modified:
        with open(script_path, 'w', encoding='utf-8') as f:
            f.write(new_content)
        print(f"  ✓ {script_path.name} updated successfully")
        return True
    else:
        print(f"  ✗ {script_path.name} - No changes made")
        return False


def main():
    src_dir = Path(__file__).parent / "src"
    
    # Find all cli_forecast_*.py files
    cli_scripts = list(src_dir.glob("cli_forecast_*.py"))
    
    if not cli_scripts:
        print("No cli_forecast_*.py files found in src/ directory")
        return
    
    print(f"Found {len(cli_scripts)} CLI scripts to update:")
    print("-" * 60)
    
    updated_count = 0
    for script_path in sorted(cli_scripts):
        if update_cli_script(script_path):
            updated_count += 1
    
    print("-" * 60)
    print(f"Updated {updated_count} out of {len(cli_scripts)} scripts")


if __name__ == "__main__":
    main()
