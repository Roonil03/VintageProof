"""Run or independently replay the revision attribution and monthly cutoff studies."""

import argparse
import json
import math
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from .audit import _decode
from .ledger import fingerprint
from .study import MODELS


PROTOCOL = Path(__file__).resolve().parents[1] / "study" / "replay-design.json"
EXPERIMENTS = ("attribution", "cutoffs")
INPUTS = ("observations", "config", "protocol")


def read_json(path):
    return _decode(path.read_bytes())


def write_json(path, value):
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, allow_nan=False, separators=(",", ":"))
        stream.write("\n")


def compute(kind, observations, config, protocol):
    if protocol != read_json(PROTOCOL):
        raise ValueError("Bundle protocol differs from the predeclared study design")
    if kind == "attribution":
        from .attribution import compute as calculate
    elif kind == "cutoffs":
        from .cutoffs import compute as calculate
    else:
        raise ValueError(f"Unknown experiment: {kind!r}")
    return calculate(observations, config, protocol)


def run(kind, panel, config, output):
    if output.exists():
        raise ValueError(f"Choose a new output directory: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix=".experiment-") as tmp:
        stage = Path(tmp) / "bundle"
        stage.mkdir()
        for source, name in zip((panel, config, PROTOCOL), INPUTS, strict=True):
            copyfile(source, stage / f"{name}.json")
        results = compute(kind, *(read_json(stage / f"{name}.json") for name in INPUTS))
        for name, value in results.items():
            write_json(stage / f"{name}.json", value)
        files = {path.name: fingerprint(path) for path in sorted(stage.iterdir())}
        write_json(stage / "manifest.json", {
            "version": 1, "experiment": kind, "models": MODELS, "files": files,
        })
        stage.rename(output)


def compare(expected, actual, location):
    """Allow only roundoff in floating point results. Check counts and identifiers exactly."""
    if type(expected) is not type(actual):
        raise ValueError(f"Replay differs at {location}")
    if isinstance(expected, dict):
        if expected.keys() != actual.keys():
            raise ValueError(f"Replay keys differ at {location}")
        for key, value in expected.items():
            compare(value, actual[key], f"{location}.{key}")
    elif isinstance(expected, list):
        if len(expected) != len(actual):
            raise ValueError(f"Replay row count differs at {location}")
        for i, (left, right) in enumerate(zip(expected, actual, strict=True)):
            compare(left, right, f"{location}[{i}]")
    elif isinstance(expected, float):
        if not math.isclose(expected, actual, rel_tol=0, abs_tol=1e-8):
            raise ValueError(f"Replay differs at {location}")
    elif expected != actual:
        raise ValueError(f"Replay differs at {location}")


def verify(directory, manifest_sha256=None):
    manifest_path = directory / "manifest.json"
    if manifest_sha256 is not None and fingerprint(manifest_path) != manifest_sha256:
        raise ValueError("Manifest differs from the supplied SHA-256 digest")
    manifest = read_json(manifest_path)
    kind = manifest["experiment"]
    if type(manifest["version"]) is not int or manifest["version"] != 1 or kind not in EXPERIMENTS:
        raise ValueError("Unsupported experiment manifest or model specification")
    compare(MODELS, manifest["models"], "models")
    files = {path.name: path for path in directory.iterdir() if path.name != "manifest.json"}
    if files.keys() != manifest["files"].keys():
        raise ValueError("Bundle contents differ from the manifest")
    for name, path in files.items():
        if not path.is_file() or fingerprint(path) != manifest["files"][name]:
            raise ValueError(f"Fingerprint mismatch for {name}")
    results = compute(kind, *(read_json(directory / f"{name}.json") for name in INPUTS))
    if files.keys() != {f"{name}.json" for name in (*INPUTS, *results)}:
        raise ValueError("Bundle has missing or unexpected study files")
    for name, value in results.items():
        compare(value, read_json(files[f"{name}.json"]), name)
    return kind


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for kind in EXPERIMENTS:
        runner = commands.add_parser(kind)
        runner.add_argument("--panel", type=Path, required=True)
        runner.add_argument("--config", type=Path, required=True)
        runner.add_argument("--output", type=Path, required=True)
    verifier = commands.add_parser("verify")
    verifier.add_argument("bundle", type=Path)
    verifier.add_argument("--manifest-sha256", help="compare against a separately retained manifest digest")
    args = parser.parse_args(argv)
    try:
        if args.command == "verify":
            kind = verify(args.bundle, args.manifest_sha256)
            print(f"Verified {kind} by checking file hashes and repeating the study")
        else:
            run(args.command, args.panel, args.config, args.output)
            print(f"Wrote {args.command} bundle to {args.output}")
            print(f"Manifest SHA-256 {fingerprint(args.output / 'manifest.json')}")
    except (OSError, ValueError, TypeError, KeyError) as error:
        parser.exit(1, f"Experiment failed: {error}\n")


if __name__ == "__main__":
    main()
