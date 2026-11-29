"""Step 1c: one UTC timeline for everything (posts, live speech, trades, equity marks, macro anchors),
joined to BTC daily context (close, 30d return, MA120 regime, daily funding).

Regime rule (his own favourite yardstick is MA120):
  上升趋势 = close > MA120 and MA120 rising over 20d;  下降趋势 = close < MA120 and MA120 falling;  else 震荡.
Outputs: output/timeline_events.csv, output/coverage_monthly.csv, output/btc_regimes_daily.csv,
         output/time_alignment_checks.csv
"""
import collections
import datetime as dt
import statistics as st
from common import DATA, INP, MKT, OUT, UTC, parse_local, read_csv, read_jsonl, write_csv, tz, fmt_utc, fmt_cn

P = DATA / 'platforms'
# FOMC rate-decision days (2nd day of each meeting), as macro anchors. Source: Federal Reserve published calendars.
FOMC = ['2024-01-31', '2024-03-20', '2024-05-01', '2024-06-12', '2024-07-31', '2024-09-18', '2024-11-07', '2024-12-18',
        '2025-01-29', '2025-03-19', '2025-05-07', '2025-06-18', '2025-07-30', '2025-09-17', '2025-10-29', '2025-12-10',
        '2026-01-28', '2026-03-18', '2026-04-29', '2026-06-17', '2026-07-29', '2026-09-16', '2026-10-28']


def regimes():
    rows = read_csv(MKT / 'BTCUSDT_1d.csv')
    fund = {r['date_utc']: float(r['funding_avg_8h']) for r in read_csv(MKT / 'BTCUSDT_funding_daily.csv')}
    closes = [float(r['close']) for r in rows]
    out = []
    for i, r in enumerate(rows):
        ma = st.mean(closes[i - 119:i + 1]) if i >= 119 else None
        ma_prev = st.mean(closes[i - 139:i - 19]) if i >= 139 else None
        c = closes[i]
        if ma is None or ma_prev is None:
            reg = ''
        elif c > ma and ma > ma_prev:
            reg = '上升趋势'
        elif c < ma and ma < ma_prev:
            reg = '下降趋势'
        else:
            reg = '震荡'
        out.append({'date_utc': r['date_utc'], 'btc_close': c, 'ma120': round(ma, 1) if ma else '',
                    'ret_30d_pct': round((c / closes[i - 30] - 1) * 100, 2) if i >= 30 else '',
                    'regime': reg, 'funding_avg_8h_pct': round(fund.get(r['date_utc'], 0) * 100, 4)})
    write_csv(OUT / 'btc_regimes_daily.csv', out)
    return {r['date_utc']: r for r in out}


def snow(i):
    return dt.datetime.fromtimestamp(((int(i) >> 22) + 1288834974657) / 1000, UTC)


