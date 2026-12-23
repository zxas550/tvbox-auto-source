#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
儿童池维护：境内源优先排序 + 境内站自动补源（不删源）。

2026-12-23 实测依据（重要，勿凭印象改）：
  · 池内 2551 条播放地址，按播放域名 DoH 解析后 IP 归属：
      美国 1078(42%)、德国 380(14%)、BVI 265(10%)、荷兰 65(2%)，
      中国大陆 754(29%)，全部落在山东联通 119.167.237.35。
  · 逐个核实「播放域名」归属后，真正境内的补源站只有：
      金鹰(k8, jinyingzy.com)    → hd.kuktxu.com（山东联通）
      金鹰新(k13, jyzyapi.com)   → hd.kuktxu.com（同片库，补源 0）
      红牛(k14, hongniuzy2.com)  → hn.bfvvs.com（山东联通）
      红牛C(k29, hongniuzy3.com) → hn.bfvvs.com（山东联通，实测 0.089s 最快）
      360新(k20, 360zyzz.com)    → vod1.maowushi.com（四川电信，仅部分片源）
    虎牙 1080p.huyall.com 实测为美国 CNServer，不算境内；
    速播/最大/爆点/天堂/非凡TV/量子/魔都/无尽 播放域名全在境外。
  · 盒子装在福建移动宽带，国际出口差，境外源大量转圈 → 境内源优先，
    并给缺境内源的片按片名补境内站。
  · 手机版另有 9 个站能搜到儿童内容（暴风B/最大B/速播B/大象/优酷/非凡C/豪华/量子C/红牛C），
    已全部并入 App 站点表 k21-k29；但除红牛C 外播放域名都在境外，不参与境内补源。
