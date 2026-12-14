# 技术说明与实测记录

本文档收纳 `bing-Palantíri` 的背景调研、阈值校准样本与浏览器取数实测结论。

---

## 1. 必应静默降级的既有记录

必应触发风控或限流时，往往照常返回 `HTTP 200` 与结构完整的页面，但结果条目与查询词毫无关联。调用方（尤其是自动化 Agent）若只检查状态码与验证码页，就会把无关内容当成正常搜索结果消费。

公开仓库中已有多处独立记录：

| 来源 | 记录状态 |
|---|---|
| [bing-cn-mcp-server#4](https://github.com/yan5236/bing-cn-mcp-server/issues/4)「bing升级反爬了，搜索结果文不对题」 | 2026-01 提出，长期 open |
| [SearXNG#4964](https://github.com/searxng/searxng/issues/4964)「bing: results are often unrelevant to the search query」 | 25 条评论，2026-12 仍在复现；维护者建议改用新加的 AOL 引擎绕过 |
| [SearXNG#6358](https://github.com/searxng/searxng/issues/6358)（qwant 引擎同类现象） | 指出「静默返回伪造结果，比拒绝访问更糟」 |
| [openserp](https://github.com/karust/openserp) 源码注释 | `Engines can return ... unrelated results. Browser mode does not eliminate these` |

主流搜索封装普遍只检测验证码页与非 200 状态码，缺少针对「状态码 200、DOM 结构正常、内容全部跑题」的质量判定层。

---

## 2. 相关性阈值实测校准

`server/quality.py` 基于聚合覆盖度（`coverage`）与单条零覆盖占比（`noise_ratio`）联合判定相关性：

- **聚合覆盖度**：查询词在整批结果语料中的命中比例（过滤纯数字与单字母弱信号词，中文长词按 bigram 比例 `0.6` 折算）。
- **零覆盖占比**：整批结果中与查询词毫无交集的条目占比，用于堵住「1 条命中 + 9 条无关热搜导致聚合覆盖度虚高」的盲区。

实测样本分布（2026-12 校准）：

| 样本 | 聚合覆盖度 (`coverage`) | 零覆盖占比 (`noise_ratio`) | 初步判定 |
|---|---|---|---|
| 真实健康查询，1 页 10 条 | `1.000` | `0.30` | `ok` |
| 真实健康查询，2 页 20 条 | `1.000` | `0.20` | `ok` |
| 归档健康基线，10 条 | `1.000` | `0.10` | `ok` |
| 构造降级样本，4 条无关热搜 | `0.000` | `1.00` | `low` |
| 真实冷门乱码查询（`xqzvbnmplkjhgf`，10 条无关内容） | `0.000` | `1.00` | `low` → 对照查询正常 → `query_niche` |

健康样本因同义词替换（例如搜「保研」，某条结果只出现「推免」），零覆盖占比通常在 `0.10–0.30` 浮动；降级样本稳定在 `1.00`。当前阈值取 `NOISE_HIGH = 0.6`、`COVERAGE_LOW = 0.34`，落在两者空档中间，两侧留有余量。结果总数少于 `MIN_RESULTS_FOR_JUDGMENT = 3` 时跳过相关性判定。

---

## 3. 为什么必须用真实浏览器（且开启 headful）

2026-12 在 Windows 11 + Edge（`cn.bing.com`）上的取数对比实测：

| 取数方式 | 单次条数 | 支持多页翻页 |
|---|---|---|
| HTTP 直连抓 HTML | 10 | ✗ |
| HTTP 直连抓 RSS | 10 | ✗ |
| Playwright 真实浏览器（`headless=True`） | 10 | ✗ |
| Playwright 真实浏览器（`headless=False`） | 10 / 页 | ✓ |

两条实测结论决定了当前架构：

1. **翻页必须走真实点击**：必应翻页链接携带 `rdrig` / `FPIG` 一次性签名参数，手动拼接 `?first=11` 会被静默退回第 1 页重复内容。
2. **headless 模式会被静默卡死翻页**：同一份代码、同一个持久化 profile，仅将 `headless` 设为 `True`，点击「下一页」后新增有效 URL 数即变为 0。因此本项目使用 `headless=False` 配合启动参数 `--window-position=-32000,-32000`，将窗口移出可视屏幕之外，在不打扰桌面的前提下保持正常浏览器指纹。
