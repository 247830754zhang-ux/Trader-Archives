"""Step 6 (first look) + figures.

- Trades and daily PnL split by BTC regime (MA120 rule from 04_timeline.py).
- Static SVG figures for the report (light/dark aware via prefers-color-scheme).
Outputs: output/regime_breakdown.json, output/fig*.svg
"""
import collections
import datetime as dt
import json
import math
import statistics as st
from common import INP, OUT, read_csv, parse_local

REG = {r['date_utc']: r for r in read_csv(OUT / 'btc_regimes_daily.csv')}
TR = read_csv(OUT / 'trades_enriched.csv')


# ---------------- regime breakdown ----------------
def breakdown():
    g = collections.defaultdict(list)
    for t in TR:
        d = (t['open_utc'] or '')[:10]
        if not d:
            continue
        g[REG[d]['regime']].append(t)
    out = {'trades_by_regime': {}}
    for k, v in g.items():
        pn = [float(t['pnl_usdt']) for t in v]
        out['trades_by_regime'][k] = {
            'n': len(v), 'win_rate': sum(1 for x in pn if x > 0) / len(pn), 'net_pnl': sum(pn),
            'long': sum(1 for t in v if t['side'] == 'long'), 'short': sum(1 for t in v if t['side'] == 'short'),
            'net_long': sum(float(t['pnl_usdt']) for t in v if t['side'] == 'long'),
            'net_short': sum(float(t['pnl_usdt']) for t in v if t['side'] == 'short')}
    dp = read_csv(INP / 'screenshot_daily_pnl.csv')
    dg = collections.defaultdict(list)
    for r in dp:
        dg[REG[r['date']]['regime']].append(float(r['daily_pnl_usd']))
    out['calendar_days_by_regime'] = {k: {'days': len(v), 'win_days': sum(1 for x in v if x > 0), 'net': sum(v)}
                                      for k, v in dg.items()}
    total = collections.Counter(r['regime'] for r in REG.values() if r['regime'] and r['date_utc'] >= '2024-12-01')
    out['regime_days_since_2024_12'] = dict(total)
    (OUT / 'regime_breakdown.json').write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding='utf-8')
    return out


# ---------------- tiny SVG toolkit ----------------
STYLE = """<style>
.bg{fill:#fcfcfb}.t1{fill:#0b0b0b}.t2{fill:#52514e}.mu{fill:#898781}
.grid{stroke:#e1e0d9;stroke-width:1}.axis{stroke:#c3c2b7;stroke-width:1}
.s1{stroke:#2a78d6;fill:#2a78d6}.s2{stroke:#eb6834;fill:#eb6834}.neg{stroke:#e34948;fill:#e34948}
.ink{stroke:#52514e;fill:#52514e}.gray{stroke:#c3c2b7;fill:#c3c2b7}
.ring{stroke:#fcfcfb}
text{font-family:system-ui,-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
@media (prefers-color-scheme:dark){
.bg{fill:#1a1a19}.t1{fill:#f0efec}.t2{fill:#c3c2b7}.grid{stroke:#2c2c2a}.axis{stroke:#383835}
.s1{stroke:#3987e5;fill:#3987e5}.s2{stroke:#d95926;fill:#d95926}.neg{stroke:#e66767;fill:#e66767}
.ink{stroke:#c3c2b7;fill:#c3c2b7}.gray{stroke:#383835;fill:#383835}.ring{stroke:#1a1a19}}
</style>"""


