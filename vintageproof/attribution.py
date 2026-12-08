"""Four-arm predictor revision attribution, conditional on a fixed GDP label policy.

An arm's first path supplies training features and frozen preprocessing/parameters;
its second path supplies forecast evaluation inputs. Bridge evaluation includes the
entire trailing window, even when it precedes the forecast quarter. The factor
filter replays the full evaluation history, including the months that establish
the pre-quarter state, using only GDP labels released at the original cutoff.
"""

from __future__ import annotations

import numpy as np

from .ledger import Index
from .study import Design, MODELS, PATHS, Snapshot, _fit_regression, _regress, bridge_inputs, month_key
from .study_factor import filter_factor, fit_factor


ARMS = {f"{training}_{evaluation}": (training, evaluation)
        for training in PATHS for evaluation in PATHS}
BASE = "realtime_realtime"
TRAINING = "revised_realtime"
EVALUATION = "realtime_revised"
FULL = "revised_revised"
TOLERANCE = 1e-10


def _effects(values: dict) -> dict:
    """Factorial effects with both main effects based at all-real-time."""
    training = values[TRAINING] - values[BASE]
    evaluation = values[EVALUATION] - values[BASE]
    interaction = values[FULL] - values[TRAINING] - values[EVALUATION] + values[BASE]
    return {
        "training": training, "evaluation": evaluation, "interaction": interaction,
        "total": values[FULL] - values[BASE],
    }


def _check_effects(effects: dict) -> float:
    factorial = effects["training"] + effects["evaluation"] + effects["interaction"]
    residual = float(np.max(np.abs(factorial - effects["total"])))
    if not np.allclose(factorial, effects["total"], rtol=TOLERANCE, atol=TOLERANCE):
        raise ValueError("Factorial attribution does not reconcile")
    return residual


def _metrics(predictions: np.ndarray, target: np.ndarray) -> dict:
    errors = predictions - target
    return {
        "mean_prediction_pp": predictions.mean(axis=-1),
        "mean_error_pp": errors.mean(axis=-1),
        "mae_pp": np.abs(errors).mean(axis=-1),
        "rmse_pp": np.sqrt(np.mean(errors**2, axis=-1)),
    }


