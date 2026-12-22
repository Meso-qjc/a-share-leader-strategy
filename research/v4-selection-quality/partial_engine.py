"""Isolated v0.4.0 research replay with one optional partial sale and trend tail."""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from decimal import Decimal
import math

from a_share_leader.execution import IncompleteReplayInput, ReplayCosts, ReplayPrice, _fees, _fill_price, _money, is_sh_sz_a_share
from a_share_leader.exit_audit import post_sale_audit

VERSION = "0.4.0"
MAX_POSITIONS = 5
CASH_RESERVE = .20


def security(code):
    return ('sh.' if code.startswith(('60', '688')) else 'sz.') + code


def rate(code):
    return .2 if code.startswith(('30', '688')) else .1


def limit_price(previous, code, side=1):
    return _money(Decimal(str(previous)) * (1 + side * Decimal(str(rate(code)))))


def heat_profile(up_ratio, member_count, strong_peers):
    if not 0 <= up_ratio <= 1 or member_count <= 1 or not 0 <= strong_peers < member_count:
        raise IncompleteReplayInput('Invalid complete theme breadth or peer count')
    breadth = max(0., min(1., (up_ratio - .5) / .5))
    strength = min(1., strong_peers / (member_count - 1) / .30)
    return (breadth + strength) / 2


def valid(row):
    return (row['tradable'] and all(math.isfinite(row[k]) and row[k] > 0 for k in
            ('open', 'high', 'low', 'close', 'preclose', 'volume')) and
            row['low'] <= min(row['open'], row['close']) <= max(row['open'], row['close']) <= row['high'])


def features(rows, recommendations, *, as_of):
    """Only completed bars available at each date, including then-known price bridges."""
    codes = {r['code'] for r in recommendations}
    signals = {(r['signal_date'], r['code']): r for r in recommendations}
    history, previous_below = defaultdict(list), defaultdict(bool)
    ma_features, factors = {}, {}
    for day, daily in sorted(rows.items()):
        if day > as_of:
            break
        for code in codes:
            row = daily.get(code)
            if not row or not row['tradable'] or not row['volume'] > 0:
                continue
            if not valid(row):
                raise IncompleteReplayInput(f'{day} {code}: malformed completed bar')
            seq = history[code]
            if seq and abs(seq[-1]['close'] - row['preclose']) > .011:
                ratio = row['preclose'] / seq[-1]['close']
                for old in seq:
                    old['close'] *= ratio
                    old['tr'] *= ratio
            close = row['close']
            tr = max(row['high'] - row['low'], abs(row['high'] - row['preclose']), abs(row['low'] - row['preclose']))
            seq.append(dict(close=close, tr=tr, activity=close * row['volume']))
            seq[:] = seq[-41:]
            if len(seq) < 41:
                continue
            ma = sum(b['close'] for b in seq[-17:]) / 17
            below = close < ma
            ma_features[day, code] = (ma, below and previous_below[code])
            previous_below[code] = below
            rec = signals.get((day, code))
            if rec is None:
                continue
            closes = [b['close'] for b in seq[-21:]]
            path = sum(abs(b-a) for a,b in zip(closes, closes[1:]))
            efficiency = min(1., max(0., (closes[-1] - closes[0]) / path)) if path else 0.
            activity_ratio = (sum(b['activity'] for b in seq[-5:])/5) / (sum(b['activity'] for b in seq[-25:-5])/20)
            activity = min(1., max(0., activity_ratio / 2))
            atr14 = sum(b['tr'] for b in seq[-14:]) / 14
            atr_r = 2 * atr14 / close
            if not 0 < atr_r < 1:
                continue
            distance = max(0., (close-ma)/close)
            risk_distance = max(atr_r, distance)
            risk_weight = min(.5, max(.1, .02/risk_distance))
            h = rec.get('heat')
            if isinstance(h, dict):
                h = h.get('heat')
            if h is not None and not 0 <= h <= 1:
                raise IncompleteReplayInput(f'{day} {code}: heat out of bounds')
            quality_weight = None if h is None else .1 + .4*(h+efficiency+activity)/3
            weight = None if quality_weight is None else min(quality_weight, risk_weight)
            factors[rec['id']] = dict(date=day, heat=h, efficiency=efficiency, activity_ratio=activity_ratio,
                activity_score=activity, atr14=atr14, atr_r=atr_r, ma17=ma, distance_to_ma17=distance,
                risk_distance=risk_distance, risk_weight=risk_weight, quality_weight=quality_weight, weight=weight)
    return ma_features, factors


