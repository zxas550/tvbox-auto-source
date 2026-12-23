#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# trigger: 2026-12-23 16:39 CST — 排序版首次运行（写入 kid_pool/ 路径）
"""
儿童池源排序：只调顺序，不删源、不补源。

2026-12-23 实测纠正：
  成都电信网络下，池内 2551 条播放地址 2491 条可播（97%），
  其中「无尽」178/179（99%）、「魔都」801/811（98%）。
  此前在云主机上测到「无尽 0/484」是云主机出口 IP 被 CDN 边缘拒绝
  （503 upstream connect error），不是站点没资源。因此不做剔除、不做补源。

排序依据：电信网络实测可播率。App 实际拉取路径为 kid_pool/kid_pool_tv.json。
"""
import json, os, time, collections

POOL = "kid_pool/kid_pool_tv.json"

QUALITY = {
    "金鹰": 100, "红牛": 100, "光速": 100, "虎牙": 100, "非凡": 100,
    "无尽": 99, "魔都": 98, "火狐": 98, "量子": 96, "艾旦": 83,
    "创享": 55, "魔都2": 50,
}

def main():
    p = POOL if os.path.exists(POOL) else "kid_pool_tv.json"
    if not os.path.exists(p):
        print(f"[skip] 没找到池子 {p}")
        return 0
    d = json.load(open(p, encoding="utf-8"))
    items = d.get("items") or []
    print(f"[in] {p}  {len(items)} 部  updated={d.get('updated')}")

    for it in items:
        refs = it.get("refs") or []
        refs.sort(key=lambda r: (-QUALITY.get(r.get("site"), 50), -(r.get("ep") or 0)))
        it["refs"] = refs
        it["sites"] = len(refs)

    d["updated"] = time.strftime("%Y-%m-%d %H:%M")
    out = json.dumps(d, ensure_ascii=False, separators=(",", ":"))
    os.makedirs("kid_pool", exist_ok=True)
    open("kid_pool/kid_pool_tv.json", "w", encoding="utf-8").write(out)

    c = collections.Counter((it.get("refs") or [{}])[0].get("site") for it in items)
    good = sum(v for k, v in c.items() if QUALITY.get(k, 50) >= 90)
    print(f"[out] {len(items)} 部 {len(out.encode())} 字节")
    print(f"[stat] 首源高可播 {good}/{len(items)} ({good*100//max(1,len(items))}%) {dict(c.most_common())}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
