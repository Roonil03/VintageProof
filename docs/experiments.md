# Revision attribution and monthly GDP forecasts

Across the 24 quarters from 2014Q1 through 2019Q4, giving the factor model revised forecast inputs reduced its mean absolute error by 0.044 percentage points with its real-time fit held fixed. Refitting it on revised training inputs alone changed mean absolute error by +0.003 points. In the monthly replay, the factor model could issue a forecast in month one for all 24 quarters. The AR and bridge models had to wait for the previous quarter's GDP release.

## Four revision arms

Each quarter uses the published study's six monthly series, eligible first-release GDP training labels, scoring target and third-month cutoff. For each raw predictor period, keep the original availability mask. With revised inputs, replace each observed value with the latest eligible value at the locked revised cutoff. Compute percentage changes separately on each path, including the prior month's level. [Study design](../study/public-design.json) · [Predeclared contrasts and cutoffs](../study/replay-design.json)

The first arm choice supplies the training data. The second supplies the inputs used to make the forecast. For the bridge model, fit coefficients on the chosen training history and apply them to the chosen forecast row, including trailing months before the quarter when releases lag. For the factor model, estimate the scaling, loadings and dynamics once per training arm. Hold those fixed and filter the full forecast-input history, including the months that establish the state entering the target quarter. The AR uses only released GDP on all four arms. [Model specification](model.md)

Mean absolute error (MAE) in percentage points:

| Model | Real-time throughout | Revised training only | Revised forecast inputs only | Revised throughout |
| --- | ---: | ---: | ---: | ---: |
| AR(1) | 0.900 | 0.900 | 0.900 | 0.900 |
| Bridge | 0.803 | 0.804 | 0.826 | 0.779 |
| Factor | 0.882 | 0.885 | 0.838 | 0.840 |

The training and forecast-input effects each change one choice from the all-real-time arm. The interaction equals the all-revised result minus the training-only and input-only results plus the all-real-time result. Apply these contrasts separately to predictions and absolute errors. A negative error change means improved accuracy. The three effects sum to the all-revised minus all-real-time difference in every quarter and in each paired resample. The largest absolute reconciliation difference was 2.2e-16 points.

| Model | Mean change (points) | Training [95% interval] | Forecast inputs [95% interval] | Interaction [95% interval] | Total [95% interval] |
| --- | --- | ---: | ---: | ---: | ---: |
| AR(1) | Prediction | 0.000 [0.000, 0.000] | 0.000 [0.000, 0.000] | 0.000 [0.000, 0.000] | 0.000 [0.000, 0.000] |
| AR(1) | Absolute error | 0.000 [0.000, 0.000] | 0.000 [0.000, 0.000] | 0.000 [0.000, 0.000] | 0.000 [0.000, 0.000] |
| Bridge | Prediction | 0.115 [0.040, 0.195] | -0.322 [-0.502, -0.165] | -0.017 [-0.090, 0.042] | -0.224 [-0.395, -0.069] |
| Bridge | Absolute error | 0.001 [-0.058, 0.060] | 0.022 [-0.097, 0.140] | -0.048 [-0.094, -0.003] | -0.025 [-0.150, 0.090] |
| Factor | Prediction | 0.001 [-0.011, 0.011] | -0.043 [-0.083, -0.002] | 0.001 [-0.001, 0.004] | -0.041 [-0.079, 0.001] |
| Factor | Absolute error | 0.003 [-0.002, 0.007] | -0.044 [-0.082, -0.005] | -0.001 [-0.003, 0.000] | -0.042 [-0.080, -0.004] |

Intervals use 2,000 paired resamples of four-quarter circular blocks with the same quarter indices for all arms. They describe individual contrasts and have no adjustment for multiple comparisons. With only 24 quarters, the bridge model's total MAE change and the factor model's training and interaction MAE effects are inconclusive. The AR control had zero prediction and error differences in every quarter. [Quarterly effects and cutoff predictions](experiment-quarters.md)

## Three monthly cutoffs

Replay the 15th of each month at noon in `America/New_York`. Date-only vintages enter at the start of the following New York day. At each cutoff, rebuild the real-time panel and refit the original models with GDP labels eligible then. Score each available prediction against the same first release. A missing required GDP lag leaves the AR and bridge forecasts unavailable. RMSE is the square root of mean squared error. Both metrics are in percentage points.

| Month | Model | Quarters scored | MAE | RMSE |
| ---: | --- | ---: | ---: | ---: |
| 1 | AR(1) | 0/24 | n/a | n/a |
| 1 | Bridge | 0/24 | n/a | n/a |
| 1 | Factor | 24/24 | 0.947 | 1.221 |
| 2 | AR(1) | 23/24 | 0.901 | 1.201 |
| 2 | Bridge | 23/24 | 0.993 | 1.401 |
| 2 | Factor | 24/24 | 0.905 | 1.187 |
| 3 | AR(1) | 24/24 | 0.900 | 1.189 |
| 3 | Bridge | 24/24 | 0.803 | 1.072 |
| 3 | Factor | 24/24 | 0.882 | 1.187 |

The previous quarter's GDP was unavailable at all 24 first-month cutoffs and at the second-month cutoff in 2019Q1. Across the 23 quarters scored by both the second- and third-month bridge fits, MAE fell by 0.220 points. AR forecasts did not change across those paired cutoffs. The factor model's MAE fell from 0.947 to 0.882 points from month one to three, while its month-two and month-three RMSE differed by only 0.0002 points. These are observed changes in this sample.

Month one compares with the preceding month's cutoff using the same lookup periods as the current quarter. Subsequent cutoffs compare with the previous cutoff within the quarter. Count changes in the selected raw predictor cells and eligible historical GDP labels, including newly available values, changed values, and newer snapshots reporting the same value. The counts below sum those cutoff-to-cutoff transitions across quarters.

| Month | New observations | Of which GDP labels | Changed values | Newer vintage, same value |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 146 | 0 | 291 | 25218 |
| 2 | 166 | 23 | 1566 | 24089 |
| 3 | 146 | 1 | 2598 | 23200 |

Releases, revisions and refitting can coincide. The replay records them together and makes no claim about the contribution of any individual release group.

## Reproduce and verify

Install the [pinned dependencies](../requirements-model.txt) and prepare the [locked public inputs](public-data.md). Use fresh output directories under `runs/`.

```shell
python -m vintageproof.experiments attribution --panel .study-data/observations.json --config .study-data/study-config.json --output runs/attribution
python -m vintageproof.experiments cutoffs --panel .study-data/observations.json --config .study-data/study-config.json --output runs/cutoffs
python -m vintageproof.experiments verify runs/attribution
python -m vintageproof.experiments verify runs/cutoffs
```

Each bundle contains its input observations, configuration, protocol, first-release labels, selections, predictions and summary. In the attribution bundle, `effects.json` records the quarterly contrasts. In the cutoff bundle, `changes.json` identifies previous and current versions by their zero-based position in `observations.json`. Missing predictions carry a reason. The summary includes per-cutoff and common-quarter scores.

Verification checks every file against its SHA-256 digest, refits the models, and compares the selections, events, predictions and scores. The float comparison allows an absolute difference of 0.00000001. Keep the printed manifest digest separately and pass it to `verify` with `--manifest-sha256` to check a particular run. Keep the bundles local because they contain source observations. The original [locked study and claim verifier](../README.md#reproduce-the-gdp-study) use their existing bundle format.
