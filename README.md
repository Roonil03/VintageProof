# VintageProof

VintageProof audits which version of each economic observation a forecaster could use. The included US GDP study asks how much measured nowcast error changes when revised monthly inputs replace the values available on the forecast date. Both paths use the same release mask, model specifications, forecast dates and first-release GDP outcomes.

## Reproduce the GDP study

Use Python 3.12. Install the study dependencies once in a virtual environment.

```shell
python -m pip install -r requirements-model.txt
```

Run from the repository root. The [public-data instructions](docs/public-data.md) explain locked downloads, offline replay from retained bytes and private source-file storage. Use a new output directory for each study run.

```shell
python scripts/download_study.py --lock
python -m vintageproof.study run --panel .study-data/observations.json --config .study-data/study-config.json --output runs/public
python -m vintageproof.claim runs/public --reference study/claim.json
```

The claim command audits the bundle and compares it with the published fingerprints, cutoffs, model settings, quarter-by-quarter errors and aggregate results. It exits with a failure if the evidence or claim differs. Inspect one forecast's predictions and input lineage with:

```shell
python -m vintageproof.trace runs/public 2019-10-01
```

The trace includes the selected vintage, source, observation value, retrieval time and source payload hash. A null selection records an unavailable observation. [Technical report](docs/report.md) · [All 24 quarters](docs/quarters.md)

## Use your own panel and investigate revisions

The model command accepts your own JSON observation panel and study configuration. [Observation schema and audit](docs/ledger.md) · [Model specification](docs/model.md) · [Public sources and comparable tools](docs/sources.md)

[Revision attribution and forecast-cutoff experiments](docs/experiments.md) use the same retained source panel. [Project context](text-context.md) describes the repository and its main workflows.

## CI and license

```shell
python -m vintageproof.published
```

CI compiles the production modules, checks command interfaces, and recomputes public aggregate losses and bootstrap intervals from the committed quarterly errors. It also checks the published cutoffs, model settings and bootstrap configuration. These checks need no source workbooks or credentials; reproducing model fits and vintage selections requires the separately retained data and run bundle. Public claim comparisons accept numerical differences up to 0.00000001 in reported metrics and compare fingerprints exactly.

VintageProof's original code is MIT-licensed. Source workbooks retain their providers' terms. [License](LICENSE)
