"""Verify input fingerprints and the complete point-in-time selection plan."""

import argparse
from collections import Counter
from datetime import date
from hashlib import sha256
import json
from math import fsum, isclose, isfinite, sqrt
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

from .ledger import BUNDLE_FILES, MANIFEST, SCHEMA_VERSION, Index, availability, instant, observation_period


PATHS = ("realtime", "revised")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError(f"nonfinite JSON number {value!r}")


def _decode(raw):
    return json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_reject_constant)


def _load(directory):
    manifest = _decode((directory / MANIFEST).read_bytes())
    if type(manifest.get("schema_version")) is not int or manifest["schema_version"] != SCHEMA_VERSION:
        raise ValueError("unsupported manifest schema_version")
    if set(manifest.get("files", {})) != set(BUNDLE_FILES):
        raise ValueError("manifest must fingerprint all required bundle files")

    bundle = {}
    errors = []
    for filename in BUNDLE_FILES:
        try:
            raw = (directory / filename).read_bytes()
            if sha256(raw).hexdigest() != manifest["files"][filename]:
                raise ValueError("SHA-256 does not match manifest")
            bundle[Path(filename).stem] = _decode(raw)
        except (OSError, ValueError) as exc:
            errors.append(f"{filename}: {exc}")
    return bundle, errors


def _quarter(value):
    result = observation_period(value)
    if result.month not in (1, 4, 7, 10):
        raise ValueError(f"expected quarter start, got {value!r}")
    return result


def _month_offset(month, offset):
    year, zero_month = divmod(month.year * 12 + month.month - 1 + offset, 12)
    return date(year, zero_month + 1, 1)


def _months(start, stop, step=1):
    while start < stop:
        yield start.isoformat()
        start = _month_offset(start, step)


def _plan(config):
    forecasts = config["forecasts"]
    if not isinstance(forecasts, dict) or not forecasts:
        raise ValueError("forecasts must map at least one quarter to an offset-aware cutoff")
    models = config["models"]
    if not isinstance(models, dict) or not models or any(not key for key in models):
        raise ValueError("models must map at least one model ID to its configuration")
    target = config["target_series"]
    if not isinstance(target, str) or not target.strip():
        raise ValueError("target_series must be a nonempty series ID")
    training_start = _quarter(config["training_start"])
    revised_cutoff = instant(config["revised_cutoff"])
    features = {}
    if not isinstance(config["features"], list):
        raise ValueError("features must be an array")
    for feature in config["features"]:
        series = feature["series_id"]
        if not isinstance(series, str) or not series.strip() or series == target or series in features:
            raise ValueError(f"invalid or duplicate feature {series!r}")
        transform = feature["transform"]
        if transform not in ("level", "pct_change"):
            raise ValueError(f"unsupported transform for {series!r}: {transform!r}")
        features[series] = transform

    expected = set()
    for forecast, cutoff in forecasts.items():
        quarter = _quarter(forecast)
        if training_start >= quarter:
            raise ValueError(f"training_start must precede forecast {forecast}")
        end = _month_offset(quarter, 3)
        cutoff_time = instant(cutoff)
        cutoff_day = cutoff_time.astimezone(ZoneInfo("America/New_York")).date()
        if not quarter <= cutoff_day < end:
            raise ValueError(f"forecast cutoff {cutoff!r} is outside quarter {forecast}")
        if revised_cutoff < cutoff_time:
            raise ValueError(f"revised_cutoff precedes forecast {forecast}")

        design = [("target", target, forecast)]
        for quarter_label in _months(training_start, quarter, 3):
            design.extend((role, target, quarter_label) for role in ("training_label", "feature"))
        for series, transform in features.items():
            first = _month_offset(training_start, -1) if transform == "pct_change" else training_start
            design.extend(("feature", series, month) for month in _months(first, end))
        expected.update((forecast, path, *item) for path in PATHS for item in design)
    return expected


def _identity(forecast, path, role, series, period, vintage, cutoff):
    return (
        f"forecast={forecast} path={path} role={role} series={series} "
        f"period={period} selected_vintage={vintage} permitted_cutoff={cutoff}"
    )


