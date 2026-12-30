#!/usr/bin/env python3
"""Fetch public market snapshots for stock-analyze-v4.1.

Sources:
- A-share: Eastmoney public quote endpoints (breadth/turnover/limit-up-down/mainline proxy)
- Northbound: Eastmoney public capital-flow endpoint when available
- US: Yahoo public chart endpoint for S&P 500 / VIX; breadth is best-effort from index/market data

Output is data/market-auto.json with the exact UI schema expected by V4.1:
{generated_at, markets:{A:{latest,runs}, US:{latest,runs}}}
"""
import argparse, json, os, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT=os.path.dirname(os.path.abspath(__file__))
OUT=os.path.join(ROOT,'data','market-auto.json')
PRICES_A=os.path.join(ROOT,'data','prices-a.json')  # A 股和场内基金收盘价，给月检页自动填价
UA='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/151 Safari/537.36'
HEAD={'User-Agent':UA,'Referer':'https://quote.eastmoney.com/'}
SINA_HEAD={'User-Agent':UA,'Referer':'https://finance.sina.com.cn/'}


def get_json(url, params=None, timeout=15, headers=None):
    if params:
        url += ('&' if '?' in url else '?') + urlencode(params)
    req=Request(url, headers=headers or HEAD)
    with urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode('utf-8-sig'))


def num(v, default=0.0):
    try:
        if v is None or v=='-' or v=='': return default
        return float(v)
    except Exception: return default


def clamp(v,a,b): return max(a,min(b,v))


def sina_stocks():
    # [第1步：备用数据源] 新浪财经公开的沪深A股行情列表接口，在东财被限流/彻底失败时作为兜底。
    # 这是另一个独立的公开接口、独立的host，跟东财被限流互不关联，两边同时被限流的概率很低。
    rows=[]; page=1; pz=3000
    url='https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeDataSimple'
    while True:
        data=get_json(url,{'page':page,'num':pz,'sort':'symbol','asc':1,'node':'hs_a','symbol':'','_s_r_a':'init'},headers=SINA_HEAD)
        if not data: break
        rows.extend(data)
        if len(data) < pz: break
        page+=1
        if page>5: break
        time.sleep(.2)
    return rows


def fetch_a_universe():
    """全部沪深 A 股，返回 (统一格式的列表, 来源)。先用新浪，不行再用东方财富。
    以前东方财富在前，但它每页只给 100 条、对云服务器还常常拒绝，2026-12 最近 21 次都失败后才转到新浪。"""
    errors=[]
    for source,name in ((sina_universe,'sina-public'),(eastmoney_universe,'eastmoney-public-fallback')):
        try:
            rows=source()
            if len(rows)<3000: raise RuntimeError(f'有价格的只有 {len(rows)} 只（应有 3000 以上；开盘前没有价格）')
            return rows,name
        except Exception as e:
            errors.append(f'{name}: {e}')
    raise RuntimeError('A 股行情两个来源都失败：'+'；'.join(errors))


def sina_universe():
    return [{'code':str(r.get('symbol') or '')[-6:],'price':num(r.get('trade')),'pct_chg':num(r.get('changepercent')),'amount':num(r.get('amount'))} for r in sina_stocks() if num(r.get('trade'))>0]


def eastmoney_universe():
    rows,total,page=[],1,1
    while len(rows)<total and page<=80:      # 每页最多 100 条，按总数翻页
        d=(get_json('https://push2.eastmoney.com/api/qt/clist/get',{'pn':page,'pz':100,'po':1,'np':1,'ut':'bd1d9ddb04089700cf9c27f6f7426281','fltt':2,'invt':2,'fid':'f12',
            'fs':'m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23','fields':'f2,f3,f6,f12'}) or {}).get('data') or {}
        if not d.get('diff'): break
        rows+=d['diff']; total=int(d.get('total') or 0); page+=1; time.sleep(.15)
    return [{'code':str(r.get('f12') or ''),'price':num(r.get('f2')),'pct_chg':num(r.get('f3')),'amount':num(r.get('f6'))} for r in rows if num(r.get('f2'))>0]


