import copy
import unittest

from a_share_leader import run
from a_share_leader.cli import demo_input
from a_share_leader.hold30 import reaches_hold30, REASON
from a_share_leader.paper import simulate


class Hold30Tests(unittest.TestCase):
    def test_threshold_strict(self):
        self.assertFalse(reaches_hold30(13, 10))
        self.assertTrue(reaches_hold30(13.01, 10))
        self.assertFalse(reaches_hold30(5, 10))

    def test_no_ma_or_partial_sell_and_losses_marked(self):
        payload = demo_input()
        old = run(**payload,exit_mode="ma17")
        result = run(**payload, exit_mode="hold30")
        self.assertEqual(result["decisions"], old["decisions"])
        self.assertEqual([x for x in result["execution_log"] if x["action"] == "sell"], [])
        self.assertEqual(len(result["open_positions"]), 2)
        self.assertIsNone(result["metrics"]["win_rate_pct"])
        self.assertTrue(any(x["total_net_pnl"] < 0 for x in result["open_positions"]))

    def test_full_exit_next_open_even_when_threshold_on_limit(self):
        data=demo_input()
        baseline=run(**data,exit_mode="ma17")
        rec=next(x for x in baseline["recommendations"] if x["code"]=="605991")
        rows=copy.deepcopy(data["rows"]); dates=sorted(rows)
        first=dates.index(rec["target_session"])
        # Four successive completed sessions, the threshold first reached on
        # a +10% board. Subsequent normal opening price is lower than the close.
        previous=rows[dates[first-1]]["605991"]["close"]
        for i,(opening,closing) in enumerate(((12.0,13.31),(13.31,14.64),(14.64,16.10),(15.20,15.00))):
            rows[dates[first+i]]["605991"].update(open=opening,high=max(opening,closing),low=min(opening,closing),
                close=closing,preclose=previous,volume=100000,tradable=True)
            previous=closing
        result=simulate(rows,[rec],as_of=dates[first+3],initial_capital=50000,sleeve_count=1,exit_mode="hold30")
        buys=[e for e in result["execution_log"] if e["action"]=="buy"]
        sells=[e for e in result["execution_log"] if e["action"]=="sell"]
        self.assertEqual(len(sells),1)
        self.assertEqual(sells[0]["quantity"],buys[0]["quantity"])
        self.assertEqual(sells[0]["reason"],REASON)
        self.assertEqual(sells[0]["signal_date"],dates[first+2])
        self.assertEqual(sells[0]["date"],dates[first+3])

    def test_known_risk_still_exits(self):
        payload=demo_input()
        days=sorted(payload["pools"])
        result=run(**payload,exit_mode="hold30",risk_events=[{"signal_date":days[1],
                   "execution_day":days[2],"codes":["605991"],"detail":"示例已确认风险"}])
        self.assertTrue(any(e["action"]=="sell" and e["reason"]=="confirmed_major_negative"
                            for e in result["execution_log"]))


if __name__ == "__main__":
    unittest.main()
