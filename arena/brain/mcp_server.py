"""Local MCP stdio transport for the existing session and tactical tools."""

import asyncio
from contextlib import redirect_stdout
import json
from math import isfinite
from pathlib import Path
import sys
from types import SimpleNamespace

from . import session, tools


PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18")
DEFAULT_PROTOCOL = "2025-03-26"
SERVER_INFO = {"name": "warhammer-arena", "version": "1.0.0"}
ERROR_MESSAGES = {-32700: "Parse error", -32600: "Invalid Request", -32601: "Method not found",
                  -32602: "Invalid params", -32603: "Internal error"}
SESSION_DIR = {"type": "string", "minLength": 1, "description": "Path to a session opened with the host CLI."}
NONEMPTY_STRING = {"type": "string", "minLength": 1}
BOOLEAN = {"type": "boolean"}


def object_schema(properties, required=(), **constraints):
    return {"type": "object", "properties": {"session_dir": SESSION_DIR, **properties},
            "required": ["session_dir", *required], "additionalProperties": False, **constraints}


STATE_SCHEMA = object_schema({"render_png": {**BOOLEAN, "default": False}, "auto_advance": BOOLEAN})
COMMIT_SCHEMA = object_schema(
    {"window_id": NONEMPTY_STRING, "option": {"type": "integer", "minimum": 1},
     "proposal_id": NONEMPTY_STRING, "seat": {"type": "string", "enum": ["red", "blue"]},
     "request_id": {"type": "string", "minLength": 1, "maxLength": 128},
     "commentary": {"type": "string", "default": ""}, "taunt": {"type": "string", "default": ""},
     "auto_advance": BOOLEAN},
    ("window_id",), oneOf=[{"required": ["option"]}, {"required": ["proposal_id"]}],
)


def tactical_schema(model):
    schema = model.model_json_schema()
    # Pydantic's model-level validators are not reflected by its schema generator.
    if model is tools.HoldArgs:
        schema["oneOf"] = [{"required": [key], "properties": {key: {"type": "string"}}}
                           for key in ("objective_id", "behind_ally_id")]
    elif model is tools.DoubleArgs:
        schema["properties"]["draft_proposal_ids"]["uniqueItems"] = True
    elif model is tools.MicroArgs:
        schema.update({"if": {"properties": {"kind": {"enum": ["rally", "retreat", "split_attack"]}}},
                       "then": {"required": ["unit_id"], "properties": {"unit_id": {"type": "string"}}}})
    schema["properties"] = {"session_dir": SESSION_DIR, **schema["properties"]}
    schema["required"] = ["session_dir", *schema.get("required", ())]
    return schema


CATALOG = {
    "session_state": ("Read the current window, score and legal actions; optionally advance or render.", STATE_SCHEMA),
    "session_commit": ("Submit a legal menu option or proposal in the current window.", COMMIT_SCHEMA),
    **{name: (description, tactical_schema(model)) for name, description, model in (
        ("intel_brief", "Read both armies, matchups, objective control and terrain.", tools.IntelArgs),
        ("evaluate_strike", "Compare strike damage, witnessed charge probability and exposure.", tools.StrikeArgs),
        ("design_screen", "Find an engine-verified screening placement.", tools.ScreenArgs),
        ("design_hold_or_stage", "Find up to three verified objective or staging placements.", tools.HoldArgs),
        ("simulate_double_turn_risk", "Check draft landing conflicts and estimate next-turn exposure.", tools.DoubleArgs),
        ("evaluate_micro_and_cp", "Compare activation order, reaction, rally, retreat or split attacks.", tools.MicroArgs),
    )},
}


def engine_scalar(value):
    # H2's staging footprint comparison can return a NumPy boolean.
    cls = type(value)
    if cls.__module__ == "numpy" and cls.__name__ in {"bool", "bool_"}:
        return bool(value)
    raise TypeError("value is not a public JSON scalar")


def encode(value):
    return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":"), default=engine_scalar)


def reject_constant(value):
    raise ValueError("non-finite JSON number")


def finite_float(value):
    number = float(value)
    return number if isfinite(number) else reject_constant(value)


def rpc_error(request_id, code):
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": ERROR_MESSAGES[code]}}


def tool_error(reason, status="error"):
    return {"isError": True, "content": [{"type": "text", "text": encode({"status": status, "reason": reason})}]}


