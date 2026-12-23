"""机会抓取规则离线测试（虚构数据）。运行：python -m unittest discover tests"""
import os, sys, unittest
from datetime import date, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import market_fetch as m
import opportunity_fetch as o

DEEP = [100.0] * 200 + [100 - i for i in range(1, 51)]   # 从 100 跌到 50


def fin(**k):
    f = dict(ni=[10, 11, 12], ocf=[20, 20, 20], rev=[100, 130], capex=2, sbc=3, shares=1, qrev=35, qrev0=30, qni=3, qni0=3, quarter='2026Q3')
    f.update(k)
    return f


class Rules(unittest.TestCase):
    def test_score(self):
        self.assertEqual(o.market_score(.30, 40, 1)[0], 100)
        self.assertEqual(o.market_score(.60, 90, 1)[0], 100)
        self.assertEqual(o.market_score(0, 12, 0)[0], 0)
        self.assertEqual([o.tier(x) for x in (49, 50, 74, 75)], ['平常', '明显下跌', '明显下跌', '约五年一遇'])

    def test_sectors(self):
        rows = [{'code': c, 'ret12': r, 'above200': a} for c, r, a in (('A', 5, True), ('B', 9, False), ('C', 7, True), ('D', 1, True))]
        self.assertEqual([r['code'] for r in o.pick_sectors(rows)], ['C', 'A'])   # 不拿第四名凑数

    def test_stock(self):
        r, _ = o.evaluate(DEEP, fin())
        self.assertEqual((r['drawdown'], r['fcfYield'], r['rev3y']), (50, 30.0, 30))
        for want, price, k in (('跌幅不够', [100.0] * 250, {}), ('缺财报数据', DEEP, {'capex': None}), ('缺财报数据', DEEP, {'ni': [1, None, 2]}),
                               ('三年业绩没过', DEEP, {'ni': [10, -1, 12]}), ('三年业绩没过', DEEP, {'rev': [100, 105]}), ('最新一季变差', DEEP, {'qrev': 29}),
                               ('最新一季变差', DEEP, {'qni': 2}), ('不够便宜', DEEP, {'shares': 10})):
            self.assertEqual(o.evaluate(price, fin(**k)), (None, want))

    def test_rank(self):
        price = [100.0] * 100 + [40.0] * 60 + [100.0] * 60 + [64.0]   # 现在跌 36%，但有 60 周更深
        self.assertEqual(o.evaluate(price, fin())[1], '跌幅不够')

    def test_quarters(self):
        self.assertEqual(o.past_quarters(date(2026, 12, 23), 3), [(2026, 3), (2026, 2), (2026, 1)])
        self.assertEqual(o.past_quarters(date(2027, 2, 1), 3), [(2026, 4), (2026, 3), (2026, 2)])

    def test_review_expires(self):
        rv = {'stocks': {'A': {'date': '2026-12-01', 'ok': True}, 'B': {'date': '2026-06-01', 'ok': True}}}
        s = o.apply_review({'list': [{'code': c} for c in 'ABC']}, rv, date(2026, 12, 23))['list']
        self.assertEqual([bool(x['review']) for x in s], [True, False, False])

    def test_new_earnings_expires_review(self):
        rv = {'stocks': {c: {'date': '2026-12-23', 'earnings': '2026-10-28', 'ok': True} for c in 'AB'}}
        a, b = o.apply_review({'list': [{'code': 'A', 'earnings': '2027-02-10'}, {'code': 'B', 'earnings': '2026-10-28'}]}, rv, date(2027, 2, 11))['list']
        self.assertEqual((a['review'], a['reviewWhy']), (None, '2027-02-10 出了新财报'))
        self.assertTrue(b['review'])


def rows(start, prices):
    return [((date.fromisoformat(start) + timedelta(days=i)).isoformat(), p) for i, p in enumerate(prices)]


class Log(unittest.TestCase):
    def test_track(self):
        px = {'^GSPC': rows('2026-01-01', [100 + i * .1 for i in range(500)]), 'A': rows('2026-01-01', [50] * 10 + [60] * 490), 'S': rows('2026-01-01', [10] * 500)}
        cut = lambda n: (lambda c: px[c][:n])
        log = o.update_log([], [('stock', 'A', 'a'), ('sector', 'S', 's')], '2026-01-05', cut(5))
        self.assertEqual([(e['code'], e['ret'], e['done']) for e in log], [('A', 0, False), ('S', 0, False)])
        log = o.update_log(log, [('stock', 'A', 'a')], '2026-01-21', cut(21))
        self.assertEqual((len(log), log[0]['ret'], log[0]['sp']), (2, 20.0, 1.6))      # 不重复记
        log = o.update_log(log, [('sector', 'S', 's')], '2026-04-10', cut(100))         # 满 91 天换新一批，A 掉出名单仍在跟
        self.assertEqual([(e['code'], e['date'], e['done']) for e in log], [('A', '2026-01-05', False), ('S', '2026-01-05', True), ('S', '2026-04-10', False)])
        log = o.update_log(log, [('stock', 'A', 'a')], '2027-05-01', cut(486))          # 一年到期锁定，再入选另起一条
        self.assertEqual([(e['code'], e['date'], e['asof'], e['done']) for e in log if e['code'] == 'A'][0], ('A', '2026-01-05', '2027-01-05', True))
        self.assertTrue(any(e['code'] == 'A' and e['date'] == '2027-05-01' for e in o.update_log(log, [('stock', 'A', 'a')], '2027-05-01', cut(486))))

    def test_missing_quote(self):
        def series(c):
            if c != '^GSPC':
                raise RuntimeError('退市')
            return rows('2026-01-01', [100] * 30)
        e = o.update_log([{'kind': 'stock', 'code': 'X', 'name': 'x', 'date': '2026-01-02', 'done': False, 'ret': -5, 'sp': 1}], [], '2026-01-30', series)[0]
        self.assertEqual((e['ret'], e['done'], bool(e['note'])), (-5, False, True))


