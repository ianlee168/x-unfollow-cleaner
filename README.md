# X Unfollow Cleaner

> 不耗费 API，免费查 X.com 骗关用户并一键删除（可设条件：大 V 不清）

用 Playwright + camoufox Firefox 浏览器自动化，批量清理 X 账号 following 中未回关的骗关用户。

**完全免费 · 无需 API Key · 断点续传 · 可过滤大 V**

---

## 功能

- ✅ 抓取账号所有 following
- ✅ 逐一检查是否 mutual（互关）
- ✅ 自动 unfollow 非互关账号
- ✅ 白名单（指定账号永不删除，支持通配符）
- ✅ following 数量过滤（可保留大 V）
- ✅ 断点续传（失败重跑不重复）
- ✅ 无需 API，完全浏览器自动化

---

## 快速开始

### 1. 安装依赖

```bash
pip install playwright camoufox
python -m camoufox install
```

### 2. 登录 X.com（二选一）

**方式 A：手动提供 cookie（推荐）**

从浏览器复制 `auth_token`、`ct0`、`twid` 到 `~/.x_browser_cookies.json`：

```json
[
  {"domain": ".x.com", "name": "auth_token", "value": "你的auth_token", "path": "/", "secure": true},
  {"domain": ".x.com", "name": "ct0", "value": "你的ct0", "path": "/", "secure": true},
  {"domain": ".x.com", "name": "twid", "value": "你的twid", "path": "/", "secure": true}
]
```

**方式 B：脚本引导登录**

```bash
python3 x_unfollow_cleaner.py --login
```

### 3. 执行清理

```bash
# 清理所有非互关（following 1~4999 的中型账号）
python3 x_unfollow_cleaner.py -u 你的用户名 --min-following 1 --max-following 4999

# 干跑（只打印，不实际操作）
python3 x_unfollow_cleaner.py -u 你的用户名 --dry-run

# 只处理前 50 个
python3 x_unfollow_cleaner.py -u 你的用户名 --limit 50

# 白名单：永不删除的账号（默认文件 ~/.x-unfollow-allowlist.txt）
python3 x_unfollow_cleaner.py --show-allowlist
python3 x_unfollow_cleaner.py --allowlist-add elonmusk YouTube
```

### 白名单怎么用

一行一个 handle（可带 `@`），`#` 后是注释，大小写不敏感，支持通配符（`*bbc*`）。
名单里的账号即使没回关也永远不删；每次跑都会打印 `🛡️ 白名单保护 N 个`。
白名单文件不随仓走（避免个人关注名单进 public 仓），换机器记得带过去或用 `--allowlist` 指路径。

---

## 参数说明

| 参数 | 默认 | 说明 |
|------|------|------|
| `-u, --username` | 必填 | X 用户名（不含 @） |
| `--min-following` | 0 | 只处理 following > 此值的账号 |
| `--max-following` | 999999 | 只处理 following < 此值的账号 |
| `--limit` | 0 | 最多处理个数（0=不限） |
| `--dry-run` | False | 干跑模式，不实际操作 |
| `--login` | False | 弹出浏览器引导登录 |
| `--allowlist` | `~/.x-unfollow-allowlist.txt` | 白名单文件路径 |
| `--allowlist-add HANDLE...` | — | 追加 handle 后退出 |
| `--show-allowlist` | — | 打印白名单后退出 |

---

## 每月 Cron 自动执行

```bash
# 每月 2 日凌晨 3 点自动清理中型账号（following 1~4999）
cronjob create \
  --name "x-unfollow-monthly" \
  --prompt "执行 x-unfollow-cleaner：python3 /path/to/x_unfollow_cleaner.py -u 你的用户名 --min-following 1 --max-following 4999；完成后报告成功/失败数量" \
  --schedule "0 3 2 * *"
```

---

## 工作原理

```
1. 加载 cookie 登录 x.com
2. 访问 /{username}/following 抓取所有 following 账号
3. 逐一访问 {target}/followers 检查 @username 是否出现（互关判断）
4. 非互关 → 点击 [data-testid$="-unfollow"] 按钮 unfollow
5. 每操作一个账号等待 8~15 秒随机冷却，防限流
```

---

## 文件

- `x_unfollow_cleaner.py` — 主脚本
- `README.md` — 使用文档
- `SKILL.md` — Hermes Agent skill 元数据
- `allowlist.example.txt` — 白名单样例（真名单放 `~/.x-unfollow-allowlist.txt`）

---

## 注意事项

- Cookie 会过期，数天未用后可能需要重新登录
- 冷却时间默认 8~15 秒，防止被限流
- X 偶尔改版可能导致按钮定位失败，留意 log 输出
- Unfollow 无法批量撤销，只能手动重新关注