def local_arguments(data, schema):
    """Validate the simple H1 fields before constructing CLI-equivalent arguments."""
    properties = schema["properties"]
    types = {"integer": int, "boolean": bool, "string": str}
    if not set(schema["required"]) <= data.keys() or data.keys() - properties.keys():
        raise session.SessionError("invalid_tool_arguments")
    for key, value in data.items():
        rules = properties[key]
        if (type(value) is not types[rules["type"]] or ("enum" in rules and value not in rules["enum"])
                or ("minimum" in rules and value < rules["minimum"])
                or ("minLength" in rules and len(value) < rules["minLength"])
                or ("maxLength" in rules and len(value) > rules["maxLength"])):
            raise session.SessionError("invalid_tool_arguments")
    return {**{key: rules.get("default") for key, rules in properties.items() if key != "session_dir"},
            **{key: value for key, value in data.items() if key != "session_dir"}, "dir": Path(data["session_dir"])}


def call_tool(name, arguments):
    if name not in CATALOG:
        return tool_error("unknown_tool")
    try:
        if name == "session_state":
            payload = asyncio.run(session.state_view(SimpleNamespace(**local_arguments(arguments, STATE_SCHEMA))))
        elif name == "session_commit":
            if ("option" in arguments) == ("proposal_id" in arguments):
                raise session.SessionError("invalid_tool_arguments")
            payload = asyncio.run(session.commit(SimpleNamespace(**local_arguments(arguments, COMMIT_SCHEMA))))
        else:
            data = arguments.copy()
            directory = data.pop("session_dir", None)
            if not isinstance(directory, str) or not directory:
                raise session.SessionError("invalid_tool_arguments")
            payload = session.tool(SimpleNamespace(dir=Path(directory), tool_name=name, args=encode(data)))
        return {"content": [{"type": "text", "text": encode(payload)}]}
    except session.SessionError as error:
        return tool_error(error.code, error.status)
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        return tool_error("invalid_input_or_storage")


class RPCError(Exception):
    def __init__(self, code):
        self.code = code


class Server:
    def __init__(self):
        self.protocol = DEFAULT_PROTOCOL

    def handle(self, method, params):
        if method not in {"initialize", "ping", "tools/list", "tools/call"}:
            raise RPCError(-32601)
        if not isinstance(params, dict):
            raise RPCError(-32602)
        if method == "initialize":
            requested = params.get("protocolVersion")
            client = params.get("clientInfo")
            if (not isinstance(requested, str) or not isinstance(params.get("capabilities"), dict)
                    or not isinstance(client, dict) or not all(isinstance(client.get(key), str) for key in ("name", "version"))):
                raise RPCError(-32602)
            self.protocol = requested if requested in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[-1]
            return {"protocolVersion": self.protocol, "capabilities": {"tools": {}}, "serverInfo": SERVER_INFO}
        if method == "ping":
            return {}
        if method == "tools/list":
            if "cursor" in params:
                raise RPCError(-32602)
            return {"tools": [{"name": name, "description": description, "inputSchema": schema}
                              for name, (description, schema) in CATALOG.items()]}
        name, arguments = params.get("name"), params.get("arguments", {})
        if not isinstance(name, str) or not isinstance(arguments, dict):
            raise RPCError(-32602)
        return call_tool(name, arguments)

    def dispatch(self, request):
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
            return rpc_error(None, -32600)
        # The initialized notification and all unknown notifications need no reply.
        if "id" not in request:
            return None
        request_id = request["id"]
        if type(request_id) not in (str, int):
            return rpc_error(None, -32600)
        try:
            result = self.handle(request["method"], request.get("params", {}))
        except RPCError as error:
            return rpc_error(request_id, error.code)
        except Exception:
            # Keep unexpected exceptions sanitized, and preserve the server for the next request.
            print("warhammer-arena: internal request failure", file=sys.stderr)
            return rpc_error(request_id, -32603)
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    def receive(self, line):
        try:
            message = json.loads(line.decode("utf-8"), parse_constant=reject_constant, parse_float=finite_float)
        except (ValueError, RecursionError):
            return rpc_error(None, -32700)
        if isinstance(message, list):
            if not message or self.protocol == "2025-06-18":
                return rpc_error(None, -32600)
            responses = [reply for request in message if (reply := self.dispatch(request)) is not None]
            return responses or None
        return self.dispatch(message)


def main():
    server = Server()
    protocol_output = sys.stdout.buffer
    for line in sys.stdin.buffer:
        with redirect_stdout(sys.stderr):
            reply = server.receive(line)
        if reply is not None:
            protocol_output.write(encode(reply).encode("utf-8") + b"\n")
            protocol_output.flush()


if __name__ == "__main__":
    main()