def snap(score, *stocks):
    return {'market': {'score': score, 'tier': 't', 'date': 'd', 'drawdown': 1, 'vix5': 1, 'sectorsBelow': 1, 'sectorsTotal': 11},
            'stocks': {'list': [{'code': c, 'name': c, 'drawdown': 40, 'fcfYield': 6, 'review': None, 'reviewWhy': w} for c, w in stocks]}}


class Alerts(unittest.TestCase):
    def run_scores(self, scores):
        st, sent = {}, []
        for x in scores:
            o.run_alerts({**snap(x), 'alerts': st}, lambda t, b: sent.append(x))
        return sent

    def test_score(self):
        self.assertEqual(self.run_scores([23, 49]), [])
        self.assertEqual(self.run_scores([49, 51, 52, 45, 55, 76, 80, 60, 77]), [51, 76])   # 在线附近来回不重复发
        self.assertEqual(self.run_scores([80, 20, 60]), [80, 60])                            # 回落够多后重新计数

    def test_stock(self):
        st, sent = {}, []
        send = lambda t, b: sent.append((t, b))
        for s in (snap(20, ('A', '新入围')), snap(20, ('A', '新入围')), snap(20, ('A', '2027-02-10 出了新财报')), snap(20), snap(20, ('A', '新入围'))):
            o.run_alerts({**s, 'alerts': st}, send)
        self.assertEqual([t for t, _ in sent], ['个股待核实：A'] * 3)
        self.assertIn('有没有下调全年指引', sent[0][1])

    def test_failed_send_retries(self):
        st = {}
        with self.assertRaises(OSError):
            o.run_alerts({**snap(80), 'alerts': st}, lambda t, b: (_ for _ in ()).throw(OSError()))
        self.assertEqual(len(o.plan_alerts(snap(80), st)), 1)

    def test_monthly(self):
        self.assertEqual(o.monthly(snap(23), date(2027, 1, 1))[0], '月检提醒 2027-01')

    def test_latest_closes(self):
        day = 1798036200   # 2026-12-23
        raw = {'AAA': {'timestamp': [day - 86400, day], 'close': [1, 2.345]}, 'BBB': {'timestamp': [day - 86400, day], 'close': [9, None]}, 'CCC': {'timestamp': None, 'close': None}}
        out = o.latest_closes(raw, 1)
        self.assertEqual((out['date'], out['px']), ('2026-12-23', {'AAA': 2.35}))   # 停牌和空数据不写
        with self.assertRaises(RuntimeError):
            o.latest_closes(raw, 3)

    def test_splits(self):
        day = 1798036200
        ev = lambda *a: {str(i): {'date': day + i * 86400, 'numerator': n, 'denominator': d} for i, (n, d) in enumerate(a)}
        self.assertEqual([x[1:] for x in o.parse_splits(ev((2, 1), (1, 20), (3, 2), (1241, 1000), (101, 100)))],
                         [[2.0, 1], [.05, 1], [1.5, 1], [1.241, 0], [1.01, 0]])   # 后两个是分拆、送股，不改股数
        t = [day - 86400, day]
        raw = {'OK': {'timestamp': t, 'close': [100, 101]}, 'JUMP': {'timestamp': t, 'close': [100, 50]},
               'FIXED': {'timestamp': t, 'close': [50, 51]}, 'NEW': {'timestamp': t, 'close': [9, 9]}}
        old = {'date': '2026-12-22', 'px': {'OK': 100, 'JUMP': 100, 'FIXED': 100}}
        self.assertEqual(o.split_suspects(raw, dict.fromkeys(raw, 1), old), ['JUMP', 'FIXED', 'NEW'])

    def test_a_prices(self):
        stocks = [{'code': '600000', 'price': 9.1}, {'code': '300001', 'price': 20}, {'code': '', 'price': 5}]
        ev = lambda c, d, n: {'SECURITY_CODE': c, 'EX_DIVIDEND_DATE': d + ' 00:00:00', 'BONUS_IT_RATIO': n}
        d = m.build_a_prices(stocks, {'510300': 4.8, '510999': 0}, [ev('300001', '2026-12-30', 5), ev('300001', '2026-06-01', 4), ev('300001', '2025-06-01', 10), ev('999999', '2026-06-01', 4)], '2026-12-23')
        self.assertEqual(d, {'date': '2026-12-23', 'px': {'300001': 20, '510300': 4.8, '600000': 9.1},   # 停牌没价的、没代码的不收
                             'splits': {'300001': [['2025-06-01', 2.0, 1], ['2026-06-01', 1.4, 1]]}})   # 还没到除权日的、名单外的不收

    def test_fx(self):
        head = 'KEY,CURRENCY,TIME_PERIOD,OBS_VALUE\n'
        row = lambda c, d, v: 'x,%s,%s,%s\n' % (c, d, v)
        text = head + ''.join(row(c, '2026-12-22', v) for c, v in (('USD', 1.05), ('CNY', 7.6), ('KRW', 1500))) + row('USD', '2026-12-23', 1.06)
        self.assertEqual(o.merge_fx({'2026-12-21': [1, 7, 1400]}, text), {'2026-12-21': [1, 7, 1400], '2026-12-22': [1.05, 7.6, 1500.0]})   # 缺币种的日子不收


if __name__ == '__main__':
    unittest.main()
