"""Build a paired vintage comparison and write a sealed run bundle."""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from importlib.metadata import version
import json
from pathlib import Path
import platform
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from .ledger import Index, seal
from .study_factor import FACTOR_SPEC, forecast_factor
from .study_scores import BOOTSTRAP, score


PATHS = ("realtime", "revised")
MODELS = {
    "ar": {"order": 1, "intercept": True},
    "bridge": {"intercept": True, "gdp_lags": 1, "monthly_average_window": 3},
    "dfm": FACTOR_SPEC,
}


def month_key(month: pd.Period) -> str:
    return month.start_time.date().isoformat()


def forecast_cutoff(quarter: pd.Period, month: int) -> str:
    start = quarter.start_time
    return datetime(
        start.year, start.month + month - 1, 15, 12, tzinfo=ZoneInfo("America/New_York")
    ).isoformat()


def _timestamp(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError(f"Expected an offset-aware timestamp, got {value!r}")
    return stamp


@dataclass(frozen=True)
class Design:
    training_start: pd.Period
    forecasts: dict[pd.Period, str]
    revised_cutoff: str
    target: str
    features: dict[str, str]
    candidates: list[str]
    skipped: list[dict]

    @classmethod
    def from_config(cls, config: dict) -> Design:
        training_start = pd.Period(config["training_start"], freq="Q-DEC")
        start = pd.Period(config["holdout_start"], freq="Q-DEC")
        end = pd.Period(config["holdout_end"], freq="Q-DEC")
        if end < start or start.ordinal - training_start.ordinal < 12:
            raise ValueError("Holdout must follow at least 12 complete training quarters")
        cutoff_month = config.get("cutoff_month", 3)
        if cutoff_month not in (1, 2, 3):
            raise ValueError("cutoff_month must be 1, 2 or 3")
        if config.get("cutoff_day", 15) != 15:
            raise ValueError("cutoff_day must be 15")
        forecasts = {
            quarter: forecast_cutoff(quarter, cutoff_month)
            for quarter in pd.period_range(start, end, freq="Q-DEC")
        }
        revised_cutoff = config["revised_cutoff"]
        if _timestamp(revised_cutoff) < _timestamp(forecasts[end]):
            raise ValueError("revised_cutoff precedes a forecast cutoff")
        feature_specs = config["features"]
        features = {spec["series_id"]: spec["transform"] for spec in feature_specs}
        target = config["target_series"]
        if not features or len(features) != len(feature_specs) or target in features:
            raise ValueError("Supply distinct monthly features and a separate first-release target")
        if set(features.values()) - {"level", "pct_change"}:
            raise ValueError("Monthly feature transforms must be level or pct_change")
        skipped = config.get("skipped", [])
        drop_ids = [item["series_id"] for item in skipped]
        candidates = config.get("candidates", [*features, *drop_ids])
        if any(not item.get("reason") for item in skipped):
            raise ValueError("Every skipped series needs a reason")
        if Counter(candidates) != Counter([*features, *drop_ids]) or len(set(candidates)) != len(candidates):
            raise ValueError("Each candidate must be retained or skipped exactly once")
        return cls(training_start, forecasts, revised_cutoff, target, features, candidates, skipped)


class Snapshot:
    def __init__(self, index: Index, design: Design, forecast: pd.Period):
        self.index = index
        self.design = design
        self.forecast = forecast
        self.cutoff = design.forecasts[forecast]
        self.selections: list[dict] = []

    def record(self, role, path, series_id, period, row) -> None:
        self.selections.append({
            "forecast": month_key(self.forecast),
            "cutoff": self.cutoff,
            "role": role,
            "path": path,
            "series_id": series_id,
            "period": period,
            "vintage": row["vintage"] if row is not None else None,
            "payload_hash": row["payload_hash"] if row is not None else None,
        })

    def labels(self) -> pd.Series:
        quarters = pd.period_range(self.design.training_start, self.forecast, freq="Q-DEC")
        y = pd.Series(np.nan, index=quarters, name=self.design.target)
        for quarter in quarters[:-1]:
            period = month_key(quarter)
            row = self.index.select(self.design.target, period, self.cutoff)
            for path in PATHS:
                self.record("training_label", path, self.design.target, period, row)
                self.record("feature", path, self.design.target, period, row)
            if row is not None:
                y.loc[quarter] = row["value"]
        return y

    def monthly(self) -> dict[str, pd.DataFrame]:
        months = pd.period_range(
            self.design.training_start.asfreq("M", "start"),
            self.forecast.asfreq("M", "end"),
            freq="M",
        )
        frames = {path: pd.DataFrame(index=months) for path in PATHS}
        for series_id, transform in self.design.features.items():
            periods = months
            if transform == "pct_change":
                periods = months.insert(0, months[0] - 1)
            values = {path: pd.Series(np.nan, index=periods) for path in PATHS}
            for month in periods:
                period = month_key(month)
                realtime = self.index.select(series_id, period, self.cutoff)
                revised = None
                if realtime is not None:
                    revised = self.index.select(series_id, period, self.design.revised_cutoff)
                    if revised is None:
                        raise ValueError(f"Revised panel is missing {series_id} {period}")
                for path, row in zip(PATHS, (realtime, revised), strict=True):
                    self.record("feature", path, series_id, period, row)
                    if row is not None:
                        values[path].loc[month] = row["value"]
            for path in PATHS:
                series = values[path]
                if transform == "pct_change":
                    previous = series.shift(1)
                    if (previous.eq(0) & series.notna()).any():
                        raise ValueError(f"{series_id} has a zero base for pct_change in {path}")
                    series = 100 * (series / previous - 1)
                frames[path][series_id] = series.reindex(months)
        if not frames["realtime"].notna().equals(frames["revised"].notna()):
            raise ValueError("Transformed data paths have different availability masks")
        return frames

    def target(self) -> dict:
        period = month_key(self.forecast)
        row = self.index.first(self.design.target, period)
        if row is None:
            raise ValueError(f"No first-release GDP growth for {period}")
        if self.index.select(self.design.target, period, self.cutoff) is not None:
            raise ValueError(f"First-release target for {period} was available at the forecast cutoff")
        for path in PATHS:
            self.record("target", path, self.design.target, period, row)
        return {
            "forecast": period,
            "series_id": self.design.target,
            "period": period,
            "vintage": row["vintage"],
            "value": row["value"],
        }


def _fit_regression(labels: pd.Series, inputs: pd.DataFrame, model: str) -> tuple[np.ndarray, dict]:
    """Fit the complete historical OLS design for reuse across evaluation inputs."""
    history = pd.concat([labels.rename("outcome"), inputs], axis=1).iloc[:-1].dropna()
    current = inputs.iloc[-1].to_numpy(dtype=float)
    if np.isnan(current).any() or len(history) <= len(current) + 1:
        raise ValueError(f"Insufficient complete observations for {model} at {labels.index[-1]}")
    design = np.column_stack([np.ones(len(history)), history.iloc[:, 1:]])
    coefficients, _, rank, _ = np.linalg.lstsq(design, history["outcome"], rcond=None)
    if rank < design.shape[1]:
        raise ValueError(f"Rank-deficient {model} design at {labels.index[-1]}")
    return coefficients, {"training_rows": len(history)}


def _regress(labels: pd.Series, inputs: pd.DataFrame, model: str) -> tuple[float, dict]:
    coefficients, diagnostics = _fit_regression(labels, inputs, model)
    current = inputs.iloc[-1].to_numpy(dtype=float)
    return float(coefficients @ np.r_[1, current]), diagnostics


def bridge_inputs(labels: pd.Series, monthly: pd.DataFrame) -> pd.DataFrame:
    """Match the position and availability of each monthly input in the forecast."""
    inputs = labels.shift().rename("lagged_gdp").to_frame()
    forecast_end = labels.index[-1].asfreq("M", "end")
    for series_id, values in monthly.items():
        last_available = values.last_valid_index()
        if last_available is None or forecast_end.ordinal - last_available.ordinal > 5:
            raise ValueError(f"No recent bridge input for {series_id} at {labels.index[-1]}")
        trailing = pd.period_range(last_available - MODELS["bridge"]["monthly_average_window"] + 1,
                                   last_available, freq="M")
        offsets = [
            month.ordinal - forecast_end.ordinal
            for month in trailing
            if month in values.index and pd.notna(values.loc[month])
        ]
        inputs[series_id] = [
            values.reindex([quarter.asfreq("M", "end") + offset for offset in offsets]).mean(
                skipna=False
            )
            for quarter in labels.index
        ]
    return inputs


def _prediction_rows(snapshot: Snapshot, labels: pd.Series, frames: dict) -> list[dict]:
    ar = _regress(labels, labels.shift().rename("lagged_gdp").to_frame(), "ar")
    predictions = []
    for path, monthly in frames.items():
        estimates = {
            "ar": ar,
            "bridge": _regress(labels, bridge_inputs(labels, monthly), "bridge"),
            "dfm": forecast_factor(labels, monthly),
        }
        for model, (prediction, diagnostics) in estimates.items():
            if not np.isfinite(prediction):
                raise ValueError(f"Nonfinite {path} {model} forecast for {snapshot.forecast}")
            predictions.append({
                "forecast": month_key(snapshot.forecast),
                "cutoff": snapshot.cutoff,
                "model": model,
                "path": path,
                "prediction": prediction,
                "fit": diagnostics,
            })
    return predictions


def _write_json(path: Path, data) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as output:
        json.dump(data, output, indent=2, sort_keys=True, allow_nan=False)
        output.write("\n")


def run(observations: list[dict], config: dict, output: Path) -> dict:
    output = Path(output)
    if output.exists():
        raise ValueError(f"Output path already exists: {output}")
    design = Design.from_config(config)
    # The response variable is a separate first-release-only series.
    periods = [row["period"] for row in observations if row["series_id"] == design.target]
    if len(set(periods)) != len(periods):
        raise ValueError("The target panel must contain one first-release observation per quarter")
    index = Index(observations)
    labels, predictions, selections, missingness = [], [], [], []
    for forecast in design.forecasts:
        snapshot = Snapshot(index, design, forecast)
        training = snapshot.labels()
        frames = snapshot.monthly()
        labels.append(snapshot.target())
        predictions.extend(_prediction_rows(snapshot, training, frames))
        selections.extend(snapshot.selections)
        monthly = frames["realtime"]
        missing = monthly.isna()
        current = missing[missing.index.asfreq("Q-DEC") == forecast]
        missingness.append({
            "forecast": month_key(forecast),
            "window_months": len(monthly),
            "missing_months": {key: int(value) for key, value in missing.sum().items()},
            "current_quarter_missing_months": {
                key: int(value) for key, value in current.sum().items()
            },
            "historical_quarters_without_label": int(training.iloc[:-1].isna().sum()),
        })
    scores = score(predictions, labels, MODELS, BOOTSTRAP)
    files = {
        "observations": observations,
        "selections": selections,
        "config": {
            **config,
            "training_start": month_key(design.training_start),
            "cutoff_day": 15,
            "cutoff_hour": 12,
            "cutoff_timezone": "America/New_York",
            "candidates": design.candidates,
            "forecasts": {month_key(q): cutoff for q, cutoff in design.forecasts.items()},
            "models": MODELS,
            "bootstrap": BOOTSTRAP,
            "missingness": missingness,
            "environment": {
                "python": platform.python_version(),
                **{name: version(name) for name in ("numpy", "pandas", "tzdata")},
            },
        },
        "predictions": predictions,
        "scores": scores,
        "labels": labels,
        "skipped": design.skipped,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix=".vintageproof-") as temp:
        staged = Path(temp) / "bundle"
        staged.mkdir()
        for name, content in files.items():
            _write_json(staged / f"{name}.json", content)
        seal(staged)
        staged.rename(output)
    return scores


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    demo = subcommands.add_parser("demo", help="run a locally retained synthetic fixture, if installed")
    demo.add_argument("--output", type=Path, default=Path("demo-bundle"))
    study = subcommands.add_parser("run", help="fit a supplied observations JSON and study config")
    study.add_argument("--panel", type=Path, required=True)
    study.add_argument("--config", type=Path, required=True)
    study.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "demo":
        try:
            from .study_fixture import demo_panel
        except ModuleNotFoundError as error:
            if error.name != f"{__package__}.study_fixture":
                raise
            parser.exit(1, "The synthetic fixture is local-only. Use 'run --panel PANEL --config CONFIG --output NEW_OUTPUT' with your source data.\n")

        observations, config = demo_panel()
    else:
        observations = json.loads(args.panel.read_text(encoding="utf-8"))
        config = json.loads(args.config.read_text(encoding="utf-8"))
    try:
        scores = run(observations, config, args.output)
    except (ValueError, KeyError, OSError) as error:
        parser.exit(1, f"Study failed: {error}\n")
    print(f"Sealed {scores['quarters']} paired quarters in {args.output}")
    for model, results in scores["models"].items():
        print(f"{model}: revised minus real-time MAE {results['paired']['mae_difference_pp']:+.4f} pp")


if __name__ == "__main__":
    main()