class SVG:
    def __init__(self, w, h, title):
        self.w, self.h, self.el = w, h, []
        self.el.append(f'<rect class="bg" x="0" y="0" width="{w}" height="{h}" rx="8"/>')
        self.text(16, 26, title, 15, 't1', weight=600)

    def text(self, x, y, s, size=11, cls='t2', anchor='start', weight=400):
        s = str(s).replace('&', '&amp;').replace('<', '&lt;')
        self.el.append(f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" class="{cls}" text-anchor="{anchor}" font-weight="{weight}">{s}</text>')

    def line(self, x1, y1, x2, y2, cls='grid', w=None, dash=None):
        extra = (f' stroke-width="{w}"' if w else '') + (f' stroke-dasharray="{dash}"' if dash else '')
        self.el.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" class="{cls}"{extra}/>')

    def path(self, pts, cls='s1', w=2):
        d = ' '.join(('M' if i == 0 else 'L') + f'{x:.1f},{y:.1f}' for i, (x, y) in enumerate(pts))
        self.el.append(f'<path d="{d}" class="{cls}" fill="none" stroke-width="{w}" stroke-linejoin="round" stroke-linecap="round" style="fill:none"/>')

    def circle(self, x, y, r, cls='s1', title=None):
        t = f'<title>{title}</title>' if title else ''
        self.el.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" class="{cls} ring" stroke-width="1.5" style="stroke:var(--r)">{t}</circle>'
                       .replace(' style="stroke:var(--r)"', ''))

    def rect(self, x, y, w, h, cls='s1', rx=0, title=None):
        t = f'<title>{title}</title>' if title else ''
        self.el.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{max(w, 0.5):.1f}" height="{max(h, 0.5):.1f}" rx="{rx}" class="{cls}" stroke="none">{t}</rect>')

    def save(self, name, desc):
        body = '\n'.join(self.el)
        (OUT / name).write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" width="{self.w}" height="{self.h}" role="img" aria-label="{desc}">'
            f'<title>{desc}</title>{STYLE}{body}</svg>', encoding='utf-8')


def d2n(s):
    return dt.datetime.strptime(s[:10], '%Y-%m-%d').toordinal()


def fmt_money(v):
    a = abs(v)
    s = f'{a / 1e6:.1f}M' if a >= 1e6 else f'{a / 1e3:.0f}K' if a >= 1e3 else f'{a:.0f}'
    return ('-' if v < 0 else '') + s


# ---------------- fig1: aligned timeline ----------------
def fig1():
    days = sorted(REG)
    x0, x1 = d2n(days[0]), d2n(days[-1])
    W, L, R = 1100, 70, 20
    sv = SVG(W, 560, '图1  统一时间轴：BTC 行情状态 × 发帖量 × 可核验交易证据（2021-12 至 2026-11，UTC）')
    X = lambda d: L + (d2n(d) - x0) / (x1 - x0) * (W - L - R)
    # panel A: BTC log price
    top, bot = 60, 240
    ps = [float(REG[d]['btc_close']) for d in days]
    lo, hi = math.log10(15000), math.log10(130000)
    Y = lambda p: bot - (math.log10(p) - lo) / (hi - lo) * (bot - top)
    for p in (20000, 40000, 60000, 80000, 100000, 120000):
        sv.line(L, Y(p), W - R, Y(p)); sv.text(L - 6, Y(p) + 4, f'{p // 1000}k', 10, 'mu', 'end')
    sv.path([(X(d), Y(p)) for d, p in zip(days, ps)], 'ink', 1.5)
    sv.text(L, top - 8, 'BTC 日收盘（对数轴）', 11, 't2')
    # regime strip
    ry = bot + 10
    colors = {'上升趋势': 's1', '下降趋势': 's2', '震荡': 'gray'}
    for d in days:
        r = REG[d]['regime']
        if r:
            sv.rect(X(d), ry, (W - L - R) / (x1 - x0) + 0.3, 10, colors[r])
    lx = L
    for k in ('上升趋势', '下降趋势', '震荡'):
        sv.rect(lx, ry + 18, 10, 10, colors[k], 2); sv.text(lx + 14, ry + 27, f'{k}（收盘相对 MA120 及其斜率）' if k == '上升趋势' else k, 10)
        lx += 230 if k == '上升趋势' else 80
    # panel B: monthly posts
    cov = read_csv(OUT / 'coverage_monthly.csv')
    top2, bot2 = 320, 430
    mx = max(int(c['x_posts']) + int(c['weibo_posts']) for c in cov)
    Yb = lambda v: bot2 - v / mx * (bot2 - top2)
    for v in (0, 100, 200, 300):
        sv.line(L, Yb(v), W - R, Yb(v)); sv.text(L - 6, Yb(v) + 4, str(v), 10, 'mu', 'end')
    for c in cov:
        m = c['month'] + '-01'
        bw = (W - L - R) / (x1 - x0) * 30 - 2
        xv, wv = int(c['x_posts']), int(c['weibo_posts'])
        sv.rect(X(m), Yb(xv), bw, bot2 - Yb(xv), 's1', 1, f"{c['month']} X {xv} 条")
        if wv:
            sv.rect(X(m), Yb(xv + wv), bw, Yb(xv) - Yb(xv + wv) - 2, 's2', 1, f"{c['month']} 微博 {wv} 条")
    sv.text(L, top2 - 8, '每月发帖量', 11, 't2')
    sv.rect(L + 80, top2 - 17, 10, 10, 's1', 2); sv.text(L + 94, top2 - 8, 'X', 10)
    sv.rect(L + 120, top2 - 17, 10, 10, 's2', 2); sv.text(L + 134, top2 - 8, '微博', 10)
    # panel C: evidence ticks
    ev_top = 470
    rows = [('截图仓位（逐笔）', [t['open_utc'] for t in TR if t['open_utc']], 's1'),
            ('币安直播（1WU 挑战等）', [r['ts_utc'] for r in read_csv(OUT / 'timeline_events.csv') if r['kind'] == 'live_session'], 's2'),
            ('盈亏日历截图', [r['date'] for r in read_csv(INP / 'screenshot_daily_pnl.csv')], 'ink')]
    for i, (lab, ds, cls) in enumerate(rows):
        y = ev_top + i * 24
        sv.line(L, y, W - R, y, 'grid')
        for d in ds:
            sv.rect(X(d) - 1, y - 7, 2, 14, cls)
        sv.text(L + 4, y - 9, lab, 10, 't2', 'start')
    for yy in range(2022, 2027):
        xx = X(f'{yy}-01-01'); sv.line(xx, 60, xx, ev_top + 56, 'axis', 0.6, '2,3'); sv.text(xx, 548, str(yy), 10, 'mu', 'middle')
    sv.save('fig1_timeline.svg', 'BTC 行情状态、发帖量与交易证据的统一时间轴')


