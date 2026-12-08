"""Measure seeded as-of fault detection on a deterministic synthetic run."""

import argparse
from copy import deepcopy
from datetime import date, timedelta
from hashlib import sha256
import json
from math import sqrt
from pathlib import Path
from tempfile import TemporaryDirectory

from vintageproof.audit import verify
from vintageproof.ledger import seal


APRIL = "2020-04-01"
JULY = "2020-07-01"
JANUARY = "2020-01-01"
SEPTEMBER = "2020-09-01"
TARGET = "GDP_ADV"
MONTHS = [f"2020-{number:02d}-01" for number in range(1, 10)]
LATE = "2020-12-01T13:00:00-05:00"
AFTER_EXTRACT = "2021-02-01"


def observation(series, period, vintage, value):
    return {
        "series_id": series,
        "period": period,
        "vintage": vintage,
        "granularity": "time" if "T" in vintage else "date",
        "source": "synthetic",
        "retrieved_at": "2021-03-01T00:00:00+00:00",
        "payload_hash": sha256(f"{series}/{period}/{vintage}/{value}".encode()).hexdigest(),
        "value": value,
    }


def make_fixture():
    """Construct the declared inputs and expected selections independently of the index."""
    config = {
        "forecasts": {APRIL: "2020-05-15T12:00:00-04:00", JULY: "2020-08-15T12:00:00-04:00"},
        "training_start": JANUARY,
        "target_series": TARGET,
        "revised_cutoff": "2021-01-01T12:00:00-05:00",
        "features": [{"series_id": "EMP", "transform": "pct_change"}, {"series_id": "RATE", "transform": "level"}],
        "models": {"ar": {}},
    }
    gdp_first = {JANUARY: "2020-05-15T13:00:00-04:00", APRIL: "2020-08-15", JULY: "2020-10-25"}
    rows = []
    for position, (period, vintage) in enumerate(gdp_first.items()):
        rows.extend((observation(TARGET, period, vintage, position), observation(TARGET, period, LATE, 10 + position)))

    monthly = {}
    for series, periods in (("EMP", ["2019-12-01", *MONTHS]), ("RATE", MONTHS)):
        for position, period in enumerate(periods):
            early = (date.fromisoformat(period) + timedelta(days=9)).isoformat()
            monthly[series, period] = early
            rows.extend((observation(series, period, early, position), observation(series, period, LATE, 10 + position)))
            rows.append(observation(series, period, AFTER_EXTRACT, 20 + position))
            if period < APRIL:
                rows.append(observation(series, period, "2020-05-15", 30 + position))
            if period < JULY:
                rows.append(observation(series, period, "2020-08-15", 40 + position))

    versions = {(row["series_id"], row["period"], row["vintage"]): row for row in rows}
    selections = []
    labels = []
    predictions = []
    for forecast, cutoff in config["forecasts"].items():
        label = versions[TARGET, forecast, gdp_first[forecast]]
        labels.append({"forecast": forecast, **{key: label[key] for key in ("series_id", "period", "vintage", "value")}})
        prior = [JANUARY] if forecast == APRIL else [JANUARY, APRIL]
        for path in ("realtime", "revised"):
            prediction = 0.5 if path == "realtime" else label["value"] - 0.25
            predictions.append({"forecast": forecast, "cutoff": cutoff, "model": "ar", "path": path, "prediction": prediction})
            design = [("target", TARGET, forecast, gdp_first[forecast])]
            for period in prior:
                vintage = gdp_first[JANUARY] if forecast == JULY and period == JANUARY else None
                design.extend((role, TARGET, period, vintage) for role in ("training_label", "feature"))
            for (series, period), early in monthly.items():
                if forecast == APRIL and period >= JULY:
                    continue
                vintage = None
                if period <= ("2020-05-01" if forecast == APRIL else "2020-08-01"):
                    vintage = early
                    if forecast == JULY and period < APRIL:
                        vintage = "2020-05-15"
                    if path == "revised":
                        vintage = LATE
                design.append(("feature", series, period, vintage))
            for role, series, period, vintage in design:
                selections.append({
                    "forecast": forecast, "cutoff": cutoff, "path": path, "role": role,
                    "series_id": series, "period": period, "vintage": vintage,
                    "payload_hash": versions[series, period, vintage]["payload_hash"] if vintage else None,
                })

    deltas = {"mae_difference_pp": -0.75, "rmse_difference_pp": 0.25 - sqrt(1.25), "mse_difference_pp2": -1.1875}
    scores = {
        "quarters": 2,
        "models": {"ar": {
            "realtime": {"mae_pp": 1, "rmse_pp": sqrt(1.25)},
            "revised": {"mae_pp": 0.25, "rmse_pp": 0.25},
            "paired": deltas,
            "intervals": {key: [value - 1, value + 1] for key, value in deltas.items()},
            "per_quarter": [
                {"forecast": APRIL, "first_release": 1, "realtime_prediction": 0.5, "revised_prediction": 0.75,
                 "realtime_error_pp": -0.5, "revised_error_pp": -0.25,
                 "absolute_loss_difference_pp": -0.25, "squared_loss_difference_pp2": -0.1875},
                {"forecast": JULY, "first_release": 2, "realtime_prediction": 0.5, "revised_prediction": 1.75,
                 "realtime_error_pp": -1.5, "revised_error_pp": -0.25,
                 "absolute_loss_difference_pp": -1.25, "squared_loss_difference_pp2": -2.1875},
            ],
        }},
    }
    return {
        "config": config, "observations": rows, "selections": selections,
        "labels": labels, "predictions": predictions,
        "scores": scores,
        "skipped": [{"series_id": "UNAVAILABLE", "reason": "Synthetic series has no observations"}],
    }


