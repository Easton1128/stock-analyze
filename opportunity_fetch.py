#!/usr/bin/env python3
"""美股「约五年一遇」机会快照 → data/opportunity.json

只用免费公开数据，不调用 AI：
- 市场总览（几年一遇的评分）由 assets_fetch.py 写 data/assets.json，每次运行都更新，也用来发提醒。
- 最强板块：Yahoo 日线，每次运行都更新。
- 个股：标普 500 名单（维基百科）+ Yahoo 周线 + SEC 财报，6 天内抓过就跳过。
- data/opportunity-review.json 是人工联网核实的结论；公司出了新财报或满 100 天就失效，变回「待核实」。
- data/prices.json 是一份通用名单的收盘价（标普 500 + 常见 ETF 和热门股），给月检页预填现价；名单和持仓无关。
  里面的 eu 是页面列出的欧洲对应产品（data/eu-funds.json）的欧元收盘价，fx 是最近一天的欧洲央行汇率。
- log 记录每次入选之后跑赢还是跑输标普 500；alerts 记住提醒发到哪一步，避免重复。
任何一块抓取失败都保留上一份并记进 errors，不用默认值冒充数据。
规则依据与回测见 README「机会页」。
"""
import bisect, csv, html, io, json, os, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from urllib.request import Request, urlopen

import assets_fetch as af
import health

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, 'data', 'opportunity.json')
REVIEW = os.path.join(ROOT, 'data', 'opportunity-review.json')
PRICES = os.path.join(ROOT, 'data', 'prices.json')
FX, FX_CUR = os.path.join(ROOT, "data", "fx.json"), ["USD", "CNY", "KRW"]
# 标普 500 以外的常见 ETF 和热门股。这是公开文件，不要按自己的持仓往里加代码
EXTRA = '''SPY VOO IVV VTI VT VXUS QQQ QQQM DIA IWM RSP MDY SCHD VYM VIG VUG VTV SCHG VGT SMH SOXX IGV XBI IBB ARKK ITA VNQ
BND AGG TLT IEF SHY SGOV BIL LQD HYG GLD IAU SLV GDX EFA EEM VEA VWO KWEB FXI MCHI EWY EWJ INDA IBIT USO URA COPX TQQQ SQQQ SOXL SOXS UPRO
XLK XLF XLE XLV XLY XLP XLI XLB XLU XLRE XLC
TSM ASML ARM NVO AZN SAP SONY TM UL NVS SHEL BP TTE BABA PDD JD BIDU NIO XPEV LI TCOM NTES BILI TME FUTU SE MELI SHOP SPOT NU GRAB CPNG
RY TD ENB CNI BHP RIO VALE INFY MSTR SOFI RIVN LCID HIMS RKLB IONQ RGTI QBTS ASTS OKLO SMR NBIS CRWV ALAB CRDO MRVL SNAP PINS U NET
SNOW MDB ZS OKTA TWLO GTLB PATH AI AFRM UPST RBLX DKNG CELH CAVA ONON DUOL TEAM ZM DOCU ETSY CHWY W RDDT GME AMC MARA RIOT CLSK'''.split()
SECTORS = [('XLK', '科技'), ('XLF', '金融'), ('XLE', '能源'), ('XLV', '医疗保健'), ('XLY', '非必需消费'), ('XLP', '必需消费'),
           ('XLI', '工业'), ('XLB', '原材料'), ('XLU', '公用事业'), ('XLRE', '房地产'), ('XLC', '通信服务')]
SKIP_SECTORS = ('Financials', 'Real Estate')  # 现金流口径和普通公司不可比
REV = ('RevenueFromContractWithCustomerExcludingAssessedTax', 'Revenues')
OCF = 'NetCashProvidedByUsedInOperatingActivities'
CAPEX = 'PaymentsToAcquirePropertyPlantAndEquipment'
SHARES = 'WeightedAverageNumberOfDilutedSharesOutstanding'
STOCK_DAYS, REVIEW_DAYS, SPLIT_DAYS = 6, 100, 7
EU_LIST = os.path.join(ROOT, 'data', 'eu-funds.json')
GONE_DAYS = 3      # 欧洲产品连续几个交易日没报价就发一封邮件
THIN = 150000      # 每天成交不到这么多欧元，提示只用限价单；页面的 AS_THIN 要一样
LATE_DAYS = 4      # 当天价缺了，最多用几天前的收盘价（跨周末和假日）
HORIZON = {'stock': 365, 'rejected': 365, 'sector': 91}   # 每条记录跟踪多久
REARM = 20   # 分数从提醒档回落 20 分以上才重新计数，避免在线附近反复发
PAGE = 'https://easton1128.github.io/stock-analyze/'


def get(url, ua='Mozilla/5.0', tries=3):
    for i in range(tries):
        try:
            with urlopen(Request(url, headers={'User-Agent': ua}), timeout=30) as r:
                return r.read().decode('utf-8')
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(2 * (i + 1))


