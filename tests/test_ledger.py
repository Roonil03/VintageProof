from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from benchmarks.seeded_faults import APRIL, make_fixture, observation, run, write_bundle
from vintageproof.audit import main, verify
from vintageproof.ledger import Index, seal


class IndexTests(unittest.TestCase):
    def test_date_only_availability_across_dst(self):
        cases = [
            ("2020-03-08", "2020-03-09T03:59:59+00:00", "2020-03-09T04:00:00+00:00"),
            ("2020-11-01", "2020-11-02T04:59:59+00:00", "2020-11-02T05:00:00+00:00"),
        ]
        for vintage, before, at in cases:
            with self.subTest(vintage=vintage):
                row = observation("X", "2020-01-01", vintage, 1)
                index = Index([row])
                self.assertIsNone(index.select("X", "2020-01-01", before))
                self.assertEqual(row, index.select("X", "2020-01-01", at))

    def test_latest_timed_release_wins_at_same_midnight(self):
        date_only = observation("X", "2020-01-01", "2020-11-01", 1)
        timed = observation("X", "2020-01-01", "2020-11-02T00:00:00-05:00", 2)
        index = Index([timed, date_only])
        self.assertEqual(date_only, index.first("X", "2020-01-01"))
        self.assertEqual(timed, index.select("X", "2020-01-01", "2020-11-02T05:00:00+00:00"))
        self.assertIsNone(index.select("Y", "2020-01-01", "2020-11-02T05:00:00+00:00"))

    def test_equal_versions_deduplicate_with_stable_provenance(self):
        first = observation("X", "2020-01-01", "2020-11-01", 1)
        second = {**first, "retrieved_at": "2021-04-01T00:00:00+00:00"}
        for rows in ([first, second], [second, first]):
            self.assertEqual(first, Index(rows).first("X", "2020-01-01"))
        with self.assertRaisesRegex(ValueError, "conflicting values for X 2020-01-01"):
            Index([first, {**second, "value": 2}])

    def test_malformed_periods_hashes_and_timestamps_are_rejected(self):
        row = observation("X", "2020-01-01", "2020-11-01", 1)
        for changed in ({"period": "2020-01-02"}, {"payload_hash": "unknown"}, {"value": float("nan")}):
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, "invalid observation row 1"):
                Index([{**row, **changed}])
        index = Index([row])
        with self.assertRaisesRegex(ValueError, "offset-aware"):
            index.select("X", "2020-01-01", "2020-11-02T05:00:00")


class AuditTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name)
        self.fixture = make_fixture()

    def test_seeded_and_clean_detection(self):
        result = run()
        self.assertEqual(result["fault_count"], 24)
        self.assertEqual(result["faults_detected"], 24)
        self.assertEqual(result["clean_count"], 3)
        self.assertEqual(result["clean_false_positives"], 0)

    def test_changed_bytes_fail_fingerprint_after_valid_run(self):
        write_bundle(self.path, self.fixture)
        self.assertEqual(main([str(self.path)]), 0)
        selected = self.path / "selections.json"
        selected.write_bytes(selected.read_bytes() + b" ")
        self.assertEqual(verify(self.path), ["selections.json: SHA-256 does not match manifest"])

    def test_missing_and_duplicate_selections_are_detected_after_reseal(self):
        self.fixture["selections"].append(deepcopy(self.fixture["selections"][0]))
        self.fixture["selections"] = [
            row for row in self.fixture["selections"] if not (
                row["forecast"] == APRIL and row["role"] == "feature" and row["series_id"] == "EMP"
            )
        ]
        write_bundle(self.path, self.fixture)
        errors = verify(self.path)
        self.assertTrue(any("duplicate selection" in error for error in errors))
        self.assertEqual(sum("required selection is missing" in error for error in errors), 14)

    def test_label_value_and_selected_payload_must_match_ledger(self):
        self.fixture["labels"][0]["value"] = 900
        self.fixture["selections"][0]["payload_hash"] = self.fixture["observations"][0]["payload_hash"]
        write_bundle(self.path, self.fixture)
        errors = verify(self.path)
        self.assertTrue(any("label does not match the first-release target" in error for error in errors))
        self.assertTrue(any("selected payload_hash does not match" in error for error in errors))

    def test_duplicate_json_fields_fail_after_reseal(self):
        write_bundle(self.path, self.fixture)
        config = self.path / "config.json"
        config_json = json.dumps(self.fixture["config"])
        config.write_text('{"forecasts": {}, ' + config_json[1:], encoding="utf-8")
        seal(self.path)
        self.assertEqual(verify(self.path), ["config.json: duplicate JSON key 'forecasts'"])

    def test_score_arithmetic_is_recomputed_after_reseal(self):
        scores = self.fixture["scores"]["models"]["ar"]
        scores["per_quarter"][0]["absolute_loss_difference_pp"] *= -1
        scores["revised"]["mae_pp"] += 1
        scores["realtime"]["rmse_pp"] -= 1
        scores["paired"]["mse_difference_pp2"] = 0
        write_bundle(self.path, self.fixture)
        errors = verify(self.path)
        self.assertEqual(len(errors), 4)
        for field in ("absolute_loss_difference_pp", "mae_pp", "rmse_pp", "mse_difference_pp2"):
            self.assertTrue(any(field in error for error in errors))

    def test_null_intervals_when_holdout_does_not_exceed_bootstrap_block(self):
        scores = self.fixture["scores"]["models"]["ar"]
        intervals = scores["intervals"]
        for block_quarters in (2, 4):
            with self.subTest(block_quarters=block_quarters):
                self.fixture["config"]["bootstrap"] = {"block_quarters": block_quarters}
                scores["intervals"] = None
                write_bundle(self.path, self.fixture)
                self.assertEqual(verify(self.path), [])

                scores["intervals"] = intervals
                write_bundle(self.path, self.fixture)
                errors = verify(self.path)
                self.assertEqual(len(errors), 1)
                self.assertIn("intervals must be null", errors[0])

    def test_intervals_must_have_ordered_finite_endpoints_for_each_paired_metric(self):
        self.fixture["config"]["bootstrap"] = {"block_quarters": 1}
        scores = self.fixture["scores"]["models"]["ar"]
        intervals = scores["intervals"]
        write_bundle(self.path, self.fixture)
        self.assertEqual(verify(self.path), [])

        for invalid, error in (
            (None, "expected an object"),
            ([], "expected an object"),
            ({**intervals, "mae_difference_pp": [1, -1]}, "invalid interval for mae_difference_pp"),
            ({**intervals, "rmse_difference_pp": [0, "inf"]}, "invalid interval for rmse_difference_pp"),
            ({key: value for key, value in intervals.items() if key != "mse_difference_pp2"},
             "invalid interval for mse_difference_pp2"),
        ):
            with self.subTest(invalid=invalid):
                scores["intervals"] = invalid
                write_bundle(self.path, self.fixture)
                errors = verify(self.path)
                self.assertEqual(len(errors), 1)
                self.assertIn(error, errors[0])

    def test_bootstrap_block_length_must_be_a_positive_integer(self):
        for bootstrap in (None, {}, {"block_quarters": 0}, {"block_quarters": True}, {"block_quarters": 1.5}):
            with self.subTest(bootstrap=bootstrap):
                self.fixture["config"]["bootstrap"] = bootstrap
                write_bundle(self.path, self.fixture)
                self.assertEqual(verify(self.path), ["config.json bootstrap.block_quarters must be a positive integer"])


if __name__ == "__main__":
    unittest.main()
