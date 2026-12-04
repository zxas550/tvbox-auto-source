# -*- coding: utf-8 -*-
import requests
import json
import time
import os
import shutil

# ========== 基础配置 ==========
OUTPUT_NORMAL = "tvbox_config.json"
OUTPUT_SENIOR = "tvbox_senior.json"
HISTORY_DIR = "history"
TIMEOUT = 8
SITE_MIN_THRESHOLD = 5

# 长辈模式屏蔽词
BAD_WORDS = ["广告", "推广", "赌博", "色情", "游戏", "充值", "福利", "付费", "引流", "午夜", "惊悚"]
# 长辈模式优先保留的分类
PRIORITY_CATE = ["央视", "卫视", "少儿", "动漫", "经典", "戏曲", "电影", "电视剧"]

headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; TVBox Mirror)"
}

def fetch_config(url):
    """拉取完整配置，保留原生所有字段"""
    try:
        r = requests.get(url, timeout=TIMEOUT, headers=headers)
        r.encoding = "utf-8"
        data = json.loads(r.text)
        if isinstance(data, dict) and "sites" in data and isinstance(data["sites"], list):
            return data
        return None
    except Exception as e:
        print(f"拉取失败 {url[:40]}: {str(e)[:30]}")
        return None

def is_senior_fit(site):
    """判断站点是否适合长辈模式"""
    name = str(site.get("name", ""))
    for w in BAD_WORDS:
        if w in name:
            return False
    return True

def main():
    print("=" * 50)
    print("TVBox 镜像聚合系统 启动")
    print("=" * 50)

    # ========== 核心主源（必须选成熟稳定、自带配套爬虫的源） ==========
    # 饭太硬源：社区最稳定，站点全，爬虫配套，兼容性最好
    main_url = "https://cdn.jsdelivr.net/gh/qirenzhidao/tvbox18@main/fan.json"
    # 补充源：直播增强、少儿专项
    live_url = "https://tvbox.cainisi.cf"
    kids_url = "https://agit.ai/hu/hcr/raw/branch/master/MMM.txt"

    # 1. 拉取主源（作为基底，完整保留所有字段和爬虫）
    print("\n[1/5] 拉取核心主源...")
    main_data = fetch_config(main_url)
    if main_data is None:
        print("❌ 核心主源拉取失败，终止运行")
        return
    print(f"✅ 主源加载成功，站点数：{len(main_data.get('sites', []))}")

    # 2. 拉取补充直播源
    print("\n[2/5] 拉取直播补充源...")
    live_data = fetch_config(live_url)
    extra_lives = live_data.get("lives", []) if live_data else []
    print(f"✅ 补充直播分组：{len(extra_lives)} 组")

    # 3. 合并去重
    print("\n[3/5] 合并内容并去重...")
    # 站点以主源为准，不瞎混其他源的站点（避免爬虫不兼容导致空白）
    all_sites = main_data.get("sites", [])
    site_keys = {s.get("key") for s in all_sites}

    # 合并直播，按名称去重
    all_lives = main_data.get("lives", [])
    live_names = {l.get("name") for l in all_lives}
    for live in extra_lives:
        name = live.get("name", "")
        if name and name not in live_names:
            all_lives.append(live)
            live_names.add(name)

    # 合并解析接口
    all_parses = main_data.get("parses", [])
    parse_names = {p.get("name") for p in all_parses}

    print(f"最终站点数：{len(all_sites)}")
    print(f"最终直播分组：{len(all_lives)}")
    print(f"最终解析接口：{len(all_parses)}")

    # 4. 熔断校验
    if len(all_sites) < SITE_MIN_THRESHOLD:
        print(f"\n⚠️  站点数低于阈值 {SITE_MIN_THRESHOLD}，触发熔断")
        return

    # 5. 生成标准版配置
    print("\n[4/5] 生成配置文件...")
    normal_config = {
        # 沿用主源配套的spider，这是站点能正常显示的核心！
        "spider": main_data.get("spider", "https://cdn.jsdelivr.net/gh/q215613905/TVBoxOS@main/spider.jar"),
        "wallpaper": "https://picsum.photos/1920/1080?blur=2",
        "sites": all_sites,
        "lives": all_lives,
        "parses": all_parses,
        "update_time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "total_sites": len(all_sites)
    }

    # 生成长辈纯净版
    senior_sites = [s for s in all_sites if is_senior_fit(s)]
    # 直播只保留前30个主流分组
    senior_lives = all_lives[:30]
    senior_parses = all_parses[:5]

    senior_config = {
        "spider": normal_config["spider"],
        "wallpaper": "https://picsum.photos/1920/1080?blur=3",
        "sites": senior_sites,
        "lives": senior_lives,
        "parses": senior_parses,
        "update_time": normal_config["update_time"],
        "total_sites": len(senior_sites),
        "senior_mode": True
    }

    # 6. 原子式更新
    print("\n[5/5] 原子式更新校验...")
    tmp_normal = OUTPUT_NORMAL + ".tmp"
    tmp_senior = OUTPUT_SENIOR + ".tmp"

    try:
        with open(tmp_normal, "w", encoding="utf-8") as f:
            json.dump(normal_config, f, ensure_ascii=False, indent=2)
        with open(tmp_senior, "w", encoding="utf-8") as f:
            json.dump(senior_config, f, ensure_ascii=False, indent=2)

        # 校验文件有效性
        with open(tmp_normal, "r", encoding="utf-8") as f:
            check_data = json.load(f)
            assert len(check_data["sites"]) >= SITE_MIN_THRESHOLD

        shutil.move(tmp_normal, OUTPUT_NORMAL)
        shutil.move(tmp_senior, OUTPUT_SENIOR)
        print("✅ 配置文件生成成功")

        # 历史版本留存
        if not os.path.exists(HISTORY_DIR):
            os.makedirs(HISTORY_DIR)
        history_name = f"config_{time.strftime('%Y%m%d_%H%M')}.json"
        shutil.copy(OUTPUT_SENIOR, os.path.join(HISTORY_DIR, history_name))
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

    print("\n🎉 全部执行完成！")
    print(f"长辈版地址：https://cdn.jsdelivr.net/gh/zxas550/tvbox-auto-source@main/tvbox_senior.json")

if __name__ == "__main__":
    main()