def daily(symbol, span):
    r = json.loads(get('https://query1.finance.yahoo.com/v8/finance/chart/%s?range=%s&interval=1d' % (symbol.replace('^', '%5E'), span)))['chart']['result'][0]
    close = r['indicators']['quote'][0]['close']
    adj = (r['indicators'].get('adjclose') or [{}])[0].get('adjclose') or close
    rows = [(t, c, a) for t, c, a in zip(r['timestamp'], close, adj) if c is not None and a is not None]
    if len(rows) < 260:
        raise RuntimeError('%s 只有 %d 天行情' % (symbol, len(rows)))
    return rows


def pick_sectors(rows):
    """过去 12 个月总回报最高的 3 个，且在 200 日均线上方；不够就少给。"""
    return [r for r in sorted(rows, key=lambda r: -r['ret12'])[:3] if r['above200']]


def strong_sectors():
    with ThreadPoolExecutor(3) as ex:
        etf = list(ex.map(lambda x: daily(x[0], '2y'), SECTORS))
    rows = []
    for (sym, name), d in zip(SECTORS, etf):
        adj = [x[2] for x in d]
        rows.append({'code': sym, 'name': name, 'ret12': round((adj[-1] / adj[-253] - 1) * 100, 1),
                     'ret6': round((adj[-1] / adj[-127] - 1) * 100, 1), 'above200': adj[-1] > sum(adj[-200:]) / 200})
    asof = datetime.fromtimestamp(etf[0][-1][0], timezone.utc).strftime('%Y-%m-%d')
    return {'date': asof, 'top': pick_sectors(rows), 'all': sorted(rows, key=lambda r: -r['ret12'])}


def constituents():
    page = get('https://en.wikipedia.org/wiki/List_of_S%26P_500_companies')
    table = page[page.index('id="constituents"'):]
    rows = []
    for tr in re.split(r'<tr[^>]*>', table[:table.index('</table>')])[2:]:
        c = [html.unescape(re.sub(r'<[^>]+>', '', x)).strip() for x in re.findall(r'<td[^>]*>(.*?)</td>', tr, re.S)]
        if len(c) >= 7 and re.fullmatch(r'[A-Z.]{1,6}', c[0]) and c[6].isdigit():
            rows.append({'code': c[0].replace('.', '-'), 'name': c[1], 'sector': c[2], 'cik': str(int(c[6]))})
    if len(rows) < 450:
        raise RuntimeError('标普 500 名单只解析到 %d 家' % len(rows))
    return rows


def close_prices(old):
    """通用名单的最近收盘价。Yahoo 这个接口一次最多 20 只。"""
    try:
        codes = [r['code'] for r in constituents()]
    except Exception:
        codes = list(old.get('px') or {})   # 名单读不到就沿用上次的
    codes = sorted(set(codes) | set(EXTRA))
    groups = [codes[i:i + 20] for i in range(0, len(codes), 20)]
    url = 'https://query1.finance.yahoo.com/v8/finance/spark?symbols=%s&range=5d&interval=1d'
    with ThreadPoolExecutor(6) as ex:
        parts = list(ex.map(lambda g: json.loads(get(url % ','.join(g))), groups))
    raw = {k: v for p in parts for k, v in p.items()}
    new = latest_closes(raw, len(codes))
    scanned = old.get('splitsAt') or ''
    full = not scanned or (date.fromisoformat(new['date']) - date.fromisoformat(scanned)).days >= SPLIT_DAYS
    todo = list(new['px']) if full else split_suspects(raw, new['px'], old)
    with ThreadPoolExecutor(8) as ex:
        found = dict(zip(todo, ex.map(split_events, todo)))
    new['splitsAt'] = new['date'] if full else scanned
    found = {k: [x for x in v if x[0] <= new['late'].get(k, new['date'])] for k, v in found.items()}   # 价格还是拆股前的，先不记这次拆股
    new['splits'] = {k: v for k, v in sorted({**(old.get('splits') or {}), **found}.items()) if v}
    return new