def northbound_flow():
    # Eastmoney capital-flow endpoint; API shape can change, so fail soft.
    urls=[
      'https://push2.eastmoney.com/api/qt/kamt/get',
      'https://push2his.eastmoney.com/api/qt/kamt/get'
    ]
    params={'fields1':'f1,f2,f3,f4','fields2':'f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65'}
    for u in urls:
        try:
            d=get_json(u,params)
            x=(d or {}).get('data') or {}
            # Common fields: hsgt/s2n/s2n_total etc. Search numeric leaves for likely net-flow keys.
            for key in ('hk2sh','hk2sz','north','northbound','s2n','s2n_total','hsgt'):
                if key in x:
                    obj=x[key]
                    if isinstance(obj,dict):
                        for k in ('net','netInflow','f2','f52','f53'):
                            if k in obj: return num(obj[k])
                    if isinstance(obj,(int,float,str)): return num(obj)
        except Exception:
            pass
    return None


def board_fund_flow():
    # [新增] 东方财富行业板块资金流排行（公开接口，和northbound_flow同一个host）：
    # fs=m:90+t:2 是"行业板块"分类，按 f62（主力净流入-净额）降序取前几名。
    # 接口结构和northbound_flow一样存在变化风险，这里同样"失败就返回空列表"，
    # 不影响A股主评分（评分四项：量能/涨跌家数/涨跌停/封板率跟主线板块无关），
    # 只影响"今日主线板块"这个展示性字段。
    try:
        params={'pn':'1','pz':'5','po':'1','np':'1','fltt':'2','invt':'2','fid':'f62',
                'fs':'m:90+t:2','fields':'f12,f14,f3,f62'}
        d=get_json('https://push2.eastmoney.com/api/qt/clist/get', params, headers=HEAD)
        rows=((d or {}).get('data') or {}).get('diff') or []
        names=[]
        for r in rows:
            n=r.get('f14')
            if n: names.append(n)
        return names[:3]
    except Exception:
        return []


def mainline_streak(hist_runs, today_mainline, today_date):
    # [新增] 判断"今天这个主线板块，已经连续排第一多少个交易日"，用来推断所处阶段：
    # 1-2天=启动期（刚冒头，观察是否延续）；3-5天=主升期（趋势确立，跟随度较高）；
    # 6天以上=退潮观察期（持续时间已经偏长，提示注意资金是否开始撤离，而不是继续追高）。
    # 判定方式：从本地已积累的历史往回看，只要某天记录的mainline字段和今天一致就继续累计，
    # 中断（换了别的板块，或那天没有主线数据）就停止往回数。
    if not today_mainline:
        return {'mainlineStartDate': today_date, 'mainlineDays': 0, 'mainlineStage': ''}
    rank={'T+3h':3,'T+2.5h':2.5,'T+2h':2}
    by_date={}
    for r in (hist_runs or []):
        d=r.get('date')
        if not d or d==today_date: continue  # 排除"今天"自己，历史只看今天之前
        if d not in by_date or rank.get(r.get('slot'),0)>=rank.get(by_date[d].get('slot'),0):
            by_date[d]=r
    dates=sorted(by_date.keys())
    streak_start=today_date
    days=1  # 算上"今天"自己
    for d in reversed(dates):
        if by_date[d].get('mainline')==today_mainline:
            days+=1
            streak_start=d
        else:
            break
    stage='启动期' if days<=2 else ('主升期' if days<=5 else '退潮观察期')
    return {'mainlineStartDate': streak_start, 'mainlineDays': days, 'mainlineStage': stage}


def rolling_baseline(hist_runs, field, days=5):
    # [方案B新增] 用已经存好的历史快照，取最近N个交易日（每天只取一条最可信的：T+3h优先）的
    # 某个原始字段做算术平均，当作"正常水平"的基准——不需要额外接口，用的是同一份market-auto.json
    # 自己积累下来的历史。前几天数据不够时返回 None，调用方需要自行处理"暂时没有基准"的情况。
    rank={'T+3h':3,'T+2.5h':2.5,'T+2h':2}
    by_date={}
    for r in (hist_runs or []):
        d=r.get('date')
        if not d: continue
        if d not in by_date or rank.get(r.get('slot'),0)>=rank.get(by_date[d].get('slot'),0):
            by_date[d]=r
    dates=sorted(by_date.keys())[-days:]
    vals=[num(by_date[d].get(field),None) for d in dates]
    vals=[v for v in vals if v]
    return sum(vals)/len(vals) if vals else None


