# -*- coding: utf-8 -*-
"""把 gao 仓的 js.json（298 站）转成智库影视V5 可直接加载的云端配置。

与初版相比增加了实证校验：下载 pg.jar，从 classes.dex 提取 com.github.catvod.spider.* 类集合，
逐个校对 csp_ 站能不能真的反射到类；反射不到的站不剔出全量包，只不进可接版。

输出：
  gao298.json        独立配置，全局 spider，只含依赖完整的站
  gao298-full.json   独立配置，298 站一条不删
  gao298-merge.json  并入用，无全局 spider，每个 csp 站自带 jar 字段，可与现有配置叠加
  gao298_stats.json  核对结果
  jar-manifest.json  内置 jar 热更清单（App 启动时比对，不一致就下载校验后替换）
由 .github/workflows/build_gao298.yml 调用。
"""
import io
import json
import os
import re
import ssl
import zipfile
import hashlib
import datetime
import collections
import urllib.request

CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE
UA = {"User-Agent": "Mozilla/5.0"}

UP    = "https://raw.githubusercontent.com/gaotianliuyun/gao/master/"
PROXY = "https://gh-proxy.com/https://raw.githubusercontent.com/gaotianliuyun/gao/master/"
OWN   = "https://gh-proxy.com/https://raw.githubusercontent.com/zxas550/tvbox-auto-source/main/"

JAR_UP    = UP + "jar/pg.jar"
JAR_PROXY = PROXY + "jar/pg.jar"
# 兜底值；每次构建会用实测到的 md5 覆盖它（上游换 jar 时不至于全线校验失败）
JAR_MD5   = "dffec63fb83a2b31b8606bd4bf6bead9"

# 上游 js.json 引用但上游自己 404 的脚本，已在 2026-12-12 逐个 HEAD 核过
DEAD_EXT = {"js/西门[V2].js"}

FIX = [("./lib/wogg.json", "./json/wogg.json"),
       ("./lib/wog.json",  "./json/wogg.json"),
       ("./wogg.json",     "./json/wogg.json")]


def fix(s):
    for a, b in FIX:
        s = s.replace(a, b)
    return s


def absolutize(v, base):
    if isinstance(v, str):
        return fix(v).replace("./", base)
    if isinstance(v, dict):
        return {k: absolutize(x, base) for k, x in v.items()}
    if isinstance(v, list):
        return [absolutize(x, base) for x in v]
    return v


def load_src():
    if os.path.isfile("js.json"):
        return json.load(open("js.json", encoding="utf-8"))
    req = urllib.request.Request(UP + "js.json", headers=UA)
    with urllib.request.urlopen(req, timeout=40, context=CTX) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


def spider_classes():
    """从 pg.jar 的 classes.dex 里抽出所有 Spider 类名，返回 (类集合, 字节数, md5)"""
    for url in (JAR_PROXY, JAR_UP):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=120, context=CTX) as r:
                raw = r.read()
            z = zipfile.ZipFile(io.BytesIO(raw))
            dex = z.read("classes.dex")
            names = set(re.findall(rb"com/github/catvod/spider/([A-Za-z0-9_]{2,40})", dex))
            return {n.decode() for n in names}, len(raw), hashlib.md5(raw).hexdigest()
        except Exception as e:
            print("jar 读取失败", url, e)
    return None, 0, ""


def make(src, base, keep_dead, classes):
    cfg = absolutize(src, base)
    cfg["spider"] = base + "jar/pg.jar;md5;" + JAR_MD5
    sites, dropped = [], collections.OrderedDict()
    for s in cfg["sites"]:
        api = s.get("api") or ""
        ext = s.get("ext") or ""
        reason = None
        if any(d in ext for d in DEAD_EXT):
            reason = "脚本本体上游 404"
        elif api.startswith("csp_") and classes is not None:
            cls = api.split("csp_")[1]
            if cls not in classes:
                reason = "pg.jar 内无 com.github.catvod.spider." + cls
        if reason and not keep_dead:
            dropped[s.get("key", "?")] = reason
            continue
        sites.append(s)
    lives = list(cfg.get("lives") or [])
    if not any("live_all.m3u" in (l.get("url") or "") for l in lives):
        lives.append({"name": "智库全量直播", "type": 0, "url": OWN + "packs/live_all.m3u",
                      "playerType": 1,
                      "epg": "http://epg.112114.xyz/?ch={name}&date={date}",
                      "logo": "https://epg.112114.xyz/logo/{name}.png"})
    cfg["lives"] = lives
    cfg["sites"] = sites
    return cfg, dropped