"""
import base64, collections, gzip, json, os, re, threading, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

POOL = "kid_pool/kid_pool_tv.json"
PATCH = "kid_pool/refill_patch.b64"
UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 9)"}

DOMESTIC = {"金鹰", "金鹰新", "红牛", "红牛C", "360新", "虎牙"}
QUALITY = {
    "金鹰": 100, "金鹰新": 100, "红牛": 100, "红牛C": 100, "360新": 100, "虎牙": 95,
    "量子": 60, "魔都": 55, "火狐": 50, "光速": 50,
    "无尽": 45, "艾旦": 40, "创享": 35, "非凡": 30, "魔都2": 25,
}
APIS = {
    "金鹰": "https://jinyingzy.com/api.php/provide/vod/",
    "红牛": "https://www.hongniuzy2.com/api.php/provide/vod/",
    "红牛C": "https://www.hongniuzy3.com/api.php/provide/vod/",
    "360新": "https://360zyzz.com/api.php/provide/vod/",
}
# 只收指定播放域名的地址：360 新站只有 maowushi 在境内；红牛C 只要 bfvvs（境内）
ONLY_HOST = {"360新": "maowushi", "红牛C": "bfvvs"}


def norm(s):
    s = (s or "").strip()
    s = re.sub(r"[（(][^）)]*[）)]", "", s)
    s = re.sub(r"第[\d一二三四五六七八九十]+[季部集]", "", s)
    s = re.sub(r"(Season|SEASON)\s*\d+", "", s)
    return re.sub(r"\s+", "", s).lower()


def search(site, title):
    try:
        u = APIS[site] + "?ac=videolist&wd=" + urllib.parse.quote(title)
        r = urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=12)
        return json.loads(r.read().decode("utf-8", "ignore")).get("list") or []
    except Exception:
        return []


def build_ref(site, vod, title):
    pu = vod.get("vod_play_url") or ""
    want = ONLY_HOST.get(site)
    first = None
    eps = 0
    for part in pu.split("#"):
        if "$" in part:
            _n, url = part.split("$", 1)
            eps += 1
            if not url.startswith("http"):
                continue
            if want and want not in url:
                continue
            if first is None:
                first = url
    if not first:
        return None
    return {"site": site, "id": str(vod.get("vod_id")), "name": vod.get("vod_name") or title,
            "pic": vod.get("vod_pic") or "", "note": vod.get("vod_remarks") or "",
            "ep": eps, "epu": first}


def load_patch():
    if not os.path.exists(PATCH):
        return {}
    try:
        raw = gzip.decompress(base64.b64decode(open(PATCH, "rb").read().replace(b"\n", b"").strip()))
        return json.loads(raw.decode("utf-8"))
    except Exception as e:
        print("[patch] 读取失败", e)
        return {}


def refill(items, limit_minutes=15):
    lock = threading.Lock()
    stat = collections.Counter()
    todo = [it for it in items
            if not ({r.get("site") for r in (it.get("refs") or [])} & DOMESTIC)]
    print(f"[refill] 缺境内源 {len(todo)} 部")
    started = time.time()

    def work(it):
        if time.time() - started > limit_minutes * 60:
            return
        t = it.get("title") or ""
        nt = norm(t)
        if not nt:
            return
        added = 0
        for site in ("金鹰", "红牛", "红牛C", "360新"):
            lst = search(site, t)
            if not lst:
                continue
            best = None
            for v in lst:
                if norm(v.get("vod_name")) == nt:
                    best = v
                    break
            if best is None:
                for v in lst:
                    vn = norm(v.get("vod_name"))
                    if vn and (nt in vn or vn in nt) and abs(len(vn) - len(nt)) <= 2:
                        best = v
                        break
            if not best:
                continue
            ref = build_ref(site, best, t)
            if not ref:
                continue
            with lock:
                have = {(r.get("site"), str(r.get("id"))) for r in it.get("refs") or []}
                if (ref["site"], ref["id"]) not in have:
                    it["refs"] = (it.get("refs") or []) + [ref]
                    it["sites"] = len(it["refs"])
                    added += 1
        if added:
            with lock:
                stat["补到部数"] += 1
                stat["新增源"] += added

    with ThreadPoolExecutor(max_workers=10) as ex:
        list(ex.map(work, todo))
    left = len([it for it in items
                if not ({r.get("site") for r in (it.get("refs") or [])} & DOMESTIC)])
    print(f"[refill] {dict(stat)} 剩余无境内源 {left} 部")


def main():
    p = POOL if os.path.exists(POOL) else "kid_pool_tv.json"
    if not os.path.exists(p):
        print(f"[skip] 没找到池子 {p}")
        return 0
    d = json.load(open(p, encoding="utf-8"))
    items = d.get("items") or []
    print(f"[in] {p} {len(items)} 部 updated={d.get('updated')}")

    patch = load_patch()
    merged = 0
    for it in items:
        add = patch.get(it.get("title"))
        if not add:
            continue
        have = {(r.get("site"), str(r.get("id"))) for r in it.get("refs") or []}
        for r in add:
            k = (r.get("site"), str(r.get("id")))
            if k not in have:
                it["refs"] = (it.get("refs") or []) + [r]
                have.add(k)
                merged += 1
    if merged:
        print(f"[patch] 合并补丁 {merged} 条")
        for it in items:
            it["sites"] = len(it.get("refs") or [])

    if os.environ.get("REFILL", "1") == "1":
        refill(items)

    for it in items:
        refs = it.get("refs") or []
        refs.sort(key=lambda r: (-QUALITY.get(r.get("site"), 50), -(r.get("ep") or 0)))
        it["refs"] = refs
        it["sites"] = len(refs)

    d["updated"] = time.strftime("%Y-%m-%d %H:%M")
    out = json.dumps(d, ensure_ascii=False, separators=(",", ":"))
    os.makedirs("kid_pool", exist_ok=True)
    open(POOL, "w", encoding="utf-8").write(out)

    c = collections.Counter((it.get("refs") or [{}])[0].get("site") for it in items)
    dom = sum(1 for it in items if {r.get("site") for r in it.get("refs") or []} & DOMESTIC)
    print(f"[out] {len(items)} 部 {len(out.encode())} 字节")
    print(f"[stat] 有境内源 {dom}/{len(items)} ({dom*100//max(1,len(items))}%) 首源 {dict(c.most_common())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
