"""Real-time nowcasts at three predeclared within-quarter cutoffs.

Month one is compared with the previous quarter's month-three cutoff (one
calendar month earlier). Both snapshots use the *current* quarter's lookup
universe, so historical cells are not counted as newly introduced design rows.
Later cutoffs compare with the preceding cutoff in the same quarter. Changes
describe information becoming eligible, not a causal attribution of forecasts.

Observation references are zero-based positions in the supplied observations
array. They retain the exact selected row's value and provenance without
copying source URLs and retrieval timestamps into every repeated lookup.
"""

from __future__ import annotations

from math import fsum, sqrt

import numpy as np
import pandas as pd

from .ledger import Index
from .study import Design, MODELS, _regress, bridge_inputs, forecast_cutoff, month_key
from .study_factor import forecast_factor


BASELINE_POLICY = (
    "Month one compares with noon New York time on day 15 of the previous "
    "quarter's third month, using the current quarter's lookup universe; "
    "months two and three compare with the preceding within-quarter cutoff."
)


def _snapshot(index, design, quarter, cutoff):
    quarters = pd.period_range(design.training_start, quarter, freq="Q-DEC")
    labels = pd.Series(np.nan, index=quarters, name=design.target)
    selected = {}
    for historical in quarters[:-1]:
        period = month_key(historical)
        row = index.select(design.target, period, cutoff)
        selected["training_label", design.target, period] = row
        if row is not None:
            labels.loc[historical] = row["value"]

    months = pd.period_range(design.training_start.asfreq("M", "start"),
                            quarter.asfreq("M", "end"), freq="M")
    monthly = pd.DataFrame(index=months)
    for series, transform in design.features.items():
        periods = months.insert(0, months[0] - 1) if transform == "pct_change" else months
        values = pd.Series(np.nan, index=periods)
        for month in periods:
            period = month_key(month)
            row = index.select(series, period, cutoff)
            selected["feature", series, period] = row
            if row is not None:
                values.loc[month] = row["value"]
        if transform == "pct_change":
            previous = values.shift(1)
            if (previous.eq(0) & values.notna()).any():
                raise ValueError(f"{series} has a zero base for pct_change at {cutoff}")
            values = 100 * (values / previous - 1)
        monthly[series] = values.reindex(months)
    return labels, monthly, selected


def _fit(model, labels, monthly):
    # Missing lagged GDP must not silently change AR/bridge specifications.
    if model in ("ar", "bridge") and pd.isna(labels.iloc[-2]):
        return None, None, "prior_quarter_gdp_unavailable", (
            f"The required GDP lag for {labels.index[-2]} is not available at this cutoff"
        )
    try:
        if model == "ar":
            prediction, fit = _regress(labels, labels.shift().rename("lagged_gdp").to_frame(), model)
        elif model == "bridge":
            prediction, fit = _regress(labels, bridge_inputs(labels, monthly), model)
        else:
            prediction, fit = forecast_factor(labels, monthly)
        if not np.isfinite(prediction):
            raise ValueError(f"Nonfinite {model} prediction")
    except (ValueError, np.linalg.LinAlgError) as error:
        return None, None, "model_fit_unavailable", str(error)
    return float(prediction), fit, None, None


def _metrics(rows):
    errors = [row["error_pp"] for row in rows if row["prediction"] is not None]
    n = len(errors)
    return {
        "n": n,
        "mae_pp": fsum(abs(error) for error in errors) / n if n else None,
        "rmse_pp": sqrt(fsum(error * error for error in errors) / n) if n else None,
    }


def _changes(before, after, previous_monthly, monthly, quarter, positions):
    events = []
    counts = {"new_observations": 0, "value_revisions": 0,
              "newer_identical_vintages": 0, "new_training_labels": 0}
    for (role, series, period), current in after.items():
        previous = before[role, series, period]
        if current is previous:
            continue
        if previous is None:
            kind = "new_observation"
            counts["new_observations"] += 1
            if role == "training_label":
                counts["new_training_labels"] += 1
        elif current is None:
            raise ValueError("An eligible observation disappeared between increasing cutoffs")
        elif previous["value"] != current["value"]:
            kind = "value_revision"
            counts["value_revisions"] += 1
        else:
            kind = "newer_identical_vintage"
            counts["newer_identical_vintages"] += 1
        events.append({
            "role": role, "series_id": series, "period": period, "kind": kind,
            "previous_observation_index": positions[id(previous)] if previous is not None else None,
            "current_observation_index": positions[id(current)] if current is not None else None,
        })
    current_mask = monthly.index.asfreq("Q-DEC") == quarter
    coverage = {}
    for series in monthly:
        keys = [key for key in after if key[0] == "feature" and key[1] == series]
        coverage[series] = {
            "raw_lookup_count": len(keys),
            "previous_raw_available": sum(before[key] is not None for key in keys),
            "current_raw_available": sum(after[key] is not None for key in keys),
            "previous_transformed_available": int(previous_monthly[series].notna().sum()),
            "current_transformed_available": int(monthly[series].notna().sum()),
            "previous_current_quarter_transformed_available": int(
                previous_monthly.loc[current_mask, series].notna().sum()),
            "current_quarter_transformed_available": int(monthly.loc[current_mask, series].notna().sum()),
        }
    return {"counts": counts, "monthly_availability": coverage, "events": events}


