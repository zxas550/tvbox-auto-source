#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
唯一资源整合入口：resources/inbox/* -> resources/registry.json -> App 三件套

    python3 build_kid_assets.py            # 全量（有新料才联网）
    python3 build_kid_assets.py --offline  # 只用缓存，不联网

输出（直接打进 App assets，TV 端只读不查）：
    out/kid_pool.json        内容池（含封面/片源/标签/分级）
    out/pianku_kids.json     站点配置（合并去重后的站）
    out/kids_live.m3u        少儿直播（按可信度分段）
    out/registry.json        资源总账（唯一真相源）
"""
import json, os, re, sys, time, glob, urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import requests
requests.packages.urllib3.disable_warnings()

ROOT = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(ROOT, "resources")
INBOX = os.path.join(RES, "inbox")
CACHE = os.path.join(RES, "cache")
OUT = os.path.join(ROOT, "out")
for d in (INBOX, CACHE, OUT):
    os.makedirs(d, exist_ok=True)

UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 9; TV)"}
OFFLINE = "--offline" in sys.argv
MIN_POOL = 40          # 内容池下限：低于这个数视为本轮失败，不发布

# ---------- 已有可靠来源（今天实测过，留档做兜底） ----------
SITES_KNOWN = {
    "量子":  {"api": "https://lzizy1.com/api.php/provide/vod/",        "kidClass": True,  "note": "国产动画+益智最深，class 带儿童指纹"},
    "无尽":  {"api": "https://api.wujinapi.com/api.php/provide/vod/",  "kidCat":  "64",   "note": "儿童儿歌分类纯净：CoCoMelon/English Singsing"},
    "非凡":  {"api": "http://ffzy5.tv/api.php/provide/vod/",           "note": "动漫片分类纯国产儿童动画"},
    "火狐":  {"api": "https://hhzyapi.com/api.php/provide/vod/",       "note": ""},
    "魔都":  {"api": "https://www.mdzyapi.com/api.php/provide/vod/",   "note": ""},
    "艾旦":  {"api": "https://www.lovedan.net/api.php/provide/vod/",   "note": ""},
    "创享":  {"api": "https://ys.cxkjg.cn/api/provide/vod/",           "note": ""},
    "无尽2": {"api": "https://api.wujinapi.net/api.php/provide/vod/",  "note": ""},
    "金鹰":  {"api": "http://jinyingzy.com/provide/vod/",              "note": ""},
    "光速":  {"api": "https://api.guangsuapi.com/api.php/provide/vod/","note": ""},
    "虎牙":  {"api": "https://www.huyaapi.com/api.php/provide/vod/from/hym3u8", "note": ""},
    "魔都2": {"api": "https://caiji.moduapi.cc/api.php/provide/vod/",  "note": ""},
}

# 成人词黑名单：站名/分类命中即整站剔除（沿用 12-07 审计结论）
ADULT = ["155api.com", "fhapi9.com", "apidanaizi.com", "naixxzy.com", "semaozy",
         "lbapi9.com", "jkunzyapi.com", "heiapi", "slapibf", "ddapi.cc", "yyzy-tv"]

# 儿童相关关键词：用于"关键词 × 儿童指纹"双闸门猎取
KID_KW = ["宝宝", "儿童", "少儿", "益智", "启蒙", "识字", "拼音", "绘本", "童话", "睡前故事",
          "恐龙", "工程车", "童谣", "亲子", "早教", "幼儿", "奥特曼", "佩奇", "汪汪队", "超级飞侠",
          "熊出没", "喜羊羊", "猪猪侠", "叶罗丽", "巧虎", "巴塔木", "碰碰狐", "贝瓦", "贝乐虎",
          "大耳朵图图", "大头儿子", "舒克贝塔", "葫芦娃", "黑猫警长", "蓝猫", "小鲤鱼", "虹猫蓝兔",
          "巴啦啦", "小马宝莉", "托马斯", "海底小纵队", "萌鸡小队", "汪汪队立大功", "皮皮鲁"]

# 头部 IP 白名单：多站冗余最高，优先保证"点开必能播"
TOP_IP = ["小猪佩奇", "汪汪队", "超级飞侠", "熊出没", "喜羊羊", "奥特曼", "宝宝巴士", "贝乐虎",
          "巧虎", "海底小纵队", "托马斯", "小马宝莉", "猪猪侠", "萌鸡小队", "叶罗丽", "巴塔木",
          "碰碰狐", "奶龙", "开心锤锤", "乐高", "海绵宝宝", "罗小黑战记", "雪王来了", "米奇妙妙屋",
          "百变校巴", "警车联盟", "瑞奇宝宝", "超级宝贝JOJO", "贝瓦儿歌", "兔小贝儿歌"]

# 分级：真人秀/剧情类即使带"儿童"标签也不进儿童墙（实测这些会混进来：
# 儿童食堂、奇迹男孩、佛罗里达乐园、爸爸去哪儿、宝贝有戏）
NOT_FOR_KIDS = ["真人秀", "综艺", "脱口秀", "剧情", "爱情", "犯罪", "恐怖", "惊悚", "战争",
                "情色", "伦理", "历史", "传记", "武侠", "丧尸", "悬疑"]
KID_OK = ["动画", "动漫", "儿童", "亲子", "益智", "教育"]

TAGS = {
    "儿歌": ["儿歌", "童谣", "Nursery", "Songs", "Song", "Sing along", "贝瓦", "兔小贝"],
    "英语启蒙": ["English", "Phonics", "Alphabet", "ABC", "CoCoMelon", "Cocomelon", "Dave_and_Ava",
               "Singsing", "Super Simple", "vocabulary", "Dialogue", "ESL"],
    "益智启蒙": ["启蒙", "益智", "早教", "JOJO", "巧虎", "宝宝巴士", "贝乐虎", "咕力", "瑞奇宝宝", "赳赳"],
    "车车世界": ["工程车", "汽车", "警车", "消防车", "托马斯", "小车", "汪汪队", "校巴", "车车"],
    "恐龙": ["恐龙"],
    "动物": ["动物", "萌鸡", "小猪", "佩奇", "猫咪", "小熊", "米奇", "萌狗", "虫子", "超兔", "彼得兔"],
    "童话": ["童话", "公主", "白雪", "灰姑娘", "小红帽", "三只小猪", "丑小鸭", "美人鱼", "安徒生", "fairy"],
    "动画电影": ["剧场版", "大电影", "电影", "Movie"],
    "科普百科": ["科普", "百科", "海底", "探索", "十万个为什么", "数字", "形状", "颜色", "Numbers"],
    "睡前故事": ["故事", "睡前", "一禅", "寓言"],
    "国学诗词": ["唐诗", "古诗", "国学", "三字经", "弟子规", "识字", "拼音"],
    "数学启蒙": ["数学", "数字", "积木", "算术", "Math"],
    "手工美术": ["手工", "美术", "画画", "简笔", "折纸"],
    "安全课堂": ["安全", "消防", "交通"],
}


def norm(s):
    s = re.sub(r"[（(【\[].*?[）)】\]]", "", s or "")
    s = re.sub(r"第[0-9一二三四五六七八九十百]+季", "", s)
    s = re.sub(r"[·:：\-—_!！?？,，.。'\"“”～~]", "", s)
    return re.sub(r"\s+", "", s).lower()


def site_alive(api, ttl=1800):
    """先体检，死的站直接跳过，别把超时耗在所有站上"""
    key = os.path.join(CACHE, "alive_" + re.sub(r"[^a-z0-9]+", "_", api.lower())[:90] + ".json")
    if not OFFLINE and os.path.exists(key) and time.time() - os.path.getmtime(key) < ttl:
        try:
            return json.load(open(key, encoding="utf-8")).get("alive", False)
        except Exception:
            pass
    alive = False
    try:
        r = requests.get(api + "?ac=list", headers=UA, timeout=8, verify=False)
        alive = r.status_code == 200 and bool((r.json() or {}).get("class"))
    except Exception:
        alive = False
    json.dump({"alive": alive, "t": time.time()}, open(key, "w", encoding="utf-8"))
    return alive


def fetch_json(url, ttl=6 * 3600):
    key = os.path.join(CACHE, re.sub(r"[^a-z0-9]+", "_", url.lower())[:150] + ".json")
    if OFFLINE or (os.path.exists(key) and time.time() - os.path.getmtime(key) < ttl):
        if os.path.exists(key):
            try:
                return json.load(open(key, encoding="utf-8"))
            except Exception:
                return None
        return None
    for _ in range(2):
        try:
            r = requests.get(url, headers=UA, timeout=10, verify=False)
            if r.status_code == 200:
                d = r.json()
                json.dump(d, open(key, "w", encoding="utf-8"), ensure_ascii=False)
                return d
        except Exception:
            time.sleep(0.5)
    return None


# ------------------------- 1. 收件箱 → 站点总账 -------------------------
def ingest_sites():
    sites, seen_api, sources = {}, set(), []
    for name, meta in SITES_KNOWN.items():
        sites[norm(meta["api"].split("//")[-1].split("/")[0])] = {
            "name": name, "api": meta["api"], "type": 1,
            "kidClass": meta.get("kidClass", False), "kidCat": meta.get("kidCat", ""),
            "note": meta.get("note", ""), "from": "内置白名单"}
        seen_api.add(meta["api"])

    for f in sorted(glob.glob(os.path.join(INBOX, "*.json"))):
        try:
            cfg = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue
        lst = cfg.get("sites") or (cfg if isinstance(cfg, list) else [])
        added = 0
        for s in lst:
            if not isinstance(s, dict) or not s.get("api"):
                continue
            api = s["api"]
            if any(a in api for a in ADULT):
                continue
            dom = norm(api.split("//")[-1].split("/")[0])
            if dom in sites or api in seen_api:
                continue
            sites[dom] = {"name": re.sub(r"^[^\w]+", "", s.get("name", dom)), "api": api,
                          "type": s.get("type", 1), "kidClass": False, "kidCat": "",
                          "note": "", "from": os.path.basename(f),
                          "categories": s.get("categories", [])}
            seen_api.add(api)
            added += 1
        sources.append({"file": os.path.basename(f), "sites_added": added})
    return sites, sources


# ------------------------- 2. 收件箱 → 直播总账 -------------------------
def ingest_live():
    chans, seen = [], set()
    for f in sorted(glob.glob(os.path.join(INBOX, "*.m3u"))):
        cur = {}
        for line in open(f, encoding="utf-8", errors="ignore").read().splitlines():
            line = line.strip()
            if line.startswith("#EXTINF"):
                g = re.search(r'group-title="([^"]*)"', line)
                n = re.search(r'tvg-name="([^"]*)"', line)
                cur = {"group": g.group(1) if g else "未分组",
                       "name": n.group(1) if n else line.split(",")[-1]}
            elif line.startswith("http") and cur:
                if line in seen:
                    cur = {}
                    continue
                seen.add(line)
                chans.append({**cur, "url": line, "from": os.path.basename(f)})
                cur = {}
    return chans


# ------------------------- 3. 内容猎取（三条腿） -------------------------
def harvest_wujin_songs():
    """无尽 儿童儿歌：唯一一个纯儿童分类，CoCoMelon/English Singsing，零污染"""
    out = []
    for pg in (1, 2, 3):
        d = fetch_json(f"https://api.wujinapi.com/api.php/provide/vod/?ac=videolist&t=64&pg={pg}")
        lst = (d or {}).get("list") or []
        for it in lst:
            out.append({"site": "无尽", "id": str(it["vod_id"]), "name": it.get("vod_name", ""),
                        "pic": it.get("vod_pic", ""), "note": it.get("vod_remarks", ""),
                        "cls": it.get("vod_class", ""), "ep": it.get("vod_play_url", "").count("#") + 1,
                        "epu": (it.get("vod_play_url") or "").split("#")[0].split("$")[-1],
                        "via": "儿童儿歌分类"})
        if len(lst) < 20:
            break
    return out


def harvest_lz_class_gate():
    """量子 关键词 × vod_class 含儿童：抓到白名单之外的新片（含新季）"""
    out = []
    if not site_alive("https://lzizy1.com/api.php/provide/vod/"):
        return out
    for kw in KID_KW:
        for pg in (1, 2):
            d = fetch_json(f"https://lzizy1.com/api.php/provide/vod/?ac=videolist&wd={urllib.parse.quote(kw)}&pg={pg}")
            lst = (d or {}).get("list") or []
            for it in lst:
                if "儿童" not in (it.get("vod_class") or ""):
                    continue
                out.append({"site": "量子", "id": str(it["vod_id"]), "name": it.get("vod_name", ""),
                            "pic": it.get("vod_pic", ""), "note": it.get("vod_remarks", ""),
                            "cls": it.get("vod_class", ""), "ep": it.get("vod_play_url", "").count("#") + 1,
                        "epu": (it.get("vod_play_url") or "").split("#")[0].split("$")[-1],
                            "via": f"关键词[{kw}]+class"})
            if len(lst) < 20:
                break
    return out


def harvest_mango():
    """芒果官源做发现层：官方在推什么（少儿+教育 1903 部），就去采集站找什么。
    数据由 mgtv_kids.py + mgtv_match.py 产出，这里只吃已验证可播的。"""
    out = []
    f = os.path.join(OUT, "mgtv_matched.json")
    if not os.path.exists(f):                      # 仓库根目录那份也认
        f = os.path.join(ROOT, "mgtv_matched.json")
    if not os.path.exists(f):
        return out
    try:
        d = json.load(open(f, encoding="utf-8"))
    except Exception:
        return out
    for it in d.get("items", []):
        if not it.get("playable") or not it.get("best"):
            continue
        b = it["best"]
        out.append({"site": b["site"], "id": b["id"], "name": b["name"] or it["title"],
                    "pic": it.get("cover") or b.get("pic", ""), "note": it.get("updateInfo", ""),
                    "cls": "、".join(it.get("kinds", [])), "ep": b.get("ep", 1),
                    "epu": b.get("epu", ""), "via": "芒果官方"})
    return out


def harvest_ip_search():
    """头部 IP 逐站检索 + 严格同名比对：多站冗余，保证能播"""
    out = []
    apis = {n: m["api"] for n, m in SITES_KNOWN.items()}
    def one(args):
        title, sname, api = args
        d = fetch_json(f"{api}?ac=videolist&wd={urllib.parse.quote(title)}&pg=1")
        key = norm(title)
        for it in (d or {}).get("list") or []:
            nv = norm(it.get("vod_name", ""))
            if key and (key == nv or key in nv):
                return {"site": sname, "id": str(it["vod_id"]), "name": it.get("vod_name", ""),
                        "pic": it.get("vod_pic", ""), "note": it.get("vod_remarks", ""),
                        "cls": it.get("vod_class", ""), "ep": it.get("vod_play_url", "").count("#") + 1,
                        "epu": (it.get("vod_play_url") or "").split("#")[0].split("$")[-1],
                        "via": "IP检索", "_ip": title}
        return None
    apis = {n: a for n, a in apis.items() if site_alive(a)}
    print(f"[体检] 可连站 {len(apis)}/{len(SITES_KNOWN)}: {'、'.join(apis)}")
    tasks = [(t, s, a) for t in TOP_IP for s, a in apis.items()]
    with ThreadPoolExecutor(max_workers=8) as ex:
        for r in ex.map(one, tasks):
            if r:
                out.append(r)
    return out


# ------------------------- 4. 围栏：只留给孩子看的 -------------------------
def kid_ok(name, cls):
    if "[电影解说]" in name or "解说]" in name:
        return False
    tags = [x for x in re.split(r"[,，/、]", cls or "") if x]
    if any(b in cls for b in NOT_FOR_KIDS) and not any(k in cls for k in ["动画", "动漫"]):
        return False
    if not tags and not any(w in name for w in ["宝宝", "儿歌", "童谣", "动画"]):
        return False
    return any(k in cls for k in KID_OK) or not cls


def tag_of(name, cls):
    s = (name or "") + " " + (cls or "")
    hits = [k for k, ws in TAGS.items() if any(w.lower() in s.lower() for w in ws)]
    if "英语启蒙" in hits:
        return hits
    return hits or ["动画片"]


def build_pool(sites):
    raw = []
    for leg in (harvest_mango, harvest_wujin_songs, harvest_lz_class_gate, harvest_ip_search):
        try:
            got = leg() or []
            print(f"[猎取] {leg.__name__}: {len(got)} 条")
            raw += got
        except Exception as e:                     # 单条腿失败只降级，不中止
            print(f"[跳过] {leg.__name__}: {type(e).__name__}: {e}")

    by_title = {}
    for r in raw:
        if not kid_ok(r["name"], r.get("cls", "")):
            continue
        k = norm(r["name"])
        k = re.sub(r"第[一二三四五六七八九十0-9]+季", "", k) or k
        slot = by_title.setdefault(k, {"title": clean_title(r["name"]), "refs": [], "cls": r.get("cls", "")})
        slot["refs"].append({k2: r[k2] for k2 in ("site", "id", "name", "pic", "note", "ep", "epu", "via")})
        if len(r["name"]) < len(slot["title"]) or not slot["title"]:
            slot["title"] = clean_title(r["name"])

    items = []
    for k, v in by_title.items():
        refs = sorted(v["refs"], key=lambda x: -x.get("ep", 0))
        best = next((r for r in refs if r["pic"]), refs[0])
        tags = tag_of(v["title"], v["cls"])
        items.append({
            "id": k, "title": v["title"],
            "subtitle": (best.get("note") or "")[:20],
            "cover": best.get("pic", ""),
            "tags": tags,
            "lang": "en" if "英语启蒙" in tags else "zh",
            "age": age_of(v["title"], tags),
            "sites": len({r["site"] for r in refs}),
            "eps": max((r.get("ep") or 0) for r in refs),
            "refs": refs, "best": best,
            "via": sorted({r["via"] for r in refs}),
        })
    items.sort(key=lambda x: (-x["sites"], -x["eps"]))
    return items


def clean_title(n):
    n = re.sub(r"\s*\[[^\]]*\]", "", n or "")
    n = re.sub(r"_", " ", n)
    return re.sub(r"\s+", " ", n).strip()


def age_of(title, tags):
    if "英语启蒙" in tags or "儿歌" in tags:
        return "2-4"
    if "益智启蒙" in tags or "数学启蒙" in tags:
        return "3-6"
    if "睡前故事" in tags or "国学诗词" in tags:
        return "4-8"
    return "3-8"


def build_categories(items):
    from collections import Counter
    c = Counter(t for it in items for t in it["tags"])
    order = ["动画片", "英语启蒙", "儿歌", "益智启蒙", "车车世界", "动物", "恐龙", "童话",
             "动画电影", "科普百科", "睡前故事", "国学诗词", "数学启蒙", "手工美术", "安全课堂"]
    cok = Counter(t for it in items if it.get("playable", True) for t in it["tags"])
    cats = [{"key": k, "name": k, "count": c[k], "ok": cok.get(k, 0)}
            for k in order if c.get(k, 0) >= 3]
    return cats


# ------------------------- 5. 可播性验证（云端做一次，App 直接吃） -------------------------
M3U8_PAT = [
    r'var\s+main\s*=\s*["\']([^"\']+\.m3u8[^"\']*)["\']',
    r'const\s+vid\s*=\s*["\']([^"\']+\.m3u8[^"\']*)["\']',
    r'["\']((?:https?:)?//[^"\']+\.m3u8[^"\']*)["\']',
    r'["\'](/[^"\']+\.m3u8[^"\']*)["\']',
]


def _try(u):
    try:
        g = requests.get(u, headers=UA, timeout=8, verify=False, stream=True)
        if g.status_code != 200:
            return False
        b = g.raw.read(180, decode_content=True)
        return b"#EXTM3U" in b
    except Exception:
        return False


def playable(url):
    """返回 (ok, 方式)。量子/火狐这类站的播放地址是播放器页面，必须抽 m3u8 再拼域名。"""
    if not isinstance(url, str) or not url.startswith("http"):
        return False, "无地址"
    try:
        g = requests.get(url, headers=UA, timeout=8, verify=False, stream=True)
        if g.status_code != 200:
            return False, f"HTTP{g.status_code}"
        b = g.raw.read(180, decode_content=True)
        if b"#EXTM3U" in b:
            return True, "直链m3u8"
        h = requests.get(url, headers=UA, timeout=8, verify=False).text
        for pat in M3U8_PAT:
            for m in re.findall(pat, h)[:2]:
                u2 = urllib.parse.urljoin(url, m)
                if _try(u2):
                    return True, "播放页解析"
        return False, "播放页无m3u8"
    except Exception as e:
        return False, type(e).__name__


def first_episode(api, vid):
    d = fetch_json(f"{api}?ac=videolist&ids={vid}", ttl=30 * 24 * 3600)
    lst = (d or {}).get("list") or []
    if not lst:                                    # 空列表以前会 IndexError 崩整轮
        return ""
    v = lst[0] or {}
    pu = v.get("vod_play_url") or ""
    if not pu:
        return ""
    u = pu.split("#")[0].split("$")[-1]
    return u if u.startswith("http") else ""


def verify_refs(items, api_of):
    def one(it):
      try:
        ok_refs = []
        for r in it["refs"][:2]:
            api = api_of.get(r["site"])
            if not api:
                continue
            ep = r.get("epu") or first_episode(api, r["id"])
            if not ep:
                r["ok"] = False
                r["how"] = "无播放地址"
                continue
            ok, how = playable(ep)
            r["ok"], r["how"] = ok, how
            if ok:
                ok_refs.append(r)
        it["refs"] = sorted(it["refs"], key=lambda x: (not x.get("ok"), -x.get("ep", 0)))
        if ok_refs:
            best = next((r for r in ok_refs if r.get("pic")), ok_refs[0])
            it["best"] = best
            it["cover"] = it["cover"] or best.get("pic", "")
            it["sites_ok"] = len(ok_refs)
            it["playable"] = True
        else:
            it["sites_ok"] = 0
            it["playable"] = False
      except Exception as e:                       # 单条出错只标弱，不炸整轮
        it.setdefault("sites_ok", 0)
        it.setdefault("playable", False)
        it["_err"] = f"{type(e).__name__}: {e}"
      return it
    with ThreadPoolExecutor(max_workers=6) as ex:
        items = list(ex.map(one, items))
    sites_stat = {}                                # 成绩单：工作流要读，以前根本不写
    for it in items:
        for r in (it.get("refs") or [])[:2]:
            if "ok" not in r:
                continue
            st = sites_stat.setdefault(r["site"], {"ok": 0, "bad": 0, "how": {}})
            st["ok" if r["ok"] else "bad"] += 1
            how = r.get("how") or "-"
            st["how"][how] = st["how"].get(how, 0) + 1
    ok_n = sum(1 for it in items if it.get("playable"))
    json.dump({"updated": datetime.now().strftime("%Y-%m-%d %H:%M"),
               "total": len(items), "ok": ok_n, "weak": len(items) - ok_n,
               "sites": sites_stat},
              open(os.path.join(OUT, "verify_summary.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print(f"[体检] 可播 {ok_n}/{len(items)}")
    return items


def main():
    sites, src = ingest_sites()
    lives = ingest_live()
    items = build_pool(sites)
    if "--verify" in sys.argv:
        api_of = {v["name"]: v["api"] for v in sites.values()}
        items = verify_refs(items, api_of)
        # 拉不通的不删：线路差异很常见（同一源你那边 200、我这边超时），
        # 标成 weak，排在后面，App 里打"线路可能慢"标记并实时重试
        items.sort(key=lambda x: (not x.get("playable", False), -x.get("sites_ok", 0), -x["eps"]))
    cats = build_categories(items)

    # 云端在海外机器上跑时采集站常连不上，这时绝不能把空池子推上线
    if len(items) < MIN_POOL and "--allow-empty" not in sys.argv:
        print(f"[中止] 内容池只有 {len(items)} 部（下限 {MIN_POOL}），保留上一版，不覆盖 out/。")
        print("       先看上面 [体检] 行的可连站数量：太少说明这台机器连不上采集站。")
        sys.exit(2)

    pool = {"updated": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "count": len(items),
            "categories": cats,
            "items": items}
    json.dump(pool, open(os.path.join(OUT, "kid_pool.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)

    cfg_sites = [{"key": f'k{i}', "name": v["name"], "type": 1, "api": v["api"],
                  "searchable": 1, "quickSearch": 1, "filter": 1}
                 for i, v in enumerate(sites.values())]
    json.dump({"sites": cfg_sites, "lives": [], "parses": [], "flags": [],
               "spider": "", "wallpaper": ""},
              open(os.path.join(OUT, "pianku_kids.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)

    with open(os.path.join(OUT, "kids_live.m3u"), "w", encoding="utf-8") as f:
        f.write("#EXTM3U\n")
        for c in lives:
            f.write(f'#EXTINF:-1 group-title="{c["group"]}" tvg-name="{c["name"]}",{c["name"]}\n{c["url"]}\n')

    reg = {"updated": pool["updated"], "sources": src,
           "sites": [{"name": v["name"], "api": v["api"], "from": v["from"],
                      "kidClass": v["kidClass"], "kidCat": v["kidCat"], "note": v["note"]}
                     for v in sites.values()],
           "live": {"count": len(lives), "groups": sorted({c["group"] for c in lives})},
           "pool": {"count": len(items), "categories": cats}}
    json.dump(reg, open(os.path.join(OUT, "registry.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)

    print(f'站点 {len(sites)} · 直播 {len(lives)} 条 · 内容池 {len(items)} 部 · 胶囊 {len(cats)} 个')
    for c in cats:
        print(f'  {c["name"]}: {c["count"]} 部')
    print("\n站点前 6：")
    for it in items[:6]:
        print(f'  {it["sites"]}站 {it["eps"]:>4}集 {it["title"][:28]:<30} {"、".join(it["tags"])}')


if __name__ == "__main__":
    main()
