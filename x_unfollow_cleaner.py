#!/usr/bin/env python3
"""
X Unfollow Cleaner - 不耗费 API，免费批量清理 X 骗关用户
Playwright + camoufox Firefox 浏览器自动化

用法:
  python3 x_unfollow_cleaner.py --username 你的用户名                    # 全量扫描+清理
  python3 x_unfollow_cleaner.py --username 你的用户名 --dry-run         # 干跑（只打印）
  python3 x_unfollow_cleaner.py --username 你的用户名 --min-following 1 --max-following 4999  # 过滤大V
  python3 x_unfollow_cleaner.py --login                                  # 引导登录
"""

import argparse
import asyncio
import json
import os
import random
import re
import time
from pathlib import Path

from playwright.async_api import async_playwright

FIREFOX_BIN = os.path.expanduser("~/.cache/camoufox/camoufox-bin")
COOKIE_FILE = os.path.expanduser("~/.x_browser_cookies.json")
PROGRESS_FILE = "/tmp/x-unfollow-progress.json"
LOG_FILE = "/tmp/x-unfollow-cleaner.log"


def log(msg: str):
    ts = time.strftime("%H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line)
    with open(LOG_FILE, "a") as f:
        f.write(line + "\n")


def save_progress(done: int, failed: int):
    with open(PROGRESS_FILE, "w") as f:
        json.dump({"done": done, "failed": failed, "ts": time.time()}, f)


def load_progress() -> dict:
    if os.path.exists(PROGRESS_FILE):
        with open(PROGRESS_FILE) as f:
            return json.load(f)
    return {"done": 0, "failed": 0}


def save_cookies(cookies: list):
    os.makedirs(os.path.dirname(COOKIE_FILE), exist_ok=True)
    with open(COOKIE_FILE, "w") as f:
        json.dump(cookies, f, indent=2)
    os.chmod(COOKIE_FILE, 0o600)


def load_cookies() -> list:
    if not os.path.exists(COOKIE_FILE):
        return []
    with open(COOKIE_FILE) as f:
        return json.load(f)


async def get_browser_context(async_playwright_instance):
    """创建 Playwright + camoufox headless Firefox"""
    browser = await async_playwright_instance.firefox.launch(
        headless=True,
        executable_path=FIREFOX_BIN,
        args=["--no-sandbox", "--disable-dev-shm-usage"]
    )
    context = await browser.new_context(
        viewport={"width": 1280, "height": 800},
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:135.0) Gecko/20100101 Firefox/135.0"
    )
    return browser, context


async def ensure_logged_in(page) -> bool:
    """检查 cookie 是否有效（必须真正确认已登录，否则静默 0 结果会被误报为成功）"""
    await page.goto("https://x.com/home", wait_until="domcontentloaded", timeout=30000)
    await asyncio.sleep(5)
    url = page.url.lower()
    if "login" in url or "onboarding" in url or "i/flow" in url:
        log("❌ Cookie 已失效，请重新登录")
        return False
    try:
        if await page.query_selector('[data-testid="SideNav_AccountSwitcher_Button"]'):
            return True
    except Exception:
        pass
    log("❌ Cookie 已失效（未出现已登录界面），请重新登录")
    return False


async def login(context) -> bool:
    """弹出浏览器引导用户登录"""
    page = await context.new_page()
    await page.goto("https://x.com/i/flow/login", wait_until="load", timeout=30000)
    log("👉 请在弹出的浏览器窗口中完成登录...")
    try:
        await page.wait_for_url("**/home", timeout=120000)
        log("✅ 检测到登录成功")
        cookies = await context.cookies()
        save_cookies(cookies)
        log(f"✅ Cookies 已保存: {COOKIE_FILE}")
        await page.close()
        return True
    except Exception:
        log("⚠️ 120秒内未检测到登录，请重试")
        await page.close()
        return False


async def collect_following(context, username: str) -> list:
    """抓取指定用户的所有 following 账号"""
    page = await context.new_page()
    await page.goto(f"https://x.com/{username}/following", wait_until="domcontentloaded", timeout=20000)
    await asyncio.sleep(3)

    # 滚动加载更多
    for _ in range(30):
        await page.evaluate("window.scrollBy(0, 800)")
        await asyncio.sleep(0.8)

    # 从页面文本提取 @handle
    body_text = await page.inner_text("body")
    handles = re.findall(r'@([a-zA-Z0-9_]{2,15})', body_text)

    # 过滤导航/系统词汇
    exclude = {
        "home", "explore", "notifications", "messages", "bookmarks",
        "grok", "premium", "i", "settings", "display", "languages",
        "help", "post", "articles", "studio", "analytics", "creator",
        "followers", "following", username.lower()
    }
    following = list(dict.fromkeys(h for h in handles if h.lower() not in exclude))
    log(f"📋 抓到 {len(following)} 个 following 账号")

    await page.close()
    return following


async def get_following_count(page, username: str) -> int:
    """获取某用户的 following 数量"""
    try:
        await page.goto(f"https://x.com/{username}", wait_until="domcontentloaded", timeout=15000)
        await asyncio.sleep(2)
        body = await page.inner_text("body")
        m = re.search(r'([0-9,]+)\s+(?:正在关注|Following)', body)
        if m:
            return int(m.group(1).replace(",", ""))
    except Exception:
        pass
    return 0


async def is_mutual(page, my_username: str, target_username: str) -> bool:
    """检查 target 是否也关注了我（mutual）"""
    try:
        await page.goto(f"https://x.com/{target_username}/followers", wait_until="domcontentloaded", timeout=15000)
        await asyncio.sleep(2)
        body = await page.inner_text("body")
        # 检查我的用户名是否出现在关注者列表中
        return my_username.lower() in body.lower() or f"@{my_username.lower()}" in body.lower()
    except Exception:
        return False