def compute(observations, config, protocol):
    """Return labels/predictions/selections/changes/summary for a sealed wrapper.

    All three models retain their original specifications. Unavailable fits
    have null predictions/errors and explicit reason codes; each aggregate
    reports its actual denominator. Pairwise cutoff comparisons use only
    quarters where the same model produced predictions at both cutoffs.
    """
    months = protocol["cutoff_months"]
    if months != [1, 2, 3] or any(type(month) is not int for month in months):
        raise ValueError("cutoff_months must be [1, 2, 3]")
    for field, expected in (("cutoff_day", 15), ("cutoff_hour", 12),
                            ("timezone", "America/New_York")):
        if protocol.get(field, expected) != expected:
            raise ValueError(f"{field} must be {expected!r}")
    design = Design.from_config({**config, "cutoff_month": 3, "cutoff_day": 15})
    target_periods = [row["period"] for row in observations if row["series_id"] == design.target]
    if len(set(target_periods)) != len(target_periods):
        raise ValueError("The target panel must contain one first-release observation per quarter")
    index = Index(observations)
    positions = {id(row): number for number, row in enumerate(observations)}
    labels, predictions, selections, changes = [], [], [], []
    for quarter in design.forecasts:
        forecast = month_key(quarter)
        target = index.first(design.target, forecast)
        if target is None:
            raise ValueError(f"No first-release GDP growth for {forecast}")
        if index.select(design.target, forecast, forecast_cutoff(quarter, 3)) is not None:
            raise ValueError(f"First-release target for {forecast} was available at a forecast cutoff")
        labels.append({"forecast": forecast, "series_id": design.target, "period": forecast,
                       "vintage": target["vintage"], "value": target["value"],
                       "observation_index": positions[id(target)]})
        previous_cutoff = forecast_cutoff(quarter - 1, 3)
        _, previous_monthly, previous = _snapshot(index, design, quarter, previous_cutoff)
        for month in months:
            cutoff = forecast_cutoff(quarter, month)
            training, monthly, selected = _snapshot(index, design, quarter, cutoff)
            for (role, series, period), row in selected.items():
                selections.append({
                    "forecast": forecast, "cutoff_month": month, "cutoff": cutoff,
                    "role": role, "series_id": series, "period": period,
                    "observation_index": positions[id(row)] if row is not None else None,
                    "vintage": row["vintage"] if row is not None else None,
                    "payload_hash": row["payload_hash"] if row is not None else None,
                })
            change = _changes(previous, selected, previous_monthly, monthly, quarter, positions)
            changes.append({"forecast": forecast, "cutoff_month": month, "cutoff": cutoff,
                            "previous_cutoff": previous_cutoff, **change})
            for model in MODELS:
                prediction, fit, reason_code, reason = _fit(model, training, monthly)
                error = prediction - target["value"] if prediction is not None else None
                predictions.append({
                    "forecast": forecast, "cutoff_month": month, "cutoff": cutoff,
                    "model": model, "prediction": prediction, "fit": fit,
                    "status": "available" if prediction is not None else "unavailable",
                    "reason_code": reason_code, "reason": reason,
                    "first_release": target["value"], "error_pp": error,
                    "absolute_error_pp": abs(error) if error is not None else None,
                    "squared_error_pp2": error * error if error is not None else None,
                })
            previous_cutoff, previous_monthly, previous = cutoff, monthly, selected

    by_cutoff = {}
    for month in months:
        by_cutoff[str(month)] = {}
        for model in MODELS:
            rows = [row for row in predictions if row["cutoff_month"] == month and row["model"] == model]
            metrics = _metrics(rows)
            by_cutoff[str(month)][model] = {
                **metrics, "requested_quarters": len(rows),
                "unavailable_quarters": len(rows) - metrics["n"],
                "scored_forecasts": [row["forecast"] for row in rows if row["prediction"] is not None],
            }
    paired = []
    for earlier, later in ((1, 2), (2, 3), (1, 3)):
        for model in MODELS:
            left = {row["forecast"]: row for row in predictions
                    if row["cutoff_month"] == earlier and row["model"] == model and row["prediction"] is not None}
            right = {row["forecast"]: row for row in predictions
                     if row["cutoff_month"] == later and row["model"] == model and row["prediction"] is not None}
            common = sorted(left.keys() & right.keys())
            first, last = _metrics([left[key] for key in common]), _metrics([right[key] for key in common])
            paired.append({
                "earlier_cutoff_month": earlier, "later_cutoff_month": later, "model": model,
                "n": len(common), "forecasts": common, "earlier": first, "later": last,
                "mae_difference_pp": last["mae_pp"] - first["mae_pp"] if common else None,
                "rmse_difference_pp": last["rmse_pp"] - first["rmse_pp"] if common else None,
            })
    return {"labels": labels, "predictions": predictions, "selections": selections, "changes": changes,
            "summary": {"quarters": len(labels), "models": MODELS, "baseline_policy": BASELINE_POLICY,
                        "observation_reference": "zero-based observations array index",
                        "difference_direction": "later_minus_earlier", "by_cutoff": by_cutoff,
                        "paired_common_quarters": paired}}