def compute(observations: list[dict], config: dict, protocol: dict) -> dict:
    """Return JSON-ready selections, labels, predictions, effects and summary.

    Effects use revised minus real-time. Training/evaluation main effects hold
    the other channel at real-time; interaction completes their factorial sum.
    Loss effects are computed on losses, not obtained by applying a loss function
    to prediction effects.
    """
    if protocol.get("attribution_month", 3) != 3 or config.get("cutoff_month", 3) != 3:
        raise ValueError("Revision attribution requires attribution_month and cutoff_month to be 3")
    design = Design.from_config(config)
    periods = [row["period"] for row in observations if row["series_id"] == design.target]
    if len(set(periods)) != len(periods):
        raise ValueError("The target panel must contain one first-release observation per quarter")
    settings = protocol["bootstrap"]
    index = Index(observations)
    labels, selections, predictions, effects = [], [], [], []
    values = {model: {arm: [] for arm in ARMS} for model in MODELS}
    max_residual = 0.0
    ar_max_difference = 0.0
    for forecast in design.forecasts:
        snapshot = Snapshot(index, design, forecast)
        training_labels = snapshot.labels()
        frames = snapshot.monthly()
        label = snapshot.target()
        labels.append(label)
        selections.extend(snapshot.selections)
        bridges = {path: bridge_inputs(training_labels, frame) for path, frame in frames.items()}
        bridge_fits = {path: _fit_regression(training_labels, inputs, "bridge")
                       for path, inputs in bridges.items()}
        factor_fits = {path: fit_factor(training_labels, frame) for path, frame in frames.items()}
        ar = _regress(training_labels, training_labels.shift().rename("lagged_gdp").to_frame(), "ar")
        quarter = {model: {} for model in MODELS}
        for arm, (training, evaluation) in ARMS.items():
            coefficients, bridge_diagnostics = bridge_fits[training]
            current = bridges[evaluation].iloc[-1].to_numpy(dtype=float)
            if np.isnan(current).any():
                raise ValueError(f"Missing bridge evaluation input at {forecast}")
            estimates = {
                "ar": ar,
                "bridge": (float(coefficients @ np.r_[1, current]), bridge_diagnostics),
                "dfm": filter_factor(factor_fits[training], frames[evaluation]),
            }
            for model, (prediction, diagnostics) in estimates.items():
                if not np.isfinite(prediction):
                    raise ValueError(f"Nonfinite {model} {arm} prediction at {forecast}")
                prediction = float(prediction)
                error = prediction - label["value"]
                quarter[model][arm] = prediction
                values[model][arm].append(prediction)
                predictions.append({
                    "forecast": month_key(forecast), "cutoff": snapshot.cutoff,
                    "model": model, "arm": arm, "training_path": training,
                    "evaluation_path": evaluation, "prediction": prediction,
                    "first_release": label["value"], "error_pp": error,
                    "absolute_error_pp": abs(error),
                    "fit": dict(diagnostics),
                })
        for model, arms in quarter.items():
            errors = {arm: prediction - label["value"] for arm, prediction in arms.items()}
            quantities = {
                "prediction_pp": arms,
                "absolute_loss_pp": {arm: abs(error) for arm, error in errors.items()},
            }
            decomposition = {name: _effects(quantity) for name, quantity in quantities.items()}
            for result in decomposition.values():
                max_residual = max(max_residual, _check_effects(result))
            if model == "ar":
                ar_max_difference = max(ar_max_difference, max(abs(v - arms[BASE]) for v in arms.values()))
            effects.append({"forecast": month_key(forecast), "model": model,
                            "first_release": label["value"], "effects": decomposition})

    n = len(labels)
    target = np.asarray([label["value"] for label in labels])
    rng = np.random.default_rng(settings["seed"])
    block = min(n, settings["block_quarters"])
    starts = rng.integers(0, n, size=(settings["draws"], (n + block - 1) // block))
    draws = ((starts[:, :, None] + np.arange(block)) % n).reshape(len(starts), -1)[:, :n]
    tail = (1 - settings["confidence"]) / 2
    models = {}
    for model in MODELS:
        arms = {arm: _metrics(np.asarray(prediction), target) for arm, prediction in values[model].items()}
        sampled = {arm: _metrics(np.asarray(prediction)[draws], target[draws])
                   for arm, prediction in values[model].items()}
        metric_effects, intervals = {}, {}
        for metric in ("mean_prediction_pp", "mae_pp"):
            estimate = _effects({arm: result[metric] for arm, result in arms.items()})
            resampled = _effects({arm: result[metric] for arm, result in sampled.items()})
            max_residual = max(max_residual, _check_effects(estimate), _check_effects(resampled))
            metric_effects[metric] = {name: float(value) for name, value in estimate.items()}
            intervals[metric] = {name: np.quantile(value, [tail, 1 - tail]).tolist()
                                 for name, value in resampled.items()}
        models[model] = {
            "arms": {arm: {name: float(value) for name, value in result.items()} for arm, result in arms.items()},
            "effects": metric_effects, "intervals": intervals if n > block else None,
        }
    if ar_max_difference > TOLERANCE:
        raise ValueError("AR negative control differs across revision arms")
    summary = {
        "quarters": n, "difference_direction": "revised_minus_realtime",
        "arm_order": "training_path_then_evaluation_path",
        "arms": {arm: {"training_path": paths[0], "evaluation_path": paths[1]}
                 for arm, paths in ARMS.items()},
        "bootstrap": {**settings, "method": "paired circular moving blocks",
                      "paired_across": "all arms, models, metrics and effects"},
        "conventions": {
            "training": "Estimate preprocessing and model parameters only from training-arm history before the forecast quarter.",
            "bridge_evaluation": "Use the evaluation-arm forecast row and its entire trailing monthly window, including months before the forecast quarter.",
            "factor_evaluation": "Replay all evaluation-arm monthly inputs with frozen training-arm moments and parameters; pre-quarter filtered states therefore belong to the evaluation channel.",
            "gdp": "All arms use the same first-release-only historical GDP labels available at the original forecast cutoff and the same first-release scoring target.",
            "effects": "Main effects switch one channel from the all-real-time baseline; interaction is total minus both main effects.",
        },
        "models": models,
        "checks": {"reconciliation_passed": True, "max_absolute_reconciliation_residual": max_residual,
                   "ar_control_passed": True, "ar_max_prediction_difference_pp": ar_max_difference,
                   "tolerance": TOLERANCE},
    }
    return {"selections": selections, "labels": labels, "predictions": predictions,
            "effects": effects, "summary": summary}
