from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
import datetime as dt

import pandas as pd
import yaml

from utils.dates import to_month_id


@dataclass
class VehicleSpec:
    monthly_kms: float
    group: Dict[str, Any] = field(default_factory=dict)


@dataclass
class UpliftSpec:
    # Number of new vehicles to add (fleet-level)
    new_vehicles: int = 0
    # Average monthly kms per new vehicle
    monthly_kms_per_vehicle: float = 0.0
    # Optional grouping keys to use when computing cost per km medians
    group_keys: List[str] = field(default_factory=list)
    # Optional per-vehicle specs (overrides fleet-level settings)
    vehicles: List[VehicleSpec] = field(default_factory=list)


@dataclass
class ScenarioConfig:
    name: str
    start_month: int  # YYYYMM
    months: Optional[int] = None
    end_month: Optional[int] = None  # alternative to months
    uplift: UpliftSpec = field(default_factory=UpliftSpec)


class ScenarioService:
    """
    Computes scenario deltas (uplifts) for fuel forecasts based on YAML configuration.

    Contract:
    - Inputs:
        hist: DataFrame with daily history including columns [dt, vehicle_id, amount, avg_monthly_kms?, vehicle_type?, fuel?]
        base_forecasts: DataFrame with monthly p50 per vehicle including [date_key or date_id, vehicle_id, p50_amount]
        cost_type_id: int for target cost type
        cfg: ScenarioConfig
        forecast_date_column: 'date_id' or 'date_key' (default 'date_id')
        horizon_months: int (for metadata)
    - Outputs:
        DataFrame with columns [date_id, vehicle_id (nullable), cost_type_id, scenario_name, delta_p10, delta_p50, delta_p90,
                                horizon_months, model_version, source_model]
    """

    def __init__(self) -> None:
        pass

    @staticmethod
    def _parse_month_to_id(s: str | int) -> int:
        if isinstance(s, int):
            return s
        s = str(s)
        # Accept formats YYYY-MM or YYYYMM
        try:
            if "-" in s:
                y, m = s.split("-")[:2]
                return int(y) * 100 + int(m)
            return int(s)
        except Exception:
            raise ValueError(f"Invalid month format: {s}")

    @classmethod
    def from_yaml(cls, path: str) -> ScenarioConfig:
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        # Flexible schema: allow top-level keys or nested under 'scenario'
        scenario = data.get("scenario", data)
        name = scenario.get("name", "scenario")
        start_month = cls._parse_month_to_id(scenario.get("start_month"))
        months = scenario.get("months")
        end_month = scenario.get("end_month")

        up = scenario.get("uplift", {})
        new_vehicles = int(up.get("new_vehicles", 0))
        monthly_kms_per_vehicle = float(up.get("monthly_kms_per_vehicle", 0.0))
        group_keys = list(up.get("group_keys", []) or [])
        vehicles_spec: List[VehicleSpec] = []
        for v in up.get("vehicles", []) or []:
            vehicles_spec.append(
                VehicleSpec(
                    monthly_kms=float(v.get("monthly_kms", v.get("monthly_kms_per_vehicle", monthly_kms_per_vehicle) or 0.0)),
                    group={k: v.get(k) for k in v.keys() if k not in {"monthly_kms", "monthly_kms_per_vehicle"}},
                )
            )

        uplift = UpliftSpec(
            new_vehicles=new_vehicles,
            monthly_kms_per_vehicle=monthly_kms_per_vehicle,
            group_keys=group_keys,
            vehicles=vehicles_spec,
        )

        return ScenarioConfig(name=name, start_month=start_month, months=months, end_month=end_month, uplift=uplift)

    @staticmethod
    def _compute_monthly_hist(hist: pd.DataFrame) -> pd.DataFrame:
        df = hist.copy()
        df["dt"] = pd.to_datetime(df["dt"]).dt.tz_localize(None)
        df["month"] = df["dt"].dt.to_period("M").dt.to_timestamp().dt.date
        # Aggregate per vehicle per month
        agg_cols = {"amount": "sum"}
        if "avg_monthly_kms" in df.columns:
            # Use mean monthly_kms within the month
            agg_cols["avg_monthly_kms"] = "mean"
        group_cols = ["vehicle_id", "month"]
        # Optionally include grouping attributes by taking first
        for c in ["vehicle_type", "fuel", "brand", "model", "cost_center"]:
            if c in df.columns:
                agg_cols[c] = "first"
        m = df.groupby(group_cols, as_index=False).agg(agg_cols)
        return m

    @staticmethod
    def _recent_cost_per_km(monthly_hist: pd.DataFrame, group_keys: List[str]) -> Tuple[float, Dict[Tuple, float]]:
        """Return fleet median cost_per_km and optional group medians keyed by group tuple."""
        df = monthly_hist.copy()
        # Compute cost per km per vehicle-month
        if "avg_monthly_kms" not in df.columns or df["avg_monthly_kms"].fillna(0).sum() == 0:
            # Fallback: derive per-km from fleet totals vs proxy kms using vehicle count
            fleet_total = float(df["amount"].sum()) if not df.empty else 0.0
            vehicle_months = max(1, df[["vehicle_id", "month"]].drop_duplicates().shape[0])
            # Assume 2000 km/vehicle-month if no better data
            km_assumed = 2000.0 * vehicle_months
            fleet_median = fleet_total / km_assumed if km_assumed > 0 else 0.0
            return fleet_median, {}

        df = df[df["avg_monthly_kms"].notna() & (df["avg_monthly_kms"] > 0)].copy()
        df["cost_per_km"] = df["amount"] / df["avg_monthly_kms"]
        # Take last 6 months window if available
        if not df.empty:
            last_month = pd.to_datetime(df["month"]).max().to_period("M")
            cutoff = (last_month - 5).to_timestamp().date()
            df = df[pd.to_datetime(df["month"]).dt.date >= cutoff]
        fleet_median = float(df["cost_per_km"].median()) if not df.empty else 0.0

        group_medians: Dict[Tuple, float] = {}
        if group_keys:
            # Only compute for records that have all group keys present
            present_keys = [k for k in group_keys if k in df.columns]
            if present_keys:
                g = df.groupby(present_keys)["cost_per_km"].median().reset_index()
                for _, row in g.iterrows():
                    key = tuple(row[k] for k in present_keys)
                    group_medians[key] = float(row["cost_per_km"])
        return fleet_median, group_medians

    @staticmethod
    def _iter_month_ids(start_month_id: int, months: int | None, end_month_id: int | None) -> List[int]:
        if months is None and end_month_id is None:
            raise ValueError("Provide months or end_month in scenario")
        # Build list of YYYYMM ints
        y = start_month_id // 100
        m = start_month_id % 100
        out: List[int] = []
        if months is not None:
            count = months
            for i in range(count):
                yy = y + (m - 1 + i) // 12
                mm = (m - 1 + i) % 12 + 1
                out.append(yy * 100 + mm)
            return out
        # else until end inclusive
        end = end_month_id or start_month_id
        ey, em = end // 100, end % 100
        cur = dt.date(y, m, 1)
        endd = dt.date(ey, em, 1)
        while cur <= endd:
            out.append(to_month_id(cur))
            # next month
            if cur.month == 12:
                cur = dt.date(cur.year + 1, 1, 1)
            else:
                cur = dt.date(cur.year, cur.month + 1, 1)
        return out

    def compute_fuel_uplift(
        self,
        hist: pd.DataFrame,
        base_forecasts: pd.DataFrame,
        cost_type_id: int,
        cfg: ScenarioConfig,
        forecast_date_column: str = "date_id",
        model_version: str | None = None,
        horizon_months: int | None = None,
        source_model: str = "scenario_uplift",
    ) -> pd.DataFrame:
        """
        Compute monthly deltas (p10/p50/p90) for the scenario. Returns a DataFrame ready for insertion.
        """
        # Align future months present in base_forecasts and within scenario window
        if forecast_date_column not in base_forecasts.columns:
            # Convert if necessary from date_key to date_id
            if "date_key" in base_forecasts.columns:
                # date_key is YYYYMMDD; convert to YYYYMM
                base = base_forecasts.copy()
                base["date_id"] = base["date_key"].astype(int) // 100
            else:
                raise ValueError("base_forecasts must include date_id or date_key column")
        else:
            base = base_forecasts.copy()

        # Build month list for the scenario window and intersect with actual base months
        months_ids = self._iter_month_ids(cfg.start_month, cfg.months, cfg.end_month)
        month_id_set = set(months_ids)
        base_months = base["date_id"].astype(int)
        if base_months.empty:
            return pd.DataFrame(columns=[
                "date_id", "vehicle_id", "cost_type_id", "scenario_name",
                "delta_p10", "delta_p50", "delta_p90", "horizon_months", "model_version", "source_model"
            ])
        # Only create scenario rows for months where base has records (respects sparse series like maintenance)
        future_ids = sorted([int(m) for m in base_months.unique() if int(m) in month_id_set])

        if not future_ids:
            # Nothing to do
            return pd.DataFrame(columns=[
                "date_id", "vehicle_id", "cost_type_id", "scenario_name",
                "delta_p10", "delta_p50", "delta_p90", "horizon_months", "model_version", "source_model"
            ])

        # Compute per-km cost medians
        monthly_hist = self._compute_monthly_hist(hist)
        fleet_median, group_medians = self._recent_cost_per_km(monthly_hist, cfg.uplift.group_keys)
        if fleet_median <= 0:
            # fallback minimal default to avoid zero
            fleet_median = 0.001

        # Prepare rows
        rows: List[Dict[str, Any]] = []

        def add_rows_for_kms(total_kms: float, group: Optional[Dict[str, Any]] = None) -> None:
            if total_kms <= 0:
                return
            # Choose cost per km: group-specific if all keys present and match, else fleet median
            cpk = fleet_median
            if group and cfg.uplift.group_keys:
                key_vals = []
                for k in cfg.uplift.group_keys:
                    if k in group:
                        key_vals.append(group[k])
                    else:
                        key_vals = []
                        break
                if key_vals:
                    cpk = group_medians.get(tuple(key_vals), fleet_median)
            # Convert to costs and add per month equally (uplift assumed constant per month)
            for mid in future_ids:
                extra = float(total_kms) * float(cpk)
                rows.append({
                    "date_id": int(mid),
                    "vehicle_id": None,  # fleet-level scenario
                    "cost_type_id": int(cost_type_id),
                    "scenario_name": cfg.name,
                    "delta_p10": extra * 0.85,
                    "delta_p50": extra,
                    "delta_p90": extra * 1.15,
                    "horizon_months": int(horizon_months or len(future_ids)),
                    "model_version": model_version or "v1",
                    "source_model": source_model,
                })

        # Fleet-level uplift
        if cfg.uplift.new_vehicles > 0 and cfg.uplift.monthly_kms_per_vehicle > 0:
            add_rows_for_kms(cfg.uplift.new_vehicles * cfg.uplift.monthly_kms_per_vehicle)

        # Per-vehicle overrides
        for vs in (cfg.uplift.vehicles or []):
            add_rows_for_kms(vs.monthly_kms, vs.group or None)

        if not rows:
            return pd.DataFrame(columns=[
                "date_id", "vehicle_id", "cost_type_id", "scenario_name",
                "delta_p10", "delta_p50", "delta_p90", "horizon_months", "model_version", "source_model"
            ])
        # Aggregate per month per scenario to avoid PK collisions in legacy table
        df = pd.DataFrame(rows)
        # Ensure expected columns exist
        for c in ["delta_p10", "delta_p50", "delta_p90"]:
            if c not in df.columns:
                df[c] = 0.0
        # Group and sum deltas; keep first metadata
        grouped = (
            df.groupby(["date_id", "cost_type_id", "scenario_name"], as_index=False)
              .agg({
                  "delta_p10": "sum",
                  "delta_p50": "sum",
                  "delta_p90": "sum",
                  "horizon_months": "first",
                  "model_version": "first",
                  "source_model": "first",
              })
        )
        # vehicle_id stays NULL for fleet-level scenarios
        grouped["vehicle_id"] = None
        # Reorder columns for downstream
        ordered_cols = [
            "date_id", "vehicle_id", "cost_type_id", "scenario_name",
            "delta_p10", "delta_p50", "delta_p90", "horizon_months", "model_version", "source_model"
        ]
        for c in ordered_cols:
            if c not in grouped.columns:
                # cost_type_id may be missing from grouping if not carried; add from original
                if c == "cost_type_id":
                    grouped["cost_type_id"] = int(cost_type_id)
                else:
                    grouped[c] = None
        return grouped[ordered_cols]
