"""Synthetic checks for selection, data boundaries and cash accounting."""

import copy
import unittest

from a_share_leader import IncompleteReplayInput, run as run_strategy
from a_share_leader.cli import demo_input
from a_share_leader.execution import ReplayCosts, _fees
from a_share_leader.tail_exit import Breadth, observe_tail, reaches_first_target


def run(*args, **kwargs):
    # Preserve the original v0.3.0 execution regression suite in legacy mode.
    return run_strategy(*args, exit_mode='ma17', **kwargs)


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.data = demo_input()
        self.days = sorted(self.data['pools'])
        self.rows = self.data['rows']
        self.first = self.data['pools'][self.days[0]][0]

    def test_prefix_has_no_future_fills_or_prices(self):
        full = run(**self.data)
        for i, end in enumerate(self.days, 1):
            cropped = run({d: v for d, v in self.rows.items() if d <= end},
                          {d: v for d, v in self.data['pools'].items() if d <= end})
            self.assertEqual(cropped['equity'], full['equity'][:i])
            self.assertEqual(cropped['decisions'], full['decisions'][:i])
            self.assertEqual(cropped['execution_log'],
                             [e for e in full['execution_log'] if e['date'] <= end])

    def test_order_overlap_and_immutable_inputs(self):
        duplicate = dict(self.first, name='交叉题材')
        self.data['pools'][self.days[0]].append(duplicate)
        before = copy.deepcopy(self.data)
        candidates = run(**self.data)['decisions'][0]['candidates']
        self.assertEqual([c['code'] for c in candidates], ['301991', '605991'])
        self.assertTrue(all(c['code'] not in c['assists'] and len(c['assists']) == 2 for c in candidates))
        self.assertEqual(before, self.data)

    def test_no_inferred_membership_or_peers(self):
        for patch in [{'count': 4}, {'complete': False}, {'members': ['605991']*3},
                      {'members': ['605991', '301991', '605993']}, {'verified_codes': ['605991', '301991']}]:
            with self.subTest(patch=patch):
                out = run(self.rows, {self.days[0]: [dict(self.first, **patch)]})
                self.assertFalse(out['decisions'][0]['candidates'])
                self.assertEqual(out['total_assets'], out['initial_capital'])

    def test_exclude_beijing_b_shares_and_risk_names(self):
        extra = ['920991', '900991', '200991', '605993', '605994']
        self.first['members'].extend(extra)
        self.first['count'] += len(extra)
        for code, name in zip(extra, ['北', '沪B', '深B', '*ST样例', '退样例']):
            self.rows[self.days[0]][code] = dict(self.rows[self.days[0]]['605991'], name=name)
        audit = run(**self.data)['decisions'][0]['pools'][0]
        self.assertEqual(audit['valid'], 3)
        self.assertEqual(audit['up'], 3)
        self.assertEqual(len(audit['strong']), 3)

    def test_gap_resets_history_and_missing_holdings_halt_accounting(self):
        del self.rows[sorted(self.rows)[20]]['605991']
        first = run(**self.data)['decisions'][0]
        self.assertFalse(first['coverage_complete'])
        self.assertIn('605991', first['pools'][0]['history_gaps'])
        self.assertFalse(first['candidates'])
        data = demo_input()
        del data['rows'][self.days[2]]['605991']
        with self.assertRaises(IncompleteReplayInput):
            run(**data)

    def test_held_action_needs_entitlements(self):
        self.rows[self.days[2]]['605991']['preclose'] -= .01
        with self.assertRaisesRegex(IncompleteReplayInput, 'corporate action'):
            run(**self.data)

    def test_publication_after_auction_is_skipped(self):
        self.first['published_at'] = self.days[1] + 'T09:30:00+08:00'
        result = run(**self.data)
        self.assertFalse(any(e['date'] == self.days[1] for e in result['execution_log']))
        self.assertEqual(len(result['unfilled_recommendations']), 2)

    def test_open_limit_never_uses_intraday_reopening(self):
        self.rows[self.days[1]]['605991'].update(open=13.31, high=13.31)
        result = run(**self.data)
        self.assertFalse(any(e['code'] == '605991' for e in result['execution_log']))
        self.assertEqual(result['unfilled_recommendations'][0]['code'], '605991')

    def test_risk_exit_beats_partial_and_no_same_open_reuse(self):
        event = dict(signal_date=self.days[1], execution_day=self.days[2],
                     codes=['605991'], detail='已确认事件')
        result = run(**self.data, risk_events=[event])
        sales = [e for e in result['execution_log'] if e['code'] == '605991' and e['action'] == 'sell']
        self.assertEqual(len(sales), 1)
        self.assertEqual(sales[0]['reason'], 'confirmed_major_negative')
        self.assertEqual(sales[0]['date'], self.days[2])
        self.assertEqual(result['unfilled_recommendations'][0]['code'], '605992')

    def test_suspended_partial_retries_on_next_sellable_open(self):
        row = self.rows[self.days[3]]['605991']
        row.update(open=0, low=0, high=0, volume=0, close=row['preclose'], tradable=False)
        self.rows[self.days[4]]['605991']['preclose'] = row['preclose']
        events = [e for e in run(**self.data)['execution_log'] if e['code'] == '605991']
        self.assertEqual(events[1]['action'], 'sell_blocked')
        self.assertEqual(events[2]['date'], self.days[4])
        self.assertEqual(events[2]['reason'], 'profit_partial')

    def test_ledger_reconciliation(self):
        result = run(**self.data)
        cash = result['initial_capital']
        for row in result['equity']:
            for e in result['execution_log']:
                if e['date'] == row['date']:
                    cash += e.get('net_proceeds', 0) - e.get('gross_outlay', 0)
            self.assertAlmostEqual(cash, row['cash'])
            self.assertAlmostEqual(row['equity'], row['market_value'] + cash)
        self.assertAlmostEqual(cash, result['total_assets'])

    def test_profit_threshold_and_half_cent_rounding(self):
        self.assertTrue(reaches_first_target(11, 10, .1))
        self.assertFalse(reaches_first_target(11.99, 10, .2))
        self.assertEqual(_fees(49050, False, ReplayCosts(transfer_rate=0)), 14.72)

    def test_tail_requires_strict_break_and_matching_calendar_and_pool(self):
        position = dict(code='605991', entry_date=self.days[1], outlay=1000,
                        proceeds=300, remaining=75, sold=25, exit_pending=None)
        watch = dict(date=self.days[3], pool='甲', low=10, up=1, valid=4)
        row = dict(tradable=True, volume=100, open=10, high=11, low=9, close=10)
        for pool, up, prior, close, confirm in [
                ('甲', 1, self.days[3], 10, False),
                ('甲', 2, self.days[3], 9.8, False),
                ('乙', 1, self.days[3], 9.8, False),
                ('甲', 1, self.days[2], 9.8, False),
                ('甲', 1, self.days[3], 9.8, True)]:
            _, audit = observe_tail(position, self.days[4], dict(row, close=close),
                                    Breadth(pool, up, 4, prior), watch)
            self.assertEqual(audit['state'] == 'confirmed', confirm)


if __name__ == '__main__':
    unittest.main()
