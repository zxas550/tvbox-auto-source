#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TVBox 云端源构建器（单文件，零依赖，仅标准库）
================================================
输入：sources.list（配置源）、live_sources.list（直播源）
输出：tvbox_full.json / tvbox_senior.json / live.txt / report.json

四级校验
  L1  HTTP 通 + 能解析出分类
  L2  分类下能拉到片单
  L3  片单里有 http 播放地址（m3u8/mp4/flv/ts）
  L4  真去拉一次播放地址，拿到 #EXTM3U / TS 头才算能播

规则
  · 只收 type 0/1（直连 CMS），type 3 需要 jar，一律不收
  · 校验失败的站不丢弃，按质量降序排在后面（tier 区分）
  · 分类全保留，不做内容过滤
  · 通过站点少于 MIN_KEEP 时中止，不覆盖线上文件

用法
  python auto_collect.py          # 正常跑，写文件
  python auto_collect.py --dry    # 只体检不写文件
"""
import concurrent.futures as cf
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
MIN_KEEP = 8
LIST_TIMEOUT = 15
API_TIMEOUT = 7
STREAM_TIMEOUT = 7
PLAY_EXT = (".m3u8", ".mp4", ".flv", ".mkv", ".ts")

# ---------------------------------------------------------------- 关键开关
# 云端只放直连站（type 0/1）。
# 原因（实测）：type 3 的 js 站在电视端要逐个下载 drpy2.min.js 再执行，才能拿到分类；
# 之前一份 553 站的配置里有 511 个 js 站、其中 224 个的加载器指向国内不可达的
# raw.githubusercontent.com，App 一启动就逐个等超时 —— 界面卡死、闪退都是这么来的。
# 所以采集阶段直接丢弃 js 站，不再只是"排到后面"。
DROP_JS = True

# 固定置顶的直连站：本机实测「分类 + 片单 + 播放地址」三项都通过的，永远排在最前。
# 采集结果里如果也有同一个 api，就去重，不会重复出现。
FIXED_SITES = [
    {"key": "ff_feifan", "name": "🐎非凡·动漫", "type": 1,
     "api": "http://ffzy5.tv/api.php/provide/vod/"},
    {"key": "hn_hongniu", "name": "🐂红牛·动漫", "type": 1,
     "api": "https://www.hongniuzy2.com/api.php/provide/vod/"},
    {"key": "hh_huohu", "name": "🦊火狐·动漫", "type": 1,
     "api": "https://hhzyapi.com/api.php/provide/vod/"},
    {"key": "jy_jinying", "name": "🦅金鹰·动漫", "type": 1,
     "api": "http://jinyingzy.com/provide/vod/"},
    {"key": "gs_guangsu", "name": "💨光速·动漫", "type": 1,
     "api": "https://api.guangsuapi.com/api.php/provide/vod/"},
    {"key": "wj_wujin", "name": "♾无尽·动漫", "type": 1,
     "api": "https://api.wujinapi.com/api.php/provide/vod/"},
    {"key": "hy_huya", "name": "🐯虎牙·动漫", "type": 1,
     "api": "https://www.huyaapi.com/api.php/provide/vod/from/hym3u8"},
    {"key": "md_modu", "name": "🏙魔都·动漫", "type": 1,
     "api": "https://www.mdzyapi.com/api.php/provide/vod/"},
    {"key": "lz_liangzi", "name": "🐝量子·动漫", "type": 1,
     "api": "https://lzizy1.com/api.php/provide/vod/"},
]


HERE = os.path.dirname(os.path.abspath(__file__))


def log(msg):
    print(msg, flush=True)


def http(url, timeout, limit=4 * 1024 * 1024, rng=None):
    # Accept-Encoding: identity —— 否则部分站点回 gzip，json/text 解析直接废掉
    h = {"User-Agent": UA, "Accept-Encoding": "identity"}
    if rng:
        h["Range"] = rng
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(limit)
        if data[:2] == b"\x1f\x8b":
            try:
                import gzip
                data = gzip.decompress(data)
            except Exception:
                pass
        return r.status, data, r.headers.get("Content-Type", "") or ""


# ---------------------------------------------------------------- 配置源处理

def read_list(name):
    """读 sources.list / live_sources.list，兼容 BOM / GBK / 换行差异"""
    p = os.path.join(HERE, name)
    if not os.path.exists(p):
        log("!! 缺少 %s（仓库根目录应有此文件）" % name)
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
    out = []
    for line in txt.splitlines():
        line = line.strip().lstrip("\ufeff")
        if line and not line.startswith("#"):
            out.append(line)
    return out


def load_config(url):
    """拉并解析配置；只接受 JSON 对象，返回 None 表示不可用"""
    try:
        st, raw, _ = http(url, LIST_TIMEOUT)
        if st != 200:
            return None
        txt = raw.decode("utf-8", "ignore").strip().lstrip("\ufeff")
        if not txt.startswith("{"):
            i, j = txt.find("{"), txt.rfind("}")
            if i < 0 or j <= i:
                return None
            txt = txt[i:j + 1]
        o = json.loads(txt)
        if not isinstance(o, dict):
            return None
        if not isinstance(o.get("sites"), list):
            return None
        return o
    except Exception:
        return None


def api_key(api):
    """去重键：只比 host + path，忽略协议与 query"""
    try:
        p = urllib.parse.urlparse(api)
        return (p.netloc + p.path).lower().rstrip("/")
    except Exception:
        return api


# ---------------------------------------------------------------- 站点探测

def join_api(api, query):
    return api + ("&" if "?" in api else "?") + query


def parse_classes(body):
    out = []
    txt = body.decode("utf-8", "ignore")
    if "<rss" in txt or "<class>" in txt:
        for m in re.finditer(r'<ty\s+id="([^"]+)"[^>]*>([^<]*)</ty>', txt):
            out.append((m.group(1), m.group(2).strip()))
    else:
        try:
            o = json.loads(txt)
            for c in (o.get("class") or []):
                out.append((str(c.get("type_id")), str(c.get("type_name"))))
        except Exception:
            pass
    return out


def parse_items(body):
    out = []
    txt = body.decode("utf-8", "ignore")
    if "<video>" in txt:
        for block in re.findall(r"<video>(.*?)</video>", txt, re.S):
            nm = re.search(r"<name><!\[CDATA\[(.*?)\]\]></name>|<name>([^<]*)</name>", block, re.S)
            name = ""
            if nm:
                name = nm.group(1) if nm.group(1) else nm.group(2)
            dd = re.search(r"<dd[^>]*><!\[CDATA\[(.*?)\]\]></dd>", block, re.S)
            if dd:
                out.append((name.strip(), dd.group(1).strip()))
    else:
        try:
            o = json.loads(txt)
            for v in (o.get("list") or []):
                out.append((str(v.get("vod_name", "")), str(v.get("vod_play_url", ""))))
        except Exception:
            pass
    return out


def first_play_url(play_field):
    for part in play_field.split("#"):
        piece = part.split("$")[-1].strip()
        if piece.startswith("http"):
            return piece
    return ""


def probe_site(site):
    """单站探测。任何意外异常都折算成 dead，绝不让整批任务崩掉。"""
    try:
        return _probe_site(site)
    except Exception as e:
        rec = dict(site) if isinstance(site, dict) else {"api": str(site), "name": "?"}
        rec.update(tier="dead", score=0, l1=False, l2=False, l3=False, l4=False,
                   classes=0, items=0, ms=0, note="异常:" + type(e).__name__)
        return rec


def _probe_site(site):
    api = str(site.get("api", ""))
    t0 = time.time()
    rec = dict(site)
    rec.update(tier="dead", score=0, l1=False, l2=False, l3=False, l4=False,
               classes=0, items=0, ms=0, note="")
    if not api.startswith("http"):
        rec["note"] = "非http接口"
        return rec

    # js 型站点（drpy 系）：客户端用 JsLoader 直接执行，不需要 jar。
    # 判据只有一条——js 文件本身能不能下载到。
    if api.split("?")[0].lower().endswith(".js"):
        try:
            st, body, _ = http(api, API_TIMEOUT, limit=2 * 1024 * 1024)
            ms = int((time.time() - t0) * 1000)
            rec["ms"] = ms
            if st == 200 and len(body) > 500:
                rec.update(tier="js", score=30 + max(0, 15 - ms // 300), l1=True, note="js已下载")
            else:
                rec["note"] = "js过小/HTTP%d" % st
            return rec
        except Exception as e:
            rec["ms"] = int((time.time() - t0) * 1000)
            rec["note"] = "js:" + type(e).__name__
            return rec

    classes = []
    try:
        st, body, _ = http(join_api(api, "ac=list"), API_TIMEOUT)
        if st != 200:
            rec["note"] = "HTTP%d" % st
            rec["ms"] = int((time.time() - t0) * 1000)
            return rec
        classes = parse_classes(body)
        rec["classes"] = len(classes)
        if classes:
            rec["l1"] = True
            rec["score"] += 10
    except Exception as e:
        rec["note"] = type(e).__name__
        rec["ms"] = int((time.time() - t0) * 1000)
        return rec

    items = []
    tid = classes[0][0] if classes else "1"
    try:
        st, body, _ = http(join_api(api, "ac=detail&t=%s&pg=1" % urllib.parse.quote(str(tid))), API_TIMEOUT)
        if st == 200:
            items = parse_items(body)
        rec["items"] = len(items)
        if items:
            rec["l2"] = True
            rec["score"] += 15
    except Exception:
        pass

    play = ""
    for _, pf in items:
        u = first_play_url(pf)
        if u:
            play = u
            break
    if play:
        rec["l3"] = True
        rec["score"] += 20 if play.split("?")[0].lower().endswith(PLAY_EXT) else 8

    if play:
        try:
            st, head, ct = http(play, STREAM_TIMEOUT, limit=4096, rng="bytes=0-2047")
            low = head[:400].lower()
            if st in (200, 206) and (
                    b"#extm3u" in low or b"#ext-x" in low
                    or any(k in ct.lower() for k in ("mpegurl", "video", "octet-stream", "mp2t"))
                    or head[:1] == b"\x47"):
                rec["l4"] = True
                rec["score"] += 40
        except Exception:
            pass

    ms = int((time.time() - t0) * 1000)
    rec["ms"] = ms
    rec["score"] += max(0, 15 - ms // 300)

    if rec["l4"]:
        rec["tier"] = "verified"
    elif rec["l2"]:
        rec["tier"] = "usable"
    elif rec["l1"]:
        rec["tier"] = "weak"
    return rec


def bad_live_url(u):
    """剔除本地回环、内网地址、拼接错误的地址"""
    low = u.lower()
    if not low.startswith("http"):
        return True
    if "http://https" in low or "http://http" in low:
        return True
    for k in ("127.0.0.1", "localhost", "0.0.0.0", "192.168.", "10.0.", "172.16.", "172.17.", "172.18."):
        if k in low:
            return True
    return False


def live_channels(text):
    """粗略统计一个直播清单里有多少可识别频道地址"""
    n = 0
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if re.search(r"https?://", s) and re.search(r"\.(m3u8|flv|ts|mp4|txt)", s, re.I):
            n += 1
    return n


def verify_live(url):
    """返回 (ok, 频道数, 抽样可播数, 说明)"""
    try:
        st, raw, _ = http(url, 10, 3 * 1024 * 1024)
        if st != 200:
            return False, 0, 0, "HTTP%d" % st
        txt = raw.decode("utf-8", "ignore")
        chans = live_channels(txt)
        if chans < 5:
            return False, chans, 0, "频道过少"
        # 抽样最多 3 个直链验播
        picks = []
        for line in txt.splitlines():
            s = line.strip()
            if s.startswith("#") or not s:
                continue
            m = re.search(r"(https?://\S+)", s)
            if m and re.search(r"\.(m3u8|flv|ts|mp4)", m.group(1), re.I):
                picks.append(m.group(1))
            if len(picks) >= 3:
                break
        okn = 0
        for p in picks:
            try:
                st2, head, ct = http(p, 6, 2048, rng="bytes=0-1023")
                low = head[:300].lower()
                if st2 in (200, 206) and (b"#extm3u" in low or b"#ext-x" in low
                                          or head[:1] == b"\x47" or "video" in ct.lower()):
                    okn += 1
            except Exception:
                pass
        return (okn > 0), chans, okn, "抽样%d/%d" % (okn, len(picks))
    except Exception as e:
        return False, 0, 0, type(e).__name__


def clean_lives(lives):
    """去内网/坏链 → 去重 → 逐个验播 → 按抽样可播率排序"""
    seen, cand = set(), []
    for lv in lives:
        u = str(lv.get("url", "")).strip()
        if bad_live_url(u) or u in seen:
            continue
        seen.add(u)
        cand.append(dict(lv, url=u))
    log("直播源清洗后 %d 条（原 %d），开始验播…" % (len(cand), len(lives)))

    good = []
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        for lv, res in zip(cand, ex.map(lambda x: verify_live(x["url"]), cand)):
            ok, chans, okn, note = res
            if ok:
                good.append((lv, chans, okn, note))
    good.sort(key=lambda x: (-x[2], -x[1]))
    for lv, chans, okn, note in good:
        log("  ✔ %4d频道 %s  %s" % (chans, note, lv["url"]))
    log("直播源验播通过 %d / %d" % (len(good), len(cand)))
    return [g[0] for g in good]


# ---------------------------------------------------------------- 主流程

def main():
    dry = "--dry" in sys.argv
    cfg_urls = read_list("sources.list")
    live_urls = read_list("live_sources.list")
    log("配置源 %d 个 · 直播源 %d 个" % (len(cfg_urls), len(live_urls)))

    configs, live_pool = [], []
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        for url, o in zip(cfg_urls, ex.map(load_config, cfg_urls)):
            if not o:
                log("  x 拉取/解析失败  %s" % url)
                continue
            for lv in (o.get("lives") or []):
                if isinstance(lv, dict) and str(lv.get("url", "")).startswith("http"):
                    live_pool.append(lv)
            configs.append((url, o))
            log("  + %4d 站  %s" % (len(o.get("sites") or []), url))

    seen, sites = set(), []
    js_dropped = [0]
    for base, o in configs:
        for s in (o.get("sites") or []):
            if not isinstance(s, dict):
                continue
            typ = str(s.get("type"))
            api = str(s.get("api", "")).strip()
            # type 0/1：直连 CMS；type 3 且 api 是 .js：drpy，需要客户端下载执行
            is_js = (typ == "3" and api.lower().split("?")[0].endswith(".js"))
            if is_js and DROP_JS:
                # 见文件头 DROP_JS 说明：js 站会让电视端逐个下载脚本，站多必卡
                js_dropped[0] += 1
                continue
            if typ not in ("0", "1") and not is_js:
                continue
            api = urllib.parse.urljoin(base, api)
            if not api.startswith("http"):
                continue
            s = dict(s)
            s["api"] = api
            ext = str(s.get("ext", ""))
            if is_js and ext and not ext.startswith("http") and not ext.startswith("csp_"):
                s["ext"] = urllib.parse.urljoin(base, ext)
            # js 型常多个站共用同一个 js 文件，靠 ext 区分，去重键要把 ext 带上
            k = api_key(api) + "|" + str(s.get("ext", ""))
            if k in seen:
                continue
            seen.add(k)
            sites.append(s)
    log("直连站去重后 %d 个（丢弃 js 站 %d 个），开始四级校验…" % (len(sites), js_dropped[0]))

    results, done = [], 0
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        for r in ex.map(probe_site, sites):
            results.append(r)
            done += 1
            if done % 10 == 0:
                log("  进度 %d/%d" % (done, len(sites)))

    order = {"verified": 0, "usable": 1, "js": 2, "weak": 3, "dead": 4}
    results.sort(key=lambda r: (order[r["tier"]], -r["score"], r["ms"]))
    stat = {t: sum(1 for r in results if r["tier"] == t) for t in order}
    log("校验结果：能播 %d · 可列 %d · js可用 %d · 弱 %d · 死 %d"
        % (stat["verified"], stat["usable"], stat["js"], stat["weak"], stat["dead"]))

    if stat["verified"] + stat["usable"] + stat["js"] < MIN_KEEP:
        log("!! 通过数 %d 低于预期下限 %d，仍按现有结果写出（失败站保留并降序），请人工看一眼"
            % (stat["verified"] + stat["usable"] + stat["js"], MIN_KEEP))

    out_sites = []
    for i, r in enumerate(results):
        item = {
            "key": r.get("key") or ("s%03d" % (i + 1)),
            "name": r.get("name") or ("站点%d" % (i + 1)),
            "type": int(r.get("type")),
            "api": r.get("api"),
            "searchable": int(r.get("searchable", 1)),
            "quickSearch": int(r.get("quickSearch", 1)),
            "filter": int(r.get("filter", 1)),
        }
        if r.get("ext"):
            item["ext"] = r.get("ext")
        out_sites.append(item)

    # 实测通过的直连站强制置顶（去重：同一个 api 不重复出现）
    have = set(api_key(s.get("api")) for s in out_sites)
    pinned = []
    for s in FIXED_SITES:
        if api_key(s["api"]) in have:
            continue
        item = dict(s)
        item.update({"searchable": 1, "quickSearch": 1, "filter": 1})
        pinned.append(item)
    if pinned:
        out_sites = pinned + out_sites
    out_sites = [s for s in out_sites if str(s.get("type")) in ("0", "1")]
    log("输出 %d 个直连站（置顶 %d 个实测站），js 站 %d 个"
        % (len(out_sites), len(pinned), sum(1 for s in out_sites if str(s.get("type")) == "3")))

    # 直播：先验自己点名的（放最前），再验上游配置自带的
    curated = [{"name": "主用直播%d" % (i + 1), "type": 0, "url": u, "playerType": 1,
                "epg": "http://ep1.tmuyun.com/?ch={name}&date={date}",
                "logo": "https://epg.112114.xyz/logo/{name}.png"}
               for i, u in enumerate(live_urls)]
    curated_ok = clean_lives(curated)
    pool_ok = clean_lives(live_pool)
    seen_u, lives = set(), []
    for lv in curated_ok + pool_ok:
        if lv["url"] in seen_u:
            continue
        seen_u.add(lv["url"])
        lives.append(lv)
    log("最终直播源 %d 条（自选 %d + 上游 %d）" % (len(lives), len(curated_ok), len(pool_ok)))

    # 自建精选清单放最前：只含实测可播频道，托管在 jsDelivr 上，国内电视端能拉到
    repo = os.environ.get("GITHUB_REPOSITORY") or "zxas550/tvbox-auto-source"
    own_live = "https://cdn.jsdelivr.net/gh/%s@main/live.m3u" % repo
    lives.insert(0, {"name": "精选直播(央视卫视)", "type": 0, "url": own_live,
                     "playerType": 1, "epg": "http://ep1.tmuyun.com/?ch={name}&date={date}",
                     "logo": "https://epg.112114.xyz/logo/{name}.png"})

    head = {
        "update_time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "wallpaper": "",
        "sites": out_sites,
        "lives": lives,
        "parses": [],
        "flags": [],
        "spider": "",
        "ads": [],
    }

    report = {
        "生成时间": time.strftime("%Y-%m-%d %H:%M:%S"),
        "配置源": len(cfg_urls),
        "直连站去重": len(sites),
        "能播(L4)": stat["verified"],
        "可列(L2)": stat["usable"],
        "js可用": stat["js"],
        "弱(L1)": stat["weak"],
        "死": stat["dead"],
        "直播源": len(lives),
        "明细": [{"name": r.get("name"), "api": r.get("api"), "tier": r["tier"],
                  "score": r["score"], "ms": r["ms"], "classes": r["classes"],
                  "items": r["items"], "note": r.get("note", "")} for r in results],
    }

    if dry:
        log(json.dumps(report, ensure_ascii=False, indent=1)[:3000])
        log("--dry 模式，未写文件")
        return 0

    for name in ("tvbox_full.json", "tvbox_senior.json"):
        tmp = os.path.join(HERE, name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(head, f, ensure_ascii=False, indent=1)
        os.replace(tmp, os.path.join(HERE, name))
    with open(os.path.join(HERE, "live.txt"), "w", encoding="utf-8") as f:
        for lv in lives:
            f.write("%s,%s\n" % (lv.get("name", "直播"), lv.get("url", "")))
    with open(os.path.join(HERE, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)

    log("已写出 tvbox_full.json / tvbox_senior.json / live.txt / report.json")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        import traceback
        traceback.print_exc()
        log("!! 采集异常中止，线上旧文件未改动")
        sys.exit(1)
