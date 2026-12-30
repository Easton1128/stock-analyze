"""机会抓取规则离线测试（虚构数据）。运行：python -m unittest discover tests"""
import json, os, sys, tempfile, unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import assets_fetch as a
import market_score as ms
import health
import market_fetch as m
import opportunity_fetch as o

DEEP = [100.0] * 200 + [100 - i for i in range(1, 51)]   # 从 100 跌到 50


def fin(**k):
    f = dict(ni=[10, 11, 12], ocf=[20, 20, 20], rev=[100, 130], capex=2, sbc=3, shares=1, qrev=35, qrev0=30, qni=3, qni0=3, quarter='2026Q3')
    f.update(k)
    return f


def nosave(path, data):
    """测试里绝不写真实数据文件。"""


class Rules(unittest.TestCase):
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


def snap(*stocks):
    return {'stocks': {'list': [{'code': c, 'name': c, 'drawdown': 40, 'fcfYield': 6, 'review': None, 'reviewWhy': w} for c, w in stocks]}}


def board(**scores):
    row = {'every': 3.2, 'down': 30.1, 'price': 100, 'at': [80, 70, 60], 'hot': 0, 'group': '主要', 'kind': 'index', 'date': '2026-12-23'}
    return {'date': '2026-12-23', 'backtest': {'index': {'low75': {'n': 14, 'y1': 12, 'usual1': 9, 'dip': -19, 'worst': -65}}},
            'list': [{**row, 'id': k, 'name': k, 'score': v} if not isinstance(v, dict) else {**row, 'id': k, 'name': k, **v} for k, v in scores.items()]}