def a_trade_day():
    # 用上证指数自带的日期，节假日运行时也不会把旧价标成当天
    with urlopen(Request('https://hq.sinajs.cn/list=sh000001',headers=SINA_HEAD),timeout=15) as r:
        m=re.search(r'\d{4}-\d{2}-\d{2}', r.read().decode('gbk'))
    if not m: raise RuntimeError('没拿到 A 股交易日期')
    return m.group()


def a_funds():
    out={}
    for node in ('etf_hq_fund','lof_hq_fund'):
        rows=get_json('https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeDataSimple',
                      {'page':1,'num':3000,'sort':'symbol','asc':1,'node':node,'symbol':'','_s_r_a':'init'},headers=SINA_HEAD) or []
        out.update({str(r.get('symbol') or '')[-6:]:num(r.get('trade')) for r in rows})
    if len(out)<1000: raise RuntimeError(f'场内基金只返回 {len(out)} 只')
    return out


def a_bonus(since):
    # 送股、转增会改变股数；现金分红不管
    rows=[]; page=1
    while True:
        r=get_json('https://datacenter-web.eastmoney.com/api/data/v1/get',{
            'reportName':'RPT_SHAREBONUS_DET','columns':'SECURITY_CODE,EX_DIVIDEND_DATE,BONUS_IT_RATIO',
            'filter':f"(EX_DIVIDEND_DATE>='{since}')(BONUS_IT_RATIO>0)",'pageNumber':page,'pageSize':500,
            'sortColumns':'EX_DIVIDEND_DATE,SECURITY_CODE','sortTypes':'-1,1'}).get('result') or {}
        rows.extend(r.get('data') or [])
        if page>=int(r.get('pages') or 0): break
        page+=1
    if not rows: raise RuntimeError('送转数据为空')
    return rows


def build_a_prices(stocks, funds, bonus, day):
    px={r['code']:r['price'] for r in stocks if r.get('code')}
    px.update({k:v for k,v in funds.items() if v>0})
    splits={}
    for r in sorted(bonus,key=lambda r:r['EX_DIVIDEND_DATE']):
        d=r['EX_DIVIDEND_DATE'][:10]
        if d<=day and r['SECURITY_CODE'] in px:
            splits.setdefault(r['SECURITY_CODE'],[]).append([d,round(1+num(r['BONUS_IT_RATIO'])/10,6),1])
    return {'date':day,'px':dict(sorted(px.items())),'splits':dict(sorted(splits.items()))}


def save_a_prices(stocks, day):
    # 全市场通用名单，和持仓无关；内容没变就不重写，免得每天三次任务都产生提交
    with ThreadPoolExecutor(2) as ex:
        funds,bonus=ex.submit(a_funds),ex.submit(a_bonus,(datetime.now(timezone.utc)-timedelta(days=730)).strftime('%Y-%m-%d'))
        new=build_a_prices(stocks,funds.result(),bonus.result(),day)
    try:
        with open(PRICES_A,encoding='utf-8') as f: old=json.load(f)
    except Exception:
        old={}
    if all(old.get(k)==new[k] for k in new): return
    new['generated_at']=datetime.now(timezone.utc).isoformat(timespec='seconds')
    with open(PRICES_A+'.tmp','w',encoding='utf-8',newline='\n') as f: f.write(json.dumps(new,ensure_ascii=False,separators=(',',':'))+'\n')
    os.replace(PRICES_A+'.tmp',PRICES_A)


