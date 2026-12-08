# Paired GDP nowcast

Install the study’s pinned Python dependencies once. The demo itself needs no network connection or credentials.

```sh
python -m pip install -r requirements-model.txt
python -m vintageproof.study demo --output demo-bundle
```

The synthetic generator is included in this repository. Its panel is redistributable under the repository license. It contains first releases, delayed publications and revisions across the same 24 evaluation quarters as the public-data design. Synthetic results validate the workflow and stand on their own as a seeded simulation.

## Run a different panel

```sh
python -m vintageproof.study run --panel observations.json --config design.json --output study-bundle
```

Provide a JSON array of versioned observation rows in the [ledger schema](ledger.md). Use month-start periods for monthly series and quarter-start periods for the quarterly target. Provide one independently sourced first-release value per target quarter. Headline US GDP values are the first published real GDP growth rate in annualized quarterly percentage points, conventionally `100 * ((GDP[t] / GDP[t-1])**4 - 1)` using the levels in that same release if calculating the rate from levels. The public-data extract uses the published rate.

```json
{
  "training_start": "2002Q1",
  "holdout_start": "2014Q1",
  "holdout_end": "2019Q4",
  "cutoff_month": 3,
  "revised_cutoff": "2026-07-01T00:00:00-04:00",
  "target_series": "GDP_ADV",
  "features": [
    {"series_id": "EMPLOY", "transform": "pct_change"},
    {"series_id": "CUT", "transform": "level"}
  ]
}
```

Supply at least 12 pre-holdout quarters with released labels and enough varying, recent monthly observations for all retained features. Feature transforms are `level` and `pct_change`, which uses `100 * (level[t] / level[t-1] - 1)` on consecutive months. Include the prior month for any transformed series. Declare additional candidate IDs in `candidates` and give each dropped candidate a `skipped` entry with `series_id` and `reason`. The output directory must be new. The CLI publishes it after writing and hashing a complete run.

## Timing and model fits

The headline cutoff is noon New York time on the 15th day of the third month of each target quarter. A source date without a release time becomes available at midnight on the following New York calendar day. Each expanding-window run rebuilds the historical input snapshot at the current forecast cutoff and uses historical GDP labels released by then. A prior quarter enters training when its first release is available.

The real-time path selects the latest eligible vintage for each raw input period. The revised path selects the latest vintage at `revised_cutoff` for the same eligible series and periods. Missing raw inputs remain missing in both paths, and transformations run separately using those raw selections. As a result, neither path gains February data when all it has in real time is January. The archive records the retrieval timestamp and latest allowed vintage cutoff so the revised selection can be reconstructed.

- **AR(1)** fits an intercept and one lag of released GDP growth by OLS. Its two paths coincide by construction.
- **Bridge regression** fits an intercept, one lag of released GDP growth and a trailing monthly average for each feature. The average uses up to three monthly observations ending at that feature's latest available month at the forecast. In each historical training quarter it uses the same within-quarter offsets, including offsets before the quarter when data arrive with a lag. OLS uses complete historical rows.
- **Mixed-frequency dynamic factor** estimates one monthly factor and its AR(1) dynamics from pre-forecast-quarter features. It standardizes each series with historical moments and fills any gaps with the standardized mean for PCA initialization. OLS estimates measurement loadings and residual variances on observed cells. Historical GDP growth measures a weighted sum of five monthly factor states with weights `[1, 2, 3, 2, 1]`, an intercept and an estimated slope. A scalar-update Kalman filter then conditions on available GDP and monthly data, skipping missing measurements and propagating through the end of the target quarter. This uses two-step estimation and the mixed-frequency aggregation also documented by DynamicFactorMQ. [Two-step dynamic factor estimation](https://www.sciencedirect.com/science/article/pii/S030440761100039X), [DynamicFactorMQ](https://www.statsmodels.org/stable/generated/statsmodels.tsa.statespace.dynamic_factor_mq.DynamicFactorMQ.html).

The 24 forecasts cover 2014Q1 through 2019Q4. Both paths are scored against the same first-release GDP value for each quarter. `scores.json` contains MAE and RMSE in percentage points, per-quarter errors and loss differences, and revised-minus-real-time changes in MAE, RMSE and MSE. Negative differences mean smaller apparent error with revised inputs. The intervals are 95% percentile intervals from 2,000 paired resamples of circular four-quarter blocks, with the sampling seed recorded in the bundle. Four-quarter blocks preserve short-run dependence within each block. With 24 quarters the intervals have limited precision. Custom runs with four or fewer evaluation quarters under the study defaults record `intervals: null`.

`config.json` records the candidate list, retained transforms, applied forecast timestamps, model specification and per-forecast missingness. `selections.json` records each selected raw observation, including levels used as transformation denominators. Match each selection with its source and retrieval using the observation's series, period, vintage and payload hash in `observations.json`. Inspect `predictions.json` for fit sizes and `scores.json` for paired errors.
