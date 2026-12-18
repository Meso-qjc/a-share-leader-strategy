"""Verify the dated public research records remain usable and scoped."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from replay_archived_recommendations import recommendations


class HistoricalReplayArchiveTests(unittest.TestCase):
    def test_calendar_and_recommendation_time_evidence(self):
        archive = ROOT / "data/historical-replay"
        records = json.loads((archive / "recommendations.json").read_text())
        calendar = json.loads((archive / "calendar.json").read_text())
        manifest = json.loads((archive / "manifest.json").read_text())
        decisions = records["decisions"]
        self.assertEqual([row["trade_date"] for row in decisions],
                         [day for day in calendar if day >= records["signal_start"]])
        self.assertEqual(sum(len(row["conditional_candidates"] or []) for row in decisions),
                         manifest["candidate_count"])
        self.assertEqual([row["trade_date"] for row in decisions if row["conditional_candidates"] is None],
                         manifest["missing_report_days"])
        actual, excludes = recommendations(records, records["as_of"], False)
        legacy, legacy_excludes = recommendations(records, records["as_of"], True)
        self.assertEqual([row["id"] for row in actual], [row["id"] for row in legacy])
        self.assertEqual(len(excludes), 6)
        self.assertEqual(len(legacy_excludes), 0)
        self.assertEqual(len(actual), len({row["id"] for row in actual}))
        self.assertGreater(sum(row["publication_too_late"] for row in actual),
                           sum(row["publication_too_late"] for row in legacy))

    def test_public_topic_archive_contains_only_aggregate_metrics(self):
        path = ROOT / "data/historical-replay/topic-audits.json"
        for day in json.loads(path.read_text())["days"]:
            for pool in day["pool_summaries"]:
                self.assertTrue(all(value is None or type(value) in (int, float)
                                    for key, value in pool.items() if key != "name"))
