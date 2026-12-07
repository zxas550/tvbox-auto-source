# 怎么用（三步，就这些）

## 1. 上传

把这个文件夹里的所有文件，覆盖上传到 `zxas550/tvbox-auto-source` 的 `main` 分支根目录。

需要确认一件事：仓库根目录里能看到 `.github/workflows/aggregate.yml`。网页拖拽上传经常把 `.github` 这个隐藏文件夹漏掉，漏了就不会自动跑。

这次新加的只有下面这几个，其余都是你原来的文件，原样没动：

- `source-list.json`（公共上游清单，7 条）
- `backup-sources.json`（从你 App 备份里筛出来的 8 条可用源）
- `scripts/merge.js`（合并脚本，产出单仓 merged.json）
- `scripts/build-index.js`（多仓索引脚本，产出 sources-index.json）
- `.github/workflows/aggregate.yml`（定时任务）
- `README.md`、`多仓端点做法.md`、`文件地图.md`、`备份源实测.md`（说明）

## 2. 先跑一次

仓库页面上方 **Actions** → 左边点 **合并订阅源（merged.json）** → 右边 **Run workflow** → 绿色按钮。

等 2–3 分钟变成绿勾，仓库根目录会多出 `merged.json` 和 `sources-index.json` 两个文件。

## 3. App 里填地址（两个产物，选一个）

**推荐多仓版**（15 个仓各带自己的 spider，点开能播），订阅类型选「多仓」：

```
https://zxas550.github.io/tvbox-auto-source/sources-index.json
```

单仓大合集版（所有站点平铺成一个列表），订阅类型选「单仓」：

```
https://zxas550.github.io/tvbox-auto-source/merged.json
```

多仓是怎么做的、为什么这批源必须走多仓，见 `多仓端点做法.md`。

`merged.json` 里同时有：**之前校验过的 84 个源 + 公共上游 + 你备份里筛出的 8 条源**，去重后 **1990 站 / 145 解析 / 110 直播**，按测速快慢排好序。老的 `tvbox_full.json` 那些地址照旧能用，不会坏。

备份里那 36 条地址的逐条实测结果，见 `备份源实测.md`。

---

## 它是怎么合的（一句话）

先把上一轮的 `merged.json` 读进来 → 再拉 `source-list.json` 里的上游 → 最后用 `tvbox_full.json`（你原来那套四级校验的成果）覆盖同名站点，**校验过的版本永远优先**。然后测速、按快慢排序，慢的一个都不删。

合并时会自动跳过拉不动的源，不影响整批。

## 自动运行时间

北京时间每天 **10:00** 和 **20:00**，各跑一次。你原来的 Python 采集是 02:00、12:00，体检是 03:00，时间错开，不会互相打架，也不会覆盖彼此的产物。

## 以后想加源

加公共源：编辑 `source-list.json`；加自己的源：编辑 `backup-sources.json`，格式是

```json
{ "name": "仓名", "url": "https://xxx/yyy.json", "source": "backup" }
```

push 后下次自动跑就带上。写错了也没事，拉不到会自动剔除，不会把索引弄坏。

## 仓库里为什么有二十多个文件

看 `文件地图.md`，每个文件是谁生成的、谁在读、能不能删，都列清楚了。

## 已知的 5 个小毛病（不影响出包，看不顺眼可以让我改）

1. `backup.json` 永远是空的（`build_multi.py` 第 216 行传了空列表）
2. 每日体检读的是 `site/tvbox_child.json`（25 站），不是根目录那份（9 站）
3. `tvbox_config.json` 没有任何脚本在用它，是旧手工文件
4. `lives.list` 没有任何脚本在读，实际起作用的是 `live_sources.list`
5. `refresh.yml` 用 `git add -A`，会把未跟踪的文件一起提交

这 5 条我一条都没动你的代码。要改就说编号。
