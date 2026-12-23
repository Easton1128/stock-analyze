// 月检页离线测试（全部为虚构数据）。运行：NODE_PATH=<含 jsdom 的 node_modules> node --test tests/lowfreq.test.cjs
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), path = require('path');
const { JSDOM } = require('jsdom');
const html = fs.readFileSync(path.join(__dirname, '..', 'index.html'), 'utf8').replace(/@import url\([^)]*\);/, '');
const day = n => { const d = new Date(); d.setDate(d.getDate() + n); return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`; };
const today = day(0);
const pos = o => Object.assign({ id: 'x' + Math.random(), market: 'nonA', currency: 'USD', status: 'open', entry: 100, stop: 90, target: 150, shares: 10, openDate: day(-200) }, o);
function open(positions, lf) {
  const errors = [], calls = [];
  const dom = new JSDOM(html, { runScripts: 'dangerously', url: 'https://example.test/', pretendToBeVisual: true, beforeParse(w) {
    w.fetch = (...a) => { calls.push(a); return Promise.reject(new Error('offline')); };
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
