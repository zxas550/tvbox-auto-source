# -*- coding: utf-8 -*-
"""源质量体检：多采样 + 历史沉淀，只出报告，不改源配置。

判定规则（避免单次波动误杀）：
  · API 采 3 次，≥2 次拿到列表才算可用；
  · 搜索用两个儿童向关键词，任一命中即算；
  · 播放取 m3u8 首分片，测首包延迟与吞吐，最多 2 次取最好；
  · 连续 3 轮拿不到列表才标 dead。
输出：source_quality.json / source_quality_history.json
"""
import glob, json, os, re, statistics, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urljoin
import requests

requests.packages.urllib3.disable_warnings()
UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"}
API_T, SEARCH_T, PLAY_T = 8, 10, 12
API_SAMPLES, PLAY_SAMPLES, SAMPLE_BYTES, DEAD_STREAK, HISTORY_KEEP = 3, 2, 200 * 1024, 3, 7
SEARCH_WORDS = ("汪汪队", "小猪佩奇")
CONFIGS = ["kids.json", "all.json"]
_mf = sorted(glob.glob("mobile-full-*.json"))
if _mf:
    CONFIGS.append(_mf[-1])


def norm_api(api):
    return re.sub(r'[?&](ac|pg|wd|ids|t|at)=[^&]*', '', (api or "").strip()).rstrip("?&")


def sep_of(api):
    return "&" if "?" in api else "?"


def get(url, timeout, stream=False):
    t0 = time.time()
    return requests.get(url, headers=UA, timeout=timeout, verify=False, stream=stream), (time.time() - t0) * 1000


def pick_play(j):
    for it in (j.get("list") or []):
        pu = it.get("vod_play_url") or ""
        if "http" in pu:
            return pu
    return ""


def api_once(api):
    s = sep_of(api)
    for q in ("%sac=detail&pg=1" % s, "%sac=list" % s, s):
        try:
            r, ms = get(api + q, API_T)
            if r.status_code == 200 and len(r.content) > 300 and r.text.lstrip().startswith("{"):
                j = r.json()
                lst = j.get("list") or j.get("data") or []
                if isinstance(lst, list) and lst:
                    return True, int(ms), len(lst), pick_play(j)
        except Exception:
            continue
    return False, None, 0, ""


def search_once(api, word):
    s = sep_of(api)
    for q in ("%sac=detail&wd=%s" % (s, word), "%swd=%s" % (s, word)):
        try:
            r, _ = get(api + q, SEARCH_T)
            if r.status_code == 200 and r.text.lstrip().startswith("{"):
                j = r.json()
                if j.get("list"):
                    return True, len(j["list"]), pick_play(j)
        except Exception:
            pass
    return False, 0, ""


def first_seg(m3u8, depth=0):
    try:
        r, _ = get(m3u8, PLAY_T)
        if r.status_code != 200:
            return None
        lines = [l.strip() for l in r.text.splitlines() if l.strip() and not l.strip().startswith("#")]
        if not lines:
            return None
        u = urljoin(m3u8, lines[0])
        return first_seg(u, depth + 1) if (".m3u8" in u and depth < 2) else u
    except Exception:
        return None


def play_once(pu):
    cands = re.findall(r'(https?://[^\s#$]+\.m3u8[^\s#$]*)', pu or "")
    if not cands:
        return None, None, None
    seg = first_seg(cands[-1])
    if not seg:
        return False, None, None
    try:
        t0 = time.time()
        r = requests.get(seg, headers=UA, timeout=PLAY_T, verify=False, stream=True)
        ttfb = (time.time() - t0) * 1000
        got = 0
        for chunk in r.iter_content(32768):
            got += len(chunk)
            if got >= SAMPLE_BYTES:
                break
        return got > 40000, int(ttfb), int(got / max(0.001, time.time() - t0) / 1024)
    except Exception:
        return False, None, None


