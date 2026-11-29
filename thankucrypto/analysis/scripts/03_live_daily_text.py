"""Step 2 (cont.) + 6 (first look): 1WU live challenge equity, live directional calls vs base rate,
daily-PnL calendars vs BTC (beta first look), and the vocabulary / leverage he actually uses.

Outputs: output/challenge_rounds.json, output/live_call_hitrate.json, output/daily_pnl_stats.json,
         output/keyword_freq.csv, output/leverage_mentions.csv, output/blowup_posts.csv
"""
import collections
import datetime as dt
import json
import re
import statistics as st
from common import DATA, INP, OUT, UTC, klines, load_daily, parse_local, read_csv, read_jsonl, write_csv, fnum, tz

P = DATA / 'platforms'


# ---------------- 1. challenge equity ----------------
def challenge():
    ms_ = read_csv(INP / 'challenge_equity_milestones.csv')
    btc = load_daily('BTCUSDT')
    out = {}
    for rnd in ('R1', 'R2'):
        rows = [r for r in ms_ if r['round'] == rnd]
        pts = [(parse_local(r['time_cn'], 8), float(r['equity_usdt'])) for r in rows
               if r['equity_usdt'] and not r['event'].startswith('claim')]
        pts.sort()
        wd = sum(float(r['event'].split(':')[1]) for r in rows if r['event'].startswith('withdraw'))
        peak, mdd, run_peak, peak_t = 0, 0, 0, None
        for t, v in pts:
            if v > run_peak:
                run_peak, peak_t_c = v, t
            mdd = min(mdd, v / run_peak - 1)
            if v > peak:
                peak, peak_t = v, t
        t0, t1 = pts[0][0], pts[-1][0]
        b0, b1 = btc[t0.strftime('%Y-%m-%d')], btc[t1.strftime('%Y-%m-%d')]
        out[rnd] = {
            'start_cn': t0.astimezone(tz(8)).strftime('%Y-%m-%d %H:%M'), 'end_cn': t1.astimezone(tz(8)).strftime('%Y-%m-%d %H:%M'),
            'days': round((t1 - t0).total_seconds() / 86400, 1),
            'start_equity': pts[0][1], 'peak_equity': peak, 'peak_cn': peak_t.astimezone(tz(8)).strftime('%Y-%m-%d'),
            'last_observed_equity': pts[-1][1], 'withdrawn_total': wd,
            'value_multiple_incl_withdrawals': (pts[-1][1] + wd) / pts[0][1],
            'max_drawdown_observed_points': mdd,
            'btc_return_same_window': b1 / b0 - 1, 'btc_start': b0, 'btc_end': b1,
            'n_points': len(pts),
            'offline_claims': [r['quote'] for r in rows if r['event'].startswith('claim')],
        }
    (OUT / 'challenge_rounds.json').write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding='utf-8')
    return out


# ---------------- 2. live directional calls vs base rate ----------------
def live_calls():
    sl = read_jsonl(P / '04_binance_square_lives/binance_lives_slices_1337_pure.jsonl')
    pairs, uncond = [], collections.defaultdict(list)
    for s in sl:
        stance = s['curated_annotation']['stance']
        for h in s.get('hindsight_24h') or []:
            r = h.get('post_24h_pct_vs_speak')
            if r is None:
                continue
            uncond[h['symbol']].append(r)
            if stance in ('做多', '做空'):
                pairs.append((s['date_cn'], h['symbol'], 1 if stance == '做多' else -1, r))

    def evaluate(sub):
        if not sub:
            return None
        hits = sum(1 for _, sym, d, r in sub if d * r > 0)
        base = st.mean(sum(1 for x in uncond[sym] if d * x > 0) / len(uncond[sym]) for _, sym, d, r in sub)
        return {'n_calls': len(sub), 'hit_rate': hits / len(sub), 'base_rate_same_symbols': base,
                'excess_hit_rate': hits / len(sub) - base,
                'mean_signed_24h_ret_pct': st.mean(d * r for _, sym, d, r in sub),
                'mean_unconditional_signed_ret_pct': st.mean(
                    d * st.mean(uncond[sym]) for _, sym, d, r in sub),
                'distinct_days': len({x[0] for x in sub}),
                'long_calls': sum(1 for x in sub if x[2] > 0), 'short_calls': sum(1 for x in sub if x[2] < 0)}

    res = {'all': evaluate(pairs),
           'btc_eth': evaluate([p for p in pairs if p[1] in ('BTC', 'ETH')]),
           'others': evaluate([p for p in pairs if p[1] not in ('BTC', 'ETH')])}
    stance_counts = collections.Counter(s['curated_annotation']['stance'] for s in sl)
    res['stance_counts_all_slices'] = dict(stance_counts)
    btc_h = [r for r in uncond['BTC']]
    res['btc_unconditional_24h'] = {'n': len(btc_h), 'share_down': sum(1 for x in btc_h if x < 0) / len(btc_h),
                                    'mean_pct': st.mean(btc_h)}
    (OUT / 'live_call_hitrate.json').write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding='utf-8')
    return res


