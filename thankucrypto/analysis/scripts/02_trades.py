"""Step 1b + 2: turn screenshot-transcribed positions into an aligned, enriched trade ledger.

1. Device-timezone calibration: the times on each Binance screenshot are in the phone's
   local zone (mostly UTC+8, but some screenshots are UTC+9). For every trade we test
   offsets {+7,+8,+9} and keep the one where the shown average entry/exit prices fall
   inside the 1-minute candles at the shown open/close times.
2. Enrichment: UTC times, holding time, notional, price move, implied leverage
   (ROI / price move), PnL arithmetic check, BTC move over the same holding window.
3. MFE / MAE from 1m (or 15m for long holds) Binance futures candles, measured from
   the average entry price.
4. Stop-and-reverse / chained-entry detection and first-pass profile statistics.
Outputs: output/trades_enriched.csv, output/tz_calibration.csv, output/trade_stats.json
"""
import datetime as dt
import json
import math
import random
import statistics as st
from common import INP, OUT, UTC, klines, parse_local, read_csv, write_csv, fnum, fmt_utc, fmt_cn

M = dt.timedelta(minutes=1)
ASSET_CLASS = {
    'BTCUSDT': 'BTC/ETH', 'ETHUSDT': 'BTC/ETH',
    'DOGEUSDT': '山寨/Meme', 'TRUMPUSDT': '山寨/Meme', 'MELANIAUSDT': '山寨/Meme', 'SLERFUSDT': '山寨/Meme',
    '牛来USDT': '山寨/Meme', 'ZENUSDT': '山寨/Meme', 'SUIUSDT': '山寨/Meme', 'LINKUSDT': '山寨/Meme',
    'SUSHIUSDT': '山寨/Meme', 'CUSDT': '山寨/Meme', 'WLFIUSDT': '山寨/Meme', 'CAKEUSDT': '山寨/Meme',
    'FLMUSDT': '山寨/Meme', 'ZECUSDT': '山寨/Meme', 'ALICEUSDT': '山寨/Meme', 'RAVEUSDT': '山寨/Meme',
    'ASTERUSDT': '山寨/Meme',
    'SNDKUSDT': '美股/传统资产', 'SKHYNIXUSDT': '美股/传统资产', 'MUUSDT': '美股/传统资产',
    'NVDAUSDT': '美股/传统资产', 'UNITREEUSDT': '美股/传统资产', 'CLUSDT': '美股/传统资产',
}


def tweet_time(image_path):
    """UTC post time decoded from the tweet snowflake id embedded in images/tw_<id>_<n>.jpg"""
    tid = int(image_path.split('tw_')[1].split('_')[0])
    return dt.datetime.fromtimestamp(((tid >> 22) + 1288834974657) / 1000, UTC)


def band_err(candles, t, price):
    near = [c for c in candles if t - 2 * M <= dt.datetime.fromtimestamp(c[0] / 1000, UTC) <= t + M]
    if not near:
        return None
    lo, hi = min(c[3] for c in near), max(c[2] for c in near)
    if lo <= price <= hi:
        return 0.0
    return min(abs(price - lo), abs(price - hi)) / price


def calibrate(t):
    cands = {}
    for h in (7, 8, 9):
        cands[h] = (parse_local(t['open_time_local'], h), parse_local(t['close_time_local'], h))
    o_min = min(v[0] for v in cands.values()); c_max = max(v[1] for v in cands.values())
    win_o = klines(t['symbol'], '1m', o_min - 5 * M, o_min + 3 * 60 * M)
    win_c = klines(t['symbol'], '1m', c_max - 3 * 60 * M, c_max + 5 * M)
    candles = {c[0]: c for c in win_o + win_c}
    cl = sorted(candles.values())
    res = {}
    for h, (o, c) in cands.items():
        eo, ec = band_err(cl, o, t['entry']), band_err(cl, c, t['exit'])
        res[h] = (eo if eo is not None else 9) + (ec if ec is not None else 9)
    hint = int(t['tz_hint'] or 8)
    best = min(res, key=lambda h: (round(res[h], 6), h != hint))
    return best, res