# ---------------- fig2: 1WU challenge ----------------
def fig2():
    ms_ = [m for m in read_csv(INP / 'challenge_equity_milestones.csv') if m['equity_usdt'] and not m['event'].startswith('claim')]
    W, L, R = 1000, 70, 30
    sv = SVG(W, 470, '图2  1WU 直播挑战：两轮权益里程碑 vs 同期 BTC（北京时间）')
    s, e = d2n('2026-04-16'), d2n('2026-06-06')
    X = lambda t: L + (t - s) / (e - s) * (W - L - R)
    tnum = lambda m: d2n(m['time_cn']) + int(m['time_cn'][11:13]) / 24 + int(m['time_cn'][14:16]) / 1440
    top, bot = 60, 270
    lo, hi = math.log10(5000), math.log10(600000)
    Y = lambda v: bot - (math.log10(v) - lo) / (hi - lo) * (bot - top)
    for v in (10000, 30000, 100000, 300000):
        sv.line(L, Y(v), W - R, Y(v)); sv.text(L - 6, Y(v) + 4, fmt_money(v), 10, 'mu', 'end')
    for rnd, cls in (('R1', 's1'), ('R2', 's2')):
        pts = sorted((tnum(m), float(m['equity_usdt'])) for m in ms_ if m['round'] == rnd)
        sv.path([(X(t), Y(v)) for t, v in pts], cls, 2)
        for t, v in pts:
            sv.circle(X(t), Y(v), 4, cls, f'{rnd} {fmt_money(v)}')
    for m in read_csv(INP / 'challenge_equity_milestones.csv'):
        if m['event'].startswith('withdraw'):
            amt = float(m['event'].split(':')[1]); x = X(tnum(m))
            sv.line(x, top, x, bot, 'axis', 1, '3,3'); sv.text(x + 3, bot - 6, f'提现 {fmt_money(amt)}', 10, 't2')
    sv.text(X(d2n('2026-04-29')), Y(450000) - 10, '峰值 45万', 10, 't1', 'middle')
    sv.text(X(d2n('2026-05-28')), Y(300000) - 10, '峰值 30万', 10, 't1', 'middle')
    sv.rect(L, 40, 10, 10, 's1', 2); sv.text(L + 14, 49, '第一轮 R1（4/18–5/6）', 10)
    sv.rect(L + 170, 40, 10, 10, 's2', 2); sv.text(L + 184, 49, '第二轮 R2（5/7–6/2）', 10)
    sv.text(W - R, 49, '权益（对数轴，USDT）', 10, 'mu', 'end')
    # BTC panel
    btc = [(d2n(d) + 0.5, float(REG[d]['btc_close'])) for d in sorted(REG) if '2026-04-16' <= d <= '2026-06-06']
    top2, bot2 = 310, 430
    bl, bh = 55000, 85000
    Yb = lambda p: bot2 - (p - bl) / (bh - bl) * (bot2 - top2)
    for p in (60000, 70000, 80000):
        sv.line(L, Yb(p), W - R, Yb(p)); sv.text(L - 6, Yb(p) + 4, f'{p // 1000}k', 10, 'mu', 'end')
    sv.path([(X(t), Yb(p)) for t, p in btc], 'ink', 1.5)
    sv.text(L, top2 - 8, 'BTC 日收盘（同期，线性轴）', 11, 't2')
    for d in ('2026-04-20', '2026-05-01', '2026-05-10', '2026-05-20', '2026-06-01'):
        sv.text(X(d2n(d)), 455, d[5:], 10, 'mu', 'middle')
    sv.save('fig2_challenge.svg', '1WU 直播挑战两轮权益与同期 BTC')


