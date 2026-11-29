"""Shared helpers for the 熬鹰 (thankUcrypto) alignment & profiling pipeline.

Pure standard library. All timestamps are handled as timezone-aware UTC datetimes.
Market data comes from the public Binance USDⓈ-M futures REST API and is cached
under analysis/market/ so reruns are offline and reproducible.
"""
import csv
import datetime as dt
import json
import pathlib
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[2]          # thankucrypto/
DATA = ROOT / 'data'
AN = ROOT / 'analysis'
INP = AN / 'data_inputs'
MKT = AN / 'market'
OUT = AN / 'output'
for _p in (MKT, MKT / 'klines', OUT):
    _p.mkdir(parents=True, exist_ok=True)

UTC = dt.timezone.utc
FAPI = 'https://fapi.binance.com'


def tz(hours):
    return dt.timezone(dt.timedelta(hours=hours))


def parse_local(s, offset_h):
    """'YYYY-MM-DD HH:MM[:SS]' in a fixed UTC offset -> aware UTC datetime."""
    s = s.strip()
    fmt = '%Y-%m-%d %H:%M:%S' if s.count(':') == 2 else '%Y-%m-%d %H:%M'
    return dt.datetime.strptime(s, fmt).replace(tzinfo=tz(offset_h)).astimezone(UTC)


def ms(d):
    return int(d.timestamp() * 1000)


def from_ms(x):
    return dt.datetime.fromtimestamp(x / 1000, UTC)


def fmt_utc(d):
    return d.astimezone(UTC).strftime('%Y-%m-%d %H:%M:%S') if d else ''


def fmt_cn(d):
    return d.astimezone(tz(8)).strftime('%Y-%m-%d %H:%M') if d else ''


def get_json(url, tries=8):
    last = None
    for i in range(tries):
        try:
            time.sleep(0.25)  # stay well under the public weight limit
            req = urllib.request.Request(url, headers={'User-Agent': 'trader-archives-analysis'})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except Exception as e:  # network hiccup / rate limit
            last = e
            wait = 65 if '429' in str(e) or '418' in str(e) else 1.5 * (i + 1)
            time.sleep(wait)
    raise RuntimeError(f'GET failed {url}: {last}')


INTERVAL_MS = {'1m': 60_000, '5m': 300_000, '15m': 900_000, '1h': 3_600_000, '1d': 86_400_000}


def klines(symbol, interval, start, end):
    """OHLCV candles [open_ms, o, h, l, c, v] covering [start, end] (aware datetimes). Cached."""
    step = INTERVAL_MS[interval]
    s = ms(start) // step * step
    e = ms(end) // step * step + step
    cache = MKT / 'klines' / f'{symbol}_{interval}_{s}_{e}.json'
    if cache.exists():
        return json.loads(cache.read_text(encoding='utf-8'))
    rows, cur = [], s
    sym = urllib.request.quote(symbol)
    while cur < e:
        d = get_json(f'{FAPI}/fapi/v1/klines?symbol={sym}&interval={interval}&startTime={cur}&endTime={e}&limit=1500')
        if not d:
            break
        rows += [[r[0], float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])] for r in d]
        cur = d[-1][0] + step
        if len(d) < 1500:
            break
    cache.write_text(json.dumps(rows), encoding='utf-8')
    return rows


def read_csv(path):
    with open(path, encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def write_csv(path, rows, fields=None):
    fields = fields or (list(rows[0].keys()) if rows else [])
    with open(path, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)


def read_jsonl(path):
    with open(path, encoding='utf-8') as f:
        return [json.loads(l) for l in f if l.strip()]


def fnum(x, default=None):
    try:
        return float(str(x).replace(',', ''))
    except (TypeError, ValueError):
        return default


def load_daily(symbol):
    """{'YYYY-MM-DD' (UTC): close} from analysis/market/<symbol>_1d.csv"""
    return {r['date_utc']: float(r['close']) for r in read_csv(MKT / f'{symbol}_1d.csv')}
