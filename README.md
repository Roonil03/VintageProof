# VintageProof

VintageProof audits which version of each economic observation a forecaster could use. The included US GDP study asks how much measured nowcast error changes when revised monthly inputs replace the values available on the forecast date. Both paths use the same release mask, model specifications, forecast dates and first-release GDP outcomes.

## Run the offline demo

Use Python 3.12. Install the study dependencies once in a virtual environment.

```shell
python -m pip install -r requirements-model.txt
```

From the repository root, this command creates a run bundle from the deterministic synthetic panel. Use a new output directory for each run.

```shell
python -m vintageproof.study demo --output runs/demo
```

Check the bundle and inspect one forecast's predictions and input lineage.

```shell
python -m vintageproof.audit runs/demo
python -m vintageproof.trace runs/demo 2019-10-01
```

The trace includes the selected vintage, source, observation value, retrieval time and source payload hash. A null selection records an unavailable observation. The synthetic panel exercises the software. The economic findings come from the separate public-data study.

## Reproduce the GDP study

The public-data instructions cover fetching the original workbooks, replaying cached bytes and retaining private source files. The model command also accepts your own JSON observation panel and study configuration. [Public data](docs/public-data.md) · [Model specification](docs/model.md)

```shell
python -m vintageproof.study run --panel .study-data/observations.json --config .study-data/study-config.json --output runs/public
python -m vintageproof.claim runs/public --reference study/claim.json
```

The second command verifies the bundle and compares it with the published fingerprint, cutoffs, model settings, quarter-by-quarter errors and aggregate results. It exits with a failure if the evidence or claim differs. [Technical report](docs/report.md) · [Public sources and comparable tools](docs/sources.md)

## CI and license

```shell
python -m unittest discover -s tests -v
python scripts/replay_demo.py
```

CI runs the synthetic study twice, independently audits each run, and compares the sealed files. A byte-for-byte match applies to reruns in the same software environment. The public comparison accepts numerical differences up to 0.00000001 in reported metrics and compares input and selection fingerprints exactly.

VintageProof's original code and fixture are MIT-licensed. Source workbooks retain their providers' terms. [License](LICENSE)
