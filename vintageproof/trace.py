"""Print a verified forecast and trace its selected input versions to source payloads."""

import argparse
from collections import defaultdict
import json
from pathlib import Path

from .audit import verify


def trace(bundle, forecast, series=None, period=None):
    errors = verify(bundle)
    if errors:
        raise ValueError("\n".join(errors))

    def read(name):
        return json.loads((bundle / f"{name}.json").read_text(encoding="utf-8"))

    config = read("config")
    if forecast not in config["forecasts"]:
        raise ValueError(f"No forecast for {forecast}")
    evidence = defaultdict(list)
    for row in read("observations"):
        key = (row["series_id"], row["period"], row["vintage"])
        evidence[key].append(row)

    selections = []
    for row in read("selections"):
        if row["forecast"] != forecast:
            continue
        if series and row["series_id"] != series:
            continue
        if period and row["period"] != period:
            continue
        key = (row["series_id"], row["period"], row["vintage"])
        sources = evidence.get(key, [])
        if row.get("payload_hash"):
            sources = [source for source in sources if source["payload_hash"] == row["payload_hash"]]
        selections.append({**row, "source_versions": sources})
    if not selections:
        raise ValueError("No selections match these filters")
    return {
        "forecast": forecast,
        "cutoff": config["forecasts"][forecast],
        "revised_cutoff": config["revised_cutoff"],
        "predictions": [row for row in read("predictions") if row["forecast"] == forecast],
        "outcome": next(row for row in read("labels") if row["forecast"] == forecast),
        "selections": selections,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("forecast", help="quarter start, e.g. 2019-10-01")
    parser.add_argument("--series", help="show only this series' selections")
    parser.add_argument("--period", help="show only this observation period")
    args = parser.parse_args(argv)
    try:
        result = trace(args.bundle, args.forecast, args.series, args.period)
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
