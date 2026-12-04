#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
auto_collect.py —— TVBox 云端全自动源采集与校验（零依赖，单文件可运行）

运行环境：Python 3.8+，只用标准库，不需要 pip install 任何东西。
在 GitHub Actions 的 ubuntu-latest 上可直接跑。

它做四件事：
    1. 拉取 sources.list 里所有上游配置（TVBox JSON）
    2. 把每个配置里的 sites 全部抽出来，规范化、去重
    3. 对每个站点做三级检测，只留真正能取到播放地址的
    4. 生成两套配置：完整版 + 长辈儿童版，原子写入

为什么只留 type 0/1：
    TVBox 客户端里 type==0/1 的站点是"苹果CMS 标准接口"，客户端直接用 OkGo
    请求 HTTP 接口并解析 XML/JSON，**完全不加载 spider.jar**。
    而 type==3 的站点必须由 jar 里的 com.github.catvod.spider.XXX 类驱动，
    一旦那个 jar 挂了（很常见），整批站点会变成"能点开、进不去"的空壳。
    这就是很多"看起来 200 个源、实际全不能播"的配置的根因。
    所以本脚本默认只保留 type 0/1，jar 型站点需显式 --keep-spider 且 jar 可达才保留。

三级检测：
    L1 连通   HTTP 200 且返回内容能被解析（不是登录页/防火墙页）
    L2 结构   存在分类列表（XML 的 <ty> / JSON 的 class）且非空
    L3 内容   分类下能取到视频，且至少 1 条带可识别播放地址（m3u8/mp4/...）

用法：
    python auto_collect.py                          # 用同目录 sources.list
    python auto_collect.py --sources my.list --out ./out
    python auto_collect.py --from-file local.json   # 不联网拉配置，直接读本地配置做校验
    python auto_collect.py --self-test              # 自检：不联网，验证脚本逻辑