def a_heat(r):
    """A 股热度：成交量、涨跌家数、涨跌停三项，37.5 : 31.25 : 31.25，满分 100。

    以前还有一项“封板率”占 20 分，但两个行情来源都没有炸板数，它每天都是满分，
    等于给每天白加 20 分，2026-12-30 起不再计入，其余三项按原比例放大。
    """
    pairs=r['up']+r['down']
    ts=clamp((r['turnover']/max(r['baseline'] or r['turnover'],1)-.7)/.8*37.5,0,37.5)
    bs=clamp(((r['up']/pairs if pairs else .5)-.3)/.4*31.25,0,31.25)
    ls=clamp((r['limitup']-r['limitdown']+20)/100*31.25,0,31.25)
    return {'formula_version':3,'turnoverScore':round(ts),'breadthScore':round(bs),'limitScore':round(ls),'sealScore':0,'score':round(ts+bs+ls)}


def a_snapshot(now, hist_runs=None, universe=None, day=None):
    valid,source_used=universe or fetch_a_universe()
    day=day or now.strftime('%Y-%m-%d')
    up=sum(r['pct_chg']>0 for r in valid)
    down=sum(r['pct_chg']<0 for r in valid)
    turnover=sum(r['amount'] for r in valid)/1e8 # 亿元
    # Broad limit-up/down proxy. Exact ST/IPO rules vary; preserve raw counts as a transparent proxy.
    limitup=sum(r['pct_chg']>=9.8 for r in valid)
    limitdown=sum(r['pct_chg']<=-9.8 for r in valid)
    # Mainline proxy: strongest turnover/price sectors are not directly available from the stock list;
    # leave sectors empty rather than inventing classifications.
    # [方案B修复] 基准不再等于当天成交额自己（那样比值永远是1，分数恒定）。
    # 改用本地已经积累的最近5个交易日成交额均值；数据不够5天时，暂时退回"等于自己"
    # （比值=1，即中性分数），跟老版本行为一致，等自动化跑满5天后会自动切换成真实基准。
    baseline=rolling_baseline(hist_runs, 'turnover', days=5) or turnover
    north=northbound_flow()
    sectors=board_fund_flow()
    mainline=sectors[0] if sectors else ''
    streak=mainline_streak(hist_runs, mainline, day)
    heat=a_heat({'turnover':turnover,'baseline':baseline,'up':up,'down':down,'limitup':limitup,'limitdown':limitdown})
    # [方案B] 主力资金净流入(inflow)和连板梯队(ladder)目前没有零成本的真实数据源，
    # 不再打包进0-100总分（避免用假分数拉低整体评分可信度）——继续算出来仅作参考展示，
    # 不计入 score。想要更真实的分数，仍然可以在这两项手工核实后走手工录入路径。
    inflow_score_ref=0
    ladder_score_ref=0
    return {
      'source':source_used,'autoGenerated':True,'date':day,
      'slot':slot_for(now,'A',day),'captured_at':now.isoformat(timespec='seconds'),
      **heat,
      'inflowScoreRef':inflow_score_ref,'ladderScoreRef':ladder_score_ref,
      'turnover':round(turnover,2),'baseline':round(baseline,2),'inflow':0,'up':up,'down':down,
      'limitup':limitup,'limitdown':limitdown,'broken':0,'northbound':north,
      'mainline':mainline,'sectors':sectors,
      'mainlineStartDate':streak['mainlineStartDate'],'mainlineDays':streak['mainlineDays'],'mainlineStage':streak['mainlineStage']
    }


US_SECTOR_ETFS=[('XLK','科技'),('XLF','金融'),('XLE','能源'),('XLV','医疗保健'),('XLY','非必需消费'),
                ('XLP','必需消费'),('XLI','工业'),('XLB','原材料'),('XLU','公用事业'),('XLRE','房地产'),('XLC','通信服务')]


def yahoo_daily_change(symbol):
    # 取5天窗口而不是1天，是为了能拿到"昨收"来算涨跌幅——range=1d只有当天一根K线，算不出涨跌幅。
    d=get_json(f'https://query1.finance.yahoo.com/v8/finance/chart/{symbol}',{'range':'5d','interval':'1d'},headers={'User-Agent':UA})
    res=((d or {}).get('chart') or {}).get('result') or []
    if not res: return None
    q=res[0].get('indicators',{}).get('quote',[{}])[0]
    closes=[x for x in q.get('close',[]) if x is not None]
    if len(closes) < 2: return None
    prev,last=closes[-2],closes[-1]
    if not prev: return None
    return (last-prev)/prev*100


