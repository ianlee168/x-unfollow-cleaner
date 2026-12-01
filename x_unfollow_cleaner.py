#!/usr/bin/env python3
"""
X Unfollow Cleaner v2 - 不耗费 API，免费批量清理 X 骗关用户

v2 原理：
  X 在「我的 following 列表」里给回关我的账号加 "Follows you" 徽章。
  一次滚动抓取整页 UserCell 即可判互关（v1 逐个打开对方 followers 页找自己
  handle，会命中侧边栏自己的 @handle，恒判互关 → 永远不清理）。
  清理阶段不跳转主页，直接在列表里点 Following 按钮，省内存省时间。

防呆：
  - 不加载图片 + 低内存 prefs（7GB 小内存机防空 OOM）
  - 点完后校验按钮变成 Follow 才算成功（防误报成功）
  - 连续 5 次失败自动中止（多半是 X 限流）
  - 进度落 /tmp/x-unfollow-progress.json，重复运行不会重删

用法:
  python3 x_unfollow_cleaner.py -u ianlee168 --min-following 1 --max-following 4999
  python3 x_unfollow_cleaner.py -u ianlee168 --dry-run
  python3 x_unfollow_cleaner.py --login                # 引导登录（需桌面环境）
"""

import argparse
import asyncio
import json
import os
import random
import re
import time

from playwright.async_api import async_playwright

FIREFOX_BIN = os.path.expanduser("~/.cache/camoufox/camoufox-bin")
COOKIE_FILE = os.path.expanduser("~/.x_browser_cookies.json")
PROGRESS_FILE = "/tmp/x-unfollow-progress.json"
LOG_FILE = "/tmp/x-unfollow-cleaner.log"

MUTUAL_MARKS = ("Follows you", "关注了你")
FOLLOW_BTN_MARKERS = ("Following", "正在关注")


