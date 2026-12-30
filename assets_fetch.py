#!/usr/bin/env python3
"""每天给主要资产和行业打分：现在的位置“几年一遇”。写 data/assets.json，由 opportunity_fetch.py 调用。

低位：比近五年最高点低多少。偏热：比近一年均价高多少。
从今天往回每 365.25 天算一段，每段取最极端的一天，排好序后第 N/T 名就是“T 年一遇”。
分数：三年一遇 50，五年一遇 75，十年一遇 100，中间按跌幅比例算。规则、回测和局限见 README。
标普 500 和沪深 300 不用这把尺子，总分由 market_score.py 算。

    python assets_fetch.py              只更新 data/assets.json
    python assets_fetch.py --backtest   重做回测，写 data/assets-backtest.json
"""
import bisect, csv, io, json, math, os, sys, time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from urllib.request import Request, urlopen

import market_fetch as mf
import market_score as ms

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, 'data', 'assets.json')
CN = os.path.join(ROOT, 'data', 'cn-history.csv')       # A 股指数历史，固定不变；之后的日子每次现取
FUNDS = os.path.join(ROOT, 'data', 'eu-funds.json')           # 人工核对过的欧洲对应基金
BACKTEST = os.path.join(ROOT, 'data', 'assets-backtest.json')
YEAR, LEVELS, SCORES = 365.25, (3, 5, 10), (50, 75, 100)
# 从几分起提醒，按类别定（Easton 2026-12-30）。回测里 50 分只对美股行业有用；黄金、美元、国债到了线之后反而比平常差，所以只显示不提醒（0）。
# 标普 500 和沪深 300 用自己的线，见 market_score.py。页面 index.html 里的 AS_FROM 要和这里一样，测试会对。
ALERT_FROM = {'us': 50, 'crypto': 50, 'index': 75, 'cn': 75, 'world': 75, 'theme': 75, 'metal': 0, 'other': 0}
# 代码、名称、分组、回测归类
ASSETS = [
    ('^GSPC', '标普 500', '主要', 'index'), ('^NDX', '纳斯达克 100', '主要', 'index'), ('000300', '沪深 300', '主要', 'index'), ('^HSI', '恒生指数', '主要', 'index'),
    ('GC=F', '黄金', '主要', 'other'), ('DX-Y.NYB', '美元指数', '主要', 'other'), ('TLT', '美国长期国债', '主要', 'other'), ('IEF', '美国中期国债', '主要', 'other'),
    ('BTC-USD', '比特币', '主要', 'crypto'), ('ETH-USD', '以太坊', '主要', 'crypto'),
    ('XLK', '科技', '美股行业', 'us'), ('XLC', '通信服务', '美股行业', 'us'), ('XLY', '可选消费', '美股行业', 'us'), ('XLP', '必需消费', '美股行业', 'us'),
    ('XLV', '医疗保健', '美股行业', 'us'), ('XLF', '金融', '美股行业', 'us'), ('XLI', '工业', '美股行业', 'us'), ('XLE', '能源', '美股行业', 'us'),
    ('XLB', '原材料', '美股行业', 'us'), ('XLU', '公用事业', '美股行业', 'us'), ('XLRE', '房地产', '美股行业', 'us'),
    ('000993', '信息技术', 'A 股行业', 'cn'), ('000994', '通信', 'A 股行业', 'cn'), ('000989', '可选消费', 'A 股行业', 'cn'), ('000990', '主要消费', 'A 股行业', 'cn'),
    ('000991', '医药', 'A 股行业', 'cn'), ('399986', '银行', 'A 股行业', 'cn'), ('931775', '房地产', 'A 股行业', 'cn'), ('000988', '工业', 'A 股行业', 'cn'),
    ('000987', '原材料', 'A 股行业', 'cn'), ('000986', '能源', 'A 股行业', 'cn'), ('000995', '公用事业', 'A 股行业', 'cn'), ('399967', '军工', 'A 股行业', 'cn'),
    # 全球市场用美国上市的单一国家基金打分（美元，含股息）。只收欧洲买得到对应产品（规模 1 亿欧元以上）、历史满 14 年的，见 README「全球市场」
    ('EWJ', '日本', '全球市场', 'world'), ('EWY', '韩国', '全球市场', 'world'), ('EWT', '台湾', '全球市场', 'world'), ('INDA', '印度', '全球市场', 'world'),
    ('EIDO', '印尼', '全球市场', 'world'), ('VNM', '越南', '全球市场', 'world'), ('THD', '泰国', '全球市场', 'world'), ('EWZ', '巴西', '全球市场', 'world'),
    ('EWW', '墨西哥', '全球市场', 'world'), ('EZA', '南非', '全球市场', 'world'), ('EPOL', '波兰', '全球市场', 'world'), ('EWU', '英国', '全球市场', 'world'),
    ('EWC', '加拿大', '全球市场', 'world'), ('EWA', '澳大利亚', '全球市场', 'world'), ('VGK', '欧洲', '全球市场', 'world'), ('EEM', '新兴市场', '全球市场', 'world'),
    ('SOXX', '半导体', '主题和商品', 'theme'), ('IWM', '美国小盘股', '主题和商品', 'theme'), ('IBB', '生物科技', '主题和商品', 'theme'), ('GDX', '金矿股', '主题和商品', 'theme'),
    ('ICLN', '清洁能源', '主题和商品', 'theme'), ('URA', '铀矿股', '主题和商品', 'theme'), ('SI=F', '白银', '主题和商品', 'metal'), ('PL=F', '铂金', '主题和商品', 'metal'),
]


