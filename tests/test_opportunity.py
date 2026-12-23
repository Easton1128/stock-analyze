"""机会抓取规则离线测试（虚构数据）。运行：python -m unittest discover tests"""
import os, sys, unittest
from datetime import date
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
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


if __name__ == '__main__':
    unittest.main()
