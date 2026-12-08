"""Regression tests for paired support, sealed output, and forecast conditioning."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import pandas as pd

from vintageproof.ledger import Index, fingerprint
from vintageproof.study import Design, Snapshot, run
from vintageproof.study_factor import forecast_factor
from vintageproof.study_fixture import demo_panel


class StudyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.observations, cls.config = demo_panel()

    def test_paths_share_support_and_keep_vintage_boundary(self):
        design = Design.from_config(self.config)
        snapshot = Snapshot(Index(self.observations), design, next(iter(design.forecasts)))
        monthly = snapshot.monthly()
        self.assertEqual(snapshot.cutoff, "2014-03-15T12:00:00-04:00")
        self.assertTrue(monthly["realtime"].notna().equals(monthly["revised"].notna()))
        february = pd.Period("2014-02", freq="M")
        for path in monthly.values():
            self.assertTrue(pd.isna(path.loc[february, "DEMO_SALES"]))
            self.assertFalse(pd.isna(path.loc[february, "DEMO_JOBS"]))
        self.assertNotEqual(monthly["realtime"].loc[february, "DEMO_JOBS"],
                            monthly["revised"].loc[february, "DEMO_JOBS"])
        rows = {
            (row["path"], row["series_id"], row["period"]): row
            for row in snapshot.selections
        }
        self.assertIsNone(rows["revised", "DEMO_SALES", "2014-02-01"]["vintage"])
        self.assertEqual(rows["revised", "DEMO_JOBS", "2014-02-01"]["vintage"], "2024-12-31")
        self.assertEqual(rows["realtime", "DEMO_JOBS", "2014-02-01"]["vintage"], "2014-03-08")
        self.assertIn(("realtime", "DEMO_JOBS", "1999-12-01"), rows)

    def test_released_training_labels_and_quarterly_filter(self):
        design = Design.from_config(self.config)
        snapshot = Snapshot(Index(self.observations), design, next(iter(design.forecasts)))
        training = snapshot.labels()
        self.assertTrue(pd.isna(training.iloc[-1]))
        self.assertFalse(pd.isna(training.iloc[-2]))
        self.assertEqual(snapshot.target()["vintage"], "2014-04-28T12:30:00+00:00")
        inputs = snapshot.monthly()["realtime"]
        estimate, fit = forecast_factor(training, inputs)
        updated = inputs.copy()
        updated.loc[pd.Period("2014-02", freq="M"), "DEMO_JOBS"] += 1
        changed, other_fit = forecast_factor(training, updated)
        self.assertEqual(fit, other_fit)
        self.assertEqual(fit["training_months"], 14 * 12)
        self.assertGreater(abs(changed - estimate), 1e-4)

    def test_bundle_fingerprints_pairing_and_existing_output(self):
        config = {**self.config, "holdout_end": "2015Q1"}
        with TemporaryDirectory() as tmp:
            output = Path(tmp) / "bundle"
            scores = run(self.observations, config, output)
            self.assertEqual(scores["quarters"], 5)
            self.assertEqual(scores["models"]["ar"]["paired"]["mae_difference_pp"], 0)
            self.assertEqual(scores["models"]["ar"]["intervals"]["mae_difference_pp"], [0, 0])
            for model in scores["models"].values():
                expected = np.mean([row["absolute_loss_difference_pp"] for row in model["per_quarter"]])
                self.assertAlmostEqual(model["paired"]["mae_difference_pp"], expected)
                self.assertEqual(len(model["intervals"]["rmse_difference_pp"]), 2)
            manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
            for file in output.iterdir():
                if file.name != "manifest.json":
                    self.assertEqual(manifest["files"][file.name], fingerprint(file))
            with self.assertRaisesRegex(ValueError, "Output path already exists"):
                run(self.observations, config, output)
            broken = deepcopy(self.observations)
            labels = [row for row in broken if row["series_id"] == "GDP_ADV"]
            labels[-1]["period"] = labels[0]["period"]
            with self.assertRaisesRegex(ValueError, "one first-release"):
                run(broken, config, Path(tmp) / "failed")
            self.assertFalse((Path(tmp) / "failed").exists())


if __name__ == "__main__":
    unittest.main()
