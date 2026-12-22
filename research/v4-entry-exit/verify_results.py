"""Reconcile baseline windows and summarize matching closed positions, local inputs only."""
import argparse
import json
from pathlib import Path
import statistics

OUT=Path(__file__).resolve().parent


def match_positions(positions):
    arms=('v4','gap','extension','fail','trail','confirm','confirm_trail')
    selected={arm:{(p['fold'],p['position']['id']):p['position'] for p in positions
                   if p['sample']=='expanded' and p['sizing']=='original_v4' and p['arm']==arm and not p['position']['remaining']} for arm in arms}
    base=selected['v4'];results={}
    def delta(a,b):return b['total_net_return_pct']-a['total_net_return_pct']
    def average(pairs):return statistics.mean(delta(a,b) for a,b in pairs) if pairs else None
    for arm in arms[1:]:
        other=selected[arm];pairs=[(base[k],other[k]) for k in sorted(base.keys()&other.keys())]
        losses=[(a,b) for a,b in pairs if a['total_net_pnl']<=0]
        wins=[(a,b) for a,b in pairs if a['total_net_pnl']>0]
        results[arm]=dict(both_closed=len(pairs),baseline_losers=len(losses),baseline_winners=len(wins),
                          losers_turned_winners=sum(b['total_net_pnl']>0 for _,b in losses),
                          winners_turned_losers=sum(b['total_net_pnl']<=0 for _,b in wins),
                          mean_delta_pp=average(pairs),mean_delta_baseline_winners_pp=average(wins),
                          mean_delta_baseline_losers_pp=average(losses),baseline_closed_not_closed_in_arm=len(base.keys()-other.keys()))
    return results


def verify(baseline,results):
    counts={}
    for sample,folder in [('expanded',baseline),('strict130',baseline/'strict-130-reference')]:
        prior=json.loads((folder/'rolling-summary.json').read_text())
        old={(v['fold'],v['model']):v for v in prior['windows']}
        checked=0
        for row in results['windows']:
            if row['sample']!=sample or row['arm']!='v4':continue
            model='v4' if row['sizing']=='original_v4' else 'fixed10'
            expected=old[row['fold'],model]
            assert row['status']==expected['status']=='complete'
            assert all(abs(row[a]-expected[b])<1e-8 for a,b in [('return_pct','return_pct'),('drawdown_pct','max_drawdown_pct'),('closed','closed'),('wins','wins')])
            checked+=1
        assert checked==14
        counts[sample]=checked
    return counts


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-dir',type=Path,default=OUT.parent/'v4-forward-validation')
    args=parser.parse_args();result=json.loads((OUT/'results.json').read_text());positions=json.loads((OUT/'results-positions-local.json').read_text())
    counts=verify(args.baseline_dir.resolve(),result)
    matches=match_positions(positions)
    (OUT/'matched-trades-summary.json').write_text(json.dumps(matches,ensure_ascii=False,indent=2)+'\n')
    print('Baseline matches:',counts,'complete windows:',sum(v['status']=='complete' for v in result['windows']))
