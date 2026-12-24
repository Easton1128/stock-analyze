#!/usr/bin/env python3
"""标普 500 和沪深 300 的总分：几项各按固定刻度换成 0–100 分，再按权重相加。由 assets_fetch.py 调用。

美股以跌幅为主，A 股以估值为主。刻度和权重来自 2026-12-24 的历史回测，依据、来源和局限见 README。
"""
import bisect, json, os
from datetime import date, timedelta

import market_fetch as mf

US_VALUE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'us-value.json')     # 十年平均盈利和通胀，每年人工更新一次
MARKS = (0, 50, 75, 100)
# parts：名称、权重、0/50/75/100 分各要到多少；deep：行业跌多少才算；lines：分数、大约几年一次；past：回测里到线之后怎样
RULES = {
    '^GSPC': {'kind': 'us', 'deep': .20, 'lines': [(75, 8)],
              'parts': [('离五年高点跌', 50, (0, .13, .20, .30)), ('跌 20% 以上的行业', 20, (0, 4 / 11, 8 / 11, 10 / 11)), ('盈利收益率比实际利率高', 30, (0, .03, .045, .06))],
              'past': {75: {'since': 1948, 'n': 10, 'y1': 16, 'usual1': 9, 'y3': 42, 'usual3': 30, 'dip': -7, 'worst': -38, 'seen': '1948、1962、1970、1973、1981、1987、2002、2008、2020、2022'}}},
    '000300': {'kind': 'cn', 'deep': .40, 'lines': [(65, 3), (75, 4)],
               'parts': [('盈利收益率比国债利率高', 30, (.03, .055, .06, .07)), ('市盈率', 30, (.05, .085, .095, .11)), ('离五年高点跌', 20, (0, .30, .40, .50)), ('跌 40% 以上的行业', 20, (0, .60, .80, 1))],
               'past': {65: {'since': 2011, 'n': 5, 'y1': 10, 'usual1': 6, 'y3': 35, 'usual3': 17, 'dip': -5, 'worst': -11, 'seen': '2011、2016、2018、2022、2023'},
                        75: {'since': 2011, 'n': 4, 'y1': 13, 'usual1': 6, 'y3': 42, 'usual3': 17, 'dip': -7, 'worst': -8, 'seen': '2012、2013、2018、2023'}}},
}


def points(x, marks):
    if x <= marks[0]:
        return 0
    for a, b, s, t in zip(marks, marks[1:], MARKS, MARKS[1:]):
        if x < b:
            return s + (t - s) * (x - a) / (b - a)
    return 100


def upto(rows, day):
    """当天或之前最近的一条；更早的没有就用第一条。"""
    return rows[max(0, bisect.bisect_right([r[0] for r in rows], day) - 1)]


def down(series, day):
    """day 那天比近五年最高点低多少。"""
    since = (date.fromisoformat(day) - timedelta(days=1826)).isoformat()
    days = [d for d, _ in series]
    j = bisect.bisect_right(days, day)
    if not j:
        return None
    return 1 - series[j - 1][1] / max(v for _, v in series[bisect.bisect_right(days, since):j])


def measure(code, b, fall=0):
    """b = 某一天的底数；fall = 假设再跌多少，指数和各行业同幅。返回每一项的数值，顺序同 parts。"""
    deeper = lambda d: max(0, 1 - (1 - d) * (1 - fall))
    wide = sum(deeper(d) >= RULES[code]['deep'] - 1e-9 for d in b['sectors']) / len(b['sectors'])
    if code == '^GSPC':
        return [deeper(b['down']), wide, b['e10'] / (b['price'] * (1 - fall)) - b['real']]
    ey = 1 / (b['pe'] * (1 - fall))
    return [ey - b['bond'], ey, deeper(b['down']), wide]


def total(code, vals):
    return sum(w * points(x, m) for x, (_, w, m) in zip(vals, RULES[code]['parts'])) / 100


def price_at(code, b, line):
    """其他条件不变、各行业同幅涨跌时，指数到多少点会到这个分数。"""
    lo, hi = -1, .95
    for _ in range(50):
        mid = (lo + hi) / 2
        lo, hi = (lo, mid) if total(code, measure(code, b, mid)) >= line else (mid, hi)
    return b['price'] * (1 - hi)


