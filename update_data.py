import csv, io, json, math, time
from pathlib import Path
from datetime import datetime, timezone
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
SITE_DATA = 'https://zhadogrp.github.io/market-dashboard/data.json'
BROWSER = {'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36',
           'Referer': 'https://www.cboe.com/', 'Origin': 'https://www.cboe.com', 'Accept': 'application/json,text/csv,*/*'}


def get(url, headers=None, tries=3, timeout=60):
    for i in range(tries):
        try:
            with urlopen(Request(url, headers=headers or {'User-Agent': 'Mozilla/5.0'}), timeout=timeout) as r:
                return r.read()
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(3 * (i + 1))


old = json.loads((ROOT / 'data.json').read_text(encoding='utf-8')) if (ROOT / 'data.json').exists() else {}
if not old.get('series'):
    # 仓库里的 data.json 只是占位；从线上上一次快照继承旧值与 Dealer Gamma 存档
    try:
        old = json.loads(get(SITE_DATA + '?t=' + str(int(time.time()))).decode('utf-8'))
        print('Loaded previous snapshot from site:', old.get('generated_at'))
    except Exception as e:
        raise SystemExit(f'Cannot load previous snapshot, restore archive before publishing: {e}')
if not all(old.get('series', {}).get(k, {}).get('history') for k in ('dealer_gamma','dex_cboe')):
    raise SystemExit('Previous archive incomplete; restore verified snapshot before publishing')
series = dict(old.get('series', {}))
errors = []
ok = 0
for key, sym in [('vix', 'VIX'), ('vvix', 'VVIX'), ('skew', 'SKEW'), ('vix9d', 'VIX9D'), ('vix3m', 'VIX3M'), ('vixeq', 'VIXEQ'), ('dspx', 'DSPX')]:
    url = f'https://cdn.cboe.com/api/global/us_indices/daily_prices/{sym}_History.csv'
    try:
        text = get(url).decode('utf-8-sig')
        lines = text.splitlines()
        start = next(i for i, l in enumerate(lines) if l.strip().upper().startswith('DATE,'))
        hist = {}
        today = datetime.now(timezone.utc).date().isoformat()
        for raw in csv.DictReader(io.StringIO('\n'.join(lines[start:]))):
            row = {k.strip().upper(): v.strip() for k, v in raw.items() if k and v is not None}
            try:
                d = datetime.strptime(row['DATE'], '%m/%d/%Y').date().isoformat()
                v = float(row.get('CLOSE', row.get(sym, '')))
                if math.isfinite(v) and v > 0 and d <= today:
                    hist[d] = v
            except (ValueError, KeyError):
                pass
        if not hist:
            raise ValueError('no valid observations')
        series[key] = {'source': url, 'history': [{'date': d, 'value': v} for d, v in sorted(hist.items())[-260:]]}
        ok += 1
    except Exception as e:
        errors.append(f'{sym} 更新失败，若有旧值则保留并展示其原日期：{e}')
try:
    import yfinance as yf
    fr = yf.Ticker('NVDA').history(period='1y', interval='1d', auto_adjust=False)
    ny = datetime.now(ZoneInfo('America/New_York'))
    rows = [{'date': i.date().isoformat(), 'value': float(r['Close'])} for i, r in fr.iterrows()
            if math.isfinite(float(r['Close'])) and (i.date() < ny.date() or (i.date() == ny.date() and ny.hour >= 17))]
    if not rows:
        raise ValueError('empty NVDA history')
    series['nvda'] = {'source': 'https://finance.yahoo.com/quote/NVDA/history/', 'history': rows[-260:]}
    ok += 1
except Exception as e:
    errors.append(f'NVDA 更新失败，若有旧值则保留并展示其原日期：{e}')
# --- VIXEQ / DSPX：Cboe 官方 CSV 为主源（上面循环），Yahoo（yfinance ^VIXEQ / ^DSPX）逐日核验 ---
# Cboe 失败时不用 Yahoo 顶替，只保留旧值；核验结果写入 series[k]['check']，偏差 > 0.5% 记为不一致并报错
for key, ysym in [('vixeq', '^VIXEQ'), ('dspx', '^DSPX')]:
    try:
        import yfinance as yf
        fr = yf.Ticker(ysym).history(period='1mo', interval='1d', auto_adjust=False)
        yv = {i.date().isoformat(): float(r['Close']) for i, r in fr.iterrows() if math.isfinite(float(r['Close']))}
        cb = {r['date']: r['value'] for r in series.get(key, {}).get('history', [])[-10:]}
        common = sorted(set(cb) & set(yv))[-5:]
        if not common:
            raise ValueError('no overlapping dates with Cboe')
        diffs = {d: round((yv[d] / cb[d] - 1) * 100, 3) for d in common}
        worst = max(abs(v) for v in diffs.values())
        series[key]['check'] = {'source': f'https://finance.yahoo.com/quote/{ysym}/history/', 'dates': common,
                                'yahoo_last': yv[common[-1]], 'max_abs_diff_pct': worst, 'consistent': worst <= 0.5,
                                'cboe_last_date': max(cb), 'yahoo_last_date': max(yv)}
        series[key]['check']['current'] = max(cb) == max(yv) == common[-1]
        if max(cb) != max(yv):
            errors.append(f'{ysym} 最新日期不一致：Cboe {max(cb)} / Yahoo {max(yv)}，仅核验至 {common[-1]}')
        if worst > 0.5:
            errors.append(f'{ysym} 与 Cboe 核验不一致：最大偏差 {worst:.2f}%（{diffs}）')
    except Exception as e:
        if key in series:
            series[key]['check'] = {'source': f'https://finance.yahoo.com/quote/{ysym}/history/', 'error': str(e)}
        errors.append(f'{ysym} Yahoo 核验失败（不影响 Cboe 主源）：{e}')
