#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把芒果官方片单落到"能播的片源"上：
芒果给内容（封面/集数/官方标签/更新时间），我们的采集站给片源。

产出 out/mgtv_matched.json
"""
import json, os, re, time, urllib.parse
from concurrent.futures import ThreadPoolExecutor
import requests
requests.packages.urllib3.disable_warnings()

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "out")
UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 9; TV)"}

SITES = {
    "量子": "https://lzizy1.com/api.php/provide/vod/",
    "火狐": "https://hhzyapi.com/api.php/provide/vod/",
    "创享": "https://ys.cxkjg.cn/api/provide/vod/",
}

M3U8_PAT = [
    r'var\s+main\s*=\s*["\']([^"\']+\.m3u8[^"\']*)["\']',
    r'const\s+vid\s*=\s*["\']([^"\']+\.m3u8[^"\']*)["\']',
    r'["\']((?:https?:)?//[^"\']+\.m3u8[^"\']*)["\']',
    r'["\'](/[^"\']+\.m3u8[^"\']*)["\']',
]


def norm(s):
    s = re.sub(r"[（(【\[].*?[）)】\]]", "", s or "")
    s = re.sub(r"第[0-9一二三四五六七八九十百]+季", "", s)
    s = re.sub(r"\s*(19|20)\d{2}$", "", s)      # 去掉尾部年份
    s = re.sub(r"[·:：\-—_!！?？,，.。'\"“”～~ ]", "", s)
    return s.lower()


def search(api, title):
    try:
        r = requests.get(f"{api}?ac=videolist&wd={urllib.parse.quote(title)}&pg=1",
                         headers=UA, timeout=10, verify=False)
        if r.status_code != 200:
            return []
        return (r.json() or {}).get("list") or []
    except Exception:
        return []


def playable(u):
    try:
        g = requests.get(u, headers=UA, timeout=8, verify=False, stream=True)
        if g.status_code != 200:
            return False
        b = g.raw.read(160, decode_content=True)
        if b"#EXTM3U" in b:
            return True
        h = requests.get(u, headers=UA, timeout=8, verify=False).text
        for p in M3U8_PAT:
            for m in re.findall(p, h)[:2]:
                u2 = urllib.parse.urljoin(u, m)
                try:
                    g2 = requests.get(u2, headers=UA, timeout=8, verify=False, stream=True)
                    if g2.status_code == 200 and b"#EXTM3U" in g2.raw.read(160, decode_content=True):
                        return True
                except Exception:
                    continue
        return False
    except Exception:
        return False


def match_one(item):
    key = norm(item["title"])
    if not key or len(key) < 2:
        return item
    refs = []
    for sname, api in SITES.items():
        for it in search(api, item["title"])[:8]:
            nv = norm(it.get("vod_name", ""))
            if not nv:
                continue
            if nv == key or key in nv or (len(nv) >= 3 and nv in key):
                refs.append({"site": sname, "id": str(it.get("vod_id")), "name": it.get("vod_name", ""),
                             "pic": it.get("vod_pic", ""), "note": it.get("vod_remarks", ""),
                             "ep": (it.get("vod_play_url") or "").count("#") + 1,
                             "epu": (it.get("vod_play_url") or "").split("#")[0].split("$")[-1]})
                break
        if refs:
            break
    if not refs:
        item["playable"] = False
        item["refs"] = []
        return item
    # 验证首个能播的源
    ok = False
    for r in refs:
        if r["epu"].startswith("http") and playable(r["epu"]):
            r["ok"] = True
            ok = True
            item["best"] = r
            break
        r["ok"] = False
    item["refs"] = refs
    item["playable"] = ok
    item["cover"] = item["cover"] or (item.get("best") or {}).get("pic", "")
    return item


def main():
    d = json.load(open(os.path.join(OUT, "mgtv_kids.json"), encoding="utf-8"))
    items = d["items"]
    # 优先级：少儿全量 + 教育取播放量前 300
    kid = sorted([i for i in items if i["channel"] == "少儿"], key=lambda x: -x["views"])[:420]
    edu = sorted([i for i in items if i["channel"] == "教育"], key=lambda x: -x["views"])[:160]
    targets = kid + edu
    print(f"待匹配 {len(targets)} 部（少儿 {len(kid)} + 教育 {len(edu)}）")
    t0 = time.time()
    done = []
    with ThreadPoolExecutor(max_workers=10) as ex:
        for n, r in enumerate(ex.map(match_one, targets), 1):
            done.append(r)
            if n % 100 == 0:
                ok = sum(1 for x in done if x.get("playable"))
                print(f"  {n}/{len(targets)} · 已可播 {ok} · {int(time.time()-t0)}s")
    ok = [i for i in done if i.get("playable")]
    no = [i for i in done if not i.get("playable")]
    json.dump({"updated": time.strftime("%Y-%m-%d %H:%M"), "total": len(done),
               "playable": len(ok), "items": done, "mango_only": no},
              open(os.path.join(OUT, "mgtv_matched.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print(f"\n匹配结果：可播 {len(ok)} / {len(done)}（{len(ok)/len(done)*100:.0f}%）")
    from collections import Counter
    print("可播题材:", Counter(t for i in ok for t in i["tags"]).most_common(10))
    print("\n可播样例：")
    for i in ok[:14]:
        print(f'  {i["upd"][:10]} {i["title"][:26]:<28} {i.get("best",{}).get("site","")} {i["updateInfo"][:10]}')
    print("\n芒果独有（站里没有，需解析）：前 10")
    for i in no[:10]:
        print(f'  {i["title"][:30]}')


if __name__ == "__main__":
    main()