# ---------- 尺子 ----------
NOT_USD = {a[0] for a in ASSETS if a[3] == 'cn'} | {'000300', '^HSI', 'DX-Y.NYB'}     # 这些不是美元价格，不折欧元


def drawdowns(rows, days=1826):
    """rows = [(日序号, 收盘)]，返回每天比近五年最高点低多少。"""
    q, out = deque(), []
    for t, v in rows:
        while q and q[-1][1] <= v:
            q.pop()
        q.append((t, v))
        while q[0][0] <= t - days:
            q.popleft()
        out.append(1 - v / q[0][1])
    return out


def heats(rows, days=365):
    """每天比近一年均价高多少。"""
    q, s, out = deque(), 0, []
    for t, v in rows:
        q.append((t, v))
        s += v
        while q[0][0] <= t - days:
            s -= q.popleft()[1]
        out.append(v / (s / len(q)) - 1)
    return out


def extremes(times, vals, end, start):
    """从 end 往回每年一段，每段最极端的值，从大到小。"""
    best = {}
    for j in range(start, end + 1):
        k = int((times[end] - times[j]) / YEAR)
        if vals[j] > best.get(k, 0):
            best[k] = vals[j]
        else:
            best.setdefault(k, 0)
    return sorted(best.values(), reverse=True)


def level_at(ext, years):
    r = max(1, len(ext) / years) - 1
    i = int(r)
    return ext[i] + (ext[min(i + 1, len(ext) - 1)] - ext[i]) * (r - i)


def score(x, levels):
    if x <= 0:
        return 0
    a, s = 0, 0
    for b, t in zip(levels, SCORES):
        if x < b:
            return s + (t - s) * (x - a) / (b - a)
        a, s = b, t
    return 100


def every(x, ext):
    """平均几年一遇；比以往都极端时等于历史长度。"""
    if x <= 0:
        return 0
    n = len(ext)
    if x >= ext[0]:
        return n
    for i in range(n - 1):
        if x >= ext[i + 1]:
            gap = ext[i] - ext[i + 1]
            return n / (i + 1 + ((ext[i] - x) / gap if gap else 1))
    return 1


def spans(years):
    """[2008, 2009, 2020] → 2008–09、2020"""
    out = []
    for y in sorted(set(years)):
        if out and y == out[-1][1] + 1:
            out[-1][1] = y
        else:
            out.append([y, y])
    return '、'.join(str(a) if a == b else '%d–%02d' % (a, b % 100) for a, b in out)


def rate(series):
    """series = [('YYYY-MM-DD', 收盘)]，返回这一项的全部结果。"""
    rows = [(date.fromisoformat(d).toordinal(), v) for d, v in series if v and v > 0]
    times = [t for t, _ in rows]
    if len(rows) < 500 or times[-1] - times[0] < 6 * YEAR:
        raise RuntimeError('历史太短')
    if any(b <= a for a, b in zip(times, times[1:])):
        raise RuntimeError('日期顺序不对')
    start = next(i for i, t in enumerate(times) if t >= times[0] + 365)
    last, cold, hot = len(rows) - 1, drawdowns(rows), heats(rows)
    ce, he = extremes(times, cold, last, start), extremes(times, hot, last, start)
    cl, hl = [level_at(ce, y) for y in LEVELS], [level_at(he, y) for y in LEVELS]
    high = rows[-1][1] / (1 - cold[-1])

    def ago(days):
        return next(i for i in range(last, -1, -1) if times[i] <= times[last] - days)
    line, step = [], 1826 / 60
    for k in range(60, -1, -1):
        line.append(round(rows[ago(int(k * step))][1] / high * 100) if times[last] - int(k * step) >= times[0] else None)
    return {'date': series[-1][0], 'price': num(rows[-1][1]), 'years': len(ce), 'down': round(cold[-1] * 100, 1), 'score': round(score(cold[-1], cl)), 'every': round(every(cold[-1], ce), 1),
            'at': [num(high * (1 - x)) for x in cl], 'atDown': [round(x * 100) for x in cl], 'week': round(score(cold[ago(7)], cl)), 'month': round(score(cold[ago(30)], cl)),
            'seen': spans(date.fromordinal(times[i]).year for i in range(start, last + 1) if cold[i] >= cl[1]),
            'above': round(hot[-1] * 100, 1), 'hot': round(score(hot[-1], hl)), 'hotEvery': round(every(hot[-1], he), 1), 'hotAt': [round(x * 100) for x in hl],
            'ret1y': round((rows[-1][1] / rows[ago(365)][1] - 1) * 100, 1), 'line': line}