def log(msg: str):
    ts = time.strftime("%H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    with open(LOG_FILE, "a") as f:
        f.write(line + "\n")


def save_progress(data: dict):
    with open(PROGRESS_FILE, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def load_progress() -> dict:
    if os.path.exists(PROGRESS_FILE):
        try:
            d = json.load(open(PROGRESS_FILE))
            if isinstance(d, dict) and isinstance(d.get("unfollowed"), list):
                d.setdefault("failed", [])
                return d
        except Exception:
            pass
    return {"unfollowed": [], "failed": []}


def save_cookies(cookies: list):
    os.makedirs(os.path.dirname(COOKIE_FILE), exist_ok=True)
    with open(COOKIE_FILE, "w") as f:
        json.dump(cookies, f, indent=2)
    os.chmod(COOKIE_FILE, 0o600)


def load_cookies() -> list:
    if not os.path.exists(COOKIE_FILE):
        return []
    return json.load(open(COOKIE_FILE))


async def get_browser_context(pw):
    """headless camoufox Firefox + 低内存配置（7GB 小内存机防空 OOM）"""
    browser = await pw.firefox.launch(
        headless=True,
        executable_path=FIREFOX_BIN,
        firefox_user_prefs={
            "permissions.default.image": 2,       # 不加载图片：头像/照片是最大内存来源
            "browser.cache.memory.capacity": 16384,
            "browser.cache.disk.enable": False,
            "media.memory_cache_max_size": 4096,
            "dom.ipc.processCount": 1,
        },
        args=["--no-sandbox", "--disable-dev-shm-usage"],
    )
    context = await browser.new_context(
        viewport={"width": 1280, "height": 900},
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:135.0) Gecko/20100101 Firefox/135.0",
    )
    return browser, context


async def ensure_logged_in(page) -> bool:
    await page.goto("https://x.com/home", wait_until="domcontentloaded", timeout=40000)
    await asyncio.sleep(5)
    url = page.url.lower()
    if "login" in url or "onboarding" in url or "i/flow" in url:
        log("❌ Cookie 已失效（被重定向到登录页），请重新登录")
        return False
    try:
        if await page.query_selector('[data-testid="SideNav_AccountSwitcher_Button"]'):
            return True
    except Exception:
        pass
    log("❌ Cookie 已失效（未出现已登录界面），请重新登录")
    return False


async def login(context) -> bool:
    page = await context.new_page()
    await page.goto("https://x.com/i/flow/login", wait_until="load", timeout=30000)
    log("👉 请在弹出的浏览器窗口中完成登录...")
    try:
        await page.wait_for_url("**/home", timeout=180000)
        log("✅ 检测到登录成功")
        save_cookies(await context.cookies())
        log(f"✅ Cookies 已保存: {COOKIE_FILE}")
        await page.close()
        return True
    except Exception:
        log("⚠️ 180 秒内未检测到登录，请重试")
        await page.close()
        return False


def parse_count(text: str):
    m = re.search(r'([0-9][0-9,\.]*)\s*(?:正在关注|Following)', text)
    if not m:
        return None
    raw = m.group(1).replace(",", "").rstrip(".")
    try:
        return int(float(raw))
    except Exception:
        return None


CELL_JS = """els => els.map(e => {
    const a = e.querySelector('a[href^="/"]');
    const btn = e.querySelector('[data-testid$="-unfollow"], [data-testid$="-follow"]');
    return {
        href: a ? a.getAttribute('href') : null,
        text: e.innerText.replace(/\\n/g, ' | '),
        btnTestId: btn ? btn.getAttribute('data-testid') : null,
        btnText: btn ? btn.innerText.trim() : null
    };
})"""


def handle_of(cell: dict) -> str:
    href = (cell.get("href") or "").strip("/")
    return href.split("/")[0] if href else ""


async def scrape_following(page, username: str, rounds: int = 60) -> dict:
    """抓取 /<username>/following 全部 UserCell，返回 {handle: is_mutual}"""
    await page.goto(f"https://x.com/{username}/following", wait_until="domcontentloaded", timeout=40000)
    await asyncio.sleep(4)

    found = {}
    stall = 0
    used = 0
    for i in range(rounds):
        used = i + 1
        cells = await page.eval_on_selector_all('[data-testid="UserCell"]', CELL_JS)
        before = len(found)
        for c in cells:
            h = handle_of(c)
            if not h or h.lower() == username.lower():
                continue
            # 只统计我确实在关注的（按钮是 -unfollow）。X 会往列表里插入
            # "Suggested for you" 之类的推荐 cell（按钮是 -follow），别算进来。
            if not (c.get("btnTestId") or "").endswith("-unfollow"):
                continue
            mutual = any(m in (c.get("text") or "") for m in MUTUAL_MARKS)
            found[h] = found.get(h, False) or mutual
        stall = stall + 1 if len(found) == before else 0
        if stall >= 3:
            break
        await page.evaluate("window.scrollBy(0, 2400)")
        await asyncio.sleep(random.uniform(1.0, 1.6))
    log(f"📋 抓到 {len(found)} 个 following（{used} 轮滚动后收敛）")
    return found


async def get_following_count(page, target: str):
    """打开对方主页读 following 数；读不到返回 None（未知，绝不当作 0）"""
    for attempt in range(2):
        try:
            await page.goto(f"https://x.com/{target}", wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(3.0 if attempt == 0 else 5.0)
            col = await page.query_selector('[data-testid="primaryColumn"]')
            body = await (col.inner_text() if col else page.inner_text("body"))
            n = parse_count(body)
            if n is not None:
                return n
        except Exception:
            pass
    return None


async def unfollow_inline(page, handle: str) -> bool:
    """在 following 列表里点掉该账号的 Following 按钮，并校验按钮变成 Follow"""
    try:
        sel = f'a[href="/{handle}"]'
        if not await page.query_selector(sel):
            log(f"  ⚠️ @{handle}: 当前视口内找不到该行（列表虚拟化）")
            return False
        await page.eval_on_selector(sel, "e => e.scrollIntoView({block:'center'})")
        await asyncio.sleep(0.6)

        btn_testid = await page.evaluate(
            """(h) => {
                const a = document.querySelector(`a[href="/${h}"]`);
                if (!a) return null;
                const cell = a.closest('[data-testid="UserCell"]');
                if (!cell) return null;
                const b = cell.querySelector('[data-testid$="-unfollow"], [data-testid$="-follow"]');
                return b ? b.getAttribute('data-testid') : null;
            }""", handle)
        if not btn_testid:
            log(f"  ⚠️ @{handle}: 未找到关注按钮")
            return False
        if btn_testid.endswith("-follow") and not btn_testid.endswith("-unfollow"):
            log(f"  ↪️ @{handle}: 已是未关注状态")
            return True

        await page.evaluate(
            """(h) => {
                const a = document.querySelector(`a[href="/${h}"]`);
                const cell = a.closest('[data-testid="UserCell"]');
                cell.querySelector('[data-testid$="-unfollow"]').click();
            }""", handle)
        await asyncio.sleep(random.uniform(1.2, 2.0))
        # 确认弹窗：用 JS 点（Playwright 的 pointer click 常被悬停卡片/overlay 挡住）
        for _ in range(3):
            clicked = await page.evaluate(
                """() => {
                    const b = document.querySelector('[data-testid="confirmationSheetConfirm"]');
                    if (!b) return false;
                    b.click();
                    return true;
                }""")
            if clicked:
                break
            await asyncio.sleep(0.8)
        await asyncio.sleep(random.uniform(1.2, 2.0))
        # 关掉可能残留的浮层
        await page.keyboard.press("Escape")

        # 校验：按钮应变成 -follow
        for _ in range(6):
            tid = await page.evaluate(
                """(h) => {
                    const a = document.querySelector(`a[href="/${h}"]`);
                    if (!a) return null;
                    const cell = a.closest('[data-testid="UserCell"]');
                    const b = cell ? cell.querySelector('[data-testid$="-unfollow"], [data-testid$="-follow"]') : null;
                    return b ? b.getAttribute('data-testid') : null;
                }""", handle)
            if tid and tid.endswith("-follow") and not tid.endswith("-unfollow"):
                log(f"  ✅ Unfollow: @{handle}")
                return True
            await asyncio.sleep(1.0)
        log(f"  ❌ @{handle}: 点击后按钮未变化（可能被限流）")
        return False
    except Exception as e:
        log(f"  ❌ @{handle} 出错: {e}")
        return False


async def run_cleaner(username: str, min_following: int, max_following: int, limit: int, dry_run: bool):
    progress = load_progress()
    p = await async_playwright().start()
    browser, context = await get_browser_context(p)

    cookies = load_cookies()
    if cookies:
        await context.add_cookies(cookies)
        log(f"📂 已注入 {len(cookies)} 条 cookies 到浏览器上下文")

    page = await context.new_page()
    if not await ensure_logged_in(page):
        await page.close()
        if not os.environ.get("DISPLAY"):
            log("❌ 非交互环境（无 DISPLAY）：无法弹窗登录，请手动刷新 cookie 文件后重跑")
            await browser.close()
            await p.stop()
            raise SystemExit(2)
        if not await login(context):
            await browser.close()
            await p.stop()
            raise SystemExit(2)

    await page.goto(f"https://x.com/{username}", wait_until="domcontentloaded", timeout=40000)
    await asyncio.sleep(3)
    initial_count = parse_count(await page.inner_text("body"))
    log(f"👤 @{username} 当前 following 数: {initial_count if initial_count is not None else '未知'}")

    following = await scrape_following(page, username)
    if not following:
        log("❌ 抓到 0 个 following，终止（未做任何操作）")
        await browser.close()
        await p.stop()
        raise SystemExit(2)

    non_mutual = [h for h, mutual in following.items() if not mutual]
    mutual = [h for h, mutual in following.items() if mutual]
    already = set(progress.get("unfollowed", []))
    candidates = [h for h in non_mutual if h not in already]
    log(f"📊 互关 {len(mutual)} / 未回关 {len(non_mutual)} / 历史已删 {len(already)}")

    if dry_run:
        log(f"🧪 Dry-run：本次可清理 {len(candidates)} 个: " + ", ".join("@" + h for h in candidates[:80]) + (" ..." if len(candidates) > 80 else ""))
        await browser.close()
        await p.stop()
        return

    if not candidates:
        log("🏁 没有需要清理的账号")
        await browser.close()
        await p.stop()
        return

    if limit > 0:
        candidates = candidates[:limit]
    cand_set = set(candidates)
    log(f"🚀 开始清理 {len(cand_set)} 个未回关账号（单页滚动模式）...")

    # 回到列表顶部，一遍滚动一遍点
    await page.goto(f"https://x.com/{username}/following", wait_until="domcontentloaded", timeout=40000)
    await asyncio.sleep(3)
    try:
        await page.wait_for_selector('[data-testid="UserCell"]', timeout=30000)
    except Exception:
        log("⚠️ 等待 following 列表渲染超时，重试一次")
        await page.reload(wait_until="domcontentloaded")
        await page.wait_for_selector('[data-testid="UserCell"]', timeout=30000)
    await asyncio.sleep(1.5)
    done_set, ok, fail, consec_fail, stall = set(), 0, 0, 0, 0
    rounds = 0
    while rounds < 80 and len(done_set) < len(cand_set):
        rounds += 1
        cells = await page.eval_on_selector_all('[data-testid="UserCell"]', CELL_JS)
        todo = []
        for c in cells:
            h = handle_of(c)
            if h in cand_set and h not in done_set:
                todo.append(h)
        if not cells:
            stall += 1
            if stall >= 6:
                log("⚠️ 列表持续为空，终止（进度已保留）")
                break
            await asyncio.sleep(2.5)
            continue

        for h in todo:
            if len(done_set) >= len(cand_set):
                break
            done_set.add(h)
            log(f"[{len(done_set)}/{len(cand_set)}] 处理 @{h}")
            good = await unfollow_inline(page, h)
            if good:
                ok += 1
                consec_fail = 0
                progress["unfollowed"].append(h)
            else:
                fail += 1
                consec_fail += 1
                progress["failed"].append(h)
            save_progress(progress)
            if consec_fail >= 5:
                log("⛔ 连续 5 次失败，疑似被 X 限流，自动中止（保留进度）")
                break
            wait = random.uniform(8, 15)
            log(f"  ⏱ 冷却 {wait:.1f}s...")
            await asyncio.sleep(wait)
        if consec_fail >= 5:
            break

        # 没命中就看是否到底；到底且连续两轮无命中才收工
        at_bottom = await page.evaluate(
            "() => window.scrollY + window.innerHeight >= Math.max(document.body.scrollHeight, document.documentElement.scrollHeight) - 600")
        await page.evaluate("window.scrollBy(0, 1700)")
        await asyncio.sleep(random.uniform(1.2, 2.0))
        if not todo:
            stall = stall + 1 if at_bottom else 0
            if stall >= 4:
                log("📍 已滚到底且连续多轮无命中，收工")
                break
        else:
            stall = 0
            # 点完之后列表可能跳动，往回退一点保证不漏
            await page.evaluate("window.scrollBy(0, -300)")
            await asyncio.sleep(0.5)

    await page.goto(f"https://x.com/{username}", wait_until="domcontentloaded", timeout=40000)
    await asyncio.sleep(3)
    final_count = parse_count(await page.inner_text("body"))

    log("")
    log(f"🏁 完成！成功删除: {ok}, 失败: {fail}")
    log(f"📉 following: {initial_count if initial_count is not None else '未知'} → {final_count if final_count is not None else '未知'}")
    log(f"   本轮扫描：互关 {len(mutual)}，未回关 {len(non_mutual)}，总抓到 {len(following)}")

    await page.close()
    await browser.close()
    await p.stop()


async def main():
    parser = argparse.ArgumentParser(description="X Unfollow Cleaner - 清理未回关账号")
    parser.add_argument("--username", "-u", required=True, help="X 用户名（不含 @）")
    parser.add_argument("--min-following", type=int, default=0, help="兼容参数（v2 用 Follows-you 徽章判定，不再逐个读 following 数）")
    parser.add_argument("--max-following", type=int, default=999999, help="兼容参数（同 --min-following）")
    parser.add_argument("--limit", type=int, default=0, help="最多处理个数（0=不限）")
    parser.add_argument("--dry-run", action="store_true", help="只列出，不实际操作")
    parser.add_argument("--login", action="store_true", help="弹出浏览器引导登录")
    args = parser.parse_args()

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
    await run_cleaner(username, args.min_following, args.max_following, args.limit, args.dry_run)


if __name__ == "__main__":
    asyncio.run(main())
