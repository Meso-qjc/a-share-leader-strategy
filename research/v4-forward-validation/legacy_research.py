"""Research copy of the dated two-sleeve strategy with verified rights accounting."""
import math
from a_share_leader.execution import IncompleteReplayInput, ReplayCosts, ReplayPrice, _fees, _fill_price, _money, is_sh_sz_a_share, security
from a_share_leader.exit_audit import post_sale_audit
from a_share_leader.tail_exit import TAIL_EXIT_REASON, observe_tail, reaches_first_target

def _cap_partial_target(position):
    first_lot = position.get('quantity_basis',position['initial_quantity']) // 4
    if position['sold']:
        position['target_sold'] = position['sold']
    elif position['target_sold'] > first_lot:
        position['target_sold'] = first_lot
        position['partial_signal']['detail'] = '已触发的分批止盈按修订后的原始股数25%执行'

def simulate(rows, recommendations, *, as_of, initial_capital=100000.0, sleeve_count=2, costs=None,
             risk_events=(), two_sales_from=None, theme_breadth=None, verified_dividends=None, dividend_tax=None,
             verified_stock_multipliers=None):
    """Completed-close signals, next-session open proxy, two fixed cash sleeves."""
    costs = costs or ReplayCosts()
    dividends = verified_dividends or {}
    stock_multipliers = verified_stock_multipliers or {}
    if initial_capital <= 0 or sleeve_count < 1 or not recommendations:
        raise ValueError('Positive capital/sleeves and published recommendations required')
    days = sorted(d for d in rows if d <= as_of)
    if as_of not in days:
        raise IncompleteReplayInput(f'{as_of}: completed daily data unavailable')
    first = min(r['target_session'] for r in recommendations)
    dates = [d for d in days if first <= d <= as_of]
    names = {r['code']: r['name'] for r in recommendations}
    codes = set(names)
    features, history, previous_below = {}, {c: [] for c in codes}, {c: False for c in codes}
    for day in days:
        features[day] = {}
        for code in codes:
            r = rows[day].get(code)
            if not r or not r['tradable'] or r['volume'] <= 0:
                continue
            seq = history[code]
            if seq and abs(seq[-1] - r['preclose']) > .011:
                factor = r['preclose'] / seq[-1]
                seq[:] = [v * factor for v in seq]
            seq.append(r['close'])
            if len(seq) < 41:
                continue
            ma = sum(seq[-17:]) / 17
            below = seq[-1] < ma
            features[day][code] = {'ma17': ma, 'below': below, 'twice': below and previous_below[code]}
            previous_below[code] = below

    unit = _money(initial_capital / sleeve_count)
    sleeves = [{'cash': unit, 'position': None} for _ in range(sleeve_count)]
    sleeves[-1]['cash'] = _money(initial_capital - unit * (sleeve_count - 1))
    log, positions, equity, skipped = [], [], [], []
    watches, tail_reviews = {}, []
    recommendation_ids = [r['id'] for r in recommendations]
    if len(set(recommendation_ids)) != len(recommendation_ids):
        raise ValueError('Duplicate recommendation id')

    def row_for(day, code):
        r = rows[day].get(code)
        if not r or r['close'] <= 0:
            raise IncompleteReplayInput(f'{day} {code}: held/entry valuation missing')
        return r

    def price(day, code):
        r = row_for(day, code)
        rate = .2 if code.startswith(('30', '688')) else .1
        if not is_sh_sz_a_share(security(code)):
            raise ValueError(f'Non SH/SZ A share: {code}')
        return ReplayPrice(security(code), r['open'], r['close'], r['tradable'],
                           r.get('upper_limit') or _money(r['preclose'] * (1 + rate)), r.get('lower_limit') or _money(r['preclose'] * (1 - rate)),
                           entry_permitted=not r['st'], status_exit_required=r['st'])

    def event(day, action, p, **kwargs):
        e = {'date': day, 'time': day + ' 09:30', 'time_basis': 'normal opening price proxy, not actual fill timestamp',
             'action': action, 'code': p['code'], 'name': p['name'], 'position_id': p['id'], 'sleeve': p['sleeve'], **kwargs}
        log.append(e)
        return e

    for day in dates:
        two_sales = two_sales_from is not None and day >= two_sales_from
        held_at_open = {i for i, s in enumerate(sleeves) if s['position']}
        held_codes_at_open = {s['position']['code'] for s in sleeves if s['position']}
        for i in held_at_open:
            s, p = sleeves[i], sleeves[i]['position']
            if two_sales and day > two_sales_from:
                _cap_partial_target(p)
            code, r = p['code'], row_for(day, p['code'])
            if abs(p['last_close'] - r['preclose']) > .011:
                if (day,code) not in dividends:
                    raise IncompleteReplayInput(f'{day} {code}: held corporate action requires explicit cash/share accounting')
                amount=dividends[day,code]
                credit=_money(p['remaining']*amount)
                s['cash']=_money(s['cash']+credit)
                p['proceeds']=_money(p['proceeds']+credit)
                p['cash_dividend_per_share']=p.get('cash_dividend_per_share',0.)+amount
                event(day,'dividend',p,quantity=p['remaining'],credit=credit)
                multiplier=stock_multipliers.get((day,code),1.)
                if multiplier!=1.:
                    increased=p['remaining']*multiplier
                    if p['sold'] or abs(increased-round(increased))>1e-6:
                        raise IncompleteReplayInput(f'{day} {code}: prior partial sale or fractional stock entitlement requires verified allocation')
                    added=round(increased)-p['remaining']
                    p['remaining']=round(increased)
                    p['quantity_basis']=p['remaining']
                    p['target_sold']=round(p['target_sold']*multiplier)
                    p['cash_dividend_per_share']/=multiplier
                    p['profit_basis']=p.get('profit_basis',p['entry_price'])/multiplier
                    p['corporate_bonus_quantity']=p.get('corporate_bonus_quantity',0)+added
                    event(day,'stock_distribution',p,quantity=added,multiplier=multiplier)
            bar = price(day, code)
            known = next((e for e in risk_events if e['execution_day'] == day and (not e.get('codes') or code in e['codes'])), None)
            if known:
                p['exit_pending'] = {'signal_date': known['signal_date'], 'reason': 'confirmed_major_negative', 'detail': known['detail']}
            if bar.status_exit_required:
                p['exit_pending'] = {'signal_date': day, 'reason': 'known_risk_status', 'detail': '已知ST/退市等状态，按可卖性退出'}
            desired = p['remaining'] if p['exit_pending'] else min(p['remaining'], max(0, p['target_sold'] - p['sold']))
            qty = desired
            if not p['exit_pending'] and qty < p['remaining']:
                qty = qty if code.startswith('688') and qty >= 200 else (0 if code.startswith('688') else qty // 100 * 100)
            if qty and day > p['entry_date']:
                fill = _fill_price(bar, sell=True, costs=costs)
                if fill is None:
                    event(day, 'sell_blocked', p, reason='halt_or_open_down_limit', intended_quantity=qty)
                else:
                    gross = _money(qty * fill)
                    fee = _fees(gross, True, costs)
                    if p.get('cash_dividend_per_share'):
                        if dividend_tax is None:
                            raise IncompleteReplayInput(f'{day} {code}: dividend tax accounting required')
                        fee = _money(fee+dividend_tax(p,qty,day))
                    proceeds = _money(gross - fee)
                    s['cash'] = _money(s['cash'] + proceeds)
                    p['proceeds'] = _money(p['proceeds'] + proceeds)
                    p['remaining'] -= qty
                    p['sold'] += qty
                    why = p['exit_pending'] or p['partial_signal']
                    sale = event(day, 'sell', p, quantity=qty, price=fill, fees=fee, net_proceeds=proceeds,
                                 signal_date=why['signal_date'], reason=why['reason'], detail=why['detail'])
                    p['sales'].append(sale)
                    if not p['remaining']:
                        p['exit_date'], p['exit_time'], p['exit_reason'] = day, sale['time'], sale['detail']
                        p['status'] = 'closed'
                        s['position'] = None

        today = sorted((r for r in recommendations if r['target_session'] == day), key=lambda r: r['rank'])
        for rec in today:
            base = {k: rec[k] for k in ['id', 'code', 'name', 'signal_date', 'target_session', 'source_report']}
            if rec.get('publication_too_late'):
                skipped.append({**base, 'reason': '报告发布晚于目标日开盘，不倒填开盘买入'})
                continue
            if any(e['execution_day'] == day and (not e.get('codes') or rec['code'] in e['codes']) for e in risk_events):
                skipped.append({**base, 'reason': '已确认的重大利空生效，不新增模拟持仓'})
                continue
            if rec['code'] in held_codes_at_open or any(s['position'] and s['position']['code'] == rec['code'] for s in sleeves):
                skipped.append({**base, 'reason': '已有同股持仓，不重复买入或加仓'})
                continue
            free = next((i for i, s in enumerate(sleeves) if i not in held_at_open and not s['position']), None)
            if free is None:
                skipped.append({**base, 'reason': '最多两仓，开盘时无空闲资金单元；不腾挪、不替换'})
                continue
            bar = price(day, rec['code'])
            if not bar.entry_permitted:
                skipped.append({**base, 'reason': '已知风险名称状态，不具备模拟买入资格'})
                continue
            fill = _fill_price(bar, sell=False, costs=costs)
            if fill is None:
                skipped.append({**base, 'reason': '停牌或涨停价开盘，无正常开盘成交证据；不延后追买'})
                continue
            if rec['code'] not in features[day]:
                raise IncompleteReplayInput(f'{day} {rec["code"]}: 41 completed bars unavailable')
            s = sleeves[free]
            minimum, step = (200, 1) if rec['code'].startswith('688') else (100, 100)
            qty = int(s['cash'] / fill) // step * step
            while qty >= minimum and _money(qty * fill) + _fees(_money(qty * fill), False, costs) > s['cash']:
                qty -= step
            if qty < minimum:
                skipped.append({**base, 'reason': '本资金单元不足最小交易数量'})
                continue
            gross = _money(qty * fill)
            fee = _fees(gross, False, costs)
            outlay = _money(gross + fee)
            s['cash'] = _money(s['cash'] - outlay)
            p = {**base, 'sleeve': free + 1, 'entry_date': day, 'entry_time': day + ' 09:30', 'entry_price': fill,
                 'initial_quantity': qty, 'remaining': qty, 'sold': 0, 'proceeds': 0.0, 'outlay': outlay, 'entry_fees': fee,
                 'target_sold': 0, 'exit_pending': None, 'partial_signal': None, 'sales': [], 'status': 'open',
                 'exit_date': None, 'exit_time': None, 'exit_reason': None, 'last_close': row_for(day, rec['code'])['close']}
            s['position'] = p
            positions.append(p)
            event(day, 'buy', p, quantity=qty, price=fill, fees=fee, gross_outlay=outlay, signal_date=rec['signal_date'],
                  reason='published_formal_candidate', detail='正式推荐次一目标交易日正常开盘价代理买入')

        mark = 0.0
        for s in sleeves:
            p = s['position']
            if not p:
                continue
            r, code = row_for(day, p['code']), p['code']
            if two_sales:
                _cap_partial_target(p)
            if r['tradable'] and r['volume'] > 0:
                f = features[day].get(code)
                if not f:
                    raise IncompleteReplayInput(f'{day} {code}: MA17 history unavailable')
                p['ma17'] = f['ma17']
                if f['twice'] and not p['exit_pending']:
                    p['exit_pending'] = {'signal_date': day, 'reason': 'ma17_two_closes', 'detail': '连续两个完成收盘低于各自MA17，下一可卖开盘退出剩余仓位'}
                profit_basis=p.get('profit_basis',p['entry_price'])
                gain = r['close'] / profit_basis - 1
                rate = .2 if code.startswith(('30', '688')) else .1
                second_level = not two_sales and gain >= 2 * rate
                first_level = reaches_first_target(r['close'], profit_basis, rate) if two_sales else gain >= rate
                target = math.floor(p.get('quantity_basis',p['initial_quantity']) * (.5 if second_level else .25 if first_level else 0))
                if target > p['target_sold'] and not (two_sales and p['sold']):
                    p['target_sold'] = target
                    threshold, percent = (2 * rate, 50) if second_level else (rate, 25)
                    p['partial_signal'] = {'signal_date': day, 'reason': 'profit_partial',
                                           'detail': f'收盘相对买入价涨幅达到{threshold * 100:.0f}%，累计兑现原始股数{percent}%；按合法数量执行'}
            if two_sales and theme_breadth is not None:
                watch, review = observe_tail(p, day, r, theme_breadth.get(p['id'], {}).get(day), watches.pop(p['id'], None))
                if watch:
                    watches[p['id']] = watch
                if review:
                    tail_reviews.append({**review, 'position_id': p['id']})
                    if review['state'] == 'confirmed':
                        p['exit_pending'] = {'signal_date': day, 'reason': TAIL_EXIT_REASON,
                            'detail': f"{review['pool']}连续两日上涨不足半数，收盘跌破前日低点{review['watch_low']:.2f}元，下一可卖开盘清尾仓"}
            p['last_close'] = r['close']
            mark += _money(p['remaining'] * r['close'])
        cash = _money(sum(s['cash'] for s in sleeves))
        equity.append({'date': day, 'cash': cash, 'market_value': _money(mark), 'equity': _money(cash + mark),
                       'return_pct': (cash + mark - initial_capital) / initial_capital * 100,
                       'held_codes': [s['position']['code'] for s in sleeves if s['position']]})

    if not equity:
        raise IncompleteReplayInput('No completed holding sessions')
    for p in positions:
        mark = _money(p['remaining'] * p['last_close'])
        p['market_value'] = mark
        p['total_net_pnl'] = _money(p['proceeds'] + mark - p['outlay'])
        p['total_net_return_pct'] = p['total_net_pnl'] / p['outlay'] * 100
        p['unrealized_price_return_pct'] = (p['last_close'] / p.get('profit_basis',p['entry_price']) - 1) * 100 if p['remaining'] else None
    open_positions = [p for p in positions if p['status'] == 'open']
    closed = sorted((p for p in positions if p['status'] == 'closed'), key=lambda p: p['exit_date'], reverse=True)
    result = {'status': 'complete', 'as_of': as_of, 'initial_capital': initial_capital, 'cash': equity[-1]['cash'],
            'market_value': equity[-1]['market_value'], 'total_assets': equity[-1]['equity'],
            'portfolio_return_pct': equity[-1]['return_pct'], 'open_positions': open_positions, 'closed_positions': closed,
            'unfilled_recommendations': skipped, 'execution_log': log, 'equity': equity,
            'cost_assumptions': vars(costs), 'fees': _money(sum(e.get('fees', 0) for e in log)), 'known_risk_events': list(risk_events),
            'post_sale_followup': post_sale_audit(rows, log, as_of=as_of)}
    if theme_breadth is not None and two_sales_from is not None and as_of >= two_sales_from:
        result['theme_tail_reviews'] = tail_reviews
        result['theme_tail_watches'] = {p['id']: watches[p['id']] for p in open_positions if p['id'] in watches}
    return result
