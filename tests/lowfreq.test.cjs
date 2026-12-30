// 月检页离线测试（全部为虚构数据）。运行：NODE_PATH=<含 jsdom 的 node_modules> node --test tests/lowfreq.test.cjs
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), path = require('path');
const { JSDOM } = require('jsdom');
const html = fs.readFileSync(path.join(__dirname, '..', 'index.html'), 'utf8').replace(/@import url\([^)]*\);/, '');
const day = n => { const d = new Date(); d.setDate(d.getDate() + n); return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`; };
const today = day(0);
const pos = o => Object.assign({ id: 'x' + Math.random(), market: 'nonA', currency: 'USD', status: 'open', entry: 100, stop: 90, target: 150, shares: 10, openDate: day(-200) }, o);
function open(positions, lf, opp, px, pxA, settings, storage, saved) {
  const errors = [], calls = [];
  const dom = new JSDOM(html, { runScripts: 'dangerously', url: 'https://example.test/', pretendToBeVisual: true, beforeParse(w) {
    w.fetch = (...a) => { calls.push(a); if (pxA && String(a[0]).includes('prices-a.json')) return Promise.resolve({ ok: true, json: () => Promise.resolve(pxA) }); if (px && String(a[0]).includes('prices.json')) return Promise.resolve({ ok: true, json: () => Promise.resolve(px) }); if (px && px.assets && String(a[0]).includes('assets.json')) return Promise.resolve({ ok: true, json: () => Promise.resolve(px.assets) }); if (px && px.auto && String(a[0]).includes('market-auto.json')) return Promise.resolve({ ok: true, json: () => Promise.resolve(px.auto) }); if (opp && String(a[0]).includes('opportunity.json')) return Promise.resolve({ ok: true, json: () => Promise.resolve(opp) }); return Promise.reject(new Error('offline')); };
    w.addEventListener('error', e => errors.push(e.message));
    if (storage) Object.defineProperty(w.navigator, 'storage', { value: storage });
    w.localStorage.setItem('pwrt_positions', JSON.stringify(positions));
    if (settings) w.localStorage.setItem('pwrt_settings', JSON.stringify(settings));
    for (const k in saved || {}) w.localStorage.setItem(k, saved[k]);
    if (lf) w.localStorage.setItem('pwrt_lowfreq', JSON.stringify(lf));
  }});
  const d = dom.window.document;
  return { d, w: dom.window, errors, calls, t: id => d.getElementById(id).textContent, click: id => d.getElementById(id).click(),
    set: (id, v) => { d.getElementById(id).value = v; }, tab: s => d.querySelector(`.tab-btn[data-screen="${s}"]`).click(), lf: () => JSON.parse(dom.window.localStorage.getItem('pwrt_lowfreq')) };
}
const rules = o => Object.assign({ targets: [{ code: 'AAA', pct: 60 }, { code: 'BBB', pct: 30 }], band: 5, maxTrades: 2, minHold: 90, interval: 30, cash: 0, contrib: 0, saved: true }, o);

test('旧数据直接打开不报错，未设规则时不干扰计算器', () => {
  const p = open([pos({ code: 'AAA' })]); p.tab('lowfreq');
  assert.deepEqual(p.errors, []); assert.match(p.t('lfStatus'), /还没设规则/); assert.equal(p.t('lfCalcBanner'), '');
});
test('偏离与可补金额：只分配现金，保留现金目标', () => {
  // 持仓 AAA 5000 + 现金 5000 = 10000；目标 60/30/现金10 => 可用 4000，缺口 1000 / 3000
  const p = open([pos({ code: 'aaa', shares: 50 })], rules({ cash: 4000, contrib: 1000 })); p.tab('lowfreq');
  const s = p.t('lfRows'); assert.equal(p.t('lf_total'), '$10,000');
  assert.match(s, /AAA.*现 50\.0% · 目标 60\.0% · 差 -10\.0 · 可补 \$1,000/); assert.match(s, /BBB.*可补 \$3,000/); assert.match(s, /现金 50\.0% · 目标 10\.0%/);
});
test('现金不足按缺口比例分，且不会出现负数', () => {
  const p = open([pos({ code: 'AAA', shares: 90 })], rules({ targets: [{ code: 'AAA', pct: 50 }, { code: 'BBB', pct: 50 }], cash: 1000 })); p.tab('lowfreq');
  assert.match(p.t('lfRows'), /BBB.*可补 \$1,000/); assert.doesNotMatch(p.t('lfRows'), /可补 \$-/); assert.match(p.t('lfRows'), /AAA偏高/);
});
test('人民币、韩元、候选不计入', () => {
  const p = open([pos({ code: 'AAA' }), pos({ code: 'KKK', currency: 'KRW' }), pos({ code: 'CCC', market: 'A', currency: 'CNY' }), pos({ code: 'WWW', status: 'watch' })], rules()); p.tab('lowfreq');
  assert.equal(p.t('lf_total'), '$1,000'); assert.doesNotMatch(p.t('lfRows'), /KKK|CCC|WWW/);
});
test('本月成交到上限时计算器出现提醒', () => {
  const p = open([pos({ code: 'AAA', status: 'closed', openDate: today, closeDate: today, closePrice: 110 })], rules()); p.tab('calc');
  assert.match(p.t('lfCalcBanner'), /达到你定的上限 2 笔/); assert.equal(p.t('lf_medianHold'), '0 天'); assert.equal(p.t('lf_shortCount'), '1 / 1'); assert.match(p.t('lf_avgWinLoss'), /\+10\.0%/);
});
test('保存规则：正确写入；超 100、重复、乱写都拒绝且不覆盖', () => {
  const p = open([]); p.tab('lowfreq'); p.set('lf_targets', 'aaa 70\nbbb：20%'); p.click('btnLfSave');
  assert.deepEqual(p.lf().targets, [{ code: 'AAA', pct: 70 }, { code: 'BBB', pct: 20 }]);
  for (const bad of ['AAA 70\nBBB 40', 'AAA 10\naaa 20', 'AAA abc']) { p.set('lf_targets', bad); p.click('btnLfSave'); assert.equal(p.lf().targets.length, 2); assert.equal(p.lf().targets[0].pct, 70); }
});
test('保存现价同步到同代码所有批次；完成月检后推到下次', () => {
  const p = open([pos({ code: 'AAA' }), pos({ code: 'AAA' })], rules()); p.tab('lowfreq');
  p.d.querySelector('[data-lfprice="AAA"]').value = '120'; p.click('btnLfPrices');
  assert.deepEqual(JSON.parse(p.w.localStorage.getItem('pwrt_positions')).map(x => x.currentPrice), [120, 120]); assert.equal(p.t('lf_total'), '$2,400');
  p.click('btnLfDone'); assert.equal(p.lf().lastReview, today); assert.match(p.t('lfStatus'), /今天不用操作/);
});
test('规则不混进设置，摘要不含金额', () => {
  const p = open([pos({ code: 'AAA' })], rules({ cash: 777 })); assert.doesNotMatch(p.w.localStorage.getItem('pwrt_settings') || '', /777|lowfreq/);
  let copied = ''; Object.defineProperty(p.w.navigator, 'clipboard', { value: { writeText: s => { copied = s; return Promise.resolve(); } } });
  p.click('btnLfCopy'); assert.match(copied, /AAA 现/); assert.doesNotMatch(copied, /777|\$/); assert.ok(copied.length < 400);
});
test('代码里的 HTML 会被转义', () => {
  const p = open([pos({ code: '<img src=x>' })], rules()); p.tab('lowfreq'); assert.equal(p.d.querySelector('#screen-lowfreq img'), null);
});

// ---------- 防黑屏、首页、标签、指数对比、机会页 ----------
const tick = () => new Promise(r => setTimeout(r, 30));
const opp = o => Object.assign({ errors: [],  sectors: { date: today, top: [{ code: 'SEA', name: '甲', ret12: 40 }] }, sectorReview: { date: today, SEA: '虚构核实' },
  stocks: { date: today, list: [] } }, o);
const stk = (code, review) => ({ code, name: code + ' 公司', price: 10, drawdown: 50, rank5y: 99, fcfYield: 8, rev3y: 20, qRev: 5, qNi: 3, quarter: '2026Q3', review });

test('日期字段异常也能打开，加载遮罩会关掉', () => {
  const p = open([pos({ code: 'AAA', openDate: 20260801 }), pos({ code: null, openDate: null }), pos({ code: 'BBB', status: 'closed', closePrice: 1, openDate: 'abc', closeDate: {} })], rules()); p.tab('lowfreq');
  assert.deepEqual(p.errors, []); assert.equal(p.d.getElementById('loadingOverlay').style.display, 'none'); assert.match(p.t('lfRows'), /AAA/);
});
test('没设规则时标签和首页保持原样，设了规则才进低频模式', () => {
  const a = open([]); assert.equal(a.d.body.classList.contains('lf-on'), false); assert.ok(a.d.getElementById('screen-cockpit').classList.contains('active'));
  const b = open([], rules()); assert.ok(b.d.body.classList.contains('lf-on')); assert.ok(b.d.getElementById('screen-lowfreq').classList.contains('active'));
  assert.deepEqual([...b.d.querySelectorAll('.tab-btn.lf-extra')].map(x => x.dataset.screen), ['cockpit', 'market', 'weekly']);
  b.click('btnTabMore'); assert.ok(b.d.getElementById('tabMoreSheet').classList.contains('show'));
  b.d.querySelector('#tabMoreSheet [data-goto="weekly"]').click();
  assert.ok(b.d.getElementById('screen-weekly').classList.contains('active')); assert.ok(b.d.getElementById('btnTabMore').classList.contains('active')); assert.equal(b.d.getElementById('tabMoreSheet').classList.contains('show'), false);
});
test('首页三种结论', () => {
  assert.match(open([], rules({ lastReview: today })).t('lfHomeText'), /今天不用操作/);
  assert.match(open([], rules({ lastReview: day(-40) })).t('lfHomeText'), /该月检了/);
  assert.match(open([pos({ code: 'AAA', openDate: today }), pos({ code: 'BBB', openDate: today })], rules({ lastReview: today })).t('lfHomeText'), /本月已到上限/);
});
test('低频模式下决策中心不再按每日评分喊加减仓', () => {
  const p = open([pos({ code: 'AAA' })], rules({ lastReview: today })); p.tab('cockpit');
  assert.doesNotMatch(p.t('reDecisionActions'), /仓位低于建议|仓位高于建议|先更新市场判断/);
  for (const id of ['mc-heroCard', 'mc-suggestionList', 'reDecisionBadge']) assert.ok(p.d.getElementById(id).closest('.lf-hide'), id);
});
test('月检记录：新增并入现金，同一天重复点只留一条', async () => {
  const sp = date => ({ assets: { schema: 1, date, errors: [], backtest: {}, list: [{ id: '^GSPC', name: '标普 500', group: '主要', kind: 'index', date, price: 5000, years: 30, down: 1, score: 10, every: 1, at: [80, 60, 50], atDown: [36, 52, 60], week: 0, month: 0, seen: '', above: 1, hot: 0, hotEvery: 1, hotAt: [10, 20, 30], ret1y: 1, line: [] }] } });
  const p = open([pos({ code: 'AAA' })], rules({ cash: 500, contrib: 200 }), opp(), sp(today)); await tick();
  p.click('btnLfDone'); p.click('btnLfDone'); const l = p.lf();
  assert.deepEqual(l.history, [{ date: today, total: 1700, flow: 200, sp: 5000 }]); assert.equal(l.cash, 700); assert.equal(l.contrib, 0);
  const q = open([pos({ code: 'AAA' })], rules({ cash: 500 }), opp(), sp(day(-9))); await tick(); q.click('btnLfDone'); assert.equal(q.lf().history[0].sp, null, '点位太旧就不记');
});
test('指数对比会扣除新增资金，缺点位的一次并到下一次', () => {
  const h = [{ date: day(-60), total: 1000, flow: 0, sp: 100 }, { date: day(-30), total: 1500, flow: 500, sp: null }, { date: today, total: 1650, flow: 0, sp: 120 }];
  const s = open([], rules({ history: h })).t('lfCompare');
  assert.match(s, /我的回报\+15\.0%/); assert.match(s, /标普 500\+20\.0%/); assert.match(s, /现在约 \$1,700；你是 \$1,650，少 \$50/);
});
test('允许取出为负，但不能超过现金', () => {
  const p = open([pos({ code: 'AAA' })], rules({ cash: 100, contrib: -300 })); p.click('btnLfDone'); assert.equal((p.lf().history || []).length, 0);
});
test('机会页：只推荐核实通过的，最多 3 只，其余分开列', async () => {
  const good = { date: today, ok: true, note: '好', url: 'https://e.test/a' }, bad = { date: today, ok: false, note: '指引<b>下调</b>', url: 'javascript:alert(1)' };
  const list = [stk('NOO', bad), stk('GA', good), stk('GB', good), stk('GC', good), stk('GD', good), stk('NEW', null), stk('OLD', { ...good, date: day(-120) })];
  const p = open([], undefined, opp({ stocks: { date: today, list } })); await tick(); p.tab('scan');
  assert.equal(p.d.querySelectorAll('#oppStocks .opp-row').length, 3); assert.match(p.t('oppStocks'), /待联网核实：NEW、OLD/); assert.match(p.t('oppStocks'), /核实没过（1）/);
  assert.equal(p.d.querySelectorAll('#oppStocks a').length, 3); assert.match(p.t('oppStocks'), /指引<b>下调<\/b>/);
  assert.match(p.d.querySelector('.opp-mini').textContent, /市场总览没读到/); assert.match(p.t('oppSectors'), /甲 SEA12 个月 \+40\.0%/);
  assert.deepEqual(p.errors, []); assert.doesNotMatch(p.d.body.textContent, /海贼/);
});
test('机会页：读不到、过期、没有候选都说清楚', async () => {
  const a = open([]); await tick(); assert.match(a.t('oppStocks'), /没读到数据/);
  const o = opp(); o.sectors.date = day(-10); o.sectors.top = []; const b = open([], undefined, o); await tick();
  assert.match(b.t('oppSectors'), /板块数据停在.*空着就是结论/); assert.match(b.t('oppStocks'), /没有通过核实的个股/);
});
test('批量筛选去掉旧模式后仍能算盈亏比', () => {
  const p = open([]); p.tab('scan'); p.set('scan_input', '300570 100 90 150\n688629 100 90 110'); p.click('btnScan');
  assert.match(p.t('scanResultCount'), /符合条件 1 \/ 共2只/); assert.match(p.t('scanResultList'), /300570.*5\.00 : 1/); assert.deepEqual(p.errors, []);
});
test('机会页：出新财报的写明原因；战绩按入选以来和标普比', async () => {
  const e = (kind, code, ret, sp, o) => Object.assign({ kind, code, name: code + ' 公司', date: day(-30), asof: today, ret, sp, done: false }, o);
  const p = open([], undefined, opp({ stocks: { date: today, list: [Object.assign(stk('NEW', null), { reviewWhy: '2027-02-10 出了新财报' })] },
    log: [e('stock', 'GA', 12, 5), e('stock', 'GB', -4, 5, { done: true }), e('sector', 'SEA', 0, 0, { date: today }), e('rejected', 'NOO', -20, 5), e('stock', 'BAD', null, undefined, { asof: '' })] })); await tick();
  assert.match(p.t('oppStocks'), /NEW（2027-02-10 出了新财报）/);
  assert.match(p.t('oppLog'), /个股：跑赢 1 \/ 2，平均比标普少 1\.0 个百分点/); assert.match(p.t('oppLog'), /GB.*-4\.0%，标普 \+5\.0% · 已结束/);
  assert.match(p.t('oppLog'), /板块：1 个，刚开始记/); assert.match(p.t('oppLog'), /核实没过的（对照）：跑赢 0 \/ 1/); assert.doesNotMatch(p.t('oppLog'), /BAD/); assert.deepEqual(p.errors, []);
});
const stored = p => JSON.parse(p.w.localStorage.getItem('pwrt_positions'));
const prices = (px, o) => Object.assign({ date: today, generated_at: new Date().toISOString(), px }, o);
test('建议股数不受每日热度影响，买入提醒里也不再拿热度分当建议仓位', () => {
  const calc = (lf, market, heat) => { const p = open([], lf, null, null, null, { marketScoreA: heat, marketScoreUS: heat, capitalA: 400000, capitalNonA: 50000, nonACurrency: 'USD', fxUSDCNY: 7.2, riskPct: 1 }); p.tab('calc');
    if (market === 'US') p.d.querySelector('#screen-calc [data-market="nonA"], #screen-calc [data-market="US"]').click();
    p.set('in_code', 'AAA'); p.set('in_entry', '100'); p.set('in_stop', '90'); p.set('in_target', '150'); p.d.getElementById('in_entry').dispatchEvent(new p.w.Event('input', { bubbles: true })); assert.deepEqual(p.errors, []); return p; };
  for (const m of ['A', 'US']) for (const lf of [null, rules()]) {
    const cold = calc(lf, m, 5), hot = calc(lf, m, 95); assert.equal(cold.t('r_shares'), hot.t('r_shares')); assert.match(cold.t('r_shares'), m === 'A' ? /^400 股/ : /^50 份/);
    assert.match(cold.t('r_shares_sub'), /不受市场热度影响/); assert.doesNotMatch(cold.t('screen-calc'), /评分建议仓位|热度系数/);
  }
});
test('现价自动预填：不覆盖更晚的手动价，不用过期价，点完成时一并保存', async () => {
  const old = '2020-01-01T00:00:00.000Z', later = new Date(Date.now() + 6e4).toISOString();
  const p = open([pos({ code: 'brk.b', currentPrice: 90, priceUpdatedAt: old }), pos({ code: 'BBB', currentPrice: 77, priceUpdatedAt: later }), pos({ code: 'ZZZ' })], rules(), null, prices({ 'BRK-B': 123.45, BBB: 88 }));
  await tick(); p.tab('lowfreq'); const v = c => p.d.querySelector(`[data-lfprice="${c}"]`).value;
  assert.equal(v('BRK.B'), '123.45'); assert.equal(v('BBB'), '77'); assert.equal(v('ZZZ'), '100'); assert.match(p.t('lfPriceNote'), /填好 1 \/ 3 只/);
  assert.equal(stored(p)[0].currentPrice, 90, '没保存前不改数据');
  p.click('btnLfDone'); assert.equal(stored(p)[0].currentPrice, 123.45); assert.equal(p.lf().history[0].total, 1234.5 + 770 + 1000); assert.equal(p.t('lfPriceNote'), '');
  const s = open([pos({ code: 'AAA' })], rules(), null, prices({ AAA: 5 }, { date: day(-9) })); await tick(); s.tab('lowfreq'); assert.equal(s.d.querySelector('[data-lfprice="AAA"]').value, '100');
  const l = open([pos({ code: 'AAA' }), pos({ code: 'BBB' })], rules(), null, prices({ AAA: 5, BBB: 6 }, { late: { BBB: day(-3) } })); await tick(); l.tab('lowfreq'); const lt = l.t('screen-lowfreq');
  assert.ok(lt.includes('已填 '+today.slice(5)+' 收盘价') && lt.includes('已填 '+day(-3).slice(5)+' 收盘价'));   // 当天价缺了的，标明是哪天的
});
const read = (p, text) => { p.tab('portfolio'); p.set('hi_text', text); p.click('btnHiRead'); return p.t('hi_preview'); };
test('粘贴更新：加仓反推买入价，减仓先买先卖并计入盈亏，没列出的默认不动，可撤销', () => {
  const a = [pos({ id: '1', code: 'AAA', shares: 10, entry: 100, openDate: '2026-01-05', sector: '科技' }), pos({ id: '2', code: 'BBB', shares: 5, entry: 50, openDate: '2026-01-01' }), pos({ id: '3', code: 'BBB', shares: 5, entry: 60, openDate: '2026-02-01' }), pos({ id: '4', code: 'CCC' }), pos({ id: '5', code: '600000', market: 'A', currency: 'CNY' })];
  const p = open(a, rules({ cash: 9 })); const before = stored(p);
  const t = read(p, 'AAA 15 110 140\nBBB 3 55 80\nDDD 2 30.5\n现金 1,200.5\n看不懂的一行');
  assert.match(t, /没看懂 1 行/); assert.match(t, /10 → 15 股 · 加仓 5/); assert.match(t, /10 → 3 股 · 减仓 7/); assert.match(t, /0 → 2 股 · 新买 2/); assert.match(t, /没有的 1 只/); assert.match(t, /\$1,200\.50/); assert.doesNotMatch(t, /600000/);
  assert.deepEqual(stored(p), before, '确认前不写入');
  p.click('btnHiApply'); const s = stored(p), by = c => s.filter(x => x.code === c);
  assert.deepEqual(by('AAA').map(x => [x.shares, x.entry, x.currentPrice, x.sector]), [[10, 100, 140, '科技'], [5, 130, 140, '科技']]);
  assert.deepEqual(by('BBB').map(x => [x.id.length < 3 ? x.id : 'new', x.status, x.shares, x.realizedPnl]), [['2', 'closed', 5, 150], ['3', 'open', 3, undefined], ['new', 'closed', 2, 40]]);
  assert.equal(by('DDD')[0].entry, 30.5); assert.equal(by('CCC')[0].status, 'open'); assert.equal(p.lf().cash, 1200.5);
  assert.equal(JSON.parse(p.w.localStorage.getItem('pwrt_settings')).capitalNonA, 190); p.tab('lowfreq'); assert.match(p.t('lf_monthTrades'), /^3 /); assert.deepEqual(p.errors, []);
  p.click('btnHiUndo'); assert.deepEqual(stored(p), before); assert.equal(p.lf().cash, 9); assert.equal(p.d.getElementById('btnHiUndo').style.display, 'none');
});
test('更新后又改过数据就不能撤销；成交价没填不写入', () => {
  const p = open([pos({ code: 'AAA' })], rules()); read(p, 'AAA 4 100'); p.click('btnHiApply'); assert.equal(stored(p)[0].shares, 10); assert.match(p.t('copyToast'), /AAA 还没填成交价/);
  p.d.querySelector('[data-hideal]').value = '120'; p.click('btnHiApply'); assert.equal(stored(p)[0].shares, 4); assert.match(p.t('hi_preview'), /美元现金现在是 \$720/);
  p.tab('lowfreq'); p.click('btnLfPrices'); const now = stored(p); p.click('btnHiUndo'); assert.deepEqual(stored(p), now);
});
test('认得券商表格：国内、盈透、嘉信、AI 给的表格', () => {
  const cases = {
    '证券代码\t证券名称\t股票余额\t可用余额\t成本价\t市价\n="600000"\t浦发银行\t1000\t1000\t9.800\t10.10\n="000001"\t平安银行\t200\t0\t11.2\t11.5': [['600000', 1000], ['000001', 200]],
    'Statement,Header,Field Name\nOpen Positions,Header,DataDiscriminator,Asset Category,Currency,Symbol,Quantity,Mult,Cost Price,Cost Basis,Close Price\nOpen Positions,Data,Summary,Stocks,USD,AAA,10,1,100.5,1005,120\nOpen Positions,Data,Lot,Stocks,USD,AAA,10,1,100.5,1005,120\nOpen Positions,Data,Summary,Stocks,EUR,EEE,5,1,10,50,12\nTrades,Header,Symbol,Quantity': [['AAA', 10], ['EEE', 5]],
    '"Symbol","Description","Qty (Quantity)","Price","Cost Basis"\n"BRK/B","BERKSHIRE, INC","1,200","$585.10","$600,000.00"': [['BRK-B', 1200]],
    '| 代码 | 名称 | 数量 | 成本价 |\n|---|---|---|---|\n| AAA | 某公司 | 10 | 20 |': [['AAA', 10]],
    '贵州茅台 600519 100 1500\nAAA.US 某公司 1,000 20 30\nBBB，5，6': [['600519', 100], ['AAA', 1000], ['BBB', 5]]
  };
  for (const [text, want] of Object.entries(cases)) { const p = open([]); read(p, text);
    p.click('btnHiApply'); assert.deepEqual(stored(p).map(x => [x.code, x.shares]), want, text.slice(0, 30)); assert.deepEqual(p.errors, []); }
  const p = open([]); read(p, '"Symbol","Quantity","Cost Basis"\n"AAA","4","$400"'); p.click('btnHiApply'); assert.equal(stored(p)[0].entry, 100);
  assert.match(read(open([]), 'AAA 10 看不清 30'), /没看懂 1 行/); assert.doesNotMatch(read(open([]), '<img src=x onerror=1> 5'), /更新 </);
  assert.match(read(open([pos({ code: '005930', currency: 'KRW' })]), '005930 5 100'), /韩股/);
});
test('选文件：国标编码的 CSV 能读，Excel 文件给出提示', async () => {
  const p = open([]); p.w.TextDecoder = TextDecoder; const f = p.d.getElementById('hi_file');
  const pick = async (bytes, id, re) => { Object.defineProperty(f, 'files', { value: [new p.w.Blob([new p.w.Uint8Array(bytes)])], configurable: true }); f.dispatchEvent(new p.w.Event('change')); for (let i = 0; i < 100 && !re.test(p.t(id)); i++) await new Promise(r => setTimeout(r, 30)); assert.match(p.t(id), re); };   // 电脑忙时读得慢，等到出结果为止，最多 3 秒
  await pick([0xD6,0xA4,0xC8,0xAF,0xB4,0xFA,0xC2,0xEB,0x2C,0xCA,0xFD,0xC1,0xBF,0x0A, ...Buffer.from('600000,100')], 'hi_preview', /600000.*0 → 100 股/);
  await pick([0x50, 0x4b, 3, 4], 'copyToast', /读不了 Excel/);
});
test('计算器卖出：部分卖出拆出一条，盈亏进总资金', () => {
  const p = open([pos({ id: '1', code: 'AAA', shares: 10, entry: 100 })]); p.tab('calc'); p.d.querySelector('#calcModeSeg [data-mode="sell"]').click(); p.d.querySelector('#sellMarketSeg [data-market="nonA"]').click(); p.set('sell_select', '1'); p.set('sell_price', '110'); p.set('sell_shares', '4'); p.click('btnConfirmSell');
  assert.deepEqual(stored(p).map(x => [x.status, x.shares, x.realizedPnl, x.planTag]), [['open', 6, undefined, undefined], ['closed', 4, 40, '计划内']]); assert.equal(JSON.parse(p.w.localStorage.getItem('pwrt_settings')).capitalNonA, 40);
});
test('记买卖时美元现金自动加减；填现金之前的成交不重复扣；删掉记录会还原', () => {
  const buy = (p, code, date, status) => { p.tab('calc'); p.d.querySelector('#calcModeSeg [data-mode="buy"]').click(); p.d.querySelector('#screen-calc [data-market="nonA"]').click();
    for (const [k, v] of Object.entries({ in_code: code, in_entry: '100', in_stop: '90', in_target: '150', in_shares: '3', in_openDate: date, in_status: status || 'open' })) p.set(k, v); p.click('btnAddPosition'); };
  const p = open([pos({ id: '1', code: 'AAA', shares: 10 })], rules({ cash: 1000, cashAt: day(-5) }));
  buy(p, 'NEW', today); assert.equal(p.lf().cash, 700); assert.match(p.t('copyToast'), /美元现金剩 \$700/);
  buy(p, 'OLD', day(-6)); assert.equal(p.lf().cash, 700, '早于填现金的日期'); buy(p, 'WAT', today, 'watch'); assert.equal(p.lf().cash, 700, '候选不动现金');
  p.d.querySelector('#calcModeSeg [data-mode="sell"]').click(); p.d.querySelector('#sellMarketSeg [data-market="nonA"]').click(); p.set('sell_select', '1'); p.set('sell_price', '110'); p.set('sell_shares', '4'); p.set('sell_closeDate', today); p.click('btnConfirmSell'); assert.equal(p.lf().cash, 1140);
  p.tab('portfolio'); p.d.querySelector('#portfolioBucketSeg [data-bucket="nonA"]').click(); const id = stored(p).find(x => x.code === 'NEW').id; p.d.querySelector(`[data-del="${id}"]`).click(); assert.equal(p.lf().cash, 1440);
  p.tab('lowfreq'); assert.equal(p.d.getElementById('lf_cash').value, '1440'); p.set('lf_cash', '900'); p.click('btnLfPrices'); assert.equal(p.lf().cashAt, today); assert.deepEqual(p.errors, []);
  const n = open([], null); buy(n, 'AAA', today); assert.equal(n.w.localStorage.getItem('pwrt_lowfreq'), null, '没用月检就不碰现金');
  const m = open([], rules({ cash: 50 })); buy(m, 'AAA', today); assert.equal(m.lf().cash, -250); m.tab('lowfreq'); assert.match(m.t('lfStatus'), /现金算出来是负的/); m.click('btnLfDone'); assert.equal((m.lf().history || []).length, 0);
});
test('一次更新时现金跟着买卖变，可以关掉；人民币买卖不动美元现金', () => {
  const start = () => open([pos({ id: '1', code: 'AAA', shares: 10 })], rules({ cash: 1000 }));
  const p = start(); read(p, 'AAA 4 100 120\nBBB 2 50\n600000 100 9'); assert.equal(p.d.getElementById('hi_moveCash').checked, true); p.click('btnHiApply'); assert.equal(p.lf().cash, 1000 + 720 - 100); p.click('btnHiUndo'); assert.equal(p.lf().cash, 1000);
  const q = start(); read(q, 'BBB 2 50'); q.d.getElementById('hi_moveCash').checked = false; q.click('btnHiApply'); assert.equal(q.lf().cash, 1000); assert.match(q.t('hi_preview'), /现金没有变/);
  const f = open([], rules({ cash: 1000 })); read(f, 'BBB 2 50'); assert.equal(f.d.getElementById('hi_moveCash').checked, false, '第一次录入全部持仓时默认不扣');
});
test('到了止损价：月检和首页都标出，自动价优先，点看过了一个周期内不再提醒', async () => {
  const old = '2020-01-01T00:00:00.000Z', p = open([pos({ id: 'a', code: 'AAA', currentPrice: 100, priceUpdatedAt: old }), pos({ id: 'b', code: '600000', market: 'A', currency: 'CNY', currentPrice: 80, priceUpdatedAt: old }), pos({ code: 'CCC', currentPrice: 95 }), pos({ code: 'DDD', stop: undefined, currentPrice: 5 }), pos({ code: 'EEE', stop: 90, status: 'watch', currentPrice: 1 })], rules({ lastReview: today }), null, prices({ AAA: 88 }));
  await tick(); p.tab('lowfreq'); const rows = p.t('lfStopRows'); assert.match(rows, /AAA现 \$88\.00 · 止损 \$90\.00/); assert.match(rows, /600000现 ¥80\.00.*天前的价格/); assert.doesNotMatch(rows, /CCC|DDD|EEE/);
  assert.match(p.t('lfStopNote'), /1 条没到，2 条已到，1 条没设止损/); assert.match(p.t('lfHomeText'), /其他不用操作.*2 条持仓到了你自己设的止损价/); assert.match(p.t('lfStatus'), /除了下面/);
  p.d.querySelector('[data-stopack="a"]').click(); p.d.querySelector('[data-stopack="b"]').click(); assert.equal(p.d.getElementById('lfStopCard').style.display, 'none'); assert.match(p.t('lfHomeText'), /今天不用操作/); assert.equal(stored(p)[0].stopAck, today);
  const q = open([pos({ code: 'AAA', currentPrice: 80, stopAck: day(-30) })], rules()); q.tab('lowfreq'); assert.match(q.t('lfStopRows'), /AAA/, '过了一个周期再提醒'); assert.deepEqual(q.errors, []);
});
test('卖出后回看：同一天同一只合并，和同期 SPY 比，算不了的写明原因', async () => {
  const c = (code, d, price, o) => pos(Object.assign({ code, status: 'closed', closeDate: day(d), openDate: day(d - 3), closePrice: price }, o));
  const list = [c('AAA', -40, 100, { shares: 1 }), c('AAA', -40, 110, { shares: 3 }), c('BBB', -40, 50, { openDate: day(-300) }), c('NOPE', -20, 10), c('SPLT', -20, 210), c('AAA', 0, 100), c('OLD', -400, 10), c('600000', -20, 10, { market: 'A', currency: 'CNY' })];
  const p = open(list, rules(), null, prices({ AAA: 129, BBB: 45, SPLT: 100, OLD: 20 }, { spy: { [day(-42)]: 500, [day(-21)]: 500, [today]: 550 }, splits: { SPLT: [[day(-10), 2, 1]], BBB: [[day(-60), 2, 1]] } })); await tick(); p.tab('lowfreq'); const t = p.t('lfSold');
  assert.match(t, /SPLT.*卖出后 -4\.8%/, '卖出后 1 拆 2，按换算后的价格比'); assert.match(t, /卖出后平均涨跌\+1\.7%/); assert.match(t, /同期标普 500\+10\.0%/); assert.match(t, /3 笔里，1 笔卖出后跑赢标普（拿着更好），2 笔没跑赢/); assert.match(t, /不满 90 天就卖的 2 笔：之后平均 \+7\.6%/);
  assert.match(t, /1 笔没有自动价格，1 笔刚卖/); assert.doesNotMatch(t, /OLD|600000/); assert.deepEqual(p.errors, []);
  const n = open([], rules()); n.tab('lowfreq'); assert.match(n.t('lfSold'), /没有美元或欧元卖出记录/); const o = open(list, rules()); o.tab('lowfreq'); assert.match(o.t('lfSold'), /收盘价还没读到/);
});
test('买入后拆过股：先提示，处理前不填价不判止损，调整后股数和成本换算', async () => {
  const mk = o => pos(Object.assign({ code: 'AAA', shares: 10, entry: 100, stop: 90, target: 150, currentPrice: 110, priceUpdatedAt: '2020-01-01T00:00:00.000Z', openDate: day(-30) }, o));
  const px = prices({ AAA: 55, SPN: 80 }, { splits: { AAA: [[day(-40), 3, 1], [day(-10), 2, 1]], SPN: [[day(-10), 1.241, 0]] } });
  const p = open([mk({ id: 'a' }), mk({ id: 'b' }), mk({ id: 'c', openDate: day(-5) }), mk({ id: 'd', code: 'SPN' })], rules(), null, px); await tick(); p.tab('lowfreq');
  assert.match(p.t('lfSplitRows'), /1 股拆成 2 股：10 股 × \$100\.00 → 20 股 × \$50\.00/); assert.equal(p.d.querySelectorAll('[data-split][data-do]').length, 2, '拆股之后买的、分拆子公司的不用调');
  assert.doesNotMatch(p.t('lfStopRows'), /10 股.*10 股.*10 股/); p.tab('portfolio'); assert.match(read(p, 'AAA 50 50'), /先到“月检”里调整/);
  p.tab('lowfreq'); p.d.querySelector('[data-split="a"][data-do]').click(); p.d.querySelector('[data-split="b"]:not([data-do])').click();
  const s = stored(p); assert.deepEqual([s[0].shares, s[0].entry, s[0].stop, s[0].target, s[0].currentPrice], [20, 50, 45, 75, 55]); assert.deepEqual([s[1].shares, s[1].entry], [10, 100]);
  assert.equal(p.d.getElementById('lfSplitCard').style.display, 'none'); assert.equal(p.d.querySelector('[data-lfprice="AAA"]').value, '55'); assert.deepEqual(p.errors, []);
});
test('A 股：有持仓才下载价目表，自动填价、判断止损，送转先提示再调整', async () => {
  const none = open([pos({ code: 'AAA' })], rules(), null, prices({ AAA: 100 })); await tick(); none.tab('portfolio');
  assert.equal(none.calls.filter(c => String(c[0]).includes('prices-a')).length, 0, '没有 A 股持仓不下载');
  const a = o => pos(Object.assign({ market: 'A', currency: 'CNY', shares: 100, openDate: day(-30) }, o));
  const pxA = prices({ '600000': 8.5, '510300': 4.8, '300001': 10 }, { splits: { '300001': [[day(-40), 2, 1], [day(-10), 1.4, 1]] } });
  const p = open([a({ id: 'a', code: '600000', entry: 10, stop: 9, target: 12 }), a({ id: 'b', code: '510300', entry: 4, stop: 3.5, target: 6 }), a({ id: 'c', code: '300001', entry: 14, stop: 12.6, target: 21 }), a({ id: 'd', code: '999999', entry: 5, stop: 4, target: 7 })], rules(), null, null, pxA);
  await tick(); p.tab('lowfreq'); assert.equal(p.calls.filter(c => String(c[0]).includes('prices-a')).length, 1, '只下载一次');
  assert.match(p.t('lfStopRows'), /600000.*¥8\.50.*止损 ¥9\.00/); assert.doesNotMatch(p.t('lfStopRows'), /510300|300001/, '待调整的不判断止损');
  assert.match(p.t('lfSplitRows'), /1 股拆成 1\.4 股：100 股 × ¥14\.00 → 140 股 × ¥10\.00/);
  p.d.querySelector('[data-split="c"][data-do]').click(); const s = stored(p).find(x => x.id === 'c'); assert.deepEqual([s.shares, s.entry, s.stop, s.target], [140, 10, 9, 15]);
  p.tab('portfolio'); const v = id => p.d.querySelector(`[data-priceinput="${id}"]`).value; assert.deepEqual([v('a'), v('b'), v('c'), v('d')], ['8.5', '4.8', '10', '5']); assert.match(p.t('priceUpdateList'), /已填 \d\d-\d\d 收盘价，未保存/);
  assert.deepEqual(p.errors, []);
});
test('备份：没备份过会提醒，复制、分享成功都记日期，取消不记，内容不含 GitHub 令牌', async () => {
  const p = open([pos({ code: 'AAA' })], rules()); p.w.localStorage.setItem('pwrt_ghsync_cfg', JSON.stringify({ token: 'SECRET-TOKEN' })); p.tab('lowfreq'); assert.match(p.t('lfBackup'), /还没备份过/);
  let copied = '', shared = null, cancel = true; const nav = (k, value) => Object.defineProperty(p.w.navigator, k, { value, configurable: true });
  nav('canShare', () => true); nav('share', o => { shared = o; return cancel ? Promise.reject(Object.assign(new Error('x'), { name: 'AbortError' })) : Promise.resolve(); });
  p.click('btnLfBackup'); await tick(); assert.match(p.t('lfBackup'), /还没备份过/, '取消分享不算备份'); assert.match(shared.files[0].name, /\.txt$/);
  cancel = false; p.click('btnLfBackup'); await tick(); assert.match(p.t('lfBackup'), /上次备份.*今天/); assert.equal(p.lf().lastBackup, today);
  const q = open([pos({ code: 'AAA' })], rules({ lastBackup: day(-31) })); q.w.localStorage.setItem('pwrt_ghsync_cfg', JSON.stringify({ token: 'SECRET-TOKEN' })); q.tab('lowfreq'); assert.match(q.t('lfBackup'), /已经 31 天没备份/);
  Object.defineProperty(q.w.navigator, 'clipboard', { value: { writeText: s => { copied = s; return Promise.resolve(); } } }); q.click('btnLfBackupCopy'); await tick();
  assert.equal(q.lf().lastBackup, today); const o = JSON.parse(copied); assert.equal(o.positions[0].code, 'AAA'); assert.equal(o.lowfreq.saved, true); assert.doesNotMatch(copied, /SECRET-TOKEN/);
});
test('粘贴并识别：框里空着就读剪贴板，空的、是提示词、不让读都有说法', async () => {
  const p = open([], rules()); p.tab('portfolio'); let clip = ''; Object.defineProperty(p.w.navigator, 'clipboard', { value: { writeText: s => { clip = s; return Promise.resolve(); }, readText: () => clip === null ? Promise.reject(new Error('x')) : Promise.resolve(clip) } });
  const toast = () => p.d.body.textContent;
  p.click('btnHiRead'); await tick(); assert.match(toast(), /剪贴板是空的/);
  p.click('btnHiPrompt'); await tick(); p.click('btnHiRead'); await tick(); assert.match(toast(), /剪贴板里还是提示词/); assert.equal(p.d.getElementById('hi_text').value, '');
  clip = null; p.click('btnHiRead'); await tick(); assert.match(toast(), /不让读剪贴板/);
  clip = 'AAA 10 100 110'; p.click('btnHiRead'); await tick(); assert.match(p.t('hi_preview'), /AAA/); assert.deepEqual(stored(p) || [], [], '确认前不写入'); assert.deepEqual(p.errors, []);
});
test('每日热度不再给买卖和仓位建议：冷热都一样，页面上也没有建议仓位', () => {
  const list = [pos({ code: 'AAA', sector: '科技' }), pos({ code: '600000', market: 'A', currency: 'CNY', sector: '银行' })];
  const advice = /建议(总)?仓位|仓位系数|仓位偏离|仓位(过高|偏低|高于|低于)|暂停开仓|可以加仓|可考虑(适当|逐步)?加仓|适度减仓|控制仓位|不追高|暂停新增风险|可分批建仓|保持(低仓位)?观望|极度低迷，/;
  for (const lf of [null, rules()]) for (const heat of [5, 50, 95]) {
    const p = open(list, lf, null, null, null, { marketScoreUS: heat, marketScoreA: heat, capitalA: 400000, capitalNonA: 50000, nonACurrency: 'USD', fxUSDCNY: 7.2, riskPct: 1, marketNote: '今日主线：银行。当前新开仓仓位系数×0.50，请结合实时行情自行核实。' });
    for (const id of ['cockpit', 'portfolio', 'market', 'scan']) { p.tab(id); const s = p.d.getElementById('screen-' + id).cloneNode(true); s.querySelectorAll('script,style').forEach(x => x.remove()); assert.doesNotMatch(s.textContent, advice, id + heat); }
    p.d.querySelectorAll('#portfolioBucketSeg button').forEach(b => b.click()); p.click('btnSnowScan');
    assert.match(p.t('mc-heroActionTitle'), /热度只供参考|板块过于集中/); assert.match(p.t('marketNoteText'), /今日主线：银行。$/); assert.deepEqual(p.errors, []);
  }
  const busy = open([pos({ code: 'AAA', sector: '科技', shares: 450 })], null, null, null, null, { capitalNonA: 50000, nonACurrency: 'USD', fxUSDCNY: 7.2 }); busy.tab('cockpit'); assert.match(busy.t('mc-heroActionTitle'), /板块过于集中/);
});

// ---------- 手续费、成交明细导入、年度盈亏 ----------
const nums = (o, ...k) => k.map(x => Math.round(o[x] * 1e4) / 1e4);
const feed = async (p, text) => { p.tab('portfolio'); p.set('hi_text', text); p.click('btnHiRead'); await tick(); return p.t('hi_preview'); };
const d = n => day(n), slash = n => { const x = day(n); return `${x.slice(5, 7)}/${x.slice(8)}/${x.slice(0, 4)}`; };
test('手续费：买卖都计入现金和盈亏，部分卖出按股数分摊，删除能还原', () => {
  const p = open([], rules({ cash: 5000, cashAt: day(-5) })); p.tab('calc'); p.d.querySelector('#marketSeg [data-market="nonA"]').click();
  p.set('in_code', 'AAA'); p.set('in_entry', '100'); p.set('in_stop', '90'); p.set('in_target', '130'); p.set('in_shares', '10'); p.set('in_fee', '4'); p.click('btnAddPosition');
  assert.equal(stored(p)[0].buyFee, 4); assert.equal(p.lf().cash, 5000 - 1004);
  const id = stored(p)[0].id; p.d.querySelector('#calcModeSeg [data-mode="sell"]').click(); p.d.querySelector('#sellMarketSeg [data-market="nonA"]').click(); p.set('sell_select', id);
  p.set('sell_price', '110'); p.set('sell_shares', '5'); p.set('sell_fee', '1'); p.click('btnConfirmSell');
  const s = stored(p), c = s.find(x => x.status === 'closed'), o = s.find(x => x.status === 'open');
  assert.deepEqual(nums(c, 'shares', 'buyFee', 'sellFee', 'realizedPnl'), [5, 2, 1, 47]); assert.deepEqual(nums(o, 'shares', 'buyFee'), [5, 2]); assert.equal(p.lf().cash, 3996 + 549);
  p.tab('portfolio'); [...p.d.querySelectorAll('#portfolioBucketSeg button')].find(b => b.dataset.bucket === 'nonA').click(); p.d.querySelector('.sub-tab[data-list="closed"]').click();
  p.d.querySelector(`[data-del="${c.id}"]`).click(); assert.equal(p.lf().cash, 3996 + 549 - 549 + 502); assert.deepEqual(p.errors, []);
});
test('盈透活动报表：先导成交再核对持仓，手续费、先买先卖、原来的止损和理由都带上', async () => {
  const csv = ['Statement,Data,Title,Activity Statement', 'Trades,Header,DataDiscriminator,Asset Category,Currency,Symbol,Date/Time,Quantity,T. Price,C. Price,Proceeds,Comm/Fee,Basis,Realized P/L,MTM P/L,Code',
    `Trades,Data,Order,Stocks,USD,AAA,"${d(-100)}, 09:30:00",10,100,101,-1000,-1,1001,0,0,O`, `Trades,Data,Order,Stocks,USD,AAA,"${d(-60)}, 10:00:00",10,120,120,-1200,-1,1201,0,0,O`,
    `Trades,Data,Order,Stocks,USD,AAA,"${d(-30)}, 10:00:00",-15,130,130,1950,-1.5,0,0,0,C`, 'Trades,SubTotal,,Stocks,USD,AAA,,5,,,,-3.5,,,,', `Trades,Data,Order,Equity and Index Options,USD,AAA 16JAN26 150 C,"${d(-30)}, 10:00:00",1,2,2,-200,-1,0,0,0,O`,
    'Trades,Header,DataDiscriminator,Asset Category,Currency,Symbol,Date/Time,Quantity,T. Price,,Proceeds,Comm in USD,,,MTM in USD,Code', `Trades,Data,Order,Forex,EUR,EUR.USD,"${d(-30)}, 10:00:00",100,1.1,,-110,-2,,,0,`,
    'Open Positions,Header,DataDiscriminator,Asset Category,Currency,Symbol,Quantity,Mult,Cost Price,Cost Basis,Close Price,Value,Unrealized P/L,Code', 'Open Positions,Data,Summary,Stocks,USD,AAA,5,1,120.1,600.5,140,700,99.5,'].join('\n');
  const p = open([pos({ id: 'o1', code: 'AAA', shares: 20, entry: 111, stop: 95, target: 200, openDate: d(-59), sector: '科技', buyPlanTag: '计划内' })], rules({ cash: 500 }));
  const t = await feed(p, csv); assert.match(t, /共 3 笔成交、1 只/); assert.match(t, /跳过 2 行/); assert.match(t, /现在记着 20 股 → 导入后 5 股/); assert.match(t, /已实现 \+\$347\.00/);
  p.click('btnHiApply'); const s = stored(p); assert.equal(s.length, 3); const c = s.filter(x => x.status === 'closed'), o = s.find(x => x.status === 'open');
  assert.deepEqual(c.map(x => nums(x, 'shares', 'entry', 'closePrice', 'buyFee', 'sellFee', 'realizedPnl')), [[10, 100, 130, 1, 1, 298], [5, 120, 130, 0.5, 0.5, 49]]); assert.deepEqual(c.map(x => x.openDate), [d(-100), d(-60)]);
  assert.deepEqual([o.shares, o.entry, o.stop, o.target, o.sector, o.buyPlanTag, o.openDate, o.buyFee], [5, 120, 95, 200, '科技', '计划内', d(-60), 0.5]);
  assert.match(p.t('hi_preview'), /和券商持仓的股数一致/); assert.equal(p.lf().cash, 500, '现金不动'); assert.equal(new Set(s.map(x => x.id)).size, 3);
  p.click('btnHiUndo'); assert.deepEqual(stored(p).map(x => x.id), ['o1']); assert.deepEqual(p.errors, []);
});
test('A 股交割单：同日多笔并成一笔，费用按发生金额算，分红和逆回购跳过，期间送转换算', async () => {
  const c8 = n => d(n).replace(/-/g, ''), pxA = prices({ '600000': 8 }, { splits: { '600000': [[d(-40), 1.4, 1]] } });
  const txt = ['成交日期\t成交时间\t证券代码\t证券名称\t操作\t成交数量\t成交均价\t成交金额\t发生金额\t手续费\t印花税', `${c8(-80)}\t09:31:00\t600000\t浦发\t证券买入\t100\t14.00\t1400.00\t-1405.00\t5.00\t0`, `${c8(-80)}\t10:31:00\t600000\t浦发\t证券买入\t100\t14.20\t1420.00\t-1425.00\t5.00\t0`,
    `${c8(-40)}\t00:00:00\t600000\t浦发\t红股入账\t80\t0\t0\t0\t0\t0`, `${c8(-39)}\t00:00:00\t600000\t浦发\t股息入账\t0\t0\t0\t33.5\t0\t0`, `${c8(-20)}\t14:00:00\t600000\t浦发\t证券卖出\t140\t11.00\t1540.00\t1533.46\t5.00\t1.54`, `${c8(-10)}\t14:00:00\t204001\tGC001\t融券回购卖出\t10\t1.5\t1000\t-1000\t0\t0`].join('\n');
  const p = open([], rules(), null, null, pxA); const t = await feed(p, txt); assert.match(t, /共 3 笔成交、1 只/); assert.match(t, /跳过 3 行/); assert.match(t, /导入后 140 股/);
  p.click('btnHiApply'); const s = stored(p), c = s.find(x => x.status === 'closed'), o = s.find(x => x.status === 'open');
  assert.deepEqual(nums(c, 'shares', 'entry', 'closePrice', 'buyFee', 'sellFee'), [140, 10.0714, 11, 5, 6.54]); assert.deepEqual(nums(o, 'shares', 'entry', 'buyFee'), [140, 10.0714, 5]); assert.equal(o.market, 'A'); assert.equal(o.splitAt, d(-40));
  p.tab('lowfreq'); assert.equal(p.d.getElementById('lfSplitCard').style.display, 'none', '导入时已换算，不再提示'); assert.deepEqual(p.errors, []);
});
test('嘉信、富达、西班牙写法和截图整理的文字都能认', async () => {
  const run = async txt => { const p = open([], rules()); const t = await feed(p, txt); if (!p.d.getElementById('btnHiApply')) return t; p.click('btnHiApply'); assert.deepEqual(p.errors, []); return stored(p).map(x => [x.code, x.status, ...nums(x, 'shares', 'entry'), x.openDate]); };
  assert.deepEqual(await run(['"Date","Action","Symbol","Description","Quantity","Price","Fees & Comm","Amount"', `"${slash(-20)} as of ${slash(-21)}","Buy","AAA","AAA INC","10","$1,100.50","","-$11,005.00"`, `"${slash(-19)}","Qualified Dividend","AAA","AAA INC","","","","$5.00"`, `"${slash(-18)}","Reinvest Shares","AAA","AAA INC","0.0045","$1,100.00","","-$5.00"`].join('\n')), [['AAA', 'open', 10, 1100.5, d(-20)], ['AAA', 'open', 0.0045, 1100, d(-18)]]);
  assert.deepEqual(await run(['', 'Run Date,Action,Symbol,Description,Type,Quantity,Price ($),Commission ($),Fees ($),Accrued Interest ($),Amount ($),Settlement Date', ` ${slash(-9)},"YOU BOUGHT CALLAWAY INC (MODG) (Cash)", MODG," CALLAWAY",Cash,5,20.5,1,0.02,,-103.52,${slash(-7)}`, '"The data and information in this spreadsheet is provided to you solely for your use"'].join('\n')), [['MODG', 'open', 5, 20.5, d(-9)]]);
  assert.deepEqual(await run(['Date;Symbol;Side;Quantity;Price;Fee', `${d(-9).split('-').reverse().join('/')};AAA;Buy;2;"1.180,50";1,25`].join('\n')), [['AAA', 'open', 2, 1180.5, d(-9)]]);
  assert.deepEqual(await run(`${d(-9)} AAA 买入 10 100 1\n${d(-3)} AAA 卖出 10 110 1`), [['AAA', 'closed', 10, 100, d(-9)]]);
  assert.match(await run(`${d(-9)} AAA 买入 10 看不清 1`), /没看懂 1 行/);
});
test('明细开始前就有的股数要补成本；文件之后手动记的，股数对得上就去掉', async () => {
  const p = open([], rules()); const t = await feed(p, `${d(-30)} AAA 卖出 10 130 1`); assert.match(t, /明细开始前就有 10 股/);
  p.click('btnHiApply'); assert.equal((stored(p) || []).length, 0, '没填成本不写入'); p.d.querySelector('[data-trcost="0"]').value = '90'; p.d.querySelector('[data-trdate="0"]').value = d(-300); p.click('btnHiApply');
  assert.deepEqual(stored(p).map(x => [x.status, x.openDate, x.closeDate, ...nums(x, 'entry', 'realizedPnl')]), [['closed', d(-300), d(-30), 90, 399]]);
  const old = [pos({ id: 'k', code: 'AAA', shares: 4, entry: 80, status: 'closed', openDate: d(-400), closeDate: d(-390), closePrice: 85, realizedPnl: 20 }), pos({ id: 'pre', code: 'AAA', shares: 6, entry: 90, openDate: d(-300) }), pos({ id: 'est', code: 'AAA', shares: 5, entry: 101, openDate: d(-1) }), pos({ id: 'z', code: 'ZZZ' })];
  const q = open(old, rules()); const u = await feed(q, `${d(-20)} AAA buy 5 100 1\n${d(-10)} AAA sell 0.5 100 0\n${d(-9)} AAA buy 0.5 100 0`); assert.match(u, /现在 11 股，和明细一致/); assert.match(u, /手动记的 1 条会去掉/); q.click('btnHiApply');
  const s = stored(q); assert.ok(s.some(x => x.id === 'k') && s.some(x => x.id === 'z')); assert.equal(s.filter(x => x.code === 'AAA' && x.status === 'open').reduce((a, x) => a + x.shares, 0), 11); assert.ok(!s.some(x => x.openDate === d(-1))); assert.deepEqual(q.errors, []);
});
test('几份文件日期重叠时同一笔只算一次；网页式 xls 和 xlsx 都能读', async () => {
  const p = open([], rules()); Object.assign(p.w, { TextDecoder, DecompressionStream, Response, Blob: require('buffer').Blob }); const f = p.d.getElementById('hi_file');
  const send = async files => { Object.defineProperty(f, 'files', { value: files, configurable: true }); f.dispatchEvent(new p.w.Event('change')); p.d.getElementById('hi_preview').textContent = ''; for (let i = 0; i < 60 && !/导入后/.test(p.t('hi_preview')); i++) await new Promise(r => setTimeout(r, 50)); return p.t('hi_preview'); };
  const html = rows => new p.w.File([`<html><table><tr><th>成交日期</th><th>代码</th><th>买卖方向</th><th>成交数量</th><th>成交价格</th></tr>${rows.map(r => `<tr>${r.map(c => `<td>${c}</td>`).join('')}</tr>`).join('')}</table></html>`], 'a.xls');
  const a = [d(-20), 'AAA', '买入', 10, 100], b = [d(-10), 'AAA', '卖出', 4, 110]; assert.match(await send([html([a, a, b]), html([b, [d(-5), 'AAA', '买入', 1, 100]])]), /共 4 笔成交、1 只.*导入后 17 股/);
  const zlib = require('zlib'), zip = files => { const parts = [], dir = []; let at = 0; for (const [n, t] of files) { const raw = zlib.deflateRawSync(Buffer.from(t)), h = Buffer.alloc(30), c = Buffer.alloc(46), nb = Buffer.from(n); h.writeUInt32LE(0x04034b50, 0); h.writeUInt16LE(8, 8); h.writeUInt32LE(raw.length, 18); h.writeUInt16LE(nb.length, 26); c.writeUInt32LE(0x02014b50, 0); c.writeUInt16LE(8, 10); c.writeUInt32LE(raw.length, 20); c.writeUInt16LE(nb.length, 28); c.writeUInt32LE(at, 42); parts.push(h, nb, raw); dir.push(c, nb); at += 30 + nb.length + raw.length; } const e = Buffer.alloc(22), dl = dir.reduce((s, x) => s + x.length, 0); e.writeUInt32LE(0x06054b50, 0); e.writeUInt16LE(files.length, 10); e.writeUInt32LE(dl, 12); e.writeUInt32LE(at, 16); return Buffer.concat([...parts, ...dir, e]); };
  const ser = Math.round((Date.parse(d(-15)) - Date.parse('1899-12-30')) / 864e5), S = ['Date', 'Symbol', 'Side', 'Quantity', 'Price', 'BBB', 'Buy'];
  const x = zip([['xl/sharedStrings.xml', `<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">${S.map(s => `<si><t>${s}</t></si>`).join('')}</sst>`], ['xl/worksheets/sheet1.xml', `<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1">${[0, 1, 2, 3, 4].map(i => `<c r="${'ABCDE'[i]}1" t="s"><v>${i}</v></c>`).join('')}</row><row r="2"><c r="A2"><v>${ser}</v></c><c r="B2" t="s"><v>5</v></c><c r="C2" t="s"><v>6</v></c><c r="D2"><v>3</v></c><c r="E2"><v>50.5</v></c></row></sheetData></worksheet>`]]);
  assert.match(await send([new p.w.File([new Uint8Array(x)], 'b.xlsx')]), /BBB.*导入后 3 股/); p.click('btnHiApply'); assert.deepEqual(stored(p).map(y => [y.code, y.openDate, y.entry]), [['BBB', d(-15), 50.5]]); assert.deepEqual(p.errors, []);
});
test('年度盈亏：按买卖当天汇率折欧元，周末用前一天，买回的亏损标出来，表格可导出', async () => {
  const Y = '2026', c = o => pos(Object.assign({ status: 'closed', openDate: '2026-01-05', closeDate: '2026-03-07', closePrice: 110, buyFee: 2, sellFee: 1 }, o));
  const list = [c({ id: 'w', code: 'AAA' }), c({ id: 'l', code: 'BBB', closePrice: 80 }), pos({ code: 'BBB', openDate: '2026-04-20' }), c({ id: 'l2', code: 'CCC', closePrice: 80 }), pos({ code: 'CCC', openDate: '2026-05-20' }), c({ id: 'cn', code: '600000', market: 'A', currency: 'CNY' }), c({ id: 'old', code: 'DDD', openDate: '2020-01-01' })];
  const p = open(list, rules()), fx = { cur: ['USD', 'CNY', 'KRW'], eur: { '2026-01-05': [1.25, 8, 1500], '2026-03-06': [1, 7, 1500] } }, f0 = p.w.fetch; p.w.fetch = (u, ...a) => String(u).includes('fx.json') ? Promise.resolve({ ok: true, json: () => Promise.resolve(fx) }) : f0(u, ...a);
  p.tab('lowfreq'); const card = p.d.getElementById('taxCard'); card.open = true; card.dispatchEvent(new p.w.Event('toggle')); await tick(); const t = p.t('taxBody');
  // AAA：卖 1100-1=1099 美元 /1；买 (1000+2)/1.25=801.6 → +297.40；BBB：799-801.6=-2.60；A 股：1099/7-1002/8
  assert.match(t, /AAA 10 股 \+€297\.40/); assert.match(t, /BBB 10 股 -€2\.60 · 两个月内买过同一只/); assert.match(t, /CCC 10 股 -€2\.60(?! · )/, '超过两个月不标'); assert.match(t, /1 笔亏损（合计 -€2\.60）/); assert.match(t, /A 股 1 笔 \+€31\.75/); assert.match(t, /1 笔算不了/);
  let copied = ''; Object.defineProperty(p.w.navigator, 'clipboard', { value: { writeText: s => { copied = s; return Promise.resolve(); } } }); p.click('btnTaxCopy'); await tick(); const L = copied.split('\r\n'); assert.equal(L.length, 6); assert.match(L[5], /合计 Total.*323\.95/); assert.deepEqual(p.errors, []);
});

// ---------- 市场总览和预案 ----------
const asset = o => Object.assign({ id: 'X', name: '甲', group: '主要', kind: 'index', date: today, price: 100, years: 30, down: 20, score: 10, every: 1, at: [80, 60, 50], atDown: [36, 52, 60], week: 9, month: 8, seen: '2008–09', above: 1, hot: 0, hotEvery: 1, hotAt: [10, 20, 30], ret1y: -5, line: Array(60).fill(90).concat(80) }, o);
const past = { index: { low75: { n: 14, y1: 12, usual1: 9, dip: -19, worst: -65 } }, other: { low75: { n: 11, y1: -2, usual1: 2, dip: -2, worst: -29 } } };
const board = (...list) => ({ schema: 1, date: today, errors: [], backtest: past, list });
test('市场总览：一句话结论、到位价格、过期和历史短都说清楚', async () => {
  const p = open([], rules({ cash: 2000 }), null, { assets: board(asset({ score: 80, every: 6.2, price: 55 }), asset({ id: 'G', name: '黄金', kind: 'other', score: 78, every: 6 }), asset({ id: 'B', name: '比特币', kind: 'crypto', years: 12 }), asset({ id: 'O', name: '旧', score: 99, date: day(-20) }), asset({ id: 'U', name: '房地产<b>', group: 'A 股行业', kind: 'cn', score: 70, hot: 0 }), asset({ id: 'H', name: '能源', group: '美股行业', kind: 'us', score: 52, hot: 80, every: 3 })) }); await tick();
  const mini = p.d.querySelector('#screen-lowfreq .opp-mini').textContent; assert.match(mini, /到了五年一遇：甲 80。接近的有 1 项：美股能源 52。照你的预案分批.*涨得少见地急：美股能源/); assert.doesNotMatch(mini, /旧|黄金|房地产/);
  p.tab('scan'); const m = p.t('asMain'); assert.match(m, /甲约 6 年一遇80/); assert.match(m, /五年一遇60已到十年一遇50\.00还差 9%|五年一遇60\.00已到十年一遇50\.00还差 9%/); assert.match(m, /黄金.*没有“跌多了就会涨”的规律，所以只显示，不提醒/); assert.match(m, /三年一遇80/); assert.equal(m.match(/接近（三年一遇）/g).length, 1, '主要里只有比特币从 50 分起'); assert.match(p.t('asUs'), /接近（三年一遇）80/); assert.match(m, /历史短，参考性低/); assert.match(m, /旧停在/);
  assert.match(p.t('asCnHead'), /1 个 · 都没到提醒线，最高 房地产<b> 70/); assert.match(p.t('asUsHead'), /1 个 · 1 个到了提醒线，最高 能源 52/); assert.match(p.t('asPast'), /纳指 100、恒生14\+12%\+9%-19%-65%/);
  assert.match(p.t('asPlanNow'), /预案还没写/); p.set('as_p50', '30'); p.set('as_p75', '20'); p.click('btnAsPlan'); assert.equal((p.lf().plan || { pct: [null] }).pct[0], null, '越高分比例越小，不收');
  p.set('as_p50', '0'); p.set('as_p75', '40'); p.set('as_note', '只买 <宽基>'); p.click('btnAsPlan'); assert.deepEqual(p.lf().plan, { pct: [0, 40, null], cap: null, solo: null, note: '只买 <宽基>' });
  assert.match(p.t('asPlanNow'), /甲 80 分：按预案最多用现金的 40%（约 \$800）美股能源 52 分：按预案不动你写过：只买 <宽基>/); assert.deepEqual(p.errors, []);
});
test('市场总览：标普和沪深 300 用总分，列出每一项，各按自己的线提醒', async () => {
  const past = o => Object.assign({ since: 2011, n: 5, y1: 10, usual1: 6, y3: 35, usual3: 17, dip: -5, worst: -11, seen: '2011、2016' }, o);
  const cn = o => asset(Object.assign({ id: '000300', name: '沪深 300', score: 64, near: 65, every: 1, price: 3600, at: [3578, 3256], lines: [{ score: 65, years: 3, price: 3578, past: past() }, { score: 75, years: 4, price: 3256, past: past({ n: 4, y1: 13 }) }], parts: [{ name: '市盈率<b>', now: '13.1 倍', hit: '10.5 倍', score: 38, weight: 30 }] }, o));
  const us = o => asset(Object.assign({ id: '^GSPC', name: '标普 500', score: 74, near: 75, every: 1, price: 6000, at: [5714, 5714], basis: '2026-12', eur: { score: 60, down: 9, ret1y: 1, years: 27 }, lines: [{ score: 75, years: 8, price: 5714, past: past({ since: 1948, n: 10 }) }], parts: [{ name: '离五年高点跌', now: '19.0%', hit: '20.0%', score: 71, weight: 50 }] }, o));
  const show = async (...a) => { const p = open([], rules({ cash: 1000, plan: { pct: [10, 20, 30], note: '' } }), null, { assets: board(...a) }); await tick(); p.tab('scan'); assert.deepEqual(p.errors, []); return p; };
  const p = await show(cn(), us()); assert.match(p.t('asHead'), /没有到提醒线的/); assert.equal(p.t('asPlanNow'), '');
  const m = p.t('asMain'); assert.match(m, /市盈率<b>13\.1 倍10\.5 倍3830%/); assert.match(m, /总分到大约点位离现在65 分（约 3 年一遇）3,?578还差 1%75 分（约 4 年一遇）3,?256还差 10%/); assert.match(m, /2011 年以来到过 65 分 5 次（2011、2016），之后一年平均 \+10%，三年 \+35%；平常是 \+6% 和 \+17%。到线后一年内通常还会再跌 5%，最差 11%/);
  assert.match(m, /按欧元算：60 分/); assert.match(m, /十年平均盈利用的是 2026-12 的数/); assert.doesNotMatch(m, /美元升值抵掉|只看了 27 年|十年一遇|没有“跌多了就会涨”/);
  const q = await show(cn({ score: 66, every: 3 }), us({ score: 76, every: 8 })); assert.match(q.t('asHead'), /到了五年一遇：标普 500 76。接近的有 1 项：沪深 300 66/); assert.match(q.t('asMain'), /沪深 300约 3 年一遇66/);
  assert.match(q.t('asPlanNow'), /标普 500 76 分：按预案最多用现金的 20%.*沪深 300 66 分：按预案最多用现金的 10%/);
});
test('市场总览：列出欧洲对应产品，提醒过的记录后来怎样', async () => {
  const e = o => Object.assign({ id: 'X', name: '甲<b>', date: day(-400), level: 75, score: 78, usual: 9, asof: today, ret: 20, dip: -12, done: true, m3: -5, m6: 3, m12: 20 }, o);
  const b = Object.assign(board(asset(), asset({ id: 'D', name: '乙', kind: 'cn' }), asset({ id: 'Z', name: '丙', score: 42, eur: { score: 12, down: 4.5, ret1y: 8.5, years: 24 } })), { log: [e(), e({ name: '黄金', date: day(-10), ret: 1.5, dip: 0, done: false, m3: undefined, m6: undefined, m12: undefined })], funds: { checked: day(-400), notes: { cn: '没有<i>。' }, list: { X: [{ name: '基金<i>', isin: 'IE1', code: 'AAA', at: 'Xetra', fee: .07, size: 144207, note: '掉期' }] } } });
  const p = open([], rules(), null, { assets: b }); await tick(); p.tab('scan'); const m = p.t('asMain');
  assert.match(m, /基金<i>：盈透代码 AAA，欧元，ISIN IE1，年费 0\.07%，规模约 1,?442 亿欧元（掉期）.*超过一年了，下单前重新核对/); assert.match(m, /没有<i>。/); assert.equal((m.match(/按欧元算/g) || []).length, 1); assert.match(m, /按欧元算：12 分，离近五年最高点跌 4\.5%，近一年 \+8\.5%。美元升值抵掉了一部分跌幅/);
  assert.equal(p.t('asLogHead'), '提醒过的，后来怎样（2 次）'); assert.match(p.t('asLog'), /满一年的 1 次：平均 \+20\.0%，这类资产平常一年 \+9\.0%.*黄金 78 分\+1\.5%.*甲<b> 78 分\+20\.0%.*最深跌到 -12\.0% · 3 个月 -5\.0% · 6 个月 \+3\.0% · 12 个月 \+20\.0% · 已结束/);
  assert.deepEqual(p.errors, []);
});
test('防丢：iPhone 网页里打开时提醒装到桌面，图标打开或没数据时不提示；申请长期保存', async () => {
  const p = open([pos({ code: 'AAA' })], rules()); p.tab('lowfreq'); assert.equal(p.t('lfRisk'), '', '不是 iPhone 不提示');
  Object.defineProperty(p.w.navigator, 'standalone', { value: false, configurable: true }); p.tab('scan'); p.tab('lowfreq'); assert.match(p.t('lfRisk'), /可能被系统清掉.*保存备份.*装到手机桌面/);
  Object.defineProperty(p.w.navigator, 'standalone', { value: true, configurable: true }); p.tab('scan'); p.tab('lowfreq'); assert.equal(p.t('lfRisk'), ''); assert.deepEqual(p.errors, []);
  for (const [had, gives, want, asks] of [[true, true, /已同意/, 0], [false, true, /已同意/, 1], [false, false, /没有同意/, 1]]) {
    let n = 0; const storage = { persisted: () => Promise.resolve(had), persist: () => { n++; return Promise.resolve(gives); } };
    const q = open([pos({ code: 'AAA' })], rules(), null, null, null, null, storage); await tick(); assert.match(q.t('storageKeep'), want); assert.equal(n, asks);
  }
  const none = open([], null, null, null, null, null, { persisted: () => { throw new Error('不该问'); }, persist: () => {} }); await tick(); assert.equal(none.t('storageKeep'), ''); assert.deepEqual(none.errors, []);
});
test('市场总览：提醒线按类别，和发邮件的脚本是同一套', async () => {
  const py = fs.readFileSync(path.join(__dirname, '..', 'assets_fetch.py'), 'utf8').match(/^ALERT_FROM = (\{.*\})/m)[1], from = JSON.parse(py.replace(/'/g, '"')); assert.deepEqual(from, { us: 50, crypto: 50, index: 75, cn: 75, world: 75, theme: 75, metal: 0, other: 0 });
  const kinds = Object.keys(from), scores = [49, 50, 74, 75, 99, 100], list = kinds.flatMap(k => scores.map(n => asset({ id: k + n, name: k + '-' + n + '-', kind: k, score: n })));
  const p = open([], rules({ plan: { pct: [1, 2, 3], note: '' } }), null, { assets: board(...list) }); await tick(); p.tab('scan');
  for (const row of p.d.querySelectorAll('#asMain .as-row')) { const [k, n] = row.textContent.split('-'), on = from[k] && n >= from[k], bar = row.querySelector('.as-bar'); assert.equal(bar.className, 'as-bar' + (!on ? '' : n >= 75 ? ' hit' : ' near'), k + n); assert.equal(bar.querySelectorAll('b').length, from[k] === 50 ? 2 : from[k] ? 1 : 0, k); assert.equal(p.t('asHead').includes(k + '-' + n + '-'), !!on, k + n); }
  assert.doesNotMatch(p.t('asPlanNow'), /other/); assert.deepEqual(p.errors, []);
});
test('市场总览：都平常时说清楚不用动，读不到时提示', async () => {
  const p = open([], rules(), null, { assets: board(asset(), asset({ id: 'Y', name: '乙' })) }); await tick(); p.tab('scan'); assert.match(p.t('asHead'), /没有到提醒线的。按月检计划走就行/); assert.equal(p.t('asPlanNow'), '');
  const q = open([], rules()); await tick(); q.tab('scan'); assert.match(q.t('asHead'), /没读到/);
});
test('每张卡片都在自己的页面里，不会露到别的页', () => {
  const p = open([], rules()); const stray = [...p.d.querySelectorAll('.card')].filter(c => !c.closest('.screen')).map(c => c.textContent.trim().slice(0, 20)); assert.deepEqual(stray, []);
  assert.equal(new Set([...p.d.querySelectorAll('.screen')].map(x => x.parentNode)).size, 1); const ids = [...p.d.querySelectorAll('[id]')].map(x => x.id); assert.equal(new Set(ids).size, ids.length, '编号重复');
});
test('已经买了：只填代码、价格、股数就能记，现金照扣', () => {
  const p = open([], rules({ cash: 1000, cashAt: day(-5) })); p.tab('calc'); p.d.querySelector('#marketSeg [data-market="nonA"]').click();
  p.set('in_code', 'AAA'); p.set('in_entry', '100'); p.click('btnQuickAdd'); assert.equal((stored(p) || []).length, 0, '没填股数不收');
  p.set('in_shares', '2.5'); p.set('in_fee', '1'); p.click('btnQuickAdd'); const s = stored(p)[0]; assert.deepEqual([s.code, s.shares, s.entry, s.stop, s.target, s.buyFee], ['AAA', 2.5, 100, null, null, 1]); assert.equal(p.lf().cash, 749);
  for (const t of ['cockpit', 'lowfreq', 'portfolio', 'weekly', 'market', 'scan']) p.tab(t); assert.deepEqual(p.errors, []);
});
test('盈透 Flex 报表：英文列名的成交能认', async () => {
  const p = open([], rules()); const t = await feed(p, ['"ClientAccountID","CurrencyPrimary","AssetClass","Symbol","TradeDate","Quantity","TradePrice","IBCommission","Buy/Sell"', `"X","USD","STK","AAA","${d(-9).replace(/-/g, '')}","10","100.5","-1","BUY"`, `"X","USD","STK","AAA","${d(-3).replace(/-/g, '')}","-4","110","-0.5","SELL"`, `"X","USD","OPT","AAA 270116C00150000","${d(-3).replace(/-/g, '')}","1","2","-1","BUY"`].join('\n'));
  assert.match(t, /共 2 笔成交、1 只/); p.click('btnHiApply'); assert.deepEqual(stored(p).map(x => [x.status, ...nums(x, 'shares', 'entry')]), [['closed', 4, 100.5], ['open', 6, 100.5]]); assert.deepEqual(p.errors, []);
});

// ---------- 两个窗口、自动行情 ----------
test('两个窗口同时开：另一个窗口记的买卖，这个窗口接着操作不会冲掉', async () => {
  const p = open([pos({ id: 'a', code: 'AAA' })], rules({ cash: 500 }), null, null, null, { capitalNonA: 1000 }); await tick();
  const put = (k, v) => { const old = p.w.localStorage.getItem(k), now = JSON.stringify(v); p.w.localStorage.setItem(k, now); p.w.dispatchEvent(new p.w.StorageEvent('storage', { key: k, oldValue: old, newValue: now, storageArea: p.w.localStorage })); };
  put('pwrt_positions', [pos({ id: 'a', code: 'AAA' }), pos({ id: 'b', code: 'NEWB' })]); put('pwrt_lowfreq', rules({ cash: 321, targets: [{ code: 'AAA', pct: 60 }, { code: 'NEWB', pct: 20 }] }));
  await new Promise(r => setTimeout(r, 150)); p.tab('lowfreq'); assert.match(p.t('lfRows'), /NEWB/); assert.equal(p.d.getElementById('lf_cash').value, '321');
  p.click('btnLfDone'); p.w.dispatchEvent(new p.w.Event('pagehide')); p.w.dispatchEvent(new p.w.Event('beforeunload'));
  assert.deepEqual(JSON.parse(p.w.localStorage.getItem('pwrt_positions')).map(x => x.code), ['AAA', 'NEWB']); assert.equal(p.lf().cash, 321); assert.deepEqual(p.errors, []);
});
test('自动行情：同一天取最后一次', async () => {
  const a = o => Object.assign({ autoGenerated: true, date: today, slot: 'T+2h', captured_at: today + 'T17:00:00+08:00', formula_version: 3, score: 50, turnoverScore: 12, breadthScore: 26, limitScore: 25, sealScore: 0, turnover: 11000, baseline: 12000, up: 3000, down: 2000, limitup: 90, limitdown: 28, mainline: '计算机', sectors: ['计算机'] }, o);
  const u = o => Object.assign({ autoGenerated: true, date: today, slot: 'T+3h', captured_at: today + 'T17:00:00-05:00', formula_version: 2, score: 88, turnoverScore: 40, vixScore: 48, turnover: 5e9, baseline: 5e9, vix: 15, mainline: '能源', sectors: ['能源'] }, o);
  const A = [a({ slot: 'T+3h', score: 41 }), a({ captured_at: today + 'T23:00:00+08:00', score: 63 })], US = [u({}), u({ slot: 'T+2h', captured_at: today + 'T23:00:00-05:00', score: 57 })];
  const p = open([pos({ code: 'AAA' })], undefined, null, { auto: { schema_version: 2, generated_at: today + 'T20:00:00+00:00', fetch_errors: { A: [], US: [] }, markets: { A: { latest: A[1], runs: A }, US: { latest: US[1], runs: US } } } }); await tick(); await tick();
  assert.equal(p.t('autoScoreA'), '63'); assert.equal(p.t('autoScoreUS'), '57'); assert.equal(p.t('autoTimeA'), today.slice(5) + ' 收盘');
  assert.match(p.t('autoMarketRuns'), /A股：.*63.*美股：.*57/); assert.doesNotMatch(p.t('autoMarketRuns'), /88|41/);
  assert.match(p.t('mkScores'), /每日热度 57 分（中性）.*每日热度 63 分（偏强）/); assert.doesNotMatch(p.t('mkScores'), /88|41/); assert.deepEqual(p.errors, []);
});
test('大盘页：每个市场只有一个总分，热度只占一行，没有录入框和体感', async () => {
  const run = o => Object.assign({ autoGenerated: true, date: today, slot: 'T+3h', captured_at: today + 'T19:00:00-05:00', formula_version: 2, score: 63, mainline: '能源<b>', mainlineStage: '主升期', mainlineDays: 6, mainlineStartDate: day(-6), sectors: ['能源'] }, o);
  const past = { since: 2011, n: 5, y1: 10, usual1: 6, y3: 35, usual3: 17, dip: -5, worst: -11, seen: '2011' }, part = [{ name: '离五年高点跌', now: '3.0%', hit: '20.0%', score: 15, weight: 50 }];
  const us = asset({ id: '^GSPC', name: '标普 500', score: 15, near: 75, price: 6000, at: [4500, 4500], lines: [{ score: 75, years: 8, price: 4500, past }], parts: part }), cn = asset({ id: '000300', name: '沪深 300', score: 66, near: 65, every: 3, price: 3600, at: [3700, 3240], lines: [{ score: 65, years: 3, price: 3700, past }, { score: 75, years: 4, price: 3240, past }], parts: part });
  const auto = (A, US) => ({ schema_version: 1, generated_at: today + 'T20:00:00+00:00', fetch_errors: {}, markets: { A: { latest: A[A.length - 1] || null, runs: A }, US: { latest: US[US.length - 1] || null, runs: US } } });
  const old = [{ date: day(-30), score: 44, source: 'manual', inflow: 12 }];
  const p = open([pos({ code: 'AAA', beta: 2 })], rules(), null, { assets: board(us, cn, asset({ id: 'GC=F', name: '黄金', kind: 'other' })), auto: auto([], [run({ date: day(-2), score: 41 }), run({ date: day(-1), score: 55 }), run()]) }, null, null, null, { pwrt_marketHistory: JSON.stringify(old) }); await tick(); await tick(); p.tab('market');
  const s = p.d.getElementById('screen-market'), cards = [...s.querySelectorAll('.card')], big = cards.map(c => [...c.querySelectorAll('.heat-score-num')].map(x => x.textContent)); assert.deepEqual(big, [['15/100'], ['66/100']]);
  assert.match(cards[0].textContent, /标普 500.*平常.*到 75 分（约 8 年一遇）约 4,?500 点，还差 25%/); assert.match(cards[0].textContent, /每日热度 63 分（偏强）· \d\d-\d\d · 之前 55、41 · 只供参考/);
  assert.match(cards[1].textContent, /沪深 300.*约 3 年一遇.*到 75 分（约 4 年一遇）约 3,?240 点，还差 10%/); assert.match(cards[1].textContent, /每日热度 44 分/, '以前手动记的还在，没有新数据时照样显示');
  assert.deepEqual([...s.querySelectorAll('.as-bar')].map(b => [b.className, b.querySelectorAll('b').length]), [['as-bar', 1], ['as-bar near', 2]]);
  assert.equal(s.querySelectorAll('input,select,textarea,button').length, 0); assert.doesNotMatch(s.textContent, /体感|录入|存入|回溯|温度计|启动期|主升期|退潮|主线|黄金[^”]*\d/);
  assert.deepEqual(JSON.parse(p.w.localStorage.getItem('pwrt_marketHistory')), old, '旧的手动记录不删'); assert.deepEqual(p.errors, []);
  const q = open([], rules()); await tick(); await tick(); q.tab('market'); assert.equal((q.t('mkScores').match(/总分没读到/g) || []).length, 2); assert.equal((q.t('mkScores').match(/每日热度：还没有数据/g) || []).length, 2); assert.deepEqual(q.errors, []);
  const r = open([], rules(), null, { assets: Object.assign(board(asset({ id: '^GSPC', score: 80, every: 9, date: day(-9), near: 75, lines: us.lines, parts: part })), { date: day(-9) }) }); await tick(); r.tab('market'); assert.match(r.t('mkScores'), /数据停在/); assert.match(r.t('mkScores'), /到了最高一档提醒线/); assert.deepEqual(r.errors, []);
});
test('每个分段切换按钮都接了代码', () => {
  const script = html.slice(html.indexOf('<script>')), segs = [...html.slice(0, html.indexOf('<script>')).matchAll(/class="segmented[^"]*" id="([^"]+)"/g)].map(m => m[1]);
  assert.ok(segs.length > 2); assert.deepEqual(segs.filter(id => !script.includes(id)), []);
});
test('持仓卡片里的代码和板块会被转义', () => {
  const bad = '<img src=x>', p = open([pos({ code: bad, sector: bad }), pos({ code: 'BBB', sector: bad, market: 'A', currency: 'CNY' })]); p.tab('portfolio'); p.tab('cockpit'); p.tab('market');
  assert.equal(p.d.querySelectorAll('img[src="x"]').length, 0); assert.deepEqual(p.errors, []);
});

// ---- 欧元持仓、各市场占比 ----
const euPx = o => Object.assign({ date: day(-1), generated_at: new Date().toISOString(), px: { AAA: 100, IUSV: 90 }, late: {}, splits: {}, spy: {}, fx: { USD: 1.1, CNY: 7.7, KRW: 1540, date: day(-1) },
  eu: { date: day(-1), generated_at: new Date().toISOString(), px: { SXR8: 750, IUSV: 2.5, '2B7D': 10, BITC: 44 }, late: {}, splits: {}, isin: { IE00B5BMR087: 'SXR8', IE00BD8PGZ49: 'IUSV' } } }, o);
const eur = o => pos(Object.assign({ code: 'SXR8', currency: 'EUR', entry: 700, stop: 600, shares: 2 }, o));
const wait = ms => new Promise(r => setTimeout(r, ms));
const paste = (p, text) => { p.tab('portfolio'); p.set('hi_text', text); p.click('btnHiRead'); };

test('欧元持仓：自动填价只用欧元那份，折成美元算占比，成交算笔数', async () => {
  const p = open([pos({ code: 'AAA' }), pos({ code: 'IUSV', entry: 80 }), eur({ openDate: today }), eur({ code: 'IUSV', entry: 2, stop: 1, shares: 100 })], rules({ targets: [{ code: 'AAA', pct: 40 }, { code: 'SXR8', pct: 60 }], cashEur: 100 }), null, euPx());
  await wait(60); p.tab('lowfreq');
  const val = k => p.d.querySelector(`[data-lfprice="${k}"]`).value;
  assert.deepEqual([val('SXR8'), val('IUSV'), val('IUSV€')], ['750', '90', '2.5']);   // 同名代码各用各的价
  assert.equal(p.t('lf_monthTrades'), '1 / 2');
  p.click('btnLfPrices');
  assert.equal(p.t('lf_total'), '$3,935');     // 1000+900+(1500+250+100)*1.1
  assert.match(p.t('lfRows'), /SXR8.*现 41\.9%/); assert.match(p.t('lfRows'), /可补 €55/);
  assert.match(p.t('lfFxNote'), /1 欧元 = 1\.1000 美元/); assert.deepEqual(p.errors, []);
});
test('欧元止损、拆股和卖出后回看', async () => {
  const p = open([eur({ stop: 760 }), eur({ code: '2B7D', entry: 100, stop: 90, shares: 5 }), eur({ status: 'closed', closePrice: 600, closeDate: day(-30) })], rules({ targets: [] }), null, euPx({ eu: Object.assign(euPx().eu, { splits: { '2B7D': [[day(-20), 10, 1]] } }) }));
  await wait(60); p.tab('lowfreq');
  assert.match(p.t('lfStopRows'), /SXR8现 €750\.00 · 止损 €760\.00/);
  assert.match(p.t('lfSplitRows'), /5 股 × €100\.00 → 50 股 × €10\.00/);
  assert.match(p.t('lfSold'), /卖出后 \+25\.0%/); assert.doesNotMatch(p.t('lfSold'), /标普 [+-]\d/);
});
test('计算器：输入欧洲代码换成欧元，买卖只动欧元现金，删掉还原', async () => {
  const p = open([], rules({ cash: 500, cashEur: 2000 }), null, euPx()); await wait(60); p.tab('calc');
  p.d.querySelector('#marketSeg [data-market="nonA"]').click();
  p.set('in_code', 'SXR8'); p.d.getElementById('in_code').dispatchEvent(new p.w.Event('change'));
  assert.equal(p.d.getElementById('buyCurrencySel').value, 'EUR');
  p.set('in_entry', 750); p.set('in_shares', 2); p.set('in_fee', 3); p.click('btnQuickAdd');
  assert.deepEqual([p.lf().cash, p.lf().cashEur], [500, 497]);
  const saved = () => JSON.parse(p.w.localStorage.getItem('pwrt_positions')); assert.equal(saved()[0].currency, 'EUR');
  p.w.confirm = () => true; p.tab('portfolio'); p.d.querySelector('#portfolioBucketSeg [data-bucket="nonA"]').click(); p.d.querySelector('#portfolioList [data-del], [data-del]').click();
  assert.deepEqual([p.lf().cash, p.lf().cashEur], [500, 2000]);
});
test('欧元现金：新增分币种记，流水折成美元；算成负的不让完成', async () => {
  const p = open([], rules({ targets: [], cash: 100, cashEur: -50 }), null, euPx()); await wait(60); p.tab('lowfreq');
  assert.match(p.t('lfStatus'), /欧元现金算出来是负的/);
  p.click('btnLfDone'); assert.equal(p.lf().history.length, 0);
  p.set('lf_contribEur', 150); p.click('btnLfDone');
  const l = p.lf(); assert.deepEqual([l.cash, l.cashEur, l.contribEur, l.cashEurAt], [100, 100, 0, today]);
  assert.ok(Math.abs(l.history[0].flow - 165) < 1e-6 && Math.abs(l.history[0].total - 210) < 1e-6);
});
test('导入欧元持仓：币种列、ISIN、西班牙数字、行末 EUR 都认，分不清的不猜', async () => {
  const p = open([], rules({ cash: 500, cashEur: 5000 }), null, euPx()); await wait(60);
  paste(p, 'Symbol,Quantity,Cost Price,Currency\nSXR8,2,700,EUR\nAAA,1,90,USD\nHHH,3,5,HKD');
  assert.match(p.t('hi_preview'), /没看懂 1 行/); assert.match(p.t('hi_preview'), /SXR80 → 2 股/); assert.match(p.t('hi_preview'), /买入价 €/);
  p.d.getElementById('hi_moveCash').checked = true; p.click('btnHiApply');
  assert.deepEqual([p.lf().cash, p.lf().cashEur], [410, 3600]);
  p.click('btnHiUndo'); assert.deepEqual([p.lf().cash, p.lf().cashEur], [500, 5000]);
  const deals = () => [...p.d.querySelectorAll('[data-hideal]')].map(x => x.value);
  paste(p, 'ISIN;Quantity;Cost Price;Price\nIE00B5BMR087;1.000;700,5;1.514,40'); assert.match(p.t('hi_preview'), /SXR80 → 1,000 股/); assert.deepEqual(deals(), ['700.5']);
  paste(p, '2B7D 10 13,304\nSXR8.DE 1 755,94 €\nIUSV 5 2,5513 EUR\n欧元现金 1200'); assert.deepEqual(deals(), ['13.304', '755.94', '2.5513']); assert.match(p.t('hi_preview'), /欧元现金改为 €1,200/);
  paste(p, 'IUSV 5 80\nAAA 1 90'); assert.match(p.t('hi_preview'), /没看懂 1 行.*IUSV.*行末加 EUR 或 USD/);
  paste(p, 'IUSV 5 80 USD'); assert.match(p.t('hi_preview'), /买入价 \$/);
});
test('导入欧元成交：盈亏按欧元记，年度盈亏单列欧元', async () => {
  const p = open([], rules(), null, euPx()); await wait(60);
  paste(p, `Symbol,Date/Time,Quantity,Price,Commission,Side,Currency\nSXR8,${day(-40)},3,700,1,BUY,EUR\nSXR8,${day(-10)},1,740,1,SELL,EUR\nAAA,${day(-9)},1,90,0,BUY,USD`);
  assert.match(p.t('hi_preview'), /SXR8.*导入后 2 股.*已实现 \+€38\.67/); p.click('btnHiApply');
  const a = JSON.parse(p.w.localStorage.getItem('pwrt_positions')); assert.deepEqual(a.map(x => x.code + x.currency + x.shares).sort(), ['AAAUSD1', 'SXR8EUR1', 'SXR8EUR2']);
  paste(p, `${day(-5)} 2B7D 买入 1.000 10,388 1,5 EUR`); p.click('btnHiApply');
  const b = JSON.parse(p.w.localStorage.getItem('pwrt_positions')).find(x => x.code === '2B7D'); assert.deepEqual([b.entry, b.buyFee], [10.388, 1.5]);
});
test('月检列出各市场占比：A 股、韩股只看分布，不进目标占比，没核对的手填价不算更新', async () => {
  const old = new Date(Date.now() - 20 * 864e5).toISOString();
  const p = open([pos({ code: 'AAA' }), eur({ shares: 1, entry: 1000, currentPrice: 1000, priceUpdatedAt: new Date(Date.now() + 1e5).toISOString() }), pos({ code: '600519', market: 'A', currency: 'CNY', entry: 70, shares: 100 }), pos({ code: '005930', currency: 'KRW', entry: 70000, shares: 20, currentPrice: 70000, priceUpdatedAt: old })], rules({ targets: [], cash: 900 }), null, euPx());
  await wait(60); p.tab('lowfreq');
  const m = p.t('lfMarkets'); assert.equal(p.t('lf_total'), '$3,000'); assert.match(m, /全部约 \$5,000/);
  for (const x of ['美股20.0%', '欧洲产品22.0%', 'A 股20.0%', '韩股20.0%', '美元和欧元现金18.0%']) assert.ok(m.includes(x), x + ' ← ' + m);
  assert.match(m, /600519100 股 · ¥7,000 · 20\.0%/); assert.doesNotMatch(p.t('lfRows'), /600519|005930/);
  assert.match(p.t('lfPriceOthers'), /2 只.*价格超过 7 天/);
  const kr = () => JSON.parse(p.w.localStorage.getItem('pwrt_positions')).find(x => x.currency === 'KRW');
  p.click('btnLfPrices'); assert.equal(kr().priceUpdatedAt, old);
  p.d.querySelector('[data-lfprice="KRW:005930"]').value = 77000; p.click('btnLfPrices'); assert.equal(kr().currentPrice, 77000);
  p.set('lf_targets', '600519 20'); p.click('btnLfSave'); assert.equal(p.lf().targets.length, 0);
});
test('全球市场：分组显示，单独跌和全球一起跌说法不同，白银只显示', async () => {
  const list = o => ({ assets: board(asset({ id: '^GSPC', name: '标普 500', kind: 'index', down: 2, score: 5 }), asset({ id: 'EIDO', name: '印尼', group: '全球市场', kind: 'world', score: 84 }), asset({ id: 'SI=F', name: '白银', group: '主题和商品', kind: 'metal', score: 85 })) });
  const p = open([], rules(), null, list()); await wait(60); p.tab('scan');
  assert.match(p.t('asHead'), /到了五年一遇：印尼股市 84。/); assert.doesNotMatch(p.t('asHead'), /白银/);
  assert.match(p.t('asWorldHead'), /全球市场 1 个 · 1 个到了提醒线/); assert.match(p.t('asWorld'), /主要是它自己在跌.*21 次.*8 次是亏的/); assert.match(p.t('asTheme'), /只显示，不提醒/);
  assert.equal(p.d.getElementById('asCn').parentNode.style.display, 'none'); assert.deepEqual(p.errors, []);
  const d = list(); d.assets.list[0].down = 30; const q = open([], rules(), null, d); await wait(60); assert.match(q.t('asWorld'), /全球一起跌.*32 次/);
});
test('盈透代码：交易所代码、ISIN 都换成盈透的，和美股同名的不猜', async () => {
  const px = euPx(); px.eu.px = { HIDD: 32.4, SMH: 80.6, BITCEUR: 44 }; px.eu.isin = { IE00B46G8275: 'HIDD' }; px.eu.alt = { H4ZT: 'HIDD', VVSM: 'SMH', BITC: 'BITCEUR' };
  const p = open([], rules(), null, px); await wait(60);
  for (const a of ['H4ZT 3 30', 'HIDD 3 30', 'IE00B46G8275 3 30', 'H4ZT.DE 3 30', 'HIDD 3 30 EUR']) { paste(p, a); assert.match(p.t('hi_preview'), /HIDD0 → 3 股.*买入价 €/, a); }
  paste(p, 'SMH 1 80 EUR'); assert.match(p.t('hi_preview'), /买入价 €/); paste(p, 'SMH 1 300 USD'); assert.match(p.t('hi_preview'), /买入价 \$/);
  paste(p, 'SMH 1 80\nBITC 1 44\nAAA 1 90'); assert.match(p.t('hi_preview'), /没看懂 2 行/);
  paste(p, 'BITC 1 44 EUR'); assert.match(p.t('hi_preview'), /BITCEUR0 → 1 股/); assert.deepEqual(p.errors, []);
});
test('预案：几项同时到线按合计上限一起缩小，单个国家自己跌打折', async () => {
  const sp = asset({ id: '^GSPC', name: '标普 500', down: 5, score: 5 }), w = asset({ id: 'EIDO', name: '印尼', group: '全球市场', kind: 'world', score: 84 }), us = n => asset({ id: 'U' + n, name: '行业' + n, group: '美股行业', kind: 'us', score: 80 });
  const show = async (plan, ...a) => { const p = open([], rules({ cash: 1000, plan }), null, { assets: board(sp, ...a) }); await tick(); p.tab('scan'); assert.deepEqual(p.errors, []); return p; };
  let p = await show({ pct: [10, 40, 60], note: '' }, w); assert.match(p.t('asPlanNow'), /印尼股市 84 分：按预案最多用现金的 40%（约 \$400），只有它自己在跌，还没写打几折/); assert.doesNotMatch(p.t('asPlanNow'), /同时到线/); assert.match(p.t('asPlanNow'), /已经买过的要自己扣掉/);
  p.set('as_solo', '50'); p.set('as_cap', '30'); p.click('btnAsPlan'); assert.equal(p.lf().plan.solo, null, '合计上限比单项小，不收');
  p.set('as_cap', '60'); p.click('btnAsPlan'); assert.deepEqual([p.lf().plan.cap, p.lf().plan.solo], [60, 50]); assert.match(p.t('asPlanNow'), /印尼股市 84 分：按预案最多用现金的 20%（约 \$200），只有它自己在跌，已按 50% 打折/);
  p = await show({ pct: [10, 40, 60], cap: 60, solo: 50, note: '' }, w, us(1), us(2)); // 20 + 40 + 40 = 100，缩到 60
  assert.match(p.t('asPlanNow'), /行业1 80 分：按预案最多用现金的 24%（约 \$240）/); assert.match(p.t('asPlanNow'), /印尼股市 84 分：按预案最多用现金的 12%（约 \$120）/); assert.match(p.t('asPlanNow'), /3 项同时到线，单项加起来是 100%，已按合计上限 60% 一起缩小/);
  p = await show({ pct: [10, 40, 60], note: '' }, ...[1, 2, 3, 4, 5, 6, 7, 8].map(us)); assert.match(p.t('asPlanNow'), /行业1 80 分：按预案最多用现金的 13%/); assert.match(p.t('asPlanNow'), /另外 2 项合计 25%（约 \$250）/); assert.match(p.t('asPlanNow'), /加起来是 320%，已按合计上限 100%/);
  const down = Object.assign({}, sp, { down: 30 }); p = open([], rules({ cash: 1000, plan: { pct: [10, 40, 60], solo: 50, note: '' } }), null, { assets: board(down, w) }); await tick(); p.tab('scan'); assert.match(p.t('asPlanNow'), /印尼股市 84 分：按预案最多用现金的 40%（约 \$400）按现在/);
});
test('对应产品：写每天成交多少，偏少的提醒限价单，停了报价的说出来', async () => {
  const b = Object.assign(board(asset({ id: 'EIDO', name: '印尼', group: '全球市场', kind: 'world' })), { funds: { checked: today, notes: {}, list: { EIDO: ['HIDD', 'BIG', 'GONE'].map(code => ({ name: '基金' + code, isin: 'I' + code, code, at: '米兰', fee: .5, size: 223 })) } } });
  const px = euPx(); px.eu.turn = { HIDD: 72000, BIG: 1474000 }; px.eu.miss = { GONE: { n: 3, day: day(-1) }, BIG: { n: 2, day: day(-1) } };
  const p = open([], rules(), null, Object.assign(px, { assets: b })); await wait(60); p.tab('scan'); const t = p.t('asWorld');
  assert.match(t, /基金HIDD.*每天约成交 7\.2 万欧元，偏少，只用限价单/); assert.match(t, /基金BIG.*每天约成交 147 万欧元基金GONE/); assert.match(t, /基金GONE.*已经 3 个交易日取不到报价/); assert.deepEqual(p.errors, []);
  const py = fs.readFileSync(path.join(__dirname, '..', 'opportunity_fetch.py'), 'utf8').match(/^THIN = (\d+)/m)[1]; assert.match(fs.readFileSync(path.join(__dirname, '..', 'index.html'), 'utf8'), new RegExp('var AS_THIN = ' + py + ';'));
});
test('本机盈透取数的文件：成交、欧洲 ISIN、股数和现金一次核对完', async () => {
  const px = euPx(); px.eu.px = { HIDD: 32.4 }; px.eu.isin = { IE00B46G8275: 'HIDD' };
  const csv = ['Trades,Header,DataDiscriminator,Asset Category,Currency,Symbol,Date/Time,Quantity,T. Price,Comm/Fee', `Trades,Data,Order,Stocks,EUR,IE00B46G8275,${day(-20)},10,32,-1.25`, `Trades,Data,Order,Stocks,USD,AAA,${day(-10)},3,90,-1.0`,
    'Open Positions,Header,DataDiscriminator,Asset Category,Currency,Symbol,Quantity,Cost Price,Close Price', 'Open Positions,Data,Summary,Stocks,EUR,IE00B46G8275,10,32.125,32.4', 'Open Positions,Data,Summary,Stocks,USD,AAA,3,90.33,100', '美元现金 730.10', '欧元现金 1200.46', ''].join('\n');
  const p = open([], rules({ cash: 500 }), null, px); await wait(60);
  const t = await feed(p, csv); assert.match(t, /共 2 笔成交、2 只/); assert.doesNotMatch(t, /没看懂/); p.click('btnHiApply');
  assert.match(p.t('hi_preview'), /和券商持仓的股数一致/); assert.match(p.t('hi_preview'), /现金和券商不一样.*美元现金改为 \$730\.10.*欧元现金改为 €1,200\.46/); p.click('btnHiApply');
  assert.deepEqual([p.lf().cash, p.lf().cashEur], [730.1, 1200.46]); assert.deepEqual(stored(p).map(x => [x.code, x.currency, x.shares, x.buyFee]).sort(), [['AAA', 'USD', 3, 1], ['HIDD', 'EUR', 10, 1.25]]);
  const t2 = await feed(p, csv); p.click('btnHiApply'); assert.match(p.t('hi_preview'), /股数一致/); assert.doesNotMatch(p.t('hi_preview'), /现金和券商不一样/); assert.deepEqual(p.errors, []);
});

// ---------- 多设备同步（假的 GitHub，几台设备共用一份云端） ----------
function hub(isPrivate = true) {
  const h = { file: null, n: 0, puts: 0, down: false };
  h.reply = (url, o = {}) => {
    if (h.down) return Promise.reject(new Error('断网'));
    const ok = (json, status = 200) => Promise.resolve({ ok: status < 300, status, json: () => Promise.resolve(json) });
    if (!url.includes('/contents/')) return ok({ private: isPrivate });
    if (o.method !== 'PUT') return h.file ? ok(h.file) : ok({ message: 'Not Found' }, 404);
    const b = JSON.parse(o.body); if (h.file && b.sha !== h.file.sha) return ok({ message: 'conflict' }, 409);
    h.puts++; h.file = { sha: 'v' + (++h.n), content: b.content }; return ok({ content: { sha: h.file.sha } });
  };
  h.data = () => JSON.parse(Buffer.from(h.file.content, 'base64').toString('utf8'));
  return h;
}
const wait2 = ms => new Promise(r => setTimeout(r, ms));
async function device(h, positions, lf, saved, auto = true) {
  const p = open(positions, lf, null, null, null, null, null, Object.assign({ pwrt_ghsync_cfg: JSON.stringify({ token: 'T', autoSync: auto }) }, saved));
  const old = p.w.fetch; p.w.fetch = (u, o) => String(u).startsWith('https://api.github.com/') ? h.reply(String(u), o) : old(u, o);
  p.show = async () => { p.w.eval("Date.now = (f => () => f() + 120000 * (window.__k = (window.__k || 0) + 1))(Date.now)"); p.d.dispatchEvent(new p.w.Event('visibilitychange')); await wait2(40); };
  p.ask = () => p.d.getElementById('customConfirmOverlay').style.display !== 'none'; p.codes = () => JSON.parse(p.w.localStorage.getItem('pwrt_positions')).map(x => x.code);
  p.reopen = (x) => { const keep = {}; for (let i = 0; i < p.w.localStorage.length; i++) { const k = p.w.localStorage.key(i); keep[k] = p.w.localStorage.getItem(k); } return device(h, JSON.parse(keep.pwrt_positions), null, keep); };
  Object.defineProperty(p.d, 'visibilityState', { value: 'visible', configurable: true }); await wait2(20); return p;
}
test('同步：现金、预案、月检记录一起过去；拉取后不回传，重开不误报', async () => {
  const h = hub(), a = await device(h, [pos({ id: 'a', code: 'AAA' })], rules({ cash: 777, plan: { pct: [10, 40, 60], cap: 60, solo: 50, note: '备忘' }, history: [{ date: day(-30), total: 1 }] }));
  await a.show(); assert.equal(h.puts, 1); assert.equal(h.data().lowfreq.cash, 777); assert.doesNotMatch(JSON.stringify(h.data()), /"T"|token/, '令牌不上传');
  const b = await device(h, [], null); await b.show(); assert.ok(b.ask(), '新设备打开就问要不要拉取'); assert.equal(h.puts, 1);
  b.click('customConfirmOk'); await wait2(1700); assert.deepEqual(b.codes(), ['AAA']); assert.deepEqual([b.lf().cash, b.lf().plan.cap, b.lf().plan.note], [777, 60, '备忘']); assert.equal(h.puts, 1, '拉取后不回传');
  const b2 = await b.reopen(); await b2.show(); assert.equal(b2.ask(), false); assert.equal(h.puts, 1); assert.match(b2.t('ghSyncStatus'), /已是最新/);
  const a2 = await a.reopen(); await a2.show(); assert.equal(a2.ask(), false); assert.equal(h.puts, 1); assert.deepEqual([a, b, a2, b2].flatMap(x => x.errors), []);
});
test('同步：一台改完自动上传，另一台切回来就提示；两边都改过不会悄悄盖掉', async () => {
  const h = hub(), a = await device(h, [pos({ code: 'AAA' })], rules({ cash: 100 })); await a.show();
  const b = await device(h, [], null); await b.show(); b.click('customConfirmOk'); await wait2(20);
  a.set('as_p75', '40'); a.click('btnAsPlan'); await wait2(1700); assert.equal(h.puts, 2, '只改预案也会上传'); assert.equal(h.data().lowfreq.plan.pct[1], 40);
  b.set('as_note', 'B 的改动'); b.click('btnAsPlan'); await wait2(1700); assert.equal(h.puts, 2, '云端更新过，自动上传停下'); assert.match(b.t('ghConflictWarning'), /已暂停/);
  await b.show(); assert.ok(b.ask()); assert.match(b.t('customConfirmMsg'), /没上传的改动，会被盖掉/); b.click('customConfirmCancel'); await wait2(20); assert.equal(b.lf().plan.note, 'B 的改动');
  await b.show(); assert.equal(b.ask(), false, '同一版只问一次');
  b.click('btnGhPush'); await wait2(30); assert.ok(b.ask()); b.click('customConfirmOk'); await wait2(30); assert.equal(h.data().lowfreq.plan.note, 'B 的改动'); assert.equal(b.d.getElementById('ghConflictWarning').style.display, 'none');
  assert.deepEqual(a.errors.concat(b.errors), []);
});
test('同步：公开仓库拒传，新设备没拉取过不能上传，断网恢复后补传，空设备不会先传', async () => {
  const pub = hub(false), a = await device(pub, [pos({ code: 'AAA' })], rules()); await a.show(); a.click('btnGhPush'); await wait2(30); assert.equal(pub.puts, 0); assert.match(a.t('ghSyncStatus'), /公开仓库.*拒绝/);
  const h = hub(), empty = await device(h, [], null); await empty.show(); assert.equal(h.puts, 0);
  const b = await device(h, [pos({ code: 'BBB' })], rules()); await b.show(); assert.equal(h.puts, 1);
  const c = await device(h, [pos({ code: 'CCC' })], rules(), null, false); c.click('btnGhPush'); await wait2(30); assert.equal(h.puts, 1); assert.match(c.t('ghSyncStatus'), /先从云端拉取一次/);
  h.down = true; b.set('as_note', '断网时写的'); b.click('btnAsPlan'); await wait2(1700); assert.equal(h.puts, 1); h.down = false; await b.show(); assert.equal(h.data().lowfreq.plan.note, '断网时写的');
  const old = open([], null, null, null, null, null, null, { pwrt_ghsync_cfg: JSON.stringify({ repo: 'stock-analyze', path: 'data/sync.json', token: 'T' }) }); assert.deepEqual([old.d.getElementById('gh_repo').value, old.d.getElementById('gh_path').value], ['stock-sync-private', 'sync.json'], '旧设置换掉公开仓库');
});
