#!/usr/bin/env python3
"""美股「约五年一遇」机会快照 → data/opportunity.json

只用免费公开数据，不调用 AI：
- 大盘分、板块：Yahoo 日线，每次运行都更新。
- 个股：标普 500 名单（维基百科）+ Yahoo 周线 + SEC 财报，6 天内抓过就跳过。
- data/opportunity-review.json 是人工联网核实的结论；公司出了新财报或满 100 天就失效，变回「待核实」。
- data/prices.json 是一份通用名单的收盘价（标普 500 + 常见 ETF 和热门股），给月检页预填现价；名单和持仓无关。
- log 记录每次入选之后跑赢还是跑输标普 500；alerts 记住提醒发到哪一步，避免重复。
任何一块抓取失败都保留上一份并记进 errors，不用默认值冒充数据。
规则依据与回测见 README「机会页」。
"""
import bisect, csv, html, io, json, os, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from urllib.request import Request, urlopen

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
HORIZON = {'stock': 365, 'rejected': 365, 'sector': 91}   # 每条记录跟踪多久
REARM = 20   # 机会分从提醒档回落 20 分以上才重新计数，避免在线附近反复发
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


def clamp(v, a, b):
    return max(a, min(b, v))


def daily(symbol, span):
    r = json.loads(get('https://query1.finance.yahoo.com/v8/finance/chart/%s?range=%s&interval=1d' % (symbol.replace('^', '%5E'), span)))['chart']['result'][0]
    close = r['indicators']['quote'][0]['close']
    adj = (r['indicators'].get('adjclose') or [{}])[0].get('adjclose') or close
    rows = [(t, c, a) for t, c, a in zip(r['timestamp'], close, adj) if c is not None and a is not None]
    if len(rows) < 260:
        raise RuntimeError('%s 只有 %d 天行情' % (symbol, len(rows)))
    return rows


def market_score(drawdown, vix5, below):
    """深度 50 + 恐慌 25 + 普跌 25；75 分以上在 1999 年以来出现过 5 段。"""
    parts = (50 * clamp(drawdown / .30, 0, 1), 25 * clamp((vix5 - 15) / 25, 0, 1), 25 * clamp(below, 0, 1))
    return round(sum(parts)), [round(p, 1) for p in parts]


def tier(score):
    return '约五年一遇' if score >= 75 else ('明显下跌' if score >= 50 else '平常')


def pick_sectors(rows):
    """过去 12 个月总回报最高的 3 个，且在 200 日均线上方；不够就少给。"""
    return [r for r in sorted(rows, key=lambda r: -r['ret12'])[:3] if r['above200']]


def market_and_sectors():
    with ThreadPoolExecutor(3) as ex:
        sp, vix, *etf = ex.map(lambda a: daily(*a), [('^GSPC', '5y'), ('^VIX', '2y')] + [(s, '2y') for s, _ in SECTORS])
    rows = []
    for (sym, name), d in zip(SECTORS, etf):
        adj = [x[2] for x in d]
        rows.append({'code': sym, 'name': name, 'ret12': round((adj[-1] / adj[-253] - 1) * 100, 1),
                     'ret6': round((adj[-1] / adj[-127] - 1) * 100, 1), 'above200': adj[-1] > sum(adj[-200:]) / 200})
    closes = [x[1] for x in sp]
    dd = 1 - closes[-1] / max(closes)
    v5 = sum(x[1] for x in vix[-5:]) / 5
    below = sum(not r['above200'] for r in rows) / len(rows)
    score, parts = market_score(dd, v5, below)
    asof = datetime.fromtimestamp(sp[-1][0], timezone.utc).strftime('%Y-%m-%d')
    return ({'score': score, 'tier': tier(score), 'parts': parts, 'drawdown': round(dd * 100, 1), 'vix5': round(v5, 1),
             'sectorsBelow': sum(not r['above200'] for r in rows), 'sectorsTotal': len(rows), 'spClose': round(closes[-1], 2), 'date': asof},
            {'date': asof, 'top': pick_sectors(rows), 'all': sorted(rows, key=lambda r: -r['ret12'])})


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
    px = {k: round(c, 4 if c < 1 else 2) for k, (d, c) in sorted(last.items()) if d == day}   # 停牌、退市的旧价不要
    if len(px) < .9 * expected:
        raise RuntimeError('只拿到 %d / %d 只' % (len(px), expected))
    return {'date': day, 'generated_at': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'px': px}


