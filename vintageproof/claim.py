"""Compare a verified GDP run to a published, machine-readable study claim."""

import argparse
import json
import math
from pathlib import Path

from .audit import verify


def summarize(directory):
    errors = verify(directory)
    if errors:
        raise ValueError("\n".join(errors))

    def read(name):
        return json.loads((directory / f"{name}.json").read_text(encoding="utf-8"))

    manifest = read("manifest")["files"]
    config, scores = read("config"), read("scores")
    results = {}
    for model, result in scores["models"].items():
        results[model] = {
            key: result[key] for key in ("realtime", "revised", "paired", "intervals")
        }
        results[model]["quarterly_errors"] = {
            row["forecast"]: [row["realtime_error_pp"], row["revised_error_pp"]]
            for row in result["per_quarter"]
        }
    return {
        "claim_version": 1,
        "inputs_sha256": manifest["observations.json"],
        "selections_sha256": manifest["selections.json"],
        "labels_sha256": manifest["labels.json"],
        "forecasts": config["forecasts"],
        "revised_cutoff": config["revised_cutoff"],
        "models": config["models"],
        "bootstrap": config["bootstrap"],
        "results": results,
    }


def differences(expected, actual, field="claim"):
    if type(expected) is not type(actual):
        yield field
    elif isinstance(expected, dict):
        for key in sorted(expected.keys() | actual.keys()):
            if key in expected and key in actual:
                yield from differences(expected[key], actual[key], f"{field}.{key}")
            else:
                yield f"{field}.{key}"
    elif isinstance(expected, list):
        if len(expected) == len(actual):
            for i, (left, right) in enumerate(zip(expected, actual)):
                yield from differences(left, right, f"{field}[{i}]")
        else:
            yield field
    elif isinstance(expected, float):
        if not math.isclose(expected, actual, rel_tol=0, abs_tol=1e-8):
            yield field
    elif expected != actual:
        yield field


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--reference", type=Path, help="compare against this JSON claim")
    args = parser.parse_args(argv)
    try:
        claim = summarize(args.bundle)
        if args.reference:
            reference = json.loads(args.reference.read_text(encoding="utf-8"))
            failures = list(differences(reference, claim))
            if failures:
                raise ValueError("Claim differs at " + ", ".join(failures[:10]))
            print(f"Verified the published claim for {len(claim['forecasts'])} quarters")
        else:
            print(json.dumps(claim, indent=2, sort_keys=True, allow_nan=False))
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
