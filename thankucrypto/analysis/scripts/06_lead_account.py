"""Step 7 (selection bias) + Step 2 re-run on an UNBIASED sample: the public Binance lead-trader
account (portfolio 5075281354358777856), archived by the separate `following-trader` project.

A lead account cannot hide closed positions, so its position history is the full population for
its window (2026-07-09 → 2026-11-23). We use it to:
  1. verify the archive's clock (machine-local = UTC+8) against 1m candles;
  2. reconcile it with the screenshot ledger (which screenshots are actually this account?);
  3. measure what he chooses to post: P(screenshot | win/loss), P(X mention | win/loss);
  4. recompute the first-pass profile, MFE/MAE, chaining, size-after-result, BTC beta and regimes
     on the full population, side by side with the screenshot sample.

Input path: env LEAD_JOURNAL_DIR, default D:/code/git_hub/following-trader/data/journal
Outputs: output/lead_positions_enriched.csv, output/lead_reconciliation.csv, output/lead_disclosure.json,
         output/lead_profile.json
"""
import collections
import datetime as dt
import importlib.util
import json
import os
import pathlib
import statistics as st
from common import DATA, OUT, UTC, klines, parse_local, read_csv, read_jsonl, write_csv, fnum, fmt_utc, tz

LEAD_DIR = pathlib.Path(os.environ.get('LEAD_JOURNAL_DIR', 'D:/code/git_hub/following-trader/data/journal'))
M = dt.timedelta(minutes=1)

_spec = importlib.util.spec_from_file_location('trades02', pathlib.Path(__file__).with_name('02_trades.py'))
T2 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(T2)

CLASS = {'BTCUSDT': 'BTC/ETH', 'ETHUSDT': 'BTC/ETH', 'XAUUSDT': '美股/传统资产', 'CLUSDT': '美股/传统资产'}
for s in ('SKHYNIXUSDT', 'SKHYUSDT', 'MUUSDT', 'SNDKUSDT', 'SPCXUSDT', 'NVDAUSDT', 'MSTRUSDT', 'CRCLUSDT'):
    CLASS[s] = '美股/传统资产'
KEYWORDS = {
    'BTCUSDT': ['BTC', '大饼', '比特币'], 'ETHUSDT': ['ETH', '以太'], 'SKHYNIXUSDT': ['海力士', 'SKHYNIX', 'Hynix'],
    'SKHYUSDT': ['海力士', 'SKHY'], 'MUUSDT': ['美光', 'MU '], 'SNDKUSDT': ['闪迪', 'SanDisk', 'SNDK'],
    'ZECUSDT': ['ZEC'], 'HYPEUSDT': ['HYPE', 'hype'], 'SPCXUSDT': ['SpaceX', 'SPCX', '星舰'], 'XAUUSDT': ['黄金', 'XAU'],
    'CLUSDT': ['原油', 'CL '], 'NVDAUSDT': ['英伟达', 'NVDA'], '1000PEPEUSDT': ['PEPE', 'pepe'], 'ASTERUSDT': ['ASTER', 'Aster'],
    'ZAMAUSDT': ['ZAMA', 'zama'], 'NEIROUSDT': ['NEIRO'], 'MSTRUSDT': ['微策略', 'MSTR'], 'TRUMPUSDT': ['TRUMP', '特朗普币'],
    'DOGEUSDT': ['DOGE', '狗狗'], 'DASHUSDT': ['DASH'], 'UNIUSDT': ['UNI'], 'ONDOUSDT': ['ONDO'], 'CRCLUSDT': ['CRCL', 'Circle'],
}


