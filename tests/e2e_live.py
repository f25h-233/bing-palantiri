"""
真实必应端到端验证（会启动浏览器，约 30-60 秒）。

这不是单元测试，跑它需要联网和 Edge。它的目的只有一个：
确认 quality 模块在【真实结果】上给出的判定是否合理，
而不是只在构造数据上自证。

重点看三件事：
  1. 健康查询必须判 degraded=False，覆盖度接近 1.0（不是靠阈值侥幸过关）
  2. 金丝雀必须能真的拿到 python.org —— 它是判「引擎坏没坏」的唯一手段
  3. 冷门查询要走通 query_niche 分支（相关性低但不是引擎故障）

用法：python -I tests/e2e_live.py
"""

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

# 用独立 profile，不污染日常使用的那个
import os  # noqa: E402

os.environ["BING_MCP_PROFILE"] = str(ROOT / ".test-profile")

import main  # noqa: E402
from quality import assess, finalize  # noqa: E402

HEALTHY_QUERY = "常州大学 保研 政策 2026"
# 两个不可能出现在正文里的词：相关性必然为 0，用来逼出金丝雀路径
NICHE_QUERY = "xqzvbnmplkjhgf"

ok_count = 0
fail_count = 0


def check(label: str, cond: bool, detail: str = "") -> None:
    global ok_count, fail_count
    if cond:
        ok_count += 1
        print(f"  [PASS] {label}")
    else:
        fail_count += 1
        print(f"  [FAIL] {label}  {detail}")


async def run_one(query: str, pages: int) -> tuple[dict, dict]:
    """走一遍与 MCP 工具完全相同的判定路径。"""
    outcome = await main.engine.search(query, max_pages=pages)
    report = assess(
        query,
        [{"title": r.title, "url": r.url, "snippet": r.snippet} for r in outcome.results],
        pages_requested=pages,
        page_yields=outcome.page_yields,
    )
    canary = await main._canary() if report.get("needs_canary") else None
    final = finalize(report, canary)
    return final, {
        "total": len(outcome.results),
        "pages_fetched": outcome.pages_fetched,
        "page_yields": outcome.page_yields,
        "first_urls": [r.url for r in outcome.results[:3]],
    }


async def main_async() -> int:
    print("=" * 70)
    print("真实必应端到端验证")
    print("=" * 70)

    try:
        # ---------- 1. 健康查询 ----------
        print(f"\n[1] 健康查询: {HEALTHY_QUERY!r}（2 页）")
        final, meta = await run_one(HEALTHY_QUERY, 2)
        print(json.dumps({"quality": final, **meta}, ensure_ascii=False, indent=2)[:1500])

        rel = final["signals"]["relevance"]
        check("拿到结果", meta["total"] >= 5, f"total={meta['total']}")
        check("判定为可信", final["degraded"] is False, f"degraded={final['degraded']}")
        check(
            "未误报为降级",
            final["reason"] != "engine_degraded",
            f"reason={final['reason']}",
        )
        # 不断言满分：必应会做同义改写，查询词缺席是常态。
        # 实测同一查询两次分别得到 1.000 与 0.667（一次 16 条里没有一条含「政策」，
        # 结果是讲「推免」「保研」的）。断言只锁产品真正的契约——
        # 覆盖度必须显著高于 COVERAGE_LOW（0.34），留出安全余量。
        check(
            "覆盖度显著高于阈值（不是擦线过关）",
            isinstance(rel.get("coverage"), float) and rel["coverage"] >= 0.5,
            f"coverage={rel.get('coverage')} missing={rel.get('missing')} "
            f"—— 低于 0.34 才是产品问题",
        )
        check(
            "记录了每页产出",
            len(meta["page_yields"]) >= 1,
            f"page_yields={meta['page_yields']}",
        )
        check(
            "翻页未停滞",
            final["signals"]["pagination"]["stalled"] is False,
            f"pagination={final['signals']['pagination']}",
        )

        # ---------- 2. 金丝雀 ----------
        print("\n[2] 金丝雀对照查询（判「引擎坏没坏」的唯一手段）")
        canary = await main._canary()
        print(json.dumps(canary, ensure_ascii=False, indent=2))
        check("金丝雀真的执行了", canary.get("checked") is True, str(canary))
        check(
            "金丝雀能拿到 python.org",
            canary.get("ok") is True,
            f"got={canary.get('got')} —— 拿不到说明出口链路有问题，"
            "此时任何 low 判定都不能归咎于引擎",
        )

        # ---------- 3. 冷门查询 ----------
        print(f"\n[3] 冷门查询: {NICHE_QUERY!r}（应走 query_niche 或无法判定）")
        final3, meta3 = await run_one(NICHE_QUERY, 1)
        print(json.dumps({"quality": final3, **meta3}, ensure_ascii=False, indent=2)[:1200])

        rel3 = final3["signals"]["relevance"]
        check(
            "相关性低",
            rel3.get("verdict") in ("low", "skipped"),
            f"verdict={rel3.get('verdict')} coverage={rel3.get('coverage')}",
        )
        check(
            "未被误判成引擎故障",
            final3["reason"] != "engine_degraded",
            f"reason={final3['reason']} —— 冷门查询不该报引擎坏",
        )
        # 2026-12-06 真实端到端发现的契约：冷门查询拿回的是 YouTube/腾讯视频
        # 这类无关内容，引擎正常 ≠ 结果可用。必须报 degraded=True 拦住它。
        check(
            "冷门查询的结果被标记为不可用",
            final3["degraded"] is True,
            f"degraded={final3['degraded']} —— 引擎正常但结果是垃圾，必须拦住",
        )
        check(
            "把不可用的原因归到查询而非引擎",
            final3["reason"] in ("query_niche", "pagination_stalled_unverified"),
            f"reason={final3['reason']}",
        )

    finally:
        await main.engine.close()

    print("\n" + "=" * 70)
    print(f"结果: {ok_count} 通过 / {fail_count} 失败")
    print("=" * 70)
    return 0 if fail_count == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main_async()))
