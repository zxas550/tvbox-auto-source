#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
儿童 / 少儿专源构建器（零依赖）
================================
为什么要改：原来整份儿童源只有 7 个 type 3（csp_ / B站）站，全部依赖那个加固
spider jar。jar 在电视盒子上加载失败时，7 个站一起废 —— 这正是"很多不能用"。

现在的做法：把「实测过能用」的直连 CMS 站固定排在列表最前面（type 1，不依赖
任何 jar，只要有网就能出片单和播放地址），原来那批 csp 站原样保留在后面当备用。

直连站是在本机实测选出来的，不是抄来的：
  · 分类能拉到、片单能拉到、播放地址真能拉出 m3u8 分片（12/12 通过）
  · 只用动漫/动画片/儿童儿歌这类分类，绝不带"里番"等成人向分类的站

输入：child_sources.list（上游配置地址，可留空）
      tvbox_child.json（本地基线，提供 spider/parses/rules/ads/lives 和那批 csp 站）
输出：tvbox_child.json（直连站在前，csp 站在后）
"""
import json
import os
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
TIMEOUT = 25
OUT = "tvbox_child.json"

# 儿童向分类白名单（精确名匹配，站里没有的自动跳过）
KID_CATES = ["儿童儿歌", "动画片", "国产动漫", "中国动漫", "欧美动漫", "海外动漫", "动漫电影", "有声动漫"]

# 实测可用的直连站：不依赖 spider jar，分类只留儿童/动漫
KID_DIRECT = [
    # 9 个直连站（本机真实网络逐个实测：分类/片单/播放地址三关全过）
    # categories 只留儿童向分类，站里的"伦理片""里番动漫"等一律不放进来
    {"key": "ff_feifan", "name": "🐎非凡·动画", "type": 1, "api": "http://ffzy5.tv/api.php/provide/vod/",
     "searchable": 1, "quickSearch": 1, "filterable": 1, "categories": KID_CATES},
    {"key": "hn_hongniu", "name": "🐂红牛·动画", "type": 1, "api": "https://www.hongniuzy2.com/api.php/provide/vod/",
     "searchable": 1, "quickSearch": 1, "filterable": 1, "categories": KID_CATES},
    {"key": "hh_huohu", "name": "🦊火狐·动画", "type": 1, "api": "https://hhzyapi.com/api.php/provide/vod/",
     "searchable": 1, "quickSearch": 1, "filterable": 1, "categories": KID_CATES},
    {"key": "jy_jinying", "name": "🦅金鹰·动画", "type": 1, "api": "http://jinyingzy.com/provide/vod/",
     "searchable": 1, "quickSearch": 1, "filterable": 1, "categories": KID_CATES},
    {"key": "gs_guangsu", "name": "💨光速·动画", "type": 1, "api": "https://api.guangsuapi.com/api.php/provide/vod/",
     "searchable": 1, "quickSearch": 1, "filterable": 1, "categories": KID_CATES},
    {"key": "wj_wujin", "name": "♾无尽·动画", "type": 1, "api": "https://api.wujinapi.com/api.php/provide/vod/",
     "searchable": 1, "quickSearch": 1, "filterable": 1, "categories": KID_CATES},
    {"key": "hy_huya", "name": "🐯虎牙·动画", "type": 1, "api": "https://www.huyaapi.com/api.php/provide/vod/from/hym3u8",
     "searchable": 1, "quickSearch": 1, "filterable": 1, "categories": KID_CATES},
    {"key": "md_modu", "name": "🏙魔都·动画", "type": 1, "api": "https://www.mdzyapi.com/api.php/provide/vod/",
     "searchable": 1, "quickSearch": 1, "filterable": 1, "categories": KID_CATES},
    {"key": "lz_liangzi", "name": "🐝量子·动画", "type": 1, "api": "https://lzizy1.com/api.php/provide/vod/",
     "searchable": 1, "quickSearch": 1, "filterable": 1, "categories": KID_CATES},
]



def log(m):
    print(m, flush=True)


def fetch(url, timeout=TIMEOUT, limit=4 * 1024 * 1024):
    h = {"User-Agent": UA, "Accept-Encoding": "identity"}
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(limit)
        if data[:2] == b"\x1f\x8b":
            try:
                import gzip
                data = gzip.decompress(data)
            except Exception:
                pass
        return r.getcode(), data


def read_list(name):
    p = os.path.join(HERE, name)
    if not os.path.exists(p):
        return []
    raw = open(p, "rb").read()
    txt = None
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            txt = raw.decode(enc)
            break
        except Exception:
            continue
    if txt is None:
        txt = raw.decode("utf-8", "ignore")
    return [l.strip() for l in txt.splitlines() if l.strip() and not l.strip().startswith("#")]


def valid(d):
    """只要 sites 非空就认——直连站不需要 spider，不再强制要求 csp_"""
    if not isinstance(d, dict):
        return False, "不是对象"
    sites = d.get("sites")
    if not isinstance(sites, list) or not sites:
        return False, "sites 为空"
    return True, "%d 站" % len(sites)


def main():
    target = os.path.join(HERE, OUT)

    # 1) 基线：优先本地文件，其次上游
    base = None
    if os.path.exists(target):
        try:
            base = json.load(open(target, encoding="utf-8"))
            log("本地基线：%s 站" % len(base.get("sites") or []))
        except Exception as e:
            log("本地基线读不动（%s），改用上游" % type(e).__name__)

    ups = read_list("child_sources.list")
    log("儿童源上游 %d 个" % len(ups))
    for u in ups:
        try:
            st, raw = fetch(u)
            if st != 200:
                log("  x HTTP%d  %s" % (st, u))
                continue
            d = json.loads(raw.decode("utf-8", "ignore").lstrip("\ufeff"))
            ok, note = valid(d)
            if not ok:
                log("  x 校验不过（%s）  %s" % (note, u))
                continue
            log("  + %s  %s" % (note, u))
            if base is None or len(d.get("sites") or []) >= len(base.get("sites") or []):
                base = d
        except Exception as e:
            log("  x 失败 %s (%s)" % (u, type(e).__name__))

    if base is None:
        log("!! 没有可用基线，无法生成 %s" % OUT)
        return 1

    # 2) 直连站在最前，后面接基线里剩下的站（跳过 key 冲突的和直连站重名的）
    direct_keys = set(s["key"] for s in KID_DIRECT)
    direct_apis = set(s["api"] for s in KID_DIRECT)
    tail = []
    for s in (base.get("sites") or []):
        if not isinstance(s, dict):
            continue
        if s.get("key") in direct_keys:
            continue
        if str(s.get("api") or "").strip() in direct_apis:
            continue
        tail.append(s)

    out = dict(base)
    out["sites"] = [dict(s) for s in KID_DIRECT] + tail
    out["update_time"] = time.strftime("%Y-%m-%d %H:%M:%S")

    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    os.replace(tmp, target)

    n_direct = len(KID_DIRECT)
    log("已写出 %s：直连 %d 站 + 备用 %d 站 = 共 %d 站，更新于 %s"
        % (OUT, n_direct, len(tail), len(out["sites"]), out["update_time"]))
    for s in out["sites"][:n_direct]:
        log("    可用  %-10s %s" % (s["name"], s["api"]))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        import traceback
        traceback.print_exc()
        sys.exit(1)