# ---------------- 3. daily PnL calendars vs BTC ----------------
def ols(x, y):
    mx, my = st.mean(x), st.mean(y)
    sxx = sum((a - mx) ** 2 for a in x)
    b = sum((a - mx) * (c - my) for a, c in zip(x, y)) / sxx
    a = my - b * mx
    ss_res = sum((c - a - b * xx) ** 2 for xx, c in zip(x, y))
    ss_tot = sum((c - my) ** 2 for c in y)
    r2 = 1 - ss_res / ss_tot
    se_b = (ss_res / (len(x) - 2) / sxx) ** 0.5
    return a, b, r2, b / se_b


def daily():
    rows = read_csv(INP / 'screenshot_daily_pnl.csv')
    btc = load_daily('BTCUSDT')
    days = sorted(btc)
    ret_utc = {d: btc[d] / btc[days[i - 1]] - 1 for i, d in enumerate(days) if i}
    # CN-calendar-day (UTC+8) BTC return from hourly candles, for the full month 2026-08
    h = klines('BTCUSDT', '1h', dt.datetime(2026, 7, 31, 15, tzinfo=UTC), dt.datetime(2026, 9, 1, 17, tzinfo=UTC))
    hc = {dt.datetime.fromtimestamp(k[0] / 1000, UTC): k[4] for k in h}
    def cn_ret(d):
        day = dt.datetime.strptime(d, '%Y-%m-%d').replace(tzinfo=tz(8))
        a, b = day.astimezone(UTC) - dt.timedelta(hours=1), day.astimezone(UTC) + dt.timedelta(hours=23)
        return hc[b] / hc[a] - 1 if a in hc and b in hc else None

    out = {}
    aug = [r for r in rows if r['date'].startswith('2026-08')]
    pn = [float(r['daily_pnl_usd']) for r in aug]
    w, l = [x for x in pn if x > 0], [x for x in pn if x < 0]
    out['2026-08_full_month'] = {
        'days': len(pn), 'win_days': len(w), 'loss_days': len(l), 'day_win_rate': len(w) / len(pn),
        'avg_win_day': st.mean(w), 'avg_loss_day': -st.mean(l), 'payoff': st.mean(w) / -st.mean(l),
        'net': sum(pn), 'best_day': max(pn), 'worst_day': min(pn),
        'top5_days_share_of_net': sum(sorted(pn, reverse=True)[:5]) / sum(pn),
        'stdev_day': st.pstdev(pn),
    }
    for label, rf in (('utc_day', lambda d: ret_utc.get(d)), ('cn_day', cn_ret)):
        xs, ys, ab = [], [], []
        for r in aug:
            x = rf(r['date'])
            if x is not None:
                xs.append(x * 100); ys.append(float(r['daily_pnl_usd'])); ab.append(abs(x) * 100)
        a, b, r2, tstat = ols(xs, ys)
        a2, b2, r22, t2 = ols(ab, ys)
        out['2026-08_full_month'][f'beta_{label}'] = {
            'n': len(xs), 'usd_per_1pct_btc': b, 'intercept_usd_per_day': a, 'r2': r2, 't_beta': tstat,
            'vs_abs_btc_move': {'usd_per_1pct_abs_move': b2, 'r2': r22, 't': t2},
            'btc_month_return_pct': sum(xs)}
    allp = [float(r['daily_pnl_usd']) for r in rows]
    out['all_calendars_pooled'] = {'days': len(allp), 'win_days': sum(1 for x in allp if x > 0),
                                   'day_win_rate': sum(1 for x in allp if x > 0) / len(allp),
                                   'note': '除2026-08外均为本人挑选的“好周”截图，存在明显选择偏差'}
    (OUT / 'daily_pnl_stats.json').write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding='utf-8')
    return out