# --- Squeezemetrics DIX / GEX（日终 CSV，单位：美元，页面以十亿显示）---
SQZ = 'https://squeezemetrics.com/monitor/static/DIX.csv'
try:
    text = get(SQZ, {'User-Agent': BROWSER['User-Agent']}).decode('utf-8-sig')
    gex, dix = {}, {}
    for row in csv.DictReader(io.StringIO(text)):
        try:
            d = datetime.strptime(row['date'].strip(), '%Y-%m-%d').date().isoformat()
        except (ValueError, KeyError, TypeError):
            continue
        for key, target in [('gex', gex), ('dix', dix)]:
            try:
                value = float(row[key])
            except (ValueError, KeyError, TypeError):
                continue
            if math.isfinite(value) and (key == 'gex' or 0 < value < 1):
                target[d] = round(value / 1e9, 3) if key == 'gex' else round(value * 100, 2)
    if dix:
        series['dix'] = {'source': SQZ, 'unit': '%', 'history': [{'date': d, 'value': v} for d, v in sorted(dix.items())[-260:]]}
    else:
        errors.append('DIX 暂无有效数据，保留上次观测')
    if not gex:
        raise ValueError('no valid GEX rows')
    series['sqz_gex'] = {'source': SQZ, 'unit': '十亿美元（Squeezemetrics 口径）',
                         'history': [{'date': d, 'value': v} for d, v in sorted(gex.items())[-260:]]}
    ok += 1
except Exception as e:
    errors.append(f'Squeezemetrics GEX 更新失败，若有旧值则保留并展示其原日期：{e}')

