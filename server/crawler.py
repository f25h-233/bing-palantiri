"""网页正文抓取：异步 + 并发上限，避免一次抓太多被目标站封。"""

from __future__ import annotations

import asyncio
import re

import httpx

from blacklist import is_blacklisted

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

MAX_CONCURRENCY = 4
TIMEOUT_S = 25.0
MIN_CONTENT_LEN = 50

# 正文容器优先级
SELECTORS = [
    "article",
    "main",
    '[role="main"]',
    ".article-content",
    ".post-content",
    ".main-content",
    "#content",
    ".content",
    "body",
]


async def _fetch_one(client: httpx.AsyncClient, url: str) -> str:
    resp = await client.get(url, follow_redirects=True)
    if resp.status_code >= 400:
        raise RuntimeError(f"HTTP {resp.status_code}")
    html = resp.text
    return _extract(html)


def _extract(html: str) -> str:
    """极简正文提取：去脚本样式，取正文容器文本。"""
    # 去掉不可见/无关标签及其内容
    html = re.sub(
        r"<(script|style|noscript|iframe|svg|nav|footer|header)\b[^>]*>.*?</\1>",
        " ",
        html,
        flags=re.IGNORECASE | re.DOTALL,
    )

    # 按优先级找容器：粗略用标签/class 匹配
    for sel in SELECTORS:
        block = _grab_container(html, sel)
        if block:
            text = _strip_tags(block)
            if len(text) >= MIN_CONTENT_LEN:
                return text

    text = _strip_tags(html)
    if len(text) < MIN_CONTENT_LEN:
        raise RuntimeError("提取的内容太少或为空")
    return text


def _grab_container(html: str, selector: str) -> str | None:
    if selector.startswith("."):
        cls = selector[1:]
        m = re.search(
            rf'<(\w+)\b[^>]*class="[^"]*\b{re.escape(cls)}\b[^"]*"[^>]*>(.*?)</\1>',
            html,
            flags=re.IGNORECASE | re.DOTALL,
        )
        return m.group(2) if m else None
    if selector.startswith("#"):
        id_ = selector[1:]
        m = re.search(
            rf'<(\w+)\b[^>]*id="{re.escape(id_)}"[^>]*>(.*?)</\1>',
            html,
            flags=re.IGNORECASE | re.DOTALL,
        )
        return m.group(2) if m else None
    if selector.startswith("["):
        # [role="main"]
        m = re.search(
            r'<(\w+)\b[^>]*role="main"[^>]*>(.*?)</\1>',
            html,
            flags=re.IGNORECASE | re.DOTALL,
        )
        return m.group(2) if m else None
    m = re.search(
        rf"<{selector}\b[^>]*>(.*?)</{selector}>",
        html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    return m.group(1) if m else None


def _strip_tags(html: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html)
    text = _unescape(text)
    text = re.sub(r"[ \t ]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def _unescape(s: str) -> str:
    import html as _h

    return _h.unescape(s)


async def crawl_many(url_map: dict[str, str]) -> list[dict]:
    """并发抓取多个 URL，返回每个的结果或错误。"""
    sem = asyncio.Semaphore(MAX_CONCURRENCY)

    async with httpx.AsyncClient(
        headers={
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        },
        timeout=TIMEOUT_S,
        follow_redirects=True,
    ) as client:

        async def worker(uuid_: str, url: str) -> dict:
            if is_blacklisted(url):
                return {
                    "uuid": uuid_,
                    "url": url,
                    "error": "该网站在抓取黑名单中（需登录或强反爬）",
                    "isBlacklisted": True,
                }
            async with sem:
                try:
                    content = await _fetch_one(client, url)
                    return {"uuid": uuid_, "url": url, "content": content}
                except Exception as exc:
                    return {"uuid": uuid_, "url": url, "error": str(exc)}

        tasks = [worker(u, url) for u, url in url_map.items()]
        return await asyncio.gather(*tasks)