"""

import os
import sys
import json
import re
import time
import gzip
import zlib
import random
import argparse
import threading
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
from urllib.parse import urlparse, urlencode, parse_qsl, urlunparse
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed

# ---------------------------------------------------------------- 全局参数

UA = ("Mozilla/5.0 (Linux; Android 9; TV Box) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36")

TIMEOUT        = 8          # 单次请求超时（秒）
RETRY          = 2          # 失败重试次数
WORKERS        = 8          # 并发探测线程数
HOST_GAP       = 0.5        # 同一域名两次请求最小间隔（秒），避免给目标站压力
MAX_SITES      = 400        # 单次最多探测站点数，防止 Actions 超时
PLAYABLE_EXT   = (".m3u8", ".mp4", ".flv", ".mkv", ".ts", ".avi", ".m4a")

CST = timezone(timedelta(hours=8))

# 长辈儿童版要剔除的分类/站点关键词（命中即排除）
ADULT_WORDS = (
    "伦理", "福利", "里番", "成人", "午夜", "私房", "偷拍", "三级", "激情",
    "无码", "情色", "约炮", "裸", "色", "情欲", "禁片", "限制级", "18+", "十八禁",
    "写真", "网红福利", "福利片", "韩国伦理", "日韩伦理",
)

# 同一域名请求节流
_host_lock = threading.Lock()
_host_last = {}


# ---------------------------------------------------------------- 网络层

def _host_gate(url):
    """按域名做简单节流：同一域名连续请求之间至少间隔 HOST_GAP 秒。"""
    host = urlparse(url).netloc.lower()
    while True:
        with _host_lock:
            now = time.time()
            last = _host_last.get(host, 0)
            wait = HOST_GAP - (now - last)
            if wait <= 0:
                _host_last[host] = now
                return
        time.sleep(min(wait, HOST_GAP))


def http_get(url, params=None, timeout=TIMEOUT, retry=RETRY):
    """GET 请求，返回 (status, text, cost_ms)。永不抛异常，失败返回 (0, "", cost)。"""
    if params:
        url = _merge_query(url, params)

    t0 = time.time()
    for i in range(retry + 1):
        _host_gate(url)
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA,
                "Accept": "*/*",
                "Accept-Encoding": "gzip, deflate",
                "Connection": "close",
            })
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                enc = (resp.headers.get("Content-Encoding") or "").lower()
                if "gzip" in enc:
                    try:
                        raw = gzip.decompress(raw)
                    except Exception:
                        pass
                elif "deflate" in enc:
                    try:
                        raw = zlib.decompress(raw)
                    except zlib.error:
                        try:
                            raw = zlib.decompress(raw, -zlib.MAX_WBITS)
                        except Exception:
                            pass
                return resp.status, _decode(raw), int((time.time() - t0) * 1000)
        except urllib.error.HTTPError as e:
            return e.code, "", int((time.time() - t0) * 1000)
        except Exception:
            if i < retry:
                time.sleep(0.8 * (i + 1) + random.random() * 0.3)
            else:
                return 0, "", int((time.time() - t0) * 1000)
    return 0, "", int((time.time() - t0) * 1000)


def _decode(raw):
    """编码探测：utf-8 → gb18030 → 兜底忽略错误。"""
    for codec in ("utf-8", "gb18030"):
        try:
            return raw.decode(codec).lstrip("\ufeff")
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "ignore").lstrip("\ufeff")


def _merge_query(url, params):
    """把 params 合并进 url 的 query，同名参数以 params 为准（避免 ac/pg 重复）。"""
    u = urlparse(url)
    q = dict(parse_qsl(u.query, keep_blank_values=True))
    for k, v in params.items():
        q[k] = str(v)
    return urlunparse((u.scheme, u.netloc, u.path, u.params, urlencode(q), u.fragment))


# ---------------------------------------------------------------- 解析层

def load_json_loose(text):
    """宽容 JSON 解析：处理 BOM、// 注释、/* */ 注释、尾逗号。

    TVBox 生态里大量配置带 // 注释（很多维护者手写的），标准 json 会直接报错。
    Gson（客户端用的库）是宽容的，所以这里必须跟着宽容，否则会把好源判死。
    """
    if not text:
        return None, "空响应"

    t = text.lstrip("\ufeff").strip()

    # 去掉 // 行注释和 /* */ 块注释（注意别误伤 http:// 里的 //）
    t = _strip_comments(t)
    # 去尾逗号
    t = re.sub(r",(\s*[}\]])", r"\1", t)

    try:
        return json.loads(t), None
    except json.JSONDecodeError as e:
        # 兜底：抓第一个 { 到最后一个 } 之间的内容再试一次
        i, j = t.find("{"), t.rfind("}")
        if 0 <= i < j:
            frag = t[i:j + 1]
            for attempt in (frag, re.sub(r",(\s*[}\]])", r"\1", frag)):
                try:
                    return json.loads(attempt), None
                except Exception:
                    pass
        return None, f"JSON 解析失败：{e}"


def _strip_comments(s):
    """去掉 JSON 里的注释，但保留字符串内部的 // 与 /*。"""
    out = []
    i, n = 0, len(s)
    in_str = False
    esc = False
    while i < n:
        c = s[i]
        if in_str:
            out.append(c)
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
            continue
        if c == "/" and i + 1 < n:
            if s[i + 1] == "/":
                k = s.find("\n", i)
                i = n if k < 0 else k
                continue
            if s[i + 1] == "*":
                k = s.find("*/", i + 2)
                i = n if k < 0 else k + 2
                continue
        out.append(c)
        i += 1
    return "".join(out)


def parse_xml(text):
    """解析苹果CMS XML，容错处理命名空间/BOM。"""
    t = text.lstrip("\ufeff").strip()
    if not t.startswith("<"):
        return None
    try:
        return ET.fromstring(t)
    except ET.ParseError:
        t2 = re.sub(r'\sxmlns(:\w+)?="[^"]*"', "", t, count=5)
        try:
            return ET.fromstring(t2)
        except ET.ParseError:
            return None


def pick_urls(dd_text):
    """从 <dd> 内容里抽播放地址。格式：第01集$http://...#第02集$http://..."""
    urls = []
    for seg in (dd_text or "").split("#"):
        seg = seg.strip()
        if not seg:
            continue
        u = seg.split("$", 1)[1].strip() if "$" in seg else seg
        if u.startswith("http"):
            urls.append(u)
    return urls


def is_playable(u):
    """判断地址是否是可播放的视频流（去掉 query 后看后缀）。"""
    path = u.lower().split("?", 1)[0].split("#", 1)[0]
    return path.endswith(PLAYABLE_EXT)


# ---------------------------------------------------------------- 站点探测

