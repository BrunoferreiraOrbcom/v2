#!/usr/bin/env python3
import argparse
import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import config
import db
from repos.taxes_repository import TaxesRepository, TaxesDataRequest
from forecasting.taxes_forecaster import TaxesForecaster, TaxesForecastParams
from repos.costs_repository import CostsRepository
from scenarios.service import ScenarioService


def setup_logging(verbose: bool = False, debug: bool = False) -> None:
    level = logging.DEBUG if debug else (logging.INFO if verbose else logging.WARNING)
    logging.basicConfig(level=level, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', datefmt='%Y-%m-%d %H:%M:%S')


def parse_date(s: str) -> datetime:
    return datetime.strptime(s, '%Y-%m-%d')


def main():
    parser = argparse.ArgumentParser(description="Generate TAXES forecasts (discrete annual spikes)")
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
    parser.add_argument('--cost-type-code', type=str, default='TAXES')
    # Scenario options
    parser.add_argument('--scenario-file', type=str, default=None, help='Path to YAML scenario config (uplift)')
    parser.add_argument('--scenario-name', type=str, default=None, help='Override scenario name from YAML')
    parser.add_argument('--scenario-purge', action='store_true', help='Purge existing scenario rows before inserting')

    args = parser.parse_args()
    setup_logging(args.verbose, args.debug)
    log = logging.getLogger(__name__)

    cfg = config.get_config(args.tenant)
    engine = db.get_engine(cfg)
    repo = TaxesRepository(engine, schema=cfg.schema)
    costs_repo = CostsRepository(engine, schema=cfg.schema)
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
    req = TaxesDataRequest(cost_type_code=args.cost_type_code, start_date=start_date, end_date=end_date)
    daily = repo.load_daily(req)
    if daily.empty:
        log.warning("No data to forecast")
        return

    # Discrete annual model: ignore growth/floor/ramp flags; keep horizon and alignment only
    if args.verbose:
        log.info("TAXES discrete model: ignoring --growth-cap/--floor-pct/--ramp-in-months flags; see documentation/TAXES.md for details")
    params = TaxesForecastParams(
        horizon_months=args.horizon_months or cfg.horizon_months,
        align_start_to_global_last_actual=args.align_start,
    )
    forecaster = TaxesForecaster(params)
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

            # Use per-km uplift by default (falls back if kms missing)
            deltas = sc_service.compute_fuel_uplift(
                hist=daily,
                base_forecasts=base_for_sc,
                cost_type_id=cost_type_id,
                cfg=sc_cfg,
                forecast_date_column=cfg.forecast_date_column,
                model_version=cfg.model_version,
                horizon_months=params.horizon_months,
                source_model='scenario_uplift',
            )
            if deltas.empty:
                log.warning("Scenario produced no deltas (check months overlap and YAML)")
            else:
                s_ins = costs_repo.upsert_scenario_deltas(
                    deltas,
                    scenario_name=sc_cfg.name,
                    model_version=cfg.model_version,
                    horizon_months=params.horizon_months,
                    cost_type_id=cost_type_id,
                    forecast_date_column=cfg.forecast_date_column,
                )
                tot = float(deltas.get('delta_p50', deltas.get('p50_amount')).sum()) if not deltas.empty else 0.0
                log.info(f"Inserted {s_ins} scenario rows (name={sc_cfg.name}, total uplift p50={tot:.2f})")
        except Exception as se:
            log.error(f"Scenario processing failed: {se}")


if __name__ == '__main__':
    main()