def load():
    rows = read_csv(LEAD_DIR / 'positions.csv')
    out = []
    for r in rows:
        side = r['side'].lower()
        t = {'pid': r['position_id'], 'symbol': r['symbol'], 'side': side, 'dir': 1 if side == 'long' else -1,
             'lev': fnum(r['leverage']), 'entry': fnum(r['avg_cost']), 'exit': fnum(r['avg_close']),
             'pnl': fnum(r['realized_pnl']), 'roi': fnum(r['roi_pct']), 'notional': fnum(r['peak_notional']),
             'margin': fnum(r['margin_used']), 'open_local': r['opened'], 'close_local': r['closed'],
             'asset_class': CLASS.get(r['symbol'], '山寨/Meme'), 'n_orders': int(r['n_orders'] or 0)}
        t['move'] = t['dir'] * (t['exit'] / t['entry'] - 1)
        out.append(t)
    return out


def clock_check(ts_):
    """Same calibration as the screenshots: which offset puts avg prices inside the 1m candles?"""
    sample = [t for t in ts_ if t['symbol'] in ('BTCUSDT', 'ETHUSDT')][:20]
    tot = collections.Counter()
    for t in sample:
        _, res = T2.calibrate({'symbol': t['symbol'], 'open_time_local': t['open_local'], 'close_time_local': t['close_local'],
                               'entry': t['entry'], 'exit': t['exit'], 'tz_hint': '8'})
        for h, e in res.items():
            tot[h] += e
    return {f'+{h}': round(v, 4) for h, v in sorted(tot.items())}, len(sample)


