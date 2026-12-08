# Observation ledger and run audit

The ledger takes a JSON array of versioned observations. Each observation includes these fields.

- `series_id` identifies the series. `period` is a calendar month start such as `2020-04-01`. Quarterly series use the first month of the quarter.
- `vintage` records a reported release date, a documented conservative date proxy, or an ISO timestamp with an explicit offset. `granularity` is `date` for dates and `time` for timestamps. Use timed values when a release timestamp is independently supported. The [public study](public-data.md#availability-and-target) uses the last day of each monthly snapshot as a conservative proxy for its release date.
- `source`, offset-aware `retrieved_at`, and `payload_hash` preserve provenance. The hash is a lowercase SHA-256 digest of the source payload.
- `value` is the released finite number. Leave unobserved versions out of the input array.

`vintageproof.ledger.Index` partitions rows by `(series_id, period)` and orders versions within each partition. Each `select(series_id, period, cutoff)` does a binary search and returns the latest row available at or before the offset-aware cutoff, or `None`. A date-only observation becomes available at midnight at the start of the following day in `America/New_York`. The local calendar calculation handles daylight saving time. For the same series and period, the index rejects conflicting values with the same availability instant and granularity. For matching values at the same release, it uses the earliest retrieval and a stable provenance order. At a shared availability instant, a timed midnight release follows the preceding date-only observation and takes precedence even when their values differ. Python needs system IANA time zone data or the `tzdata` package.

## Bundle contract

Run `python -m vintageproof.audit PATH_TO_BUNDLE`. The command exits with status 0 after successful verification and status 1 on an audit failure. `vintageproof.ledger.seal` writes `manifest.json` with the SHA-256 digest of each required run file.

- `observations.json` holds the versioned input panel, including the source fingerprints.
- `config.json` declares `forecasts` as a quarter-to-cutoff map, `training_start` as a quarter start, `target_series`, the list of feature IDs and transforms, `revised_cutoff`, and model definitions keyed by ID. The revised cutoff records the availability boundary of the revised extract. Each observation supplies its own retrieval timestamp. When supplied, `bootstrap.block_quarters` is a positive integer.
- `selections.json` records `forecast`, `cutoff`, `path`, `role`, `series_id`, `period`, `vintage`, and selected `payload_hash` when supplied. The role is `feature`, `training_label`, or `target`. A row with a null vintage records a lookup with no available observation.
- `labels.json` records the first-release scoring value, series, period, and vintage for every forecast.
- `predictions.json` records one prediction per forecast, path, and model at the configured cutoff. `scores.json` records each model’s per-quarter errors and paired losses, aggregate MAE and RMSE, aggregate paired differences, and interval endpoints.
- `skipped.json` records omitted series IDs and reasons.

The verifier reconstructs the monthly feature and quarterly label lookup plan from the configuration and requires both paths to log every lookup. The plan includes the prior month for a percent-change transform. Both paths select historical GDP inputs and training labels at the forecast cutoff. The revised path substitutes the latest non-GDP feature vintage available at the revised cutoff wherever the real-time path has an observation. This preserves the original missingness pattern. First-release scoring targets come from the initial target version and are allowed ex post. A vintage failure reports the forecast, path, role, series, period, selected vintage, permitted cutoff, and expected vintage.

After verifying the observations, the audit checks prediction coverage and recomputes each point score and paired error difference from the recorded predictions and first-release targets. Each model records `intervals: null` when the holdout is at most as long as the configured bootstrap block. For longer holdouts and for bundles without bootstrap settings, the audit requires two finite, ordered endpoints for each paired difference. Recompute model fits and bootstrap intervals with `python -m vintageproof.study run --panel PATH_TO_PANEL --config PATH_TO_CONFIG --output NEW_OUTPUT_DIR`, as described in the [study instructions](model.md). Provenance can be checked against retained source payloads using the per-observation fingerprints. Retain the original manifest digest independently when attesting to a particular run.

## Recorded validation

The December 2026 validation used 24 deterministic faults, six each for future feature vintages, unavailable training labels, date-only releases used on the release date, and invalid revised selections. Each mutation was re-sealed to exercise the as-of checks. The revised cases included vintages after the revised extract, stale vintages, and filling real-time gaps. The verifier detected all 24 faults with zero false positives across three clean cases. The development fixtures and raw fault reports are retained locally.

## Index and join benchmark

The recorded benchmark ran 10,000 and 100,000 queries against the same respective numbers of shuffled, deterministic observations, with 20 versions per series-period. The measurements included observation validation and indexing in the build phase and one lookup per query in the join phase. Input generation, file I/O, downloads, and model fitting happened outside the timed phases. Every output was checked against known selections and the selected payload fingerprints were hashed in query order.

Measured on Windows 11 with an Intel Core i9-11900H at 2.50 GHz, 16 logical CPUs, and Python 3.12.14. Each size had one warm-up and 15 measured repeats. Peak memory is incremental Python allocation measured with `tracemalloc` in a separate pass after input generation. Benchmark scripts, raw results and full output hashes are retained locally.

- **10,000 rows and queries.** Join p50/p95 were 3.765/4.896 ms. Build plus join p50/p95 were 29.242/33.326 ms. Peak Python allocations were 2,288,280 bytes.
- **100,000 rows and queries.** Join p50/p95 were 44.869/61.504 ms. Build plus join p50/p95 were 542.062/625.875 ms. Peak Python allocations were 25,080,536 bytes.