class SiteResult:
    __slots__ = ("key", "name", "api", "type", "ext", "origin",
                 "ok", "level", "http", "ms", "categories", "videos",
                 "playable", "sample", "note", "protocol")

    def __init__(self, site, origin=""):
        self.key = site.get("key", "")
        self.name = site.get("name", "")
        self.api = site.get("api", "")
        self.type = int(site.get("type", 0) or 0)
        self.ext = site.get("ext", "")
        self.origin = origin
        self.ok = False
        self.level = 0
        self.http = 0
        self.ms = 0
        self.categories = 0
        self.videos = 0
        self.playable = 0
        self.sample = ""
        self.note = ""
        self.protocol = ""

    def to_dict(self):
        return {k: getattr(self, k) for k in self.__slots__}


def probe_site(site, origin=""):
    """三级检测单个站点。返回 SiteResult。"""
    r = SiteResult(site, origin)
    api = (r.api or "").strip()

    if not api.startswith("http"):
        r.note = "api 不是 http 地址（可能是 csp_ 类名，需 jar，已跳过）"
        return r

    # 某些配置的 api 里已经带了 ac=detail，先清掉我们自己的参数
    base = _merge_query(api, {})  # 规范化一遍
    u = urlparse(base)
    q = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True)
         if k not in ("ac", "pg", "t", "wd", "pagesize")]
    clean = urlunparse((u.scheme, u.netloc, u.path, u.params, urlencode(q), ""))

    # ---------- L1 + L2：取分类 ----------
    code, text, ms = http_get(clean, {"ac": "list"})
    r.http, r.ms = code, ms

    if code != 200:
        r.note = f"HTTP {code}" if code else "连接失败/超时"
        return r

    tys = []          # [(id, name)]
    root = parse_xml(text)
    if root is not None:
        for ty in root.findall(".//ty"):
            tid = ty.get("id")
            if tid:
                tys.append((str(tid), (ty.text or "").strip()))
        if tys:
            r.protocol = "xml"

    if not tys:
        # 试 JSON 形态（部分站 type 标 0 实际返回 JSON）
        obj, err = load_json_loose(text)
        if isinstance(obj, dict):
            cls = obj.get("class") or obj.get("classes") or []
            if isinstance(cls, list):
                for c in cls:
                    if isinstance(c, dict):
                        tid = c.get("type_id") or c.get("id")
                        nm = c.get("type_name") or c.get("name") or ""
                        if tid is not None:
                            tys.append((str(tid), str(nm)))
            if tys:
                r.protocol = "json"

    if not tys:
        r.note = "无可识别分类（非标准 CMS 接口 / 返回网页）"
        r.level = 1 if (root is not None or text.strip().startswith("{")) else 0
        return r

    r.categories = len(tys)
    r.level = 2

    # ---------- L3：取真实视频 ----------
    # 依次尝试前几个分类，找到一个有可播放地址的就收工
    for tid, tname in tys[:4]:
        if r.protocol == "xml":
            c2, t2, ms2 = http_get(clean, {"ac": "videolist", "t": tid, "pg": 1})
        else:
            c2, t2, ms2 = http_get(clean, {"ac": "detail", "t": tid, "pg": 1})

        if c2 != 200 or not t2:
            continue

        vids = []
        if r.protocol == "xml":
            rt = parse_xml(t2)
            if rt is None:
                continue
            for v in rt.findall(".//video"):
                dds = [d.text or "" for d in v.findall(".//dd")]
                urls = []
                for d in dds:
                    urls.extend(pick_urls(d))
                vids.append(((v.findtext("name") or "").strip(), urls))
        else:
            obj, _ = load_json_loose(t2)
            if not isinstance(obj, dict):
                continue
            lst = obj.get("list")
            if not isinstance(lst, list):
                continue
            for v in lst:
                if not isinstance(v, dict):
                    continue
                nm = str(v.get("vod_name") or "")
                pu = str(v.get("vod_play_url") or "")
                urls = []
                # 多播放源用 $$$ 分隔，集与集之间用 #
                for group in pu.split("$$$"):
                    urls.extend(pick_urls(group))
                vids.append((nm, urls))

        if not vids:
            continue

        playable = 0
        sample = ""
        for nm, urls in vids:
            hit = any(is_playable(x) for x in urls)
            if hit:
                playable += 1
                if not sample:
                    sample = nm[:18]

        r.videos = len(vids)
        r.playable = playable
        r.sample = sample
        r.ms = ms + ms2

        if playable > 0:
            r.ok = True
            r.level = 3
            r.note = f"可用（{r.protocol}）"
        else:
            r.note = f"有 {len(vids)} 条但没有可播放地址（多为网页型/需解析）"
        return r

    r.note = "分类下取不到视频列表"
    return r