def make_merge(src, classes):
    """并入用：不写全局 spider，csp 站每站自带 jar，避开与现有配置抢全局 spider"""
    cfg, dropped = make(src, PROXY, False, classes)
    cfg.pop("spider", None)
    jar = JAR_PROXY + ";md5;" + JAR_MD5
    for s in cfg["sites"]:
        if (s.get("api") or "").startswith("csp_"):
            s["jar"] = jar
    cfg["note"] = "并入用：不含全局 spider，每个 csp_ 站自带 jar 字段，可与已有配置叠加"
    return cfg, dropped


def main():
    global JAR_MD5
    src = load_src()
    total = len(src["sites"])
    classes, jar_len, jar_md5 = spider_classes()
    if jar_md5:
        # 上游换过 pg.jar 时，写死在代码里的 md5 会让所有 csp 站下载校验失败，
        # 所以每次构建都以实测到的为准
        JAR_MD5 = jar_md5
    print("jar 字节", jar_len, "md5", JAR_MD5, "spider 类", 0 if classes is None else len(classes))

    main_cfg, dropped = make(src, PROXY, False, classes)
    full_cfg, _ = make(src, PROXY, True, classes)
    merge_cfg, _ = make_merge(src, classes)

    for name, cfg in (("gao298.json", main_cfg),
                      ("gao298-full.json", full_cfg),
                      ("gao298-merge.json", merge_cfg)):
        json.dump(cfg, open(name, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    group = collections.Counter()
    for s in main_cfg["sites"]:
        n = s.get("name", "")
        group[n.split("|")[0].strip() if "|" in n else "其他"] += 1

    csp = [s for s in full_cfg["sites"] if (s.get("api") or "").startswith("csp_")]
    stat = {
        "updated": datetime.date.today().isoformat(),
        "upstream": "gaotianliuyun/gao js.json",
        "sites_total": total,
        "sites_usable": len(main_cfg["sites"]),
        "sites_full": len(full_cfg["sites"]),
        "type_all": 3,
        "csp_sites": len(csp),
        "jar": {"md5": JAR_MD5, "bytes": jar_len,
                "spider_classes": 0 if classes is None else len(classes)},
        "unreachable": dropped,
        "unreachable_count": len(dropped),
        "js_deps": {
            "cheerio": "assets://js/lib/cheerio.min.js -> App assets 内已存在（356592 字节）",
            "crypto": "assets://js/lib/crypto-js.js -> App assets 内已存在（198120 字节）",
            "note": "无需外置镜像，drpy2 引用的两个模块都在安装包 assets 里"},
        "path_fix": "wogg.json 数据文件由 ./wogg.json、./lib/wogg.json、./lib/wog.json 修正为 ./json/wogg.json（上游只提供后者）",
        "groups": dict(group.most_common()),
        "files": {
            "gao298.json": "独立配置，全局 spider，可用站",
            "gao298-full.json": "独立配置，298 站全保留",
            "gao298-merge.json": "并入用，无全局 spider，csp 站自带 jar",
            "jar-manifest.json": "内置 jar 热更清单，App 每次比对 md5/bytes"},
    }
    json.dump(stat, open("gao298_stats.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    # 内置 jar 热更清单：App 启动时比 md5，不一致就下载校验后替换内置那份
    manifest = {
        "name": "pg.jar",
        "md5": JAR_MD5,
        "bytes": jar_len,
        "url": JAR_PROXY,
        "raw": JAR_UP,
        "spider_classes": 0 if classes is None else len(classes),
        "sites": len(main_cfg["sites"]),
        "updated": datetime.date.today().isoformat(),
        "note": "App 内置 jar 热更清单；md5/bytes 由 build_gao298.py 每次实测写入，上游换 jar 自动跟随",
    }
    json.dump(manifest, open("jar-manifest.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("ok total", total, "usable", len(main_cfg["sites"]), "dropped", len(dropped))
    for f in ("gao298.json", "gao298-full.json", "gao298-merge.json", "gao298_stats.json", "jar-manifest.json"):
        print(f, os.path.getsize(f), "bytes")


if __name__ == "__main__":
    main()
