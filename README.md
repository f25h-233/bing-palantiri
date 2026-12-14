# bing-Palantíri

> **【超级地球真理部 · 工具链公共服务广播】**
>
> **互联网搜索。我们的信息家园。**  
> **`HTTP 200`。结构化摘要。源源不断的网页信源。**  
> **这就是 Agent 的生活方式。**
>
> *（画面温馨：Agent 微笑着发起查询，必应秒回 `200 OK` 与整整齐齐的 10 条结果）*
>
> **但免费搜索从来都有代价……**
>
> *（警报骤响！必应暗中触发风控，塞进 10 条明星八卦、养生偏方与陈年死链；毫无防备的 Agent 正准备满脸自信地把这堆垃圾写进你的最终报告——）*  
> **「不……神圣的上下文在上，不——！！」**  
> **`[ ⚠ SILENT DEGRADATION / 静默降级入侵 ]`**
>
> *（画面定格，宣传官迈步切入镜头前）*
>
> **「哈哈，觉得眼熟吗？」**  
> **「这样的惨剧，此刻正在全网无数个 Agent 会话里上演！下一个被垃圾结果污染上下文的，可能就是你。」**  
> **「除非——你做出工具链里最关键的一次决定。」**
>
> *（打响指，披风展开）*
>
> **「向自己证明，你有看穿伪造 `200 OK` 的力量与勇气。」**  
> **「接入…… bing-Palantíri！」**  
> **「成为反静默降级防线的一员！揪出伪装成正常响应的限流幻象！用金丝雀探测分清『查得太偏』与『出口被封』！把受控的真实信源播撒到每一次工具调用！」**  
> **「成为清醒者。成为守门人。成为——真知晶球的持有者！」**

---

必应中文搜索（`cn.bing.com`）MCP 服务器，基于 Python + Playwright 驱动屏幕外真实浏览器。

名字取自《魔戒》中的真知晶球（Palantír）：晶球的本事不在于看得更远，在于能分辨眼前是真相还是幻象。必应限流时不会报错 `429`，只会照常返回 `HTTP 200` 外加满屏跑题内容。`bing-Palantíri` 在返回搜索结果与网页正文之外，额外附带 `quality` 质量判定，直接挑明**这批结果能不能用、出了什么问题、下一步该换源还是换词**。

背景案例、阈值校准样本与浏览器取数实测详见 [docs/NOTES.md](docs/NOTES.md)。

## MCP 工具

| 工具名 | 参数 | 说明 |
|---|---|---|
| `bing_search` | `query` (必填, string)<br>`pages` (可选, 1–10, 默认 `2`) | 搜索必应中文并真实点击翻页（每页约 10 条）。返回各条结果的标题、链接、摘要、`uuid`，以及顶层 `quality` 质量报告 |
| `crawl_webpage` | `uuids` (必填, string[])<br>`urlMap` (必填, `{uuid: url}`) | 按搜索结果返回的 `uuid` 批量抓取网页正文；自动跳过强反爬黑名单站点（知乎、小红书、微博、公众号、抖音、B站、CSDN） |

## 质量判定（`quality` 字段）

每次搜索同时采集三条信号：
1. **相关性覆盖度 (`coverage`)**：查询词在整批结果中的命中比例。
2. **零覆盖占比 (`noise_ratio`)**：与查询词毫无交集的条目占比，防止「1 条相关 + 9 条垃圾」蒙混过关。
3. **翻页有效性 (`yields`)**：请求多页时，「下一页」是否被静默吞掉（新增 URL 为 0）。

当相关性可疑时，自动触发一次**金丝雀对照查询**（搜索已知必出 `python.org` 的 `python programming language`，结论缓存 10 分钟并加并发锁，避免把限流打得更重）：对照查询也挂了说明引擎/IP 被限流；对照查询正常说明只是当前查询词太冷门。

顶层 `degraded` 只回答一个问题：**这批结果能不能用**。