def write_bundle(directory, bundle):
    for name, data in bundle.items():
        (directory / f"{name}.json").write_text(json.dumps(data) + "\n", encoding="utf-8")
    seal(directory)


def _faults():
    periods = MONTHS[:3]
    for forecast in (APRIL, JULY):
        for period in periods:
            yield "future_feature", forecast, "realtime", "feature", "EMP", period, LATE
            same_day = "2020-05-15" if forecast == APRIL else "2020-08-15"
            yield "date_only_same_day", forecast, "realtime", "feature", "RATE", period, same_day
    for path in ("realtime", "revised"):
        yield "unavailable_training_label", APRIL, path, "training_label", TARGET, JANUARY, "2020-05-15T13:00:00-04:00"
        yield "unavailable_training_label", JULY, path, "training_label", TARGET, APRIL, "2020-08-15"
        yield "unavailable_training_label", JULY, path, "training_label", TARGET, JANUARY, LATE
    for period in periods:
        yield "invalid_revised_input", APRIL, "revised", "feature", "EMP", period, AFTER_EXTRACT
    yield "invalid_revised_input", JULY, "revised", "feature", "EMP", JANUARY, "2020-05-15"
    yield "invalid_revised_input", JULY, "revised", "feature", "EMP", SEPTEMBER, LATE
    yield "invalid_revised_input", APRIL, "revised", "feature", "RATE", "2020-06-01", LATE


def _mutate(fixture, fault):
    _, forecast, path, role, series, period, vintage = fault
    bundle = deepcopy(fixture)
    observation_row = next(
        row for row in bundle["observations"] if (row["series_id"], row["period"], row["vintage"]) == (series, period, vintage)
    )
    selection = next(
        row for row in bundle["selections"]
        if (row["forecast"], row["path"], row["role"], row["series_id"], row["period"]) == (forecast, path, role, series, period)
    )
    selection.update(vintage=vintage, payload_hash=observation_row["payload_hash"])
    return bundle


def run():
    fixture = make_fixture()
    shuffled = deepcopy(fixture)
    shuffled["observations"].reverse()
    shuffled["selections"].reverse()
    offset = deepcopy(fixture)
    for row in offset["predictions"] + offset["selections"]:
        row["cutoff"] = row["cutoff"].replace("T12:00:00-04:00", "T16:00:00+00:00")

    with TemporaryDirectory() as temp:
        directory = Path(temp)
        clean = []
        for name, case in (("base", fixture), ("reversed_input", shuffled), ("equivalent_offset", offset)):
            write_bundle(directory, case)
            clean.append({"case": name, "errors": verify(directory)})

        seeded = []
        for fault in _faults():
            category, forecast, path, role, series, period, vintage = fault
            # Recompute hashes so faults must fail the as-of checks.
            write_bundle(directory, _mutate(fixture, fault))
            errors = verify(directory)
            prefix = (
                f"forecast={forecast} path={path} role={role} series={series} "
                f"period={period} selected_vintage={vintage} permitted_cutoff="
            )
            detected = any(error.startswith(prefix) and "expected vintage" in error for error in errors)
            seeded.append({"category": category, "detected": detected, "errors": errors})
    return {
        "fault_count": len(seeded), "faults_detected": sum(case["detected"] for case in seeded),
        "clean_count": len(clean), "clean_false_positives": sum(bool(case["errors"]) for case in clean),
        "clean": clean, "seeded": seeded,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = run()
    report = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(report, encoding="utf-8")
    else:
        print(report, end="")
    return int(result["faults_detected"] != result["fault_count"] or result["clean_false_positives"] != 0)


if __name__ == "__main__":
    raise SystemExit(main())