def _selection_errors(index, selections, config, expected):
    seen = set()
    if not isinstance(selections, list):
        yield "selections.json must be an array"
        return
    for number, item in enumerate(selections, start=1):
        try:
            forecast, path, role, series, period = (
                item[key] for key in ("forecast", "path", "role", "series_id", "period")
            )
            vintage = item["vintage"]
            cutoff = config["forecasts"].get(forecast)
            revised_feature = path == "revised" and role == "feature" and series != config["target_series"]
            permitted = config["revised_cutoff"] if revised_feature else cutoff
            if role == "target":
                permitted = f"first release (scored ex post; forecast cutoff {cutoff})"
            context = _identity(forecast, path, role, series, period, vintage, permitted)
            key = forecast, path, role, series, period
            if key not in expected:
                yield f"{context}: selection is outside the configured design"
                continue
            if key in seen:
                yield f"{context}: duplicate selection"
                continue
            seen.add(key)
            if instant(item["cutoff"]) != instant(cutoff):
                yield f"{context}: row records a different forecast cutoff, {item['cutoff']}"
            if role == "target":
                row = index.first(series, period)
                if row is None:
                    yield f"{context}: first-release scoring observation is missing"
                elif availability(row["vintage"], row["granularity"]) <= instant(cutoff):
                    yield f"{context}: target was already available at the forecast cutoff"
            else:
                row = index.select(series, period, cutoff)
                if revised_feature and row is not None:
                    row = index.select(series, period, permitted)
            expected_vintage = row["vintage"] if row is not None else None
            expected_hash = row["payload_hash"] if row is not None else None
            if vintage != expected_vintage:
                yield f"{context}: expected vintage {expected_vintage}"
            elif "payload_hash" in item and item["payload_hash"] != expected_hash:
                yield f"{context}: selected payload_hash does not match the observation"
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            yield f"selections.json row {number}: {exc}"

    for key in sorted(expected - seen):
        forecast, path, role, series, period = key
        cutoff = config["forecasts"][forecast]
        if path == "revised" and role == "feature" and series != config["target_series"]:
            cutoff = config["revised_cutoff"]
        yield f"{_identity(*key, None, cutoff)}: required selection is missing"


def _finite(value):
    return type(value) in (int, float) and isfinite(value)


def _metric_errors(actual, expected, context):
    for key, expected_value in expected.items():
        recorded = actual.get(key)
        if not _finite(recorded) or not isclose(recorded, expected_value, rel_tol=1e-9, abs_tol=1e-9):
            yield f"{context}: {key}={recorded!r}, expected {expected_value!r}"


def _losses(errors):
    absolute = fsum(map(abs, errors)) / len(errors)
    squared = fsum(value * value for value in errors) / len(errors)
    return absolute, squared


def _score_errors(scores, model, forecasts, labels, predictions, *, intervals_required):
    context = f"scores.json model {model}"
    quarters = scores["per_quarter"]
    if Counter(row["forecast"] for row in quarters) != Counter(forecasts.keys()):
        yield f"{context}: scores must cover each configured quarter once"
        return

    samples = {path: [] for path in PATHS}
    for row in quarters:
        forecast = row["forecast"]
        label = labels[forecast]
        realtime = predictions[forecast, "realtime", model]
        revised = predictions[forecast, "revised", model]
        rt_error = realtime - label
        revised_error = revised - label
        samples["realtime"].append(rt_error)
        samples["revised"].append(revised_error)
        yield from _metric_errors(row, {
            "first_release": label,
            "realtime_prediction": realtime,
            "revised_prediction": revised,
            "realtime_error_pp": rt_error,
            "revised_error_pp": revised_error,
            "absolute_loss_difference_pp": abs(revised_error) - abs(rt_error),
            "squared_loss_difference_pp2": revised_error ** 2 - rt_error ** 2,
        }, f"{context} forecast {forecast}")

    rt_mae, rt_mse = _losses(samples["realtime"])
    revised_mae, revised_mse = _losses(samples["revised"])
    rt_rmse, revised_rmse = sqrt(rt_mse), sqrt(revised_mse)
    yield from _metric_errors(scores["realtime"], {"mae_pp": rt_mae, "rmse_pp": rt_rmse}, f"{context} realtime")
    yield from _metric_errors(scores["revised"], {"mae_pp": revised_mae, "rmse_pp": revised_rmse}, f"{context} revised")
    paired = {
        "mae_difference_pp": revised_mae - rt_mae,
        "rmse_difference_pp": revised_rmse - rt_rmse,
        "mse_difference_pp2": revised_mse - rt_mse,
    }
    yield from _metric_errors(scores["paired"], paired, f"{context} paired")
    intervals = scores["intervals"]
    if not intervals_required:
        if intervals is not None:
            yield f"{context}: intervals must be null when the holdout does not exceed the bootstrap block length"
        return
    if not isinstance(intervals, dict):
        yield f"{context}: expected an object with paired confidence intervals"
        return
    for key in paired:
        interval = intervals.get(key)
        if not isinstance(interval, list) or len(interval) != 2 or not all(map(_finite, interval)) or interval[0] > interval[1]:
            yield f"{context}: invalid interval for {key}"