def us_sector_flow():
    # [第2步：美股主线板块] 美股没有像东财那样公开的全市场行业资金流接口，
    # 用SPDR 11个行业ETF(标普500官方行业分类的代表性ETF)当日涨跌幅做代理指标——
    # 涨幅最高的行业视为"今日主线"，这是行业内常见的简化替代做法（用价格表现代替资金流）。
    # 单个ETF抓取失败不影响其它；能比较的数量太少(<5个)时，视为数据不足，返回空列表而不是编造结果。
    perf=[]
    for sym,name in US_SECTOR_ETFS:
        try:
            chg=yahoo_daily_change(sym)
            if chg is not None: perf.append((name,chg))
        except Exception:
            pass
        time.sleep(.15)
    if len(perf) < 5:
        return []
    perf.sort(key=lambda x:x[1], reverse=True)
    return [p[0] for p in perf[:3]]


def us_series(symbol):
    # 近三个月的日线：{日期: (收盘, 成交量)}，外加行情接口里“当天”的成交量。
    # 日期是价格所属的交易日（纽约日期）：定时任务常晚几小时、跨过零点才跑，休市日也会跑，不能用运行当天的日期。
    d=get_json(f'https://query1.finance.yahoo.com/v8/finance/chart/{symbol}',{'range':'3mo','interval':'1d'},headers={'User-Agent':UA})
    res=((d or {}).get('chart') or {}).get('result') or []
    if not res: return {},None
    q=(res[0].get('indicators',{}).get('quote') or [{}])[0]
    days=[datetime.fromtimestamp(t,ZoneInfo('America/New_York')).strftime('%Y-%m-%d') for t in res[0].get('timestamp') or []]
    out={day:(c,num(v)) for day,c,v in zip(days,q.get('close') or [],q.get('volume') or []) if c is not None}
    return out,num((res[0].get('meta') or {}).get('regularMarketVolume')) or None


def us_heat(turnover, baseline, vix):
    # [方案B] 只用成交量（和前 5 个交易日比）和恐慌指数两项，40:60，满分 100。
    ts=clamp((turnover/baseline-.7)/.8*40,0,40); vs=clamp((30-vix)/18*60,0,60)
    return {'turnover':round(turnover),'baseline':round(baseline),'vix':vix,'turnoverScore':round(ts),'vixScore':round(vs),'score':round(clamp(ts+vs,0,100))}


def day_volume(series, day):
    """(当天成交量, 前 5 个交易日的均量)；数据不够时返回 (None, None)。"""
    before=[series[d][1] for d in sorted(series) if d<day and series[d][1]>0][-5:]
    if len(before)<5 or not series.get(day,(0,0))[1]: return None,None
    return series[day][1],sum(before)/5


def settled(series, day, live):
    """雅虎的标普成交量收盘后几小时内只有交易所那一部分（不到一半），半夜才补全。
    没补全时，日线最后一格和行情里的“当天成交量”是同一个数。"""
    return day!=max(series) or series[day][1]!=live


def in_session(now, series):
    """纽约时间 16 点前，而且已经有今天的日线：今天还没收盘。"""
    return bool(series) and max(series)==now.strftime('%Y-%m-%d') and now.hour<16


def fix_us_history(runs, sp, live, vix):
    """用补全后的成交量重算已经存下的每一天；不是交易日的记录（以前按运行日期记错的）去掉。"""
    out=[]
    for r in runs:
        day=r.get('date') or ''
        if sp and min(sp)<=day<=max(sp):
            if day not in sp: continue
            vol,base=day_volume(sp,day)
            if vol and day in vix and settled(sp,day,live):
                r={**{k:v for k,v in r.items() if k!='turnoverEst'},**us_heat(vol,base,vix[day][0])}
        out.append(r)
    return out


def fix_slots(runs):
    """跨过零点才跑的，以前按钟点错标成 T+2h；改回最后一档，同一天同一档只留最后一次。"""
    out={}
    for r in sorted(runs,key=lambda x:x.get('captured_at') or ''):
        if (r.get('captured_at') or '')[:10]>(r.get('date') or ''): r={**r,'slot':'T+3h'}
        out[r.get('date'),r.get('slot')]=r
    return sorted(out.values(),key=lambda x:x.get('captured_at') or '')


