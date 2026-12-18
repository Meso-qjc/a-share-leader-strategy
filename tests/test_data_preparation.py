"""Regression tests for the public data preparation workflow."""
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import prepare_replay_input as prepare
from a_share_leader import run
from a_share_leader.cli import demo_input


def snapshot(day, codes):
    return {"date": day, "captured_at": day + "T16:00:00+08:00",
            "sectors": {"合成题材": {"node": "test", "codes": codes,
                         "complete": True, "source_member_count": len(codes),
                         "duplicate_count": 0, "pages": [{"page": 1, "rows": len(codes)}]}}}


class DataPreparationTests(unittest.TestCase):
    def test_local_archive_exports_directly_runnable_input(self):
        raw = demo_input()
        days = sorted(raw["rows"])
        codes = list(raw["rows"][days[0]])
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            research = root / "output/leader/research"
            for day, bars in raw["rows"].items():
                stamp = int(dt.datetime.fromisoformat(day + "T15:30:00+08:00").timestamp())
                values = [{"code": code, "price": row["close"], "previous_close": row["preclose"],
                           "timestamp": stamp, **row} for code, row in bars.items()]
                prepare.write(research / (day + "-raw-close.json"), {"trade_date": day, "stocks": values})
                if day in raw["pools"]:
                    prepare.write(research / (day + "-concept-members-verified.json"), snapshot(day, codes))
            start = min(raw["pools"])
            checks = {day: {"合成题材": {"verified_codes": codes, "published_at": day + "T16:10:00+08:00"}}
                      for day in raw["pools"]}
            prepare.write(root / "checks.json", {"checks": checks})
            prepare.write(root / "calendar.json", days)
            prepare.build(prepare.argparse.Namespace(archive=root, snapshots=None, checks=root / "checks.json",
                          themes=None, start=days[0], end=days[-1], signal_start=start,
                          calendar=root / "calendar.json", cache=root / "cache", output=root / "input.json"))
            actual = run(**prepare.load(root / "input.json"))
            expected = run(**raw)
            self.assertEqual(actual["execution_log"], expected["execution_log"])
            self.assertEqual(actual["total_assets"], expected["total_assets"])
            self.assertEqual(prepare.load(root / "input.meta.json")["calendar_verified"], True)

    def test_conflicting_revision_and_wrong_capture_date(self):
        with tempfile.TemporaryDirectory() as root:
            p = Path(root)
            day = "2024-07-02"
            prepare.write(p / (day + "-concept-members-verified.json"), snapshot(day, ["605991", "301991", "605992"]))
            prepare.write(p / (day + "-concept-members-verified-new.json"), snapshot(day, ["605991", "301991", "605993"]))
            late = snapshot("2024-07-03", ["605991", "301991", "605992"])
            late["captured_at"] = "2024-07-04T16:00:00+08:00"
            prepare.write(p / "2024-07-03-concept-members-verified.json", late)
            legacy = snapshot("2024-07-04", ["605991", "301991", "605992"])
            legacy.pop("captured_at")
            prepare.write(p / "2024-07-04-concept-members-verified.json", legacy)
            data = prepare.read_pools(p, day, "2024-07-04", None)
            self.assertFalse(data[day][0]["complete"])
            self.assertNotIn("2024-07-03", data)
            self.assertNotIn("2024-07-04", data)

    def test_bulk_and_price_validation(self):
        r = {"date": "2024-07-02", "code": "sh.605991", "adjustflag": "3",
             "isST": "0", "tradestatus": "1", "open": "10", "high": "11",
             "low": "9.9", "close": "11", "preclose": "10", "volume": "42"}
        data = {"date": r["date"], "bars": [r], "names": {"605991": "样例甲"}}
        prepare.validate_bulk(data, r["date"])
        self.assertEqual(prepare.bulk_row(r, data["names"])["volume"], 42)
        self.assertIsNone(prepare.bulk_row(dict(r, adjustflag="2"), data["names"]))
        self.assertIsNone(prepare.bulk_row(dict(r, high="10"), data["names"]))
        with self.assertRaises(ValueError):
            prepare.validate_bulk(dict(data, bars=[r, r]), r["date"])

    def test_verification_is_limited_to_dated_member_list(self):
        day = "2024-07-02"
        pool = {"name": "合成题材", "members": ["605991", "301991", "605992"], "verified_codes": [],
                "captured_at": day + "T16:00:00+08:00"}
        checks = {day: {"合成题材": {"verified_codes": ["605991", "301991"],
                   "published_at": day + "T16:10:00+08:00"}}}
        prepare.apply_checks({day: [pool]}, checks)
        self.assertEqual(pool["verified_codes"], ["301991", "605991"])
        checks[day]["合成题材"]["verified_codes"].append("605993")
        with self.assertRaises(ValueError):
            prepare.apply_checks({day: [pool]}, checks)


if __name__ == "__main__":
    unittest.main()
