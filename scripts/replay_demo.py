"""Run the offline study twice and require identical audited output files."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="vintageproof-") as working:
        manifests = []
        for name in ("original", "replay"):
            bundle = Path(working) / name
            subprocess.run(
                [sys.executable, "-m", "vintageproof.study", "demo", "--output", str(bundle)],
                cwd=root,
                check=True,
            )
            subprocess.run(
                [sys.executable, "-m", "vintageproof.audit", str(bundle)],
                cwd=root,
                check=True,
            )
            manifests.append(json.loads((bundle / "manifest.json").read_text(encoding="utf-8")))
        if manifests[0] != manifests[1]:
            first, second = (manifest["files"] for manifest in manifests)
            changed = sorted(k for k in first.keys() | second.keys() if first.get(k) != second.get(k))
            raise SystemExit(f"Replay differs in manifest metadata or files {changed}")
        canonical = json.dumps(manifests[0], sort_keys=True, separators=(",", ":")).encode()
        print(f"Reproduced {len(manifests[0]['files'])} audited files")
        print(f"Canonical manifest SHA-256 {hashlib.sha256(canonical).hexdigest()}")


if __name__ == "__main__":
    main()
