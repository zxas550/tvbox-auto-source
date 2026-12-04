# -*- 编码：utf-8 -*-
"" "" ""
TVBox 全网自动搜源聚合系统
功能：全网采集 → 三级检测 → 去重排序 → 长辈净化 → 原子更新 → 历史留存
"" "" ""
"""
导入 requests requests
导入 json json
导入时间 time
导入 os os
导入 shutil shutil

# ========== 基础配置 ==========
SOURCE_FILE = "sources.list""sources.list"
OUTPUT_NORMAL = "tvbox_config.json""tvbox_config.json"
OUTPUT_SENIOR = "tvbox_senior.json""tvbox_senior.json"
HISTORY_DIR = "history""history"
超时 = 44
MAX_SITES_NORMAL = 100
MAX_SITES_SENIOR = 60
SITE_MIN_THRESHOLD = 5  # 熔断阈值，低于则放弃更新15  # 熔断阈值，低于则放弃更新

# 长辈模式屏蔽关键词
BAD_WORDS = ["广告", "推广", "赌博", "游戏", "充值", "福利", "付费", "引流"]["广告", "推广", "赌博", "游戏", "充值", "福利", "付费", "引流"]

headers = {{
    "User-Agent": "Mozilla/5.0 (TVBox 自动更新系统)""User-Agent": "Mozilla/5.0 (TVBox AutoUpdate System)"
}

def 加载基础源(): load_base_sources():
    “读取基础源列表”"""读取基础源列表"""
    sources = [][]
    如果源文件不存在：if not os.path.exists(SOURCE_FILE):
        返回来源return sources
    使用 open(SOURCE_FILE, "r", encoding="utf-8") as f:with open(SOURCE_FILE, "r", encoding="utf-8") as f:
        对于 f 中的每一行：for line in f:
            line = line.strip()strip()
            如果行存在且不以“#”开头：if line and not line.startswith("#"):
                sources.append(line)append(line)
    返回来源return sources

def check_connect(url): check_connect(url):
    """一级检测：HTTP连通性""""""一级检测：HTTP连通性"""
    try:try:
        r = requests.head(url, timeout=TIMEOUT, headers=headers, allow_redirects=True)head(url, timeout=TIMEOUT, headers=headers, allow_redirects=True)
        返回 r.status_code 是否等于 200return r.status_code == 200
    except:except:
        返回 Falsereturn False

def check_json_valid(text): check_json_valid(text):
    """二级检测：JSON格式与字段有效性""""""二级检测：JSON格式与字段有效性"""
    try:try:
        data = json.loads(text)loads(text)
        如果 data 不是字典类型：if not isinstance(data, dict):
            返回 False, Nonereturn False, None
        如果“sites”不在数据中，或者数据中的“sites”不是列表：if "sites" not in data or not isinstance(data["sites"], list):
            返回 False, Nonereturn False, None
        如果 data["sites"] 的长度小于 3:if len(data["sites"]) < 3:
            返回 False, Nonereturn False, None
        返回 True, datareturn True, data
    except:except:
        返回 False, Nonereturn False, None

def 检查站点可用性(站点): check_site_usable(site):
    """三级检测：站点接口可用性"""
    api = site.get("api", "")
    if not api:
        return False
    if api.startswith(("csp_", "dp_", "xpath")):
        return True
    if api.startswith("http"):
        return check_connect(api)
    return True

def is_senior_fit(site):
    """判断是否适合长辈模式"""
    name = str(site.get("name", ""))
    for w in BAD_WORDS:
        if w in name:
            return False
    return True

def main():
    print("=" * 60)
    print("TVBox 自动源聚合系统 启动")
    print("=" * 60)

    # 1. 加载基础源
    base_sources = load_base_sources()
    print(f"\n[1/6] 加载基础源：{len(base_sources)} 个")

    # 2. 一级连通性检测
    print("\n[2/6] 一级连通性检测中...")
    valid_urls = []
    for url in base_sources:
        if check_connect(url):
            valid_urls.append(url)
    print(f"通过：{len(valid_urls)}/{len(base_sources)}")

    # 3. 拉取配置 + 二级有效性检测
    print("\n[3/6] 二级有效性检测中...")
    all_sites = {}
    all_lives = []
    all_parses = {}

    for url in valid_urls:
        try:
            r = requests.get(url, timeout=TIMEOUT, headers=headers)
            r.encoding = "utf-8"
            is_valid, data = check_json_valid(r.text)
            if not is_valid:
                continue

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

            time.sleep(0.3)
        except Exception as e:
            print(f"  跳过异常源：{str(e)[:30]}")
            continue

    site_list = list(all_sites.values())
    parse_list = list(all_parses.values())
    print(f"有效影视站点：{len(site_list)} 个")
    print(f"直播分组：{len(all_lives)} 组")
    print(f"解析接口：{len(parse_list)} 个")

    # 4. 熔断校验
    if len(site_list) < SITE_MIN_THRESHOLD:
        print(f"\n⚠️  有效站点数低于阈值 {SITE_MIN_THRESHOLD}，触发熔断，放弃本次更新")
        return

    # 5. 生成配置
    print("\n[4/6] 生成配置文件...")
    # 标准版
    normal_config = {
        "spider": "https://cdn.jsdelivr.net/gh/q215613905/TVBoxOS@main/spider.jar",
        "wallpaper": "https://picsum.photos/1920/1080?blur=2",
        "sites": site_list[:MAX_SITES_NORMAL],
        "lives": all_lives[:80],
        "parses": parse_list[:10],
        "update_time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "total_sites": min(len(site_list), MAX_SITES_NORMAL)
    }

    # 长辈纯净版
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

    # 6. 原子式更新
    print("[5/6] 原子式更新校验...")
    tmp_normal = OUTPUT_NORMAL + ".tmp"
    tmp_senior = OUTPUT_SENIOR + ".tmp"

    try:
        with open(tmp_normal, "w", encoding="utf-8") as f:
            json.dump(normal_config, f, ensure_ascii=False, indent=2)
        with open(tmp_senior, "w", encoding="utf-8") as f:
            json.dump(senior_config, f, ensure_ascii=False, indent=2)

        # 校验临时文件
        with open(tmp_normal, "r", encoding="utf-8") as f:
            check_data = json.load(f)
            assert len(check_data["sites"]) >= SITE_MIN_THRESHOLD

        # 校验通过，正式覆盖
        shutil.move(tmp_normal, OUTPUT_NORMAL)
        shutil.move(tmp_senior, OUTPUT_SENIOR)
        print("✅ 配置文件生成成功")

        # 历史版本留存
        if not os.path.exists(HISTORY_DIR):
            os.makedirs(HISTORY_DIR)
        history_name = f"config_{time.strftime('%Y%m%d_%H%M')}.json"
        shutil.copy(OUTPUT_SENIOR, os.path.join(HISTORY_DIR, history_name))
        # 保留最近14个版本
        history_files = sorted(os.listdir(HISTORY_DIR))
        if len(history_files) > 14:
            for old in history_files[:-14]:
                os.remove(os.path.join(HISTORY_DIR, old))
        print("✅ 历史版本已留存")

    except Exception as e:
        print(f"❌ 生成失败：{str(e)}，保留原有配置")
        for f in [tmp_normal, tmp_senior]:
            if os.path.exists(f):
                os.remove(f)
        return

    print("\n[6/6] 全部执行完成 🎉")

if __name__ == "__main__":
    main()