def close_signal(position, row, feature, day):
    if position.get('exit_pending'):
        return
    ma, twice = feature
    position['ma17'] = ma
    basis = Decimal(str(position['risk_basis']))
    risk = Decimal(str(position['factors']['atr_r']))
    close = Decimal(str(row['close']))
    if twice:
        reason, detail = 'ma17_two_closes', '连续两个完成收盘低于MA17，下一可卖开盘全退'
    elif close <= basis*(1-risk):
        reason, detail = 'atr_initial_stop', f'收盘达到买入基准下方{float(risk)*100:.2f}%的初始2ATR止损线，下一可卖开盘全退'
    elif close > Decimal(str(position.get('profit_basis',position['entry_price']))) * Decimal('1.30'):
        reason, detail = 'profit30', '完成收盘相对买入成交价严格超过30%，下一可卖开盘全仓止盈'
    else:
        return
    position['exit_pending'] = dict(signal_date=day, reason=reason, detail=detail)


def partial_quantity(code, remaining, fraction):
    """Use the same quantity conventions as the archived paper execution rules."""
    quantity=math.floor(remaining*fraction)
    if code.startswith('688'):
        return quantity if 200<=quantity<remaining else 0
    quantity=quantity//100*100
    return quantity if 100<=quantity<remaining else 0


def partial_close_signal(position, row, feature, day, fraction):
    """Completed-close signal; original risk exits retain priority."""
    if position.get('exit_pending'):
        return
    if position.get('partial_unavailable'):
        close_signal(position,row,feature,day)
        return
    ma,twice=feature
    position['ma17']=ma
    basis=Decimal(str(position['risk_basis']))
    risk=Decimal(str(position['factors']['atr_r']))
    close=Decimal(str(row['close']))
    gain=close/basis-1
    peak=max(Decimal(str(position.get('research_peak_return',-1))),gain)
    position['research_peak_return']=float(peak)
    pending=None
    if twice:
        pending=('ma17_two_closes','连续两个完成收盘低于MA17，下一可卖开盘全退')
    elif close<=basis*(1-risk):
        pending=('atr_initial_stop','收盘达到初始2ATR止损线，下一可卖开盘全退')
    elif position.get('partial_done') and peak-gain>=risk:
        pending=('partial_tail_trail','分批兑现后，自最高完成收盘回撤2ATR，下一可卖开盘全退')
    if pending:
        position['exit_pending']=dict(signal_date=day,reason=pending[0],detail=pending[1])
        return
    if position.get('partial_done') or position.get('partial_signal'):
        return
    profit_basis=Decimal(str(position.get('profit_basis',position['entry_price'])))
    if close>=profit_basis*(1+Decimal(str(rate(position['code'])))):
        quantity=partial_quantity(position['code'],position['remaining'],fraction)
        if not quantity:
            position['partial_unavailable']=True
            close_signal(position,row,feature,day)
            return
        position['partial_signal']=dict(signal_date=day,reason='partial_one_limit',
            detail=f'完成收盘达到一个制度涨停幅度，下一可卖开盘兑现约{fraction*100:.0f}%')


def _opening(row, code, costs, *, sell):
    if not is_sh_sz_a_share(security(code)):
        raise IncompleteReplayInput(f'{code}: not eligible SH/SZ RMB A share')
    if not row['tradable'] or row['volume'] <= 0:
        return None
    if row['st']:
        if sell and not (row.get('upper_limit') and row.get('lower_limit')):
            raise IncompleteReplayInput(f'{code}: special security exact trading limits required')
        if not sell:
            return None
    if not valid(row):
        raise IncompleteReplayInput(f'{code}: invalid OHLCV')
    upper = row.get('upper_limit') or limit_price(row['preclose'],code)
    lower = row.get('lower_limit') or limit_price(row['preclose'],code,-1)
    bar = ReplayPrice(security(code), row['open'], row['close'], True, upper, lower)
    return _fill_price(bar,sell=sell,costs=costs)


def _shares(budget, price, code, costs):
    minimum, step = (200, 1) if code.startswith('688') else (100, 100)
    qty = int(budget / price) // step * step
    while qty >= minimum and _money(_money(qty*price) + _fees(_money(qty*price),False,costs)) > budget:
        qty -= step
    return qty if qty >= minimum else 0