def mfe_mae(t, o, c):
    span = c - o
    interval = '1m' if span <= dt.timedelta(days=4) else '15m'
    cs = [k for k in klines(t['symbol'], interval, o, c)
          if o - M < dt.datetime.fromtimestamp(k[0] / 1000, UTC) <= c]
    if not cs:
        return None, None, interval
    hi, lo, e = max(k[2] for k in cs), min(k[3] for k in cs), t['entry']
    if t['side'] == 'long':
        return hi / e - 1, lo / e - 1, interval
    return 1 - lo / e, 1 - hi / e, interval


def px_at(symbol, when):
    ks = klines(symbol, '1m', when - 3 * M, when + 3 * M)
    best = min(ks, key=lambda k: abs(k[0] / 1000 - when.timestamp()))
    return best[4]


def wilson(k, n, z=1.96):
    if n == 0:
        return (None, None)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (c - h, c + h)


def boot_mean(xs, n=10000, seed=42):
    rnd = random.Random(seed)
    ms_ = sorted(st.mean(rnd.choices(xs, k=len(xs))) for _ in range(n))
    return ms_[int(0.025 * n)], ms_[int(0.975 * n)]


def summarize(rows, label):
    pn = [r['pnl'] for r in rows]
    if not pn:
        return {'group': label, 'n': 0}
    wins = [x for x in pn if x > 0]; losses = [x for x in pn if x < 0]
    gp, gl = sum(wins), -sum(losses)
    top = sorted(pn, reverse=True)
    mv = [r['move'] for r in rows]
    lo, hi = wilson(len(wins), len(pn))
    s = {
        'group': label, 'n': len(pn), 'wins': len(wins), 'losses': len(losses),
        'win_rate': len(wins) / len(pn), 'win_rate_ci95': [lo, hi],
        'avg_win': st.mean(wins) if wins else None, 'avg_loss': -st.mean(losses) if losses else None,
        'payoff_ratio': (st.mean(wins) / -st.mean(losses)) if wins and losses else None,
        'profit_factor': gp / gl if gl else None,
        'net_pnl': sum(pn), 'expectancy_usdt': st.mean(pn),
        'median_pnl': st.median(pn),
        'top1_share_of_gross_profit': top[0] / gp if gp else None,
        'top3_share_of_gross_profit': sum(top[:3]) / gp if gp else None,
        'net_pnl_ex_top3': sum(pn) - sum(top[:3]),
        'avg_move_pct': st.mean(mv) * 100, 'median_move_pct': st.median(mv) * 100,
        'move_win_avg_pct': st.mean([m for m in mv if m > 0]) * 100 if any(m > 0 for m in mv) else None,
        'move_loss_avg_pct': st.mean([m for m in mv if m < 0]) * 100 if any(m < 0 for m in mv) else None,
    }
    if len(pn) >= 8:
        s['expectancy_ci95_boot'] = boot_mean(pn)
    return s