# --- Cboe SPX 延迟期权链 → Dealer Gamma（自算，逐日存档）---
CHAIN = 'https://cdn.cboe.com/api/global/delayed_quotes/options/_SPX.json'
try:
    import re
    import numpy as np
    raw = json.loads(get(CHAIN, BROWSER, timeout=120).decode('utf-8'))['data']
    chain_at = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')  # 夜盘时段 Cboe 的 Delta 每分钟都在变，记下快照时刻
    S = float(raw['current_price'])
    asof = datetime.fromisoformat(raw['last_trade_time']).date()
    et = ZoneInfo('America/New_York')
    now = datetime.combine(asof, datetime.min.time(), et).replace(hour=16)
    pat = re.compile(r'^([A-Z]+)(\d{6})([CP])(\d{8})$')
    K, T, IV, OI, SIGN, DL = [], [], [], [], [], []
    for o in raw['options']:
        m = pat.match(o.get('option', ''))
        oi, iv, dl = float(o.get('open_interest') or 0), float(o.get('iv') or 0), float(o.get('delta') or 0)
        if not m or oi <= 0:
            continue
        exp = datetime.strptime(m.group(2), '%y%m%d').replace(hour=16, tzinfo=et)
        t = (exp - now).total_seconds() / (365 * 86400)
        if t <= 0:
            continue  # 当日已到期合约不计入
        sign = 1.0 if m.group(3) == 'C' else -1.0
        K.append(int(m.group(4)) / 1000); T.append(t); IV.append(iv); OI.append(oi); SIGN.append(sign); DL.append(dl)
    if len(K) < 1000:
        raise ValueError(f'too few contracts with OI: {len(K)}')
    K, T, IV, OI, SIGN, DL = map(np.array, (K, T, IV, OI, SIGN, DL))
    # 假设：做市商持有看涨多头、看跌空头；单位 = 每 1% 指数变动的美元 Gamma 敞口。
    # Cboe 返回的 gamma 只保留 4 位小数，远月合约误差很大，因此用各合约 IV 以 Black-Scholes（r=q=0）重算。
    v = (IV > 0) & np.isfinite(IV)
    sd = IV[v] * np.sqrt(T[v])

    def gex_at(x):
        d1 = (np.log(x / K[v]) + 0.5 * sd * sd) / sd
        gm = np.exp(-0.5 * d1 * d1) / (np.sqrt(2 * np.pi) * x * sd)
        return float(np.sum(SIGN[v] * gm * OI[v] * 100 * x * x * 0.01)) / 1e9

    total = gex_at(S)
    # Gamma Flip：在现价 ±15% 区间扫描 Gamma 曲线，取离现价最近的零点
    levels = S * np.linspace(0.85, 1.15, 121)
    prof = [gex_at(x) for x in levels]
    flips = [levels[i] - prof[i] * (levels[i + 1] - levels[i]) / (prof[i + 1] - prof[i])
             for i in range(len(prof) - 1) if prof[i] == 0 or prof[i] * prof[i + 1] < 0]
    flip = round(float(min(flips, key=lambda f: abs(f - S))), 1) if flips else None
    hist = {r['date']: r for r in series.get('dealer_gamma', {}).get('history', [])}
    hist[asof.isoformat()] = {'date': asof.isoformat(), 'value': round(total, 3), 'spot': round(S, 2),
                              'flip': flip, 'contracts': int(v.sum())}
    # 净 Delta 敞口（DEX，市场持仓口径，不按做市商翻转符号）：Delta × OI × 100 × SPX，单位十亿美元
    # full = 全链（不含当日到期）；replica = 复现 Obelion 范围（≤180 天到期、行权价在现价 ±20% 内），用于每日交叉校验
    dex_v = DL * OI * 100 * S / 1e9
    call_m, put_m = SIGN > 0, SIGN < 0
    days_left = np.rint(T * 365)
    rep = (days_left <= 180) & (np.abs(K / S - 1) <= 0.20)
    dh = {r['date']: r for r in series.get('dex_cboe', {}).get('history', [])}
    dh[asof.isoformat()] = {'date': asof.isoformat(), 'value': round(float(dex_v.sum()), 2),
                            'call': round(float(dex_v[call_m].sum()), 2), 'put': round(float(dex_v[put_m].sum()), 2),
                            'replica': round(float(dex_v[rep].sum()), 2), 'replica_call': round(float(dex_v[rep & call_m].sum()), 2),
                            'replica_put': round(float(dex_v[rep & put_m].sum()), 2), 'spot': round(S, 2),
                            'fetched_at': chain_at}
    series['dex_cboe'] = {'source': CHAIN, 'unit': '十亿美元（自算全链，Delta×OI×100×SPX，不翻转符号）',
                          'history': [dh[d] for d in sorted(dh)][-260:]}
    series['dealer_gamma'] = {'source': CHAIN, 'unit': '十亿美元 / 1% 变动（自算：BS 重算，看涨多头、看跌空头假设）',
                              'history': [hist[d] for d in sorted(hist)][-260:]}
    ok += 1
except Exception as e:
    errors.append(f'Cboe 期权链 Dealer Gamma 更新失败，若有旧值则保留并展示其原日期：{e}')

# --- Cboe 每日期权统计 → Put/Call（成交量口径，官方公布值）---
PC_URL = 'https://cdn.cboe.com/data/us/options/market_statistics/daily/{}_daily_options'
PC_KEYS = {'pc_equity': 'EQUITY PUT/CALL RATIO', 'pc_total': 'TOTAL PUT/CALL RATIO', 'pc_index': 'INDEX PUT/CALL RATIO'}
try:
    from concurrent.futures import ThreadPoolExecutor
    from datetime import timedelta
    ny = datetime.now(ZoneInfo('America/New_York'))
    last_day = ny.date() if ny.hour >= 18 else ny.date() - timedelta(days=1)  # 盘中文件可能不完整
    have = {k: {r['date']: r['value'] for r in series.get(k, {}).get('history', [])} for k in PC_KEYS}
    known = sorted(set().union(*[set(v) for v in have.values()]))
    # 首次运行回补约一年；之后从最近已存日期往前 5 天起重抓（覆盖 Cboe 事后修订）
    start = (datetime.fromisoformat(known[-1]).date() - timedelta(days=5)) if known else last_day - timedelta(days=380)
    days = [start + timedelta(days=i) for i in range((last_day - start).days + 1)]
    days = [d for d in days if d.weekday() < 5]

    def fetch_pc(d):
        try:
            return d, json.loads(get(PC_URL.format(d.isoformat()), {'User-Agent': BROWSER['User-Agent']}, tries=2, timeout=30))
        except Exception as e:
            return d, e

    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(fetch_pc, days))
    got, fails = 0, 0
    for d, r in res:
        if isinstance(r, Exception):
            if '403' not in str(r) and '404' not in str(r):
                fails += 1  # 403/404 = 非交易日或尚未发布
            continue
        ratios = {x['name'].strip().upper(): x['value'] for x in r.get('ratios', [])}
        for k, name in PC_KEYS.items():
            try:
                v = float(ratios[name])
                if math.isfinite(v) and v > 0:
                    have[k][d.isoformat()] = v
            except (KeyError, ValueError, TypeError):
                pass
        got += 1
    if not any(have.values()):
        raise ValueError('no Put/Call observations')
    for k in PC_KEYS:
        series[k] = {'source': PC_URL.format(max(have[k])) if have[k] else PC_URL.format(''), 'unit': '成交量 Put/Call',
                     'history': [{'date': d, 'value': v} for d, v in sorted(have[k].items())[-260:]]}
    print(f'Put/Call: requested {len(days)} weekdays, {got} files, {fails} non-403 failures')
    if fails and not got:
        raise ValueError(f'{fails} requests failed')
    ok += 1
