"""
MCP 协议层冒烟测试。

e2e_live.py 直接调用 main.engine，绕过了 MCP 协议。
一个内部函数全绿、但 initialize 握手就崩的服务器，装上去照样不能用。
本脚本按真实客户端的方式，通过 stdio 发 JSON-RPC，验证：

  1. 进程能启动，不因 import / 参数错误立刻退出
  2. initialize 有响应
  3. tools/list 返回两个工具，且 schema 合法
  4. 工具描述里含 quality 字段说明（agent 靠它理解返回值）

不实际调用 bing_search —— 那要启动浏览器，已在 e2e_live.py 覆盖。

用法：python -I tests/mcp_smoke.py
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

ok = fail = 0


def check(label: str, cond: bool, detail: str = "") -> None:
    global ok, fail
    if cond:
        ok += 1
        print(f"  [PASS] {label}")
    else:
        fail += 1
        print(f"  [FAIL] {label}  {detail}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--full",
        action="store_true",
        help="额外真实调用 bing_search（会启动浏览器，约 30-60 秒）",
    )
    args = ap.parse_args(argv)

    env = dict(os.environ)
    # 独立 profile，且不真的启动浏览器（只列工具，不搜索）
    env["BING_MCP_PROFILE"] = str(ROOT / ".test-profile-mcp")

    proc = subprocess.Popen(
        [sys.executable, "-I", str(ROOT / "server" / "main.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )

    print("=" * 70)
    print("MCP 协议层冒烟测试")
    print("=" * 70)

    def send(obj: dict) -> None:
        proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
        proc.stdin.flush()

    def read_reply(want_id: int, timeout_s: float = 20.0) -> dict | None:
        """读到指定 id 的响应为止，跳过通知类消息。"""
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            line = proc.stdout.readline()
            if not line:
                return None
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == want_id:
                return msg
        return None

    try:
        send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "smoke", "version": "1.0"},
                },
            }
        )
        init = read_reply(1)
        check("initialize 有响应", init is not None, "进程可能启动即崩")
        if init:
            info = (init.get("result") or {}).get("serverInfo") or {}
            print(f"         serverInfo = {info}")
            check("返回了 serverInfo", bool(info.get("name")), str(info))

        send({"jsonrpc": "2.0", "method": "notifications/initialized"})

        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tools_msg = read_reply(2)
        check("tools/list 有响应", tools_msg is not None)

        tools = []
        if tools_msg:
            tools = (tools_msg.get("result") or {}).get("tools") or []

        names = [t.get("name") for t in tools]
        print(f"         tools = {names}")
        check("返回 2 个工具", len(tools) == 2, f"实际 {len(tools)}")
        check("含 bing_search", "bing_search" in names, str(names))
        check("含 crawl_webpage", "crawl_webpage" in names, str(names))

        bs = next((t for t in tools if t.get("name") == "bing_search"), {})
        desc = bs.get("description") or ""
        check(
            "bing_search 描述提到 quality",
            "quality" in desc,
            "agent 靠描述理解返回值，缺了它不会去看这个字段",
        )
        schema = bs.get("inputSchema") or {}
        props = schema.get("properties") or {}
        check("schema 含 query", "query" in props, str(list(props)))
        check("schema 含 pages", "pages" in props, str(list(props)))
        check("query 为必填", "query" in (schema.get("required") or []))

        if args.full:
            # tools/list 只能证明服务器能报出工具名，证明不了它真的按 schema
            # 返回带 quality 的结果。这一段才是生产路径。
            print("\n[full] 真实调用 bing_search（会启动浏览器，约 30-60 秒）…")
            send(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "bing_search",
                        "arguments": {"query": "常州大学 保研 政策 2026", "pages": 1},
                    },
                }
            )
            r = read_reply(3, timeout_s=180)
            check("tools/call 有响应", r is not None, "浏览器可能未启动，或搜索超时")
            if r:
                check("无 protocol error", "error" not in r, str(r.get("error"))[:200])
                content = ((r.get("result") or {}).get("content") or [])
                check("返回了内容块", bool(content), str(r)[:200])

                payload = None
                if content:
                    raw = content[0].get("text") or ""
                    try:
                        payload = json.loads(raw)
                    except json.JSONDecodeError:
                        print(f"         原始返回 = {raw[:300]}")
                check("payload 是合法 JSON", isinstance(payload, dict))

                if isinstance(payload, dict):
                    q = payload.get("quality") or {}
                    dv = q.get("degraded")
                    check("含 quality 字段", bool(q), str(list(payload)))
                    check(
                        "degraded 是 bool 或 null",
                        isinstance(dv, bool) or dv is None,
                        repr(dv),
                    )
                    check(
                        "结果非空",
                        len(payload.get("results") or []) > 0,
                        f"total={payload.get('total')}",
                    )
                    check("含 guidance 键", "guidance" in payload, str(list(payload)))
                    print(f"         quality = {json.dumps(q, ensure_ascii=False)[:240]}")

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()

    print("\n" + "=" * 70)
    print(f"结果: {ok} 通过 / {fail} 失败")
    print("=" * 70)
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
