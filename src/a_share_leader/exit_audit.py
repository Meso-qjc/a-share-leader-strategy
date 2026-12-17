"""Descriptive post-sale prices; never an entry/exit signal or account PnL."""
from __future__ import annotations


def post_sale_audit(rows, sales, *, as_of, horizons=(1, 3, 5, 10, 20)):
    days = sorted(d for d in rows if d <= as_of)
    output = []
    for sale in sales:
        if sale.get('action') != 'sell' or sale['date'] > as_of:
            continue
        code = sale['code'].split('.')[-1]
        base = sale['price']
        future = [d for d in days if d > sale['date']]
        item = dict(code=code, name=sale.get('name', code), sale_date=sale['date'],
                    sale_price=base, quantity=sale['quantity'], reason=sale.get('reason'),
                    available_sessions=len(future), horizons={}, as_of=as_of)
        last = rows.get(sale['date'], {}).get(code)
        valid = True
        points = []
        for day in future:
            row = rows[day].get(code)
            # Do not interpret a missing bar/corporate action as a zero return.
            if not row or not last or row['close'] <= 0:
                valid = False
                break
            if abs(last['close'] - row['preclose']) > .011:
                valid = False
                break
            points.append((day, row))
            last = row
        item['coverage_status'] = 'complete' if valid else 'missing_or_corporate_action'
        for n in horizons:
            if len(points) < n:
                item['horizons'][str(n)] = None
                continue
            part = points[:n]
            item['horizons'][str(n)] = dict(date=part[-1][0],
                close_return_pct=(part[-1][1]['close']/base-1)*100,
                max_high_return_pct=(max(r['high'] for _, r in part)/base-1)*100 if all(r.get('high', 0)>0 for _, r in part) else None,
                min_low_return_pct=(min(r['low'] for _, r in part)/base-1)*100 if all(r.get('low', 0)>0 for _, r in part) else None)
        # Includes only complete sessions AFTER sale date. Intraday exit-day path unknown.
        if points:
            item['latest'] = dict(date=points[-1][0], close=points[-1][1]['close'],
                close_return_pct=(points[-1][1]['close']/base-1)*100,
                max_high_return_pct=(max(r['high'] for _, r in points)/base-1)*100 if all(r.get('high', 0)>0 for _, r in points) else None,
                min_low_return_pct=(min(r['low'] for _, r in points)/base-1)*100 if all(r.get('low', 0)>0 for _, r in points) else None)
        else:
            item['latest'] = None
        output.append(item)
    return output
