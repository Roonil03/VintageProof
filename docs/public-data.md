# Public GDP study data

The study uses six monthly series from the Philadelphia Fed’s Real-Time Data Set for Macroeconomists (RTDSM) and first-published real GDP growth from the Bureau of Economic Analysis (BEA). Training starts in 2002Q1, the first quarter covered by BEA’s vintage history. The 24 consecutive holdout quarters run from 2014Q1 through 2019Q4. The forecast cutoff is noon Eastern on day 15 of the quarter’s third month. The [predeclared design](../study/public-design.json) includes the twelve candidate series and the six exclusions. [RTDSM vintage history](https://www.philadelphiafed.org/surveys-and-data/real-time-data-research/real-time-data-set-full-time-series-history), [BEA gross domestic product](https://www.bea.gov/data/gdp/gross-domestic-product)

## Build the inputs

Run from the repository root with Python 3.11 or newer and an IANA time-zone database. Windows Python can use the `tzdata` package, installed with the application dependencies.

```sh
python scripts/download_study.py --lock
```

The command verifies and reuses cached workbooks or downloads missing ones over HTTPS without credentials, then builds `.study-data/observations.json`, `.study-data/study-config.json` and `.study-data/manifest.json`. The [source lock](../study/public-sources.lock.json) lists all eight requested URLs, download timestamps, and SHA-256 hashes. It also records the common revised snapshot month, retrieval cutoff, and expected normalized-panel hash. Keep the files in `.study-data/raw` to rebuild offline with the original retrieval timestamps.

```sh
python scripts/download_study.py --offline --lock
```

A locked build fails if cached or downloaded workbook bytes differ from the lock. A cache mismatch stops the build without downloading a replacement. If a publisher changes a workbook at its rolling URL, use a locally retained exact copy with `--offline --lock`.

To use current workbooks for a new study, choose a new directory such as `.study-data/refresh`. Refreshing overwrites raw workbooks, retrieval records and generated inputs in its output directory, so keep the locked cache in `.study-data` intact.

```sh
python scripts/download_study.py --refresh --output .study-data/refresh
python -m vintageproof.study run --panel .study-data/refresh/observations.json --config .study-data/refresh/study-config.json --output runs/refreshed
```

The refresh records a new retrieval cutoff and uses the newest fully elapsed common monthly snapshot in the refreshed archive. The study range and candidate selection come from the same design file. Choose a new run output directory for each fit. Use the locked inputs to reproduce the published claim. The data directory is gitignored. Keep the raw workbooks, normalized observations, and any bundles containing copied observations local unless you have permission to redistribute the relevant data. The repository records source URLs, fingerprints, methods and aggregate findings. The Philadelphia Fed’s site terms require permission for copyrighted materials. [Philadelphia Fed online terms](https://www.philadelphiafed.org/about-us/privacy-notice)

## Availability and target

- Each predictor observation is one reported RTDSM cell. The normalizer retains all study-period snapshots with monthly observation periods from December 2001 through December 2019, plus one newer common snapshot for the revised path. The archived November 2026 columns are the common revised snapshot for the reported run. The retrieval cutoff is December 8, 2026 at 09:31:34.005147 UTC.
- RTDSM columns identify a vintage month. The workbook documentation places collection near the middle of the month or on a report release date within the month, depending on the series. The study assigns month-end as a conservative date-only proxy. The ledger admits date-only observations at the following local midnight in `America/New_York`. For instance, the February 2014 column becomes eligible March 1 at midnight Eastern. This can intentionally exclude information already published by the historical forecast date. [Industrial production documentation](https://www.philadelphiafed.org/-/media/FRBP/Assets/Surveys-And-Data/real-time-data/data-files/documentation/doc_ip.pdf), [Monthly real consumption documentation](https://www.philadelphiafed.org/-/media/FRBP/Assets/Surveys-And-Data/real-time-data/data-files/RCONm/specific_documentation_RCONm.pdf)
- Shutdown delays are represented by the archived ragged edges. September 2013 consumption first appears in November’s snapshot and September and October housing starts first appear in December’s snapshot. The February 2019 housing snapshot still ends at December 2018. The January 2019 housing observation was first published in March. [BEA September 2013 personal income and outlays](https://www.bea.gov/news/2013/personal-income-and-outlays-september-2013), [RTDSM housing notes](https://www.philadelphiafed.org/-/media/FRBP/Assets/Surveys-And-Data/real-time-data/data-files/documentation/doc_hstarts.pdf), [Census Bureau revised release calendar](https://www.census.gov/newsroom/press-releases/2019/revised-indicator-calendar.html)
- GDP_ADV is the published seasonally adjusted annualized percent change in real GDP from the previous quarter, taken from BEA’s Advance or Initial row and dated by BEA’s release-date column. The 2018Q4 initial estimate counts as the first publication. It was released February 28, 2019 after the shutdown, so its date-only row is eligible March 1. Date-only eligibility also applies to every historical training target. Both experiment paths score against these same BEA values. [BEA vintage history workbook](https://apps.bea.gov/national/xls/gdp-gdi-vintage-history.xlsx), [BEA 2018Q4 initial estimate](https://www.bea.gov/news/2019/initial-gross-domestic-product-4th-quarter-and-annual-2018)
- The importer also compares the Philadelphia Fed’s separate first-release growth file with BEA. Seventy of 72 quarters agree within BEA’s published rounding. The exceptions are 2011Q1 and 2014Q2. Their original BEA releases publish 1.8% and 4.0%, respectively. The study consistently uses the BEA series. [Philadelphia Fed first-release files](https://www.philadelphiafed.org/surveys-and-data/real-time-data-research/first-second-third), [BEA 2011Q1 advance estimate](https://www.bea.gov/news/2011/gross-domestic-product-1st-quarter-2011-advance-estimate), [BEA 2014Q2 advance estimate](https://www.bea.gov/news/2014/gross-domestic-product-2nd-quarter-2014-advance-estimate-includes-historical-revisions)

## Coverage

The locked panel has 141,695 predictor vintage rows and all 72 first-published GDP targets. The missing counts below are for the 72 current-quarter month slots in the 24 held-out quarters after the date rule and predictor transformations. The [design](../study/public-design.json) uses month-over-month percentage changes of five levels and the level of capacity utilization. The revised path keeps the original availability mask.

- EMPLOY, IPT, PCPI and CUT each observe 24 of 72 slots. Every missing value is in month two or three of the quarter.
- HSTARTS observes 23 of 72 slots. The additional missing month-one observation occurs in 2019Q1, when the shutdown delayed January housing data.
- RCONM has no eligible current-quarter values at this cutoff. The archive’s two-month source lag and the conservative date convention leave earlier consumption history available to the models.
- Each series has all 217 monthly observations from December 2001 through December 2019 in the revised snapshot. GDP target coverage is 24 of 24 holdout quarters.

The run’s data manifest records per-series vintage row counts, coverage by quarter-month position, GDP cross-checks, and the panel hash. Workbook availability for forecasts dated after the holdout is outside this study’s extraction window.