def num(v):
    return round(v) if v >= 1000 else round(v, 2)


# ---------- 数据 ----------
def yahoo(code):
    url = 'https://query1.finance.yahoo.com/v8/finance/chart/%s' % code.replace('^', '%5E').replace('=', '%3D')
    r = mf.get_json(url, {'period1': 0, 'period2': 9999999999, 'interval': '1d'})['chart']['result'][0]
    q = r['indicators']
    close = q['quote'][0]['close']
    adj = (q.get('adjclose') or [{}])[0].get('adjclose')
    if adj:     # 含分红；最新一天的复权价常晚几小时才有，先用收盘价
        close = adj[:-1] + [adj[-1] or close[-1]]
    off, out = r['meta'].get('gmtoffset', 0), {}
    for t, v in zip(r['timestamp'], close):
        if v:
            out[datetime.fromtimestamp(t + off, timezone.utc).strftime('%Y-%m-%d')] = v   # 同一天有两条时用后一条（盘中价）
    return sorted(out.items())


def eurusd():
    """欧洲央行 1999 年起的每日参考汇率：1 欧元 = 多少美元。"""
    url = 'https://data-api.ecb.europa.eu/service/data/EXR/D.USD.EUR.SP00.A?detail=dataonly&format=csvdata'
    for i in range(2):
        try:
            with urlopen(Request(url, headers={'User-Agent': mf.UA}), timeout=40) as r:
                rows = [(x['TIME_PERIOD'], float(x['OBS_VALUE'])) for x in csv.DictReader(io.StringIO(r.read().decode('utf-8'))) if x['OBS_VALUE']]
            if len(rows) < 7000:
                raise RuntimeError('只有 %d 天' % len(rows))
            return sorted(rows)
        except Exception as e:
            err = e
            time.sleep(1.5)
    raise err


def in_euro(series, fx):
    """美元价格折成欧元，用当天或之前最近一天的汇率。"""
    days = [d for d, _ in fx]
    if (date.fromisoformat(series[-1][0]) - date.fromisoformat(days[-1])).days > 7:
        raise RuntimeError('汇率停在 ' + days[-1])
    return [(d, v / fx[bisect.bisect_right(days, d) - 1][1]) for d, v in series if d >= days[0]]


def euro_row(series, fx):
    x = rate(in_euro(series, fx))
    return {k: x[k] for k in ('score', 'down', 'ret1y', 'years')}


def cn_seed():
    with open(CN, encoding='utf-8') as f:
        rows = list(csv.reader(f))
    return {c: [(r[0], float(r[i])) for r in rows[1:] if r[i]] for i, c in enumerate(rows[0]) if i}


def csindex(code, since):
    d = mf.get_json('https://www.csindex.com.cn/csindex-home/perf/index-perf', {'indexCode': code, 'startDate': since.replace('-', ''), 'endDate': '20991231'},
                    headers={'User-Agent': mf.UA, 'Referer': 'https://www.csindex.com.cn/'})['data']
    return [('%s-%s-%s' % (x['tradeDate'][:4], x['tradeDate'][4:6], x['tradeDate'][6:]), float(x['close'])) for x in d if x.get('close')]


def sina(code, since):
    d = mf.get_json('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData',
                    {'symbol': ('sz' if code.startswith('399') else 'sh') + code, 'scale': 240, 'ma': 'no', 'datalen': 1000}, headers=mf.SINA_HEAD)
    return [(x['day'][:10], float(x['close'])) for x in d if x['day'][:10] >= since]


def cn(code, seed):
    old, err = seed[code], None
    since = old[-1][0]
    for source in (csindex, sina):
        try:
            new = source(code, since)
            same = dict(new).get(since)
            if not new or (same and abs(same / old[-1][1] - 1) > .005):     # 接口换了口径就不接
                raise RuntimeError('和已有历史接不上')
            return old + [x for x in new if x[0] > since]
        except Exception as e:
            err = err or e
    raise err


