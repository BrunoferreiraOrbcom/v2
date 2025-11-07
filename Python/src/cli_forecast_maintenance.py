#!/usr/bin/env python3
"""
CLI for maintenance forecasting pipeline.

Loads historical maintenance data with event metadata,
fits LightGBM quantile models (with ETS fallback), and stores monthly forecasts.
"""

import argparse
import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path

# Ensure src is on the path
sys.path.insert(0, str(Path(__file__).parent))

import config
import db
from repos.maintenance_repository import MaintenanceRepository, MaintenanceDataRequest
from forecasting.maintenance_forecaster import MaintenanceForecaster, MaintForecastParams
from repos.costs_repository import CostsRepository
from scenarios.service import ScenarioService


def setup_logging(verbose: bool = False, debug: bool = False) -> None:
    if debug:
        level = logging.DEBUG
    elif verbose:
        level = logging.INFO
    else:
        level = logging.WARNING
    logging.basicConfig(level=level, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', datefmt='%Y-%m-%d %H:%M:%S')


def parse_date(s: str) -> datetime:
    try:
        return datetime.strptime(s, '%Y-%m-%d')
    except ValueError:
        raise argparse.ArgumentTypeError(f"Invalid date format: {s}. Use YYYY-MM-DD")


def main():
    parser = argparse.ArgumentParser(description="Generate monthly maintenance forecasts")
    parser.add_argument('--tenant', type=str, default=None, help='Tenant name (e.g., ORBCOM, JAT, CLIENT_A)')
    parser.add_argument('--start-date', type=parse_date, help='Start date (YYYY-MM-DD). Default: ~2 years ago')
    parser.add_argument('--end-date', type=parse_date, help='End date (YYYY-MM-DD). Default: today')
    parser.add_argument('--horizon-months', type=int, help='Forecast horizon (months)')
    parser.add_argument('--min-months-history', type=int, help='Minimum months of history required')
    parser.add_argument('--purge', action='store_true', help='Delete existing forecasts before inserting new ones')
    parser.add_argument('--purge-only', action='store_true', help='Only purge, no forecasting')
    parser.add_argument('--purge-from', type=int, help='Purge start (YYYYMM)')
    parser.add_argument('--purge-to', type=int, help='Purge end (YYYYMM)')
    parser.add_argument('--verbose', action='store_true', help='Verbose logging (INFO)')
    parser.add_argument('--debug', action='store_true', help='Debug logging (DEBUG)')
    # Guardrail and behavior flags
    parser.add_argument('--damped-trend', dest='damped_trend', action='store_true', help='Enable damped trend in ETS fallback (default on)')
    parser.add_argument('--no-damped-trend', dest='damped_trend', action='store_false', help='Disable damped trend in ETS fallback')
    parser.set_defaults(damped_trend=True)
    parser.add_argument('--growth-cap', type=float, default=0.5, help='Monthly growth cap (fraction) for ETS p50, default 0.5')
    parser.add_argument('--floor-pct', type=float, default=0.05, help='Floor as percent of last non-zero spend, default 0.05')
    parser.add_argument('--align-global-start', dest='align_start', action='store_true', help='Align forecast start to the last global actual month')
    parser.add_argument('--no-align-global-start', dest='align_start', action='store_false', help='Do not align forecast start globally (default)')
    parser.set_defaults(align_start=False)
    parser.add_argument('--ramp-in-months', type=int, default=0, help='Blend from last actual to ETS p50 over N months (0 disables)')
    # Scenario options
    parser.add_argument('--scenario-file', type=str, default=None, help='Path to YAML scenario config (uplift)')
    parser.add_argument('--scenario-name', type=str, default=None, help='Override scenario name from YAML')
    parser.add_argument('--scenario-purge', action='store_true', help='Purge existing scenario rows before inserting')

    args = parser.parse_args()
    setup_logging(args.verbose, args.debug)
    log = logging.getLogger(__name__)

    try:
        cfg = config.get_config(args.tenant)
        log.info(f"Loaded config: host={cfg.pg_host}, db={cfg.pg_database}")

        horizon = args.horizon_months or cfg.horizon_months
        min_hist = args.min_months_history or cfg.min_months_history
        log.info(f"Forecast parameters: horizon={horizon}, min_history={min_hist}")

        engine = db.get_engine(cfg)
        repo = MaintenanceRepository(engine, schema=cfg.schema)
        costs_repo = CostsRepository(engine, schema=cfg.schema)

        # Resolve maintenance cost_type_id
        if cfg.maint_cost_type_id:
            cost_type_id = cfg.maint_cost_type_id
            log.info(f"Using configured MAINT cost_type_id: {cost_type_id}")
        else:
            cost_type_id = repo.resolve_maint_cost_type_id(list(cfg.maint_cost_type_codes))

        # Purge handling
        if args.purge or args.purge_only:
            deleted = repo.purge_forecasts(
                table=cfg.forecast_table,
                date_column=cfg.forecast_date_column,
                cost_type_id=cost_type_id,
                model_version=cfg.model_version,
                horizon_months=horizon,
                purge_from=args.purge_from,
                purge_to=args.purge_to,
            )
            log.info(f"Purge completed: {deleted} rows deleted")
            if args.purge_only:
                return

        # Date range defaults
        end_date = args.end_date or datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        start_date = args.start_date or (end_date - timedelta(days=730))
        log.info(f"Data window: {start_date.date()} to {end_date.date()}")

        # Load data
        data_req = MaintenanceDataRequest(cost_type_id=cost_type_id, start_date=start_date, end_date=end_date)
        log.info("Loading maintenance history with event metadata...")
        daily = repo.load_daily_maint(data_req)
        if daily.empty:
            log.warning("No maintenance data found")
            return
        log.info(f"Loaded {len(daily)} daily records for {daily['vehicle_id'].nunique()} vehicles")

        # Forecast
        params = MaintForecastParams(
            horizon_months=horizon,
            min_months_history=min_hist,
            damped_trend_fallback=args.damped_trend,
            growth_cap_per_month=args.growth_cap,
            floor_pct_last_nonzero=args.floor_pct,
            align_start_to_global_last_actual=args.align_start,
            ramp_in_months=args.ramp_in_months,
        )
        forecaster = MaintenanceForecaster(params)
        log.info("Generating maintenance forecasts...")
        fc = forecaster.forecast(daily)
        if fc.empty:
            log.warning("No forecasts generated")
            return
        log.info(f"Generated {len(fc)} forecast records for {fc['vehicle_id'].nunique()} vehicles")

        # Sanity check totals
        if args.verbose or args.debug:
            totals = fc.groupby('date_key')[['p10_amount','p50_amount','p90_amount']].sum()
            log.info("Monthly fleet totals (first 6 months):")
            for dk, row in totals.head(6).iterrows():
                log.info(f"  {str(dk)[:4]}-{str(dk)[4:6]}: p10={row['p10_amount']:.2f}, p50={row['p50_amount']:.2f}, p90={row['p90_amount']:.2f}")

        # Convert and store
        if cfg.forecast_date_column == 'date_id' and 'date_key' in fc.columns:
            fc['date_id'] = fc['date_key'].astype(str).str[:6].astype(int)
            log.info("Converted date_key to date_id (YYYYMM)")
        log.info(f"Storing forecasts to {cfg.forecast_table}...")
        inserted = repo.upsert_maint_forecast(
            df=fc,
            table=cfg.forecast_table,
            date_column=cfg.forecast_date_column,
            cost_type_id=cost_type_id,
            horizon_months=horizon,
            model_version=cfg.model_version,
        )
        log.info(f"Pipeline completed successfully: {inserted} rows inserted")

        # Scenario uplifts (optional)
        if args.scenario_file:
            try:
                sc_service = ScenarioService()
                sc_cfg = sc_service.from_yaml(args.scenario_file)
                if args.scenario_name:
                    sc_cfg.name = args.scenario_name

                base_for_sc = fc.copy()
                if cfg.forecast_date_column == 'date_id' and 'date_id' not in base_for_sc.columns:
                    base_for_sc['date_id'] = base_for_sc['date_key'].astype(str).str[:6].astype(int)

                if args.scenario_purge:
                    deleted = costs_repo.purge_scenario(
                        scenario_name=sc_cfg.name,
                        model_version=cfg.model_version,
                        cost_type_id=cost_type_id,
                        forecast_date_column=cfg.forecast_date_column,
                    )
                    log.info(f"Purged {deleted} scenario rows for '{sc_cfg.name}'")

                # For maintenance, we use the same per-km uplift by default; falls back gracefully if kms missing
                deltas = sc_service.compute_fuel_uplift(
                    hist=daily,
                    base_forecasts=base_for_sc,
                    cost_type_id=cost_type_id,
                    cfg=sc_cfg,
                    forecast_date_column=cfg.forecast_date_column,
                    model_version=cfg.model_version,
                    horizon_months=horizon,
                    source_model='scenario_uplift',
                )
                if deltas.empty:
                    log.warning("Scenario produced no deltas (check months overlap and YAML)")
                else:
                    s_ins = costs_repo.upsert_scenario_deltas(
                        deltas,
                        scenario_name=sc_cfg.name,
                        model_version=cfg.model_version,
                        horizon_months=horizon,
                        cost_type_id=cost_type_id,
                        forecast_date_column=cfg.forecast_date_column,
                    )
                    tot = float(deltas.get('delta_p50', deltas.get('p50_amount')).sum()) if not deltas.empty else 0.0
                    log.info(f"Inserted {s_ins} scenario rows (name={sc_cfg.name}, total uplift p50={tot:.2f})")
            except Exception as se:
                log.error(f"Scenario processing failed: {se}")

    except Exception as e:
        log.error(f"Pipeline failed: {e}")
        if args.debug:
            import traceback
            log.error(traceback.format_exc())
        sys.exit(1)


if __name__ == "__main__":
    main()