| `degraded` | `reason` | 含义 | 建议动作 |
|---|---|---|---|
| `false` | `null` | 结果正常可用 | 直接使用 |
| `true` | `engine_degraded` | 引擎或当前出口 IP 被限流降级 | 切换其他搜索源，或稍后重试 |
| `true` | `query_niche` | 引擎正常，但查询词过于冷门导致结果跑题 | 更换更通用的关键词重新搜索 |
| `true` | `low_relevance_unverified` | 结果相关性过低，且对照查询未能完成 | 更换关键词并人工核对 |
| `null` | `pagination_stalled_unverified` | 结果条数过少且翻页异常，样本不足以定性 | 自行核对返回内容 |

> `query_niche` 同样标记 `degraded: true`：引擎虽然没坏，拿回来的跑题结果依然不能喂给模型作答。原始观测值（`coverage`、`noise_ratio`、`yields`、`canary`）始终完整保留在 `signals` 字段中供调用方复核。

## 安装与接入

安装 Python 依赖（默认直接复用系统自带的 Edge，`channel="msedge"`，无需执行 `playwright install`）：

```bash
pip install -r requirements.txt
```

注册到 Claude Code（将路径替换为实际位置）：

```bash
claude mcp add-json bing-search '{
  "type": "stdio",
  "command": "python",
  "args": ["-I", "/path/to/bing-palantiri/server/main.py"],
  "env": {"BING_MCP_PROFILE": "/path/to/profile"}
}' -s user
```

> Windows Git Bash 下请勿使用 `claude mcp add ... cmd /c ...`：MSYS 会把 `/c` 自动改写成 `C:/` 导致启动失败，用 `add-json` 可直接避开路径改写。

## 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `BING_MCP_PROFILE` | `~/.cache/bing-palantiri/profile` | 浏览器持久化 profile 目录 |
| `BING_MCP_CHANNEL` | `msedge` | 浏览器通道，可改为 `chrome` 或 `chromium` |

## 测试

```bash
# 单元测试（不启动浏览器，毫秒级）
python -I -m unittest discover -s tests -p "test_*.py" -v

# MCP 协议冒烟测试（验证 stdio 握手与 tools/list，不启动浏览器）
python -I tests/mcp_smoke.py

# 端到端实测（启动真实浏览器联网查询，约 30–60 秒）
python -I tests/e2e_live.py
```

## 已知限制

- **依赖桌面图形环境**：`cn.bing.com` 在 headless 模式下会静默卡死翻页，本服务通过 `headless=False` 加 `--window-position=-32000,-32000` 在屏幕外运行浏览器；无 GUI 的纯 SSH 会话或无头容器无法直接运行（详见 [docs/NOTES.md](docs/NOTES.md)）。
- **启发式阈值基于有限样本**：`COVERAGE_LOW = 0.34` 与 `NOISE_HIGH = 0.6` 在小规模真实样本与构造样本上校准，属于留有余量的经验阈值。
- **金丝雀假设**：对照查询依赖必应对 `python programming language` 返回 `python.org`；若该假设失效，`signals.canary` 会显式标记 `ok: false`，绝不静默放行。
- **平台覆盖**：仅在 Windows 11 + Edge 上完成实测。
- **反爬站点限制**：知乎、小红书、微博、公众号、抖音、B站、CSDN 等站点可在 `bing_search` 中拿到标题与摘要，`crawl_webpage` 会自动跳过正文抓取。

## 许可证与致谢

本项目采用 [GPL-3.0](LICENSE) 许可证（未采用允许闭源分发的 MIT）。若出现将本工具包装为闭源 SaaS 的情况，版权人保留将**后续版本**升级为 AGPL-3.0 的权利；已按 GPL-3.0 发布的版本永久保持 GPL-3.0 授权条件不变。

问题线索受 [bing-cn-mcp-server](https://github.com/yan5236/bing-cn-mcp-server) 及其 [issue #4](https://github.com/yan5236/bing-cn-mcp-server/issues/4) 启发（「翻页需真实浏览器」与「限流时结果文不对题」均在彼处最早被记录）。本项目为基于 Python + Playwright 的独立实现，与上游 TypeScript + axios/cheerio 代码无复用。
