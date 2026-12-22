import unittest
from run_experiments import select_entries, exit_callback


class EntryTests(unittest.TestCase):
    def setUp(self):
        self.rec={'id':'r','code':'600000','signal_date':'2025-01-01','target_session':'2025-01-02','rank':1,'explicit_publication':'2025-01-01T16:00:00+08:00'}
        self.factors={'r':{'weight':.1,'atr_r':.1,'distance_to_ma17':.16}}
        self.rows={'2025-01-01':{},'2025-01-02':{'600000':{'tradable':True,'open':10.6,'preclose':10.,'close':11.}},'2025-01-03':{}}

    def pick(self,policy,**opts):
        return select_entries([self.rec],self.rows,self.factors,policy,opts.pop('as_of','2025-01-03'),opts.pop('risks',[]),**opts)

    def test_gap_uses_open_only(self):
        selected,rejected=self.pick('gap')
        self.assertEqual(selected,[]);self.assertEqual(rejected['opening_gap_gt_1ATR'],1)
        self.rows['2025-01-02']['600000']['open']=10.4
        self.rows['2025-01-02']['600000']['close']=9.
        self.assertEqual(self.pick('gap')[0],[self.rec])

    def test_extension(self):
        self.assertEqual(self.pick('extension')[0],[])
        self.factors['r']['distance_to_ma17']=.14
        self.assertEqual(self.pick('extension')[0],[self.rec])

    def test_confirmation_only_following_session(self):
        selected,_=self.pick('confirm')
        self.assertEqual(selected[0]['target_session'],'2025-01-03')
        self.assertEqual(selected[0]['signal_date'],self.rec['signal_date'])
        self.assertEqual(self.rec['target_session'],'2025-01-02')
        self.assertEqual(self.pick('confirm',as_of='2025-01-02')[0],[])
        self.rows['2025-01-02']['600000']['close']=10.5
        self.assertEqual(self.pick('confirm')[0],[])

    def test_confirm_respects_risk_and_publication(self):
        risk={'execution_day':'2025-01-02','codes':['600000']}
        self.assertEqual(self.pick('confirm',risks=[risk])[0],[])
        self.rec.pop('explicit_publication')
        selected,_=self.pick('confirm',exact_publication=True)
        self.assertEqual(selected,[self.rec])  # engine rejects untimely signal, no delayed purchase


class ExitTests(unittest.TestCase):
    def setUp(self):
        self.position={'entry_date':'2025-01-02','risk_basis':10.,'entry_price':10.,'factors':{'atr_r':.1},'exit_pending':None}
        self.no_exit=lambda *args:None

    def test_failure_checks_first_completed_close_only(self):
        signal=exit_callback(self.no_exit,'fail')
        signal(self.position,{'close':9.9},None,'2025-01-03')
        self.assertIsNone(self.position['exit_pending'])
        signal(self.position,{'close':9.9},None,'2025-01-02')
        self.assertEqual(self.position['exit_pending']['reason'],'first_close_failure')

    def test_trail_uses_completed_close_peak(self):
        signal=exit_callback(self.no_exit,'trail')
        signal(self.position,{'close':10.7,'high':12.},None,'2025-01-02')
        self.assertIsNone(self.position['exit_pending'])
        signal(self.position,{'close':10.4},None,'2025-01-03')
        self.assertIsNone(self.position['exit_pending'])
        signal(self.position,{'close':10.1},None,'2025-01-06')
        self.assertEqual(self.position['exit_pending']['reason'],'atr_profit_trail')

    def test_base_exit_precedence(self):
        def baseline(p,*args):p['exit_pending']={'reason':'ma17_two_closes'}
        exit_callback(baseline,'fail+trail')(self.position,{'close':9.9},None,'2025-01-02')
        self.assertEqual(self.position['exit_pending']['reason'],'ma17_two_closes')


if __name__=='__main__':unittest.main()
