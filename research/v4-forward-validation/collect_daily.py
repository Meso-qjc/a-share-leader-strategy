"""Collect dated unadjusted SH/SZ BaoStock daily batches; reuse verified raw cache."""
import argparse
import collections
import gzip
import hashlib
import json
import math
import signal
import socket
import time
from pathlib import Path

import baostock as bs
import baostock.common.context as context

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
RESEARCH = ROOT / 'output/leader/research'
BACKTEST = ROOT / 'output/leader/backtest/2026-07-15_2026-10-14/daily_sh_sz'


def result_rows(result):
    if result.error_code != '0':
        raise RuntimeError(f'{result.error_code}: {result.error_msg}')
    rows = []
    while result.next():
        rows.append(dict(zip(result.fields, result.get_row_data(), strict=True)))
    if result.error_code != '0':
        raise RuntimeError(result.error_msg)
    return rows


def inspect(day, raw):
    data = json.loads(raw)
    if not data or not isinstance(data, list) or any(r['date'] != day or r['adjustflag'] != '3' for r in data):
        raise ValueError(f'{day}: invalid date or adjustment')
    codes = [r['code'] for r in data]
    if len(codes) != len(set(codes)):
        raise ValueError(f'{day}: duplicate code')
    eligible = [r for r in data if r['code'].startswith(('sh.60', 'sh.688', 'sz.00', 'sz.30'))]
    if not eligible:
        raise ValueError(f'{day}: no eligible rows')
    invalid = [r['code'] for r in eligible if r['isST'] not in ('0', '1') or r['tradestatus'] not in ('0', '1')]
    statuses = collections.Counter(r['tradestatus'] for r in eligible)
    if invalid:
        raise ValueError(f'{day}: {len(invalid)} unknown status values')
    return dict(rows=len(data), eligible=len(eligible), status_counts=statuses,
                sha256_uncompressed=hashlib.sha256(raw).hexdigest())


def save(path, value):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
    temp.replace(path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--start', default='2025-10-15')
    parser.add_argument('--end', default='2026-12-18')
    parser.add_argument('--deadline', type=int, default=1800)
    args = parser.parse_args()
    folder = OUT / 'daily'; folder.mkdir(exist_ok=True)
    manifest_path = OUT / 'daily-manifest.json'
    manifest = dict(start=args.start, end=args.end, source='BaoStock query_daily_history_k_AStock (raw adjustflag=3)', nodes={}, errors=[])
    if manifest_path.exists():
        previous = json.loads(manifest_path.read_text())
        manifest['errors'] = previous.get('errors', [])
        manifest['nodes'] = {day: record for day, record in previous.get('nodes', {}).items()
                             if not args.start <= day <= args.end}
    candidates = {p.name[:10]: p for p in sorted(RESEARCH.glob('*-bulk/*.json.gz'))}
    candidates.update({p.name[:10]: p for p in BACKTEST.glob('*.json.gz')})
    candidates.update({p.name[:10]: p for p in folder.glob('*.json.gz')})
    socket.setdefaulttimeout(45)
    def timeout(*_):
        raise TimeoutError('Collection deadline')
    signal.signal(signal.SIGALRM, timeout)
    signal.alarm(args.deadline)
    started = time.monotonic(); day = None
    try:
        login = bs.login()
        if login.error_code != '0':
            raise RuntimeError(login.error_msg)
        calendar = result_rows(bs.query_trade_dates(start_date=args.start, end_date=args.end))
        dates = [r['calendar_date'] for r in calendar if r['is_trading_day'] == '1']
        if not dates or dates != sorted(set(dates)):
            raise ValueError('Invalid trading calendar')
        save(OUT / 'calendar.json', calendar)
        manifest['requested_days'] = dates
        # First verify available partitions, then fetch missing in chronological order.
        for day in dates:
            path = candidates.get(day)
            if path is None:
                continue
            raw = gzip.decompress(path.read_bytes())
            meta = inspect(day, raw)
            manifest['nodes'][day] = {**meta, 'path': str(path.relative_to(ROOT)), 'cached': True}
        save(manifest_path, manifest)
        print('Verified existing',sum(day in manifest['nodes'] for day in dates),'of',len(dates),flush=True)
        for day in dates:
            if day in manifest['nodes']:
                continue
            if time.monotonic() - started > args.deadline - 55:
                raise TimeoutError('Collection deadline before next date')
            rows = result_rows(bs.query_daily_history_k_AStock(date=day))
            raw = json.dumps(rows, ensure_ascii=False, separators=(',', ':')).encode()
            meta = inspect(day, raw)
            path = folder / f'{day}.json.gz'
            temp = path.with_suffix('.tmp')
            temp.write_bytes(gzip.compress(raw, compresslevel=4)); temp.replace(path)
            manifest['nodes'][day] = {**meta, 'path': str(path.relative_to(ROOT)), 'cached': False}
            save(manifest_path, manifest)
            print(day, meta['rows'], f"({sum(d in manifest['nodes'] for d in dates)}/{len(dates)})", flush=True)
            time.sleep(1.0)
    except Exception as exc:
        manifest['errors'].append(dict(day=day, type=type(exc).__name__, detail=str(exc)))
        save(manifest_path, manifest)
        print('Stopped:', type(exc).__name__, str(exc), flush=True)
        raise
    finally:
        signal.alarm(0)
        sock = getattr(context, 'default_socket', None)
        if sock:
            sock.close()
    print('Complete', len(manifest['nodes']),flush=True)


if __name__ == '__main__':
    main()
