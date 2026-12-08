"""Paired losses and circular moving-block percentile intervals."""

import numpy as np


BOOTSTRAP = {"draws": 2000, "block_quarters": 4, "seed": 81637, "confidence": 0.95}


def _losses(errors: np.ndarray) -> dict:
    return {
        "mae_pp": float(np.abs(errors).mean()),
        "rmse_pp": float(np.sqrt(np.mean(errors**2))),
    }


def _paired_metrics(realtime: np.ndarray, revised: np.ndarray) -> dict[str, np.ndarray]:
    return {
        "mae_difference_pp": np.mean(np.abs(revised) - np.abs(realtime), axis=-1),
        "rmse_difference_pp": (
            np.sqrt(np.mean(revised**2, axis=-1)) - np.sqrt(np.mean(realtime**2, axis=-1))
        ),
        "mse_difference_pp2": np.mean(revised**2 - realtime**2, axis=-1),
    }


def score(predictions: list[dict], labels: list[dict], models: dict, settings: dict) -> dict:
    n = len(labels)
    rng = np.random.default_rng(settings["seed"])
    block = min(n, settings["block_quarters"])
    starts = rng.integers(0, n, size=(settings["draws"], (n + block - 1) // block))
    draws = ((starts[:, :, None] + np.arange(block)) % n).reshape(len(starts), -1)[:, :n]
    tail = (1 - settings["confidence"]) / 2
    lookup = {
        (row["forecast"], row["model"], row["path"]): row["prediction"] for row in predictions
    }
    target = np.array([row["value"] for row in labels])
    forecasts = [row["forecast"] for row in labels]
    results = {}
    for model in models:
        real_predictions = np.array([lookup[q, model, "realtime"] for q in forecasts])
        revised_predictions = np.array([lookup[q, model, "revised"] for q in forecasts])
        real_errors = real_predictions - target
        revised_errors = revised_predictions - target
        estimates = _paired_metrics(real_errors, revised_errors)
        resampled = _paired_metrics(real_errors[draws], revised_errors[draws])
        results[model] = {
            "realtime": _losses(real_errors),
            "revised": _losses(revised_errors),
            "paired": {metric: float(value) for metric, value in estimates.items()},
            "intervals": {
                metric: np.quantile(values, [tail, 1 - tail]).tolist()
                for metric, values in resampled.items()
            } if n > block else None,
            "per_quarter": [
                {
                    "forecast": quarter,
                    "first_release": float(target[i]),
                    "realtime_prediction": float(real_predictions[i]),
                    "revised_prediction": float(revised_predictions[i]),
                    "realtime_error_pp": float(real_errors[i]),
                    "revised_error_pp": float(revised_errors[i]),
                    "absolute_loss_difference_pp": float(abs(revised_errors[i]) - abs(real_errors[i])),
                    "squared_loss_difference_pp2": float(revised_errors[i]**2 - real_errors[i]**2),
                }
                for i, quarter in enumerate(forecasts)
            ],
        }
    return {
        "quarters": n,
        "difference_direction": "revised_minus_realtime",
        "bootstrap": {**settings, "method": "circular moving blocks"},
        "models": results,
    }
