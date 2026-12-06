#!/usr/bin/env python
"""
bing-Palantíri —— 拒绝「静默降级」结果的必应搜索 MCP

名字取自《魔戒》的真知晶球（Palantír）：晶球的价值不在于看得远，
而在于能分辨你看到的是真相还是幻象。

必应被限流时不会返回 429，而是 HTTP 200 + 一堆与查询无关的内容
（详见 quality.py 的说明与引用）。调用方会以为搜索成功了。
本工具在正常返回结果之外，额外给出一个 quality 字段，
把「这批结果可不可信」明确说出来——包括说不清的时候。

工具：
  bing_search   搜索，可指定页数（默认 2 页约 20 条，最多 10 页）
  crawl_webpage 抓取网页正文（自动跳过反爬黑名单站点）
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
import traceback
import uuid as uuidlib
from pathlib import Path

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool

sys.path.insert(0, str(Path(__file__).resolve().parent))

from browser import BingBrowser  # noqa: E402
from quality import (  # noqa: E402
    CANARY_QUERY,
    assess,
    canary_verdict,
    finalize,
    guidance,
)

__version__ = "0.1.0"

PROFILE_DIR = os.environ.get(
    "BING_MCP_PROFILE",
    str(Path.home() / ".cache" / "bing-palantiri" / "profile"),
)
CHANNEL = os.environ.get("BING_MCP_CHANNEL", "msedge")
MAX_PAGES_LIMIT = 10
DEFAULT_PAGES = 2

# 对照查询的复用窗口。被限流时若每次搜索都去探测，等于自己把限流打得更重，
# 所以一个结论在 10 分钟内直接复用。
CANARY_TTL_S = 600.0

engine = BingBrowser(PROFILE_DIR, channel=CHANNEL)
app = Server("bing-palantiri", version=__version__)

_canary_cache: dict = {"at": 0.0, "verdict": None}
# 并发调用时只允许一次对照查询在飞：引擎限流时重复探测只会把限流打得更重
_canary_lock = asyncio.Lock()


async def _canary() -> dict:
    """对照查询：确认「结果无关」是引擎坏了，还是这个查询本身冷门。

    这是唯一能区分「查得偏」和「被封了」的手段：
      - 对照查询也拿不到必然该有的结果 → 引擎/IP 被降级
      - 对照查询正常                  → 是这个查询冷门，结果不可信但引擎没坏
    """
    fresh = _fresh_canary()
    if fresh is not None:
        return fresh

    async with _canary_lock:
        # 等锁期间别人可能已经跑完并填了缓存，再查一次避免重复探测
        fresh = _fresh_canary()
        if fresh is not None:
            return fresh

        try:
            outcome = await engine.search(CANARY_QUERY, max_pages=1)
            verdict = canary_verdict(
                [{"url": r.url, "title": r.title} for r in outcome.results]
            )
        except Exception as exc:
            # 探测失败本身是未知，不是证据
            verdict = {"checked": False, "ok": None, "error": str(exc)}

        _canary_cache["at"] = time.time()
        _canary_cache["verdict"] = verdict
        out = dict(verdict)
        out["cached"] = False
        return out


def _fresh_canary() -> dict | None:
    """缓存仍有效就返回副本，否则 None。"""
    verdict = _canary_cache["verdict"]
    if verdict is None or time.time() - _canary_cache["at"] >= CANARY_TTL_S:
        return None
    out = dict(verdict)
    out["cached"] = True
    return out


@app.list_tools()
async def list_tools() -> list[Tool]:
    return [
        Tool(
            name="bing_search",
            description=(
                "使用必应中文搜索引擎搜索网络信息，支持翻页。"
                f"每页约 10 条，默认 {DEFAULT_PAGES} 页（约 20 条），"
                f"最多 {MAX_PAGES_LIMIT} 页（约 100 条）。"
                "返回每条结果的标题、链接、摘要和 uuid（用于 crawl_webpage），"
                "以及 quality 字段说明这批结果可不可信："
                "degraded=true 表示这批结果不可用，不要基于它作答"
                "（reason=engine_degraded 是引擎被限流，换搜索源；"
                "reason=query_niche 是查询太冷门，换关键词）；"
                "degraded=null 表示无法判断，需自行核对；"
                "degraded=false 表示结果可用。"
                "耗时：首次调用需启动浏览器约 4 秒（首次建 profile 可能到 17 秒），"
                "之后约 1.5 秒/页；触发质量核查时会额外多一次查询。"
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "搜索关键词或查询语句",
                    },
                    "pages": {
                        "type": "integer",
                        "description": (
                            f"要抓取的页数，1-{MAX_PAGES_LIMIT}，"
                            f"默认 {DEFAULT_PAGES}。每页约 10 条。"
                        ),
                        "minimum": 1,
                        "maximum": MAX_PAGES_LIMIT,
                        "default": DEFAULT_PAGES,
                    },
                },
                "required": ["query"],
            },
        ),
        Tool(
            name="crawl_webpage",
            description=(
                "根据搜索结果的 uuid 抓取网页正文，支持批量。"
                "自动跳过黑名单站点（知乎、小红书、微博、公众号、抖音、B站、CSDN）。"
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "uuids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "搜索结果中的 uuid 列表",
                    },
                    "urlMap": {
                        "type": "object",
                        "description": 'uuid 到 URL 的映射，例如 {"abc": "https://..."}',
                        "additionalProperties": {"type": "string"},
                    },
                },
                "required": ["uuids", "urlMap"],
            },
        ),
    ]


@app.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:
    if name == "bing_search":
        return await _do_search(arguments)
    if name == "crawl_webpage":
        return await _do_crawl(arguments)
    raise ValueError(f"未知工具: {name}")


async def _do_search(args: dict) -> list[TextContent]:
    query = (args.get("query") or "").strip()
    if not query:
        return [TextContent(type="text", text="错误: query 不能为空")]

    pages = args.get("pages", DEFAULT_PAGES)
    try:
        pages = int(pages)
    except (TypeError, ValueError):
        pages = DEFAULT_PAGES
    pages = max(1, min(MAX_PAGES_LIMIT, pages))

    try:
        outcome = await engine.search(query, max_pages=pages)
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        return [TextContent(type="text", text=f"搜索失败: {exc}")]

    report = assess(
        query,
        [{"title": r.title, "url": r.url, "snippet": r.snippet} for r in outcome.results],
        pages_requested=pages,
        page_yields=outcome.page_yields,
    )

    # 只在初步结论可疑时才多花一次查询
    canary = await _canary() if report.get("needs_canary") else None
    final = finalize(report, canary)

    quality = {
        "degraded": final["degraded"],
        "reason": final["reason"],
        "warnings": final["warnings"],
        "signals": final["signals"],
    }

    payload = {
        "query": outcome.query,
        "pages_fetched": outcome.pages_fetched,
        "total": len(outcome.results),
        "elapsed_ms": outcome.elapsed_ms,
        "quality": quality,
        "guidance": guidance(quality),
        "results": [
            {
                "uuid": str(uuidlib.uuid4()),
                "title": r.title,
                "url": r.url,
                "snippet": r.snippet,
                "displayUrl": r.display_url,
            }
            for r in outcome.results
        ],
    }
    if outcome.warnings:
        # 引擎层面的过程告警（重载、某页为空），与 quality.warnings 区分
        payload["warnings"] = outcome.warnings
    return [TextContent(type="text", text=_json(payload))]


async def _do_crawl(args: dict) -> list[TextContent]:
    uuids = args.get("uuids") or []
    url_map = args.get("urlMap") or {}
    missing = [u for u in uuids if u not in url_map]
    if missing:
        return [TextContent(type="text", text=f"错误: 以下 uuid 不在 urlMap 中: {missing}")]
    if not uuids:
        return [TextContent(type="text", text="错误: uuids 不能为空")]

    from crawler import crawl_many

    try:
        results = await crawl_many({u: url_map[u] for u in uuids})
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        return [TextContent(type="text", text=f"抓取失败: {exc}")]
    return [TextContent(type="text", text=_json(results))]


def _json(obj) -> str:
    import json

    return json.dumps(obj, ensure_ascii=False, indent=2)


async def main() -> None:
    print("bing-Palantiri 启动中...", file=sys.stderr)
    try:
        async with stdio_server() as (read_stream, write_stream):
            await app.run(
                read_stream,
                write_stream,
                app.create_initialization_options(),
            )
    finally:
        await engine.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