def jump(series, kind):
    """最后一天跳得离谱，多半是坏数据，先不用。"""
    return kind != 'crypto' and abs(series[-1][1] / series[-2][1] - 1) > .25


def track(e, series):
    """提醒之后的涨跌：满 3、6、12 个月各记一次，跟踪一年。基准价每次从同一份行情里取，分红调整后口径不变。"""
    days = [d for d, _ in series]
    end = (date.fromisoformat(e['date']) + timedelta(days=365)).isoformat()
    i = bisect.bisect_right(days, e['date']) - 1
    if i < 0 or e.get('done'):
        return
    base = series[i][1]

    def at(day):
        return round((series[bisect.bisect_right(days, day) - 1][1] / base - 1) * 100, 1)
    for key, n in (('m3', 91), ('m6', 182), ('m12', 365)):
        day = (date.fromisoformat(e['date']) + timedelta(days=n)).isoformat()
        if key not in e and days[-1] >= day:
            e[key] = at(day)
    e['asof'] = min(days[-1], end)
    e['ret'] = at(e['asof'])
    e['dip'] = round((min(v for d, v in series[i:] if d <= end) / base - 1) * 100, 1)
    e['done'] = days[-1] >= end


def level(x):
    """到了哪一档提醒线：100、75，或者“接近”那一档（美股行业和加密货币 50，沪深 300 是 65）。没到线或不提醒的类别是 0。"""
    start = x['near'] if x.get('parts') else ALERT_FROM[x['kind']]
    if not start or x['score'] < start:
        return 0
    return 100 if x['score'] >= 100 else 75 if x['score'] >= 75 else start


def add_log(assets, rows):
    """提醒邮件发出后，记下当时的位置和这类资产平常一年涨多少。"""
    for x in rows:
        line = level(x)
        bt = ms.past(x) if x.get('parts') else ((assets.get('backtest') or {}).get(x['kind']) or {}).get('low%d' % line) or {}
        assets.setdefault('log', []).append({'id': x['id'], 'name': label(x), 'kind': x['kind'], 'date': x['date'], 'level': line, 'score': x['score'], 'price': x['price'],
                                             'usual': bt.get('usual1'), 'asof': x['date'], 'ret': 0, 'dip': 0, 'done': False})


def build(old, get=None, fx=None, ex=None):
    seed, log = cn_seed() if get is None else {}, old.get('log') or []
    keep, daily, fx_error = {x['id']: x for x in old.get('list') or []}, {}, []
    if get is None:
        try:
            fx = eurusd()
        except Exception as e:
            fx_error = ['欧元口径：%s' % e]
        ex, more = ms.extras(keep, yahoo)
        fx_error += more

    def one(a):
        code, name, group, kind = a
        for i in range(2):
            try:
                s = get(code) if get else (cn(code, seed) if code in seed else yahoo(code))
                if jump(s, kind):
                    raise RuntimeError('最后一天涨跌超过 25%')
                row = dict(rate(s), id=code, name=name, group=group, kind=kind)
                if fx and code not in NOT_USD:
                    row['eur'] = euro_row(s, fx)
                daily[code] = s
                for e in log:
                    if e['id'] == code:
                        track(e, s)
                return row, None
            except Exception as e:
                err = e
                if get is None:
                    time.sleep(1.5)
        return None, '%s：%s' % (name, err)
    out, errors = [], []
    with ThreadPoolExecutor(6) as pool:
        for a, (row, err) in zip(ASSETS, list(pool.map(one, ASSETS))):
            if row and a[0] in ms.RULES and ex:
                try:
                    ms.apply(a[0], row, daily[a[0]], [daily.get(b[0]) for b in ASSETS if b[3] == ms.RULES[a[0]]['kind']], ex)
                except Exception as e:
                    err = '%s：%s' % (a[1], e)
            if err:
                errors.append(err)
                row = keep.get(a[0])      # 取不到就留上一份，日期是旧的，页面会标出来
            if row:
                out.append(row)
    if len(errors) > len(ASSETS) / 2:
        raise RuntimeError('大半没取到：' + '；'.join(errors[:3]))
    return {'schema': 1, 'date': max(x['date'] for x in out), 'generated_at': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'errors': errors + fx_error, 'log': log, 'list': out}


def live(assets, days=7):
    """数据够新的才拿来提醒和总结。"""
    cut = (date.fromisoformat(assets['date']) - timedelta(days=days)).isoformat()
    return [x for x in assets['list'] if x['date'] >= cut]


