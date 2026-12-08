# How much do revisions change measured GDP nowcast error?

Replacing the available US macro observations with revised values reduced mixed-frequency factor model MAE by **0.042 percentage points** over 2014Q1–2019Q4. The bridge regression's MAE fell by **0.025 points**, with a paired interval spanning zero. The autoregression was identical on both paths. The bridge had the lowest MAE on each path. [Machine-readable results and all 24 quarters](../study/claim.json)

## Design

The forecast date is noon New York time on the 15th of the third month of each quarter. Training expands from 2002Q1. Six monthly series from 12 predeclared candidates represent payroll employment, industrial production, consumer prices, housing starts, consumption and capacity utilization. Each real-time fit uses the latest version eligible at that forecast. The revised fit substitutes November 2026 snapshot values only where the original forecast already had an observation. This measures the effect of revisions while holding publication gaps fixed. It includes the effect of refitting on revised training inputs. [Predeclared design](../study/public-design.json) · [Models and transformations](model.md)

The outcome is BEA's first published real GDP growth rate from the prior quarter, seasonally adjusted at an annual rate, in percent. A level-based equivalent uses 100 × ((current level / previous level)⁴ − 1) with both levels from the same release. Earlier BEA first releases can train both paths only after their availability dates. The current quarter's release is reserved for scoring. The Philadelphia Fed's independently assembled growth series agrees within display rounding for 70 of 72 training and holdout labels. Both discrepancies (2011Q1 and 2014Q2) retain the directly reported BEA value. [Source lock](../study/public-sources.lock.json) · [Data workflow](public-data.md)

## Results

Differences are revised minus real-time error. A negative difference means the revised data made a model appear more accurate. All entries below are percentage points of annualized growth. Intervals use 2,000 paired circular-block resamples of four consecutive quarters. The short holdout limits precision. Intervals are model- and metric-specific, with no multiple-comparison adjustment.

| Model | Real-time MAE | Revised MAE | Δ MAE [95% interval] | Real-time RMSE | Revised RMSE | Δ RMSE [95% interval] |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| AR(1) | 0.900 | 0.900 | 0.000 [0, 0] | 1.189 | 1.189 | 0.000 [0, 0] |
| Bridge regression | 0.803 | 0.779 | −0.025 [−0.150, +0.090] | 1.072 | 1.049 | −0.023 [−0.247, +0.184] |
| Dynamic factor | 0.882 | 0.840 | −0.042 [−0.080, −0.004] | 1.187 | 1.123 | −0.065 [−0.130, +0.004] |

The factor model's RMSE interval includes zero even though its MAE interval lies below zero. The AR control uses only lagged initial GDP estimates, which explains its exact match. With the conservative month-end snapshot rule, real consumption contributes lagged history but has no current-quarter month available at any of these 24 cutoffs. These estimates apply to this pre-pandemic panel, cutoff and vintage policy. [Forecasts and first releases for all 24 quarters](quarters.md)

## Trace one forecast

At noon on December 15, 2019, October payroll employment was available from the November 2019 vintage. The October row of the Philadelphia Fed payroll workbook records **151,945 thousand jobs** in that vintage and **151,460 thousand** in the November 2026 vintage. The two selections point to different columns of the same locked workbook, whose SHA-256 begins `2c12e798f5665982`. The real-time policy admits the November 2019 snapshot from December 1 at midnight Eastern. The revised extract closed on December 8, 2026 at 09:31:34 UTC. [Payroll workbook](https://www.philadelphiafed.org/-/media/FRBP/Assets/Surveys-And-Data/real-time-data/data-files/xlsx/employMvMd.xlsx)

Across all inputs the factor prediction changed from **2.1713%** to **2.1430%**. BEA first reported **2.1%** on January 30, 2020. Absolute error fell by 0.0283 points for this quarter. The two predictions reflect the full panels and fitted parameters, so the change cannot be attributed to the single payroll revision. [BEA vintage history](https://apps.bea.gov/national/xls/gdp-gdi-vintage-history.xlsx)

```shell
python -m vintageproof.trace runs/public 2019-10-01 --series EMPLOY --period 2019-10-01
```

## Reproduction

Run these commands from the repository root after installing the pinned model dependencies. A fresh locked download must match all eight workbook fingerprints. If a publisher updates a workbook, the exact run requires the cached bytes matching the committed lock. Use a new output directory for the next study run.

| Check | Command | Evidence |
| --- | --- | --- |
| Public sources | `python scripts/download_study.py --lock` | Eight workbook hashes and a normalized panel of 141,767 versions including labels |
| Cached source replay | `python scripts/download_study.py --offline --lock` | Normalized panel SHA-256 `d33f616f4f887680e0c8caea9cb1964c3ce2852d8b1da84968316be8692761ad` |
| Public fit | `python -m vintageproof.study run --panel .study-data/observations.json --config .study-data/study-config.json --output runs/public` | 144 predictions across three models, two paths and 24 common quarters |
| Public claim | `python -m vintageproof.claim runs/public --reference study/claim.json` | Checks hashes, cutoff selections, release labels and reported results |
| Offline replay | `python scripts/replay_demo.py` | Independently fits and audits the synthetic panel twice and compares manifests |
| Fault injection | `python -m benchmarks.seeded_faults` | 24 of 24 faults detected, zero false positives on three clean cases. [Individual explanations](seeded-fault-results.json) |
| As-of joins | `python -m benchmarks.asof_join` | 15 repeats on an Intel i9-11900H, Windows 11 and Python 3.12.14. Join-only p50/p95 was 3.77/4.90 ms for 10,000 rows and 44.87/61.50 ms for 100,000. [Build time, memory and output hashes](asof-join-results.json) |

The Windows clean checkout rebuilt the locked panel from cached workbook bytes. All seven public bundle hashes matched the first run. The independent offline demo replay produced canonical manifest `04cfd6f368381c38a7a7a57d9d5fb056dc99fc5eede24fe59086700816aaf0c8`. Both as-of join output hashes and every detection in the fault report also matched on replay.

## Résumé bullet

Built VintageProof to audit GDP nowcasts across 24 held-out quarters, measuring a 0.042-percentage-point drop in factor-model MAE with revised inputs, detecting all 24 seeded leakage faults with zero false positives on three clean fixtures, and reproducing the study from hash-locked public inputs.
