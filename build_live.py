#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
直播清单转存器（零依赖）
=========================
为什么要有这一步：
  网上现成的直播清单，列表本身常常放在 GitHub raw 上（国内电视拉不到），
  或者清单里 80% 的频道流早已失效。电视端点开就是黑屏。

做法：
  1. 逐个拉 live_sources.list 里的候选清单（txt / m3u 都认）
  2. 解析出 频道名 + 分组 + 流地址
  3. 并发探测每个流地址，只保留真能拉到数据的
  4. 生成 live.m3u（带 group-title），按 央视 > 卫视 > 港台 > 地方 > 其他 排序
  5. 提交到本仓库，客户端读 jsDelivr 上的 live.m3u —— 列表可达性靠 CDN 兜住

用法：
  python build_live.py            # 正常跑，写 live.m3u
  python build_live.py --limit 80 # 只保留前 80 个（调试用）
"""
import concurrent.futures as cf
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
LIST_TIMEOUT = 20
PLAY_TIMEOUT = 5
MAX_CHANNELS = 400
CCTV_RE = re.compile(r"(cctv|央视|中央)", re.I)
SAT_RE = re.compile(r"(卫视|湖南|浙江|江苏|东方|北京|广东|深圳|安徽|山东|天津|重庆|四川|湖北|"
                    r"河南|河北|福建|江西|辽宁|黑龙江|吉林|山西|陕西|甘肃|宁夏|青海|云南|贵州|"
                    r"广西|海南|内蒙古|新疆|西藏|延边|厦门|苏州|南京|杭州)", re.I)
HKTW_RE = re.compile(r"(凤凰|翡翠|明珠|TVB|香港|澳门|台湾|中天|东森|三立|民视|台视|华视|中视)", re.I)
ORDER = ("央视", "卫视", "港台", "地方", "其他")


def log(m):
    print(m, flush=True)


def fetch(url, timeout=LIST_TIMEOUT, limit=3 * 1024 * 1024, rng=None):
    h = {"User-Agent": UA, "Accept-Encoding": "identity"}
    if rng:
        h["Range"] = rng
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(limit)
        if data[:2] == b"\x1f\x8b":          # 少数站点无视 identity 仍返回 gzip
            try:
                import gzip
                data = gzip.decompress(data)
            except Exception:
                pass
        return r.getcode(), data, r.headers.get("Content-Type", "") or ""


def read_list(name):
    p = os.path.join(HERE, name)
    if not os.path.exists(p):
        log("!! 缺少 %s" % name)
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


def group_of(name):
    if CCTV_RE.search(name):
        return "央视"
    if HKTW_RE.search(name):
        return "港台"
    if SAT_RE.search(name):
        return "卫视"
    if re.search(r"(频道|影视|剧场|体育|少儿|纪录|新闻|综合|戏曲|音乐|生活|法制|公共)", name):
        return "地方"
    return "其他"


def parse_playlist(text):
    """同时认 m3u(#EXTINF) 与 txt(频道名,url) 两种格式"""
    items, name, group = [], "", ""
    for raw in text.splitlines():
        s = raw.strip()
        if not s:
            continue
        if s.upper().startswith("#EXTINF"):
            m = re.search(r'group-title="([^"]*)"', s, re.I)
            group = (m.group(1) if m else "").strip()
            tail = s.split(",", 1)
            name = (tail[1] if len(tail) > 1 else "").strip()
            continue
        if s.startswith("#"):
            continue
        if re.match(r"^(https?|rtmp|rtsp)://", s, re.I):
            if not name:
                name = s.rsplit("/", 1)[-1][:20]
            disp = name
            if group and group not in disp:
                disp = "%s·%s" % (group, name) if False else name
            items.append((disp.strip(), s, group))
            name, group = "", ""
            continue
        # txt 格式： CCTV1,http://...
        m = re.match(r"^([^,]+?)\s*,\s*((?:https?|rtmp|rtsp)://\S+)$", s)
        if m:
            items.append((m.group(1).strip(), m.group(2).strip(), ""))
    return items


def probe(url):
    """拉 1KB 判断这个流是否能出数据"""
    try:
        st, head, ct = fetch(url, PLAY_TIMEOUT, limit=2048, rng="bytes=0-1023")
        low = head[:400].lower()
        if st not in (200, 206):
            return False, st
        if (b"#extm3u" in low or b"#ext-x" in low
                or any(k in ct.lower() for k in ("mpegurl", "video", "octet-stream", "mp2t"))
                or head[:1] == b"\x47"):
            return True, st
        return False, st
    except Exception as e:
        return False, type(e).__name__


def main():
    limit = MAX_CHANNELS
    if "--limit" in sys.argv:
        try:
            limit = int(sys.argv[sys.argv.index("--limit") + 1])
        except Exception:
            pass

    srcs = read_list("live_sources.list")
    log("候选清单 %d 个" % len(srcs))

    seen, chans = set(), []
    for u in srcs:
        try:
            st, raw, ct = fetch(u)
            txt = raw.decode("utf-8", "ignore")
            got = parse_playlist(txt)
            n0 = len(chans)
            for name, url, group in got:
                if url in seen:
                    continue
                seen.add(url)
                chans.append((name, url, group))
            log("  + %5d 个频道  %s" % (len(chans) - n0, u))
        except Exception as e:
            log("  x 拉取失败 %s  (%s)" % (u, type(e).__name__))

    log("去重后共 %d 个频道，开始逐个探测流地址…" % len(chans))
    alive, dead = [], 0
    with cf.ThreadPoolExecutor(max_workers=24) as ex:
        futs = {ex.submit(probe, u): (n, u, g) for n, u, g in chans}
        done = 0
        for f in cf.as_completed(futs):
            n, u, g = futs[f]
            ok, info = f.result()
            done += 1
            if ok:
                alive.append((n, u, g or group_of(n)))
            else:
                dead += 1
            if done % 50 == 0:
                log("  进度 %d/%d  可播 %d" % (done, len(chans), len(alive)))

    order = {k: i for i, k in enumerate(ORDER)}
    alive.sort(key=lambda x: (order.get(x[2], 9), x[0]))
    log("探测完成：可播 %d / 失效 %d" % (len(alive), dead))

    if not alive:
        log("!! 一个可播频道都没有，保留线上旧 live.m3u 不动")
        return 1

    # 同名频道最多留 2 条线路，并把 "(1080p)" 这类尾缀去掉，列表越干净越好点
    kept, used = [], {}
    for n, u, g in alive:
        if re.search(r"geo-?blocked|not 24/7|offline", n, re.I):
            continue                      # 境外锁区/非常驻，国内点开就是黑屏
        disp = re.sub(r"\s*[\(（\[][^\)）\]]*[\)）\]]\s*$", "", n).strip() or n
        if used.get(disp, 0) >= 2:
            continue
        used[disp] = used.get(disp, 0) + 1
        kept.append((disp, u, g))
    alive = kept[:limit]
    with open(os.path.join(HERE, "live.m3u"), "w", encoding="utf-8", newline="\n") as f:
        f.write("#EXTM3U\n")
        for n, u, g in alive:
            f.write('#EXTINF:-1 tvg-name="%s" group-title="%s",%s\n%s\n' % (n, g, n, u))

    stat = {}
    for _, _, g in alive:
        stat[g] = stat.get(g, 0) + 1
    with open(os.path.join(HERE, "live_report.json"), "w", encoding="utf-8") as f:
        json.dump({"生成时间": time.strftime("%Y-%m-%d %H:%M:%S"),
                   "候选频道": len(chans), "可播": len(alive), "失效": dead,
                   "分组": stat,
                   "频道": [{"name": n, "group": g, "url": u} for n, u, g in alive]},
                  f, ensure_ascii=False, indent=1)
    log("已写出 live.m3u（%d 个可播频道）分组：%s" % (len(alive), stat))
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
