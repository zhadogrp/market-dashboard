import csv, io, json, math, time
from pathlib import Path
from datetime import datetime, timezone
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
old = json.loads((ROOT / 'data.json').read_text(encoding='utf-8')) if (ROOT / 'data.json').exists() else {}
series = dict(old.get('series', {}))
errors = []
ok = 0
for key, sym in [('vix', 'VIX'), ('vvix', 'VVIX'), ('skew', 'SKEW'), ('vix9d', 'VIX9D'), ('vix3m', 'VIX3M')]:
    url = f'https://cdn.cboe.com/api/global/us_indices/daily_prices/{sym}_History.csv'
    try:
        text = None
        for i in range(3):
            try:
                with urlopen(Request(url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=45) as r:
                    text = r.read().decode('utf-8-sig')
                break
            except Exception:
                if i == 2:
                    raise
                time.sleep(3 * (i + 1))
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
data = {'generated_at': datetime.now(timezone.utc).isoformat(), 'series': series, 'errors': errors, 'successful_sources': ok}
(ROOT / 'data.json').write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2), encoding='utf-8')
print(f'Updated {ok}/6 sources; {len(errors)} errors')
if ok == 0:
    raise SystemExit('All sources failed')
