#!/usr/bin/env python3
# 生成全量直播表：合并仓库内四个源文件 -> 去重 -> 并发探活 -> 输出 packs/live_all.m3u
# 由 .github/workflows/build_live_all.yml 调用，产物自动 commit。
import json, re, ssl, time, urllib.request, concurrent.futures, collections

CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE
UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 11) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"}

SFILES = [
    ("live_ok.m3u", "云端主表"),
    ("packs/live_v5_extra.m3u", "央视数字包"),
    ("packs/live_cn_fix_1212.m3u", "国内新增"),
    ("packs/live_extra_intl_1212.m3u", "境外新增"),
]

def parse_m3u(text, tag):
    out, cur = [], None
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#EXTINF"):
            name = line.split(",")[-1].strip()
            g = re.search(r'group-title="([^"]*)"', line)
            cur = {"name": name, "group": (g.group(1) if g else "其他"), "src": tag}
        elif line.startswith("#"):
            continue
        elif cur is not None:
            cur["url"] = line
            out.append(cur)
            cur = None
    return out

def probe(u, t=5.0):
    t0 = time.time()
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=t, context=CTX) as r:
            d = r.read(1500)
            code = r.status
        ms = round((time.time() - t0) * 1000)
        if code != 200 or not d:
            return False, ms
        h = d[:200]
        if h.startswith(b"#EXT") or b"#EXT" in h or h[:1] == b"\x47":
            return True, ms
        if b"<html" in h.lower():
            return False, ms
        return True, ms
    except Exception:
        return False, round((time.time() - t0) * 1000)

def main():
    rows = []
    for f, tag in SFILES:
        try:
            txt = open(f, encoding="utf-8", errors="ignore").read()
            it = parse_m3u(txt, tag)
            print(f"{f}: {len(it)} 条")
            rows += it
        except Exception as e:
            print(f"{f} 读取失败: {e}")

    seen = {}
    for r in rows:
        u = (r.get("url") or "").strip()
        if not u.startswith("http"):
            continue
        if u not in seen:
            seen[u] = r
        elif len(r["name"]) < len(seen[u]["name"]):
            seen[u]["name"] = r["name"]
    uniq = list(seen.values())
    print(f"去重后: {len(uniq)}")

    ok = []
    try:
        results = []
        with concurrent.futures.ThreadPoolExecutor(80) as ex:
            for r in ex.map(lambda x: (x, *probe(x["url"])), uniq):
                results.append(r)
        ok = [{**x, "ms": ms} for x, alive, ms in results if alive]
        print(f"探活: {len(ok)} / {len(uniq)}")
    except Exception as e:
        print(f"探活异常，降级输出未探活全集: {e}")
        ok = uniq

    order = ["央视", "央视IPV4", "央视数字", "卫视", "国内地方", "浙江频道", "地方",
             "4K8K频道", "历年春晚", "综合", "影视", "剧集", "娱乐", "音乐", "体育",
             "少儿", "纪录", "新闻", "生活", "广播电台", "国际综合", "境外新增", "其他"]
    def key(r):
        g = r.get("group") or "其他"
        return (order.index(g) if g in order else 99, g, r.get("name") or "")
    ok.sort(key=key)

    lines = ["#EXTM3U"]
    for r in ok:
        g = r.get("group") or "其他"
        n = (r.get("name") or "未命名").replace('"', "'")
        lines.append(f'#EXTINF:-1 tvg-name="{n}" group-title="{g}",{n}')
        lines.append(r["url"])
    body = "\n".join(lines) + "\n"
    open("packs/live_all.m3u", "w", encoding="utf-8").write(body)

    stat = {
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "merged": len(rows),
        "after_dedup": len(uniq),
        "alive": len(ok),
        "channels": len(ok),
        "bytes": len(body.encode()),
        "group": dict(collections.Counter(r.get("group") or "其他" for r in ok)),
        "note": "由 build_live_all.py 在 GitHub Actions 环境探活生成，出口为美国，与国内家庭网络结果会有差异",
    }
    json.dump(stat, open("live_all_stats.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(stat, ensure_ascii=False)[:400])

if __name__ == "__main__":
    main()