def us_snapshot(now, hist_runs, sp_days, sp_live, vix_days):
    # Public Yahoo endpoints provide robust index/VIX snapshots without credentials.
    # 缺了就报错重试，不用默认值凑一条“看起来正常”的假记录。
    if not sp_days: raise RuntimeError('Yahoo 没给标普 500 日线')
    day=max(sp_days)
    if day not in vix_days: raise RuntimeError('Yahoo 没给 %s 的恐慌指数'%day)
    vix=vix_days[day][0]
    hist_runs=[x for x in hist_runs or [] if (x.get('date') or '')<=day]
    # Without a stable public full-US breadth endpoint, do not fabricate up/down/new-high/new-low.
    up=down=0; newhigh=newlow=0
    # 均量直接取自日线，不用自己存过的快照：快照里常是没补全的成交量，会把均量拉低、把分数推高。
    turnover,baseline=day_volume(sp_days,day)
    if turnover is None: raise RuntimeError('标普 500 的日线成交量不全，今天的热度先不算')
    guess=not settled(sp_days,day,sp_live)
    if guess:   # 先按 SPY 的放量倍数估，下一次运行时会用补全后的数重算
        vol,base=day_volume(us_series('SPY')[0],day)
        if vol is None: raise RuntimeError('标普 500 成交量还没补全，SPY 也没取到，今天的热度先不算')
        turnover=baseline*vol/base
    heat=us_heat(turnover,baseline,vix)
    if guess: heat['turnoverEst']=True
    # capex/breadth/highlow/credit/curve 没有零成本的真实数据源，不计入总分，仅作参考展示
    capex=0; credit=4; curve=0
    # [第2步：美股主线板块] 跟A股用同一套"连续几天排第一"的阶段判定逻辑(mainline_streak)。
    sectors=us_sector_flow()
    mainline=sectors[0] if sectors else ''
    streak=mainline_streak(hist_runs, mainline, day)
    return {
      'source':'yahoo-public','autoGenerated':True,'date':day,'slot':slot_for(now,'US',day),'captured_at':now.isoformat(timespec='seconds'),
      'formula_version':2,**heat,
      'capexScoreRef':0,'breadthScoreRef':0,'highlowScoreRef':0,'creditScoreRef':0,'curveScoreRef':0,
      'capex':capex,'up':up,'down':down,'newhigh':newhigh,'newlow':newlow,'credit':credit,'curve':curve,
      'mainline':mainline,'sectors':sectors,
      'mainlineStartDate':streak['mainlineStartDate'],'mainlineDays':streak['mainlineDays'],'mainlineStage':streak['mainlineStage']
    }


def slot_for(dt, market, day=None):
    # Market-local slots: A-share close 15:00 Asia/Shanghai; US close 16:00 America/New_York.
    # 定时任务常晚几小时、跨过零点才跑：比交易日晚一天以上的，算最后一档，不能因为钟点小就当成 T+2h。
    if day and dt.strftime('%Y-%m-%d')>day: return 'T+3h'
    h=dt.hour + dt.minute/60
    if market=='A':
        if h<17.25: return 'T+2h'
        if h<17.75: return 'T+2.5h'
        return 'T+3h'
    if h<18.25: return 'T+2h'
    if h<18.75: return 'T+2.5h'
    return 'T+3h'


def update_market(existing, market, run):
    bucket=existing.setdefault('markets',{}).setdefault(market,{'latest':None,'runs':[]})
    runs=bucket.get('runs') or []
    runs=[x for x in runs if not (x.get('date')==run.get('date') and x.get('slot')==run.get('slot'))]
    runs.append(run)
    runs.sort(key=lambda x:x.get('captured_at',''))
    # Retain latest 20 distinct trading dates, as the UI expects a compact history window.
    keep_dates=[]
    for x in reversed(runs):
        d=x.get('date')
        if d and d not in keep_dates: keep_dates.append(d)
        if len(keep_dates)>=20: break
    keep=set(keep_dates)
    runs=[x for x in runs if x.get('date') in keep]
    bucket['runs']=runs
    bucket['latest']=runs[-1] if runs else None