def probe(site):
    api = norm_api(site.get("api"))
    rec = {"key": site.get("key"), "name": site.get("name"), "api": api,
           "list_ok": False, "ms": None, "items": 0, "search_ok": False,
           "play_ok": None, "ttfb": None, "kbps": None, "grade": "D"}
    if not api:
        return rec
    oks, mss, play_url = 0, [], ""
    for _ in range(API_SAMPLES):
        ok, ms, n, pu = api_once(api)
        if ok:
            oks += 1
            mss.append(ms)
            rec["items"] = max(rec["items"], n)
            play_url = play_url or pu
        time.sleep(0.2)
    rec["list_ok"] = oks >= 2
    rec["ms"] = int(statistics.median(mss)) if mss else None
    if not rec["list_ok"]:
        return rec
    for w in SEARCH_WORDS:
        ok, n, pu = search_once(api, w)
        if ok:
            rec["search_ok"] = True
            play_url = play_url or pu
            break
    best = None
    for _ in range(PLAY_SAMPLES):
        ok, ttfb, kbps = play_once(play_url)
        if ok is None:
            break
        if ok and (best is None or (ttfb or 99999) < best[0]):
            best = (ttfb, kbps)
        time.sleep(0.2)
    rec["play_ok"] = True if best else (None if rec["play_ok"] is None else False)
    if best:
        rec["ttfb"], rec["kbps"] = best
    if rec["play_ok"] and rec["search_ok"]:
        rec["grade"] = "A" if (rec["ttfb"] or 9999) <= 1500 else "B"
    elif rec["search_ok"] or rec["play_ok"]:
        rec["grade"] = "B" if (rec["ttfb"] or 9999) <= 2000 else "C"
    else:
        rec["grade"] = "C"
    return rec


def main():
    seen, sites = set(), []
    for fn in CONFIGS:
        if not os.path.exists(fn):
            continue
        try:
            d = json.load(open(fn, encoding="utf-8"))
        except Exception:
            continue
        for s in (d.get("sites") or []):
            a = norm_api(s.get("api"))
            if s.get("type") == 1 and a and a not in seen:
                seen.add(a)
                sites.append(s)
    print("去重后 %d 站" % len(sites), flush=True)
    res = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(probe, s): s for s in sites}
        for i, f in enumerate(as_completed(futs), 1):
            try:
                r = f.result()
            except Exception as e:
                r = {"key": futs[f].get("key"), "name": futs[f].get("name"),
                     "api": norm_api(futs[f].get("api")), "list_ok": False, "grade": "D",
                     "note": type(e).__name__}
            res.append(r)
            print("[%d/%d] %-20s %s" % (i, len(sites), (r.get("name") or "")[:18], r.get("grade")), flush=True)

    hist = {"rounds": []}
    if os.path.exists("source_quality_history.json"):
        try:
            hist = json.load(open("source_quality_history.json", encoding="utf-8"))
        except Exception:
            pass
    prev = (hist["rounds"][-1].get("sites", {}) if hist.get("rounds") else {})
    stamp = time.strftime("%Y-%m-%d %H:%M")
    cur = {}
    for r in res:
        streak = 0 if r["list_ok"] else int((prev.get(r["api"]) or {}).get("dead_streak", 0)) + 1
        r["dead_streak"], r["dead"] = streak, streak >= DEAD_STREAK
        cur[r["api"]] = {"grade": r["grade"], "dead_streak": streak, "dead": r["dead"]}
    hist["rounds"] = (hist.get("rounds") or [])[-(HISTORY_KEEP - 1):] + [
        {"time": stamp, "env": "CI runner 出口（非国内真机网络，仅作相对参考）", "sites": cur}]
    hist["updated"] = stamp
    json.dump(hist, open("source_quality_history.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    order = {"A": 0, "B": 1, "C": 2, "D": 3}
    res.sort(key=lambda x: (order.get(x.get("grade"), 9), x.get("dead_streak", 0), x.get("ms") or 99999))
    out = {"updated": stamp,
           "env": "CI runner 出口（非国内真机网络，仅作相对参考）",
           "method": "API×%d 取中位（≥2 次成功为可用）；搜索 2 词任一命中；播放测 m3u8 首分片首包与吞吐；连续 %d 轮不可用标 dead" % (API_SAMPLES, DEAD_STREAK),
           "total": len(res),
           "by_grade": {g: sum(1 for r in res if r.get("grade") == g) for g in "ABCD"},
           "play_ok": sum(1 for r in res if r.get("play_ok") is True),
           "dead_marked": sum(1 for r in res if r.get("dead")),
           "sites": res}
    json.dump(out, open("source_quality.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps({k: out[k] for k in ("total", "by_grade", "play_ok", "dead_marked")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
