#!/usr/bin/env python3
"""
Debug script to analyze tolls data patterns and understand why forecasts are so low.
"""

import sys
import os
sys.path.append('src')

from repos.tolls_repository import TollsRepository
from config import AppConfig
from forecasting.tolls_forecaster import TollsForecaster, TollsForecastParams
import pandas as pd
import numpy as np

# Load configuration
config = AppConfig('192.168.252.10\\v2019', 'JAT_FM_ORBCOM_FORECAST')
repo = TollsRepository(config.get_db_engine())
forecaster = TollsForecaster(TollsForecastParams(horizon_months=12))

print("=== TOLLS DATA PATTERN ANALYSIS ===")

# Get tolls data
from datetime import datetime
from repos.tolls_repository import TollsDataRequest

cost_type_id = repo.resolve_tolls_cost_type_id(['TOLLS', 'TOLL', 'PORTAGENS'])
req = TollsDataRequest(
    cost_type_id=cost_type_id,
    start_date=datetime(2024, 1, 1),
    end_date=datetime(2025, 10, 23)
)

daily_data = repo.load_daily_tolls(req)
print(f"Total daily records: {len(daily_data)}")
print(f"Vehicles: {daily_data['vehicle_id'].nunique()}")
print(f"Date range: {daily_data['date'].min()} to {daily_data['date'].max()}")

# Aggregate to monthly (same as forecaster does)
monthly_df = forecaster._aggregate_to_monthly(daily_data)
print(f"Monthly records: {len(monthly_df)}")
print(f"Vehicles with monthly data: {monthly_df['vehicle_id'].nunique()}")

# Analyze first 5 vehicles in detail
sample_vehicles = monthly_df['vehicle_id'].unique()[:5]

print("\n=== VEHICLE PATTERN ANALYSIS ===")
for vehicle_id in sample_vehicles:
    vehicle_data = monthly_df[monthly_df['vehicle_id'] == vehicle_id].copy()
    vehicle_data = forecaster._prepare_monthly_series(vehicle_data)
    amounts = vehicle_data['amount']
    
    # Assess patterns
    sparsity_ratio, pattern_type, stats = forecaster._assess_tolls_sparsity(amounts)
    cv, volatility_desc = forecaster._assess_volatility(amounts)
    
    print(f"\n--- Vehicle {vehicle_id} ---")
    print(f"Months: {len(amounts)}")
    print(f"Pattern: {pattern_type} (sparsity={sparsity_ratio:.3f})")
    print(f"Volatility: CV={cv:.3f} ({volatility_desc})")
    print(f"Stats: {stats}")
    print(f"Last 6 months: {amounts.tail(6).tolist()}")
    print(f"Total in period: {amounts.sum():.2f}")
    
    # Test tolls-specific modeling
    tolls_result = forecaster._fit_tolls_specific_model(amounts, stats)
    if tolls_result:
        print(f"Tolls model: {tolls_result['method']} -> {tolls_result['expected_monthly']:.2f}/month")
    else:
        print("Tolls model: None (falling back to robust trend)")

print(f"\n=== FLEET SUMMARY ===")
all_vehicles = monthly_df['vehicle_id'].unique()
pattern_counts = {'regular': 0, 'irregular': 0, 'sparse': 0, 'very_sparse': 0, 'insufficient': 0}

total_recent_6m = 0
for vehicle_id in all_vehicles:
    vehicle_data = monthly_df[monthly_df['vehicle_id'] == vehicle_id].copy()
    if len(vehicle_data) < 12:
        pattern_counts['insufficient'] += 1
        continue
        
    vehicle_data = forecaster._prepare_monthly_series(vehicle_data)
    amounts = vehicle_data['amount']
    
    sparsity_ratio, pattern_type, stats = forecaster._assess_tolls_sparsity(amounts)
    pattern_counts[pattern_type] += 1
    
    # Sum recent 6 months for fleet total
    recent_6 = amounts.tail(6).sum()
    total_recent_6m += recent_6

print(f"Pattern distribution: {pattern_counts}")
print(f"Recent 6-month fleet total: {total_recent_6m:.2f}")
print(f"Recent 6-month fleet average/month: {total_recent_6m/6:.2f}")