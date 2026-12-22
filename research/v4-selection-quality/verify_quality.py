"""Validate frozen baseline and matched partial-sale comparisons."""
import argparse
import json
from pathlib import Path
import statistics

OUT=Path(__file__).resolve().parent


def verify_prior(current, previous):
    old={(v['sample'],v['fold'],v['sizing'],v['arm']):v for v in previous['windows']}
    count=0
    for row in current['windows']:
        if row['phase']=='short_tail' or row['arm'] not in ('v4','gap_reference'):continue
        prior=old[row['sample'],row['fold'],'original_v4' if row['sizing']=='original_v4' else 'fixed10_robustness','v4' if row['arm']=='v4' else 'gap']
        assert row['status']==prior['status']=='complete'
        assert all(abs(row[a]-prior[b])<1e-8 for a,b in [('return_pct','return_pct'),('drawdown_pct','drawdown_pct'),('closed','closed'),('wins','wins')])
        count+=1
    assert count==56
    return count


def match(positions):
    result={}
    for sample in ['expanded','strict130']:
        by={arm:{(v['fold'],v['position']['id']):v['position'] for v in positions if v['sample']==sample and v['phase'] in ('development','evaluation') and v['sizing']=='original_v4' and v['arm']==arm and not v['position']['remaining']} for arm in ('quality','quality_partial25','quality_partial50_sensitivity')}
        base=by['quality'];result[sample]={}
        for arm in ('quality_partial25','quality_partial50_sensitivity'):
            pairs=[(base[k],by[arm][k]) for k in sorted(base.keys()&by[arm].keys())]
            wins=[(a,b) for a,b in pairs if a['total_net_pnl']>0];losses=[(a,b) for a,b in pairs if a['total_net_pnl']<=0]
            def delta(items):return statistics.mean(b['total_net_return_pct']-a['total_net_return_pct'] for a,b in items) if items else None
            result[sample][arm]=dict(matched=len(pairs),prior_wins=len(wins),prior_losses=len(losses),prior_winners_now_losing=sum(b['total_net_pnl']<=0 for a,b in wins),
                prior_losers_now_winning=sum(b['total_net_pnl']>0 for a,b in losses),mean_delta_pp=delta(pairs),mean_delta_winner_pp=delta(wins),mean_delta_loser_pp=delta(losses))
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--prior-research-dir',type=Path,required=True);args=parser.parse_args()
    current=json.loads((OUT/'results.json').read_text());prior=json.loads((args.prior_research_dir/'results.json').read_text());print('baseline matched',verify_prior(current,prior))
    positions=json.loads((OUT/'results-positions-local.json').read_text());(OUT/'matched-partial-summary.json').write_text(json.dumps(match(positions),ensure_ascii=False,indent=2)+'\n')