def main():
    lead = load()
    chk, nchk = clock_check(lead)
    for t in lead:
        t['open_utc'], t['close_utc'] = parse_local(t['open_local'], 8), parse_local(t['close_local'], 8)
        t['hold_h'] = (t['close_utc'] - t['open_utc']).total_seconds() / 3600
    w0, w1 = min(t['open_utc'] for t in lead), max(t['close_utc'] for t in lead)

    # ---------- 2. reconcile with screenshots ----------
    shots = read_csv(OUT / 'trades_enriched.csv')
    recon, matched_pids = [], {}
    for s in shots:
        if not s['open_utc']:
            continue
        so = parse_local(s['open_utc'], 0)
        if not (w0 - dt.timedelta(hours=1) <= so <= w1):
            continue
        best = None
        for t in lead:
            if t['symbol'] != s['symbol'] or t['side'] != s['side']:
                continue
            gap = abs((t['open_utc'] - so).total_seconds())
            if gap <= 180 and abs(t['pnl'] - float(s['pnl_usdt'])) <= max(50, 0.02 * abs(t['pnl'])):
                best = t
        # mirror: same symbol & side opened within 15 min in the lead account, at a different size
        mirror = None
        if best is None:
            cands = [t for t in lead if t['symbol'] == s['symbol'] and t['side'] == s['side']
                     and abs((t['open_utc'] - so).total_seconds()) <= 900]
            mirror = min(cands, key=lambda t: abs((t['open_utc'] - so).total_seconds())) if cands else None
        hit = best or mirror
        recon.append({'trade_id': s['trade_id'], 'symbol': s['symbol'], 'side': s['side'], 'account_label': s['account'],
                      'open_utc': s['open_utc'], 'pnl_screenshot': s['pnl_usdt'], 'notional_screenshot': s['notional_usdt'],
                      'match': 'same_position' if best else 'mirror' if mirror else 'none',
                      'lead_position_id': hit['pid'] if hit else '',
                      'open_gap_s': int((hit['open_utc'] - so).total_seconds()) if hit else '',
                      'pnl_lead': round(hit['pnl'], 2) if hit else '',
                      'size_ratio_screenshot_over_lead': round(float(s['notional_usdt']) / hit['notional'], 2) if mirror else ''})
        if hit:
            matched_pids[hit['pid']] = s['trade_id']
    write_csv(OUT / 'lead_reconciliation.csv', recon)
    mir = [r for r in recon if r['match'] == 'mirror']

    # ---------- 3. disclosure: screenshots & X mentions ----------
    xs = read_jsonl(DATA / 'platforms/01_x_twitter/x_tweets_curated_3420.jsonl') + \
        read_jsonl(DATA / 'platforms/01_x_twitter/x_tweets_supplement_recovered.jsonl')
    posts = [(dt.datetime.fromtimestamp(((int(x['id']) >> 22) + 1288834974657) / 1000, UTC), x['text'],
              len(x.get('local_images') or [])) for x in xs]
    for t in lead:
        t['screenshot_posted'] = int(t['pid'] in matched_pids)
        kws = KEYWORDS.get(t['symbol'], [t['symbol'].replace('USDT', '')])
        a, b = t['open_utc'] - dt.timedelta(hours=1), t['close_utc'] + dt.timedelta(hours=48)
        hits = [p for p in posts if a <= p[0] <= b and any(k in p[1] for k in kws)]
        t['x_mentions'] = len(hits)
        t['x_mention_with_image'] = int(any(p[2] for p in hits))
    win = [t for t in lead if t['pnl'] > 0]; loss = [t for t in lead if t['pnl'] <= 0]
    big = sorted(lead, key=lambda t: -abs(t['pnl']))[:20]

    def rate(ts_, f):
        return sum(f(t) for t in ts_) / len(ts_) if ts_ else None
    disc = {
        'window_utc': [fmt_utc(w0), fmt_utc(w1)], 'n_lead_positions': len(lead),
        'clock_check_err_sum_by_offset': chk, 'clock_check_n': nchk,
        'screenshots_in_window': len(recon),
        'match_counts': dict(collections.Counter(r['match'] for r in recon)),
        'mirror_size_ratio_median': st.median(r['size_ratio_screenshot_over_lead'] for r in mir) if mir else None,
        'mirror_same_outcome_sign': sum(1 for r in mir if (float(r['pnl_screenshot']) > 0) == (r['pnl_lead'] > 0)) / len(mir) if mir else None,
        'mirror_open_gap_s_median': st.median(r['open_gap_s'] for r in mir) if mir else None,
        'note': 'screenshot_posted = 该笔带单仓位（或其主账户镜像单）被晒过截图',
        'screenshot_post_rate': {'win': rate(win, lambda t: t['screenshot_posted']), 'loss': rate(loss, lambda t: t['screenshot_posted']),
                                 'top20_abs_pnl': rate(big, lambda t: t['screenshot_posted'])},
        'posted_pnl_share': {
            'of_gross_profit': sum(t['pnl'] for t in win if t['screenshot_posted']) / sum(t['pnl'] for t in win),
            'of_gross_loss': sum(t['pnl'] for t in loss if t['screenshot_posted']) / sum(t['pnl'] for t in loss)},
        'x_mention_rate_48h': {'win': rate(win, lambda t: t['x_mentions'] > 0), 'loss': rate(loss, lambda t: t['x_mentions'] > 0)},
        'x_mention_with_image_rate': {'win': rate(win, lambda t: t['x_mention_with_image']), 'loss': rate(loss, lambda t: t['x_mention_with_image'])},
        'by_pnl_quintile': [],
    }
    srt = sorted(lead, key=lambda t: t['pnl'])
    q = len(srt) // 5
    for i in range(5):
        g = srt[i * q:(i + 1) * q] if i < 4 else srt[4 * q:]
        disc['by_pnl_quintile'].append({'quintile': i + 1, 'pnl_range': [round(g[0]['pnl']), round(g[-1]['pnl'])], 'n': len(g),
                                        'screenshot_rate': rate(g, lambda t: t['screenshot_posted']),
                                        'x_mention_rate': rate(g, lambda t: t['x_mentions'] > 0)})
    (OUT / 'lead_disclosure.json').write_text(json.dumps(disc, ensure_ascii=False, indent=1), encoding='utf-8')

    # ---------- 4. full-population profile ----------
    for t in lead:
        t['mfe'], t['mae'], _ = T2.mfe_mae(t, t['open_utc'], t['close_utc'])
        if t['mfe'] is not None:
            t['capture'] = t['move'] / t['mfe'] if t['mfe'] > 1e-6 else None
        b0, b1 = T2.px_at('BTCUSDT', t['open_utc']), T2.px_at('BTCUSDT', t['close_utc'])
        t['btc_move_hold'] = b1 / b0 - 1
        t['btc_aligned'] = int((t['btc_move_hold'] > 0) == (t['dir'] > 0))
    seq = sorted(lead, key=lambda t: t['open_utc'])
    for t in seq:
        prev = [p for p in seq if p is not t and dt.timedelta(0) <= t['open_utc'] - p['close_utc'] <= dt.timedelta(minutes=5)]
        t['chained_after'] = prev[-1]['pid'] if prev else ''
        t['prev_result'] = ('win' if prev[-1]['pnl'] > 0 else 'loss') if prev else ''
        t['reverse'] = int(bool(prev) and prev[-1]['symbol'] == t['symbol'] and prev[-1]['side'] != t['side'])

    def prof(ts_, label):
        s = T2.summarize(ts_, label)
        mf = [t for t in ts_ if t.get('mfe') is not None]
        s['hold_median_h'] = st.median(t['hold_h'] for t in ts_)
        s['hold_median_win_h'] = st.median(t['hold_h'] for t in ts_ if t['pnl'] > 0)
        s['hold_median_loss_h'] = st.median(t['hold_h'] for t in ts_ if t['pnl'] <= 0)
        s['long_share'] = sum(1 for t in ts_ if t['side'] == 'long') / len(ts_)
        s['notional_median'] = st.median(t['notional'] for t in ts_)
        s['notional_median_win'] = st.median(t['notional'] for t in ts_ if t['pnl'] > 0)
        s['notional_median_loss'] = st.median(t['notional'] for t in ts_ if t['pnl'] <= 0)
        if mf:
            lo = [t for t in mf if t['pnl'] <= 0]
            s['mfe_mae'] = {'n': len(mf),
                            'winners_median_capture': st.median(t['capture'] for t in mf if t['pnl'] > 0 and t.get('capture') is not None),
                            'winners_median_mae_pct': st.median(t['mae'] for t in mf if t['pnl'] > 0) * 100,
                            'losers_median_mae_pct': st.median(t['mae'] for t in lo) * 100 if lo else None,
                            'losers_median_mfe_pct': st.median(t['mfe'] for t in lo) * 100 if lo else None,
                            'losers_with_mfe_over_1pct': sum(1 for t in lo if t['mfe'] > 0.01), 'losers_n': len(lo),
                            'loss_exit_vs_mae_median': st.median(t['move'] / t['mae'] for t in lo if t['mae'] < 0) if lo else None}
        al = [t for t in ts_ if 'btc_aligned' in t]
        if al:
            s['btc_aligned_share'] = sum(t['btc_aligned'] for t in al) / len(al)
            s['btc_aligned_net'] = sum(t['pnl'] for t in al if t['btc_aligned'])
            s['btc_against_net'] = sum(t['pnl'] for t in al if not t['btc_aligned'])
        return s

    for t in lead:
        t.setdefault('notional', 0)
    out = {'lead_all': prof(lead, 'lead_all'),
           'lead_screenshotted': prof([t for t in lead if t['screenshot_posted']], 'lead_screenshotted'),
           'lead_not_screenshotted': prof([t for t in lead if not t['screenshot_posted']], 'lead_not_screenshotted'),
           'by_asset_class': [prof(v, k) for k, v in collections.defaultdict(list, {
               c: [t for t in lead if t['asset_class'] == c] for c in {t['asset_class'] for t in lead}}).items()],
           'by_side': [prof([t for t in lead if t['side'] == sd], sd) for sd in ('long', 'short')]}
    ch = [t for t in lead if t['chained_after']]
    out['chaining'] = {'n': len(lead), 'chained_within_5min': len(ch), 'reverse_same_symbol': sum(t['reverse'] for t in ch),
                       'after_loss': sum(1 for t in ch if t['prev_result'] == 'loss'),
                       'after_loss_net_pnl': sum(t['pnl'] for t in ch if t['prev_result'] == 'loss'),
                       'after_loss_win_rate': (lambda a: sum(1 for t in a if t['pnl'] > 0) / len(a) if a else None)(
                           [t for t in ch if t['prev_result'] == 'loss'])}
    after = {'win': [], 'loss': []}
    for a, b in zip(seq, seq[1:]):
        after['win' if a['pnl'] > 0 else 'loss'].append(b['notional'] / a['notional'])
    out['size_change_next_trade'] = {k: {'n': len(v), 'median_ratio': st.median(v)} for k, v in after.items()}
    out['leverage_dist'] = dict(sorted(collections.Counter(int(t['lev']) for t in lead).items()))

    # daily realized PnL (CN day) vs BTC CN-day return, all calendar days in window (0 if no close)
    h = klines('BTCUSDT', '1h', w0 - dt.timedelta(days=2), w1 + dt.timedelta(days=2))
    hc = {dt.datetime.fromtimestamp(k[0] / 1000, UTC): k[4] for k in h}
    daily = collections.defaultdict(float)
    for t in lead:
        daily[t['close_utc'].astimezone(tz(8)).strftime('%Y-%m-%d')] += t['pnl']
    d0 = w0.astimezone(tz(8)).date(); d1 = w1.astimezone(tz(8)).date()
    xs_, ys_, ab_ = [], [], []
    d = d0
    while d <= d1:
        a = dt.datetime(d.year, d.month, d.day, tzinfo=tz(8)).astimezone(UTC) - dt.timedelta(hours=1)
        b = a + dt.timedelta(hours=24)
        if a in hc and b in hc:
            r = (hc[b] / hc[a] - 1) * 100
            xs_.append(r); ys_.append(daily.get(d.isoformat(), 0.0)); ab_.append(abs(r))
        d += dt.timedelta(days=1)
    a_, b_, r2, tb = T2_ols(xs_, ys_)
    a2, b2, r22, t2 = T2_ols(ab_, ys_)
    active = [y for y in ys_ if y != 0]
    out['daily_beta_cn_day'] = {'days': len(xs_), 'active_days': len(active),
                                'active_day_win_rate': sum(1 for y in active if y > 0) / len(active),
                                'usd_per_1pct_btc': b_, 'intercept_usd_per_day': a_, 'r2': r2, 't_beta': tb,
                                'vs_abs_btc_move': {'usd_per_1pct': b2, 'r2': r22, 't': t2},
                                'btc_window_return_pct': (hc[max(hc)] / hc[min(hc)] - 1) * 100}
    reg = {r['date_utc']: r['regime'] for r in read_csv(OUT / 'btc_regimes_daily.csv')}
    rg = collections.defaultdict(list)
    for t in lead:
        rg[reg.get(t['open_utc'].strftime('%Y-%m-%d'), '')].append(t)
    out['by_regime'] = {k: {'n': len(v), 'win_rate': sum(1 for t in v if t['pnl'] > 0) / len(v), 'net': sum(t['pnl'] for t in v),
                            'long': sum(1 for t in v if t['side'] == 'long'), 'short': sum(1 for t in v if t['side'] == 'short')}
                        for k, v in rg.items()}
    (OUT / 'lead_profile.json').write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding='utf-8')

    write_csv(OUT / 'lead_positions_enriched.csv', [{
        'position_id': t['pid'], 'symbol': t['symbol'], 'asset_class': t['asset_class'], 'side': t['side'], 'lev': t['lev'],
        'open_utc': fmt_utc(t['open_utc']), 'close_utc': fmt_utc(t['close_utc']), 'hold_h': round(t['hold_h'], 2),
        'entry': t['entry'], 'exit': t['exit'], 'notional_peak': round(t['notional']), 'pnl_usdt': round(t['pnl'], 2),
        'roi_pct': t['roi'], 'move_pct': round(t['move'] * 100, 3),
        'mfe_pct': round(t['mfe'] * 100, 3) if t.get('mfe') is not None else '',
        'mae_pct': round(t['mae'] * 100, 3) if t.get('mae') is not None else '',
        'capture': round(t['capture'], 3) if t.get('capture') is not None else '',
        'btc_move_hold_pct': round(t['btc_move_hold'] * 100, 3), 'btc_aligned': t['btc_aligned'],
        'chained_after': t['chained_after'], 'prev_result': t['prev_result'], 'reverse': t['reverse'],
        'screenshot_trade_id': matched_pids.get(t['pid'], ''), 'x_mentions_48h': t['x_mentions'],
        'x_mention_with_image': t['x_mention_with_image']} for t in seq])
    print(json.dumps(disc, ensure_ascii=False, indent=1))
    print(json.dumps({k: out[k] for k in ('lead_all', 'lead_screenshotted', 'chaining', 'size_change_next_trade',
                                          'daily_beta_cn_day', 'by_regime', 'leverage_dist')}, ensure_ascii=False, indent=1, default=str))