except Exception as e:
    errors.append(f'Cboe Put/Call 更新失败，若有旧值则保留并展示其原日期：{e}')

# --- Obelion SPX 净 Delta 敞口（公开网页，≤180 天到期、行权价 ±20%）---
OBELION = 'https://obelion.net/options/SPX/delta-exposure'
try:
    import html as _html
    import re as _re
    page = get(OBELION, {'User-Agent': BROWSER['User-Agent']}).decode('utf-8', 'replace')
    ob_at = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')
    m = _re.search(r'name="description" content="([^"]*)"', page)
    desc = _html.unescape(m.group(1)) if m else ''
    def _num(t):
        neg = t.startswith('-'); v = float(t.lstrip('-$').replace(',', '').rstrip('B'))
        return -v if neg else v
    nm = _re.search(r'is (-?\$[\d,\.]+)B across all listed expirations: (-?\$[\d,\.]+)B from calls and (-?\$[\d,\.]+)B from puts', desc)
    txt = _re.sub(r'\s+', ' ', _re.sub(r'<[^>]+>', ' ', page))
    um = _re.search(r'\$([\d,]+\.\d+) · Updated ([A-Z][a-z]{2}) (\d{1,2}), (\d{1,2}:\d{2} [AP]M) ET', txt)
    if not nm or not um:
        raise ValueError('page format changed')
    ny = datetime.now(ZoneInfo('America/New_York'))
    mon = datetime.strptime(um.group(2), '%b').month
    yr = ny.year - (1 if mon > ny.month else 0)
    od = datetime(yr, mon, int(um.group(3))).date().isoformat()
    oh = {r['date']: r for r in series.get('dex_obelion', {}).get('history', [])}
    oh[od] = {'date': od, 'value': _num(nm.group(1)),
              'call': _num(nm.group(2)), 'put': _num(nm.group(3)), 'spot': float(um.group(1).replace(',', '')),
              'updated': f"{um.group(2)} {um.group(3)}, {um.group(4)} ET", 'fetched_at': ob_at}
    series['dex_obelion'] = {'source': OBELION, 'unit': '十亿美元（Obelion：≤180 天到期、行权价 ±20%，不翻转符号）',
                             'history': [oh[d] for d in sorted(oh)][-260:]}
    ok += 1
except Exception as e:
    errors.append(f'Obelion 净 Delta 更新失败，若有旧值则保留并展示其原日期：{e}')

TOTAL = 12

# --- 每日摘要（文字说明，规则生成，只描述走势与历史位置，不给交易建议）---
def _hist(k):
    return [r for r in series.get(k, {}).get('history', []) if isinstance(r.get('value'), (int, float))]


def _pct(vals, x):
    return math.floor(100.0 * sum(v <= x for v in vals) / len(vals) + 0.5) if vals else None  # 整数分位，四舍五入


def _avg(vals):
    return sum(vals) / len(vals) if vals else None


def _dir(now, ref, tol):
    if ref is None:
        return '持平'
    return '高于' if now > ref + tol else ('低于' if now < ref - tol else '接近')


summary = []
try:
    pcs = []
    for k, name in [('pc_equity', '股票'), ('pc_total', '总体'), ('pc_index', '指数')]:
        h = _hist(k)
        if len(h) < 21:
            continue
        v = [r['value'] for r in h]
        now, a5, a20 = v[-1], _avg(v[-6:-1]), _avg(v[-21:-1])
        pc = _pct(v[-252:], now)
        chg = now - v[-2]
        pcs.append((k, name, h[-1]['date'], now, chg, a5, a20, pc))
    if pcs:
        d0 = pcs[0][2]
        parts = [f"{n} {x:.2f}（日变动 {c:+.2f}，{_dir(x, a20, 0.02)} 20 日均值 {a20:.2f}，近一年 {p:.0f} 分位）"
                 for _, n, _, x, c, a5, a20, p in pcs]
        eq = next((r for r in pcs if r[0] == 'pc_equity'), None)
        tone = ''
        if eq:
            p = eq[7]
            tone = ('股票期权看跌成交占比处于近一年偏低区间，情绪偏乐观、对冲需求较弱' if p <= 25 else
                    '股票期权看跌成交占比处于近一年偏高区间，避险需求较强' if p >= 75 else
                    '股票期权看跌成交占比处于近一年中间区间')
            h = [r['value'] for r in _hist('pc_equity')]
            a5 = _avg(h[-5:]); a5p = _avg(h[-10:-5])
            tone += f"；近 5 日均值 {a5:.2f}，较前 5 日 {a5p:.2f} {'回升' if a5 > a5p + 0.02 else '回落' if a5 < a5p - 0.02 else '基本持平'}"
        summary.append({'topic': 'Put/Call', 'date': d0, 'text': f"Put/Call（{d0}）：" + '；'.join(parts) + '。' + (tone + '。' if tone else '')})
