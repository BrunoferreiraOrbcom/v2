#!/usr/bin/env python3
"""
Top-level launcher for tolls forecasting.
Simplifies running from the Python directory without path issues.
"""

import sys
from pathlib import Path

# Add src to Python path
sys.path.insert(0, str(Path(__file__).parent / "src"))

# Import and run the CLI
from cli_forecast_tolls import main

if __name__ == "__main__":
    main()