def refresh_prices():
    try:
        with open(PRICES, encoding='utf-8') as f:
            old = json.load(f)
    except (FileNotFoundError, ValueError):
        old = {}
    new = close_prices(old)
    # 两年的 SPY 收盘价，给“卖出后回看”算同期大盘
    new['spy'] = {datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%d'): round(c, 2) for t, c, _ in daily('SPY', '2y')}
    with open(PRICES + '.tmp', 'w', encoding='utf-8', newline='\n') as f:
        f.write(json.dumps(new, ensure_ascii=False).replace('}, "', '},\n"') + '\n')
    os.replace(PRICES + '.tmp', PRICES)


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


def level(score):
    return 75 if score >= 75 else (50 if score >= 50 else 0)


def plan_alerts(data, st):
    """返回 [(标题, 正文, 发送成功后要写入的状态)]。st 会就地处理「回落后重新计数」。"""
    out, m = [], data['market']
    now, old = level(m['score']), st.get('level', 0)
    if now > old:
        tip = '到了约五年一遇的区间，可以按计划分批考虑。' if now == 75 else '跌得比较明显，还没到约五年一遇，先准备好现金和计划。'
        out.append(('美股机会分到 %d：%s' % (m['score'], m['tier']), '%s 收盘，标普 500 离五年高点跌 %s%%，VIX 五日均 %s，%d / %d 个板块跌破 200 日线。\n\n%s\n\n[打开机会页](%s)'
                    % (m['date'], m['drawdown'], m['vix5'], m['sectorsBelow'], m['sectorsTotal'], tip, PAGE), {'level': now}))
    elif m['score'] < old - REARM:
        st['level'] = now
    asked = st.setdefault('asked', {})
    codes = {s['code'] for s in (data.get('stocks') or {}).get('list', [])}
    for c in [c for c in asked if c not in codes]:
        del asked[c]
    todo = [s for s in (data.get('stocks') or {}).get('list', []) if not s.get('review') and asked.get(s['code']) != s['reviewWhy']]
    if todo:
        rows = '\n'.join('| %s | %s | %s | 跌 %s%% | %s%% |' % (s['code'], s['name'], s['reviewWhy'], s['drawdown'], s['fcfYield']) for s in todo)
        out.append(('个股待核实：' + '、'.join(s['code'] for s in todo), '| 代码 | 公司 | 原因 | 离五年高点 | 现金流收益率 |\n|---|---|---|---|---|\n' + rows
                    + '\n\n把下面这段发给 Claude：\n\n> 核实股票终端的 ' + '、'.join(s['code'] for s in todo)
                    + '：最近一次财报有没有下调全年指引？股价为什么跌？最大的风险是什么？结论写进 opportunity-review.json 并发布。\n\n没核实前，页面不会把它们列为推荐。',
                    {'asked': {s['code']: s['reviewWhy'] for s in todo}}))
    return out


def send_issue(title, body):
    """在本仓库开一个 issue 并 @ 仓库主人，由 GitHub 发通知邮件（不再指派，否则会收到两封）。"""
    repo = os.environ['GITHUB_REPOSITORY']
    owner = repo.split('/')[0]
    payload = json.dumps({'title': title, 'body': body + '\n\n@' + owner}).encode()
    req = Request('https://api.github.com/repos/%s/issues' % repo, data=payload, method='POST',
                  headers={'Authorization': 'Bearer ' + os.environ['GITHUB_TOKEN'], 'Accept': 'application/vnd.github+json', 'User-Agent': 'stock-analyze'})
    with urlopen(req, timeout=30) as r:
        r.read()


def monthly(data, today):
    m = data.get('market') or {}
    return ('月检提醒 %s' % today.strftime('%Y-%m'), '该做月检了，约 5 分钟：填现价和现金 → 看偏离 → 点“记为已月检”。\n\n美股机会分：%s（%s，%s）\n\n[打开终端](%s)'
            % (m.get('score', '--'), m.get('tier', '--'), m.get('date', '--'), PAGE))


def run_alerts(data, send):
    st = data.setdefault('alerts', {})
    for title, body, patch in plan_alerts(data, st):
        send(title, body)            # 先发成功再记状态：宁可偶尔重发，不漏发
        if 'level' in patch:
            st['level'] = patch['level']
        st.setdefault('asked', {}).update(patch.get('asked', {}))


def main():
    today = datetime.now(timezone.utc).date()
    try:
        with open(OUT, encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        data = {}   # 文件损坏时直接报错退出，不覆盖里面的历史记录
    if '--monthly' in sys.argv:
        send_issue(*monthly(data, today))
        return 0
    errors, fresh = [], False
    try:
        refresh_prices()
    except Exception as e:
        errors.append('收盘价：%s' % e)
    try:
        refresh_fx()
    except Exception as e:
        errors.append('欧元汇率：%s' % e)
    try:
        data['market'], data['sectors'] = market_and_sectors()
        fresh = True
    except Exception as e:
        errors.append('大盘与板块：%s' % e)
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
            data['log'] = update_log(data.get('log') or [], picks(data), data['market']['date'], series)
        except Exception as e:
            errors.append('结果记录：%s' % e)
        if os.environ.get('GITHUB_TOKEN') and os.environ.get('GITHUB_REPOSITORY'):
            try:
                run_alerts(data, send_issue)
            except Exception as e:
                errors.append('提醒：%s' % e)
    data.update(schema=1, generated_at=datetime.now(timezone.utc).isoformat(timespec='seconds'), errors=errors)
    with open(OUT + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(OUT + '.tmp', OUT)
    print(json.dumps({'errors': errors, 'score': (data.get('market') or {}).get('score'), 'stocks': len((data.get('stocks') or {}).get('list', []))}, ensure_ascii=False))
    return 2 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