class Alerts(unittest.TestCase):
    def run_scores(self, scores, kind='us'):
        st, sent = {}, []
        for x in scores:
            o.run_alerts({'alerts': st}, board(X={'score': x, 'kind': kind}), lambda t, b: sent.append(x), nosave)
        return sent

    def test_score(self):
        self.assertEqual(self.run_scores([23, 49]), [])
        self.assertEqual(self.run_scores([49, 51, 52, 45, 55, 76, 80, 60, 77]), [51, 76])   # 在线附近来回不重复发
        self.assertEqual(self.run_scores([80, 20, 60]), [80, 60])                            # 回落够多后重新计数
        self.assertEqual(self.run_scores([76, 100, 90, 100]), [76, 100])                     # 到十年一遇再发一次

    def test_lines_by_kind(self):
        self.assertEqual({x[3] for x in a.ASSETS}, set(a.ALERT_FROM))                        # 每一类都定了线
        got = {k: self.run_scores([49, 50, 74, 75, 100], k) for k in a.ALERT_FROM}
        self.assertEqual(got, {'us': [50, 75, 100], 'crypto': [50, 75, 100], 'index': [75, 100], 'cn': [75, 100], 'world': [75, 100], 'theme': [75, 100], 'metal': [], 'other': []})
        st = {'levels': {'X': 50, 'Y': 50}}                                                  # 以前按 50 分发过的：国债不再发，A 股行业到 75 照发
        b = lambda y: board(X={'score': 90, 'kind': 'other'}, Y={'score': y, 'kind': 'cn'})
        self.assertIsNone(o.plan_alerts({}, b(70), st))
        self.assertEqual(o.plan_alerts({}, b(76), st)[0], '到五年一遇：A 股Y')

    def test_stock(self):
        st, sent = {}, []
        send = lambda t, b: sent.append((t, b))
        for s in (snap(('A', '新入围')), snap(('A', '新入围')), snap(('A', '2027-02-10 出了新财报')), snap(), snap(('A', '新入围'))):
            o.run_alerts({**s, 'alerts': st}, None, send, nosave)
        self.assertEqual([t for t, _ in sent], ['个股待核实：A'] * 3)
        self.assertIn('有没有下调全年指引', sent[0][1])

    def test_failed_send_retries(self):
        st = {}
        with self.assertRaises(OSError):
            o.run_alerts({'alerts': st}, board(X=80), lambda t, b: (_ for _ in ()).throw(OSError()), nosave)
        self.assertTrue(o.plan_alerts({}, board(X=80), st))

    def test_one_mail(self):
        b, st = board(甲=80, 乙={'score': 55, 'kind': 'us'}, 丙=60, 丁={'score': 90, 'date': '2026-11-01'}, 戊={'score': 70, 'kind': 'cn'}, 己={'score': 95, 'kind': 'other'}), {}
        title, body, patch = o.plan_alerts(snap(('A', '新入围')), b, st)
        self.assertEqual(title, '到五年一遇：甲；接近五年一遇：美股乙；个股待核实：A')      # 数据过期的丁不提醒
        self.assertIn('一年后平均 +12%（平常 +9%），一年内通常还会再跌 19%，最差 65%', body)
        self.assertEqual(patch['levels'], {'甲': 75, '乙': 50})
        self.assertIn('黄金、白银、铂金、美元、国债只显示不提醒', body)
        self.assertNotRegex(body, r'\| (丙|A 股戊|己) \|')

    def test_asset_log(self):
        b, saved = dict(board(甲=80), funds={'checked': '2026-12-24', 'notes': {'other': '不用另找。'}, 'list': {'甲': [{'name': '基金甲', 'isin': 'IE1', 'code': 'AAA', 'at': 'Xetra', 'fee': .07, 'size': 900}]}}), []
        sent = []
        for i in range(2):
            o.run_alerts({'alerts': {'levels': {'甲': 75} if i else {}}}, b, lambda t, x: sent.append(x), lambda p, d: saved.append(p))
        self.assertIn('- 甲：基金甲（盈透代码 AAA，欧元，ISIN IE1，年费 0.07%）', sent[0])
        self.assertEqual((len(b['log']), len(saved)), (1, 1))       # 没有新提醒就不记
        e = b['log'][0]
        self.assertEqual((e['level'], e['usual'], e['done']), (75, 9, False))
        e['date'], px = '2026-01-01', [100] + [90] * 99 + [110] * 100 + [120] * 400
        a.track(e, rows('2026-01-01', px[:120]))
        self.assertEqual((e['m3'], e['ret'], e['dip'], 'm6' in e, e['done']), (-10, 10, -10, False, False))
        a.track(e, rows('2026-01-01', px))
        self.assertEqual((e['m3'], e['m6'], e['m12'], e['asof'], e['done']), (-10, 10, 20, '2027-01-01', True))

    def test_real_data_untouched(self):
        with open(a.OUT, encoding='utf-8') as f:
            d = json.load(f)
        ids = {x[0] for x in a.ASSETS}
        self.assertGreater(len(d['list']), 25)          # 测试的虚构数据不能混进正式文件
        self.assertEqual([x['id'] for x in d['list'] + d['log'] if x['id'] not in ids], [])

    def test_funds(self):
        with open(a.FUNDS, encoding='utf-8') as f:
            f = json.load(f)
        self.assertEqual([x[0] for x in a.ASSETS if x[0] not in f['list'] and x[0] not in f['notes'] and x[3] not in f['notes']], [])   # 每一项都有交代
        for r in [r for v in f['list'].values() for r in v]:
            digits = ''.join(str(int(c, 36)) for c in r['isin'][:-1])
            total = sum(sum(map(int, str(int(d) * (2 if i % 2 == 0 else 1)))) for i, d in enumerate(reversed(digits)))
            self.assertEqual((10 - total % 10) % 10, int(r['isin'][-1]), r)     # ISIN 校验位

    def test_monthly(self):
        title, body = o.monthly(board(甲=80, 乙=10), date(2027, 1, 1))
        self.assertEqual(title, '月检提醒 2027-01')
        self.assertIn('接近或到了五年一遇的：甲 80 分。', body)
        self.assertIn('点“保存备份”', body)
        self.assertIn('| 甲 | 80 | 41 |', o.asset_table([dict(board(甲=80)['list'][0], eur={'score': 41})]))
        self.assertIn('| 甲 | 80 | — |', body)
        self.assertIn('没有到提醒线的', o.monthly(board(乙=60, 己={'score': 95, 'kind': 'other'}), date(2027, 1, 1))[1])
        self.assertIn('打开终端', o.monthly(None, date(2027, 1, 1))[1])
        self.assertIn('系统状态：正常\n\n[打开终端]', o.monthly(None, date(2027, 1, 1), '系统状态：正常')[1])

    def test_workflows(self):
        try:
            import yaml
        except ImportError:
            self.skipTest('没装 pyyaml')
        folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '.github', 'workflows')
        for name in os.listdir(folder):
            with open(os.path.join(folder, name), encoding='utf-8') as f:
                w = yaml.safe_load(f)       # 写错一处，整套定时任务都不会跑
            for job in w['jobs'].values():
                for step in job['steps']:
                    self.assertTrue(isinstance(step.get('run', ''), str) and ('run' in step) != ('uses' in step), (name, step))

    def test_health(self):
        h, now, mails = {}, datetime(2026, 12, 24, tzinfo=timezone.utc), []
        for ok in (True, False, False, True, False, False, False, False, False, True, False):
            m = health.record(h, 'US', ok, '超时', now)
            mails.append(bool(m))
            text = m[1] if m else text if len(mails) > 1 else ''
        self.assertEqual(mails.index(True), 6)      # 连续第 3 次才发，之后不重复
        self.assertEqual(sum(mails), 1)
        self.assertIn('上次完全正常：2026-12-24', text)
        s = health.summary(h, date(2026, 12, 28))
        self.assertIn('- 美股和市场总览：正常，更新到 2026-12-24，近一个月有 1 天没取全。', s)
        self.assertIn('⚠️ A 股行情：还没有成功记录', s)
        self.assertIn('已经 9 天没有完整更新', health.summary(h, date(2027, 1, 2)))

    def test_latest_closes(self):
        day = 1798036200   # 2026-12-23
        raw = {'AAA': {'timestamp': [day - 86400, day], 'close': [1, 2.345]}, 'BBB': {'timestamp': [day - 86400, day], 'close': [9, None]}, 'CCC': {'timestamp': None, 'close': None}}
        out = o.latest_closes(raw, 1)
        self.assertEqual((out['date'], out['px'], out['late']), ('2026-12-23', {'AAA': 2.35, 'BBB': 9}, {'BBB': '2026-12-22'}))   # 当天价缺了用前一天的，注明日期
        raw['BBB']['timestamp'][0] = day - 6 * 86400
        self.assertEqual(o.latest_closes(raw, 1)['px'], {'AAA': 2.35})     # 停牌和空数据不写
        with self.assertRaises(RuntimeError):
            o.latest_closes(raw, 3)

    def test_eu_prices(self):
        funds = {'list': {'X': [{'code': 'SXR8', 'isin': 'I1', 'at': '德国 Xetra'}, {'code': 'XRES', 'isin': 'I2', 'at': '米兰'}], 'Y': [{'code': 'BITCEUR', 'isin': 'I3', 'at': '德国 Xetra', 'quote': 'BITC.PA'}, {'code': 'OLD', 'isin': 'I4', 'at': '德国 Xetra'}]}}
        q = {'SXR8.DE': ('2026-12-30', 755.94, []), 'XRES.MI': ('2026-12-29', 26.565, [['2026-12-01', 2.0, 1], ['2026-12-30', 2.0, 1]]), 'BITC.PA': ('2026-12-30', 44.3421, []), 'OLD.DE': ('2026-12-20', 9, [])}
        out = o.eu_prices(funds, q.__getitem__)
        self.assertEqual(out['px'], {'BITCEUR': 44.3421, 'SXR8': 755.94, 'XRES': 26.565})      # 停了好几天的不写
        self.assertEqual((out['date'], out['late']), ('2026-12-30', {'XRES': '2026-12-29'}))
        self.assertEqual(out['splits'], {'XRES': [['2026-12-01', 2.0, 1]]})                  # 价格还是拆股前的，先不记
        self.assertEqual((out['isin']['I1'], out['isin']['I3'], out['alt']), ('SXR8', 'BITCEUR', {'BITC': 'BITCEUR'}))
        with self.assertRaises(RuntimeError):
            o.eu_prices(funds, {'SXR8.DE': ('2026-12-30', 1, [])}.__getitem__)

    def test_global_markets_have_a_buyable_fund(self):
        with open(a.FUNDS, encoding='utf-8') as f:
            funds = json.load(f)['list']
        for code, name, group, kind in a.ASSETS:
            if kind in ('world', 'theme', 'metal'):
                r = funds[code][0]
                self.assertRegex(r['isin'], r'^[A-Z]{2}[A-Z0-9]{9}\d$', name)
                self.assertGreaterEqual(r['size'], 100, name)        # 太小的基金可能被清盘
        self.assertEqual([r['code'] for v in funds.values() for r in v if not (isinstance(r.get('ib'), int) and r['ib'] > 0)], [])     # 每一只都在盈透查到过合约号
        codes = [r['code'] for v in funds.values() for r in v]
        self.assertEqual(len(codes), len(set(codes)))
        self.assertEqual({r['at'] for v in funds.values() for r in v}, {'德国 Xetra', '米兰'})    # 行情代码按这两个交易所拼

    def test_world_note_in_mail(self):
        text = o.history_note({}, [{'kind': 'world'}])
        self.assertIn('只有它自己跌时 21 次', text)
        self.assertNotIn('只有它自己跌', o.history_note({}, [{'kind': 'us'}]))

    def test_eu_quote_currency(self):
        bars = {'quote': [{'close': [2, 2, None, 2], 'volume': [100, 300, None, 9]}]}      # 最后一天还没收完，不算
        reply = lambda cur: json.dumps({'chart': {'result': [{'meta': {'currency': cur, 'regularMarketTime': 1798644910, 'regularMarketPrice': 5}, 'indicators': bars}]}})
        with mock.patch.object(o, 'get', lambda u: reply('EUR')):
            self.assertEqual(o.eu_quote('A.DE'), ('2026-12-30', 5.0, [], 200))
        with mock.patch.object(o, 'get', lambda u: reply('USD')), self.assertRaises(RuntimeError):
            o.eu_quote('A.DE')

    def test_missing_quotes(self):
        funds = {'list': {'X': [{'code': c, 'name': '基金' + c, 'isin': 'I' + c, 'at': '米兰'} for c in 'ABCDE']}}
        eu, mails = {}, []
        for d in ('28', '28', '29', '30', '31'):       # 28 日跑了两次，只算一天
            q = {c + '.MI': ('2026-12-' + d, 5, [], 100) for c in 'ABCD'}
            eu = o.eu_prices(funds, q.__getitem__, eu)
            mail = o.gone_mail(eu, funds)
            if mail:
                mails.append((d, mail[0]))
                self.assertIn('E（基金E，ISIN IE）', mail[1])
                for k in mail[2]:
                    eu['miss'][k]['sent'] = 1
        self.assertEqual(mails, [('30', '产品没有报价了：E')])      # 第三个交易日发一次，之后不再发
        self.assertEqual((eu['miss']['E']['n'], eu['turn']), (4, dict.fromkeys('ABCD', 100)))
        back = o.eu_prices(funds, dict(q, **{'E.MI': ('2026-12-31', 5, [], 1)}).__getitem__, eu)
        self.assertEqual(back['miss'], {})

    def test_eu_failure_keeps_us_prices(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'prices.json')
            with open(path, 'w', encoding='utf-8') as f:
                json.dump({'eu': {'date': '2026-12-28'}}, f)
            boom = mock.Mock(side_effect=RuntimeError('断了'))
            with mock.patch.object(o, 'PRICES', path), mock.patch.object(o, 'close_prices', lambda old: {'date': '2026-12-30', 'px': {'AAA': 1}}), \
                    mock.patch.object(o, 'daily', lambda *a: []), mock.patch.object(o, 'eu_prices', boom), mock.patch.object(o, 'latest_fx', lambda: {'USD': 1.1}):
                with self.assertRaisesRegex(RuntimeError, '断了'):
                    o.refresh_prices()
            with open(path, encoding='utf-8') as f:
                new = json.load(f)
            self.assertEqual((new['px'], new['eu'], new['fx']), ({'AAA': 1}, {'date': '2026-12-28'}, {'USD': 1.1}))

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

    def test_a_universe(self):
        page = lambda url, p, headers=None: {'data': {'total': 3150, 'diff': [{'f12': '%06d' % (p['pn'] * 100 + i), 'f2': 5, 'f3': 1, 'f6': 9} for i in range(100 if p['pn'] < 32 else 50)]}}
        with mock.patch.object(m, 'sina_stocks', return_value=[{'symbol': 'sh600000', 'trade': '8.1', 'changepercent': 1, 'amount': 5}] * 3000 + [{'symbol': 'sz1', 'trade': '0'}]):
            rows, name = m.fetch_a_universe()
            self.assertEqual((len(rows), rows[0]['code'], rows[0]['price'], name), (3000, '600000', 8.1, 'sina-public'))
        with mock.patch.object(m, 'sina_stocks', side_effect=OSError), mock.patch.object(m, 'get_json', side_effect=page), mock.patch.object(m.time, 'sleep'):
            rows, name = m.fetch_a_universe()
            self.assertEqual((len(rows), name), (3150, 'eastmoney-public-fallback'))

    def test_us_series(self):
        """日期是价格所属的交易日（纽约），没有收盘价的一格不收。"""
        chart = {'chart': {'result': [{'timestamp': [1798136401, 1798222801], 'meta': {'regularMarketVolume': 5}, 'indicators': {'quote': [{'close': [100, None], 'volume': [5, 0]}]}}]}}
        with mock.patch.object(m, 'get_json', return_value=chart):
            self.assertEqual(m.us_series('^GSPC'), ({'2026-12-24': (100, 5)}, 5))
        with mock.patch.object(m, 'get_json', return_value={'chart': {'result': None}}):
            self.assertEqual(m.us_series('^GSPC'), ({}, None))

    DAYS = ['2026-12-%02d' % d for d in (15, 16, 17, 18, 21, 22, 23, 24)]

    def us(self, last=100):
        return {d: (7000, last if d == self.DAYS[-1] else 100) for d in self.DAYS}, {d: (21, 0) for d in self.DAYS}

    def test_us_trade_day(self):
        """任务晚到零点后、或休市日才跑，日期都要记成真正的交易日，不多出一天。"""
        ny = lambda *t: datetime(2026, 12, *t, tzinfo=m.ZoneInfo('America/New_York'))
        hist = [{'date': d, 'slot': 'T+2h', 'turnover': 5, 'mainline': '科技', 'captured_at': d + 'T18:00'} for d in ('2026-12-23', '2026-12-26')]
        sp, vix = self.us()
        with mock.patch.object(m, 'us_sector_flow', return_value=['科技']):
            for now, slot in ((ny(24, 18), 'T+2h'), (ny(25, 1), 'T+3h'), (ny(25, 18), 'T+3h')):
                run = m.us_snapshot(now, hist, sp, 99, vix)
                self.assertEqual((run['date'], run['slot'], run['mainlineStartDate'], run['mainlineDays']), ('2026-12-24', slot, '2026-12-23', 2))
                self.assertEqual((run['turnoverScore'], run['vixScore'], run['score']), (15, 30, 45))   # 成交量平常 + 恐慌指数 21
                self.assertNotIn('turnoverEst', run)

    def test_us_volume_not_settled(self):
        """收盘后几小时标普成交量只有一半：按 SPY 的放量倍数估，并标明；缺数据就报错，不凑默认值。"""
        now = datetime(2026, 12, 24, 18, tzinfo=m.ZoneInfo('America/New_York')); sp, vix = self.us(46)
        spy = {d: (700, 12 if d == self.DAYS[-1] else 10) for d in self.DAYS}
        with mock.patch.object(m, 'us_sector_flow', return_value=['科技']), mock.patch.object(m, 'us_series', return_value=(spy, 12)):
            run = m.us_snapshot(now, [], sp, 46, vix)
            self.assertEqual((run['turnover'], run['baseline'], run['turnoverEst'], run['score']), (120, 100, True, 55))
            with self.assertRaises(RuntimeError): m.us_snapshot(now, [], {}, None, vix)
            with self.assertRaises(RuntimeError): m.us_snapshot(now, [], sp, 46, {})
        with mock.patch.object(m, 'us_sector_flow', return_value=['科技']), mock.patch.object(m, 'us_series', return_value=({}, None)):
            with self.assertRaises(RuntimeError): m.us_snapshot(now, [], sp, 46, vix)

    def test_fix_us_history(self):
        sp, vix = self.us(46)
        run = lambda d, **k: dict({'date': d, 'slot': 'T+2h', 'score': 99, 'turnover': 46, 'mainline': '科技', 'turnoverEst': True}, **k)
        out = m.fix_us_history([run('2026-11-02'), run('2026-12-23'), run('2026-12-19'), run('2026-12-24')], sp, 46, vix)
        self.assertEqual([(r['date'], r['score']) for r in out], [('2026-11-02', 99), ('2026-12-23', 45), ('2026-12-24', 99)])   # 太早的不动、周六的去掉、没补全的先不改
        self.assertEqual((out[1]['turnover'], out[1]['mainline'], 'turnoverEst' in out[1], 'turnoverEst' in out[2]), (100, '科技', False, True))
        self.assertEqual(m.fix_us_history([run('2026-12-24')], sp, 99, vix)[0]['turnover'], 46)

    def test_in_session(self):
        """盘中手动补跑，不能把半天的成交量记成当天的热度。"""
        ny = lambda *t: datetime(2026, 12, *t, tzinfo=m.ZoneInfo('America/New_York')); sp = self.us()[0]
        self.assertEqual([m.in_session(t, s) for t, s in ((ny(24, 10), sp), (ny(24, 16), sp), (ny(25, 1), sp), (ny(28, 9), sp), (ny(24, 10), {}))], [True, False, False, False, False])

    def test_slots(self):
        r = lambda d, slot, at, s: {'date': d, 'slot': slot, 'captured_at': at, 'score': s}
        out = m.fix_slots([r('2026-12-29', 'T+2h', '2026-12-30T00:01', 3), r('2026-12-29', 'T+3h', '2026-12-29T20:00', 2), r('2026-12-29', 'T+2h', '2026-12-29T18:00', 1)])
        self.assertEqual([(x['slot'], x['score']) for x in out], [('T+2h', 1), ('T+3h', 3)])

    def test_a_heat(self):
        """没有炸板数就不给封板率分；三项满了才是 100。"""
        r = {'turnover': 11712.85, 'baseline': 12141.38, 'up': 3471, 'down': 1954, 'limitup': 90, 'limitdown': 28}
        self.assertEqual(m.a_heat(r), {'formula_version': 3, 'turnoverScore': 12, 'breadthScore': 27, 'limitScore': 26, 'sealScore': 0, 'score': 65})
        self.assertEqual(m.a_heat({'turnover': 3, 'baseline': 1, 'up': 9, 'down': 1, 'limitup': 100, 'limitdown': 0})['score'], 100)
        self.assertEqual(m.a_heat({'turnover': 1, 'baseline': 2, 'up': 0, 'down': 9, 'limitup': 0, 'limitdown': 90})['score'], 0)

    def test_fx(self):
        head = 'KEY,CURRENCY,TIME_PERIOD,OBS_VALUE\n'
        row = lambda c, d, v: 'x,%s,%s,%s\n' % (c, d, v)
        text = head + ''.join(row(c, '2026-12-22', v) for c, v in (('USD', 1.05), ('CNY', 7.6), ('KRW', 1500))) + row('USD', '2026-12-23', 1.06)
        self.assertEqual(o.merge_fx({'2026-12-21': [1, 7, 1400]}, text), {'2026-12-21': [1, 7, 1400], '2026-12-22': [1.05, 7.6, 1500.0]})   # 缺币种的日子不收


