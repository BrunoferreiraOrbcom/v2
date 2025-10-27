#!/usr/bin/env python3

"""
Test script to check fuel forecast results for a single vehicle.
"""

import pandas as pd
import pyodbc
import os
from dotenv import load_dotenv

# Load environment
load_dotenv()

def check_fuel_results():
    """Check latest fuel forecast results."""
    
    # Connect to database
    conn_str = f"Driver=ODBC Driver 17 for SQL Server;Server={os.getenv('SQL_SERVER')};Database={os.getenv('SQL_DATABASE')};Trusted_Connection=yes;"
    conn = pyodbc.connect(conn_str)
    
    # Query recent forecasts for one vehicle
    query = """
    SELECT TOP 50
        f.date_id,
        f.vehicle_id,
        f.p50,
        f.source_model
    FROM dbo.forecast_cost_monthly f
    WHERE f.cost_type_id = 1  -- fuel
      AND f.model_version = 'v1'
      AND f.horizon_months = 12
      AND f.vehicle_id = (SELECT TOP 1 vehicle_id FROM dbo.forecast_cost_monthly WHERE cost_type_id = 1 ORDER BY generated_at DESC)
    ORDER BY f.date_id
    """
    
    cursor = conn.cursor()
    cursor.execute(query)
    rows = cursor.fetchall()
    
    if rows:
        print("Recent Fuel Forecasts (Single Vehicle):")
        print("Date    | P50     | Model")
        print("-" * 30)
        for row in rows:
            print(f"{row[0]} | {row[2]:7.2f} | {row[3]}")
            
        # Check if values are all the same (flat)
        p50_values = [row[2] for row in rows]
        unique_values = set(p50_values)
        
        if len(unique_values) == 1:
            print(f"\n❌ ISSUE: All forecasts are the same value: {list(unique_values)[0]}")
        else:
            print(f"\n✅ SUCCESS: Forecasts have variation. Range: {min(p50_values):.2f} - {max(p50_values):.2f}")
            
        # Check for growth pattern
        if len(p50_values) >= 3:
            growth_trend = (p50_values[-1] - p50_values[0]) / p50_values[0] * 100
            print(f"Growth trend: {growth_trend:.1f}%")
    else:
        print("No forecast data found.")
    
    conn.close()

if __name__ == "__main__":
    check_fuel_results()