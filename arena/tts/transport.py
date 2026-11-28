import asyncio
import json
from time import monotonic
from types import TracebackType
from typing import Any, Self
from uuid import uuid4

HOST = "127.0.0.1"
TTS_PORT = 39999
EDITOR_PORT = 39998
NAMESPACE = "tabletop-arena/v1"
MAX_CALLBACK = 256 * 1024


class BridgeError(ValueError):
    pass


class Bridge:
    def __init__(self, *, tts_port: int = TTS_PORT, editor_port: int = EDITOR_PORT,
                 timeout: float = 8.0, measure: bool = False):
        self._tts_port = tts_port
        self._editor_port = editor_port
        self._timeout = timeout
        self.measurements: list[dict] | None = [] if measure else None
        self._wire_metrics: dict[str, dict] = {}
        self._server: asyncio.Server | None = None
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._callbacks: set[asyncio.StreamWriter] = set()
        self.player_actions: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=16)
        self.playback_controls: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=32)

    @property
    def callback_port(self) -> int:
        if self._server is None:
            raise BridgeError("TTS callback server is closed")
        return self._server.sockets[0].getsockname()[1]

    async def __aenter__(self) -> Self:
        self._server = await asyncio.start_server(self._on_callback, HOST, self._editor_port)
        return self

    async def __aexit__(self, exc_type: type[BaseException] | None,
                        exc: BaseException | None, traceback: TracebackType | None) -> None:
        assert self._server is not None
        self._server.close()
        for writer in tuple(self._callbacks):
            writer.close()
        await self._server.wait_closed()
        self._server = None

    async def request(self, operation: str, **fields: Any) -> dict[str, Any]:
        if self._server is None:
            raise BridgeError("TTS callback server is closed")
        request_id = uuid4().hex
        payload = {
            "messageID": 2,
            "customMessage": {
                "namespace": NAMESPACE, "id": request_id, "operation": operation,
                # TTS 14.2.2 drops Lua callbacks containing nested values.
                "body": json.dumps(fields, allow_nan=False, ensure_ascii=False),
            },
        }
        pending = asyncio.get_running_loop().create_future()
        self._pending[request_id] = pending
        wire = json.dumps(payload, allow_nan=False, ensure_ascii=False).encode("utf-8")
        started = monotonic()
        if self.measurements is not None:
            self._wire_metrics[request_id] = {"operation": operation, "request_bytes": len(wire),
                                              "callback_bytes": None}
        try:
            async with asyncio.timeout(self._timeout):
                _, writer = await asyncio.open_connection(HOST, self._tts_port)
                try:
                    writer.write(wire)
                    await writer.drain()
                    if writer.can_write_eof():
                        writer.write_eof()
                    return await pending
                finally:
                    writer.close()
                    try:
                        await writer.wait_closed()
                    except ConnectionError:
                        pass
        except TimeoutError as exc:
            raise BridgeError(
                f"TTS did not acknowledge {operation!r}. Open the Arena test table and check that "
                "Scripting is enabled and TCP 39998/39999 are available."
            ) from exc
        finally:
            self._pending.pop(request_id, None)
            if (row := self._wire_metrics.pop(request_id, None)) is not None:
                row["rtt_ms"] = (monotonic() - started) * 1000
                self.measurements.append(row)
            if not pending.done():
                pending.cancel()

    async def _on_callback(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._callbacks.add(writer)
        try:
            async with asyncio.timeout(self._timeout):
                buffer = bytearray()
                while len(buffer) <= MAX_CALLBACK:
                    chunk = await reader.read(min(8192, MAX_CALLBACK + 1 - len(buffer)))
                    if not chunk:
                        return
                    buffer.extend(chunk)
                    if len(buffer) > MAX_CALLBACK:
                        # Correlation may be beyond the truncated JSON body.
                        for pending in tuple(self._pending.values()):
                            if not pending.done():
                                pending.set_exception(BridgeError(f"TTS callback exceeds {MAX_CALLBACK} bytes"))
                        return
                    try:
                        envelope = json.loads(buffer)
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue
                    self._deliver(envelope, len(buffer))
                    return
        except (ConnectionError, TimeoutError):
            return
        finally:
            self._callbacks.discard(writer)
            writer.close()

    def _deliver(self, envelope: Any, wire_bytes: int | None = None) -> None:
        if not isinstance(envelope, dict) or envelope.get("messageID") != 4:
            return
        message = envelope.get("customMessage")
        if not isinstance(message, dict) or message.get("namespace") != NAMESPACE:
            return
        if message.get("operation") == "player_action":
            try:
                action = json.loads(message["body"])
                if isinstance(action, dict):
                    self.player_actions.put_nowait(action)
            except (KeyError, TypeError, ValueError, asyncio.QueueFull):
                pass
            return
        if message.get("operation") == "playback_control":
            try:
                control = json.loads(message["body"])
                if isinstance(control, dict):
                    self.playback_controls.put_nowait(control)
            except (KeyError, TypeError, ValueError, asyncio.QueueFull):
                pass
            return
        request_id = message.get("id")
        if not isinstance(request_id, str):
            return
        if request_id in self._wire_metrics:
            self._wire_metrics[request_id]["callback_bytes"] = wire_bytes
        pending = self._pending.get(request_id)
        if pending is None or pending.done():
            return
        try:
            body = json.loads(message["body"])
        except (KeyError, TypeError, ValueError):
            pending.set_exception(BridgeError("TTS returned an invalid callback body"))
            return
        if not isinstance(body, dict):
            pending.set_exception(BridgeError("TTS returned an invalid callback body"))
            return
        if message.get("ok") is True:
            pending.set_result(body)
        else:
            pending.set_exception(BridgeError(str(body.get("error", "TTS rejected the request"))))
