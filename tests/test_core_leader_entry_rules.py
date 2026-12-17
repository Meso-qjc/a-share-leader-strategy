import unittest
from a_share_leader.leader_entry_rules import explicit_article_entry


class ExplicitArticleEntryTests(unittest.TestCase):
    def route(self,streak=0,maximum=0,dual=False,wash=False,volume=False,reclaim=False,near=False,complete=True):
        return explicit_article_entry({'streak':streak,'max_streak_20':maximum},
            {'complete':complete,'dual_yang':{'confirmed':dual},'violent_washout':{'confirmed':wash},
             'continuous_volume':{'confirmed':volume},'ma10_pullback':{'confirmed':reclaim}},near_support=near)

    def test_single_washout_not_entry(self):self.assertFalse(self.route(wash=True)['allowed'])
    def test_historical_boards_alone_do_not_rescue_washout(self):self.assertFalse(self.route(streak=1,maximum=4,wash=True)['allowed'])
    def test_volume_alone_not_entry(self):self.assertFalse(self.route(volume=True)['allowed'])
    def test_current_two_boards_and_volume(self):self.assertEqual(self.route(streak=2,volume=True)['routes'][0]['id'],'current_limit_leader')
    def test_current_two_boards_and_washout(self):self.assertTrue(self.route(streak=2,wash=True)['allowed'])
    def test_dual_yang_route(self):self.assertEqual(self.route(dual=True)['routes'][0]['id'],'dual_yang_trend')
    def test_two_board_support_reclaimed(self):self.assertEqual(self.route(maximum=2,reclaim=True,near=True)['priority'],1)
    def test_support_requires_two_board_history(self):self.assertFalse(self.route(maximum=1,reclaim=True,near=True)['allowed'])
    def test_support_requires_proximity(self):self.assertFalse(self.route(maximum=2,reclaim=True)['allowed'])
    def test_incomplete_structure_not_entry(self):self.assertFalse(self.route(streak=3,wash=True,complete=False)['allowed'])


if __name__=='__main__':unittest.main()