def main():
    reg = regimes()
    ev, checks = [], []

    def add(ts, source, kind, ident, cat='', symbols='', stance='', text='', precision='minute', extra=''):
        ev.append({'ts_utc': fmt_utc(ts), 'ts_cn': fmt_cn(ts), 'source': source, 'kind': kind, 'id': ident,
                   'category': cat, 'symbols': symbols, 'stance': stance, 'precision': precision,
                   'text': (text or '').replace('\n', ' / ')[:90], 'extra': extra, '_ts': ts})

    # X: 'date' is UTC — verified against the snowflake id of every tweet
    xs = read_jsonl(P / '01_x_twitter/x_tweets_curated_3420.jsonl')
    xsup = read_jsonl(P / '01_x_twitter/x_tweets_supplement_recovered.jsonl')
    for name, group in (('主表 3,420', xs), ('补遗 62', xsup)):
        offs = collections.Counter(round((parse_local(t['date'], 0) - snow(t['id'])).total_seconds() / 3600) for t in group)
        checks.append({'source': f'X 推文 {name}', 'field': 'date', 'assumed_tz': '以推文 ID 为准',
                       'method': '与推文 ID(snowflake) 解码的 UTC 时间比对',
                       'result': '; '.join(f'date 比 UTC 快 {k}h: {v} 条' for k, v in offs.items()),
                       'verdict': '主表 date=UTC；补遗 date=UTC+8（两表口径不同，统一改用 ID 时间）'})
    for t in xs + xsup:
        ts = snow(t['id'])   # authoritative post time
        add(ts, 'x', 'x_post', t['id'], f"{t.get('topicCode', 'supp')} {t.get('topicTitle', '补遗')}", '', '',
            t['text'], 'second', f"imgs={len(t.get('local_images') or [])}")
    wb = read_jsonl(P / '02_weibo/weibo_exclusive_943.jsonl')
    n_appx = 0
    for w in wb:
        appx = bool(w.get('dateApprox'))
        n_appx += appx
        add(parse_local(w['date'], 8), 'weibo', 'weibo_post', w['id'], w.get('category', ''), '', '', w['text'],
            'day_approx' if appx else 'minute')
    checks.append({'source': '微博 (943)', 'field': 'date', 'assumed_tz': 'UTC+8',
                   'method': '无 ID 可解码；按平台惯例', 'result': f'{n_appx} 篇为近似日期（00:0x 占位时间）',
                   'verdict': '分钟级可用于宏观对照，不可用于与成交逐分钟对齐'})
    for i in read_jsonl(P / '03_interviews/interviews_4_units.jsonl'):
        add(parse_local(i['date'] + ' 12:00', 8), 'interview', 'interview', i['id'], i.get('source', ''), '', '',
            i.get('title', ''), 'day')
    sess = read_jsonl(P / '04_binance_square_lives/binance_lives_sessions_56_pure.jsonl')
    dd = []
    for s in sess:
        ts = dt.datetime.fromtimestamp(s['liveStartTime'] / 1000, UTC)
        dd.append(abs((ts - parse_local(s['start_cn'], 8)).total_seconds()))
        add(ts, 'live', 'live_session', s['contentId'], s['phase_label'], ','.join(s.get('focus_symbols') or []), '',
            s['api_title'], 'second', f"dur_h={s['live_duration_sec'] / 3600:.1f}")
    sl = read_jsonl(P / '04_binance_square_lives/binance_lives_slices_1337_pure.jsonl')
    for s in sl:
        a = s['curated_annotation']
        add(dt.datetime.fromtimestamp(s['utc_ms'] / 1000, UTC), 'live', 'live_slice', s['slice_id'], a.get('chapter_label', ''),
            ','.join(a.get('symbols') or []), a.get('stance', ''), a.get('title', ''), 'second')
    checks.append({'source': '币安直播 (56 场 / 1,337 切片)', 'field': 'liveStartTime / utc_ms vs start_cn',
                   'assumed_tz': 'UTC+8（_cn 字段）', 'method': '毫秒时间戳与 _cn 字符串互验',
                   'result': f'最大偏差 {max(dd):.0f} 秒', 'verdict': '一致；K 线 candle_time_s 为 epoch 秒'})
    tr = read_csv(OUT / 'trades_enriched.csv')
    cal = read_csv(OUT / 'tz_calibration.csv')
    tzc = collections.Counter(c['tz_chosen_per_image'] for c in cal)
    for t in tr:
        if not t['open_utc']:
            continue
        o, c = parse_local(t['open_utc'], 0), parse_local(t['close_utc'], 0)
        lab = f"{t['side']} {t['lev_shown'] or t['lev_implied'] or '?'}x"
        add(o, 'screenshot', 'trade_open', t['trade_id'], t['account'], t['symbol'], t['side'], lab, 'second')
        add(c, 'screenshot', 'trade_close', t['trade_id'], t['account'], t['symbol'], t['side'],
            f"pnl={float(t['pnl_usdt']):,.0f} move={t['move_pct']}%", 'second')
    checks.append({'source': '币安仓位截图 (57 笔有时间)', 'field': '开/平仓时间（手机本地时区）', 'assumed_tz': '逐图校准',
                   'method': '±7/8/9 时区下均价是否落在 1 分钟 K 线内 + 截图时间必须早于推文',
                   'result': ', '.join(f'UTC+{k}: {v} 笔' for k, v in sorted(tzc.items())),
                   'verdict': '2026-11-10 截图为 UTC+9（同一笔单在两张图中相差 1 小时）'})
    for m in read_csv(INP / 'challenge_equity_milestones.csv'):
        add(parse_local(m['time_cn'], 8), 'challenge', 'equity_mark', m['round'], m['event'], '', '',
            f"{m['equity_usdt']} | {m['quote']}", 'minute')
    for d in FOMC:
        add(parse_local(d + ' 18:00', 0), 'macro', 'fomc', d, 'FOMC 利率决议', '', '', '', 'day')

    ev.sort(key=lambda e: e['_ts'])
    for e in ev:
        r = reg.get(e['ts_utc'][:10], {})
        e['btc_close'] = r.get('btc_close', '')
        e['btc_ret_30d_pct'] = r.get('ret_30d_pct', '')
        e['btc_regime'] = r.get('regime', '')
        e['btc_funding_8h_pct'] = r.get('funding_avg_8h_pct', '')
    fields = ['ts_utc', 'ts_cn', 'source', 'kind', 'id', 'category', 'symbols', 'stance', 'precision', 'text', 'extra',
              'btc_close', 'btc_ret_30d_pct', 'btc_regime', 'btc_funding_8h_pct']
    write_csv(OUT / 'timeline_events.csv', ev, fields)
    write_csv(OUT / 'time_alignment_checks.csv', checks)

    # monthly coverage matrix
    cov = collections.OrderedDict()
    for e in ev:
        m = e['ts_utc'][:7]
        c = cov.setdefault(m, collections.Counter())
        c[e['kind']] += 1
        if e['kind'] == 'x_post' and e['category'][:3] in ('7.1', '7.4', '1.2'):
            c['x_trade_post'] += 1
        if e['kind'] == 'live_session':
            c['live_hours'] += float(e['extra'].split('=')[1])
    rows = []
    for m, c in cov.items():
        days = [r for d, r in reg.items() if d.startswith(m)]
        regc = collections.Counter(r['regime'] for r in days if r['regime'])
        rows.append({'month': m, 'x_posts': c['x_post'], 'x_trade_posts': c['x_trade_post'], 'weibo_posts': c['weibo_post'],
                     'live_sessions': c['live_session'], 'live_hours': round(c['live_hours'], 1), 'live_slices': c['live_slice'],
                     'screenshot_trades': c['trade_open'],
                     'btc_month_ret_pct': round((days[-1]['btc_close'] / days[0]['btc_close'] - 1) * 100, 1) if days else '',
                     'regime_main': regc.most_common(1)[0][0] if regc else '',
                     'regime_days': ' '.join(f'{k}{v}' for k, v in regc.most_common())})
    write_csv(OUT / 'coverage_monthly.csv', rows)
    print('events', len(ev), 'months', len(rows))
    rc = collections.Counter(r['regime'] for r in reg.values() if r['regime'])
    print('regime days', rc)


if __name__ == '__main__':
    main()
