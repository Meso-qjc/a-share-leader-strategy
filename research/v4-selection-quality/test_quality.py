import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

try:
    import a_share_leader
except ImportError:
    source=Path(__file__).resolve().parent.parent/'v4-selection-2026-12-21/public-stage/src'
    sys.path.insert(0,str(source))

from scan_quality import volume_quality,quality_flags,choose_quality
from partial_engine import partial_quantity,partial_close_signal,simulate_v4


class QualityTests(unittest.TestCase):
    def test_volume_excludes_signal_day(self):
        prices=[10,11,10,11,10,10.5,11]
        volumes=[100,200,100,200,100,200,1000000]
        bars=[SimpleNamespace(close=c,volume=v,high=c,low=c-.2) for c,v in zip(prices,volumes)]
        flag,share,location=volume_quality(bars)
        self.assertTrue(flag);self.assertEqual(share,.75);self.assertEqual(location,1)
        bars[-1].volume=1
        self.assertEqual(volume_quality(bars),(flag,share,location))

    def test_theme_and_leader_have_distinct_evidence(self):
        prior=dict(complete=True,valid=10,up=6,negative=0,strong=['a','b','c'],passes=True,fronts={'10':'600001'})
        result=quality_flags({'code':'600000','is_group_front':True},[None,prior],True,lambda _:10)
        self.assertEqual(result,{'theme':True,'volume':True,'leader':None})
        prior['fronts']['10']='600000'
        self.assertTrue(quality_flags({'code':'600000','is_group_front':True},[None,prior],True,lambda _:10)['leader'])
        self.assertFalse(quality_flags({'code':'600000','is_group_front':False},[None,prior],True,lambda _:10)['leader'])

    def test_joint_rank_unique_and_original_priority(self):
        def p(code,priority,quality,pool):
            return dict(code=code,pool=pool,quality=dict(zip(('theme','volume','leader'),quality)),article_entry={'priority':priority},history={'streak':2},trend={'return20_pct':20})
        entries=[p('600000',3,[True,None,False],'A'),p('600001',3,[True,True,False],'B'),p('600001',3,[True,True,True],'C'),p('600002',1,[True,True,True],'D'),p('600003',3,[True,False,True],'E')]
        selected=choose_quality(entries,'quality',lambda _:10)
        self.assertEqual([(x['code'],x['pool']) for x in selected],[('600001','C'),('600003','E')])


class PartialTests(unittest.TestCase):
    def test_legal_quantity(self):
        self.assertEqual(partial_quantity('600000',300,.25),0)
        self.assertEqual(partial_quantity('600000',300,.5),100)
        self.assertEqual(partial_quantity('688000',400,.25),0)
        self.assertEqual(partial_quantity('688000',400,.5),200)

    def test_full_exit_overrides_pending_partial(self):
        p=dict(code='600000',entry_price=10.,risk_basis=10.,factors={'atr_r':.1},remaining=1000,partial_signal={'reason':'partial_one_limit'})
        partial_close_signal(p,{'close':8.9},(10.,False),'2025-01-03',.25)
        self.assertEqual(p['exit_pending']['reason'],'atr_initial_stop')

    def test_tail_has_no_thirty_percent_cap(self):
        p=dict(code='600000',entry_price=10.,risk_basis=10.,factors={'atr_r':.1},remaining=800,partial_done=True)
        partial_close_signal(p,{'close':13.5},(11.,False),'2025-01-03',.25)
        self.assertIsNone(p.get('exit_pending'))
        partial_close_signal(p,{'close':12.4},(11.,False),'2025-01-06',.25)
        self.assertEqual(p['exit_pending']['reason'],'partial_tail_trail')

    def test_partial_then_tail_actual_next_open(self):
        code='600000';dates=['2025-01-01','2025-01-02','2025-01-03','2025-01-06','2025-01-07','2025-01-08'];pairs=[(10.,10.),(10.,10.3),(10.4,11.2),(11.2,11.6),(11.5,10.44),(10.5,10.5)]
        rows={};prev=10.
        for d,(o,c) in zip(dates,pairs):
            rows[d]={code:dict(code=code,open=o,high=max(o,c),low=min(o,c),close=c,preclose=prev,volume=100000.,st=False,tradable=True)};prev=c
        rec={'id':'r','code':code,'name':'synthetic','signal_date':dates[0],'target_session':dates[1],'rank':1,'source_report':'synthetic'}
        factors={'r':{'weight':.5,'atr_r':.1}};ma={(d,code):(9.,False) for d in dates}
        with patch('partial_engine.features',return_value=(ma,factors)):
            result=simulate_v4(rows,[rec],as_of=dates[-1],research_partial_fraction=.25)
        position=result['closed_positions'][0];sales=position['sales']
        self.assertEqual(len(sales),2);self.assertEqual(sales[0]['date'],dates[3]);self.assertEqual(sales[0]['reason'],'partial_one_limit');self.assertEqual(sales[1]['date'],dates[5]);self.assertEqual(sales[1]['reason'],'partial_tail_trail')
        self.assertEqual(sum(s['quantity'] for s in sales),position['initial_quantity']);self.assertAlmostEqual(result['total_assets'],100000+position['total_net_pnl'],places=2)


if __name__=='__main__':unittest.main()
