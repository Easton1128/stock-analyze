#!/usr/bin/env python3
"""记录每个市场最近一次成功取数的时间；连续失败 3 次（等于当天三次都没成）才发一封中文邮件，恢复后重新计数。

    python health.py --job US --fetch success --opportunity failure
"""
import argparse, json, os
from datetime import date, datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, 'data', 'health.json')
NAMES = {'US': '美股和市场总览', 'A': 'A 股行情'}
LIMIT, KEEP_DAYS, OLD_DAYS = 3, 100, 4


def load():
    try:
        with open(OUT, encoding='utf-8') as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def record(health, job, ok, why, now):
    """更新这个市场的状态，返回要发的 (标题, 正文) 或 None。"""
    h = health.setdefault(job, {'fails': 0, 'days': []})
    if ok:
        h.update(ok=now.isoformat(timespec='seconds'), fails=0, why='')
        return None
    h.update(fails=h['fails'] + 1, why=why)
    if h['fails'] != LIMIT:
        return None
    cut = (now.date() - timedelta(days=KEEP_DAYS)).isoformat()
    h['days'] = [d for d in h['days'] if d >= cut] + [now.date().isoformat()]
    return ('数据没更新：%s' % NAMES[job],
            '%s连续 %d 次没取全。上次完全正常：%s。\n\n原因：%s\n\n现在不用你做什么，程序每个交易日会继续重试，恢复前不会再发。页面上没取到的部分是旧数据，先别按它判断。'
            '\n\n如果几天后还没恢复，把这封邮件发给 Claude。' % (NAMES[job], LIMIT, (h.get('ok') or '还没有记录')[:10], why))


def summary(health, today):
    """月检邮件里的一段：系统还在不在正常工作。"""
    out, month = [], (today - timedelta(days=31)).isoformat()
    for job, name in NAMES.items():
        h = health.get(job) or {}
        if not h.get('ok'):
            out.append('- ⚠️ %s：还没有成功记录。' % name)
            continue
        day, bad = h['ok'][:10], sum(d >= month for d in h.get('days', []))
        late = (today - date.fromisoformat(day)).days
        out.append('- %s%s：%s%s。' % ('⚠️ ' if late > OLD_DAYS else '', name, '已经 %d 天没有完整更新，先别按评分判断（最后一次 %s）' % (late, day) if late > OLD_DAYS else '正常，更新到 %s' % day,
                                      '，近一个月有 %d 天没取全' % bad if bad else ''))
    return '系统状态：\n' + '\n'.join(out)


def reasons(job):
    """从两个数据文件里读出这次的报错。"""
    out = []
    for name, pick in (('market-auto.json', lambda d: (d.get('fetch_errors') or {}).get(job)), ('opportunity.json', lambda d: d.get('errors') if job == 'US' else None)):
        try:
            with open(os.path.join(ROOT, 'data', name), encoding='utf-8') as f:
                out += pick(json.load(f)) or []
        except (OSError, ValueError):
            out.append(name + ' 读不出来')
    return '；'.join(str(x)[:160] for x in out[:4]) or '脚本中途停了，没有留下报错'


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--job', choices=list(NAMES), required=True)
    p.add_argument('--fetch', default='success')
    p.add_argument('--opportunity', default='success')
    a = p.parse_args()
    ok, health = a.fetch == a.opportunity == 'success', load()
    why = '' if ok else reasons(a.job)
    mail = record(health, a.job, ok, why, datetime.now(timezone.utc))
    if why:
        print('::warning::%s没取全（第 %d 次）：%s' % (NAMES[a.job], health[a.job]['fails'], why))
    if mail and os.environ.get('GITHUB_TOKEN'):
        import opportunity_fetch as o
        try:
            o.send_issue(*mail)
        except Exception as e:
            health[a.job]['fails'] -= 1     # 没发出去，下次再发
            health[a.job]['days'].pop()
            print('::warning::邮件没发出去：%s' % e)
    with open(OUT + '.tmp', 'w', encoding='utf-8', newline='\n') as f:
        json.dump(health, f, ensure_ascii=False, indent=1)
    os.replace(OUT + '.tmp', OUT)


if __name__ == '__main__':
    main()