async def unfollow_one(page, username: str) -> bool:
    """点击 Following 按钮取消关注"""
    try:
        await page.goto(f"https://x.com/{username}", wait_until="domcontentloaded", timeout=20000)
        await asyncio.sleep(3)

        # 找"正在关注"按钮（data-testid 末尾是 -unfollow）
        all_btns = await page.query_selector_all("[data-testid]")
        unfollow_btn = None
        for btn in all_btns:
            tid = await btn.get_attribute("data-testid")
            if tid and tid.endswith("-unfollow"):
                txt = (await btn.inner_text()).strip()
                if "正在关注" in txt or "Following" in txt:
                    unfollow_btn = btn
                    break

        if not unfollow_btn:
            log(f"  ⚠️ @{username}: 未找到正在关注按钮（可能已未关注）")
            return True  # 已是 unfollow 状态视为成功

        await unfollow_btn.click()
        await asyncio.sleep(random.uniform(1.5, 2))

        # 确认弹窗
        confirm = await page.query_selector('[data-testid="confirmationSheetConfirm"]')
        if confirm:
            await confirm.click()
            await asyncio.sleep(random.uniform(1.5, 2))

        log(f"  ✅ Unfollow: @{username}")
        return True

    except Exception as e:
        log(f"  ❌ @{username} 出错: {e}")
        return False


async def run_cleaner(username: str, min_following: int, max_following: int, limit: int):
    """主流程：抓取 → 检查互关 → 删除非互关"""
    progress = load_progress()
    done = progress["done"]
    failed = progress["failed"]

    p = await async_playwright().start()
    browser, context = await get_browser_context(p)

    cookies = load_cookies()
    if not cookies:
        log("📂 无 cookies，开始引导登录...")
        if not await login(context):
            await browser.close()
            await p.stop()
            return
    else:
        log("📂 使用已保存的 cookies...")
        page = await context.new_page()
        if not await ensure_logged_in(page):
            await page.close()
            if not os.environ.get("DISPLAY"):
                log("❌ 非交互环境（无 DISPLAY）：无法弹出浏览器引导登录，请手动刷新 cookie 文件后重跑")
                await browser.close()
                await p.stop()
                raise SystemExit(2)
            if not await login(context):
                await browser.close()
                await p.stop()
                raise SystemExit(2)
        else:
            await page.close()

    # 抓取所有 following
    all_following = await collect_following(context, username)

    if not all_following:
        log("❌ Cookie 已失效或页面未登录：抓到 0 个 following 账号，终止（未做任何操作）")
        await browser.close()
        await p.stop()
        raise SystemExit(2)

    if limit > 0:
        all_following = all_following[:limit]

    log(f"🚀 开始检查 {len(all_following)} 个账号的互关状态...")

    page = await context.new_page()
    to_unfollow = []

    for i, target in enumerate(all_following):
        if i < done:
            continue

        log(f"[{i+1}/{len(all_following)}] 检查: @{target}")

        # 检查 following 数量，过滤大 V
        following_count = await get_following_count(page, target)
        log(f"  📊 following 数: {following_count}")

        if not (min_following <= following_count <= max_following):
            log(f"  ⏭️ 跳过（不在 {min_following}~{max_following} 范围内）")
            done += 1
            save_progress(done, failed)
            await asyncio.sleep(random.uniform(1, 2))
            continue

        # 检查是否 mutual
        if await is_mutual(page, username, target):
            log(f"  🤝 互关，跳过")
        else:
            log(f"  🚫 非互关，加入删除列表")
            to_unfollow.append(target)

        await asyncio.sleep(random.uniform(1, 2))

    log(f"\n📊 检查完成：{len(to_unfollow)} 个非互关账号待删除")
    await page.close()

    # 开始删除
    page = await context.new_page()
    for i, target in enumerate(to_unfollow):
        log(f"[{i+1}/{len(to_unfollow)}] 删除: @{target}")
        ok = await unfollow_one(page, target)
        if ok:
            done += 1
        else:
            failed += 1
        save_progress(done, failed)

        wait = random.uniform(8, 15)
        log(f"  ⏱ 冷却 {wait:.1f}s...")
        await asyncio.sleep(wait)

    await page.close()
    await browser.close()
    await p.stop()

    log(f"\n🏁 完成！成功: {done}, 失败: {failed}")


async def main():
    parser = argparse.ArgumentParser(description="X Unfollow Cleaner - 不花 API 额度清理骗关用户")
    parser.add_argument("--username", "-u", required=True, help="X 用户名（不含 @）")
    parser.add_argument("--min-following", type=int, default=0, help="只清理 following > 此值的账号")
    parser.add_argument("--max-following", type=int, default=999999, help="只清理 following < 此值的账号")
    parser.add_argument("--limit", type=int, default=0, help="最多处理个数（0=不限）")
    parser.add_argument("--dry-run", action="store_true", help="干跑模式，不实际操作")
    parser.add_argument("--login", action="store_true", help="弹出浏览器引导登录")
    args = parser.parse_args()

    # 清理旧日志
    if os.path.exists(LOG_FILE):
        os.remove(LOG_FILE)

    if args.login:
        p = await async_playwright().start()
        browser, context = await get_browser_context(p)
        await login(context)
        await browser.close()
        await p.stop()
        return

    username = args.username.lstrip("@")

    if args.dry_run:
        log(f"✅ Dry-run 模式：检查脚本语法正确")
        log(f"   用户名: {username}")
        log(f"   过滤: following {args.min_following}~{args.max_following}")
        return

    await run_cleaner(username, args.min_following, args.max_following, args.limit)


if __name__ == "__main__":
    asyncio.run(main())
