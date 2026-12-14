#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
多仓派生器（零依赖，仅标准库）
================================================
输入：tvbox_full.json（auto_collect.py 的产物）
输出：
    kids.json      儿童专区
    all.json       全家影院
    backup.json    备用线路（弱站/死站兜底）
    multi.json     多仓索引（TVBox 配置地址填这一个）
    multi_report.json  派生体检报告

三条硬规则
  1. 成人内容域名黑名单（BLACK_HOSTS）→ 整站剔除，不进任何仓。
  2. 分类级黑名单（BAD_CAT）→ 这些分类名不会写进任何仓的 categories；
     若某站含这类分类，会在 multi_report.json 里标出来，便于人工复核。
  3. 成人向站名（ADULT_NAME_KW）→ 不进儿童专区，但可留在全家影院。

关于 categories 字段的实情
  · FongMi 系 / 部分 TVBox 内核支持站点级 "categories" 白名单，儿童专区靠它只显示动画分类。
  · jun 包（com.github.tvbox.osc.jun）反编译全包搜不到读取 "categories" 的逻辑，
    该字段会被忽略，儿童专区仍会显示全部正常分类（含伦理片）。
  · 因此 jun 底座上要真正隔离，必须靠客户端分类黑名单，见 README 的说明。

用法：
  python build_multi.py
  python build_multi.py --input tvbox_full.json --repo zxas550/tvbox-auto-source