def split_suspects(raw, px, old):
    """每周全量查一次拆股；平时只查新代码、单日跳动大的、历史价被改过的，少发请求。"""
    out = []
    for code in px:
        day = {datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%d'): c for t, c in zip(raw[code]['timestamp'], raw[code]['close']) if c}
        c, was, base = list(day.values()), (old.get('px') or {}).get(code), day.get(old.get('date'))
        if not was or (base and abs(was / base - 1) > .1) or any(abs(b / a - 1) > .15 for a, b in zip(c, c[1:])):
            out.append(code)
    return out


def split_events(code):
    r = json.loads(get('https://query1.finance.yahoo.com/v8/finance/chart/%s?range=2y&interval=1mo&events=split' % code))['chart']['result'][0]
    return parse_splits((r.get('events') or {}).get('splits') or {})


def parse_splits(events):
    """→ [日期, 倍数, 是否改变股数]。Yahoo 把分拆子公司也记成 1241:1000 这样的“拆股”，那种只影响价格。"""
    out = []
    for v in sorted(events.values(), key=lambda v: v['date']):
        f = Fraction(v['numerator'] / v['denominator']).limit_denominator(100000)
        real = max(f.numerator, f.denominator) <= 100 and not .85 < f < 1.2
        out.append([datetime.fromtimestamp(v['date'], timezone.utc).strftime('%Y-%m-%d'), round(float(f), 6), int(real)])
    return out


def latest_closes(raw, expected):
    last = {}
    for code, v in raw.items():
        pts = [(t, c) for t, c in zip(v.get('timestamp') or [], v.get('close') or []) if c]
        if pts:
            last[code] = (datetime.fromtimestamp(pts[-1][0], timezone.utc).strftime('%Y-%m-%d'), pts[-1][1])
    day = max((d for d, _ in last.values()), default='')
    ok = lambda d: (date.fromisoformat(day) - date.fromisoformat(d)).days <= LATE_DAYS      # 停牌、退市的旧价不要
    px = {k: round(c, 4 if c < 1 else 2) for k, (d, c) in sorted(last.items()) if ok(d)}
    late = {k: d for k, (d, c) in sorted(last.items()) if k in px and d != day}             # Yahoo 有时缺一部分股票的当天价，先用前一天的并记下日期
    if len(px) < .9 * expected:
        raise RuntimeError('只拿到 %d / %d 只' % (len(px), expected))
    return {'date': day, 'generated_at': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'px': px, 'late': late}


def eu_quote(symbol):
    """→ 日期、价格、拆股、每天成交多少欧元（近 60 天中位数，不含当天）。"""
    r = json.loads(get('https://query1.finance.yahoo.com/v8/finance/chart/%s?range=2y&interval=1d&events=split' % symbol))['chart']['result'][0]
    m = r['meta']
    if m.get('currency') != 'EUR':
        raise RuntimeError('%s 的币种是 %s' % (symbol, m.get('currency')))
    day = datetime.fromtimestamp(m['regularMarketTime'], timezone.utc).strftime('%Y-%m-%d')
    q = ((r.get('indicators') or {}).get('quote') or [{}])[0]
    turn = sorted((c or 0) * (v or 0) for c, v in list(zip(q.get('close') or [], q.get('volume') or []))[-61:-1])
    return day, float(m['regularMarketPrice']), parse_splits((r.get('events') or {}).get('splits') or {}), round(turn[len(turn) // 2]) if turn else None


def eu_prices(funds, quote=eu_quote, old=None):
    """欧洲产品的欧元收盘价，结构和美股那份一样，另带 ISIN → 代码，以及交易所代码 → 盈透代码（alt）、每天成交额（turn）、连续几个交易日没报价（miss）。个别取不到就缺着，太旧的不写。"""
    rows = {r['code']: r for v in funds['list'].values() for r in v}

    def one(r):
        try:
            return quote(r.get('quote') or r['code'] + ('.MI' if r['at'] == '米兰' else '.DE'))
        except Exception:
            return None
    with ThreadPoolExecutor(6) as ex:
        got = {k: v for k, v in zip(rows, ex.map(one, rows.values())) if v and v[1] > 0}
    day = max((v[0] for v in got.values()), default='')
    got = {k: v for k, v in sorted(got.items()) if (date.fromisoformat(day) - date.fromisoformat(v[0])).days <= LATE_DAYS}
    if len(got) < .7 * len(rows):
        raise RuntimeError('欧洲产品只拿到 %d / %d 个' % (len(got), len(rows)))
    splits, miss = {k: [x for x in v[2] if x[0] <= v[0]] for k, v in got.items()}, {}
    for k in sorted(set(rows) - set(got)):      # 同一个交易日跑几次只算一次
        m = dict(((old or {}).get('miss') or {}).get(k) or {'n': 0, 'day': ''})
        miss[k] = m if m['day'] == day else dict(m, n=m['n'] + 1, day=day)
    return {'date': day, 'generated_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
            'px': {k: round(v[1], 4) for k, v in got.items()}, 'late': {k: v[0] for k, v in got.items() if v[0] != day},
            'splits': {k: v for k, v in splits.items() if v}, 'isin': {r['isin']: k for k, r in sorted(rows.items())},
            'turn': {k: v[3] for k, v in got.items() if len(v) > 3 and v[3] is not None}, 'miss': miss,
            'alt': {r['quote'].split('.')[0]: k for k, r in sorted(rows.items()) if r.get('quote')}}


def gone_mail(eu, funds):
    """连续 3 个交易日没报价、还没说过的产品 → (标题, 正文, 代码)，没有就 None。"""
    names = {r['code']: '%s（%s，ISIN %s）' % (r['code'], r['name'], r['isin']) for v in funds['list'].values() for r in v}
    codes = [k for k, m in (eu.get('miss') or {}).items() if m['n'] >= GONE_DAYS and not m.get('sent') and k in names]
    if codes:
        return ('产品没有报价了：%s' % '、'.join(codes),
                '连续 %d 个交易日取不到报价：\n\n%s\n\n可能是停牌、改代码或清盘，也可能只是行情网站缺数据。如果你持有它，去盈透看一眼；没有持有就不用管。'
                '页面不会自动填它的价格。恢复前不会再发。\n\n要换产品的话，把这封邮件发给 Claude。' % (GONE_DAYS, '\n'.join('- ' + names[k] for k in codes)), codes)


def tell_gone(send):
    with open(PRICES, encoding='utf-8') as f:
        d = json.load(f)
    with open(EU_LIST, encoding='utf-8') as f:
        mail = gone_mail(d.get('eu') or {}, json.load(f))
    if mail:
        send(*mail[:2])
        for k in mail[2]:
            d['eu']['miss'][k]['sent'] = 1
        save_prices(d)


def save_prices(d):
    with open(PRICES + '.tmp', 'w', encoding='utf-8', newline='\n') as f:
        f.write(json.dumps(d, ensure_ascii=False).replace('}, "', '},\n"') + '\n')
    os.replace(PRICES + '.tmp', PRICES)


def latest_fx():
    with open(FX, encoding='utf-8') as f:
        d = json.load(f)
    day = max(d['eur'])
    return dict(zip(d['cur'], d['eur'][day]), date=day)


def refresh_prices():
    try:
        with open(PRICES, encoding='utf-8') as f:
            old = json.load(f)
    except (FileNotFoundError, ValueError):
        old = {}
    new = close_prices(old)
    # 两年的 SPY 收盘价，给“卖出后回看”算同期大盘
    new['spy'] = {datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%d'): round(c, 2) for t, c, _ in daily('SPY', '2y')}
    errors = []
    for key, make in (('eu', lambda: eu_prices(json.load(open(EU_LIST, encoding='utf-8')), old=old.get('eu'))), ('fx', latest_fx)):
        try:
            new[key] = make()
        except Exception as e:      # 这两块取不到不影响美股；上一份带着自己的日期，页面会判断是否过期
            errors.append(str(e))
            if old.get(key):
                new[key] = old[key]
    save_prices(new)
    if errors:
        raise RuntimeError('；'.join(errors))


def refresh_fx():
    """欧洲央行每日参考汇率（1 欧元 = 多少外币），给年度盈亏折算欧元。每天只补最近几天。"""
    try:
        with open(FX, encoding='utf-8') as f:
            old = json.load(f)['eur']
    except (FileNotFoundError, ValueError, KeyError):
        old = {}
    new = merge_fx(old, get('https://data-api.ecb.europa.eu/service/data/EXR/D.%s.EUR.SP00.A?startPeriod=%s&detail=dataonly&format=csvdata' % ('+'.join(FX_CUR), max(old, default='2022-01-01'))))
    if new == old:
        return
    with open(FX + '.tmp', 'w', encoding='utf-8', newline='\n') as f:
        f.write(json.dumps({'cur': FX_CUR, 'eur': new}, separators=(',', ':')).replace('],', '],\n') + '\n')
    os.replace(FX + '.tmp', FX)


def merge_fx(old, text):
    days = {}
    for r in csv.DictReader(io.StringIO(text)):
        if r['OBS_VALUE']:
            days.setdefault(r['TIME_PERIOD'], {})[r['CURRENCY']] = float(r['OBS_VALUE'])
    out = dict(old)
    out.update({d: [v[c] for c in FX_CUR] for d, v in days.items() if len(v) == len(FX_CUR)})
    return dict(sorted(out.items()))


def frame(tag, period, unit='USD'):
    try:
        d = json.loads(get('https://data.sec.gov/api/xbrl/frames/us-gaap/%s/%s/%s.json' % (tag, unit, period), 'stock-analyze-research/1.0'))
    except Exception as e:
        if getattr(e, 'code', None) == 404:
            return {}   # 该季度还没人申报
        raise
    return {str(x['cik']): x['val'] for x in d['data']}


def past_quarters(today, n):
    y, q, out = today.year, (today.month - 1) // 3, []
    for _ in range(n):
        if q == 0:
            y, q = y - 1, 4
        out.append((y, q))
        q -= 1
    return out


def evaluate(price, f):
    """返回 (结果字典或 None, 没过的原因)。f 是这家公司的财务数字。"""
    peak = 0
    dds = []
    for p in price:
        peak = max(peak, p)
        dds.append(1 - p / peak)
    dd, rank = dds[-1], sum(x <= dds[-1] for x in dds) / len(dds)
    if dd < .35 or rank < .90:
        return None, '跌幅不够'
    if any(v is None for v in f['ni'] + f['ocf'] + f['rev'] + [f['capex'], f['sbc'], f['shares'], f['qrev'], f['qrev0'], f['qni'], f['qni0']]):
        return None, '缺财报数据'
    if min(f['ni']) <= 0 or min(f['ocf']) <= 0 or f['rev'][1] < f['rev'][0] * 1.1 or f['ni'][-1] < f['ni'][0] * .9:
        return None, '三年业绩没过'
    if f['qrev'] < f['qrev0'] or f['qni'] <= 0 or f['qni0'] <= 0 or f['qni'] < f['qni0'] * .8:
        return None, '最新一季变差'
    y = (f['ocf'][-1] - f['capex'] - f['sbc']) / (f['shares'] * price[-1])
    if y < .05:
        return None, '不够便宜'
    return {'price': round(price[-1], 2), 'drawdown': round(dd * 100), 'rank5y': round(rank * 100), 'fcfYield': round(y * 100, 1),
            'rev3y': round((f['rev'][1] / f['rev'][0] - 1) * 100), 'qRev': round((f['qrev'] / f['qrev0'] - 1) * 100),
            'qNi': round((f['qni'] / f['qni0'] - 1) * 100), 'quarter': f['quarter']}, ''


def screen_stocks(today):
    names = [r for r in constituents() if r['sector'] not in SKIP_SECTORS]
    codes = [r['code'] for r in names]
    price = {}
    with ThreadPoolExecutor(3) as ex:
        for d in ex.map(lambda c: json.loads(get('https://query1.finance.yahoo.com/v8/finance/spark?symbols=%s&range=5y&interval=1wk' % ','.join(c))),
                        [codes[i:i + 20] for i in range(0, len(codes), 20)]):
            for k, v in d.items():
                price[k] = [x for x in (v.get('close') or []) if x]
    if sum(len(p) >= 200 for p in price.values()) < 300:
        raise RuntimeError('个股行情只拿到 %d 只' % len(price))
    y1 = today.year - 1
    # 财年不在 12 月结束的公司，当年的年报可能已经出了，所以要看到 today.year
    years, quarters = range(y1 - 4, today.year + 1), past_quarters(today, 3)
    jobs = [(t, 'CY%d' % y, 'USD') for y in years for t in ('NetIncomeLoss', OCF, *REV)] + [(t, 'CY%d' % y, 'USD') for y in (y1 - 1, y1, today.year) for t in (CAPEX, 'ShareBasedCompensation')]
    for y, q in quarters:
        jobs += [(t, 'CY%dQ%d' % (yy, q), 'USD') for yy in (y, y - 1) for t in ('NetIncomeLoss', *REV)] + [(SHARES, 'CY%dQ%d' % (y, q), 'shares')]
    jobs = list(dict.fromkeys(jobs))
    with ThreadPoolExecutor(4) as ex:   # SEC 限每秒 10 次
        F = dict(zip([j[:2] for j in jobs], ex.map(lambda j: frame(*j), jobs)))
    val = lambda tag, per, c: F.get((tag, per), {}).get(c)
    rev = lambda per, c: val(REV[0], per, c) or val(REV[1], per, c)
    out, stats = [], {}
    for r in names:
        p, c = price.get(r['code'], []), r['cik']
        if len(p) < 200:
            continue
        y = next((k for k in (today.year, y1, y1 - 1) if val('NetIncomeLoss', 'CY%d' % k, c) is not None), y1)
        f = {'ni': [val('NetIncomeLoss', 'CY%d' % k, c) for k in (y - 2, y - 1, y)], 'ocf': [val(OCF, 'CY%d' % k, c) for k in (y - 2, y - 1, y)],
             'rev': [rev('CY%d' % (y - 3), c), rev('CY%d' % y, c)], 'capex': val(CAPEX, 'CY%d' % y, c), 'sbc': val('ShareBasedCompensation', 'CY%d' % y, c),
             'shares': next((v for v in (val(SHARES, 'CY%dQ%d' % q, c) for q in quarters) if v), None), 'qrev': None, 'qrev0': None, 'qni': None, 'qni0': None, 'quarter': ''}
        for a, q in quarters:
            got = (rev('CY%dQ%d' % (a, q), c), rev('CY%dQ%d' % (a - 1, q), c), val('NetIncomeLoss', 'CY%dQ%d' % (a, q), c), val('NetIncomeLoss', 'CY%dQ%d' % (a - 1, q), c))
            if None not in got:
                f.update(qrev=got[0], qrev0=got[1], qni=got[2], qni0=got[3], quarter='%dQ%d' % (a, q))
                break
        res, why = evaluate(p, f)
        stats[why or '入围'] = stats.get(why or '入围', 0) + 1
        if res:
            out.append({'code': r['code'], 'name': r['name'], 'cik': c, **res})
    return {'date': today.isoformat(), 'checked': sum(stats.values()), 'stats': stats, 'list': sorted(out, key=lambda x: -x['fcfYield'])}


def latest_earnings(cik):
    """最近一次业绩公告（8-K 第 2.02 项）的日期。"""
    r = json.loads(get('https://data.sec.gov/submissions/CIK%010d.json' % int(cik), 'stock-analyze-research/1.0'))['filings']['recent']
    return max((d for f, d, i in zip(r['form'], r['filingDate'], r['items']) if f.startswith('8-K') and '2.02' in i), default='')


def apply_review(stocks, review, today):
    for s in stocks.get('list', []):
        v = (review.get('stocks') or {}).get(s['code'])
        s['review'], s['reviewWhy'] = None, ''
        if not v:
            s['reviewWhy'] = '新入围'
        elif s.get('earnings', '') > v.get('earnings', v['date']):
            s['reviewWhy'] = '%s 出了新财报' % s['earnings']
        elif (today - date.fromisoformat(v['date'])).days > REVIEW_DAYS:
            s['reviewWhy'] = '核实满 %d 天' % REVIEW_DAYS
        else:
            s['review'] = v
    return stocks


def picks(data):
    """今天页面上展示的推荐，以及被核实筛掉的（留作对照）。"""
    out = [('sector', r['code'], r['name']) for r in (data.get('sectors') or {}).get('top', [])]
    lst = (data.get('stocks') or {}).get('list', [])
    out += [('stock', s['code'], s['name']) for s in [x for x in lst if x.get('review') and x['review'].get('ok')][:3]]
    return out + [('rejected', s['code'], s['name']) for s in lst if s.get('review') and not s['review'].get('ok')]


def update_log(log, chosen, day, series):
    """chosen 里新出现的记一条；没到期的按日线重算入选以来的涨跌和同期标普（都不含股息）。
    板块每 91 天记一批，对应「每季看一次」；个股跟踪满一年，掉出名单也继续跟。"""
    active = {(e['kind'], e['code']) for e in log if not e['done']}
    for kind, code, name in chosen:
        if kind != 'sector' and (kind, code) not in active:
            log.append({'kind': kind, 'code': code, 'name': name, 'date': day, 'done': False})
    batch = max((e['date'] for e in log if e['kind'] == 'sector'), default='')
    if not batch or (date.fromisoformat(day) - date.fromisoformat(batch)).days >= HORIZON['sector']:
        log += [{'kind': k, 'code': c, 'name': n, 'date': day, 'done': False} for k, c, n in chosen if k == 'sector']
    sp = series('^GSPC')
    for e in log:
        if e['done']:
            continue
        end = (date.fromisoformat(e['date']) + timedelta(days=HORIZON[e['kind']])).isoformat()
        try:
            px = series(e['code'])
        except Exception:
            e['note'] = '行情取不到，停在上次结果'
            e['done'] = day >= end
            continue
        last = min(px[-1][0], sp[-1][0], end)
        at = lambda rows, d: rows[max(0, bisect.bisect_right([r[0] for r in rows], d) - 1)][1]
        e.pop('note', None)
        e.update(price=round(at(px, e['date']), 2), asof=last, ret=round((at(px, last) / at(px, e['date']) - 1) * 100, 1),
                 sp=round((at(sp, last) / at(sp, e['date']) - 1) * 100, 1), done=min(px[-1][0], sp[-1][0]) >= end)
    return log


def often(x):
    return '平常' if x['every'] < 1.5 else '约 %g 年一遇' % (round(x['every'], 1) if x['every'] < 3 else int(x['every']))


def history_note(assets, rows):
    """这一类资产过去到过五年一遇之后怎么样。"""
    kinds = {x['kind'] for x in rows if not x.get('parts')}
    names, bt, out = {'index': '纳指 100 和恒生', 'us': '美股行业', 'world': '全球市场', 'theme': '主题', 'cn': 'A 股行业', 'metal': '白银和铂金', 'other': '黄金、美元和国债'}, assets.get('backtest') or {}, []
    for k in ('index', 'us', 'world', 'theme', 'cn', 'metal', 'other'):
        r = (bt.get(k) or {}).get('low75')
        if k in kinds and r:
            out.append('- %s：到五年一遇 %d 次，一年后平均 %+d%%（平常 %+d%%），一年内通常还会再跌 %d%%，最差 %d%%。%s'
                       % (names[k], r['n'], r['y1'], r['usual1'], -r['dip'], -r['worst'], '没有“跌多了就会涨”的规律，只说明位置少见。' if r['y1'] <= r['usual1'] else ''))
    if 'world' in kinds:
        out.append('- 单个国家要分开看：全球一起跌时到线 32 次，一年后平均 +44%；只有它自己跌时 21 次，平均 +14%，8 次是亏的，还没算俄罗斯基金 2022 年几乎归零。先弄清这次是哪一种。')
    if 'crypto' in kinds:
        out.append('- 加密货币：历史只有十来年，“几年一遇”参考性低。')
    for x in rows:
        if x.get('parts'):
            p = af.ms.past(x)
            out.append('- %s：%d 年以来到过 %d 次，一年后平均 %+d%%（平常 %+d%%），三年 %+d%%（平常 %+d%%），一年内通常还会再跌 %d%%，最差 %d%%。'
                       % (x['name'], p['since'], p['n'], p['y1'], p['usual1'], p['y3'], p['usual3'], -p['dip'], -p['worst']))
    return '\n'.join(out)


def parts_note(rows):
    """标普 500 和沪深 300 是几项相加的总分，把每一项列出来。"""
    return ''.join('\n\n%s 另用一套打分，%s：%s。' % (x['name'], '、'.join('%d 分约 %d 年一遇' % (l['score'], l['years']) for l in x['lines']), af.ms.brief(x)) for x in rows if x.get('parts'))


def asset_table(rows):
    return '| 名称 | 分数 | 按欧元算 | 多少见 | 离五年高点 | 现在 | 五年一遇的位置 |\n|---|---|---|---|---|---|---|\n' + '\n'.join(
        '| %s | %d | %s | %s | -%s%% | %s | %s |' % (af.label(x), x['score'], x['eur']['score'] if x.get('eur') else '—', often(x), x['down'], x['price'], x['at'][1]) for x in rows)


def fund_note(assets, rows):
    """欧洲散户买得到的对应基金，只列信息。"""
    f, out = assets.get('funds') or {}, []
    try:
        with open(PRICES, encoding='utf-8') as fp:
            turn = json.load(fp)['eu']['turn']
    except (OSError, ValueError, KeyError):
        turn = {}
    for x in rows:
        a = (f.get('list') or {}).get(x['id']) or []
        text = '；'.join('%s（盈透代码 %s，%s，ISIN %s，年费 %.2f%%%s%s）' % (r['name'], r['code'], '美元' if r.get('usd') else '欧元', r['isin'], r['fee'], '，' + r['note'] if r.get('note') else '', '，每天成交偏少，只用限价单' if turn.get(r['code'], THIN) < THIN else '') for r in a)
        text = text or (f.get('notes') or {}).get(x['id']) or (f.get('notes') or {}).get(x['kind'])
        if text:
            out.append('- %s：%s' % (af.label(x), text))
    return '\n\n盈透能买的对应产品（%s 在盈透官网产品清单里查到，类型选 ETF、不选 CFD；只是信息，不是推荐）：\n%s' % (f['checked'], '\n'.join(out)) if out else ''


def plan_alerts(data, assets, st):
    """有新情况就返回 (标题, 正文, 发送成功后要写入的状态)，没有返回 None。一次更新最多一封。st 会就地处理“回落后重新计数”。"""
    levels, near, titles, body = st.setdefault('levels', {}), [], [], []
    st.pop('level', None)
    for x in af.live(assets) if assets else []:
        now, old = af.level(x), levels.get(x['id'], 0)
        if now > old:
            near.append(x)
        elif x['score'] < old - REARM:
            levels[x['id']] = now
            if not now:
                del levels[x['id']]
    if near:
        near.sort(key=lambda x: -x['score'])
        hit, close = [af.label(x) for x in near if x['score'] >= 75], [af.label(x) for x in near if x['score'] < 75]
        titles += (['到五年一遇：' + '、'.join(hit)] if hit else []) + (['接近五年一遇：' + '、'.join(close)] if close else [])
        body.append(asset_table(near) + '\n\n50 分是三年一遇，75 分是五年一遇，100 分是十年一遇。美股行业和加密货币从 50 分起提醒，别的从 75 分起，黄金、白银、铂金、美元、国债只显示不提醒。提醒按美元分数；欧元分数低一截，说明一部分跌幅被美元升值抵掉了。' + parts_note(near) + '\n\n过去到过之后：\n' + history_note(assets, near) + fund_note(assets, near)
                    + '\n\n怎么用：接近时只看，弄清为什么跌、现金够不够；到五年一遇再按自己事先写好的预案分批。跌得少见不等于该买。')
    asked = st.setdefault('asked', {})
    codes = {s['code'] for s in (data.get('stocks') or {}).get('list', [])}
    for c in [c for c in asked if c not in codes]:
        del asked[c]
    todo = [s for s in (data.get('stocks') or {}).get('list', []) if not s.get('review') and asked.get(s['code']) != s['reviewWhy']]
    if todo:
        names = '、'.join(s['code'] for s in todo)
        titles.append('个股待核实：' + names)
        body.append('| 代码 | 公司 | 原因 | 离五年高点 | 现金流收益率 |\n|---|---|---|---|---|\n'
                    + '\n'.join('| %s | %s | %s | -%s%% | %s%% |' % (s['code'], s['name'], s['reviewWhy'], s['drawdown'], s['fcfYield']) for s in todo)
                    + '\n\n把下面这段发给 Claude：\n\n> 核实股票终端的 ' + names
                    + '：最近一次财报有没有下调全年指引？股价为什么跌？最大的风险是什么？结论写进 opportunity-review.json 并发布。\n\n没核实前，页面不会把它们列为推荐。')
    if not titles:
        return None
    return ('；'.join(titles), '\n\n---\n\n'.join(body) + '\n\n[打开机会页](%s)' % PAGE,
            {'levels': {x['id']: af.level(x) for x in near}, 'asked': {s['code']: s['reviewWhy'] for s in todo}})


def send_issue(title, body):
    """在本仓库开一个 issue 并 @ 仓库主人，由 GitHub 发通知邮件（不再指派，否则会收到两封）。"""
    repo = os.environ['GITHUB_REPOSITORY']
    owner = repo.split('/')[0]
    payload = json.dumps({'title': title, 'body': body + '\n\n@' + owner}).encode()
    req = Request('https://api.github.com/repos/%s/issues' % repo, data=payload, method='POST',
                  headers={'Authorization': 'Bearer ' + os.environ['GITHUB_TOKEN'], 'Accept': 'application/vnd.github+json', 'User-Agent': 'stock-analyze'})
    with urlopen(req, timeout=30) as r:
        r.read()


def monthly(assets, today, status=''):
    title = '月检提醒 %s' % today.strftime('%Y-%m')
    body = '该做月检了，约 5 分钟：填现价和现金 → 看偏离 → 点“记为已月检” → 点“保存备份”，发到微信文件传输助手存好。\n\n数据只在你的手机里。iPhone 请从桌面图标打开：在 Safari 网页里用，约一周不打开就可能被系统清掉。\n\n'
    if assets:
        rows = af.live(assets)
        near = [x for x in rows if af.level(x)]
        hot = [x for x in rows if x['hot'] >= 75]
        body += ('接近或到了五年一遇的：%s。\n' % '、'.join('%s %d 分' % (af.label(x), x['score']) for x in sorted(near, key=lambda x: -x['score'])) if near else '没有到提醒线的，按月检计划走就行。\n')
        body += ('涨得少见地急的：%s。\n' % '、'.join(af.label(x) for x in hot) if hot else '') + '\n' + asset_table([x for x in rows if x['group'] == '主要'])
        body += '\n\n数据到 %s。50 分是三年一遇，75 分是五年一遇；黄金、美元、国债只显示，不算提醒。' % assets['date'] + parts_note(rows) + '\n\n'
        for x in rows:
            if x.get('basis') and (today - date.fromisoformat(x['basis'] + '-01')).days > 400:
                body += '美股十年平均盈利停在 %s，该更新了。把这句话发给 Claude：按 README 更新股票终端的 data/us-value.json 并发布。\n\n' % x['basis']
    return title, body + (status + '\n\n' if status else '') + '[打开终端](%s)' % PAGE


def run_alerts(data, assets, send, save):
    st = data.setdefault('alerts', {})
    plan = plan_alerts(data, assets, st)
    if plan:
        send(plan[0], plan[1])       # 先发成功再记状态：宁可偶尔重发，不漏发
        new = [x for x in assets['list'] if x['id'] in plan[2]['levels']] if assets else []
        for k, v in plan[2].items():
            st[k].update(v)
        if new:
            af.add_log(assets, new)
            save(af.OUT, assets)


def main():
    today = datetime.now(timezone.utc).date()
    try:
        with open(OUT, encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        data = {}   # 文件损坏时直接报错退出，不覆盖里面的历史记录
    if '--monthly' in sys.argv:
        try:
            with open(af.OUT, encoding='utf-8') as f:
                assets = json.load(f)
        except Exception:
            assets = None       # 总览读不到也要提醒月检
        send_issue(*monthly(assets, today, health.summary(health.load(), today)))
        return 0
    errors, fresh, assets = [], False, None
    try:
        refresh_fx()
    except Exception as e:
        errors.append('欧元汇率：%s' % e)
    try:
        refresh_prices()
    except Exception as e:
        errors.append('收盘价：%s' % e)
    try:
        assets = af.refresh()
        errors += assets['errors']
    except Exception as e:
        errors.append('市场总览：%s' % e)
    try:
        data['sectors'] = strong_sectors()
        fresh = True
    except Exception as e:
        errors.append('板块：%s' % e)
    old = (data.get('stocks') or {}).get('date')
    if '--stocks' in sys.argv or not old or (today - date.fromisoformat(old)).days >= STOCK_DAYS:
        try:
            data['stocks'] = screen_stocks(today)
        except Exception as e:
            errors.append('个股：%s' % e)
    try:
        with open(REVIEW, encoding='utf-8') as f:
            review = json.load(f)
        data['sectorReview'] = review.get('sectors') or {}
        if data.get('stocks'):
            for s in data['stocks']['list']:
                try:
                    s['earnings'] = latest_earnings(s['cik'])
                except Exception as e:
                    errors.append('%s 财报日期：%s' % (s['code'], e))
            apply_review(data['stocks'], review, today)
    except Exception as e:
        errors.append('核实记录：%s' % e)
    if fresh:
        try:
            cache = {}

            def series(code):
                if code not in cache:
                    cache[code] = [(datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%d'), c) for t, c, _ in daily(code, '2y')]
                return cache[code]
            data['log'] = update_log(data.get('log') or [], picks(data), data['sectors']['date'], series)
        except Exception as e:
            errors.append('结果记录：%s' % e)
    if os.environ.get('GITHUB_TOKEN') and os.environ.get('GITHUB_REPOSITORY'):
        try:
            run_alerts(data, assets, send_issue, af.save)
        except Exception as e:
            errors.append('提醒：%s' % e)
        try:
            tell_gone(send_issue)
        except Exception as e:
            errors.append('产品停报价：%s' % e)
    data.pop('market', None)
    data.update(schema=1, generated_at=datetime.now(timezone.utc).isoformat(timespec='seconds'), errors=errors)
    with open(OUT + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(OUT + '.tmp', OUT)
    print(json.dumps({'errors': errors, 'near': [x['name'] for x in (assets or {}).get('list', []) if af.level(x)], 'stocks': len((data.get('stocks') or {}).get('list', []))}, ensure_ascii=False))
    return 2 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
