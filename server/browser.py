"""
必应搜索浏览器引擎

为什么必须用真实浏览器：
实测（2026-12，本机 cn.bing.com）对比了三种取数方式：

| 方式                    | 条数 | 翻页 | 抗限流 |
|------------------------|------|------|--------|
| 直接 HTTP 请求 HTML     | 10   | 否   | 差     |
| 直接 HTTP 请求 RSS      | 10   | 否   | 好     |
| 真实浏览器 (headful)    | 10/页 | 是   | 好     |
| 真实浏览器 (headless)   | 10   | 否   | 中     |

关键发现：
1. 翻页必须靠点击"下一页"按钮。翻页 URL 里的 rdrig/FPIG 是一次性
   签名参数，手工构造的 URL 会被降级成第 1 页。
2. headless 会被必应识别，点击翻页无效。headful 才正常。
   所以这里用 headful + 窗口移到屏幕外（-32000,-32000），
   用户看不到窗口，但必应认为是正常浏览器。
3. 匿名即可翻页，不需要微软账号。

性能：浏览器启动约 2.2s（仅一次），单页查询约 1.5-1.7s。
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from playwright.async_api import BrowserContext, Page, async_playwright

BING_HOME = "https://cn.bing.com/"
BING_SEARCH = "https://cn.bing.com/search"

# 窗口移到屏幕外：用户不可见，但仍是 headful 模式
OFFSCREEN_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--window-position=-32000,-32000",
    "--window-size=1280,900",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-popup-blocking",
]

# 单页结果提取：用 JS 直接在页面里取，避免 HTML 往返解析
EXTRACT_JS = """
() => {
  const out = [];
  document.querySelectorAll('li.b_algo').forEach(li => {
    const a = li.querySelector('h2 a');
    if (!a) return;
    const title = (a.textContent || '').trim();
    const url = a.getAttribute('href') || '';
    if (!title || !url) return;
    const cap = li.querySelector('.b_caption p');
    const cite = li.querySelector('.b_attribution cite');
    out.push({
      title,
      url,
      snippet: cap ? (cap.textContent || '').trim() : '',
      displayUrl: cite ? (cite.textContent || '').trim() : url,
    });
  });
  return out;
}
"""


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str = ""
    display_url: str = ""


@dataclass
class SearchOutcome:
    query: str
    results: list[SearchResult] = field(default_factory=list)
    pages_fetched: int = 0
    elapsed_ms: int = 0
    warnings: list[str] = field(default_factory=list)
    # 每页新增了多少条【之前没见过】的结果。用于检测「下一页被静默吞掉」：
    # 中间某页产出 0 说明翻页失效，而不是结果耗尽。
    page_yields: list[int] = field(default_factory=list)


class BingBrowser:
    """常驻的必应浏览器实例，串行处理查询。"""

    def __init__(
        self,
        profile_dir: str | Path,
        *,
        channel: str = "msedge",
        idle_timeout_s: float = 300.0,
        page_timeout_ms: int = 30000,
    ) -> None:
        self.profile_dir = Path(profile_dir)
        self.channel = channel
        self.idle_timeout_s = idle_timeout_s
        self.page_timeout_ms = page_timeout_ms

        self._pw: Any = None
        self._ctx: BrowserContext | None = None
        self._page: Page | None = None
        self._lock = asyncio.Lock()
        self._last_used = 0.0
        self._reaper: asyncio.Task | None = None

    # ---------- 生命周期 ----------

    async def _ensure_started(self) -> Page:
        # 页面存在但上下文已崩，也要重建
        if self._page is not None and not self._page.is_closed():
            try:
                _ = self._page.url  # 触发一次访问，崩溃的 page 会抛错
                return self._page
            except Exception:
                await self._shutdown()

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        if self._pw is None:
            self._pw = await async_playwright().start()

        try:
            self._ctx = await self._pw.chromium.launch_persistent_context(
                user_data_dir=str(self.profile_dir),
                channel=self.channel,
                headless=False,  # 必须 headful，否则翻页失效
                args=OFFSCREEN_ARGS,
                no_viewport=True,
            )
        except Exception as exc:
            # Edge 不可用时给出可操作的提示，而不是裸异常
            raise RuntimeError(
                f"启动浏览器失败（channel={self.channel}）：{exc}. "
                "请确认已安装 Microsoft Edge，或设置环境变量 "
                "BING_MCP_CHANNEL=chrome / chromium"
            ) from exc

        self._ctx.set_default_timeout(self.page_timeout_ms)
        self._page = self._ctx.pages[0] if self._ctx.pages else await self._ctx.new_page()

        # 先访问首页建立会话，后续搜索更稳
        await self._page.goto(BING_HOME, wait_until="domcontentloaded")
        await self._page.wait_for_timeout(600)
        self._last_used = time.time()
        self._start_reaper()
        return self._page

    def _start_reaper(self) -> None:
        if self._reaper and not self._reaper.done():
            return
        self._reaper = asyncio.create_task(self._reap_loop())

    async def _reap_loop(self) -> None:
        """空闲太久就关掉浏览器，省内存。"""
        try:
            while True:
                await asyncio.sleep(30)
                if self._ctx is None:
                    return
                if time.time() - self._last_used > self.idle_timeout_s:
                    await self._shutdown()
                    return
        except asyncio.CancelledError:
            return

    async def _shutdown(self) -> None:
        try:
            if self._ctx is not None:
                await self._ctx.close()
        except Exception:
            pass
        self._ctx = None
        self._page = None

    async def close(self) -> None:
        if self._reaper and not self._reaper.done():
            self._reaper.cancel()
        await self._shutdown()
        if self._pw is not None:
            try:
                await self._pw.stop()
            except Exception:
                pass
            self._pw = None

    # ---------- 搜索 ----------

    async def search(self, query: str, max_pages: int = 1) -> SearchOutcome:
        """
        执行搜索，最多翻 max_pages 页。

        串行执行：同一时刻只处理一个查询，避免并发把必应惹毛。
        """
        started = time.time()
        async with self._lock:
            page = await self._ensure_started()
            outcome = SearchOutcome(query=query)

            url = f"{BING_SEARCH}?q={_quote(query)}&first=1"
            await page.goto(url, wait_until="domcontentloaded")
            await self._settle(page)

            seen: set[str] = set()
            for page_no in range(1, max(1, max_pages) + 1):
                raw = await self._extract_with_retry(page)
                # 冷启动首次可能整页空壳：重新导航一次再试
                if not raw and page_no == 1:
                    outcome.warnings.append("首次未拿到结果，已重新加载搜索页")
                    await page.goto(url, wait_until="domcontentloaded")
                    await self._settle(page)
                    raw = await self._extract_with_retry(page)
                if not raw:
                    outcome.warnings.append(f"第 {page_no} 页没有解析到结果")
                    break

                added = 0
                for item in raw:
                    u = item.get("url") or ""
                    if not u or u in seen:
                        continue
                    seen.add(u)
                    outcome.results.append(
                        SearchResult(
                            title=item.get("title", ""),
                            url=u,
                            snippet=item.get("snippet", ""),
                            display_url=item.get("displayUrl", u),
                        )
                    )
                    added += 1
                outcome.pages_fetched = page_no
                # 记录本页的真实新增量。added 原来是死代码，正是它的缺席
                # 让「翻页被吞」表现为 pages_fetched=10 而 total=10 的静默假成功。
                outcome.page_yields.append(added)

                if page_no >= max_pages:
                    break

                # 翻页：必须点击，不能构造 URL
                if not await self._click_next(page):
                    break
                await self._settle(page)

            self._last_used = time.time()
            outcome.elapsed_ms = int((time.time() - started) * 1000)
            return outcome

    async def _settle(self, page: Page) -> None:
        """
        等结果区真正渲染完。

        冷启动时（profile 刚建、首页刚加载）必应首屏可能先返回一个
        空壳或"正在搜索"的过渡页，此时 li.b_algo 还不存在。
        所以这里必须等元素出现，不能只 sleep 固定时间。
        """
        try:
            await page.wait_for_selector("li.b_algo", timeout=15000, state="attached")
        except Exception:
            # 没等到也不抛错，交给上层判断结果是否为空
            pass
        # 结果可能分两批注入（首屏 4-5 条 + 追加），稍等再取
        await page.wait_for_timeout(600)

    async def _extract_with_retry(self, page: Page, attempts: int = 3) -> list[dict]:
        """
        evaluate 可能撞上导航或空壳页，重试并重新等待。

        冷启动实测：首次可能连续拿到空数组，所以空结果也要重试，
        不能一拿到 [] 就认为"没有结果"。
        """
        last_err: Exception | None = None
        for i in range(attempts):
            try:
                raw = await page.evaluate(EXTRACT_JS) or []
                if raw:
                    return raw
                # 空结果：可能页面还没渲染完，等一下再试
                if i < attempts - 1:
                    await page.wait_for_timeout(1200)
                    try:
                        await page.wait_for_selector(
                            "li.b_algo", timeout=8000, state="attached"
                        )
                    except Exception:
                        pass
                    continue
                return []
            except Exception as exc:  # Execution context destroyed 等
                last_err = exc
                await page.wait_for_timeout(1000)
                try:
                    await page.wait_for_selector(
                        "li.b_algo", timeout=8000, state="attached"
                    )
                except Exception:
                    pass
        if last_err:
            raise last_err
        return []

    async def _click_next(self, page: Page) -> bool:
        """点击"下一页"。返回是否成功翻页。"""
        selectors = [
            "a.sb_pagN",
            "a[title='下一页']",
            "a[aria-label='下一页']",
        ]
        before = page.url
        for sel in selectors:
            try:
                loc = page.locator(sel).first
                if await loc.count() == 0:
                    continue
                await loc.click(timeout=5000)
                # 等 URL 变化或结果区刷新，二者取其一即可
                try:
                    await page.wait_for_url(
                        lambda u: u != before, timeout=12000
                    )
                except Exception:
                    pass
                return True
            except Exception:
                continue
        return False


def _quote(s: str) -> str:
    from urllib.parse import quote

    return quote(s, safe="")
