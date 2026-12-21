import copy
import unittest

from a_share_leader import run, IncompleteReplayInput
from a_share_leader.cli import demo_input
from a_share_leader.v4 import close_signal, heat_profile, simulate_v4


class V4Tests(unittest.TestCase):
    def test_default_and_explicit_publication(self):
        data = demo_input()
        r = run(**data)
        self.assertEqual(r['strategy_version'], '0.4.0')
        self.assertEqual(r['total_assets'], 100187.58)
        self.assertEqual(r['max_positions'], 5)
        self.assertEqual(len([e for e in r['execution_log'] if e['action']=='buy']), 3)
        no_stamps = run(**data, require_actual_publication=True)
        self.assertEqual(no_stamps['total_assets'], 100000.)
        self.assertFalse(no_stamps['execution_log'])

    def test_weight_and_risk_budget_bounds(self):
        r=run(**demo_input())
        self.assertEqual(heat_profile(1.,3,2),1.)
        for f in r['signal_factors'].values():
            self.assertTrue(.1 <= f['weight'] <= .5)
            self.assertEqual(f['weight'],min(f['quality_weight'],f['risk_weight']))
        for e in r['execution_log']:
            if e['action']=='buy':
                self.assertLessEqual(e['actual_weight'],e['target_weight']+1e-9)

    def test_stop_boundaries_priority_and_pending(self):
        p={'entry_price':100.,'risk_basis':100.,'factors':{'atr_r':.1},'exit_pending':None}
        close_signal(p,{'close':130.},(100.,False),'2024-01-02')
        self.assertIsNone(p['exit_pending'])
        close_signal(p,{'close':130.01},(100.,False),'2024-01-03')
        self.assertEqual(p['exit_pending']['reason'],'profit30')
        close_signal(p,{'close':85.},(100.,True),'2024-01-04')
        self.assertEqual(p['exit_pending']['signal_date'],'2024-01-03')
        p['exit_pending']=None
        close_signal(p,{'close':90.},(100.,False),'2024-01-05')
        self.assertEqual(p['exit_pending']['reason'],'atr_initial_stop')
        p['exit_pending']=None
        close_signal(p,{'close':90.},(100.,True),'2024-01-05')
        self.assertEqual(p['exit_pending']['reason'],'ma17_two_closes')

    def test_prefix_and_cash_reconciliation(self):
        data=demo_input();r=run(**data);cash=r['initial_capital'];holdings={}
        for i, bar in enumerate(r['equity']):
            day=bar['date']; previous_equity=r['initial_capital'] if i==0 else r['equity'][i-1]['equity']
            opening_budget=max(0.,cash-.2*previous_equity);spent=0.
            for event in (e for e in r['execution_log'] if e['date']==day):
                if event['action']=='buy':
                    spent+=event['gross_outlay']; cash-=event['gross_outlay'];holdings[event['code']]=event['quantity']
                elif event['action']=='sell':
                    cash+=event['net_proceeds'];del holdings[event['code']]
            self.assertLessEqual(spent,opening_budget+.01)
            self.assertAlmostEqual(bar['cash'],cash,places=2)
            self.assertAlmostEqual(bar['equity'],cash+sum(q*data['rows'][day][c]['close'] for c,q in holdings.items()),places=2)
            self.assertLessEqual(len(holdings),5)
            prev={k:{d:v for d,v in data[k].items() if d<=day} for k in ('rows','pools')}
            cropped=run(**prev)
            self.assertEqual(cropped['equity'],r['equity'][:i+1])

    def test_corporate_action_requires_explicit_accounting(self):
        data=demo_input();day=sorted(data['pools'])[2]
        data['rows'][day]['605991']['preclose']-=.01
        with self.assertRaisesRegex(IncompleteReplayInput,'corporate action'):
            run(**data)

    def test_legacy_migration_keeps_previous_cash_positions_and_fills(self):
        data=demo_input();end='2024-07-05'
        prefix={k:{d:v for d,v in data[k].items() if d<=end} for k in ('pools','rows')}
        old=run(**prefix,exit_mode='ma17')
        recs=run(**data)['recommendations']
        result=simulate_v4(data['rows'],recs,as_of=end,previous=old)
        self.assertEqual(result['execution_log'],old['execution_log'])
        self.assertEqual(result['equity'],old['equity'])
        self.assertEqual(result['total_assets'],old['total_assets'])
        self.assertEqual({p['code']:p['remaining'] for p in result['open_positions']},
                         {p['code']:p['remaining'] for p in old['open_positions']})
        self.assertEqual(result['v4_effective_from'],end)


if __name__=='__main__':
    unittest.main()