"""
import concurrent.futures as cf
import json
import os
import re
import ssl
import sys
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
API_TIMEOUT = 8
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE
HERE = os.path.dirname(os.path.abspath(__file__))

# 动画分类关键词（命中即进儿童专区的 categories）
KID_KW = ["国产动漫", "日韩动漫", "欧美动漫", "动画片", "动漫片", "中国动漫",
          "日本动漫", "动漫电影", "港台动漫", "动画电影", "海外动漫",
          "动画", "动漫", "少儿", "儿童", "亲子", "益智", "儿歌", "卡通", "有声动漫"]

# 分类级黑名单：这些分类绝不进儿童专区
# 注意：KID_KW 里有「动漫」这种宽词，会让「成人动漫/里番动漫/激情动漫」被误命中，
# 必须在 is_bad_cat 这一层先拦掉，否则成人分类会直接写进儿童源的 categories 白名单。
BAD_CAT = ["未知", "里番", "成人", "激情", "伦理", "情色", "色情", "无码",
           "三级", "福利", "写真", "自拍", "偷拍", "人妻", "制服", "无删减"]

# 成人内容站黑名单：整站剔除（不进任何仓）
BLACK_HOSTS = [
    "w33.cc",
    "fhapi9.com",       # 番号采集
    "semaozy.net",      # 色猫采集
    "souavzy.vip",      # AV 资源
    "apidanaizi.com",   # 大奶子采集
    "souav.com", "souav1.com", "souav2.com",
]

# 站名成人关键词：只用于「儿童专区」剔除，全家影院不受影响
ADULT_NAME_KW = ["番号", "色猫", "色情", "成人", "伦理", "福利", "写真",
                 "无码", "里番", "奶子", "av资源", "souav", "情色", "三级"]

# 实测可播、需要保证在线的直连站（缺失时自动补回）
PINNED = [
    ("🐎 非凡", "http://ffzy.tv/api.php/provide/vod/"),
    ("🦅 金鹰", "http://jinyingzy.com/provide/vod/"),
    ("🌊 天涯", "http://tyyszy.com/api.php/provide/vod"),
    ("🔍 百度", "https://api.apibdzy.com/api.php/provide/vod/"),
    ("💨 光速", "https://api.guangsuapi.com/api.php/provide/vod/"),
    ("♾️ 无尽", "https://api.wujinapi.com/api.php/provide/vod/"),
    ("♾️ 无尽ME", "https://api.wujinapi.me/api.php/provide/vod/"),
    ("🏙️ 魔都", "https://caiji.moduapi.cc/api.php/provide/vod/"),
    ("🌆 魔都2", "https://www.mdzyapi.com/api.php/provide/vod/"),
    ("🦊 火狐", "https://hhzyapi.com/api.php/provide/vod/"),
    ("⚡ 极速", "https://jszyapi.com/api.php/provide/vod/"),
    ("🐂 红牛", "https://www.hongniuzy2.com/api.php/provide/vod/"),
    ("🐯 虎牙", "https://www.huyaapi.com/api.php/provide/vod/from/hym3u8"),
]


def log(m):
    print(m, flush=True)


def host_of(api):
    try:
        return (urllib.parse.urlsplit(api).hostname or "").lower()
    except Exception:
        return ""


def is_black_host(api):
    h = host_of(api)
    return any(h == b or h.endswith("." + b) for b in BLACK_HOSTS)


def is_bad_cat(name):
    return any(k in name for k in BAD_CAT)


def is_adult_name(name):
    """站名含成人关键词 → 不进儿童专区（但可留在全家影院）"""
    n = (name or "").lower()
    return any(k in n for k in ADULT_NAME_KW)


def join_api(api, q):
    return api + ("&" if "?" in api else "?") + q


def http(url, timeout=API_TIMEOUT, limit=2 * 1024 * 1024):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept": "*/*", "Accept-Encoding": "identity"})
    with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
        return r.status, r.read(limit)


def class_names(api):
    try:
        st, body = http(join_api(api, "ac=list"))
        if st != 200:
            return None
        txt = body.decode("utf-8", "ignore")
        if "<rss" in txt or "<class>" in txt:
            return [m.group(2).strip() for m in
                    re.finditer(r'<ty\s+id="([^"]+)"[^>]*>([^<]*)</ty>', txt)]
        o = json.loads(txt)
        return [str(c.get("type_name") or "") for c in (o.get("class") or [])
                if isinstance(c, dict)]
    except Exception:
        return None


def kid_cats(names):
    """只返回干净的动画分类"""
    if not names:
        return []
    out = []
    for n in names:
        if is_bad_cat(n):
            continue
        if any(k == n or k in n for k in KID_KW) and n not in out:
            out.append(n)
    return out


def site_obj(key, name, api, cats=None):
    s = {"key": key, "name": name, "type": 1, "api": api,
         "searchable": 1, "quickSearch": 1, "filter": 1}
    if cats:
        s["categories"] = cats
    return s


def cfg(sites):
    return {"sites": sites, "parses": [], "flags": [], "lives": [], "spider": ""}


def main():
    inp, repo = "tvbox_full.json", os.environ.get("GITHUB_REPOSITORY")
    args = sys.argv[1:]
    for i, a in enumerate(args):
        if a == "--input" and i + 1 < len(args):
            inp = args[i + 1]
        if a == "--repo" and i + 1 < len(args):
            repo = args[i + 1]
    repo = repo or "zxas550/tvbox-auto-source"

    path = inp if os.path.isabs(inp) else os.path.join(HERE, inp)
    if not os.path.exists(path):
        log("!! 找不到输入 %s" % path)
        return 1
    data = json.load(open(path, encoding="utf-8"))
    raw = [s for s in (data.get("sites") or []) if isinstance(s, dict)]
    log("输入 %d 站：%s" % (len(raw), os.path.basename(path)))

    keep, dropped = [], []
    for s in raw:
        api = str(s.get("api") or "").strip()
        if str(s.get("type")) not in ("0", "1", "1.0") or not api.startswith("http"):
            continue
        if is_black_host(api):
            dropped.append(api)
            continue
        keep.append(dict(s, api=api))
    if dropped:
        log("成人域名剔除 %d 站：%s" % (len(dropped), ", ".join(dropped)))
    log("直连站 %d 个，取分类中…" % len(keep))

    apis = [s["api"] for s in keep]
    cats_map = {}
    with cf.ThreadPoolExecutor(max_workers=10) as ex:
        for api, names in zip(apis, ex.map(class_names, apis)):
            cats_map[api] = names

    kids, alls, warn = [], [], []
    for i, s in enumerate(keep):
        api, name = s["api"], str(s.get("name") or ("站点%d" % (i + 1)))
        names = cats_map.get(api) or []
        bad = [n for n in names if is_bad_cat(n)]
        if is_adult_name(name):
            # 成人向采集站不进儿童专区
            kc = []
            log("  %-14s 成人向站名，跳过儿童专区" % name[:14])
        else:
            kc = kid_cats(names)
        alls.append(site_obj(s.get("key") or ("a%02d" % (i + 1)), name, api))
        if kc:
            kids.append(site_obj(s.get("key") or ("k%02d" % (i + 1)),
                                 name + "·动画", api, kc))
        if bad:
            warn.append({"name": name, "api": api, "bad_cats": bad})
        log("  %-14s 分类%-3d 动画%-2d %s" %
            (name[:14], len(names), len(kc), ("⚠敏感:" + ",".join(bad)) if bad else ""))

    have = {host_of(s["api"]) + urllib.parse.urlsplit(s["api"]).path for s in alls}
    added = 0
    for nm, api in PINNED:
        k = host_of(api) + urllib.parse.urlsplit(api).path
        if k in have or is_black_host(api):
            continue
        kc = kid_cats(cats_map.get(api) or [])
        alls.insert(0, site_obj("p%02d" % added, nm, api))
        if kc:
            kids.insert(0, site_obj("pk%02d" % added, nm + "·动画", api, kc))
        have.add(k)
        added += 1
    if added:
        log("补入置顶站 %d 个" % added)

    for fn, obj in (("kids.json", cfg(kids)), ("all.json", cfg(alls)),
                    ("backup.json", cfg([]))):
        p = os.path.join(HERE, fn)
        with open(p + ".tmp", "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
        os.replace(p + ".tmp", p)
        log("写出 %-12s %d 站" % (fn, len(obj["sites"])))

    base = "https://cdn.jsdelivr.net/gh/%s@main" % repo
    multi = {"urls": [{"name": "🧸 儿童专区", "url": base + "/kids.json"},
                      {"name": "🎬 全家影院", "url": base + "/all.json"}]}
    with open(os.path.join(HERE, "multi.json"), "w", encoding="utf-8") as f:
        json.dump(multi, f, ensure_ascii=False, indent=1)

    report = {"生成时间": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
              "输入": os.path.basename(path), "直连站": len(keep),
              "儿童专区站数": len(kids), "全家影院站数": len(alls),
              "剔除成人域名": dropped, "含敏感分类的站": warn}
    with open(os.path.join(HERE, "multi_report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)

    log("\n多仓入口：%s/multi.json" % base)
    log("含敏感分类的站 %d 个（明细见 multi_report.json）" % len(warn))
    return 0


if __name__ == "__main__":
    sys.exit(main())