def simulate_v4(rows, recommendations, *, as_of, start=None, initial_capital=100000., costs=None,
                risk_events=(), exact_publication=False, locked=False, previous=None,
                verified_dividends=None, dividend_tax=None, research_fixed_weight=None, verified_stock_multipliers=None,
                research_partial_fraction=None):
    """Full-replay or prospective migration. `previous` is a completed, immutable legacy ledger."""
    costs = costs or ReplayCosts()
    if research_partial_fraction is not None and (research_partial_fraction not in (.25,.5) or previous is not None):
        raise ValueError('Research partial sale requires a new account and frozen fraction of 25% or 50%')
    if initial_capital <= 0 or as_of not in rows:
        raise IncompleteReplayInput('Positive capital and completed as-of price data required')
    recs = list(recommendations)
    if len({r['id'] for r in recs}) != len(recs):
        raise ValueError('Duplicate recommendation id')
    ma, factors = features(rows, recs, as_of=as_of)
    if research_fixed_weight is not None:
        if previous is not None or not .10 <= research_fixed_weight <= .50:
            raise ValueError('Fixed research weight requires an independent account and a weight of 10%–50%')
        for factor in factors.values():
            if factor['weight'] is not None:
                factor['weight'] = research_fixed_weight
    by_day, by_risk = defaultdict(list), defaultdict(list)
    for r in recs:
        by_day[r['target_session']].append(r)
    for risk in risk_events:
        by_risk[risk['execution_day']].append(risk)
    dividend_values = verified_dividends or {}
    stock_multipliers = verified_stock_multipliers or {}

    def row_for(day, code):
        row = rows[day].get(code)
        if not row or not math.isfinite(row['close']) or row['close'] <= 0:
            raise IncompleteReplayInput(f'{day} {code}: missing valuation')
        return row

    cash, equity = float(initial_capital), float(initial_capital)
    positions, holdings, log, curve, skipped = [], {}, [], [], []
    migration_day = None
    if previous is not None:
        previous = deepcopy(previous)
        migration_day = previous['as_of']
        if migration_day > as_of or migration_day not in rows or previous['initial_capital'] != initial_capital:
            raise IncompleteReplayInput('Invalid legacy migration ledger or session')
        cash, equity = previous['cash'], previous['total_assets']
        log, curve, skipped = previous['execution_log'], previous['equity'], previous['unfilled_recommendations']
        positions = previous['closed_positions'] + previous['open_positions']
        holdings = {p['code']:p for p in previous['open_positions']}
        for code,p in holdings.items():
            f = factors.get(p['id'])
            row = row_for(migration_day,code)
            if f is None or (row['tradable'] and (migration_day,code) not in ma):
                raise IncompleteReplayInput(f'{migration_day} {code}: migration ATR or MA17 unavailable')
            p['factors'], p['risk_basis'] = f,p['entry_price']
            p['target_sold'] = p['sold']  # historical fills retained; inactive old targets stop here
            pending = p.get('exit_pending')
            if pending and pending['signal_date'] == migration_day and pending['reason'] not in ('confirmed_major_negative','known_risk_status'):
                p['exit_pending'] = None  # recompute this close using v4
            if row['tradable']:
                close_signal(p,row,ma[migration_day,code],migration_day)
        start = migration_day

    def event(day, action, p, **extra):
        e=dict(date=day,time=day+' 09:30',time_basis='normal opening price proxy, not actual fill timestamp',
               action=action,code=p['code'],name=p['name'],position_id=p['id'],sleeve=p['sleeve'],**extra)
        log.append(e)
        return e

    def adverse(day, code):
        return next((e for e in by_risk[day] if not e.get('codes') or code in e['codes']),None)

    start = start or min((r['target_session'] for r in recs),default=as_of)
    days = [d for d in sorted(rows) if start <= d <= as_of and (migration_day is None or d > migration_day)]
    for day in days:
        held_at_open=set(holdings)
        slots_at_open={p['sleeve'] for p in holdings.values()}
        budget_cash=max(0.,_money(cash-equity*CASH_RESERVE))
        for code in sorted(held_at_open):
            p=holdings[code]
            row=row_for(day,code)
            if row.get('corporate_action_required') or abs(p['last_close']-row['preclose'])>.00001:
                if (day,code) not in dividend_values:
                    raise IncompleteReplayInput(f'{day} {code}: held corporate action requires explicit account entries')
                amount=dividend_values[day,code]
                credit=_money(p['remaining']*amount)
                cash=_money(cash+credit);p['proceeds']=_money(p['proceeds']+credit)
                p['cash_dividend_per_share']=p.get('cash_dividend_per_share',0.)+amount
                p['risk_basis']*=row['preclose']/p['last_close']
                event(day,'dividend',p,quantity=p['remaining'],credit=credit)
                multiplier=stock_multipliers.get((day,code),1.)
                if multiplier!=1.:
                    increased=p['remaining']*multiplier
                    if abs(increased-round(increased))>1e-6:
                        raise IncompleteReplayInput(f'{day} {code}: fractional stock entitlement not verified')
                    added=round(increased)-p['remaining']
                    p['remaining']=round(increased)
                    p['cash_dividend_per_share']/=multiplier
                    p['profit_basis']=p.get('profit_basis',p['entry_price'])/multiplier
                    p['corporate_bonus_quantity']=p.get('corporate_bonus_quantity',0)+added
                    event(day,'stock_distribution',p,quantity=added,multiplier=multiplier)
            risk=adverse(day,code)
            if risk or row['st']:
                p['exit_pending']=dict(signal_date=risk['signal_date'] if risk else day,
                     reason='confirmed_major_negative' if risk else 'known_risk_status',
                     detail=risk.get('detail','已确认重大风险') if risk else '已确认特殊风险状态')
            full=bool(p.get('exit_pending'))
            pending=p.get('exit_pending') or (p.get('partial_signal') if research_partial_fraction is not None else None)
            if not pending:
                continue
            if day<=p['entry_date']:
                raise IncompleteReplayInput('T+1 violation')
            qty=p['remaining'] if full else partial_quantity(code,p['remaining'],research_partial_fraction)
            if not qty:
                p['partial_signal']=None
                p['partial_unavailable']=True
                continue
            fill=_opening(row,code,costs,sell=True)
            if fill is None:
                event(day,'sell_blocked',p,reason='halt_or_open_down_limit',intended_quantity=qty)
                continue
            gross=_money(qty*fill);fee=_fees(gross,True,costs)
            if p.get('cash_dividend_per_share'):
                if dividend_tax is None:
                    raise IncompleteReplayInput(f'{day} {code}: dividend tax accounting required')
                fee=_money(fee+dividend_tax(p,qty,day))
            net=_money(gross-fee);cash=_money(cash+net);p['proceeds']=_money(p['proceeds']+net)
            p['remaining']-=qty;p['sold']+=qty
            sale=event(day,'sell',p,quantity=qty,price=fill,fees=fee,net_proceeds=net,**pending)
            p['sales'].append(sale)
            if p['remaining']==0:
                p.update(exit_date=day,exit_time=sale['time'],exit_reason=sale['detail'],status='closed',exit_pending=None)
                if research_partial_fraction is not None:p['partial_signal']=None
                del holdings[code]
            else:
                p['partial_done']=True
                p['partial_signal']=None
        for rec in sorted(by_day[day],key=lambda x:x['rank']):
            code=rec['code']; record={k:rec[k] for k in ('id','code','name','signal_date','target_session','source_report')}
            def skip(reason):
                skipped.append({**record,'reason':reason})
            if rec.get('publication_too_late') or (exact_publication and not rec.get('explicit_publication')):
                skip('实际发布时间缺失或晚于目标开盘');continue
            f=factors.get(rec['id'])
            if f is None or f['weight'] is None:
                skip('必要题材或价格因子缺失，无法确定仓位');continue
            if adverse(day,code):
                skip('已确认重大风险');continue
            if code in held_at_open or code in holdings:
                skip('已有同股持仓，不重复买入');continue
            available=next((i for i in range(1,MAX_POSITIONS+1) if i not in slots_at_open),None)
            if available is None:
                skip('最多五仓，开盘时无空闲仓位');continue
            weight=f['weight'];budget=_money(min(budget_cash,equity*weight))
            if budget<equity*.10-.005:
                skip('预留20%现金后不足10%预算');continue
            row=row_for(day,code)
            fill=_opening(row,code,costs,sell=False)
            if fill is None:
                skip('停牌、风险状态或涨停开盘，无正常买入机会');continue
            if (day,code) not in ma:
                raise IncompleteReplayInput(f'{day} {code}: MA17 history unavailable')
            qty_price=limit_price(row_for(rec['signal_date'],code)['close'],code) if locked else fill
            if fill>qty_price:
                skip('开盘超过事前锁量参考');continue
            qty=_shares(budget,qty_price,code,costs)
            if not qty:
                skip('预算不足合法交易数量');continue
            gross=_money(qty*fill);fee=_fees(gross,False,costs);outlay=_money(gross+fee)
            if outlay>budget+.005 or outlay>cash+.005:
                raise IncompleteReplayInput('Order budget reconciliation failed')
            cash=_money(cash-outlay);budget_cash=_money(budget_cash-outlay);slots_at_open.add(available)
            p={**record,'sleeve':available,'entry_date':day,'entry_time':day+' 09:30','entry_price':fill,
               'initial_quantity':qty,'remaining':qty,'sold':0,'outlay':outlay,'entry_fees':fee,'proceeds':0.,
               'target_sold':0,'partial_signal':None,'sales':[],'exit_pending':None,'status':'open',
               'exit_date':None,'exit_time':None,'exit_reason':None,'last_close':row['close'],
               'risk_basis':fill,'factors':f,'target_weight':weight,'actual_weight':outlay/equity,'cash_dividend_per_share':0.}
            positions.append(p);holdings[code]=p
            event(day,'buy',p,quantity=qty,price=fill,fees=fee,gross_outlay=outlay,signal_date=rec['signal_date'],
                  reason='published_formal_candidate',detail=f'第四版综合风险目标仓位{weight*100:.2f}%，正常开盘成交代理',target_weight=weight,actual_weight=outlay/equity)
        mark=0.
        for code,p in holdings.items():
            row=row_for(day,code)
            if row['tradable'] and row['volume']>0:
                if (day,code) not in ma:
                    raise IncompleteReplayInput(f'{day} {code}: MA17 history unavailable')
                if research_partial_fraction is None:
                    close_signal(p,row,ma[day,code],day)
                else:
                    partial_close_signal(p,row,ma[day,code],day,research_partial_fraction)
            p['last_close']=row['close'];mark+=_money(p['remaining']*row['close'])
        equity=_money(cash+mark)
        if cash<0 or len(holdings)>MAX_POSITIONS:
            raise IncompleteReplayInput('Cash or position reconciliation failed')
        curve.append(dict(date=day,cash=cash,market_value=_money(mark),equity=equity,
                          return_pct=(equity/initial_capital-1)*100,held_codes=[p['code'] for p in sorted(holdings.values(),key=lambda p:p['sleeve'])]))
    if not curve:
        raise IncompleteReplayInput('No completed replay sessions')
    for p in positions:
        mark=_money(p['remaining']*p['last_close'])
        p['market_value']=mark;p['total_net_pnl']=_money(p['proceeds']+mark-p['outlay'])
        p['total_net_return_pct']=p['total_net_pnl']/p['outlay']*100
        p['unrealized_price_return_pct']=(p['last_close']/p.get('profit_basis',p['entry_price'])-1)*100 if p['remaining'] else None
    closed=sorted((p for p in positions if not p['remaining']),key=lambda p:p['exit_date'],reverse=True)
    opened=sorted((p for p in positions if p['remaining']),key=lambda p:p['sleeve'])
    last=curve[-1];wins=sum(p['total_net_pnl']>0 for p in closed); peak=initial_capital; dd=0.
    for item in curve:
        peak=max(peak,item['equity']);dd=min(dd,(item['equity']/peak-1)*100)
    return dict(status='complete',as_of=as_of,initial_capital=initial_capital,cash=last['cash'],market_value=last['market_value'],
        total_assets=last['equity'],portfolio_return_pct=last['return_pct'],open_positions=opened,closed_positions=closed,
        unfilled_recommendations=skipped,execution_log=log,equity=curve,cost_assumptions=vars(costs),
        fees=_money(sum(e.get('fees',0) for e in log)),known_risk_events=list(risk_events),
        post_sale_followup=post_sale_audit(rows,log,as_of=as_of),strategy_version=VERSION,max_positions=MAX_POSITIONS,
        signal_factors=factors,
        metrics=dict(wins=wins,closed=len(closed),win_rate_pct=100*wins/len(closed) if closed else None,max_drawdown_pct=dd,
                     marked_positive=sum(p['total_net_pnl']>0 for p in positions),filled=len(positions)),
        v4_effective_from=migration_day,
        v4_start_assets=previous['total_assets'] if migration_day else initial_capital,
        v4_period_return_pct=(last['equity']/(previous['total_assets'] if migration_day else initial_capital)-1)*100)