# ---------------- fig3: per-trade PnL ----------------
def fig3():
    ts = sorted(TR, key=lambda t: -float(t['pnl_usdt']))
    W, L, R = 1000, 70, 20
    sv = SVG(W, 380, f'图3  {len(ts)} 笔截图仓位的已实现盈亏（降序；蓝=盈利，红=亏损）')
    top, bot = 50, 330
    hi, lo = max(float(t['pnl_usdt']) for t in ts), min(float(t['pnl_usdt']) for t in ts)
    Y = lambda v: top + (hi - v) / (hi - lo) * (bot - top)
    for v in (-1_000_000, -500_000, 0, 500_000, 1_000_000):
        sv.line(L, Y(v), W - R, Y(v), 'axis' if v == 0 else 'grid'); sv.text(L - 6, Y(v) + 4, fmt_money(v), 10, 'mu', 'end')
    bw = (W - L - R) / len(ts)
    for i, t in enumerate(ts):
        v = float(t['pnl_usdt']); x = L + i * bw + 1
        cls = 's1' if v >= 0 else 'neg'
        y0, y1 = (Y(v), Y(0)) if v >= 0 else (Y(0), Y(v))
        sv.rect(x, y0, bw - 2, y1 - y0, cls, 1, f"{t['trade_id']} {t['symbol']} {t['side']} {fmt_money(v)}")
        if i == 0:
            sv.text(x + bw + 4, y0 + 10, f"{t['symbol'].replace('USDT', '')} 空 {fmt_money(v)}（2025-06-06）", 10, 't2', 'start')
        if i == len(ts) - 1:
            sv.text(x - 4, y1 - 2, f"{t['symbol'].replace('USDT', '')} 空 {fmt_money(v)}（2025-06-16）", 10, 't2', 'end')
    sv.text(L, 365, '前 3 笔贡献毛利润的 33%；最大单笔亏损（ETH 空，-93 万）≈ 第 2 大盈利', 10, 'mu')
    sv.save('fig3_trade_pnl.svg', '截图仓位逐笔已实现盈亏')


