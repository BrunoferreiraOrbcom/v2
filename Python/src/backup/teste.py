# forecast_fuel.py
# Complete Python script to calculate and store fuel cost forecasts
# Requirements: pip install pyodbc pandas scikit-learn numpy
# Update the connection string with your SQL Server details
# Run this script periodically (e.g., daily via scheduler) to update forecasts

import pyodbc
import pandas as pd
import numpy as np
from sklearn.preprocessing import LabelEncoder
from sklearn.ensemble import RandomForestRegressor
from datetime import datetime, timedelta
import warnings
warnings.filterwarnings('ignore')

# Configuration
SERVER = '192.168.252.10\\v2019'  # e.g., 'localhost\\SQLEXPRESS'
DATABASE = 'JAT_FM_ORBCOM_FORECAST'
UID = 'sa_dev'
PWD = 'Qwe123456'
FORECAST_HORIZON_DAYS = 365  # Forecast the next 365 days
FUEL_COST_TYPE_ID = 5
MODEL_RANDOM_STATE = 42
N_ESTIMATORS = 100

# Database connection
conn_str = (
    f"DRIVER={{SQL Server}};"
    f"SERVER={SERVER};"
    f"DATABASE={DATABASE};"
    f"UID={UID};"
    f"PWD={PWD};"
)
conn = pyodbc.connect(conn_str)
cur = conn.cursor()

