#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 iOS 播放器可用的 m3u 片单：抓 16 站首页+热词搜索，逐条实测可播性，只留能播的。"""
import json, re, ssl, urllib.request, urllib.parse, concurrent.futures as cf
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ssl._create_default_https_context = ssl._create_unverified_context
UA = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Safari/604.1"}
KW = ["庆余年", "流浪地球", "哪吒", "甄嬛传", "狂飙", "三体", "抓娃娃", "封神"]


def jget(u, t=14):
    with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=t) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


def fetch(site):
    name, api = site["name"], site["api"]
    sep = "&" if "?" in api else "?"
    urls = [api + sep + "ac=detail&pg=1"]
    urls += [api + sep + "ac=detail&wd=" + urllib.parse.quote(k) for k in KW]
    out = []
    for u in urls:
        try:
            d = jget(u)
        except Exception:
            continue
        for v in (d.get("list") or [])[:20]:
            pu = v.get("vod_play_url") or ""
            eps = [x for x in pu.replace("#", "$$$").split("$$$") if x]
            m3u = ""
            for x in eps:
                p = x.split("$")
                if len(p) >= 2 and ".m3u8" in p[-1]:
                    m3u = p[-1]
                    break
            if not m3u:
                continue
            nm = (v.get("vod_name") or "").strip()[:30]
            if not nm:
                continue
            out.append({"s": name, "n": nm, "t": (v.get("type_name") or "").strip()[:10], "u": m3u})
    return out


def probe(x):
    try:
        r = urllib.request.urlopen(urllib.request.Request(x["u"], headers=UA), timeout=9)
        b = r.read(160).decode("utf-8", "ignore")
        return b.lstrip().startswith("#EXTM3U")
    except Exception:
        return False


def grp(t):
    t = t or ""
    if any(k in t for k in ("剧", "连续")): return "剧集"
    if any(k in t for k in ("动漫", "动画", "番")): return "动漫"
    if any(k in t for k in ("综艺", "真人秀", "脱口")): return "综艺"
    if any(k in t for k in ("纪录", "记录")): return "纪录"
    return "电影"


def main():
    reg = json.loads((ROOT / "registry.json").read_text(encoding="utf-8"))
    rows = []
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        for r in ex.map(fetch, reg["sites"]):
            rows += r
    seen, uniq = set(), []
    for x in rows:
        k = (x["s"], x["n"])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(x)
    with cf.ThreadPoolExecutor(max_workers=24) as ex:
        oks = list(ex.map(probe, uniq))
    live = [x for x, ok in zip(uniq, oks) if ok]
    lines = ["#EXTM3U"]
    for x in live:
        lines.append('#EXTINF:-1 group-title="%s · %s",%s' % (grp(x["t"]), x["s"], x["n"]))
        lines.append(x["u"])
    out = ROOT / "packs" / "pianku_ios.m3u"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("抓取 %d 去重 %d 可播 %d -> %s" % (len(rows), len(uniq), len(live), out))


if __name__ == "__main__":
    main()
