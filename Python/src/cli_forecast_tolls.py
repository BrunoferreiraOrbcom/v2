#!/usr/bin/env python3
"""
CLI for tolls forecasting pipeline.

Loads historical tolls data with route patterns and usage information,
fits LightGBM quantile models (with ETS fallback), and stores monthly forecasts.
"""

import argparse
import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path

# Add src to Python path for absolute imports
sys.path.insert(0, str(Path(__file__).parent))

import config
import db
from repos.tolls_repository import TollsRepository, TollsDataRequest
from repos.costs_repository import CostsRepository
from scenarios.service import ScenarioService
from forecasting.tolls_forecaster import TollsForecaster, TollsForecastParams


def setup_logging(verbose: bool = False, debug: bool = False) -> None:
    """Configure logging based on verbosity level."""
    if debug:
        level = logging.DEBUG
    elif verbose:
        level = logging.INFO
    else:
        level = logging.WARNING
    
    logging.basicConfig(
        level=level,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )


def parse_date(date_str: str) -> datetime:
    """Parse date string in YYYY-MM-DD format."""
    try:
        return datetime.strptime(date_str, '%Y-%m-%d')
    except ValueError:
        raise argparse.ArgumentTypeError(f"Invalid date format: {date_str}. Use YYYY-MM-DD")