def _result_errors(index, bundle):
    config = bundle["config"]
    forecasts = config["forecasts"]
    target = config["target_series"]
    models = config["models"]

    label_values = {}
    if not isinstance(bundle["labels"], list):
        yield "labels.json must be an array"
    else:
        labels = Counter()
        for label in bundle["labels"]:
            forecast = label["forecast"]
            labels[forecast] += 1
            row = index.first(target, forecast)
            keys = ("series_id", "period", "vintage", "value")
            if row is None or not _finite(label["value"]) or any(label[key] != row[key] for key in keys):
                yield f"labels.json forecast {forecast}: label does not match the first-release target"
            else:
                label_values[forecast] = row["value"]
        if labels != Counter(forecasts.keys()):
            yield "labels.json must contain one first-release label per forecast"

    prediction_values = {}
    expected = Counter((forecast, path, model) for forecast in forecasts for path in PATHS for model in models)
    if not isinstance(bundle["predictions"], list):
        yield "predictions.json must be an array"
    else:
        predictions = Counter()
        for record in bundle["predictions"]:
            forecast, path, model = (record[key] for key in ("forecast", "path", "model"))
            predictions[forecast, path, model] += 1
            if forecast not in forecasts or instant(record["cutoff"]) != instant(forecasts[forecast]):
                yield f"predictions.json forecast {forecast}: cutoff does not match the configured forecast"
            value = record["prediction"]
            if not _finite(value):
                yield f"predictions.json forecast {forecast} path {path} model {model}: expected a finite prediction"
            else:
                prediction_values[forecast, path, model] = value
        if predictions != expected:
            yield "predictions.json must contain one prediction per forecast, path and model"

    scores = bundle["scores"]["models"]
    if type(bundle["scores"]["quarters"]) is not int or bundle["scores"]["quarters"] != len(forecasts):
        yield "scores.json quarters must match the number of configured forecasts"
    if set(scores) != set(models):
        yield "scores.json must cover the configured models"
    intervals_required = True
    if "bootstrap" in config:
        bootstrap = config["bootstrap"]
        block_quarters = bootstrap.get("block_quarters") if isinstance(bootstrap, dict) else None
        if type(block_quarters) is not int or block_quarters < 1:
            yield "config.json bootstrap.block_quarters must be a positive integer"
            return
        intervals_required = len(forecasts) > block_quarters
    if set(label_values) == set(forecasts) and set(prediction_values) == set(expected):
        for model in sorted(set(scores) & set(models)):
            try:
                yield from _score_errors(
                    scores[model], model, forecasts, label_values, prediction_values,
                    intervals_required=intervals_required,
                )
            except (AttributeError, KeyError, TypeError, ValueError, OverflowError) as exc:
                yield f"scores.json model {model}: {exc}"

    skipped = bundle["skipped"]
    if not isinstance(skipped, list) or any(
        not isinstance(row.get(key), str) or not row[key].strip() for row in skipped for key in ("series_id", "reason")
    ):
        yield "skipped.json must be an array of series IDs with reasons"


def verify(path):
    """Return audit failures. An empty list means the bundle passed."""
    try:
        bundle, errors = _load(Path(path))
        if errors:
            return errors
        if not isinstance(bundle["observations"], list):
            raise ValueError("observations.json must be an array")
        index = Index(bundle["observations"])
        expected = _plan(bundle["config"])
    except (AttributeError, KeyError, OSError, TypeError, ValueError, OverflowError) as exc:
        return [f"invalid run bundle: {exc}"]
    errors.extend(_selection_errors(index, bundle["selections"], bundle["config"], expected))
    try:
        errors.extend(_result_errors(index, bundle))
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError) as exc:
        errors.append(f"invalid results: {exc}")
    return errors


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path, help="directory containing the sealed run")
    args = parser.parse_args(argv)
    errors = verify(args.bundle)
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    print(f"Verified {args.bundle}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