except Exception as e:
    summary.append({'topic': 'Put/Call', 'date': None, 'text': f'Put/Call 摘要生成失败：{e}'})
try:
    h = _hist('dealer_gamma')
    if h:
        r = h[-1]
        t = f"Dealer Gamma（{r['date']}，自算）：{r['value']:+.2f} 十亿美元/1%"
        if len(h) >= 2:
            t += f"，较上一存档日（{h[-2]['date']}）{r['value'] - h[-2]['value']:+.2f}"
        if len(h) >= 5:
            v = [x['value'] for x in h]
            t += f"，近 5 个存档日 {'走高' if v[-1] > v[-5] else '走低'}（{v[-5]:+.2f} → {v[-1]:+.2f}）"
        else:
            t += f"（存档仅 {len(h)} 天，暂不判断走势）"
        if r.get('flip'):
            dist = (r['spot'] / r['flip'] - 1) * 100
            t += (f"；SPX {r['spot']:.2f} {'低于' if dist < 0 else '高于'} Gamma Flip {r['flip']:.1f}（{dist:+.2f}%），"
                  + ('处在负 Gamma 区，做市商对冲倾向放大波动' if dist < 0 else '处在正 Gamma 区，做市商对冲倾向抑制波动'))
            fl = [x['flip'] for x in h if x.get('flip')]
            if len(fl) >= 2:
                t += f"，翻转点较上一存档日 {fl[-1] - fl[-2]:+.1f} 点"
        g = _hist('sqz_gex')
        if len(g) >= 6:
            gv = [x['value'] for x in g]
            t += (f"。Squeezemetrics GEX（{g[-1]['date']}）{gv[-1]:+.2f} 十亿美元，5 日前 {gv[-6]:+.2f}，"
                  f"{'走高' if gv[-1] > gv[-6] else '走低'}，近一年 {_pct(gv[-252:], gv[-1]):.0f} 分位")
            if (gv[-1] > 0) != (r['value'] > 0):
                t += '；与自算 Dealer Gamma 符号相反（口径不同），信号存在分歧'
        summary.append({'topic': 'Dealer Gamma', 'date': r['date'], 'text': t + '。'})
except Exception as e:
    summary.append({'topic': 'Dealer Gamma', 'date': None, 'text': f'Dealer Gamma 摘要生成失败：{e}'})

try:
    ob_h, cb_h = _hist('dex_obelion'), _hist('dex_cboe')
    if ob_h or cb_h:
        t = '净 Delta 敞口：'
        if ob_h:
            r = ob_h[-1]
            t += f"Obelion（{r['date']}）{r['value']:+.2f}B（看涨 {r['call']:+.2f}B / 看跌 {r['put']:+.2f}B）"
            if len(ob_h) >= 2:
                t += f"，较上一存档日 {r['value'] - ob_h[-2]['value']:+.2f}B"
        if cb_h:
            c = cb_h[-1]
            t += f"；自算全链（{c['date']}）{c['value']:+.2f}B"
            if len(cb_h) >= 2:
                t += f"，较上一存档日 {c['value'] - cb_h[-2]['value']:+.2f}B"
            o = next((x for x in ob_h if x['date'] == c['date']), None)
            if o:
                diff = c['replica'] - o['value']
                t += (f"；按 Obelion 范围复现 {c['replica']:+.2f}B，与 Obelion 相差 {diff:+.2f}B"
                      + ('，口径一致' if abs(diff) <= 1 else '，两边不是同一时刻的快照（Obelion 收盘后约每 4 小时才刷新，夜盘时段 Cboe 期权链的 Delta 持续变动），差值反映快照时间差，同一快照下两者逐位一致'))
        t += f"。两口径逐日存档（Obelion 自 {ob_h[0]['date'] if ob_h else '—'}、自算自 {cb_h[0]['date'] if cb_h else '—'} 起，Obelion {len(ob_h)} 天、自算 {len(cb_h)} 天），以 Obelion 日水平值为主、缺失日用复现值补齐，满 60 个交易日后按分位计入压力分数；月度/季度到期日前后数值会因合约到期大幅跳变。"
        summary.append({'topic': '净 Delta', 'date': (ob_h or cb_h)[-1]['date'], 'text': t})
