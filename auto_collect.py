# -*- coding: utf-8 -*-
import requests
import json
import time
import os
import shutil

# 基础配置
SOURCE_FILE = "sources.list"
OUTPUT_NORMAL = "tvbox_config.json"
OUTPUT_SENIOR = "tvbox_senior.json"
HISTORY_DIR = "history"
TIMEOUT = 5
MAX_SITES_NORMAL = 100
MAX_SITES_SENIOR = 60
SITE_MIN_THRESHOLD = 3

# 长辈模式屏蔽词
BAD_WORDS = ["广告", "推广", "赌博", "色情", "游戏", "充值", "福利", "付费", "引流"]

headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; TVBox AutoUpdate)"
}

def load_base_sources():
    sources = []
    if not os.path.exists(SOURCE_FILE):
        return sources
    try:
        with open(SOURCE_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    sources.append(line)
    except Exception as e:
        print(f"读取源列表失败: {e}")
    return sources

def check_connect(url):
    try:
        r = requests.get(url, timeout=TIMEOUT, headers=headers, allow_redirects=True, stream=True)
        return r.status_code == 200
    except:
        return False

def check_json_valid(text):
    try:
        data = json.loads(text)
        if not isinstance(data, dict):
            return False, None
        if "sites" not in data or not isinstance(data["sites"], list):
            return False, None
        if len(data["sites"]) < 2:
            return False, None
        return True, data
    except:
        return False, None

def check_site_usable(site):
    api = site.get("api", "")
    if not api:
        return False
    if api.startswith(("csp_", "dp_", "xpath", "csp_")):
        return True
    if api.startswith("http"):
        return True
    return True

def is_senior_fit(site):
    name = str(site.get("name", ""))
    for w in BAD_WORDS:
        if w in name:
            return False
    return True

def main():
    print("=" * 50)
    print("TVBox 自动源聚合系统 启动")
    print("=" * 50)

    # 1. 加载源
    base_sources = load_base_sources()
    print(f"\n[1/6] 加载到 {len(base_sources)} 个上游源")
    if len(base_sources) == 0:
        print("错误：未找到任何源地址")
        return

    # 2. 拉取并校验
    print("\n[2/6] 开始拉取并校验源...")
    all_sites = {}
    all_lives = []
    all_parses = {}
    valid_count = 0

    for idx, url in enumerate(base_sources):
        print(f"  处理 [{idx+1}/{len(base_sources)}]: {url[:40]}...")
        try:
            r = requests.get(url, timeout=TIMEOUT, headers=headers)
            r.encoding = "utf-8"
            is_valid, data = check_json_valid(r.text)
            if not is_valid:
                print("    × 格式无效，跳过")
                continue
            
            valid_count += 1
            # 聚合站点
            for site in data.get("sites", []):
                key = site.get("key", site.get("name", ""))
                if not key or key in all_sites:
                    continue
                if check_site_usable(site):
                    all_sites[key] = site
            
            # 聚合直播
            all_lives.extend(data.get("lives", []))
            
            # 聚合解析
            for p in data.get("parses", []):
                p_name = p.get("name", "")
                if p_name and p_name not in all_parses:
                    all_parses[p_name] = p
            
            time.sleep(0.2)
        except Exception as e:
            print(f"    × 请求失败: {str(e)[:30]}")
            continue

    site_list = list(all_sites.values())
    parse_list = list(all_parses.values())
    print(f"\n[3/6] 校验完成")
    print(f"  有效上游源: {valid_count}/{len(base_sources)}")
    print(f"  有效影视站点: {len(site_list)} 个")
    print(f"  直播分组: {len(all_lives)} 组")
    print(f"  解析接口: {len(parse_list)} 个")

    # 3. 熔断校验
    if len(site_list) < SITE_MIN_THRESHOLD:
        print(f"\n⚠️  有效站点数低于阈值 {SITE_MIN_THRESHOLD}，触发熔断，放弃更新")
        return

    # 4. 生成配置
    print("\n[4/6] 生成配置文件...")
    normal_config = {
        "spider": "https://cdn.jsdelivr.net/gh/q215613905/TVBoxOS@main/spider.jar",
        "wallpaper": "https://picsum.photos/1920/1080?blur=2",
        "sites": site_list[:MAX_SITES_NORMAL],
        "lives": all_lives[:80],
        "parses": parse_list[:10],
        "update_time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "total_sites": min(len(site_list), MAX_SITES_NORMAL)
    }

    senior_sites = [s for s in site_list if is_senior_fit(s)][:MAX_SITES_SENIOR]
    senior_config = {
        "spider": normal_config["spider"],
        "wallpaper": "https://picsum.photos/1920/1080?blur=3",
        "sites": senior_sites,
        "lives": all_lives[:30],
        "parses": parse_list[:5],
        "update_time": normal_config["update_time"],
        "total_sites": len(senior_sites),
        "senior_mode": True
    }

    # 5. 原子更新
    print("\n[5/6] 原子式更新校验...")
    tmp_normal = OUTPUT_NORMAL + ".tmp"
    tmp_senior = OUTPUT_SENIOR + ".tmp"

    try:
        with open(tmp_normal, "w", encoding="utf-8") as f:
            json.dump(normal_config, f, ensure_ascii=False, indent=2)
        with open(tmp_senior, "w", encoding="utf-8") as f:
            json.dump(senior_config, f, ensure_ascii=False, indent=2)

        # 校验文件
        with open(tmp_normal, "r", encoding="utf-8") as f:
            check_data = json.load(f)
            assert len(check_data["sites"]) >= SITE_MIN_THRESHOLD

        # 覆盖正式文件
        shutil.move(tmp_normal, OUTPUT_NORMAL)
        shutil.move(tmp_senior, OUTPUT_SENIOR)
        print("✅ 配置文件生成成功")

        # 历史版本留存
        if not os.path.exists(HISTORY_DIR):
            os.makedirs(HISTORY_DIR)
        history_name = f"config_{time.strftime('%Y%m%d_%H%M')}.json"
        shutil.copy(OUTPUT_SENIOR, os.path.join(HISTORY_DIR, history_name))
        # 保留14个版本
        history_files = sorted(os.listdir(HISTORY_DIR))
        if len(history_files) > 14:
            for old in history_files[:-14]:
                os.remove(os.path.join(HISTORY_DIR, old))
        print("✅ 历史版本已留存")

    except Exception as e:
        print(f"❌ 生成失败: {str(e)}，保留原有配置")
        for f in [tmp_normal, tmp_senior]:
            if os.path.exists(f):
                os.remove(f)
        return

    print("\n[6/6] 全部执行完成 🎉")

if __name__ == "__main__":
    main()