# ---------------- fig4: MFE vs MAE ----------------
def fig4():
    ts = [t for t in TR if t['mfe_pct'] != '']
    W, L, R, top, bot = 640, 70, 30, 60, 440
    sv = SVG(W, 500, '图4  MFE / MAE：持仓期最大浮盈 vs 最大浮亏（%，对数轴）')
    lo, hi = math.log10(0.01), math.log10(400)
    X = lambda v: L + (math.log10(max(v, 0.01)) - lo) / (hi - lo) * (W - L - R)
    Y = lambda v: bot - (math.log10(max(v, 0.01)) - lo) / (hi - lo) * (bot - top)
    for v in (0.01, 0.1, 1, 10, 100):
        sv.line(X(v), top, X(v), bot); sv.line(L, Y(v), W - R, Y(v))
        sv.text(X(v), bot + 16, f'{v:g}%', 10, 'mu', 'middle'); sv.text(L - 6, Y(v) + 4, f'{v:g}%', 10, 'mu', 'end')
    sv.line(X(0.01), Y(0.01), X(400), Y(400), 'axis', 1, '4,4')
    sv.text(X(150), Y(150) + 14, 'MFE = MAE', 10, 'mu', 'end')
    for t in ts:
        mfe, mae, win = float(t['mfe_pct']), abs(float(t['mae_pct'])), float(t['pnl_usdt']) > 0
        sv.circle(X(mae), Y(mfe), 5, 's1' if win else 'neg', f"{t['trade_id']} {t['symbol']} MFE {mfe}% MAE -{mae}%")
    sv.text((L + W - R) / 2, bot + 34, '最大浮亏 MAE（逆向波动，%）', 11, 't2', 'middle')
    sv.text(16, top - 14, '最大浮盈 MFE（%）', 11, 't2')
    sv.rect(W - 170, top - 22, 10, 10, 's1', 2); sv.text(W - 156, top - 13, '盈利单', 10)
    sv.rect(W - 100, top - 22, 10, 10, 'neg', 2); sv.text(W - 86, top - 13, '亏损单', 10)
    sv.save('fig4_mfe_mae.svg', '截图仓位 MFE 与 MAE 散点')


# ---------------- fig5: Aug-2026 daily PnL vs BTC ----------------
def fig5():
    import importlib.util
    dp = [r for r in read_csv(INP / 'screenshot_daily_pnl.csv') if r['date'].startswith('2026-08')]
    days = sorted(REG)
    W, L, R, top, bot = 640, 80, 30, 60, 420
    sv = SVG(W, 480, '图5  2026-08 完整月：每日盈亏 vs BTC 当日涨跌（UTC 日）')
    pts = []
    for r in dp:
        i = days.index(r['date'])
        ret = (float(REG[r['date']]['btc_close']) / float(REG[days[i - 1]]['btc_close']) - 1) * 100
        pts.append((ret, float(r['daily_pnl_usd']), r['date']))
    X = lambda v: L + (v + 8) / 16 * (W - L - R)
    Y = lambda v: top + (700_000 - v) / 1_100_000 * (bot - top)
    for v in (-6, -3, 0, 3, 6):
        sv.line(X(v), top, X(v), bot, 'axis' if v == 0 else 'grid'); sv.text(X(v), bot + 16, f'{v:+d}%', 10, 'mu', 'middle')
    for v in (-400_000, -200_000, 0, 200_000, 400_000, 600_000):
        sv.line(L, Y(v), W - R, Y(v), 'axis' if v == 0 else 'grid'); sv.text(L - 6, Y(v) + 4, fmt_money(v), 10, 'mu', 'end')
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    mx, my = st.mean(xs), st.mean(ys)
    b = sum((a - mx) * (c - my) for a, c in zip(xs, ys)) / sum((a - mx) ** 2 for a in xs); a0 = my - b * mx
    sv.line(X(-8), Y(a0 + b * -8), X(8), Y(a0 + b * 8), 'ink', 1.5, '5,4')
    for x, y, d in pts:
        sv.circle(X(x), Y(y), 5, 's1' if y >= 0 else 'neg', f'{d} BTC {x:+.2f}% PnL {fmt_money(y)}')
    sv.text((L + W - R) / 2, bot + 36, 'BTC 当日涨跌（%）', 11, 't2', 'middle')
    sv.text(16, top - 14, '当日合约盈亏（USD）', 11, 't2')
    sv.text(W - R, top - 14, f'虚线 OLS：每 1% BTC ≈ {fmt_money(b)}，截距 ≈ {fmt_money(a0)}/天', 10, 't2', 'end')
    sv.save('fig5_aug_daily_vs_btc.svg', '2026年8月每日盈亏与BTC日涨跌')


if __name__ == '__main__':
    print(json.dumps(breakdown(), ensure_ascii=False, indent=1))
    fig1(); fig2(); fig3(); fig4(); fig5()
    print('figures written')