except Exception as e:
    summary.append({'topic': '净 Delta', 'date': None, 'text': f'净 Delta 摘要生成失败：{e}'})

try:
    eqh, vxm, dsh = _hist('vixeq'), {r['date']: r['value'] for r in _hist('vix')}, _hist('dspx')
    rat = [(r['date'], r['value'] / vxm[r['date']], r['value'], vxm[r['date']]) for r in eqh if vxm.get(r['date'])]
    if len(rat) >= 21:
        d0, x, e0, v0 = rat[-1]
        rv = [r[1] for r in rat]
        a5, a5p = _avg(rv[-5:]), _avg(rv[-10:-5])
        t = (f"离散度（{d0}）：VIXEQ {e0:.2f}、VIX {v0:.2f}，比值 {x:.3f}（日变动 {x - rv[-2]:+.3f}，近一年 {_pct(rv[-252:], x)} 分位；"
             f"近 5 日均值 {a5:.3f}，较前 5 日 {a5p:.3f} {'回升' if a5 > a5p + 0.03 else '回落' if a5 < a5p - 0.03 else '基本持平'}）。"
             "比值越低表示个股波动相对指数越小、隐含相关性越高，按原版规则压力越大"
             + ('；已低于原版 2.0 的高相关警戒线' if x < 2.0 else '') + '。')
        if len(dsh) >= 2:
            dv = [r['value'] for r in dsh]
            t += f"DSPX（{dsh[-1]['date']}）{dv[-1]:.2f}，日变动 {dv[-1] - dv[-2]:+.2f}，近一年 {_pct(dv[-252:], dv[-1])} 分位（只展示，不计分）。"
        chk = [f"{n} {'一致' if c.get('consistent') else '偏差 %.2f%%，需核查' % c['max_abs_diff_pct'] if 'max_abs_diff_pct' in c else '核验失败'}"
               for n, c in [('VIXEQ', series.get('vixeq', {}).get('check')), ('DSPX', series.get('dspx', {}).get('check'))] if c]
        if chk:
            t += 'Yahoo 核验（最多 5 个共同交易日，不含未匹配日期）：' + '，'.join(chk) + '。'
        summary.append({'topic': '离散度', 'date': d0, 'text': t})
except Exception as e:
    summary.append({'topic': '离散度', 'date': None, 'text': f'离散度摘要生成失败：{e}'})

# --- 压力分数：GEX 门槛按 Squeezemetrics 近一年（252 个交易日）滚动分位重设 ---
# 原版：gexScore = clamp((20 - GEX) / 140 * 12, 0, 12)，即 +20B 得 0 分、-120B 得满分；
# 阶段规则另用 -50（恶化）、-30 与 +25（修复）。Squeezemetrics 口径数值规模不同，改为分位映射：
#   0 分点 = P50，满分点 = P1，恶化门槛(-50) = P10，修复门槛(-30) = P20，修复门槛(+25) = P60
def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


def _q(vals, p):
    v = sorted(vals); i = (len(v) - 1) * p / 100; lo = int(i); hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (i - lo)


stress = None
required = 'vix vvix vix3m vix9d skew vixeq pc_equity pc_total pc_index sqz_gex dealer_gamma'.split()
auxiliary = ('nvda', 'dspx', 'dix')
def dates(k):
    return {r['date'] for r in _hist(k) if math.isfinite(r['value'])}

day_sets = {k: dates(k) for k in required}
day_sets['net_delta'] = dates('dex_obelion') | {
    r['date'] for r in _hist('dex_cboe') if isinstance(r.get('replica'), (float, int)) and math.isfinite(r['replica'])}
asof = max(set.intersection(*day_sets.values()), default=None)
latest = {k: max(days, default=None) for k, days in day_sets.items()}
if any(day != asof for day in latest.values()):
    errors.append(f'核心指标日期不同，模型仅使用共同交易日：{asof or "暂无"}。各源最新值见历史明细。')
aux_dates = {k: max(dates(k), default=None) for k in auxiliary}

def model_hist(k):
    return [r for r in _hist(k) if r['date'] <= asof]

