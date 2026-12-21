import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from a_share_leader.cli import main


class DemoTests(unittest.TestCase):
    def invoke(self, *args):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            self.assertEqual(main(args), 0)
        return stream.getvalue()

    def test_replay_from_exported_example(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "example.json"
            source.write_text(self.invoke("--example"), encoding="utf-8")
            data = json.loads(self.invoke("--input", str(source), "--exit-mode", "ma17", "--json"))
        self.assertEqual(data, json.loads(self.invoke("--exit-mode", "ma17", "--json")))
        fills = data["execution_log"]
        self.assertEqual({e["date"] for e in fills if e["action"] == "buy"}, {"2024-07-03"})
        self.assertEqual(
            [(e["date"], e["quantity"], e["reason"]) for e in fills if e["action"] == "sell"],
            [("2024-07-05", 1000, "profit_partial"),
             ("2024-07-09", 3100, "theme_weakness_breaks_prior_low"),
             ("2024-07-10", 3400, "ma17_two_closes")],
        )
        self.assertEqual([e["code"] for e in data["unfilled_recommendations"]], ["605992"])
        self.assertEqual(data["cash"], 86078.00)
        self.assertEqual(data["total_assets"], data["cash"])
        self.assertEqual(data["open_positions"], [])

    def test_statistics_count_round_trips_and_mark_open_positions(self):
        data = json.loads(self.invoke("--exit-mode", "ma17", "--json"))
        metrics = data["metrics"]
        self.assertEqual((metrics["wins"], metrics["closed"], metrics["win_rate_pct"]), (1, 2, 50))
        values = [data["initial_capital"]] + [x["equity"] for x in data["equity"]]
        worst = min(val / max(values[:i + 1]) - 1 for i, val in enumerate(values))
        self.assertAlmostEqual(metrics["max_drawdown_pct"], 100 * worst)

    def test_no_win_rate_until_exit_is_complete(self):
        from a_share_leader import run
        from a_share_leader.cli import demo_input
        data = demo_input()
        for key in ("rows", "pools"):
            data[key] = {d: r for d, r in data[key].items() if d <= "2024-07-05"}
        account = run(**data, exit_mode="ma17")
        self.assertTrue(any(e["action"] == "sell" for e in account["execution_log"]))
        self.assertIsNone(account["metrics"]["win_rate_pct"])
        self.assertEqual(account["metrics"]["closed"], 0)

    def test_default_is_clearly_a_simulation(self):
        summary = self.invoke()
        self.assertIn("虚构示例", summary)
        self.assertIn("第四版综合风险目标仓位", json.dumps(json.loads(self.invoke("--json")), ensure_ascii=False))
        self.assertIn("100,187.58", summary)

    def test_incomplete_pool_is_reported(self):
        data = json.loads(self.invoke("--example"))
        data["pools"]["2024-07-02"][0]["complete"] = False
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "partial.json"
            source.write_text(json.dumps(data), encoding="utf-8")
            self.assertIn("资料不全", self.invoke("--input", str(source)))

    def test_costs_use_explicit_decimal_rates(self):
        data = json.loads(self.invoke("--example"))
        data["costs"] = {"slippage_rate": 0.002}
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "higher-costs.json"
            source.write_text(json.dumps(data), encoding="utf-8")
            result = json.loads(self.invoke("--input", str(source), "--exit-mode", "ma17", "--json"))
        self.assertEqual(result["cost_assumptions"]["slippage_rate"], 0.002)
        self.assertLess(result["total_assets"], 86078)

    def test_duplicate_input_does_not_silently_replace_quotes(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "duplicate.json"
            source.write_text('{"rows":{"2024-07-02":{},"2024-07-02":{}}}', encoding="utf-8")
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                main(["--input", str(source)])
            self.assertEqual(error.exception.code, 2)