def main():
    raw = read_csv(INP / 'screenshot_positions.csv')
    trades, calib = [], []
    # pass 1: per-trade errors; pass 2: one offset per screenshot (all cards on one screen share a clock)
    per_trade, per_image = {}, {}
    for r in raw:
        if r['open_time_local'] and r['close_time_local']:
            t0 = {'symbol': r['symbol'], 'open_time_local': r['open_time_local'], 'close_time_local': r['close_time_local'],
                  'entry': fnum(r['entry_avg']), 'exit': fnum(r['exit_avg']), 'tz_hint': r['tz_hint']}
            _, res = calibrate(t0)
            per_trade[r['trade_id']] = res
            agg = per_image.setdefault(r['source_image'], {7: 0.0, 8: 0.0, 9: 0.0})
            for h in agg:
                agg[h] += res[h]
    image_tz, image_feasible = {}, {}
    for img, agg in per_image.items():
        r0 = next(r for r in raw if r['source_image'] == img)
        hint = int(r0['tz_hint'] or 8)
        # hard constraint: the screenshot ("最新更新"/status-bar clock) must precede the tweet that carries it.
        tweet_utc = tweet_time(img)
        feas = [h for h in agg if parse_local(r0['screenshot_update_local'], h) <= tweet_utc + 2 * M]
        image_feasible[img] = feas
        image_tz[img] = min(feas or list(agg), key=lambda h: (round(agg[h], 4), h != hint))
    for r in raw:
        t = dict(r)
        t['entry'], t['exit'], t['qty'] = fnum(r['entry_avg']), fnum(r['exit_avg']), fnum(r['qty'])
        t['pnl'] = fnum(r['realized_pnl_usdt'])
        d = 1 if r['side'] == 'long' else -1
        t['dir'] = d
        t['move'] = d * (t['exit'] / t['entry'] - 1)
        t['notional'] = t['qty'] * t['entry']
        t['pnl_formula'] = d * (t['exit'] - t['entry']) * t['qty']
        t['pnl_residual'] = t['pnl'] - t['pnl_formula']          # fees + funding (+ rounding)
        roi = fnum(r['roi_pct_shown'])
        t['lev_implied'] = (roi / 100 / t['move']) if roi and abs(t['move']) > 1e-4 else None
        t['lev'] = fnum(r['leverage_shown']) or (round(t['lev_implied']) if t['lev_implied'] else None)
        t['asset_class'] = ASSET_CLASS.get(r['symbol'], '其他')
        t['open_utc'] = t['close_utc'] = None
        if r['open_time_local'] and r['close_time_local']:
            res = per_trade[r['trade_id']]
            best = image_tz[r['source_image']]
            t['tz_used'] = best
            calib.append({'trade_id': r['trade_id'], 'symbol': r['symbol'], 'source_image': r['source_image'],
                          'tz_hint': r['tz_hint'],
                          'err_+7': round(res[7], 5), 'err_+8': round(res[8], 5), 'err_+9': round(res[9], 5),
                          'trade_level_best': min(res, key=res.get),
                          'feasible_by_tweet_time': '/'.join(f'+{h}' for h in image_feasible[r['source_image']]),
                          'tz_chosen_per_image': best,
                          'agrees_with_hint': int(best == int(r['tz_hint']))})
            o, c = parse_local(r['open_time_local'], best), parse_local(r['close_time_local'], best)
            t['open_utc'], t['close_utc'] = o, c
            t['hold_h'] = (c - o).total_seconds() / 3600
            t['mfe'], t['mae'], t['mfe_interval'] = mfe_mae(t, o, c)
            if t['mfe'] is not None:
                t['capture'] = t['move'] / t['mfe'] if t['mfe'] > 1e-6 else None
                t['giveback_pct'] = (t['mfe'] - t['move']) * 100
            b0, b1 = px_at('BTCUSDT', o), px_at('BTCUSDT', c)
            t['btc_move_hold'] = b1 / b0 - 1
            t['btc_aligned'] = int((t['btc_move_hold'] > 0) == (d > 0))
        trades.append(t)

    # chained entries / stop-and-reverse (within 5 minutes of another trade's close, same account)
    timed = sorted([t for t in trades if t['open_utc']], key=lambda t: t['open_utc'])
    for t in timed:
        prev = [p for p in timed if p is not t and p['account'] == t['account'] and p['close_utc']
                and dt.timedelta(0) <= t['open_utc'] - p['close_utc'] <= dt.timedelta(minutes=5)]
        t['chained_after'] = prev[0]['trade_id'] if prev else ''
        t['chain_gap_s'] = int((t['open_utc'] - prev[0]['close_utc']).total_seconds()) if prev else ''
        t['prev_result'] = ('win' if prev[0]['pnl'] > 0 else 'loss') if prev else ''
        t['reverse'] = int(bool(prev) and prev[0]['symbol'] == t['symbol'] and prev[0]['side'] != t['side'])

    rows = []
    for t in trades:
        rows.append({
            'trade_id': t['trade_id'], 'account': t['account'], 'symbol': t['symbol'], 'asset_class': t['asset_class'],
            'side': t['side'], 'lev_shown': t['leverage_shown'], 'lev_implied': f"{t['lev_implied']:.1f}" if t['lev_implied'] else '',
            'open_utc': fmt_utc(t['open_utc']), 'close_utc': fmt_utc(t['close_utc']), 'open_cn': fmt_cn(t['open_utc']),
            'tz_used': t.get('tz_used', ''), 'hold_h': f"{t['hold_h']:.2f}" if t.get('hold_h') is not None else '',
            'entry': t['entry'], 'exit': t['exit'], 'qty': t['qty'], 'notional_usdt': round(t['notional']),
            'pnl_usdt': t['pnl'], 'pnl_formula': round(t['pnl_formula'], 2), 'pnl_residual': round(t['pnl_residual'], 2),
            'move_pct': round(t['move'] * 100, 3),
            'mfe_pct': round(t['mfe'] * 100, 3) if t.get('mfe') is not None else '',
            'mae_pct': round(t['mae'] * 100, 3) if t.get('mae') is not None else '',
            'capture': round(t['capture'], 3) if t.get('capture') is not None else '',
            'giveback_pct': round(t['giveback_pct'], 3) if t.get('giveback_pct') is not None else '',
            'btc_move_hold_pct': round(t['btc_move_hold'] * 100, 3) if t.get('btc_move_hold') is not None else '',
            'btc_aligned': t.get('btc_aligned', ''), 'chained_after': t.get('chained_after', ''),
            'chain_gap_s': t.get('chain_gap_s', ''), 'prev_result': t.get('prev_result', ''), 'reverse': t.get('reverse', ''),
            'notes': t['notes'], 'source_image': t['source_image'],
        })
    write_csv(OUT / 'trades_enriched.csv', rows)
    write_csv(OUT / 'tz_calibration.csv', calib)

    # ---------- statistics ----------
    def grp(f):
        g = {}
        for t in trades:
            g.setdefault(f(t), []).append(t)
        return g

    stats = {'all': summarize(trades, 'all')}
    stats['by_account'] = [summarize(v, k) for k, v in grp(lambda t: t['account']).items()]
    stats['by_side'] = [summarize(v, k) for k, v in grp(lambda t: t['side']).items()]
    stats['by_asset_class'] = [summarize(v, k) for k, v in grp(lambda t: t['asset_class']).items()]

    def hb(t):
        h = t.get('hold_h')
        if h is None: return '未知'
        return '<1h' if h < 1 else '1-6h' if h < 6 else '6-24h' if h < 24 else '>=24h'
    stats['by_hold_bucket'] = [summarize(v, k) for k, v in grp(hb).items()]
    timed = [t for t in trades if t.get('hold_h') is not None]
    stats['hold_hours'] = {'n': len(timed), 'median': st.median(t['hold_h'] for t in timed),
                           'p25': sorted(t['hold_h'] for t in timed)[len(timed) // 4],
                           'p75': sorted(t['hold_h'] for t in timed)[3 * len(timed) // 4],
                           'max': max(t['hold_h'] for t in timed),
                           'median_win': st.median(t['hold_h'] for t in timed if t['pnl'] > 0),
                           'median_loss': st.median(t['hold_h'] for t in timed if t['pnl'] < 0)}
    nt = [t['notional'] for t in trades]
    stats['notional_usdt'] = {'median': st.median(nt), 'max': max(nt), 'min': min(nt)}
    levs = [t['lev'] for t in trades if t['lev']]
    stats['leverage'] = {'n': len(levs), 'median': st.median(levs), 'max': max(levs),
                         'dist': {str(int(k)): levs.count(k) for k in sorted(set(levs))}}
    mf = [t for t in timed if t.get('mfe') is not None]
    stats['mfe_mae'] = {
        'n': len(mf),
        'median_mfe_pct': st.median(t['mfe'] for t in mf) * 100,
        'median_mae_pct': st.median(t['mae'] for t in mf) * 100,
        'winners_median_capture': st.median(t['capture'] for t in mf if t['pnl'] > 0 and t.get('capture') is not None),
        'winners_median_mae_pct': st.median(t['mae'] for t in mf if t['pnl'] > 0) * 100,
        'losers_median_mae_pct': st.median(t['mae'] for t in mf if t['pnl'] < 0) * 100,
        'losers_median_mfe_pct': st.median(t['mfe'] for t in mf if t['pnl'] < 0) * 100,
        'losers_with_mfe_over_1pct': sum(1 for t in mf if t['pnl'] < 0 and t['mfe'] > 0.01),
        'losers_n': sum(1 for t in mf if t['pnl'] < 0),
        'loss_exit_vs_mae_ratio_median': st.median(t['move'] / t['mae'] for t in mf if t['pnl'] < 0 and t['mae'] < 0),
    }
    ch = [t for t in timed if t.get('chained_after')]
    stats['chaining'] = {
        'timed_trades': len(timed), 'chained_within_5min': len(ch),
        'stop_and_reverse_same_symbol': sum(t['reverse'] for t in ch),
        'chained_after_loss': sum(1 for t in ch if t['prev_result'] == 'loss'),
        'chained_after_win': sum(1 for t in ch if t['prev_result'] == 'win'),
        'median_gap_s': st.median(t['chain_gap_s'] for t in ch) if ch else None,
    }
    al = [t for t in timed if t.get('btc_aligned') != '' and t.get('btc_move_hold') is not None]
    stats['btc_alignment'] = {
        'n': len(al), 'aligned_share': sum(t['btc_aligned'] for t in al) / len(al),
        'aligned_net_pnl': sum(t['pnl'] for t in al if t['btc_aligned']),
        'against_net_pnl': sum(t['pnl'] for t in al if not t['btc_aligned']),
        'aligned_win_rate': (lambda a: sum(1 for t in a if t['pnl'] > 0) / len(a))([t for t in al if t['btc_aligned']]),
        'against_win_rate': (lambda a: sum(1 for t in a if t['pnl'] > 0) / len(a) if a else None)([t for t in al if not t['btc_aligned']]),
    }
    # size after loss vs after win (consecutive trades, same account)
    after = {'win': [], 'loss': []}
    for acc in {t['account'] for t in timed}:
        seq = sorted([t for t in timed if t['account'] == acc], key=lambda t: t['open_utc'])
        for a, b in zip(seq, seq[1:]):
            after['win' if a['pnl'] > 0 else 'loss'].append(b['notional'] / a['notional'])
    stats['size_change_next_trade'] = {k: {'n': len(v), 'median_ratio': st.median(v) if v else None} for k, v in after.items()}
    stats['pnl_residual_check'] = {
        'median_abs_residual_share': st.median(abs(t['pnl_residual']) / abs(t['pnl']) for t in trades if t['pnl']),
        'note': '已实现盈亏 vs (平-开)*数量 的差，主要是手续费与资金费；接近0说明转录无误'}
    (OUT / 'trade_stats.json').write_text(json.dumps(stats, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
    print(json.dumps(stats['all'], ensure_ascii=False, indent=1, default=str))
    print('calibration:', sum(c['agrees_with_hint'] for c in calib), '/', len(calib), 'agree with hint')


if __name__ == '__main__':
    main()
