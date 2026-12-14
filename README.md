# bing-Palantíri

> 真知晶球。它不负责看得更远，负责告诉你看到的是真相还是幻象。

必应中文搜索 MCP 服务器。在正常返回搜索结果之外，额外给出一句判断：**这批结果可不可信**。

---

## 为什么需要它

必应被限流时不会返回 429。它返回 HTTP 200，外加一堆与查询完全无关的内容。
调用方——尤其是 agent——会以为搜索成功了，然后基于垃圾作答。

这个问题在现有工具里被反复记录，但一直没人解决：

| 位置 | 状态 |
|---|---|
| [bing-cn-mcp-server#4](https://github.com/yan5236/bing-cn-mcp-server/issues/4)「bing升级反爬了，搜索结果文不对题」 | 2026-01 提出，至今 open，零回复 |
| [SearXNG#4964](https://github.com/searxng/searxng/issues/4964)「bing: results are often unrelevant to the search query」 | 25 条评论，2026-12 仍在复现 |
| [SearXNG#6358](https://github.com/searxng/searxng/issues/6358) qwant 引擎 | 「静默返回伪造结果，比拒绝访问更糟」 |
| [openserp](https://github.com/karust/openserp) 源码注释 | `Engines can return ... unrelated results. Browser mode does not eliminate these` |
| SearXNG 维护者对 #4964 的答复 | 「bing 在你的 IP 上不好使的话，试试我们新加的 AOL 引擎」——现成方案的思路是**绕过**，没有做检测 |

现有实现（open-webSearch、openserp、mcp-searxng 等）会检测验证码页，但没有一个检测
「返回 200、结构完整、内容全是垃圾」这种形态。本项目补的是这一层。

## 做了什么

**三个信号：**

| 信号 | 回答什么问题 |
|---|---|
| 相关性覆盖度 | 整批结果是否在回答这个查询 |
| 零覆盖占比 | 这批里有多少条与查询毫无交集（防「1 条相关 + 9 条垃圾」被整体放行） |
| 翻页有效性 | 请求了 N 页只折出 M 页，说明「下一页」被静默吞掉 |

**一次对照查询（金丝雀）：**

当相关性可疑时，额外搜一条已知必然有结果的查询（`python programming language` → 必须拿到 `python.org`）：

- 对照查询也失败 → **引擎/出口 IP 被限流**
- 对照查询正常 → **是这个查询本身太冷门**，引擎没坏

这是唯一能区分「我查得偏」和「我被封了」的手段。结论缓存 10 分钟，避免把限流打得更重。

## `quality` 字段

`degraded` 只有一个含义：**这批结果能不能用**。

| `degraded` | `reason` | 含义 | 该怎么补救 |
|---|---|---|---|
| `true` | `engine_degraded` | 引擎/出口被限流 | 换搜索源，或稍后重试 |
| `true` | `query_niche` | 查询太冷门，引擎正常 | 换更通用的关键词 |
| `true` | `low_relevance_unverified` | 相关性低，且对照查询没跑成 | 换关键词并自行核对 |
| `null` | `pagination_stalled_unverified` | 条数太少且翻页异常 | 自行核对 |
| `false` | `null` | 结果可用 | 直接用 |

注意 `query_niche` 也是 `degraded: true`：引擎没坏，但拿回的结果同样不能用。
把「引擎状态」和「结果可用性」混成一个字段，就会回到本项目要解决的那个问题。

原始信号完整保留在 `signals` 里（`coverage`、`noise_ratio`、`yields`、`canary`），
不替你下结论。

### 实测校准

| 样本 | 聚合覆盖度 | 零覆盖占比 | 判定 |
|---|---|---|---|
| 真实健康查询，1 页 10 条 | 1.000 | 0.30 | `ok` |
| 真实健康查询，2 页 20 条 | 1.000 | 0.20 | `ok` |
| 归档健康基线，10 条 | 1.000 | 0.10 | `ok` |
| 构造降级样本，4 条无关热搜 | 0.000 | 1.00 | `low` |
| 真实冷门查询（`xqzvbnmplkjhgf`，10 条无关内容） | 0.000 | 1.00 | `low` / `query_niche` |

健康样本的零覆盖占比在 **0.10–0.30** 之间浮动（同义词缺失是常态：一次 10 条里
有 1 条讲「推免」而不含「保研」），降级样本稳定在 **1.00**。阈值
`NOISE_HIGH = 0.6` 落在这个空档里，`COVERAGE_LOW = 0.34` 同理。

## 安装

```bash
pip install -r requirements.txt
```

不需要 `playwright install`：浏览器走 `channel="msedge"`，直接用系统已装的 Edge。
改用 Chrome 时设置 `BING_MCP_CHANNEL=chrome`。

注册到 Claude Code（把路径换成你自己的）：

```bash
claude mcp add-json bing-search '{
  "type": "stdio",
  "command": "python",
  "args": ["-I", "/path/to/bing-palantiri/server/main.py"],
  "env": {"BING_MCP_PROFILE": "/path/to/profile"}
}' -s user
```

> Windows 的 Git Bash 下不要用 `claude mcp add ... cmd /c ...`：MSYS 会把 `/c` 改写成 `C:/`，
> 导致启动失败。用 `add-json` 可以避开 shell 改写。

## 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `BING_MCP_PROFILE` | `~/.cache/bing-palantiri/profile` | 浏览器 profile 目录 |
| `BING_MCP_CHANNEL` | `msedge` | 浏览器通道，可选 `chrome` / `chromium` |

## 为什么必须用真实浏览器

实测（2026-12，Windows 11 + Edge，`cn.bing.com`）：

| 取数方式 | 条数 | 能翻页 |
|---|---|---|
| HTTP 直连 HTML | 10 | ✗ |
| HTTP 直连 RSS | 10 | ✗ |
| 真实浏览器 headful | 10/页 | ✓ |
| 真实浏览器 headless | 10 | ✗ |

两个关键点：

1. **翻页必须靠点击。** 翻页链接里的 `rdrig` / `FPIG` 是一次性签名参数，
   手工构造 `?first=11` 会被静默降级回第 1 页。
2. **headless 会被识别。** 同一份代码、同一个 profile，只把 `headless` 从 `False` 改成 `True`，
   点「下一页」后新增条目就变成 0。所以本项目用 headful + 窗口移到屏幕外
   （`--window-position=-32000,-32000`）：用户看不见，但必应认为是正常浏览器。

## 测试

```bash
# 单元测试（不启动浏览器，毫秒级）
python -I -m unittest discover -s tests -p "test_*.py" -v

# MCP 协议冒烟（验证握手与 tools/list，不启动浏览器）
python -I tests/mcp_smoke.py

# 端到端（会启动浏览器，约 30-60 秒，需要联网）
python -I tests/e2e_live.py
```

## 已知限制

- **必须 headful。** 窗口被移到屏幕外，但无图形界面的环境（纯 SSH、容器）跑不起来。
- **阈值是在有限样本上校准的**（健康 10 条 / 构造降级 4 条 / 冷门 10 条）。
  样本扩大前，这只是个有依据的启发式，不是经过统计验证的分类器。
- **金丝雀依赖必应对 `python programming language` 返回 `python.org`。**
  该假设失效时会在 `signals.canary` 里显式暴露为 `ok: false`，而不是静默吞掉。
- **只在 Windows 11 + Edge 上实测过。** 其他平台未验证。
- 强反爬站点（知乎、小红书、微博、公众号、抖音、B站、CSDN）能搜到，但抓不到正文。

## 许可证

[GPL-3.0](LICENSE)。

选择 GPL-3.0 而不是 MIT：MIT 允许把本工具拿走闭源分发，
而本项目不希望被那样使用。

**关于后续升级：** 若出现「包成 SaaS 白嫖」的情况，版权人保留将**后续版本**
升级为 AGPL-3.0 的权利。已经按 GPL-3.0 发布的版本不受影响，
它们永远保持 GPL-3.0 的授权条件。

## 致谢

灵感来自 [bing-cn-mcp-server](https://github.com/yan5236/bing-cn-mcp-server)（MIT）
及其 issue #4——「翻页需要真实浏览器」和「结果会文不对题」都是在那里先被记录的。

本项目为独立实现，无代码复用：上游是 TypeScript + axios + cheerio 走 HTTP 直连，
本项目是 Python + Playwright 走真实浏览器，两者解析层也没有共用代码。