def main():
    parser = argparse.ArgumentParser(description="Generate monthly tolls forecasts")
    
    # Tenant configuration
    parser.add_argument('--tenant', type=str, default=None,
                       help='Tenant name (e.g., ORBCOM, JAT, CLIENT_A)')
    
    # Date range
    parser.add_argument('--start-date', type=parse_date,
                       help='Start date for history (YYYY-MM-DD). Default: ~2 years ago')
    parser.add_argument('--end-date', type=parse_date,
                       help='End date for history (YYYY-MM-DD). Default: today')
    
    # Forecast parameters
    parser.add_argument('--horizon-months', type=int,
                       help='Forecast horizon in months (default from config)')
    parser.add_argument('--min-months-history', type=int,
                       help='Minimum months of history required (default from config)')
    
    # Purge controls
    parser.add_argument('--purge', action='store_true',
                       help='Delete existing forecasts before inserting new ones')
    parser.add_argument('--purge-only', action='store_true',
                       help='Only delete existing forecasts (no new forecasting)')
    parser.add_argument('--purge-from', type=int,
                       help='Start of purge date range (YYYYMM)')
    parser.add_argument('--purge-to', type=int,
                       help='End of purge date range (YYYYMM)')
    
    # Logging
    parser.add_argument('--verbose', action='store_true',
                       help='Enable verbose logging (INFO level)')
    parser.add_argument('--debug', action='store_true',
                       help='Enable debug logging (DEBUG level)')
    # Scenario options
    parser.add_argument('--scenario-file', type=str, default=None, help='Path to YAML scenario config (uplift)')
    parser.add_argument('--scenario-name', type=str, default=None, help='Override scenario name from YAML')
    parser.add_argument('--scenario-purge', action='store_true', help='Purge existing scenario rows before inserting')
    
    args = parser.parse_args()
    
    # Setup logging
    setup_logging(args.verbose, args.debug)
    logger = logging.getLogger(__name__)
    
    try:
        # Load configuration
        config_obj = config.get_config(args.tenant)
        logger.info(f"Loaded config: host={config_obj.pg_host}, db={config_obj.pg_database}")
        
        # Override config with CLI arguments
        horizon_months = args.horizon_months or config_obj.horizon_months
        min_months_history = args.min_months_history or config_obj.min_months_history
        
        logger.info(f"Forecast parameters: horizon={horizon_months}, min_history={min_months_history}")
        
        # Create database engine and repository
        engine = db.get_engine(config_obj)
        repo = TollsRepository(engine, schema=config_obj.schema)
        costs_repo = CostsRepository(engine, schema=config_obj.schema)
        
        # Resolve tolls cost type ID
        if config_obj.tolls_cost_type_id:
            cost_type_id = config_obj.tolls_cost_type_id
            logger.info(f"Using configured tolls cost_type_id: {cost_type_id}")
        else:
            cost_type_id = repo.resolve_tolls_cost_type_id(list(config_obj.tolls_cost_type_codes))
        
        # Handle purge operations
        if args.purge or args.purge_only:
            logger.info("Executing purge operation...")
            deleted_count = repo.purge_forecasts(
                table=config_obj.forecast_table,
                date_column=config_obj.forecast_date_column,
                cost_type_id=cost_type_id,
                model_version=config_obj.model_version,
                horizon_months=horizon_months,
                purge_from=args.purge_from,
                purge_to=args.purge_to
            )
            logger.info(f"Purge completed: {deleted_count} rows deleted")
            
            if args.purge_only:
                logger.info("Purge-only mode: exiting without forecasting")
                return
        
        # Set default date range
        end_date = args.end_date or datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        start_date = args.start_date or (end_date - timedelta(days=730))  # ~2 years
        
        logger.info(f"Data window: {start_date.date()} to {end_date.date()}")
        
        # Load tolls data
        data_request = TollsDataRequest(
            cost_type_id=cost_type_id,
            start_date=start_date,
            end_date=end_date
        )
        
        logger.info("Loading tolls history with route and usage information...")
        daily_df = repo.load_daily_tolls(data_request)
        
        if daily_df.empty:
            logger.warning("No tolls data found for the specified criteria")
            return
        
        logger.info(f"Loaded {len(daily_df)} daily records for {daily_df['vehicle_id'].nunique()} vehicles")
        
        # Generate forecasts
        forecast_params = TollsForecastParams(
            horizon_months=horizon_months,
            min_months_history=min_months_history
        )
        
        forecaster = TollsForecaster(forecast_params)
        logger.info("Generating tolls forecasts...")
        
        forecast_df = forecaster.forecast(daily_df)
        
        if forecast_df.empty:
            logger.warning("No forecasts generated")
            return
        
        logger.info(f"Generated {len(forecast_df)} forecast records for {forecast_df['vehicle_id'].nunique()} vehicles")
        
        # Log monthly fleet totals for sanity check
        if args.verbose or args.debug:
            monthly_totals = forecast_df.groupby('date_key')[['p10_amount', 'p50_amount', 'p90_amount']].sum()
            logger.info("Monthly fleet totals (all vehicles):")
            for date_key, row in monthly_totals.head(6).iterrows():  # Show first 6 months
                year_month = f"{str(date_key)[:4]}-{str(date_key)[4:6]}"
                logger.info(f"  {year_month}: p10={row['p10_amount']:.2f}, p50={row['p50_amount']:.2f}, p90={row['p90_amount']:.2f}")
        
        # Deviation guardrail
        recent_actuals = daily_df[daily_df['dt'] >= (end_date - timedelta(days=180))]  # Last 6 months
        if not recent_actuals.empty:
            recent_monthly_mean = recent_actuals.groupby(recent_actuals['dt'].dt.to_period('M'))['amount'].sum().mean()
            first_forecast_total = forecast_df[forecast_df['date_key'] == forecast_df['date_key'].min()]['p50_amount'].sum()
            
            if recent_monthly_mean > 0:
                deviation_pct = abs(first_forecast_total - recent_monthly_mean) / recent_monthly_mean * 100
                if deviation_pct > 15:
                    logger.warning(f"First forecast month total deviates {deviation_pct:.1f}% from recent 6-month mean")
                    logger.warning(f"Recent mean: {recent_monthly_mean:.2f}, First forecast: {first_forecast_total:.2f}")
        
        # Convert date_key to date_id if needed for storage
        if config_obj.forecast_date_column == 'date_id' and 'date_key' in forecast_df.columns:
            forecast_df['date_id'] = forecast_df['date_key'].astype(str).str[:6].astype(int)
            logger.info("Converted date_key to monthly date_id format (YYYYMM)")
        
        # Store forecasts
        logger.info(f"Storing forecasts to {config_obj.forecast_table}...")
        
        inserted_count = repo.upsert_tolls_forecast(
            df=forecast_df,
            table=config_obj.forecast_table,
            date_column=config_obj.forecast_date_column,
            cost_type_id=cost_type_id,
            horizon_months=horizon_months,
            model_version=config_obj.model_version
        )
        
        logger.info(f"Pipeline completed successfully: {inserted_count} rows inserted")

        # Scenario uplifts (optional)
        if args.scenario_file:
            try:
                sc_service = ScenarioService()
                sc_cfg = sc_service.from_yaml(args.scenario_file)
                if args.scenario_name:
                    sc_cfg.name = args.scenario_name

                # Ensure base forecasts have date_id if needed for scenario alignment
                base_for_sc = forecast_df.copy()
                if config_obj.forecast_date_column == 'date_id' and 'date_id' not in base_for_sc.columns:
                    base_for_sc['date_id'] = base_for_sc['date_key'].astype(str).str[:6].astype(int)

                # Purge existing scenario rows if requested
                if args.scenario_purge:
                    deleted = costs_repo.purge_scenario(
                        scenario_name=sc_cfg.name,
                        model_version=config_obj.model_version,
                        cost_type_id=cost_type_id,
                        forecast_date_column=config_obj.forecast_date_column,
                    )
                    logger.info(f"Purged {deleted} scenario rows for '{sc_cfg.name}'")

                # Compute deltas using per-km method (tolls correlates with kms)
                deltas = sc_service.compute_fuel_uplift(
                    hist=daily_df,
                    base_forecasts=base_for_sc,
                    cost_type_id=cost_type_id,
                    cfg=sc_cfg,
                    forecast_date_column=config_obj.forecast_date_column,
                    model_version=config_obj.model_version,
                    horizon_months=horizon_months,
                    source_model='scenario_uplift',
                )
                if deltas.empty:
                    logger.warning("Scenario produced no deltas (check months overlap and YAML)")
                else:
                    # Upsert scenario deltas
                    s_ins = costs_repo.upsert_scenario_deltas(
                        deltas,
                        scenario_name=sc_cfg.name,
                        model_version=config_obj.model_version,
                        horizon_months=horizon_months,
                        cost_type_id=cost_type_id,
                        forecast_date_column=config_obj.forecast_date_column,
                    )
                    tot = float(deltas.get('delta_p50', deltas.get('p50_amount')).sum()) if not deltas.empty else 0.0
                    logger.info(f"Inserted {s_ins} scenario rows (name={sc_cfg.name}, total uplift p50={tot:.2f})")
            except Exception as se:
                logger.error(f"Scenario processing failed: {se}")
        
    except Exception as e:
        logger.error(f"Pipeline failed: {e}")
        if args.debug:
            import traceback
            logger.error(traceback.format_exc())
        sys.exit(1)


if __name__ == "__main__":
    main()