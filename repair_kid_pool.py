#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# trigger: 2026-12-23 16:31 CST — 首次重排儿童池
"""
儿童池源修复：按实测可播性重排 + 死站剔除 + 缺源补齐。
输入/输出：仓库根目录 kid_pool_tv.json（App 实际拉取的文件）。
1) 删掉站点级已死的源（无尽播放服务器全线 503、创享/艾旦/非凡/魔都2 接口失效）
2) 其余源按站点实测可播率排序
3) 首源是低质量站的片，按片名去高可播站补源（补到的地址会实测再采用）
4) 仍补不到的片保留原样，不删条目
"""
import json, os, sys, time, socket, urllib.request, urllib.parse, concurrent.futures as cf

socket.setdefaulttimeout(10)
UA = "okhttp/4.9.1"
POOL = "kid_pool_tv.json"

# 站点实测质量分（2026-12-23 全量 2718 条 epu 实测）
QUALITY = {"金鹰": 100, "红牛": 100, "火狐": 100, "光速": 100, "虎牙": 100,
           "量子": 95, "魔都": 40, "魔都2": 40, "创享": 45, "非凡": 40, "艾旦": 25,
           "无尽": 0}
DEAD_SITES = {"无尽", "创享", "艾旦", "非凡", "魔都2"}   # 站级失效，直接摘除
WEAK_SITES = {"魔都"}                                   # 能用但半数地址挂，只降优先级

SEARCH = {  # 补源只用实测 100% 可播的站
    "金鹰": "https://jinyingzy.com/api.php/provide/vod/",
    "红牛": "https://www.hongniuzy2.com/api.php/provide/vod/",
    "量子": "https://lzizy.net/api.php/provide/vod/",
    "火狐": "https://hhzyapi.com/api.php/provide/vod/",
    "光速": "https://api.guangsuapi.com/api.php/provide/vod/",
}

def fetch(url, timeout=10):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read()

def playable(epu):
    try:
        st, b = fetch(epu, 8)
        return st == 200 and len(b) > 0
    except Exception:
        return False

def norm(s):
    return "".join((s or "").split()).lower()

def search_one(name, skip_sites):
    """按片名在可选站搜索，返回首个实测可播的 ref"""
    for site, base in SEARCH.items():
        if site in skip_sites:
            continue
        try:
            st, raw = fetch(base + "?ac=detail&wd=" + urllib.parse.quote(name), 10)
            j = json.loads(raw.decode("utf-8", "ignore"))
        except Exception:
            continue
        for cand in (j.get("list") or [])[:3]:
            cn = cand.get("vod_name") or ""
            a, b = norm(name), norm(cn)
            if not a or not b:
                continue
            if a[:6] not in b and b[:6] not in a:
                continue
            pu = cand.get("vod_play_url") or ""
            seg = pu.split("$$$")[0].split("#")[0]
            epu = seg.split("$")[-1] if "$" in seg else seg
            if not epu.startswith("http"):
                continue
            if playable(epu):
                return {"site": site, "id": str(cand.get("vod_id") or ""), "name": cn,
                        "pic": cand.get("vod_pic") or "", "note": cand.get("vod_remarks") or "",
                        "ep": len(pu.split("$$$")[0].split("#")), "epu": epu}
    return None

def main():
    if not os.path.exists(POOL):
        print(f"[skip] 没找到 {POOL}")
        return 0
    pool = json.load(open(POOL, encoding="utf-8"))
    items = pool.get("items") or []
    print(f"[in] {len(items)} 部")

    dropped = 0
    need_fix = []
    for it in items:
        it["_orig_refs"] = list(it.get("refs") or [])
        refs = it.get("refs") or []
        keep = []
        for r in refs:
            if (r.get("site") or "") in DEAD_SITES:
                dropped += 1
                continue
            keep.append(r)
        keep.sort(key=lambda r: (-QUALITY.get(r.get("site"), 50), -(r.get("ep") or 0)))
        it["refs"] = keep
        it["sites"] = len(keep)
        # 源头全空，或首源本身是低质量站，都要去补更稳的源
        if (not keep) or QUALITY.get(keep[0].get("site"), 50) < 90:
            need_fix.append(it)

    print(f"[clean] 摘除死源码 {dropped} 条，{len(need_fix)} 部需要补源")

    fixed = 0
    if os.environ.get("SKIP_FILL") == "1":
        print("[skip-fill] 按环境变量跳过补源")
        need_fix = []
    if need_fix:
        def work(it):
            r = search_one(it.get("title") or "", {x.get("site") for x in (it.get("refs") or [])})
            if r:
                it["refs"] = [r] + [x for x in (it.get("refs") or []) if x.get("site") != r["site"]]
                it["sites"] = len(it["refs"])
                return True
            return False
        with cf.ThreadPoolExecutor(max_workers=16) as ex:
            for ok in ex.map(work, need_fix):
                fixed += 1 if ok else 0
        print(f"[fill] 补源成功 {fixed}/{len(need_fix)}")

    # 补不到源的片：回退原始 refs，不删条目，片单不缩水
    still = [it for it in items if not (it.get("refs") or [])]
    if still:
        print(f"[warn] {len(still)} 部补不到源，回退原源保留")
        for it in still:
            it["refs"] = it.get("_orig_refs") or []
            it["sites"] = len(it["refs"])

    for it in items:
        it.pop("_orig_refs", None)
    alive = [it for it in items if it.get("refs")]
    removed = len(items) - len(alive)
    pool["items"] = alive
    pool["count"] = len(alive)
    pool["updated"] = time.strftime("%Y-%m-%d %H:%M")

    out = json.dumps(pool, ensure_ascii=False, separators=(",", ":"))
    open(POOL, "w", encoding="utf-8").write(out)
    os.makedirs("out", exist_ok=True)
    open(os.path.join("out", "kid_pool_tv.json"), "w", encoding="utf-8").write(out)
    print(f"[out] {len(alive)} 部，{len(out.encode())} 字节（实在无源:{removed}）")
    # 首源质量报告
    import collections
    c = collections.Counter((it.get("refs") or [{}])[0].get("site") for it in alive)
    good = sum(v for k, v in c.items() if QUALITY.get(k, 50) >= 90)
    print(f"[stat] 首源高可播 {good}/{len(alive)} ({good*100//max(1,len(alive))}%) {dict(c.most_common())}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
