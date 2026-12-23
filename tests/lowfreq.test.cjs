// 月检页离线测试（全部为虚构数据）。运行：NODE_PATH=<含 jsdom 的 node_modules> node --test tests/lowfreq.test.cjs
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), path = require('path');
const { JSDOM } = require('jsdom');
const html = fs.readFileSync(path.join(__dirname, '..', 'index.html'), 'utf8').replace(/@import url\([^)]*\);/, '');
const day = n => { const d = new Date(); d.setDate(d.getDate() + n); return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`; };
const today = day(0);
const pos = o => Object.assign({ id: 'x' + Math.random(), market: 'nonA', currency: 'USD', status: 'open', entry: 100, stop: 90, target: 150, shares: 10, openDate: day(-200) }, o);
function open(positions, lf, opp) {
  const errors = [], calls = [];
  const dom = new JSDOM(html, { runScripts: 'dangerously', url: 'https://example.test/', pretendToBeVisual: true, beforeParse(w) {
    w.fetch = (...a) => { calls.push(a); if (opp && String(a[0]).includes('opportunity.json')) return Promise.resolve({ ok: true, json: () => Promise.resolve(opp) }); return Promise.reject(new Error('offline')); };
    w.addEventListener('error', e => errors.push(e.message));
    w.localStorage.setItem('pwrt_positions', JSON.stringify(positions));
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
test('规则不进入 GitHub 同步内容，摘要不含金额', () => {
  assert.equal((html.match(/lfWithRules\(buildExportPayload\(\)\)/g) || []).length, 2);
  const p = open([pos({ code: 'AAA' })], rules({ cash: 777 })); assert.doesNotMatch(p.w.localStorage.getItem('pwrt_settings') || '', /777|lowfreq/);
  let copied = ''; Object.defineProperty(p.w.navigator, 'clipboard', { value: { writeText: s => { copied = s; return Promise.resolve(); } } });
  p.click('btnLfCopy'); assert.match(copied, /AAA 现/); assert.doesNotMatch(copied, /777|\$/); assert.ok(copied.length < 400);
});
test('代码里的 HTML 会被转义', () => {
  const p = open([pos({ code: '<img src=x>' })], rules()); p.tab('lowfreq'); assert.equal(p.d.querySelector('#screen-lowfreq img'), null);
});

// ---------- 防黑屏、首页、标签、指数对比、机会页 ----------
const tick = () => new Promise(r => setTimeout(r, 30));
const opp = o => Object.assign({ errors: [], market: { score: 23, tier: '平常', parts: [10, 4, 9], drawdown: 6, vix5: 18.9, sectorsBelow: 4, sectorsTotal: 11, spClose: 5000, date: today },
  sectors: { date: today, top: [{ code: 'SEA', name: '甲', ret12: 40 }] }, sectorReview: { date: today, SEA: '虚构核实' },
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
  for (const id of ['mc-heroCard', 'mc-suggestionList', 'mc-devAlert', 'reDecisionBadge']) assert.ok(p.d.getElementById(id).closest('.lf-hide'), id);
});
test('月检记录：新增并入现金，同一天重复点只留一条', async () => {
  const p = open([pos({ code: 'AAA' })], rules({ cash: 500, contrib: 200 }), opp()); await tick();
  p.click('btnLfDone'); p.click('btnLfDone'); const l = p.lf();
  assert.deepEqual(l.history, [{ date: today, total: 1700, flow: 200, sp: 5000 }]); assert.equal(l.cash, 700); assert.equal(l.contrib, 0);
});
test('指数对比会扣除新增资金，缺点位的一次并到下一次', () => {
  const h = [{ date: day(-60), total: 1000, flow: 0, sp: 100 }, { date: day(-30), total: 1500, flow: 500, sp: null }, { date: today, total: 1650, flow: 0, sp: 120 }];
  const s = open([], rules({ history: h })).t('lfCompare');
  assert.match(s, /我的回报\+15\.0%/); assert.match(s, /标普 500\+20\.0%/); assert.match(s, /现在约 \$1,700；你是 \$1,650，少 \$50/);
});
test('允许取出为负，但不能超过现金', () => {
  const p = open([pos({ code: 'AAA' })], rules({ cash: 100, contrib: -300 })); p.click('btnLfDone'); assert.equal(p.lf().history, undefined);
});
test('机会页：只推荐核实通过的，最多 3 只，其余分开列', async () => {
  const good = { date: today, ok: true, note: '好', url: 'https://e.test/a' }, bad = { date: today, ok: false, note: '指引<b>下调</b>', url: 'javascript:alert(1)' };
  const list = [stk('NOO', bad), stk('GA', good), stk('GB', good), stk('GC', good), stk('GD', good), stk('NEW', null), stk('OLD', { ...good, date: day(-120) })];
  const p = open([], undefined, opp({ stocks: { date: today, list } })); await tick(); p.tab('scan');
  assert.equal(p.d.querySelectorAll('#oppStocks .opp-row').length, 3); assert.match(p.t('oppStocks'), /待联网核实：NEW、OLD/); assert.match(p.t('oppStocks'), /核实没过（1）/);
  assert.equal(p.d.querySelectorAll('#oppStocks a').length, 3); assert.match(p.t('oppStocks'), /指引<b>下调<\/b>/);
  assert.match(p.d.querySelector('.opp-mini').textContent, /23 \/ 100.*现在不是约五年一遇/); assert.match(p.t('oppSectors'), /甲 SEA12 个月 \+40\.0%/);
  assert.deepEqual(p.errors, []); assert.doesNotMatch(p.d.body.textContent, /海贼/);
});
test('机会页：读不到、过期、没有候选都说清楚', async () => {
  const a = open([]); await tick(); assert.match(a.t('oppStocks'), /没读到数据/);
  const o = opp(); o.market.date = day(-10); o.sectors.top = []; const b = open([], undefined, o); await tick();
  assert.match(b.t('oppWarn'), /数据停在/); assert.match(b.t('oppSectors'), /空着就是结论/); assert.match(b.t('oppStocks'), /没有通过核实的个股/);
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