# ---------------- 4. vocabulary & leverage ----------------
TERMS = {
    '结构/均线': ['MA120', 'M120', '均线', 'EMA', '新高', '新低', '突破', '跌破', '双顶', '画门', '支撑', '压力', '维加斯', '布林', '日线', '四小时', '15分钟'],
    '资金/筹码': ['资金费', '费率', '持仓量', 'OI', '爆仓', '筹码', '庄', '深度', '流动性', '汇率'],
    '跨市场/宏观/事件': ['美股', '英伟达', '美光', '海力士', '原油', '黄金', '伊朗', '特朗普', '微策略', '期权', '消息', '调查', '充提', '上线', '下架'],
    '风控/执行': ['止损', '保本', '止盈', '爆仓价', '杠杆', '仓位', '加仓', '滚仓', '反手', '提现', '出金', '复利'],
}


def vocab():
    tr = read_jsonl(P / '04_binance_square_lives/binance_lives_transcripts_3337_blocks.jsonl')
    live_text = ''.join(b['text'] for b in tr)
    xs = read_jsonl(P / '01_x_twitter/x_tweets_curated_3420.jsonl')
    x_text = ''.join(t['text'] for t in xs)
    wb = read_jsonl(P / '02_weibo/weibo_exclusive_943.jsonl')
    w_text = ''.join(t['text'] for t in wb)
    rows = []
    for g, terms in TERMS.items():
        for term in terms:
            def cnt(txt):
                return txt.count(term) if term != 'OI' else len(re.findall(r'(?<![A-Za-z])OI(?![A-Za-z])', txt))
            rows.append({'group': g, 'term': term,
                         'live_per_100k_chars': round(cnt(live_text) / len(live_text) * 1e5, 2),
                         'x_per_100k_chars': round(cnt(x_text) / len(x_text) * 1e5, 2),
                         'weibo_per_100k_chars': round(cnt(w_text) / len(w_text) * 1e5, 2),
                         'live_count': cnt(live_text), 'x_count': cnt(x_text), 'weibo_count': cnt(w_text)})
    write_csv(OUT / 'keyword_freq.csv', rows)

    cn = {'一': 1, '两': 2, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9, '十': 10,
          '二十': 20, '三十': 30, '五十': 50, '一百': 100, '零点五': 0.5}
    pat = re.compile(r'(\d{1,3}(?:\.\d+)?|零点五|一百|五十|三十|二十|十|[一两二三四五六七八九])\s*(?:倍|[xX](?![A-Za-z]))')
    lev = collections.Counter()
    for b in tr:
        for m in pat.finditer(b['text']):
            ctx = b['text'][max(0, m.start() - 12): m.end() + 6]
            if not re.search(r'杠杆|开|空|多|仓|爆|倍杠杆', ctx):
                continue
            v = m.group(1)
            v = float(v) if v[0].isdigit() else cn.get(v)
            if v and v <= 125:
                lev[v] += 1
    write_csv(OUT / 'leverage_mentions.csv', [{'leverage': k, 'mentions_in_live': v} for k, v in sorted(lev.items())])

    blow = []
    rx = re.compile(r'又爆了|爆仓了|亏完了|全亏完|归零了|倒欠|已经无了|爆了，|只剩.{0,4}(?:wu|WU|万U|U)')
    btc = load_daily('BTCUSDT')
    for t in xs:
        if rx.search(t['text']):
            blow.append({'date_utc': t['date'], 'topic': t['topicCode'], 'text': t['text'][:120].replace('\n', ' / '),
                         'btc_close': btc.get(t['date'][:10], '')})
    write_csv(OUT / 'blowup_posts.csv', blow)
    return rows, lev, blow


if __name__ == '__main__':
    print(json.dumps(challenge(), ensure_ascii=False, indent=1))
    print(json.dumps(live_calls(), ensure_ascii=False, indent=1))
    print(json.dumps(daily(), ensure_ascii=False, indent=1))
    rows, lev, blow = vocab()
    print('leverage mentions', sorted(lev.items()))
    print('blowup-like posts', len(blow))
