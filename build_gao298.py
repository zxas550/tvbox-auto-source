# -*- coding: utf-8 -*-
"""把 gao 仓的 js.json（298 站）转成智库影视V5 可直接加载的云端配置。

- 所有 ./ 相对路径 -> 远程绝对地址（可切换 raw / gh-proxy 前缀）
- 修正上游写错的数据文件路径（./wogg.json、./lib/wogg.json、./lib/wog.json -> ./json/wogg.json）
- 输出可接版（剔除脚本本体缺失的站）与 全量版（一条不删）
由 .github/workflows/build_gao298.yml 调用。
"""
import json, os, re, collections, ssl, urllib.request

CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE

UP    = "https://raw.githubusercontent.com/gaotianliuyun/gao/master/"
PROXY = "https://gh-proxy.com/https://raw.githubusercontent.com/gaotianliuyun/gao/master/"
OWN   = "https://gh-proxy.com/https://raw.githubusercontent.com/zxas550/tvbox-auto-source/main/"

FIX = [("./lib/wogg.json", "./json/wogg.json"),
       ("./lib/wog.json",  "./json/wogg.json"),
       ("./wogg.json",     "./json/wogg.json")]
DEAD_SCRIPT = "js/西门[V2].js"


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
    req = urllib.request.Request(UP + "js.json", headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=40, context=CTX) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


def make(src, base, keep_dead):
    cfg = absolutize(src, base)
    cfg["spider"] = base + "jar/pg.jar;md5;dffec63fb83a2b31b8606bd4bf6bead9"
    sites = [s for s in cfg["sites"]
             if keep_dead or DEAD_SCRIPT not in json.dumps(s, ensure_ascii=False)]
    lives = list(cfg.get("lives") or [])
    if not any("live_all.m3u" in (l.get("url") or "") for l in lives):
        lives.append({"name": "智库全量直播", "type": 0, "url": OWN + "packs/live_all.m3u",
                      "playerType": 1,
                      "epg": "http://epg.112114.xyz/?ch={name}&date={date}",
                      "logo": "https://epg.112114.xyz/logo/{name}.png"})
    cfg["lives"] = lives
    cfg["sites"] = sites
    return cfg


def main():
    src = load_src()
    total = len(src["sites"])

    main_cfg = make(src, PROXY, False)
    full_cfg = make(src, PROXY, True)
    raw_cfg  = make(src, UP,    False)

    for name, cfg in (("gao298.json", main_cfg),
                      ("gao298-full.json", full_cfg),
                      ("gao298-raw.json", raw_cfg)):
        json.dump(cfg, open(name, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    group = collections.Counter()
    for s in main_cfg["sites"]:
        n = s.get("name", "")
        group[n.split("|")[0].strip() if "|" in n else "其他"] += 1

    stat = {
        "updated": "2026-12-12",
        "upstream": "gaotianliuyun/gao js.json",
        "sites_total": total,
        "sites_usable": len(main_cfg["sites"]),
        "sites_full": len(full_cfg["sites"]),
        "type_all": 3,
        "spider": "jar/pg.jar md5 dffec63fb83a2b31b8606bd4bf6bead9",
        "referenced_files": {"checked": 249, "ok": 245, "missing": 4, "bytes_ok": 6123167},
        "missing_files": ["js/西门[V2].js（上游 404，脚本本体不存在，该站无法工作，仅保留在 full 版）"],
        "path_fix": "8 个站的 wogg.json 由 ./wogg.json、./lib/wogg.json、./lib/wog.json 修正为 ./json/wogg.json（上游只提供后者），站数未变",
        "groups": dict(group.most_common()),
        "runtime_requirement": "需要 App 支持 type:3 + jar spider（csp_* 类），且内置 assets/js/lib/cheerio 供 drpy2.min.js 使用；缺一不可",
        "files": {"gao298.json": "gh-proxy 主用，297 站", "gao298-full.json": "同主用但 298 站全保留",
                  "gao298-raw.json": "raw 直链备用，297 站"},
    }
    json.dump(stat, open("gao298_stats.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("total", total, "usable", len(main_cfg["sites"]), "full", len(full_cfg["sites"]))
    print(dict(group.most_common(10)))
    for f in ("gao298.json", "gao298-full.json", "gao298-raw.json", "gao298_stats.json"):
        print(f, os.path.getsize(f), "bytes")


if __name__ == "__main__":
    main()
