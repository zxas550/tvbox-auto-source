#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每日 CMS 接口体检：读 site/tvbox_child.json，逐个探活，写 site/health.json。

判定标准（与 App 内 SourceManager 一致）：
  ac=list 返回 JSON 且 class 非空  →  接口活着
  再真搜一次（默认"庆余年"）有结果  →  能出片

用法：
  python3 check_cms.py
  python3 check_cms.py --kw 庆余年 --json site/tvbox_child.json
"""
import json, re, sys, time, argparse, urllib.request, urllib.parse
import concurrent.futures as cf

UA = "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"


def get(u, timeout=9):
    r = urllib.request.Request(u, headers={"User-Agent": UA})
    with urllib.request.urlopen(r, timeout=timeout) as f:
        return f.read(300000)


def count_classes(txt):
    t = txt.strip()
    if t.startswith('{'):
        i = t.find('"class"')
        if i < 0:
            return 0
        lb, rb = t.find('[', i), t.find(']', t.find('[', i))
        if lb < 0 or rb < 0:
            return 0
        return t[lb:rb].count('{')
    return 0


def count_list(txt):
    i = txt.find('"list"')
    if i < 0:
        return 0
    lb = txt.find('[', i)
    if lb < 0:
        return 0
    depth, start = 0, lb
    for j in range(lb, len(txt)):
        if txt[j] == '[':
            depth += 1
        elif txt[j] == ']':
            depth -= 1
            if depth == 0:
                inner = txt[start + 1:j]
                return inner.count('{')
    return 0


def probe(site, kw):
    api = site.get('api', '')
    if not api.startswith('http'):
        return {'key': site.get('key'), 'name': site.get('name'), 'api': api,
                'ok': False, 'why': 'spider/非http'}
    base = api.split('?')[0]
    if not base.endswith('/'):
        base += '/'
    t0 = time.time()
    try:
        j = get(base + '?ac=list')
        n = count_classes(j.decode('utf-8', 'ignore'))
        if n == 0:
            return {'key': site.get('key'), 'name': site.get('name'), 'api': api,
                    'ok': False, 'why': '无分类', 'ms': int((time.time() - t0) * 1000)}
        hits = 0
        if kw:
            d = get(base + '?ac=detail&wd=' + urllib.parse.quote(kw))
            hits = count_list(d.decode('utf-8', 'ignore'))
        return {'key': site.get('key'), 'name': site.get('name'), 'api': api,
                'ok': hits > 0 or not kw, 'classes': n, 'hits': hits,
                'ms': int((time.time() - t0) * 1000), 'why': '' if hits else '搜不到片'}
    except Exception as e:
        return {'key': site.get('key'), 'name': site.get('name'), 'api': api,
                'ok': False, 'why': type(e).__name__, 'ms': int((time.time() - t0) * 1000)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--json', default='site/tvbox_child.json')
    ap.add_argument('--kw', default='庆余年')
    ap.add_argument('--out', default='site/health.json')
    a = ap.parse_args()
    cfg = json.load(open(a.json, encoding='utf-8'))
    sites = cfg.get('sites', [])
    print(f"体检 {len(sites)} 个源，探测词「{a.kw}」")
    with cf.ThreadPoolExecutor(8) as ex:
        res = list(ex.map(lambda s: probe(s, a.kw), sites))
    alive = [r for r in res if r['ok']]
    for r in sorted(res, key=lambda x: (not x['ok'], x.get('ms', 9999))):
        print(f"  {'✓' if r['ok'] else '×'} {r['name'][:10]:<10} 类{r.get('classes','-'):<4} 搜{r.get('hits','-'):<3} {r.get('ms','-')}ms {r.get('why','')}")
    json.dump({'ts': int(time.time()), 'kw': a.kw, 'total': len(sites),
               'alive': len(alive), 'sites': res},
              open(a.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(f"\n可用 {len(alive)}/{len(sites)}，明细写 {a.out}")


if __name__ == '__main__':
    main()