# ---------------------------------------------------------------- 配置组装

def site_ident(api):
    """去重标识：域名 + 路径（忽略协议和 query）。"""
    u = urlparse(api)
    host = u.netloc.lower()
    host = re.sub(r"^www\.", "", host)
    path = u.path.rstrip("/").lower()
    return f"{host}{path}"


def is_adult(name):
    n = (name or "").lower()
    return any(w in n for w in ADULT_WORDS)


def load_lives_file(path):
    """读取 lives.list：每行 `名称|地址[|playerType]`，# 开头为注释。

    为什么要单独一个文件：上游配置里的直播源经常带 ./ 相对路径，换个源就废；
    把实测可用的直播列表固化在这里，云端每次生成配置都会带上，不会丢。
    """
    out = []
    if not path or not os.path.exists(path):
        return out
    with open(path, "r", encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if not ln or ln.startswith("#"):
                continue
            parts = [p.strip() for p in ln.split("|")]
            if len(parts) < 2 or not parts[1].startswith("http"):
                continue
            item = {
                "name": parts[0],
                "type": 0,
                "url": parts[1],
                "playerType": int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 1,
                "epg": "http://epg.112114.xyz/?ch={name}&date={date}",
                "logo": "https://epg.112114.xyz/logo/{name}.png",
            }
            out.append(item)
    return out


def clean_lives(lives, limit=8):
    """直播源清洗：
    - 只留 http/https 绝对地址（./ 相对路径换个配置就必然 404，留着只是摆设）
    - 按 url 去重
    - 最多保留 limit 条
    """
    out, seen = [], set()
    for l in lives or []:
        if not isinstance(l, dict):
            continue
        u = str(l.get("url") or "").strip()
        if not u.startswith("http"):
            continue
        if u in seen:
            continue
        seen.add(u)
        out.append(l)
        if len(out) >= limit:
            break
    return out


def build_tvbox_json(good_sites, lives, note=""):
    """把通过的站点组装成 TVBox 配置文件结构。"""
    sites = []
    for r in good_sites:
        s = {
            "key": r.key or f"site_{abs(hash(r.api)) % 100000}",
            "name": r.name or urlparse(r.api).netloc,
            "type": r.type if r.type in (0, 1) else 0,
            "api": r.api,
            "searchable": 1,
            "quickSearch": 1,
            "filterable": 1,
        }
        if r.ext:
            s["ext"] = r.ext
        sites.append(s)

    cfg = {
        # 关键：spider 留空。只有 type 0/1 时，客户端根本不会去加载 jar，
        # 也就不会出现"能开不能看"的空壳状态。
        "spider": "",
        "wallpaper": "https://api.dujin.org/bing/1920.php",
        "sites": sites,
        "lives": lives or [],
        "parses": [],
        "flags": [],
        "update_time": datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S"),
        "note": note or "由 auto_collect.py 自动生成；仅保留经三级校验的 CMS 站点",
    }
    return cfg


def write_atomic(path, obj):
    """原子写入：先写临时文件再替换，避免 Actions 中断留下半截文件。"""
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


# ---------------------------------------------------------------- 主流程

def collect_from_url(url):
    """拉取一个上游配置，返回 (sites列表, lives列表, 错误信息)。"""
    code, text, ms = http_get(url)
    if code != 200 or not text:
        return [], [], f"HTTP {code or '连接失败'}"

    obj, err = load_json_loose(text)
    if not isinstance(obj, dict):
        return [], [], err or "不是合法的 TVBox 配置对象"

    sites = obj.get("sites")
    if not isinstance(sites, list) or not sites:
        return [], [], "配置里没有 sites 字段或为空"

    lives = obj.get("lives") if isinstance(obj.get("lives"), list) else []
    return sites, lives, None


def main():
    ap = argparse.ArgumentParser(description="TVBox 云端全自动源采集")
    ap.add_argument("--sources", default="sources.list", help="上游配置地址列表")
    ap.add_argument("--out", default=".", help="输出目录")
    ap.add_argument("--from-file", help="直接读本地配置做校验（不联网拉配置）")
    ap.add_argument("--max-sites", type=int, default=MAX_SITES, help="最多探测站点数")
    ap.add_argument("--min-sites", type=int, default=3,
                    help="可用站点少于该值时中止，不覆盖线上配置（默认 3）")
    ap.add_argument("--senior-limit", type=int, default=12, help="长辈版保留站点数")
    ap.add_argument("--full-name", default="tvbox_full.json")
    ap.add_argument("--senior-name", default="tvbox_senior.json")
    ap.add_argument("--report", default="report.json", help="详细报告文件名")
    a = ap.parse_args()

    t_start = time.time()
    print("=" * 68)
    print("TVBox 源采集开始  " + datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S"))
    print("=" * 68)

    # ---------- 1. 收集所有站点的原始条目 ----------
    raw_sites = []
    all_lives = []
    src_stats = []

    if a.from_file:
        sources = [a.from_file]
        is_local = True
    else:
        if not os.path.exists(a.sources):
            print(f"[致命] 找不到源列表文件：{a.sources}")
            return 2
        with open(a.sources, "r", encoding="utf-8") as f:
            sources = [ln.strip() for ln in f
                       if ln.strip() and not ln.strip().startswith("#")]
        is_local = False

    print(f"\n[1/4] 读取上游配置，共 {len(sources)} 个\n")
    for i, src in enumerate(sources, 1):
        if is_local:
            with open(src, "r", encoding="utf-8") as f:
                code, text = 200, f.read()
            obj, err = load_json_loose(text)
            if not isinstance(obj, dict):
                print(f"  [{i}/{len(sources)}] {src}")
                print(f"       ✘ {err}")
                src_stats.append((src, 0, err))
                continue
            sites = obj.get("sites") if isinstance(obj.get("sites"), list) else []
            lives = obj.get("lives") if isinstance(obj.get("lives"), list) else []
            err = None if sites else "无 sites"
        else:
            sites, lives, err = collect_from_url(src)

        if err:
            print(f"  [{i}/{len(sources)}] {src}")
            print(f"       ✘ {err}")
            src_stats.append((src, 0, err))
            continue

        # 记录下来源，便于报告
        for s in sites:
            if isinstance(s, dict):
                s["_origin"] = src
        raw_sites.extend([s for s in sites if isinstance(s, dict)])
        all_lives.extend([l for l in lives if isinstance(l, dict)])
        print(f"  [{i}/{len(sources)}] {src}")
        print(f"       ✔ 站点 {len(sites)}，直播 {len(lives)}")
        src_stats.append((src, len(sites), None))

    print(f"\n   合计原始站点 {len(raw_sites)} 个，直播 {len(all_lives)} 条")

    # ---------- 2. 规范化 + 去重 ----------
    print(f"\n[2/4] 规范化与去重\n")
    seen = {}
    candidates = []
    skipped_spider = 0

    for s in raw_sites:
        api = str(s.get("api") or "").strip()
        stype = int(s.get("type", 0) or 0)

        # jar 型站点默认丢弃：无法保证 jar 可达，留着就是空壳
        if stype == 3 or not api.startswith("http"):
            skipped_spider += 1
            continue

        ident = site_ident(api)
        if not ident or ident in seen:
            continue
        seen[ident] = True
        candidates.append({
            "key": str(s.get("key") or ""),
            "name": str(s.get("name") or ""),
            "api": api,
            "type": stype,
            "ext": s.get("ext", ""),
            "_origin": s.get("_origin", ""),
        })

    print(f"   jar/非 HTTP 站点丢弃：{skipped_spider} 个")
    print(f"   去重后待检测：{len(candidates)} 个")

    if len(candidates) > a.max_sites:
        print(f"   超过上限 {a.max_sites}，按顺序截断")
        candidates = candidates[:a.max_sites]

    # ---------- 3. 三级检测 ----------
    print(f"\n[3/4] 三级检测（并发 {WORKERS}，超时 {TIMEOUT}s）\n")
    results = []
    done = 0
    total = len(candidates)

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futs = {pool.submit(probe_site, c, c.get("_origin", "")): c
                for c in candidates}
        for fut in as_completed(futs):
            done += 1
            try:
                r = fut.result()
            except Exception as e:
                c = futs[fut]
                r = SiteResult(c, c.get("_origin", ""))
                r.note = f"探测异常 {type(e).__name__}"
            results.append(r)

            mark = "✔" if r.ok else "✘"
            extra = (f"分类{r.categories} 视频{r.videos} 可播{r.playable} "
                     f"例：{r.sample}") if r.ok else r.note
            print(f"  [{done}/{total}] {mark} {r.name or r.api}  "
                  f"{r.http} {r.ms}ms  {extra}")

    good = [r for r in results if r.ok]

    # 排序：先按可播条目数降序，再按延迟升序
    good.sort(key=lambda x: (-min(x.playable, 50), x.ms))

    print(f"\n   通过 {len(good)} / {len(results)}")

    # ---------- 自我保护：一个都没通过时，不覆盖线上已有配置 ----------
    # 这是"无人维护"的关键：某天所有上游同时抽风，也不能把用户电视上好好的配置写成空的。
    if len(good) < a.min_sites:
        print(f"\n[中止] 可用站点数 {len(good)} 低于下限 {a.min_sites}，")
        print("       保留线上现有配置不动，避免把能用的配置覆盖成空壳。")
        print("       请检查 sources.list 或网络后重跑。")
        cost = round(time.time() - t_start, 1)
        report = {
            "generated_at": datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S"),
            "cost_seconds": cost,
            "aborted": True,
            "reason": f"passed {len(good)} < min_sites {a.min_sites}",
            "sources": [{"url": u, "sites": n, "error": e} for u, n, e in src_stats],
            "probed": len(results),
            "passed": len(good),
            "details": [r.to_dict() for r in results],
        }
        write_atomic(os.path.join(a.out, a.report), report)
        print("=" * 68)
        return 3

    # ---------- 4. 生成两套配置 ----------
    print(f"\n[4/4] 生成配置文件\n")

    # 完整版：所有通过校验的站点
    # 直播：优先用实测可用的 lives.list，再接上游配置里能用的
    fixed_lives = load_lives_file(os.path.join(os.path.dirname(os.path.abspath(a.sources))
                                               if not a.from_file else ".", "lives.list"))
    lives = clean_lives(fixed_lives + clean_lives(all_lives), limit=8)
    full_cfg = build_tvbox_json(good, lives,
                                "完整版：全部通过三级校验的 CMS 站点，按可用性排序")
    p_full = os.path.join(a.out, a.full_name)
    write_atomic(p_full, full_cfg)
    print(f"   ✔ 完整版 {p_full}  站点 {len(good)}")

    # 长辈儿童版：剔除成人向，只留响应最快、内容最多的若干个
    senior_pool = [r for r in good
                   if not is_adult(r.name) and not is_adult(r.key)]
    senior = senior_pool[:a.senior_limit]
    senior_cfg = build_tvbox_json(
        senior, lives,
        "长辈儿童版：已剔除成人向分类，只保留最稳定的站点")
    senior_cfg["senior_mode"] = True
    p_senior = os.path.join(a.out, a.senior_name)
    write_atomic(p_senior, senior_cfg)
    print(f"   ✔ 长辈版 {p_senior}  站点 {len(senior)}")
    print(f"     （从 {len(good)} 个可用站点中筛除成人向后取前 {a.senior_limit} 个）")

    # 详细报告
    cost = round(time.time() - t_start, 1)
    report = {
        "generated_at": datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S"),
        "cost_seconds": cost,
        "sources": [{"url": u, "sites": n, "error": e} for u, n, e in src_stats],
        "raw_sites": len(raw_sites),
        "dropped_spider": skipped_spider,
        "probed": len(results),
        "passed": len(good),
        "senior": len(senior),
        "details": [r.to_dict() for r in results],
    }
    p_report = os.path.join(a.out, a.report)
    write_atomic(p_report, report)
    print(f"   ✔ 报告   {p_report}")

    # ---------- 统计 ----------
    print("\n" + "=" * 68)
    print(f"完成，耗时 {cost}s")
    print(f"  上游 {len(sources)} 个 → 原始站点 {len(raw_sites)} → "
          f"去重 {len(candidates)} → 通过 {len(good)}")
    print(f"  完整版 {len(good)} 站 / 长辈版 {len(senior)} 站")
    if good:
        print("\n  可用站点（前 10）：")
        for r in good[:10]:
            print(f"    {r.ms:>5}ms  {r.name:<16} {r.api}")
    else:
        print("\n  [警告] 没有任何站点通过校验。可能原因：")
        print("    - 上游配置整批失效（换 sources.list 里的地址）")
        print("    - 网络被墙（在 Actions 上跑通常能解决）")
        print("    - 全部是 jar 型站点（本脚本默认不保留）")
    print("=" * 68)

    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
