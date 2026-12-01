---
name: x-unfollow-cleaner
description: 不耗费 API，免费查 X.com 骗关用户（一键删除 following 中未回关者），可设 Cron 每月自动执行
category: social-media
tags: [x, twitter, unfollow, browser-automation, playwright]
version: 2.0.0
author: ianlee168
license: MIT
---

# X Unfollow Cleaner

不花一分钱 API 额度，用 Playwright + camoufox 浏览器自动化批量清理 X 账号 following 中未回关的骗关用户。

## 核心原理（v2，2026-12 重写）

1. headless Firefox 启动，把 `~/.x_browser_cookies.json` **注入** browser context（v1 忘了这步 → 永远未登录态）
2. 打开自己的 `/<username>/following`，滚动抓取所有 `[data-testid="UserCell"]`
3. **互关判定靠 "Follows you" 徽章**（DOM 文本含 `Follows you` / `关注了你`）。
   不用再逐个打开对方 `/followers` 页找自己 handle —— 那个页面侧边栏就写着 `@我自己`，
   会恒判互关（v1 因此从头到尾一个都没删）。
4. 清理阶段不跳转主页，直接在当前列表里点 `[data-testid$="-unfollow"]` → 确认弹窗
   `[data-testid="confirmationSheetConfirm"]`，**都用 JS `.click()`**（Playwright 的
   pointer click 会被悬停卡片/overlay 拦截，报 "subtree intercepts pointer events"）
5. 点完**校验**按钮 testid 变成 `-follow` 才算成功；连续 5 次失败自动中止（多半是 X 限流）
6. 每个账号随机冷却 8~15 秒；进度落 `/tmp/x-unfollow-progress.json`，重跑跳过已删

## 前置条件

### 1. 安装 Playwright + camoufox

```bash
pip install playwright camoufox
python -m camoufox install     # 下载 camoufox Firefox 到 ~/.cache/camoufox/
```

### 2. 获取 X.com 登录 Cookie

- **方式 A（推荐）**：从已登录的浏览器用 Cookie-Editor 之类导出 x.com cookies，存成
  Playwright 格式的 JSON 数组，落到 `~/.x_browser_cookies.json`（chmod 600）。
- **方式 B**：`python3 x_unfollow_cleaner.py --login`（需要桌面 DISPLAY，headless 服务器用不了）

## 使用方法

```bash
# 全量清理（抓 → 判互关 → 删）
python3 x_unfollow_cleaner.py -u ianlee168

# 干跑：只打印将被清理的名单
python3 x_unfollow_cleaner.py -u ianlee168 --dry-run

# 分批（本次最多处理 N 个）
python3 x_unfollow_cleaner.py -u ianlee168 --limit 50

# 白名单（永不删除的账号）
python3 x_unfollow_cleaner.py --show-allowlist          # 看当前名单
python3 x_unfollow_cleaner.py --allowlist-add elonmusk  # 追加
```

### 白名单（allowlist）

默认文件 `~/.x-unfollow-allowlist.txt`（可用 `--allowlist PATH` 指定别的路径）。
一行一个 handle，可带 `@`，`#` 之后是注释，大小写不敏感，支持 shell 通配符
（`*bbc*`、`nvidia*`）。名单里的账号即使没回关也**永远不删**，dry-run 和正式跑都会
打印 `🛡️ 白名单保护 N 个`。

白名单**不放仓里**（仓是 public，关注名单不外泄），所以只在本机
`~/.x-unfollow-allowlist.txt`；换机器要自己带过去，或用 `--allowlist` 指到已有文件。

### 断点续传

中途挂掉/被限流，直接再跑同一条命令：脚本读 `/tmp/x-unfollow-progress.json`，
已删的（`unfollowed`）不再处理，失败的（`failed`）会重试。

### 每月 Cron

```bash
python3 /path/to/x_unfollow_cleaner.py -u <user> --min-following 1 --max-following 4999
```

`--min-following / --max-following` 在 v2 里是**兼容参数**（不再逐个读对方 following 数），
真实判据是 "Follows you" 徽章。

## 参数说明

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `--username` / `-u` | 必填 | X 用户名（不含 @） |
| `--limit` | 0 | 本次最多处理多少个（0=不限） |
| `--dry-run` | False | 只列名单，不操作 |
| `--login` | False | 弹浏览器引导登录（需 DISPLAY） |
| `--allowlist` | `~/.x-unfollow-allowlist.txt` | 白名单文件路径 |
| `--allowlist-add HANDLE...` | — | 追加 handle 进白名单后退出 |
| `--show-allowlist` | — | 打印白名单后退出（不用带 -u） |
| `--min-following` / `--max-following` | 1 / 999999 | v2 兼容参数 |

## 踩坑（都是实测过的，别再犯）

1. **cookie 必须 `context.add_cookies()`**，只 `load_cookies()` 不注入 = 浏览器裸跑，
   恒"未登录"。v1 的 `load_cookies()` 返回值从头到尾没人用 —— 2026-10 那次所谓"修好了"
   其实没落盘，2026-12 复验才发现。
2. **别用侧边栏文本判互关**：`/<someone>/followers` 页面的导航栏就含我自己的 `@handle`，
   `my_handle in body_text` 恒 True。用 following 列表里的 "Follows you" 徽章。
3. **别用 Playwright 的 `element.click()` 点确认弹窗**：X 的悬停卡片 overlay 会拦截，
   30 秒超时后算失败，还会连带后面几个失败。统一 `page.evaluate(... .click())`。
4. **推荐 cell 会污染抓取**：X 在 following 列表里插 "Suggested for you"，那些 cell 按钮是
   `-follow` 不是 `-unfollow`。只统计按钮以 `-unfollow` 结尾的 cell，否则会凭空多出几个
   "未回关" 却永远在列表里找不到（实测多 3 个）。
5. **小内存机防空 OOM**：camoufox 默认会把 X 页面吃到 2.8~3.6 GB。加
   `firefox_user_prefs={"permissions.default.image": 2, ...}`（不加载图片）+ 低 cache，
   实测整套流程 < 1 GB。Hermes 的 worker scope 有 memory 限制，会被 memcg OOM killer 干掉，
   长跑建议用 `systemd-run --user --unit=... --collect` 起独立 scope。
6. **"到底了"判断**：X 的滚动容器不是 `body`，用
   `Math.max(document.body.scrollHeight, document.documentElement.scrollHeight)` 判底部，
   否则第一轮就误判到底直接收工。
7. **删完再扫一遍确认**：`--dry-run` 应显示"未回关 0"。数字对不上就是上面 3/4 条的 bug 回来了。

## 实测记录

- 2026-12-02：`@ianlee168` 802 following → 500，删除 302 个未回关（互关 500 全保留），
  失败 0。单轮 302 次 unfollow 未触发 X 限流（8~15s 冷却、整轮约 1.5 小时）。
- 完成判据：`--dry-run` → `抓到 500 个 following / 互关 500 / 未回关 0`。
- 2026-12-02 加白名单：45 条规则，拿上一轮被删的 304 人名单回放校验 → 保护 45 / 可删 259
  （断言 `保护 + 可删 == 总数` 且两集合无交集）。真实 dry-run：白名单加载 45 条 → 500 following
  全互关 → 0 候选，未误删。

## 想撤销？

X 没有批量撤销，只能手动重新关注。清理前先 `--dry-run` 留一份名单。
