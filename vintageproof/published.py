"""Check a published claim's design, losses and intervals without source data."""

import argparse
import json
from pathlib import Path
import re

import numpy as np

from .claim import differences
from .study import Design, MODELS, month_key
from .study_scores import BOOTSTRAP, _losses, _paired_metrics


ROOT = Path(__file__).resolve().parents[1]


def check(condition, message):
    if not condition:
        raise ValueError(message)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, default=ROOT / "study" / "claim.json",
                        help="published claim JSON (default: the repository's GDP claim)")
    parser.add_argument("--design", type=Path, default=ROOT / "study" / "public-design.json",
                        help="study design JSON")
    parser.add_argument("--lock", type=Path, default=ROOT / "study" / "public-sources.lock.json",
                        help="source lock supplying the revised cutoff")
    options = parser.parse_args(argv)

    def read(path):
        return json.loads(path.read_text(encoding="utf-8"))

    claim = read(options.reference)
    source_lock = read(options.lock)
    design = Design.from_config({**read(options.design), "revised_cutoff": source_lock["revised_cutoff"]})
    forecasts = {month_key(quarter): cutoff for quarter, cutoff in design.forecasts.items()}
    check(claim["claim_version"] == 1, "Unsupported published claim version")
    check(claim["forecasts"] == forecasts, "Published cutoffs differ from the design")
    check(claim["revised_cutoff"] == source_lock["revised_cutoff"], "Revised cutoff differs from the source lock")
    check(claim["models"] == MODELS, "Published model specifications differ from production")
    check(claim["bootstrap"] == BOOTSTRAP, "Published bootstrap settings differ from production")
    check(set(claim["results"]) == set(MODELS), "Published model coverage differs")
    for field in ("inputs_sha256", "selections_sha256", "labels_sha256"):
        check(re.fullmatch(r"[0-9a-f]{64}", claim[field]) is not None, f"Invalid {field}")

    settings = claim["bootstrap"]
    n = len(forecasts)
    block = min(n, settings["block_quarters"])
    rng = np.random.default_rng(settings["seed"])
    starts = rng.integers(0, n, size=(settings["draws"], (n + block - 1) // block))
    draws = ((starts[:, :, None] + np.arange(block)) % n).reshape(len(starts), -1)[:, :n]
    tail = (1 - settings["confidence"]) / 2
    for model, published in claim["results"].items():
        quarterly = published["quarterly_errors"]
        check(set(quarterly) == set(forecasts), f"{model}: incomplete quarterly errors")
        errors = np.asarray([quarterly[quarter] for quarter in forecasts], dtype=float)
        check(errors.shape == (n, 2) and np.isfinite(errors).all(), f"{model}: invalid quarterly errors")
        realtime, revised = errors.T
        paired = _paired_metrics(realtime, revised)
        resampled = _paired_metrics(realtime[draws], revised[draws])
        computed = {
            "realtime": _losses(realtime),
            "revised": _losses(revised),
            "paired": {key: float(value) for key, value in paired.items()},
            "intervals": {
                key: np.quantile(values, [tail, 1 - tail]).tolist()
                for key, values in resampled.items()
            } if n > block else None,
        }
        expected = {key: published[key] for key in computed}
        failures = list(differences(expected, computed, model))
        check(not failures, "Published losses or intervals differ: " + ", ".join(failures))
    check(all(pair[0] == pair[1] for pair in claim["results"]["ar"]["quarterly_errors"].values()),
          "The AR control differs between vintage policies")
    print(f"Verified public claim consistency for {n} quarters and {len(MODELS)} models")
    print("Source bytes, vintage selections and model fits require the separately retained study bundle.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(f"Public claim verification failed: {error}") from None