def path(*legs, start=date(2000, 1, 3)):
    """按 [(天数, 终点价)] 连成折线，生成每个工作日的收盘价。"""
    out, day, price = [], start, 100.0
    for days, end in legs:
        base = price
        for i in range(days):
            price = base + (end - base) * (i + 1) / days
            day += timedelta(days=1)
            if day.weekday() < 5:
                out.append((day.isoformat(), price))
    return out


class Assets(unittest.TestCase):
    def test_ruler(self):
        ext = [.5, .4, .3, .2, .1, .1, .1, .1, .1, .1]          # 十年，每年最深的一次
        self.assertEqual([round(a.level_at(ext, y), 3) for y in (3, 5, 10)], [.267, .4, .5])
        self.assertEqual([a.every(x, ext) for x in (0, .05, .4, .6)], [0, 1, 5, 10])
        self.assertEqual([round(a.score(x, (.2, .4, .5))) for x in (0, .1, .2, .3, .4, .45, .5, .9)], [0, 25, 50, 62, 75, 88, 100, 100])

    def test_rate(self):
        x = a.rate(path((3650, 200), (200, 100), (400, 220), (3000, 400), (100, 260)))
        self.assertEqual(x['price'], 260)
        self.assertAlmostEqual(x['down'], 35, 0)
        self.assertEqual((x['score'], round(x['every'])), (100, 10))     # 近二十年里只有 2010 年那次更深
        self.assertEqual(x['seen'], '2010–11、2019–20')
        self.assertEqual(x['line'][-1], 65)
        self.assertGreater(x['at'][0], x['at'][1])
        self.assertGreater(a.rate(path((3650, 100.1), (200, 180)))['hot'], 99)

    def test_long_slump_is_not_rare(self):
        """连续几年都在低位，每一年都要算一次，不能一直当成少见。"""
        s = path((2000, 200), (300, 100), (1500, 101))
        self.assertLess(a.rate(s)['every'], 3)

    def test_euro(self):
        usd = path((3650, 200))
        fx = [(d, 1 if i < len(usd) // 2 else .5) for i, (d, _) in enumerate(usd)]       # 美元涨了一倍，欧元价格也翻倍
        self.assertEqual(a.in_euro(usd, fx)[-1][1], usd[-1][1] * 2)
        self.assertEqual(a.in_euro(usd, fx[:-3])[-1][1], usd[-1][1] * 2)         # 缺最近几天就用前一天的
        with self.assertRaises(RuntimeError):
            a.in_euro(usd, fx[:-20])
        d = a.build({}, lambda c: usd, fx)
        got = {x['id'] for x in d['list'] if 'eur' in x}
        self.assertTrue({'^GSPC', 'TLT', 'XLK', 'BTC-USD'} <= got and not got & {'000300', '^HSI', 'DX-Y.NYB', '000990'})
        self.assertNotIn('eur', a.build({}, lambda c: usd)['list'][0])           # 没有汇率也照常打分

    def test_build(self):
        good = path((3650, 200))

        def get(code):
            if code == 'GC=F':
                raise OSError('断网')
            return good[:-1] + [(good[-1][0], 90)] if code == 'TLT' else good
        old = {'list': [{'id': 'GC=F', 'name': '黄金', 'date': '2009-01-01', 'score': 9}]}
        d = a.build(old, get)
        self.assertEqual(len(d['errors']), 2)                        # 断网的，和一天跌掉一半的坏数据
        self.assertEqual([x['score'] for x in d['list'] if x['id'] == 'GC=F'], [9])
        self.assertNotIn('GC=F', [x['id'] for x in a.live(d)])
        self.assertNotIn('TLT', [x['id'] for x in d['list']])
        with self.assertRaises(RuntimeError):
            a.build({}, lambda c: [][0])

    def test_market_score(self):
        self.assertEqual([round(ms.points(x, (0, .13, .2, .3))) for x in (-1, 0, .065, .13, .165, .2, .25, .3, .9)], [0, 0, 25, 50, 62, 75, 88, 100, 100])
        for code, rule in ms.RULES.items():
            self.assertEqual(sum(w for _, w, _ in rule['parts']), 100)
            self.assertEqual([x[2][0] < x[2][1] < x[2][2] < x[2][3] for x in rule['parts']], [True] * len(rule['parts']))
            self.assertEqual({s for s, _ in rule['lines']}, set(rule['past']))
        # 2026-12-24 手算核对：股债差 6.11% 得 78、市盈率 13.07 得 38、跌 22.3% 得 37、12 个行业里 7 个得 49
        cn = {'price': 3930, 'down': .223, 'pe': 13.07, 'bond': .015367, 'sectors': [.45] * 7 + [.1] * 5}
        vals = ms.measure('000300', cn)
        self.assertEqual([round(ms.points(x, m)) for x, (_, _, m) in zip(vals, ms.RULES['000300']['parts'])], [78, 38, 37, 49])
        self.assertEqual(round(ms.total('000300', vals)), 52)
        at = ms.price_at('000300', cn, 65)
        self.assertTrue(3500 < at < 3650)
        self.assertGreaterEqual(ms.total('000300', ms.measure('000300', cn, 1 - (at - 1) / 3930)), 65)
        self.assertLess(ms.total('000300', ms.measure('000300', cn, 1 - (at + 1) / 3930)), 65)

    def composite(self, old=None, ex=None, skip=()):
        s = path((3650, 200), (200, 150), start=date(2015, 1, 5))
        last = s[-1][0]
        ex = ex or {'tnx': [(last, 5.0)], 'pe': [(last, 10.0)], 'bond': [(last, 2.0)], 'e10': 7.5, 'infl10': .03, 'basis': '2026-12'}

        def get(code):
            if code in skip:
                raise OSError('断网')
            return s
        with mock.patch.object(a.time, 'sleep'):
            d = a.build(old or {}, get, [(x, 1.0) for x, _ in s], ex)
        return {x['id']: x for x in d['list']}, d['errors']

    def test_composite(self):
        got, errors = self.composite()
        self.assertEqual(errors, [])
        us, cn = got['^GSPC'], got['000300']
        # 都跌 25%：美股 跌幅 88、行业全过 20% 得 100、7.5/150-(5%-3%)=3% 得 50；A 股 股债差 8% 得 100、市盈率 10 得 83、跌幅 42、行业没到 40%
        self.assertEqual([p['score'] for p in us['parts']], [88, 100, 50])
        self.assertEqual((us['score'], us['near'], us['every'], us['eur']['score']), (79, 75, 8, 79))
        self.assertEqual([p['score'] for p in cn['parts']], [100, 83, 42, 0])
        self.assertEqual((cn['score'], cn['near'], cn['every'], len(cn['at'])), (63, 65, 1, 2))
        self.assertEqual((a.level(us), a.level(cn), a.level(dict(cn, score=65)), a.level({'score': 50, 'kind': 'us'})), (75, 0, 65, 50))
        self.assertNotIn('parts', got['^NDX'])                      # 其他项目照旧
        self.assertEqual([p['now'] for p in cn['parts']], ['8.0%', '10.0 倍', '25.0%', '0 个'])

    def test_composite_missing(self):
        old = {'list': [{'id': '000300', 'name': '沪深 300', 'date': '2009-01-01', 'score': 9, 'parts': []}]}
        ex = {'tnx': None, 'pe': None, 'bond': [('2020-01-01', 2.0)], 'e10': 7.5, 'infl10': .03, 'basis': '2026-12'}
        got, errors = self.composite(old, ex)
        self.assertEqual(errors, ['标普 500：美国国债利率没取到', '沪深 300：市盈率没取到'])
        self.assertEqual((got['000300']['score'], '^GSPC' in got), (9, False))      # 不拿旧尺子的分数顶替
        self.assertIn('标普 500：行业只取到 8 个', self.composite(skip=('XLK', 'XLF', 'XLE'))[1])

    def test_extras(self):
        old = {'000300': {'inputs': {'pe': ['2026-12-23', 13.08], 'bond': ['2026-12-23', 1.52]}}}
        with mock.patch.object(ms, 'pe_history', side_effect=OSError('断网')), mock.patch.object(ms, 'cn_bond', return_value=[('2026-12-24', 1.53)]):
            ex, errors = ms.extras(old, lambda c: [('2020-01-01', 1.5), ('2026-12-24', 5.03)], date(2026, 12, 25))
        self.assertEqual((ex['pe'], ex['bond'], ex['tnx']), ([('2026-12-23', 13.08)], [('2026-12-24', 1.53)], [('2026-12-24', 5.03)]))
        self.assertEqual(errors, ['沪深 300 市盈率：断网'])
        with self.assertRaises(RuntimeError):
            ms.check([('2026-12-24', 503)], .1, 20)

    def test_composite_mail(self):
        got, _ = self.composite()
        d = {'date': got['000300']['date'], 'backtest': {}, 'list': [got['^GSPC'], dict(got['000300'], score=66)]}
        title, body, patch = o.plan_alerts({}, d, {})
        self.assertEqual((title, patch['levels']), ('到五年一遇：标普 500；接近五年一遇：沪深 300', {'^GSPC': 75, '000300': 65}))
        self.assertIn('沪深 300 另用一套打分，65 分约 3 年一遇、75 分约 4 年一遇：盈利收益率比国债利率高 8.0%（100 分）', body)
        self.assertIn('- 沪深 300：2011 年以来到过 5 次，一年后平均 +10%（平常 +6%）', body)
        self.assertIsNone(o.plan_alerts({}, dict(d, list=[dict(got['^GSPC'], score=74), dict(got['000300'], score=64)]), {}))
        a.add_log(d, d['list'])
        self.assertEqual([(e['level'], e['usual']) for e in d['log']], [(75, 9), (65, 6)])
        text = o.monthly(dict(d, list=[got['^GSPC']]), date(2027, 1, 1))[1]
        self.assertNotIn('该更新了', text)
        self.assertIn('美股十年平均盈利停在 2026-12，该更新了', o.monthly(dict(d, list=[got['^GSPC']]), date(2028, 3, 1))[1])

    def test_spans(self):
        self.assertEqual(a.spans([2009, 2008, 2020, 2008]), '2008–09、2020')

    def test_cn_history(self):
        seed = a.cn_seed()
        self.assertEqual(set(seed), {x[0] for x in a.ASSETS if x[3] == 'cn'} | {'000300'})
        self.assertTrue(all(len(v) > 5000 for v in seed.values()))
        with mock.patch.object(a, 'csindex', side_effect=OSError), mock.patch.object(a, 'sina', return_value=[(seed['000300'][-1][0], seed['000300'][-1][1]), ('2099-01-01', 1.0)]):
            self.assertEqual(a.cn('000300', seed)[-1], ('2099-01-01', 1.0))
        with mock.patch.object(a, 'csindex', return_value=[(seed['000300'][-1][0], 5.0)]), mock.patch.object(a, 'sina', side_effect=OSError):
            with self.assertRaises(RuntimeError):
                a.cn('000300', seed)


if __name__ == '__main__':
    unittest.main()
