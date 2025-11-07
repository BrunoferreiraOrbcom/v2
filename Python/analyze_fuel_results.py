#!/usr/bin/env python3

"""
Quick analysis of latest fuel forecast results to check seasonality.
"""

import os
import sys
import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import text

# Add src to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))

from src.db import get_engine
from src.config import get_config

# Load environment
load_dotenv()

def analyze_fuel_forecasts():
    """Analyze latest fuel forecasts for seasonality and realism."""
    
    cfg = get_config()
    engine = get_engine(cfg)
    
    # Query latest forecasts for analysis
    query = """
    SELECT 
        f.date_id,
        f.vehicle_id,
        f.p10,
        f.p50,
        f.p90,
        f.horizon_months,
        f.source_model,
        f.generated_at
    FROM forecast_cost_monthly f
    WHERE f.cost_type_id = 1  -- fuel
      AND f.model_version = 'v1'
      AND f.horizon_months = 12
    ORDER BY f.generated_at DESC, f.vehicle_id, f.date_id
    LIMIT 100
    """
    
    with engine.connect() as conn:
        df = pd.read_sql(text(query), conn)
    engine.dispose()
    
    if df.empty:
        print("No fuel forecast data found.")
        return
    
    print(f"Found {len(df)} forecast records")
    print(f"Latest generation: {df['generated_at'].max()}")
    print(f"Vehicles: {df['vehicle_id'].nunique()}")
    print(f"Date range: {df['date_id'].min()} to {df['date_id'].max()}")
    
    # Analyze by vehicle and month for seasonality
    sample_vehicle = df['vehicle_id'].value_counts().index[0]
    vehicle_data = df[df['vehicle_id'] == sample_vehicle].copy()
    vehicle_data['month'] = vehicle_data['date_id'] % 100
    vehicle_data = vehicle_data.sort_values('date_id')
    
    print(f"\nSample Vehicle {sample_vehicle} Forecasts:")
    print("Date    | P10     | P50     | P90     | Model")
    print("-" * 50)
    for _, row in vehicle_data.iterrows():
        print(f"{row['date_id']} | {row['p10']:7.2f} | {row['p50']:7.2f} | {row['p90']:7.2f} | {row['source_model']}")
    
    # Check for seasonality
    if len(vehicle_data) >= 12:
        monthly_avg = vehicle_data.groupby('month')['p50'].mean()
        monthly_std = vehicle_data.groupby('month')['p50'].std()
        
        print(f"\nMonthly P50 Averages (Vehicle {sample_vehicle}):")
        for month in range(1, 13):
            if month in monthly_avg.index:
                avg = monthly_avg[month]
                std = monthly_std[month] if month in monthly_std.index else 0
                print(f"Month {month:2d}: {avg:7.2f} ± {std:5.2f}")
        
        # Calculate seasonal strength
        total_var = vehicle_data['p50'].var()
        seasonal_var = monthly_avg.var()
        seasonal_strength = seasonal_var / total_var if total_var > 0 else 0
        print(f"\nSeasonal Strength: {seasonal_strength:.3f}")
        
        # Growth analysis
        first_value = vehicle_data['p50'].iloc[0]
        last_value = vehicle_data['p50'].iloc[-1]
        growth_rate = ((last_value / first_value) ** (1/len(vehicle_data))) - 1
        print(f"Monthly Growth Rate: {growth_rate*100:.2f}%")
    
    # Model distribution
    print(f"\nModel Distribution:")
    model_counts = df['source_model'].value_counts()
    for model, count in model_counts.items():
        print(f"  {model}: {count} ({count/len(df)*100:.1f}%)")

if __name__ == "__main__":
    analyze_fuel_forecasts()