def fig6():
    spec = importlib.util.spec_from_file_location('charts05', pathlib.Path(__file__).with_name('05_regime_and_charts.py'))
    C = importlib.util.module_from_spec(spec); spec.loader.exec_module(C)
    rows = read_csv(OUT / 'lead_positions_enriched.csv')
    rows.sort(key=lambda r: r['close_utc'])
    W, L, R, top, bot = 1000, 80, 30, 60, 380
    sv = C.SVG(W, 440, f'图6  带单账户全量 {len(rows)} 笔的累计已实现盈亏，圆点 = 他晒过截图的那几笔')
    t0 = C.d2n(rows[0]['close_utc']); t1 = C.d2n(rows[-1]['close_utc']) + 1
    tn = lambda s: C.d2n(s) + int(s[11:13]) / 24
    X = lambda v: L + (v - t0) / (t1 - t0) * (W - L - R)
    cum, pts = 0.0, []
    for r in rows:
        cum += float(r['pnl_usdt']); pts.append((tn(r['close_utc']), cum, r))
    lo, hi = min(0, min(p[1] for p in pts)), max(p[1] for p in pts) * 1.08
    Y = lambda v: bot - (v - lo) / (hi - lo) * (bot - top)
    for v in (0, 500_000, 1_000_000, 1_500_000, 2_000_000, 2_500_000):
        if v <= hi:
            sv.line(L, Y(v), W - R, Y(v), 'axis' if v == 0 else 'grid'); sv.text(L - 6, Y(v) + 4, C.fmt_money(v), 10, 'mu', 'end')
    sv.path([(X(t), Y(v)) for t, v, _ in pts], 'ink', 1.5)
    for t, v, r in pts:
        if r['screenshot_trade_id']:
            p = float(r['pnl_usdt'])
            sv.circle(X(t), Y(v), 5, 's1' if p > 0 else 'neg', f"{r['screenshot_trade_id']} {r['symbol']} {C.fmt_money(p)}")
    for m in ('2026-08-01', '2026-09-01', '2026-10-01', '2026-11-01'):
        sv.text(X(C.d2n(m)), bot + 18, m[:7], 10, 'mu', 'middle')
    sv.rect(L, 40, 10, 10, 's1', 2); sv.text(L + 14, 49, '晒过的盈利单', 10)
    sv.rect(L + 110, 40, 10, 10, 'neg', 2); sv.text(L + 124, 49, '晒过的亏损单', 10)
    sv.text(W - R, 49, '按平仓时间累计（USDT）；数据：following-trader 带单归档', 10, 'mu', 'end')
    sv.save('fig6_lead_cum_pnl.svg', '带单账户全量累计盈亏与晒单位置')


def T2_ols(x, y):
    mx, my = st.mean(x), st.mean(y)
    sxx = sum((a - mx) ** 2 for a in x)
    b = sum((a - mx) * (c - my) for a, c in zip(x, y)) / sxx
    a = my - b * mx
    ss_res = sum((c - a - b * xx) ** 2 for xx, c in zip(x, y)); ss_tot = sum((c - my) ** 2 for c in y)
    return a, b, 1 - ss_res / ss_tot, b / ((ss_res / (len(x) - 2) / sxx) ** 0.5)


if __name__ == '__main__':
    main()
    fig6()