def populate_dim_date(start_date, end_date):
    """Populate dim_date for future dates if not exists."""
    # Get max existing date
    cur.execute("SELECT MAX([date]) FROM dbo.dim_date")
    max_date_row = cur.fetchone()
    max_date = max_date_row[0] if max_date_row[0] else None
    
    # Convert max_date to datetime.date if it's a string
    if isinstance(max_date, str):
        max_date = datetime.strptime(max_date, '%Y-%m-%d').date()
    
    if max_date and max_date >= end_date:
        return
    
    current = (max_date + timedelta(days=1)) if max_date else start_date
    inserts = []
    while current <= end_date:
        date_id = int(current.strftime('%Y%m%d'))
        iso_year, iso_week, _ = current.isocalendar()
        month = current.month
        quarter = ((month - 1) // 3) + 1
        year = current.year
        is_workday = 1 if current.weekday() < 5 else 0
        is_holiday_pt = 0  # Approximate; enhance with holiday calendar if needed
        holiday_name = 'NULL'
        
        inserts.append(
            f"({date_id}, '{current}', {iso_year}, {iso_week}, {month}, {quarter}, {year}, "
            f"{is_workday}, {is_holiday_pt}, {holiday_name})"
        )
        current += timedelta(days=1)
    
    if inserts:
        query = (
            "INSERT INTO dbo.dim_date "
            "(date_id, [date], iso_year, iso_week, month, quarter, year, is_workday, is_holiday_pt, holiday_name) "
            "VALUES " + ", ".join(inserts)
        )
        cur.execute(query)
        conn.commit()

def get_historical_data():
    """Extract historical fuel cost data."""
    query = """
    SELECT 
        d.date,
        d.year,
        d.month,
        d.quarter,
        d.is_workday,
        d.is_holiday_pt,
        f.vehicle_id,
        v.vehicle_type,
        v.fuel,
        v.model,
        v.brand,
        v.VehicleAgeYears,
        f.amount
    FROM 
        dbo.fact_cost_line_daily f
        INNER JOIN dbo.dim_date d ON f.date_id = d.date_id
        INNER JOIN dbo.dim_vehicle v ON f.vehicle_id = v.vehicle_id
    WHERE 
        f.cost_type_id = %d
        AND f.amount > 0
    ORDER BY 
        f.vehicle_id, d.date;
    """ % FUEL_COST_TYPE_ID
    df = pd.read_sql(query, conn)
    df['date'] = pd.to_datetime(df['date'])
    return df

def get_active_vehicles():
    """Get active vehicles."""
    query = """
    SELECT 
        vehicle_id,
        vehicle_type,
        fuel,
        model,
        brand,
        in_service_date
    FROM 
        dbo.dim_vehicle
    WHERE 
        (out_service_date IS NULL OR out_service_date > CAST(GETDATE() AS DATE))
        AND (in_service_date IS NULL OR in_service_date <= CAST(GETDATE() AS DATE));
    """
    vehicles = pd.read_sql(query, conn)
    vehicles['in_service_date'] = pd.to_datetime(vehicles['in_service_date'])
    return vehicles

def get_all_vehicle_attributes():
    """Get all possible vehicle attributes for encoding."""
    query = """
    SELECT 
        vehicle_type,
        fuel,
        model,
        brand
    FROM 
        dbo.dim_vehicle
    """
    return pd.read_sql(query, conn)

def prepare_features(df):
    """Add temporal and lagged features."""
    df['day_of_week'] = df['date'].dt.dayofweek
    df['is_weekend'] = df['day_of_week'].isin([5, 6]).astype(int)
    
    df = df.sort_values(['vehicle_id', 'date'])
    df['lag1_amount'] = df.groupby('vehicle_id')['amount'].shift(1)
    df['lag7_amount'] = df.groupby('vehicle_id')['amount'].shift(7)
    df['rolling_mean_7d'] = df.groupby('vehicle_id')['amount'].rolling(window=7, min_periods=1).mean().reset_index(level=0, drop=True)
    
    return df

def train_model(X, y):
    """Train Random Forest model."""
    model = RandomForestRegressor(n_estimators=N_ESTIMATORS, random_state=MODEL_RANDOM_STATE)
    model.fit(X, y)
    return model

def generate_future_df(historical_df, vehicles, future_dates):
    """Generate future DataFrame with features."""
    future_data = []
    current_date = datetime.utcnow().date()
    
    for _, vehicle in vehicles.iterrows():
        in_service_date = vehicle['in_service_date'].date() if pd.notna(vehicle['in_service_date']) else None
        for date in future_dates:
            age_days = (date - in_service_date).days if in_service_date else np.nan
            vehicle_age_years = age_days / 365.25 if not np.isnan(age_days) else np.nan
            
            future_data.append({
                'date': date,
                'vehicle_id': vehicle['vehicle_id'],
                'vehicle_type': vehicle['vehicle_type'],
                'fuel': vehicle['fuel'],
                'model': vehicle['model'],
                'brand': vehicle['brand'],
                'VehicleAgeYears': vehicle_age_years
            })
    
    future_df = pd.DataFrame(future_data)
    future_df['date'] = pd.to_datetime(future_df['date'])
    future_df['year'] = future_df['date'].dt.year
    future_df['month'] = future_df['date'].dt.month
    future_df['quarter'] = future_df['date'].dt.quarter
    future_df['day_of_week'] = future_df['date'].dt.dayofweek
    future_df['is_weekend'] = future_df['day_of_week'].isin([5, 6]).astype(int)
    future_df['is_workday'] = (future_df['is_weekend'] == 0).astype(int)
    future_df['is_holiday_pt'] = 0  # Approximate
    
    # Merge last lagged features from historical
    last_lags = historical_df.sort_values('date').groupby('vehicle_id').tail(1)[
        ['vehicle_id', 'lag1_amount', 'lag7_amount', 'rolling_mean_7d']
    ]
    future_df = future_df.merge(last_lags, on='vehicle_id', how='left')
    
    # Fill NaN for ages and lags
    mean_age = historical_df['VehicleAgeYears'].mean()
    future_df['VehicleAgeYears'].fillna(mean_age, inplace=True)
    future_df[['lag1_amount', 'lag7_amount', 'rolling_mean_7d']].fillna(0, inplace=True)
    
    return future_df

def main():
    # Define forecast period
    start_forecast_date = datetime.utcnow().date() + timedelta(days=1)
    end_forecast_date = start_forecast_date + timedelta(days=FORECAST_HORIZON_DAYS - 1)
    future_dates = pd.date_range(start=start_forecast_date, end=end_forecast_date)
    
    # Populate dim_date for future dates
    populate_dim_date(start_forecast_date, end_forecast_date)
    
    # Get data
    historical_df = get_historical_data()
    if historical_df.empty:
        print("No historical fuel data found.")
        return
    
    vehicles = get_active_vehicles()
    if vehicles.empty:
        print("No active vehicles found.")
        return
    
    # Get all vehicle attributes for encoding
    all_vehicle_attrs = get_all_vehicle_attributes()
    
    # Prepare historical features
    historical_df = prepare_features(historical_df)
    
    # Initialize and fit LabelEncoders on all possible vehicle attributes
    le_vehicle_type = LabelEncoder()
    le_fuel = LabelEncoder()
    le_model = LabelEncoder()
    le_brand = LabelEncoder()
    
    le_vehicle_type.fit(all_vehicle_attrs['vehicle_type'])
    le_fuel.fit(all_vehicle_attrs['fuel'])
    le_model.fit(all_vehicle_attrs['model'])
    le_brand.fit(all_vehicle_attrs['brand'])
    
    # Encode historical data
    historical_df['vehicle_type_encoded'] = le_vehicle_type.transform(historical_df['vehicle_type'])
    historical_df['fuel_encoded'] = le_fuel.transform(historical_df['fuel'])
    historical_df['model_encoded'] = le_model.transform(historical_df['model'])
    historical_df['brand_encoded'] = le_brand.transform(historical_df['brand'])
    
    # Encode active vehicles
    vehicles['vehicle_type_encoded'] = le_vehicle_type.transform(vehicles['vehicle_type'])
    vehicles['fuel_encoded'] = le_fuel.transform(vehicles['fuel'])
    vehicles['model_encoded'] = le_model.transform(vehicles['model'])
    vehicles['brand_encoded'] = le_brand.transform(vehicles['brand'])
    
    # Features
    features = [
        'year', 'month', 'quarter', 'is_workday', 'is_holiday_pt', 'day_of_week', 'is_weekend',
        'vehicle_id', 'vehicle_type_encoded', 'fuel_encoded', 'model_encoded', 'brand_encoded',
        'VehicleAgeYears', 'lag1_amount', 'lag7_amount', 'rolling_mean_7d'
    ]
    X = historical_df[features].fillna(0)
    y = historical_df['amount']
    
    # Train model
    model = train_model(X, y)
    print(f"Model trained with {len(historical_df)} records.")
    
    # Generate future DataFrame
    future_df = generate_future_df(historical_df, vehicles, future_dates)
    
    # Add encoded features to future_df
    future_df['vehicle_type_encoded'] = le_vehicle_type.transform(future_df['vehicle_type'])
    future_df['fuel_encoded'] = le_fuel.transform(future_df['fuel'])
    future_df['model_encoded'] = le_model.transform(future_df['model'])
    future_df['brand_encoded'] = le_brand.transform(future_df['brand'])
    
    # Predict
    X_future = future_df[features].fillna(0)
    future_df['predicted_amount'] = model.predict(X_future)
    future_df['predicted_amount'] = future_df['predicted_amount'].round(2)
    future_df['predicted_amount'] = future_df['predicted_amount'].clip(lower=0)  # No negative costs
    
    # Add date_id
    future_df['date_id'] = future_df['date'].dt.strftime('%Y%m%d').astype(int)
    
    # Clear old future forecasts
    current_date_id = int(datetime.utcnow().strftime('%Y%m%d'))
    cur.execute(
        "DELETE FROM dbo.fact_cost_forecast_daily WHERE cost_type_id = ? AND date_id > ?",
        FUEL_COST_TYPE_ID, current_date_id
    )
    conn.commit()
    print("Cleared old future forecasts.")
    
    # Insert new forecasts
    inserts = [
        f"({row.date_id}, {row.vehicle_id}, {FUEL_COST_TYPE_ID}, {row.predicted_amount})"
        for row in future_df.itertuples()
    ]
    if inserts:
        query = (
            "INSERT INTO dbo.fact_cost_forecast_daily "
            "(date_id, vehicle_id, cost_type_id, predicted_amount) VALUES " + ", ".join(inserts)
        )
        cur.execute(query)
        conn.commit()
        print(f"Inserted {len(inserts)} forecast records.")
    
    conn.close()

if __name__ == "__main__":
    main()