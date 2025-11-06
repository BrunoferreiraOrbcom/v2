from __future__ import annotations

import argparse
import datetime as dt
import logging
import os

import pandas as pd

from config import get_config
from db import get_engine
from repos.costs_repository import CostsRepository, FuelDataRequest
from forecasting.fuel_forecaster import FuelForecaster, ForecastParams
from utils.dates import to_month_id, from_date_key
from scenarios.service import ScenarioService


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Generate monthly fuel forecasts and write to SQL Server")
    p.add_argument("--tenant", type=str, default=None, help="Tenant name (e.g., ORBCOM, JAT, CLIENT_A)")
    p.add_argument("--start-date", type=str, default=None, help="History start date (YYYY-MM-DD); default auto")
    p.add_argument("--end-date", type=str, default=None, help="History end date (YYYY-MM-DD); default today")
    p.add_argument("--horizon-months", type=int, default=None, help="Forecast horizon in months (override config)")
    p.add_argument("--min-months-history", type=int, default=None, help="Minimum history months (override config)")
    p.add_argument("--verbose", action="store_true", help="Enable verbose logging (INFO)")
    p.add_argument("--debug", action="store_true", help="Enable debug logging (DEBUG)")
    # purge options
    p.add_argument("--purge", action="store_true", help="Purge existing forecasts before inserting new ones")
    p.add_argument("--purge-only", action="store_true", help="Only purge (no forecasting)")
    p.add_argument("--purge-from", type=int, default=None, help="Purge from date_id >= (YYYYMM)")
    p.add_argument("--purge-to", type=int, default=None, help="Purge to date_id <= (YYYYMM)")
    p.add_argument("--align-global-start", dest="align_start", action="store_true", help="Align forecast start to global last actual month")
    p.add_argument("--no-align-global-start", dest="align_start", action="store_false", help="Start forecasts from each vehicle's last month")
    p.set_defaults(align_start=True)
    # scenario options
    p.add_argument("--scenario-file", type=str, default=None, help="Path to YAML scenario config (uplift)")
    p.add_argument("--scenario-name", type=str, default=None, help="Override scenario name from YAML")
    p.add_argument("--scenario-purge", action="store_true", help="Purge existing scenario rows for this scenario before insert")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    cfg = get_config(args.tenant)

    # Logging setup
    logging.basicConfig(
        level=(logging.DEBUG if args.debug else logging.INFO if args.verbose else logging.WARNING),
        format="%(asctime)s %(levelname)s %(name)s - %(message)s",
    )
    logger = logging.getLogger("forecast_cli")

    horizon_months = args.horizon_months or cfg.horizon_months
    min_months_hist = args.min_months_history or cfg.min_months_history

    engine = get_engine(cfg)
    repo = CostsRepository(engine, schema=cfg.schema, forecast_table=cfg.forecast_table)

    logger.info(
        "Starting fuel forecast | schema=%s table=%s horizon=%s min_months_history=%s date_col=%s",
        cfg.schema,
        cfg.forecast_table,
        horizon_months,
        min_months_hist,
        cfg.forecast_date_column,
    )

    # resolve fuel cost_type_id
    fuel_cost_type_id = cfg.fuel_cost_type_id or repo.resolve_fuel_cost_type_id(cfg.fuel_cost_type_codes)
    if not fuel_cost_type_id:
        raise RuntimeError("Unable to resolve fuel cost_type_id; set FUEL_COST_TYPE_ID or FUEL_COST_TYPE_CODES")
    logger.info("Resolved cost_type_id=%s (fuel)", fuel_cost_type_id)

    # dates
    today = dt.date.today()
    end_date = dt.date.fromisoformat(args.end_date) if args.end_date else today
    # take 2 years of history by default
    default_start = end_date - dt.timedelta(days=365 * 2)
    start_date = dt.date.fromisoformat(args.start_date) if args.start_date else default_start
    logger.info("History window: %s -> %s", start_date.isoformat(), end_date.isoformat())

    req = FuelDataRequest(
        cost_type_id=fuel_cost_type_id,
        start_date=start_date.isoformat(),
        end_date=end_date.isoformat(),
        schema=cfg.schema,
    )
    hist = repo.load_daily_fuel(req)
    try:
        n_rows = len(hist)
        n_vehicles = hist["vehicle_id"].nunique() if not hist.empty else 0
        logger.info("Loaded history: rows=%s vehicles=%s", n_rows, n_vehicles)
    except Exception:
        logger.info("Loaded history (shape unknown)")

    params = ForecastParams(
        horizon_months=horizon_months, 
        min_months_history=min_months_hist,
        align_start_to_global_last_actual=args.align_start
    )
    forecaster = FuelForecaster(params)
    forecasts = forecaster.forecast(hist)
    logger.info("Forecast generated: rows=%s horizon=%s", len(forecasts), horizon_months)

    # Optional purge
    if args.purge or args.purge_only:
        deleted = repo.purge_forecasts(
            model_version=cfg.model_version,
            cost_type_id=fuel_cost_type_id,
            horizon_months=horizon_months,
            date_id_min=args.purge_from,
            date_id_max=args.purge_to,
            forecast_date_column=cfg.forecast_date_column,
        )
        logger.info("Purged %s rows from %s.%s", deleted, cfg.schema, cfg.forecast_table)
        if args.purge_only:
            return

    # If the target expects date_id in YYYYMM, convert our month-start key
    if cfg.forecast_date_column == "date_id":
        forecasts = forecasts.copy()
        forecasts["date_id"] = forecasts["date_key"].apply(lambda k: to_month_id(from_date_key(int(k))))

    # Optional deviation guardrail: compare first forecast p50 vs trailing 6-month actual mean (fleet-level)
    try:
        hist["dt"] = pd.to_datetime(hist["dt"]).dt.date
        hist_df = hist.groupby(pd.to_datetime(hist["dt"]).to_period("M").dt.to_timestamp().dt.date)["amount"].sum().reset_index(name="amount")
        last6 = hist_df.tail(6)["amount"].mean() if len(hist_df) >= 6 else hist_df["amount"].mean()
        # first forecast month total p50
        ff = forecasts.copy()
        if cfg.forecast_date_column == "date_id":
            ff_key = ff[["date_id", "p50_amount"]].groupby("date_id")["p50_amount"].sum().reset_index()
        else:
            ff_key = ff[["date_key", "p50_amount"]].groupby("date_key")["p50_amount"].sum().reset_index()
        if not ff_key.empty and last6 and last6 > 0:
            first_total = float(ff_key.iloc[0, 1])
            delta = (first_total - last6) / last6
            if abs(delta) > 0.15:
                logger.warning(
                    "First forecast month deviates %.1f%% from trailing 6-month mean (%.2f -> %.2f). Validate filters/aggregation.",
                    delta * 100.0,
                    last6,
                    first_total,
                )
    except Exception:
        pass

    # metadata: store horizon_months as integer; repository fills horizon column accordingly
    inserted = repo.upsert_fuel_forecast(
        forecasts=forecasts,
        model_version=cfg.model_version,
        horizon_months=horizon_months,
        cost_type_id=fuel_cost_type_id,
        forecast_date_column=cfg.forecast_date_column,
    )
    logger.info("Inserted %s monthly forecast rows into %s.%s", inserted, cfg.schema, cfg.forecast_table)

    # Optional scenario uplifts
    if args.scenario_file:
        try:
            sc_service = ScenarioService()
            sc_cfg = sc_service.from_yaml(args.scenario_file)
            if args.scenario_name:
                sc_cfg.name = args.scenario_name
            # Purge scenario if requested
            if args.scenario_purge:
                deleted = repo.purge_scenario(
                    scenario_name=sc_cfg.name,
                    model_version=cfg.model_version,
                    cost_type_id=fuel_cost_type_id,
                    forecast_date_column=cfg.forecast_date_column,
                )
                logger.info("Purged %s rows from scenario table for scenario=%s", deleted, sc_cfg.name)

            deltas = sc_service.compute_fuel_uplift(
                hist=hist,
                base_forecasts=forecasts,
                cost_type_id=fuel_cost_type_id,
                cfg=sc_cfg,
                forecast_date_column=cfg.forecast_date_column,
                model_version=cfg.model_version,
                horizon_months=horizon_months,
            )
            if deltas.empty:
                logger.warning("Scenario produced no deltas (check months overlap and YAML)")
            else:
                # Insert
                s_ins = repo.upsert_scenario_deltas(
                    deltas,
                    scenario_name=sc_cfg.name,
                    model_version=cfg.model_version,
                    horizon_months=horizon_months,
                    cost_type_id=fuel_cost_type_id,
                    forecast_date_column=cfg.forecast_date_column,
                )
                # Log quick totals
                tot = float(deltas["delta_p50"].sum()) if "delta_p50" in deltas.columns else 0.0
                logger.info("Inserted %s scenario rows (name=%s, total uplift p50=%.2f)", s_ins, sc_cfg.name, tot)
        except Exception as e:
            logger.exception("Scenario processing failed: %s", str(e))


if __name__ == "__main__":
    main()
