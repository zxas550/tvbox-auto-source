#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每日直播源复验：原地剔除失效源，输出报告。

用法：
  python3 recheck_live.py                     # 复验 site/live.m3u 和 live-main.m3u
  python3 recheck_live.py --limit 60          # 只验前 60 条（调试用）
  python3 recheck_live.py --file site/x.m3u

判定：m3u8 必须列表 200 且能真拉到首个分片（>=1KB）；直链必须返回 >=2KB 数据。
"""
import asyncio, aiohttp, re, sys, os, time, json, argparse

UA = "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"
H = {"User-Agent": UA}
_sem = {}


def host_sem(u, n=8):
    h = re.sub(r'^[a-z]+://', '', u).split('/')[0]
    if h not in _sem:
        _sem[h] = asyncio.Semaphore(n)
    return _sem[h]


async def ok_one(s, u, timeout=9):
    t0 = time.time()
    try:
        async with host_sem(u):
            async with s.get(u, headers=H, timeout=aiohttp.ClientTimeout(total=timeout)) as r:
                if r.status not in (200, 206):
                    return None
                body = await r.content.read(65536)
        if b'#EXTM3U' in body:
            seg = next((l.strip() for l in body.decode('utf-8', 'ignore').splitlines()
                        if l.strip() and not l.startswith('#')), None)
            if not seg:
                return None
            if not seg.startswith('http'):
                root = re.match(r'(https?://[^/]+)', u).group(1)
                seg = (root + seg) if seg.startswith('/') else (u.rsplit('/', 1)[0] + '/' + seg)
            async with host_sem(seg):
                async with s.get(seg, headers={**H, 'Range': 'bytes=0-98303'},
                                 timeout=aiohttp.ClientTimeout(total=timeout)) as r2:
                    b2 = await r2.content.read(98304)
                    if r2.status in (200, 206) and len(b2) >= 1000:
                        return int((time.time() - t0) * 1000)
            return None
        if len(body) >= 2000:
            return int((time.time() - t0) * 1000)
    except Exception:
        return None
    return None


def parse(path):
    items, cur = [], None
    for line in open(path, encoding='utf-8', errors='ignore'):
        line = line.strip()
        if line.startswith('#EXTINF'):
            cur = line
        elif line and not line.startswith('#') and cur:
            items.append((cur, line))
            cur = None
    return items


async def check_file(session, path, limit=None):
    items = parse(path)
    if limit:
        items = items[:limit]
    t0 = time.time()
    alive = []
    for i in range(0, len(items), 300):
        batch = items[i:i + 300]
        res = await asyncio.gather(*[ok_one(session, u) for _, u in batch])
        for (meta, u), r in zip(batch, res):
            if r:
                alive.append((meta, u, r))
        await asyncio.sleep(1)
    dead = len(items) - len(alive)
    print(f"  {path}: 原 {len(items)} -> 活 {len(alive)} 死 {dead} 用时 {int(time.time()-t0)}s", flush=True)
    return items, alive


def write_m3u(path, pairs):
    with open(path, 'w', encoding='utf-8') as f:
        f.write('#EXTM3U\n')
        for meta, u in pairs:
            f.write(meta + '\n' + u + '\n')


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--file', action='append', default=None)
    ap.add_argument('--limit', type=int, default=0)
    a = ap.parse_args()
    files = a.file or ['site/live.m3u', 'site/live-main.m3u']
    conn = aiohttp.TCPConnector(limit=150, ttl_dns_cache=300)
    report = {}
    async with aiohttp.ClientSession(connector=conn) as s:
        for f in files:
            if not os.path.exists(f):
                print(f"  跳过（不存在）{f}")
                continue
            items, alive = await check_file(s, f, a.limit or None)
            if alive:
                pairs = [(m, u) for m, u, _ in alive]
                write_m3u(f, pairs)
            report[f] = {'before': len(items), 'after': len(alive)}
    open('live_health.json', 'w', encoding='utf-8').write(
        json.dumps({'ts': int(time.time()), 'files': report}, ensure_ascii=False, indent=1))
    print('报告已写 live_health.json')


if __name__ == '__main__':
    asyncio.run(main())
