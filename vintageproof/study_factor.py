"""One-factor mixed-frequency state-space nowcast with two-step estimation."""

from __future__ import annotations

import numpy as np
import pandas as pd


FACTOR_SPEC = {
    "factors": 1,
    "factor_orders": 1,
    "estimator": "standardized PCA and OLS, followed by scalar Kalman updates",
    "initial_pca_missing": "training column mean",
    "quarterly_weights": [1, 2, 3, 2, 1],
    "max_ar_absolute": 0.98,
    "variance_floor": 1e-6,
}


def _kalman_update(
    state: np.ndarray,
    covariance: np.ndarray,
    observation: float,
    loading: np.ndarray,
    variance: float,
) -> tuple[np.ndarray, np.ndarray]:
    projected = covariance @ loading
    innovation_variance = float(loading @ projected) + variance
    gain = projected / innovation_variance
    return (
        state + gain * (observation - loading @ state),
        covariance - np.outer(gain, projected),
    )


def fit_factor(labels: pd.Series, monthly: pd.DataFrame) -> dict:
    """Estimate parameters and preprocessing from pre-forecast-quarter inputs only."""
    forecast = labels.index[-1]
    history = monthly.loc[:forecast.asfreq("M", "start") - 1]
    scale = history.std()
    if (history.count() < 12).any() or (scale == 0).any() or labels.count() < 12:
        raise ValueError(f"Insufficient varying inputs for dfm at {forecast}")
    inputs = (monthly - history.mean()) / scale
    x = inputs.loc[history.index].to_numpy()
    complete = np.where(np.isnan(x), 0, x)
    _, _, directions = np.linalg.svd(complete, full_matrices=False)
    factor = complete @ directions[0]

    # Parameter estimates use historical months only. Centering is absorbed in
    # the monthly standardization and the quarterly GDP intercept.
    ar_bound = FACTOR_SPEC["max_ar_absolute"]
    phi = float(np.clip(np.linalg.lstsq(factor[:-1, None], factor[1:], rcond=None)[0][0],
                        -ar_bound, ar_bound))
    variance_floor = FACTOR_SPEC["variance_floor"]
    factor_variance = max(float(np.mean((factor[1:] - phi * factor[:-1]) ** 2)), variance_floor)
    month_loading = []
    month_variance = []
    for values in x.T:
        observed = ~np.isnan(values)
        signal = factor[observed]
        loading = np.linalg.lstsq(signal[:, None], values[observed], rcond=None)[0][0]
        month_loading.append(loading)
        month_variance.append(max(float(np.mean((values[observed] - loading * signal) ** 2)),
                                  variance_floor))

    # An observed quarterly growth rate measures five monthly factor states.
    # The estimated GDP slope absorbs the division by three and the units.
    weights = np.asarray(FACTOR_SPEC["quarterly_weights"], dtype=float)
    state_size = len(weights)
    aggregates, outcomes = [], []
    released_gdp = labels.iloc[:-1].dropna()
    for quarter, outcome in released_gdp.items():
        end = history.index.get_loc(quarter.asfreq("M", "end"))
        if end >= state_size - 1:
            aggregates.append(weights @ factor[end - state_size + 1:end + 1][::-1])
            outcomes.append(outcome)
    design = np.column_stack([np.ones(len(aggregates)), aggregates])
    coefficients, _, rank, _ = np.linalg.lstsq(design, outcomes, rcond=None)
    if rank < 2:
        raise ValueError(f"Rank-deficient dfm quarterly measurement at {forecast}")
    intercept, slope = coefficients
    gdp_loading = slope * weights
    gdp_variance = max(float(np.mean((np.asarray(outcomes) - design @ coefficients) ** 2)),
                       variance_floor)

    return {
        "mean": history.mean(), "scale": scale, "phi": phi,
        "factor_variance": factor_variance, "intercept": intercept,
        "gdp_loading": gdp_loading, "gdp_variance": gdp_variance,
        "month_loading": month_loading, "month_variance": month_variance,
        "released_gdp": released_gdp, "index": monthly.index,
        "columns": monthly.columns,
        "diagnostics": {"training_rows": len(outcomes),
                        "training_months": len(history), "factor_ar": phi},
    }


def filter_factor(fitted: dict, monthly: pd.DataFrame) -> tuple[float, dict]:
    """Replay an evaluation history with fixed training moments and parameters.

    All evaluation-arm months, including history before the forecast quarter,
    determine the filtered state. GDP measurements remain the released training
    labels saved during fitting; no target-quarter GDP enters the filter.
    """
    if not monthly.index.equals(fitted["index"]) or not monthly.columns.equals(fitted["columns"]):
        raise ValueError("Factor evaluation inputs must match fitted dates and columns")
    inputs = (monthly - fitted["mean"]) / fitted["scale"]
    phi = fitted["phi"]
    factor_variance = fitted["factor_variance"]
    intercept = fitted["intercept"]
    gdp_loading = fitted["gdp_loading"]
    gdp_variance = fitted["gdp_variance"]
    month_loading = fitted["month_loading"]
    month_variance = fitted["month_variance"]
    released_gdp = fitted["released_gdp"]
    state_size = len(gdp_loading)
    transition = np.eye(state_size, k=-1)
    transition[0, 0] = phi
    process = np.zeros((state_size, state_size))
    process[0, 0] = factor_variance
    lags = np.arange(state_size)
    covariance = (factor_variance / (1 - phi**2)) * phi ** np.abs(lags[:, None] - lags)
    state = np.zeros(state_size)
    monthly_loadings = np.zeros((len(month_loading), state_size))
    monthly_loadings[:, 0] = month_loading
    gdp_by_month = {quarter.asfreq("M", "end"): value for quarter, value in released_gdp.items()}
    for month, values in zip(inputs.index, inputs.to_numpy(), strict=True):
        state = transition @ state
        covariance = transition @ covariance @ transition.T + process
        for column in np.flatnonzero(~np.isnan(values)):
            state, covariance = _kalman_update(
                state, covariance, values[column], monthly_loadings[column], month_variance[column]
            )
        if month in gdp_by_month:
            state, covariance = _kalman_update(
                state, covariance, gdp_by_month[month] - intercept, gdp_loading, gdp_variance
            )
    return float(intercept + gdp_loading @ state), dict(fitted["diagnostics"])


def forecast_factor(labels: pd.Series, monthly: pd.DataFrame) -> tuple[float, dict]:
    """Fit through the previous quarter, then filter through the forecast quarter end."""
    return filter_factor(fit_factor(labels, monthly), monthly)
