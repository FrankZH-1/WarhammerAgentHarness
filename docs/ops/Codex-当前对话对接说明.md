# Codex 当前对话对接说明

这份说明供另一个程序接入当前「战锤」项目的 Codex 对话。程序可读取已保存的消息和事件，也可向同一个线程提交下一条消息。对接使用运行在这台 Mac 上的 Codex App Server。

**模块分线交接**。本页保留总对话的历史追溯与本机协议。新对话先读[项目索引](../INDEX.md)、手册和对应规格。若客户端要接入新模块，应单独绑定该模块的线程 ID 和工作目录，并回读确认。当前授权限文档交接，新增自动续聊、向旧线程写入及调度要按用户指令执行。验收区分已有只读握手和实际写入。接手第一步是确认要查哪条历史或接哪一个模块线程。

## 1. 固定绑定

```json
{
  "threadId": "01a21b15-084f-7241-9c4e-54fa540dc7d9",
  "cwd": "/Users/zhaoyifei/Documents/ChatGPT/战锤",
  "argv": ["codex", "app-server", "--listen", "stdio://"]
}
```

- 由本机程序用当前 macOS 用户身份启动子进程。用 `cwd` 设置工作目录，把 `stdin` 和 `stdout` 接成管道。若进程的 `PATH` 找不到 `codex`，用本机终端 `command -v codex` 的结果作为 `argv[0]`。
- `threadId` 是当前对话的持久标识，由调用端固定保存。读取、续聊和重连都用这个值。示例保留现有配置，接入端可通过 `thread/resume` 的响应确认实际生效的模型、工作目录和权限。
- 通过 `stdio` 交换 UTF-8 JSONL，每行一条 JSON-RPC 消息。这版协议省略 `jsonrpc` 字段。将调试日志写到 `stderr`，持续读取 `stdout`，按 `id` 匹配响应，并分发服务端通知和请求。
- 接口返回已保存的历史和可见事件。续聊时由 Codex 恢复运行上下文，包括项目指令和可恢复的线程状态。精确的模型输入及内部推理由运行时管理。[Codex App Server](https://learn.chatgpt.com/docs/app-server)

## 2. 握手与读取历史

以下每行可单独发送。把所有 `<THREAD_ID>` 替换为第 1 节的值。收到 `id: 1` 的成功响应后，发送 `initialized`，然后发读请求。

```jsonl
{"id":1,"method":"initialize","params":{"clientInfo":{"name":"arena-bridge","version":"0.1.0"}}}
{"method":"initialized"}
{"id":2,"method":"thread/read","params":{"threadId":"<THREAD_ID>","includeTurns":false}}
{"id":3,"method":"thread/turns/list","params":{"threadId":"<THREAD_ID>","sortDirection":"desc","limit":10,"itemsView":"full"}}
```

`thread/read` 返回 `result.thread`。校验 `result.thread.id` 与绑定值相同。`thread/turns/list` 返回 `result.data` 和 `nextCursor`。要查更早的记录，把 `nextCursor` 作为下次请求的 `params.cursor`。`itemsView` 可取 `notLoaded`、`summary` 或 `full`。展示对话时，通常只需取 `userMessage` 和 `agentMessage`，工具事件按需展示。

如要对条目分页，可用以下请求。可选 `turnId` 用于限定某一轮。若该线程存储不支持条目分页，用 `thread/turns/list` 的 `itemsView: "full"` 读取。[历史分页协议](https://learn.chatgpt.com/docs/app-server#list-thread-turns)

```jsonl
{"id":4,"method":"thread/items/list","params":{"threadId":"<THREAD_ID>","sortDirection":"asc","limit":50}}
```

## 3. 在同一线程续聊

先确认桌面端这一轮已完成，再由外部程序发送。先等待 `thread/resume` 成功并核对返回的线程 ID，随后发送 `turn/start`。`excludeTurns: true` 从恢复响应中省略历史，历史仍走分页接口。

```jsonl
{"id":5,"method":"thread/resume","params":{"threadId":"<THREAD_ID>","excludeTurns":true}}
{"id":6,"method":"turn/start","params":{"threadId":"<THREAD_ID>","input":[{"type":"text","text":"请概括本项目目前的开发进度。只回复文字，不修改项目文件。"}]}}
```

- `turn/start` 成功后记录 `result.turn.id`。按 `threadId`、`turnId` 和 `itemId` 关联事件。实时显示可拼接 `item/agentMessage/delta` 的 `params.delta`。最终文本优先使用 `item/completed` 中相应 `agentMessage` 的完整 `text`，有 `phase` 时以 `final_answer` 为最终回复。
- 以匹配同一个 `threadId` 和 `turn.id` 的 `turn/completed` 确认结束。`turn.status` 可能是 `completed`、`failed` 或 `interrupted`。失败时返回错误信息，并把历史刷新留给调用端处理。
- 同一线程同一时间由一个客户端发起新轮次。外部程序自己的请求串行执行。连接在发出 `turn/start` 后断开时，先查历史和最近轮次状态，再决定是否补发。JSON-RPC `id` 用于响应匹配，调用端自行管理重试去重。
- 服务端也可发来带 `method` 和 `id` 的请求。若任务需要交互或审批，由接入端转交用户，或明确提示当前客户端无法完成该交互。

重新启动程序时重复握手，继续沿用第 1 节的 `threadId`。桌面端与外部程序各自启动的 App Server 会话可能需要刷新历史后才能看到对方新增的记录。协议与字段见 [线程恢复与轮次事件](https://learn.chatgpt.com/docs/app-server#thread-lifecycle)。

## 4. 只读验收

将下面代码存为临时脚本，使用 Python 3.11 或更新版本运行 `python3 脚本路径 <THREAD_ID>`。它只验证本机能定位这条对话并取回最近一轮，不打印正文。

```python
import asyncio
import json
import sys


async def main(thread_id):
    server = await asyncio.create_subprocess_exec(
        "codex", "app-server", "--listen", "stdio://",
        cwd="/Users/zhaoyifei/Documents/ChatGPT/战锤",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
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
        async with asyncio.timeout(10):
            while True:
                line = await server.stdout.readline()
                if not line:
                    raise RuntimeError("App Server closed stdout")
                reply = json.loads(line)
                if "method" in reply or reply.get("id") != request_id:
                    continue
                if "error" in reply:
                    raise RuntimeError(reply["error"])
                return reply["result"]

    try:
        await rpc("initialize", {"clientInfo": {"name": "arena-read-test", "version": "0.1.0"}}, 1)
        await rpc("initialized")
        metadata = await rpc("thread/read", {"threadId": thread_id, "includeTurns": False}, 2)
        if metadata["thread"]["id"] != thread_id:
            raise RuntimeError("Thread ID mismatch")
        page = await rpc("thread/turns/list", {"threadId": thread_id, "limit": 1, "itemsView": "notLoaded"}, 3)
        print(f"Thread verified, {len(page['data'])} recent turn(s)")
    finally:
        if server.returncode is None:
            server.terminate()
        await server.wait()


asyncio.run(main(sys.argv[1]))
```

**本机验证情况**　2026-11-27，Codex CLI `0.171.0-alpha.13.2`。`stdio` 握手、当前线程元数据和最近轮次读取均成功。默认 `codex app-server proxy` 的控制 socket 未连通。第 3 节依据本机协议 Schema 和官方文档编写，实际写入由接入方在收到授权后验收。

如果调用方在另一台设备，由这台 Mac 上的本机后端持有 `stdio` 子进程、绑定一个 `threadId`，并向已授权的调用方提供读历史和续聊两个入口。`threadId` 用于路由，访问权限由后端鉴权决定。普通网页读取该后端提供的数据即可。
