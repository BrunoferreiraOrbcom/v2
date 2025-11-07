#!/usr/bin/env python3
import argparse
import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import config
import db
from repos.others_repository import OthersRepository, OthersDataRequest
from forecasting.others_forecaster import OthersForecaster, OthersForecastParams


def setup_logging(verbose: bool = False, debug: bool = False) -> None:
    level = logging.DEBUG if debug else (logging.INFO if verbose else logging.WARNING)
    logging.basicConfig(level=level, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', datefmt='%Y-%m-%d %H:%M:%S')


def parse_date(s: str) -> datetime:
    return datetime.strptime(s, '%Y-%m-%d')


def main():
    parser = argparse.ArgumentParser(description="Generate OTHERS forecasts (flat baseline, no temporal pattern)")
    parser.add_argument('--tenant', type=str, default=None, help='Tenant name (e.g., ORBCOM, JAT, CLIENT_A)')
    parser.add_argument('--start-date', type=parse_date)
    parser.add_argument('--end-date', type=parse_date)
    parser.add_argument('--horizon-months', type=int)
    parser.add_argument('--purge', action='store_true')
    parser.add_argument('--purge-only', action='store_true')
    parser.add_argument('--purge-from', type=int)
    parser.add_argument('--purge-to', type=int)
    parser.add_argument('--verbose', action='store_true')
    parser.add_argument('--debug', action='store_true')
    parser.add_argument('--growth-cap', type=float, default=0.4)
    parser.add_argument('--floor-pct', type=float, default=0.03)
    parser.add_argument('--align-global-start', dest='align_start', action='store_true')
    parser.add_argument('--no-align-global-start', dest='align_start', action='store_false')
    parser.set_defaults(align_start=True)
    parser.add_argument('--ramp-in-months', type=int, default=2)
    parser.add_argument('--cost-type-code', type=str, default='OTHERS')
    parser.add_argument('--mode', type=str, choices=['flat','annual','historical'], default='flat', help='Emission mode: flat monthly baseline, annual spike, or only historical months')

    args = parser.parse_args()
    setup_logging(args.verbose, args.debug)
    log = logging.getLogger(__name__)

    cfg = config.get_config(args.tenant)
    engine = db.get_engine(cfg)
    repo = OthersRepository(engine, schema=cfg.schema)
    cost_type_id = repo.resolve_cost_type_id([args.cost_type_code])

    if args.purge or args.purge_only:
        deleted = repo.purge_forecasts(
            table=cfg.forecast_table,
            date_column=cfg.forecast_date_column,
            cost_type_id=cost_type_id,
            model_version=cfg.model_version,
            horizon_months=args.horizon_months or cfg.horizon_months,
            purge_from=args.purge_from,
            purge_to=args.purge_to,
        )
        log.info(f"Purge completed: {deleted} rows deleted")
        if args.purge_only:
            return

    end_date = args.end_date or datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    start_date = args.start_date or (end_date - timedelta(days=365*3))
    req = OthersDataRequest(cost_type_code=args.cost_type_code, start_date=start_date, end_date=end_date)
    daily = repo.load_daily(req)
    if daily.empty:
        log.warning("No data to forecast")
        return

    # Flat baseline: ignore growth/floor/ramp flags; keep horizon and alignment only
    if args.verbose:
        log.info("OTHERS %s model: ignoring --growth-cap/--floor-pct/--ramp-in-months flags", args.mode)
    params = OthersForecastParams(
        horizon_months=args.horizon_months or cfg.horizon_months,
        align_start_to_global_last_actual=args.align_start,
        mode=args.mode,
    )
    forecaster = OthersForecaster(params)
    fc = forecaster.forecast(daily)
    if fc.empty:
        log.warning("No forecasts generated")
        return
    if cfg.forecast_date_column == 'date_id' and 'date_key' in fc.columns:
        fc['date_id'] = fc['date_key'].astype(str).str[:6].astype(int)
    inserted = repo.upsert_forecast(
        df=fc,
        table=cfg.forecast_table,
        date_column=cfg.forecast_date_column,
        cost_type_id=cost_type_id,
        horizon_months=params.horizon_months,
        model_version=cfg.model_version,
    )
    log.info(f"Pipeline completed successfully: {inserted} rows inserted")


if __name__ == '__main__':
    main()