def main():
    parser=argparse.ArgumentParser(description='Fetch one market snapshot')
    parser.add_argument('--market', choices=['A','US','ALL'], default='ALL')
    args=parser.parse_args()
    now_utc=datetime.now(timezone.utc)
    now_a=now_utc.astimezone(ZoneInfo('Asia/Shanghai'))
    now_us=now_utc.astimezone(ZoneInfo('America/New_York'))
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    try:
        with open(OUT,'r',encoding='utf-8') as f: data=json.load(f)
    except Exception:
        data={'schema_version':1,'generated_at':None,'markets':{'A':{'latest':None,'runs':[]},'US':{'latest':None,'runs':[]}}}
    data['schema_version']=1
    data['generated_at']=now_utc.isoformat(timespec='seconds')
    # [P2修复] fetch_errors 按市场分别保存，不再是一个被整体覆盖的共享数组。
    # 原因：A股和美股是两个独立的 GitHub Actions job、分别调用本脚本（--market A / --market US），
    # 旧写法每次都用 data['fetch_errors']=本次的errors 整体覆盖，导致后运行的那个市场
    # 哪怕自己完全成功（errors=[]），也会把另一个市场刚记录下的失败信息一起抹掉，
    # 前端因此完全看不到"某个市场其实抓取失败了"这个事实。
    prev_errors = data.get('fetch_errors')
    if not isinstance(prev_errors, dict):
        prev_errors = {}  # 兼容旧schema（数组形式）：直接丢弃，从这次运行开始改用按市场记录
    errors_by_market = {}
    if args.market in ('A','ALL'):
        errors_by_market['A']=[]
        try:
            universe=fetch_a_universe(); day=None
            try:
                day=a_trade_day()
                save_a_prices(universe[0],day)
            except Exception as e: errors_by_market['A'].append('A 股收盘价: '+str(e))
            runs=data['markets']['A']['runs']=[{**r,**a_heat(r)} if r.get('formula_version')==2 else r for r in fix_slots(data['markets']['A'].get('runs') or [])]
            if day: # 凌晨或节假日手动运行过的，会留下日期晚于真实交易日的记录
                runs=data['markets']['A']['runs']=[x for x in runs if (x.get('date') or '')<=day]
            update_market(data,'A',a_snapshot(now_a, runs, universe, day))
        except Exception as e:
            errors_by_market['A'].append('A: '+str(e))
    if args.market in ('US','ALL'):
        try:
            (sp_days,sp_live),(vix_days,_)=us_series('^GSPC'),us_series('^VIX')
            runs=fix_slots(fix_us_history(data['markets']['US'].get('runs') or [], sp_days, sp_live, vix_days))
            if in_session(now_us, sp_days): # 盘中手动补跑：今天还没收盘，只重算以前的，不写半天的数据
                data['markets']['US'].update(runs=runs, latest=runs[-1] if runs else None)
            else:
                run=us_snapshot(now_us, runs, sp_days, sp_live, vix_days)
                data['markets']['US']['runs']=[x for x in runs if (x.get('date') or '')<=run['date']] # 同 A 股：去掉日期晚于真实交易日的记录
                update_market(data,'US',run)
            errors_by_market['US']=[]
        except Exception as e:
            errors_by_market['US']=['US: '+str(e)]
    merged_errors = dict(prev_errors)
    merged_errors.update(errors_by_market)
    data['fetch_errors']=merged_errors
    all_errors = [e for lst in errors_by_market.values() for e in lst]
    tmp=OUT+'.tmp'
    with open(tmp,'w',encoding='utf-8') as f: json.dump(data,f,ensure_ascii=False,indent=2)
    os.replace(tmp,OUT)
    print(json.dumps({'output':OUT,'generated_at':data['generated_at'],'errors':all_errors,'fetch_errors':merged_errors,'A_runs':len(data['markets']['A']['runs']),'US_runs':len(data['markets']['US']['runs'])},ensure_ascii=False))
    return 0 if not all_errors else 2

if __name__=='__main__': sys.exit(main())