try:
    if not asof:
        raise ValueError('没有共同交易日，暂停评分')
    g = model_hist('sqz_gex')
    win = [x['value'] for x in g[-252:]]
    if len(win) < 200:
        raise ValueError(f'GEX history too short: {len(win)}')
    cal = {f'p{p}': round(_q(win, p), 3) for p in (1, 10, 20, 50, 60)}
    cal.update({'window': len(win), 'from': g[-252:][0]['date'], 'to': g[-1]['date']})
    gex_now = g[-1]['value']
    span = cal['p50'] - cal['p1']
    parts = {}
    parts['gex'] = {'label': 'SPX GEX（Squeezemetrics，分位门槛）', 'max': 12, 'date': g[-1]['date'], 'input': gex_now,
                    'score': _clamp((cal['p50'] - gex_now) / span * 12, 0, 12),
                    'rule': f"≥ P50 {cal['p50']:+.2f}B 得 0 分，≤ P1 {cal['p1']:+.2f}B 得满分 12 分"}

    def last(k):
        h = model_hist(k); return (h[-1]['value'], h[-1]['date']) if h else (None, None)

    def paired(a, b):
        hb = {r['date']: r['value'] for r in model_hist(b)}
        r = next((x for x in reversed(model_hist(a)) if hb.get(x['date'])), None)
        return (r['value'] / hb[r['date']], r['date']) if r else (None, None)

    # 其余已接入分项沿用原版公式与门槛（单位一致）
    orig = [('vix', 'VIX', 15, lambda x: (x - 14) / 22 * 15, last('vix')),
            ('vvix', 'VVIX', 10, lambda x: (x - 85) / 50 * 10, last('vvix')),
            ('vix_vix3m', 'VIX / VIX3M', 9, lambda x: (x - 0.88) / 0.24 * 9, paired('vix', 'vix3m')),
            ('vix9d_vix', 'VIX9D / VIX', 6, lambda x: (x - 0.88) / 0.24 * 6, paired('vix9d', 'vix')),
            ('pc_equity', '股票 Put/Call', 6, lambda x: (x - 0.50) / 0.40 * 6, last('pc_equity')),
            ('pc_total', '总体 Put/Call', 5, lambda x: (x - 0.80) / 0.55 * 5, last('pc_total')),
            ('pc_index', '指数 Put/Call', 4, lambda x: (x - 1.00) / 0.40 * 4, last('pc_index')),
            # 原版 dispScore = clamp((2.5 − VIXEQ/VIX) / (2.5 − 1.35) × 15, 0, 15)；比值越低、隐含相关性越高、压力越大
            ('vixeq_vix', 'VIXEQ / VIX 离散度', 15, lambda x: (2.5 - x) / 1.15 * 15, paired('vixeq', 'vix'))]
    for k, lab, mx, f, (x, d) in orig:
        if x is not None:
            parts[k] = {'label': lab, 'max': mx, 'date': d, 'input': round(x, 4), 'score': _clamp(f(x), 0, mx), 'rule': '原版公式'}
    # Dealer Agg Gamma：同样的分位方法，基于自算 Dealer Gamma 的逐日存档（最多 252 日滚动）
    DG_MIN = 60
    dg = model_hist('dealer_gamma')
    dwin = [x['value'] for x in dg[-252:]]
    missing = {'Dealer Agg Gamma': 10, 'Net Delta Flow': 8}
    if 'vixeq_vix' not in parts:
        missing['VIXEQ/VIX 离散度'] = 15
    dg_cal = {'window': len(dwin), 'min_required': DG_MIN, 'from': dg[-252:][0]['date'] if dg else None, 'to': dg[-1]['date'] if dg else None}
    if len(dwin) >= DG_MIN:
        dg_cal.update({f'p{p}': round(_q(dwin, p), 3) for p in (1, 10, 20, 50, 60)})
        dspan = dg_cal['p50'] - dg_cal['p1']
        if dspan <= 0:
            raise ValueError('dealer gamma percentile span is zero')
        parts['dealer_gamma'] = {'label': 'Dealer Agg Gamma（自算，分位门槛）', 'max': 10, 'date': dg[-1]['date'], 'input': dg[-1]['value'],
                                 'score': _clamp((dg_cal['p50'] - dg[-1]['value']) / dspan * 10, 0, 10),
                                 'rule': f"≥ P50 {dg_cal['p50']:+.2f}B 得 0 分，≤ P1 {dg_cal['p1']:+.2f}B 得满分 10 分"}
        missing.pop('Dealer Agg Gamma')
        dg_cal['percentile_now'] = _pct(dwin, dg[-1]['value'])

    # Net Delta Flow（8 分）：同样的分位方法。
    # 口径：以 Obelion 净 DEX 为主（≤180 天到期、行权价 ±20%，Delta×OI×100×SPX，不翻转符号），
    #       Obelion 缺失的日期用自算复现值（同一口径，2026-12-18 验证与 Obelion 分毫不差）补齐；
    # 取值：每日水平值（与原版 (20 − netDelta)/160 × 8 一致，越负压力越大），不用日变化量；
    # 门槛：存档 P50 为 0 分点、P1 为满分点；原版修复条件 netDelta ≥ 0 对应 P40；存档满 60 个交易日后启用，最长 252 日滚动。
    ND_MIN = 60
    nd_map = {r['date']: {'date': r['date'], 'value': r['replica'], 'src': '自算复现'}
              for r in model_hist('dex_cboe') if isinstance(r.get('replica'), (int, float))}
    nd_map.update({r['date']: {'date': r['date'], 'value': r['value'], 'src': 'Obelion'} for r in model_hist('dex_obelion')})
    nd = [nd_map[d] for d in sorted(nd_map)]
    nwin = [x['value'] for x in nd[-252:]]
    nd_cal = {'window': len(nwin), 'min_required': ND_MIN, 'from': nd[-252:][0]['date'] if nd else None,
              'to': nd[-1]['date'] if nd else None,
              'obelion_days': sum(1 for x in nd[-252:] if x['src'] == 'Obelion'),
              'replica_days': sum(1 for x in nd[-252:] if x['src'] != 'Obelion')}
    if len(nwin) >= ND_MIN:
        nd_cal.update({f'p{p}': round(_q(nwin, p), 2) for p in (1, 10, 20, 40, 50)})
        nspan = nd_cal['p50'] - nd_cal['p1']
        if nspan <= 0:
            raise ValueError('net delta percentile span is zero')
        parts['net_delta'] = {'label': f"Net Delta（{nd[-1]['src']}，分位门槛）", 'max': 8, 'date': nd[-1]['date'], 'input': nd[-1]['value'],
                              'score': _clamp((nd_cal['p50'] - nd[-1]['value']) / nspan * 8, 0, 8),
                              'rule': f"≥ P50 {nd_cal['p50']:+.1f}B 得 0 分，≤ P1 {nd_cal['p1']:+.1f}B 得满分 8 分"}
        missing.pop('Net Delta Flow')
        nd_cal['percentile_now'] = _pct(nwin, nd[-1]['value'])
    for v in parts.values():
        v['score'] = round(v['score'], 2)
    got = round(sum(v['score'] for v in parts.values()), 1)
    cap = sum(v['max'] for v in parts.values())
    assert all(v['date'] == asof for v in parts.values()), '日期未对齐'
    stress = {'date': asof, 'partial_score': got, 'available_max': cap,
              'missing': missing, 'dealer_gamma_calibration': dg_cal,
              'net_delta_calibration': nd_cal,
              'net_delta_phase_thresholds': ({'修复（原 ≥ 0）': nd_cal['p40']} if 'p50' in nd_cal else None),
              'dealer_gamma_phase_thresholds': ({'恶化（原 -4.5B）': dg_cal['p10'], '宏观防御（原 -8.6B）': dg_cal['p1'], '修复（原 +1.5B）': dg_cal['p60']} if 'p50' in dg_cal else None),
              'components': parts, 'gex_calibration': cal,
              'gex_phase_thresholds': {'恶化（原 -50B）': cal['p10'], '修复（原 -30B）': cal['p20'], '修复（原 +25B）': cal['p60']},
              'gex_percentile_now': _pct(win, gex_now)}
    summary.append({'topic': '压力分数', 'date': g[-1]['date'],
                    'text': f"压力分数（{asof}）：{got:.1f} / {cap} 分。GEX 分项 {parts['gex']['score']:.1f} / 12（{gex_now:+.2f}B，近一年 {stress['gex_percentile_now']:.0f} 分位；门槛按近一年分位重设：P50 {cal['p50']:+.2f}B 起计分，P1 {cal['p1']:+.2f}B 满分）。" + (f"Dealer Gamma 分项 {parts['dealer_gamma']['score']:.1f} / 10（{dg[-1]['value']:+.2f}B，存档内 {dg_cal['percentile_now']} 分位）。" if 'dealer_gamma' in parts else f"Dealer Gamma 分项按同样分位方法计分，存档 {len(dwin)} / {DG_MIN} 个交易日，达到门槛后计分。") + (f"Net Delta 分项 {parts['net_delta']['score']:.1f} / 8（{nd[-1]['value']:+.1f}B，{nd[-1]['src']}，存档内 {nd_cal['percentile_now']} 分位）。" if 'net_delta' in parts else f"Net Delta 分项按同样分位方法计分，存档 {len(nwin)} / {ND_MIN} 个交易日，达到门槛后计分。") + (f"离散度分项 {parts['vixeq_vix']['score']:.1f} / 15（VIXEQ/VIX {parts['vixeq_vix']['input']:.3f}，原版公式）。" if 'vixeq_vix' in parts else '') + ("待计分：" + '、'.join(f'{k} {v} 分' for k, v in missing.items()) + "，不折算为百分制。" if missing else "全部分项已接入。")})
except Exception as e:
    errors.append(f'压力分数计算失败：{e}')

data = {'generated_at': datetime.now(timezone.utc).isoformat(), 'series': series, 'summary': summary, 'stress': stress, 'errors': errors, 'successful_sources': ok}
data.update(model_date=asof, latest_dates={**latest, **aux_dates}, auxiliary_dates=aux_dates)
if not stress:
    raise SystemExit(f'保留上次发布，模型数据不完整：{errors}')
(ROOT / 'data.json').write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2), encoding='utf-8')
for x in summary:
    print(x['text'])
print(f'Updated {ok}/{TOTAL} sources; {len(errors)} errors')
if ok == 0:
    raise SystemExit('All sources failed')
