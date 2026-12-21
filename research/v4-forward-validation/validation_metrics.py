CAPITAL=100000.0

def cash_curve(days):
    return [dict(date=day, equity=CAPITAL, cash=CAPITAL, market_value=0.,
                 return_pct=0., held_codes=[]) for day in days]

def metrics(result, days):
    closed = result['closed_positions']
    winners = [p['total_net_pnl'] for p in closed if p['total_net_pnl'] > 0]
    losers = [-p['total_net_pnl'] for p in closed if p['total_net_pnl'] < 0]
    curve = result['equity']
    peak = CAPITAL
    drawdown = 0.
    for item in curve:
        peak = max(peak, item['equity'])
        drawdown = min(drawdown, (item['equity']/peak-1)*100)
    followup = [a['horizons']['5']['close_return_pct'] for a in result['post_sale_followup']
                if a.get('reason') in ('ma17_two_closes', 'atr_initial_stop') and a['horizons'].get('5')]
    return dict(status='complete', assets=curve[-1]['equity'], cash=curve[-1]['cash'],
                return_pct=curve[-1]['return_pct'], max_drawdown_pct=drawdown,
                closed=len(closed), wins=len(winners), win_rate_pct=100*len(winners)/len(closed) if closed else None,
                profit_factor=sum(winners)/sum(losers) if losers else None,
                filled=len(closed)+len(result['open_positions']), held=len(result['open_positions']),
                exposure_pct=sum(100*r['market_value']/r['equity'] for r in curve)/len(days),
                fees=result['fees'], stop_followup_count=len(followup),
                stop_rebound_count=sum(r > 0 for r in followup), stop_decline_count=sum(r < 0 for r in followup))

def empty_account(days):
    return dict(equity=cash_curve(days), closed_positions=[], open_positions=[],
                execution_log=[], unfilled_recommendations=[], post_sale_followup=[], fees=0.)
