# Codex 对话对接说明 · code_phaseB

适用于在同一台 Mac 上读取或续接战锤项目的 Codex 聊天 `code_phaseB`。这条聊天承担 Tech Lead／Builder 工作，项目背景、工程基线和 BrainAgent 评估可从下列文件接手。其他模块及总对话各自保有自己的线程绑定。[项目索引](../INDEX.md) · [工程基线](../00-project-status.md) · [BrainAgent 技术评估](../handoffs/brain-agent-eval.md) · [总对话对接说明](Codex-当前对话对接说明.md)

## 1. 固定绑定

```json
{
  "threadId": "01a2229c-79db-7362-b1e8-bcb8aaec54e6",
  "cwd": "/Users/zhaoyifei/Documents/ChatGPT/战锤",
  "argv": ["codex", "app-server", "--listen", "stdio://"]
}
```

由当前 macOS 用户启动子进程，使用与桌面端相同的 Codex 本地会话存储。若宿主程序的 `PATH` 无法解析 `codex`，用同一用户运行 `command -v codex`，把返回的绝对路径填入 `argv[0]`。聊天标题供人识别，程序以 `threadId` 定位，以回读的 `cwd` 确认目录。

`stdio` 以 UTF-8 JSONL 收发消息，每行一条 JSON-RPC，不带 `jsonrpc` 字段。客户端持续读取 stdout，按 `id` 匹配响应，同时处理通知和服务端请求。将诊断输出写入 stderr。[App Server 传输与初始化](https://learn.chatgpt.com/docs/app-server)

## 2. 握手与历史读取

第一行发送后等到 `id: 1` 的成功响应，再发 `initialized` 和后续请求。以下读操作可用于核对绑定和查看历史。

```jsonl
{"id":1,"method":"initialize","params":{"clientInfo":{"name":"arena-phaseb-bridge","version":"0.1.0"}}}
{"method":"initialized"}
{"id":2,"method":"thread/read","params":{"threadId":"01a2229c-79db-7362-b1e8-bcb8aaec54e6","includeTurns":false}}
{"id":3,"method":"thread/turns/list","params":{"threadId":"01a2229c-79db-7362-b1e8-bcb8aaec54e6","limit":10,"sortDirection":"desc","itemsView":"full"}}
```

- 从 `result.thread` 核对 `id`、`cwd` 和可用时的 `name`。分页取 `result.data`，向前翻历史时把 `nextCursor` 原样传为下一请求的 `params.cursor`。
- 展示对话时可选取 `userMessage` 和 `agentMessage`。只查轮次状态时，用 `itemsView: "notLoaded"` 缩小响应。需要逐条分页且本地存储支持时，可用 `thread/items/list`，并传可选的 `turnId`。 [历史分页协议](https://learn.chatgpt.com/docs/app-server#list-thread-turns)

## 3. 续接同一聊天

收到发送授权、确认桌面端当前轮次已结束后，再执行下方两条请求。先等待 `thread/resume` 成功，核对返回的线程 ID 和工作目录，再发 `turn/start`。示例沿用线程现有配置。模型、工作目录和权限以恢复响应为准。

```jsonl
{"id":4,"method":"thread/resume","params":{"threadId":"01a2229c-79db-7362-b1e8-bcb8aaec54e6","excludeTurns":true}}
{"id":5,"method":"turn/start","params":{"threadId":"01a2229c-79db-7362-b1e8-bcb8aaec54e6","input":[{"type":"text","text":"请概括 BrainAgent B1 目前待拍板的问题，只回复文字。"}]}}
```

- 记录 `result.turn.id`。用 `threadId` 和 `turnId` 关联轮次通知，用 `itemId` 关联文本增量。实时显示可拼接 `item/agentMessage/delta` 的 `params.delta`。优先用 `item/completed` 的完整 `agentMessage.text` 收尾，有消息阶段时取 `final_answer`。
- 以匹配 `params.threadId` 和 `params.turn.id` 的 `turn/completed` 确认结束，按 `turn.status` 处理 `completed`、`failed` 或 `interrupted`。对需要用户输入或批准的服务端请求，由接入端转交用户。
- 桌面端与外部程序串行发起新轮次。连接在发出 `turn/start` 后中断时，先读最近轮次确认请求是否已送达，再决定是否补发。JSON-RPC `id` 只用来匹配请求和响应，去重由接入端负责。独立 App Server 读到 `notLoaded` 时，仍需在桌面端核对当前轮次。 [线程生命周期与轮次事件](https://learn.chatgpt.com/docs/app-server#thread-lifecycle)

## 4. 本机只读验收

把下方代码保存为临时脚本，用 Python 3.11 或更新版本运行。脚本回读固定线程及最近一轮，输出线程名称、ID、工作目录和轮次状态。它不打印历史正文。

```python
import asyncio
import json
from pathlib import Path

THREAD_ID = "01a2229c-79db-7362-b1e8-bcb8aaec54e6"
CWD = Path("/Users/zhaoyifei/Documents/ChatGPT/战锤")


async def main():
    server = await asyncio.create_subprocess_exec(
        "codex", "app-server", "--listen", "stdio://",
        cwd=CWD,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        limit=4 * 1024 * 1024,
    )

    async def rpc(method, params=None, request_id=None):
        message = {"method": method}
        if params is not None:
            message["params"] = params
        if request_id is not None:
            message["id"] = request_id
        server.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
        await server.stdin.drain()
        if request_id is None:
            return None
        async with asyncio.timeout(15):
            while line := await server.stdout.readline():
                reply = json.loads(line)
                if "method" in reply or reply.get("id") != request_id:
                    continue
                if "error" in reply:
                    raise RuntimeError(reply["error"])
                return reply["result"]
        raise RuntimeError("App Server closed stdout")

    try:
        await rpc("initialize", {
            "clientInfo": {"name": "arena-phaseb-read-test", "version": "0.1.0"}
        }, 1)
        await rpc("initialized")
        metadata = await rpc("thread/read", {"threadId": THREAD_ID, "includeTurns": False}, 2)
        thread = metadata["thread"]
        if thread["id"] != THREAD_ID or Path(thread["cwd"]).resolve() != CWD.resolve():
            raise RuntimeError("Thread binding mismatch")
        page = await rpc("thread/turns/list", {
            "threadId": THREAD_ID, "limit": 1, "sortDirection": "desc", "itemsView": "notLoaded"
        }, 3)
        print(json.dumps({
            "threadId": thread["id"],
            "name": thread.get("name"),
            "cwd": thread["cwd"],
            "recentTurns": len(page["data"]),
            "latestTurnStatus": page["data"][0].get("status") if page["data"] else None,
        }, ensure_ascii=False))
    finally:
        server.stdin.close()
        try:
            await asyncio.wait_for(server.wait(), timeout=3)
        except TimeoutError:
            server.kill()
            await server.wait()


asyncio.run(main())
```

**验收记录**　2026-11-30，使用 Codex CLI `0.171.0-alpha.13.2` 实跑上方脚本。`stdio` 握手、线程元数据和最近一轮读取均成功，桌面端和 App Server 回读的线程名称、ID、项目目录一致。第 3 节按本机生成的协议 Schema 与官方文档核对，实际续聊发送留待授权后验收。

若从另一台设备接入，由这个 Mac 上的本机后端运行上述 `stdio` 进程，并将历史读取和续聊分别接入后端鉴权。线程 ID 只用于定位。
