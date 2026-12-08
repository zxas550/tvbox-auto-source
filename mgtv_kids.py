#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
官源·芒果 内容抓取（少儿 10 / 教育 115）

这个"官源|芒果"就是 drpy 规则 百忙无果.js 用的那套接口：
    https://pianku.api.mgtv.com/rider/list/pcweb/v3?platform=pcweb&channelId=<10|115>&pn=<页>
所以不用装 js 插件也能拿到同样的数据。

产出 out/mgtv_kids.json：官方在推的少儿/教育内容（含封面、集数、官方标签、播放量、更新时间）
"""
import json, os, re, time
import requests
requests.packages.urllib3.disable_warnings()

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
os.makedirs(OUT, exist_ok=True)

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
      "Referer": "https://www.mgtv.com/"}
API = "https://pianku.api.mgtv.com/rider/list/pcweb/v3"

CHANNELS = {"少儿": "10", "教育": "115"}

# 官方 kind 标签 → 我们的胶囊
KIND_MAP = {
    "儿歌": "儿歌", "童谣": "儿歌", "音乐": "儿歌",
    "益智": "益智启蒙", "启蒙": "益智启蒙", "早教": "益智启蒙", "亲子": "益智启蒙",
    "英语": "英语启蒙", "英语启蒙": "英语启蒙",
    "数学": "数学启蒙",
    "科普": "科普百科", "百科": "科普百科", "科学": "科普百科",
    "故事": "睡前故事", "睡前": "睡前故事", "绘本": "睡前故事",
    "国学": "国学诗词", "诗词": "国学诗词", "识字": "国学诗词", "语文": "国学诗词",
    "手工": "手工美术", "美术": "手工美术", "绘画": "手工美术",
    "安全": "安全课堂",
    "工程车": "车车世界", "汽车": "车车世界", "车": "车车世界",
    "恐龙": "恐龙",
    "动物": "动物",
    "童话": "童话",
    "动画": "动画片", "动漫": "动画片", "动画片": "动画片",
}


def eps_of(update_info):
    m = re.search(r"全\s*([0-9]+)\s*集", update_info or "")
    if m:
        return int(m.group(1))
    m = re.search(r"更新至\s*([0-9]+)\s*集", update_info or "")
    if m:
        return int(m.group(1))
    return 1


def tags_of(kinds, title):
    tags = []
    for k in kinds or []:
        if k in KIND_MAP and KIND_MAP[k] not in tags:
            tags.append(KIND_MAP[k])
    t = title or ""
    for k, v in KIND_MAP.items():
        if k in t and v not in tags:
            tags.append(v)
    return tags or ["动画片"]


def harvest(channel_name, channel_id, max_pages=14):
    items, seen = [], set()
    for pn in range(1, max_pages + 1):
        params = {"platform": "pcweb", "channelId": channel_id, "pn": pn, "pc": "80",
                  "hudong": "1", "_support": "10000000", "kind": "a1", "area": "a1", "sort": "c1"}
        d = None
        for _ in range(2):
            try:
                r = requests.get(API, params=params, headers=UA, timeout=15, verify=False)
                if r.status_code == 200:
                    d = r.json()
                    break
            except Exception:
                time.sleep(0.4)
        if not d or d.get("code") != 200:
            print(f"  [{channel_name}] 第{pn}页失败")
            break
        data = d.get("data") or {}
        docs = data.get("hitDocs") or []
        for it in docs:
            cid = str(it.get("clipId") or "")
            if not cid or cid in seen:
                continue
            seen.add(cid)
            items.append({
                "title": (it.get("title") or "").strip(),
                "clipId": cid,
                "cover": it.get("img") or it.get("imgUrlH") or "",
                "coverH": it.get("imgUrlH") or "",
                "channel": channel_name,
                "kinds": it.get("kind") or [],
                "updateInfo": it.get("updateInfo") or "",
                "eps": eps_of(it.get("updateInfo")),
                "views": int(it.get("views") or 0) if str(it.get("views") or 0).isdigit() else 0,
                "year": it.get("year") or "",
                "upd": it.get("se_updateTime") or "",
                "story": (it.get("story") or "")[:120],
                "subtitle": it.get("subtitle") or "",
                "tags": tags_of(it.get("kind"), it.get("title")),
            })
        print(f"  [{channel_name}] 第{pn}页 +{len(docs)} → 累计 {len(items)}  hasMore={data.get('hasMore')}")
        if not data.get("hasMore"):
            break
        time.sleep(0.3)
    return items


def main():
    all_items = []
    for name, cid in CHANNELS.items():
        print(f"[抓取] 芒果 {name}（channelId={cid}）")
        all_items += harvest(name, cid)

    # 官方更新时间倒序：最新更新的排前面，这就是"与时俱进"的排序
    all_items.sort(key=lambda x: (x["upd"] or "", x["views"]), reverse=True)
    d = {"source": "官源·芒果（pianku.api.mgtv.com/rider/list/pcweb/v3）",
         "updated": time.strftime("%Y-%m-%d %H:%M"),
         "count": len(all_items),
         "channels": {k: sum(1 for i in all_items if i["channel"] == k) for k in CHANNELS},
         "items": all_items}
    json.dump(d, open(os.path.join(OUT, "mgtv_kids.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print(f"\n芒果候选 {len(all_items)} 部 · {d['channels']}")
    from collections import Counter
    c = Counter(t for i in all_items for t in i["tags"])
    print("题材分布:", c.most_common(12))
    print("\n最新更新 12 部：")
    for i in all_items[:12]:
        print(f'  {i["upd"][:10]} {i["title"][:24]:<26} {i["updateInfo"][:12]:<14} {"、".join(i["tags"])}')


if __name__ == "__main__":
    main()