def show(code, i, x, n):
    """每一项怎么写给人看。"""
    if code == '000300' and i == 1:
        return '%.1f 倍' % (1 / x)
    if RULES[code]['parts'][i][0].endswith('行业'):
        return '%d 个' % -(-round(x * n, 6) // 1)
    return '%.1f%%' % (x * 100)


def apply(code, row, series, sectors, ex):
    """在 assets_fetch.rate 的结果上换成总分。sectors = 各行业的日线，ex = extras() 的结果。"""
    rule, last = RULES[code], row['date']
    fresh = (date.fromisoformat(last) - timedelta(days=7)).isoformat()
    sectors = [s for s in sectors if s and s[-1][0] >= fresh]
    if len(sectors) < (9 if code == '^GSPC' else 10):
        raise RuntimeError('行业只取到 %d 个' % len(sectors))
    old = (date.fromisoformat(last) - timedelta(days=30)).isoformat()
    need = ('tnx',) if code == '^GSPC' else ('pe', 'bond')
    for k in need:
        if not ex.get(k) or ex[k][-1][0] < old:
            raise RuntimeError({'tnx': '美国国债利率', 'pe': '市盈率', 'bond': '中国国债利率'}[k] + '没取到')

    def base(day):
        b = {'price': upto(series, day)[1], 'down': down(series, day), 'sectors': [d for d in (down(s, day) for s in sectors) if d is not None]}
        if code == '^GSPC':
            b.update(e10=ex['e10'], real=upto(ex['tnx'], day)[1] / 100 - ex['infl10'])
        else:       # 市盈率按点位折算到当天，官网晚更新也不影响
            d, pe = upto(ex['pe'], day)
            b.update(pe=pe * b['price'] / upto(series, d)[1], bond=upto(ex['bond'], day)[1] / 100)
        return b
    ago = lambda n: round(total(code, measure(code, base((date.fromisoformat(last) - timedelta(days=n)).isoformat()))))
    b = base(last)
    vals = measure(code, b)
    score, n, high = round(total(code, vals)), len(b['sectors']), b['price'] / (1 - b['down'])
    lines = [{'score': s, 'years': y, 'price': round(price_at(code, b, s)), 'past': rule['past'][s]} for s, y in rule['lines']]
    prices = [x['price'] for x in lines]
    row.update(score=score, near=rule['lines'][0][0], every=max([y for s, y in rule['lines'] if score >= s], default=1), week=ago(7), month=ago(30),
               at=[prices[0], prices[-1]], atDown=[round((1 - p / high) * 100) for p in (prices[0], prices[-1])], lines=lines, seen=lines[-1]['past']['seen'],
               parts=[{'name': name, 'now': show(code, i, x, n), 'hit': show(code, i, m[2], n), 'score': round(points(x, m)), 'weight': w} for i, (x, (name, w, m)) in enumerate(zip(vals, rule['parts']))],
               inputs={k: list(ex[k][-1]) for k in need})
    if code == '^GSPC':
        row['basis'] = ex['basis']
        if row.get('eur'):      # 只有跌幅跟汇率有关
            row['eur']['score'] = round(total(code, measure(code, dict(b, down=row['eur']['down'] / 100))))
    return row


def brief(x):
    return '、'.join('%s %s（%d 分）' % (p['name'], p['now'], p['score']) for p in x['parts'])


def past(x):
    """到过这条线之后怎样，取已经到的那一档，没到就取最高一档。"""
    return ([l['past'] for l in x['lines'] if x['score'] >= l['score']] or [x['lines'][-1]['past']])[-1]


# ---------- 数据 ----------
def pe_history(since):
    d = mf.get_json('https://www.csindex.com.cn/csindex-home/perf/index-perf', {'indexCode': '000300', 'startDate': since.replace('-', ''), 'endDate': '20991231'},
                    headers={'User-Agent': mf.UA, 'Referer': 'https://www.csindex.com.cn/'})['data']
    return check([('%s-%s-%s' % (x['tradeDate'][:4], x['tradeDate'][4:6], x['tradeDate'][6:]), float(x['peg'])) for x in d if x.get('peg')], 4, 60)


def cn_bond():
    d = mf.get_json('https://datacenter-web.eastmoney.com/api/data/v1/get', {'reportName': 'RPTA_WEB_TREASURYYIELD', 'columns': 'SOLAR_DATE,EMM00166466', 'pageNumber': 1, 'pageSize': 60,
                                                                            'sortColumns': 'SOLAR_DATE', 'sortTypes': -1})['result']['data']
    return check(sorted((x['SOLAR_DATE'][:10], float(x['EMM00166466'])) for x in d if x.get('EMM00166466')), .1, 10)


def check(rows, lo, hi):
    if not rows or not all(lo < v < hi for _, v in rows):
        raise RuntimeError('没有数据' if not rows else '数值离谱')
    return rows


def extras(old, yahoo, today=None):
    """利率、市盈率和十年盈利。取不到的沿用上一份里记下的那一天。返回 (数据, 没取到的说明)。"""
    since = ((today or date.today()) - timedelta(days=50)).isoformat()
    out, errors = {}, []
    for k, name, code, f in (('tnx', '美国国债利率', '^GSPC', lambda: check([x for x in yahoo('^TNX') if x[0] >= since], .1, 20)),
                             ('pe', '沪深 300 市盈率', '000300', lambda: pe_history(since)), ('bond', '中国国债利率', '000300', cn_bond)):
        try:
            out[k] = f()
        except Exception as e:
            saved = ((old.get(code) or {}).get('inputs') or {}).get(k)
            out[k] = [tuple(saved)] if saved else None
            errors.append('%s：%s' % (name, e))
    with open(US_VALUE, encoding='utf-8') as f:
        v = json.load(f)
    out.update(e10=v['e10'], infl10=v['infl10'], basis=v['date'])
    return out, errors
