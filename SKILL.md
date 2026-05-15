---
name: x-unfollow-cleaner
description: 不耗费 API，免费查 X.com 骗关用户（一键删除 following 中未回关者，支持过滤大 V），可设 Cron 每月自动执行
category: social-media
tags: [x, twitter, unfollow, browser-automation, playwright]
version: 1.0.0
author: ianlee168
license: MIT
---

# X Unfollow Cleaner

不花一分钱 API 额度，用 Playwright + camoufox 浏览器自动化批量清理 X 账号 following 中未回关的骗关用户。

**核心原理：**
1. 用 headless Firefox 登录 X.com（cookie 保存本地）
2. 访问自己的 `/following` 列表，抓取所有 following 账号
3. 逐一访问每个 following 的 `/followers` 页面，检查对方是否也关注了我
4. 未回关 → 直接点击 `[data-testid$="-unfollow"]` 按钮取消关注
5. 可设置 following 数阈值（如 `<5000`），过滤大 V 不清

---

## 前置条件

### 1. 安装 Playwright + camoufox

```bash
pip install playwright camoufox
playwright install firefox
# 或一键
python -m camoufox install
```

### 2. 获取 X.com 登录 Cookie

Cookie 来源（两种方式）：

**方式 A：从浏览器复制（推荐）**
1. 在 Chrome/Firefox 登录 x.com
2. 打开开发者工具 → Application → Cookies → x.com
3. 复制 `auth_token`、`ct0`、`twid` 三个 cookie 的值
4. 手动拼接成 JSON 格式：

```json
[
  {"domain": ".x.com", "name": "auth_token", "value": "你的auth_token值", "path": "/", "secure": true},
  {"domain": ".x.com", "name": "ct0", "value": "你的ct0值", "path": "/", "secure": true},
  {"domain": ".x.com", "name": "twid", "value": "你的twid值", "path": "/", "secure": true}
]
```

**方式 B：用脚本引导登录（弹浏览器窗口）**
```bash
python3 x_unfollow_cleaner.py --login
```

保存路径：`~/.x_browser_cookies.json`（600 权限）

---

## 使用方法

### 首次全量清理

```bash
# 抓取所有 following → 检查是否互关 → 自动 unfollow 非互关
python3 x_unfollow_cleaner.py --username 你的用户名

# 示例：只清理 following<5000 的中型账号，不动大 V
python3 x_unfollow_cleaner.py --username ianlee168 --min-following 1 --max-following 4999

# 干跑（只打印名单，不实际操作）
python3 x_unfollow_cleaner.py --username ianlee168 --dry-run
```

### 断点续传

任务中途失败？直接再跑一次，脚本自动从 `/tmp/x-unfollow-progress.json` 读取进度，跳过已完成的账号：

```bash
python3 x_unfollow_cleaner.py --username ianlee168
```

### 每月 Cron 自动执行

`--min-following 1 --max-following 4999` 过滤掉大 V，只清中小企业账号：

```bash
# 每月 2 日凌晨 3 点执行
cronjob create \
  --name "x-unfollow-monthly" \
  --prompt "执行 x-unfollow-cleaner：python3 /home/ianlee168/x-unfollow-cleaner/x_unfollow_cleaner.py --username ianlee168 --min-following 1 --max-following 4999；完成后报告成功/失败数量" \
  --schedule "0 3 2 * *" \
  --deliver origin
```

---

## 参数说明

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `--username` | 必填 | X 用户名（不含 @） |
| `--min-following` | 0 | 只清理 following > 此值的账号 |
| `--max-following` | 999999 | 只清理 following < 此值的账号 |
| `--dry-run` | False | 干跑模式，不实际操作 |
| `--limit` | 0 | 最多处理个数（0=不限） |
| `--login` | False | 弹出浏览器引导登录 |
| `--progress-file` | /tmp/x-unfollow-progress.json | 进度文件路径 |

---

## 工作流程

```
1. [登录] 加载 ~/.x_browser_cookies.json
2. [抓取] 访问 https://x.com/{username}/following
          滚动页面抓取所有 following 账号
3. [过滤] 根据 --min-following / --max-following 过滤目标
4. [验证] 逐一访问 {target}/followers 页面
          检查页面是否包含 @username（判断是否互关）
5. [删除] 对非互关账号点击 [data-testid$="-unfollow"] 按钮
6. [冷却] 每操作一个账号等待 8~15 秒（随机），防限流
7. [记录] 进度写入 /tmp/x-unfollow-progress.json
```

---

## 文件说明

- `x_unfollow_cleaner.py` — 主脚本
- `README.md` — 本文档
- `SKILL.md` — Hermes Agent skill 元数据

---

## 注意事项

1. **Cookie 会过期**：建议每隔几天刷新一次 cookie
2. **冷却时间**：默认 8~15 秒随机，防止被限流
3. **大 V 不过`：默认不过滤，通过 `--max-following` 保护大 V
4. **断点续传**：进度自动保存，失败后可随时重跑
5. **无需 API**：纯浏览器自动化，完全免费

---

## 故障排除

### "未找到正在关注按钮"

可能原因：
- Cookie 过期 → 重新登录
- 对方已不是 Following 状态（已被对方清粉）
- X 页面结构变化（X 偶尔改版）

解决：更新 cookie，或删掉 `~/.x_browser_cookies.json` 重新引导登录

### 页面加载超时

```bash
# 手动加载 cookie 测试
curl -s --cookie "auth_token=xxx" https://x.com | grep "<title>"
```

### 想撤销？

X 没有批量撤销功能，只能手动重新关注。可在执行前截图记录要删除的账号名单。