def label(x):
    return ('A 股' if x['kind'] == 'cn' else '美股' if x['kind'] == 'us' else '') + x['name'] + ('股市' if x['kind'] == 'world' else '')


def refresh():
    try:
        with open(OUT, encoding='utf-8') as f:
            old = json.load(f)
    except FileNotFoundError:
        old = {}
    data = build(old)
    for key, path in (('backtest', BACKTEST), ('funds', FUNDS)):
        try:
            with open(path, encoding='utf-8') as f:
                data[key] = json.load(f)
        except FileNotFoundError:
            pass
    save(OUT, data)
    return data


def save(path, data):
    with open(path + '.tmp', 'w', encoding='utf-8') as f:
        if 'list' in data:      # 每项一行，改动好对比
            head = {k: v for k, v in data.items() if k != 'list'}
            f.write(json.dumps(head, ensure_ascii=False)[:-1] + ', "list": [\n' + ',\n'.join(json.dumps(x, ensure_ascii=False) for x in data['list']) + '\n]}\n')
        else:
            json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(path + '.tmp', path)


# ---------- 回测：逐周重放，每一周只用当时已有的数据 ----------
def replay(job):
    kind, series = job
    rows = []
    for d, v in series:
        t = date.fromisoformat(d).toordinal()
        if rows and rows[-1][0] // 7 == t // 7:
            rows[-1] = (t, v)
        else:
            rows.append((t, v))
    times, price = [t for t, _ in rows], [v for _, v in rows]
    start = next(i for i, t in enumerate(times) if t >= times[0] + 365)
    test = range(next((i for i, t in enumerate(times) if t >= times[0] + 365 * 9), len(rows)), len(rows))

    def after(i, w):
        return price[i + w] / price[i] - 1 if i + w < len(price) else None
    usual = [[x for x in (after(i, w) for i in test) if x is not None] for w in (52, 156)]
    usual = [sum(x) / len(x) if x else 0 for x in usual]
    out = {}
    for side, vals in (('low', drawdowns(rows)), ('hot', heats(rows))):
        scores = {}
        for i in test:
            e = extremes(times, vals, i, start)
            scores[i] = score(vals[i], [level_at(e, y) for y in LEVELS])
        for line in SCORES:
            armed, hits = True, []
            for i in test:
                if armed and scores[i] >= line:
                    armed = False
                    hits.append((after(i, 52), usual[0], after(i, 156), usual[1], min(price[i:i + 53]) / price[i] - 1 if i + 52 < len(price) else None))
                elif scores[i] < line - 25:
                    armed = True
            out['%s%d' % (side, line)] = hits
    return kind, out


def backtest():
    from multiprocessing import Pool
    seed = cn_seed()
    with ThreadPoolExecutor(6) as ex:
        jobs = list(ex.map(lambda a: (a[3], seed[a[0]] if a[0] in seed else yahoo(a[0])), [a for a in ASSETS if a[3] != 'crypto' and a[0] not in ms.RULES]))    # 加密货币历史太短，不回测；标普和沪深 300 另有打分
    with Pool(6) as p:
        done = p.map(replay, jobs)
    res = {'date': datetime.now(timezone.utc).strftime('%Y-%m-%d')}

    def pct(v):
        return round(100 * sum(v) / len(v)) if v else None
    for kind in ('index', 'us', 'cn', 'world', 'theme', 'metal', 'other', 'all'):
        for key in done[0][1]:
            h = [x for k, r in done if kind in (k, 'all') for x in r[key]]
            y1, y3, dip = [x for x in h if x[0] is not None], [x for x in h if x[2] is not None], sorted(x[4] for x in h if x[4] is not None)
            res.setdefault(kind, {})[key] = {'n': len(y1), 'y1': pct([x[0] for x in y1]), 'usual1': pct([x[1] for x in y1]), 'up1': pct([x[0] > 0 for x in y1]), 'n3': len(y3), 'y3': pct([x[2] for x in y3]),
                                             'usual3': pct([x[3] for x in y3]), 'dip': round(100 * dip[len(dip) // 2]) if dip else None, 'worst': round(100 * dip[0]) if dip else None}
    save(BACKTEST, res)
    return res


if __name__ == '__main__':
    if '--backtest' in sys.argv:
        for k, v in backtest().items():
            print(k, json.dumps(v, ensure_ascii=False))
        sys.exit(0)
    d = refresh()
    for x in d['list']:
        print(x['name'], x['date'], x['price'], x['score'], x['every'], x['down'], x['at'], x['seen'], '热', x['hot'], x['above'])
    print(d['errors'])
