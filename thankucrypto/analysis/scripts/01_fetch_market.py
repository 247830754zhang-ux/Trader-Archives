"""Step 1a: market context — BTC/ETH daily candles (2021-12 → today) and 8h funding rates.

Writes analysis/market/{BTCUSDT,ETHUSDT}_1d.csv and *_funding.csv, plus a daily
funding average. Open interest and liquidation history are NOT available from the
public API beyond ~30 days, so they are recorded as a gap rather than guessed.
"""
import datetime as dt
from common import FAPI, MKT, UTC, get_json, write_csv, from_ms

START = dt.datetime(2021, 12, 1, tzinfo=UTC)


def daily(symbol):
    rows, cur = [], int(START.timestamp() * 1000)
    while True:
        d = get_json(f'{FAPI}/fapi/v1/klines?symbol={symbol}&interval=1d&startTime={cur}&limit=1500')
        if not d:
            break
        rows += d
        cur = d[-1][0] + 86_400_000
        if len(d) < 1500:
            break
    out = [{'date_utc': from_ms(r[0]).strftime('%Y-%m-%d'), 'open': r[1], 'high': r[2], 'low': r[3],
            'close': r[4], 'volume': r[5], 'quote_volume': r[7]} for r in rows]
    write_csv(MKT / f'{symbol}_1d.csv', out)
    return len(out)


def funding(symbol):
    rows, cur = [], int(START.timestamp() * 1000)
    while True:
        d = get_json(f'{FAPI}/fapi/v1/fundingRate?symbol={symbol}&startTime={cur}&limit=1000')
        if not d:
            break
        rows += d
        cur = d[-1]['fundingTime'] + 1
        if len(d) < 1000:
            break
    out = [{'time_utc': from_ms(r['fundingTime']).strftime('%Y-%m-%d %H:%M'), 'funding_rate': r['fundingRate']} for r in rows]
    write_csv(MKT / f'{symbol}_funding.csv', out)
    agg = {}
    for r in out:
        agg.setdefault(r['time_utc'][:10], []).append(float(r['funding_rate']))
    write_csv(MKT / f'{symbol}_funding_daily.csv',
              [{'date_utc': k, 'funding_avg_8h': sum(v) / len(v), 'n': len(v)} for k, v in sorted(agg.items())])
    return len(out)


if __name__ == '__main__':
    for s in ('BTCUSDT', 'ETHUSDT'):
        print(s, 'daily', daily(s), 'funding', funding(s))
