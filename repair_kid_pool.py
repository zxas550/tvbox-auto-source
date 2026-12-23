#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# trigger: 2026-12-23 17:50 CST — 境内优先排序（福建移动盒子实测反馈后调整）
"""儿童池源排序：只调顺序，不删源、不补源。

2026-12-23 实测（云主机 + 本机）：
  · 池内 2551 条播放地址，按域名解析后的 IP 归属统计：
      美国 1078 条(42%)、德国 380(14%)、英属维尔京 265(10%)、荷兰 65(2%)，
      中国大陆仅 754 条(29%)，且全部落在山东联通 119.167.237.35。
  · 境内：金鹰、红牛、虎牙（hd.kuktxu.com，山东联通）
    境外：魔都(38.145.x 美国)、火狐/光速(185.170.x 美国)、
          量子(德/荷/BVI)、无尽(216.180.x BVI)、非凡(德)、创享(混杂)
  · 电视盒子装在福建移动宽带，国际出口质量差，境外汇聚 CDN 大量拉不动，
    表现就是点进去一直转圈。因此把境内三站排到最前，境外降级为备选。
  · 另注：火狐/光速/量子 的 epu 是播放器网页壳不是 m3u8，App 侧由
    PlayResolver 抽真地址，抽不到的会转圈——已在客户端处理。

App 实际拉取路径：kid_pool/kid_pool_tv.json
"""
import json, os, time, collections

POOL = "kid_pool/kid_pool_tv.json"

# 境内（山东联通）优先；境外仅作备选
QUALITY = {
    "金鹰": 100, "红牛": 100, "虎牙": 100,
    "量子": 60, "魔都": 55, "火狐": 50, "光速": 50,
    "无尽": 45, "艾旦": 40, "创享": 35, "非凡": 30, "魔都2": 25,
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
    good = sum(v for k, v in c.items() if QUALITY.get(k, 50) >= 100)
    print(f"[out] {len(items)} 部 {len(out.encode())} 字节")
    print(f"[stat] 首源为境内站 {good}/{len(items)} ({good*100//max(1,len(items))}%) {dict(c.most_common())}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
