"""Local TCP reference peer for scene protocol 2. It does not launch TTS."""
import asyncio
from contextlib import asynccontextmanager
import json
from uuid import uuid4

from .transport import Bridge, HOST, NAMESPACE


class ScenePeer:
    def __init__(self):
        self.editor_port = 0
        self.session = None
        self.version = -1
        self.objects: dict[str, dict] = {}
        self.owners: dict[str, str] = {}
        self.hud = {"score": "", "health": "", "status": "", "caption": ""}
        self.animation_runs = 0
        self.full_scans = 0
        self.actor_reads = 0
        self.paths: list[dict] = []
        self.cue = None
        self.playback: dict | None = None
        self.stall_animation = False
        self.corrupt_ack = False
        self.guids = {}

    def entry(self, key, position, *, yaw=0, scale=(1, 1, 1), description="", name=""):
        guid = self.guids.setdefault(key, uuid4().hex[:6])
        x, y, z = position
        return {"guid": guid, "x": x, "y": y, "z": z, "yaw": yaw, "sx": scale[0], "sz": scale[2],
                "locked": True, "description": description, "name": name}

    def build_static(self, board):
        scale = .4

        def place(key, xy, height):
            self.objects[key] = self.entry(key, ((xy[0] - board["width"] / 2) * scale, height,
                                                 (xy[1] - board["height"] / 2) * scale))

        for key, xy in (("origin", (0, 0)), ("x", (board["width"], 0)), ("y", (0, board["height"]))):
            place("anchor/" + key, xy, 1.21)
        for point in board["objectives"]:
            place("objective/" + point["id"], point["center"], 1.10)
        for i, terrain in enumerate(board["terrain"], 1):
            for j, (x0, y0, x1, y1) in enumerate(terrain["blocks"], 1):
                place(f"terrain/{i}/{j}", ((x0 + x1) / 2, (y0 + y1) / 2),
                      1.27 if terrain["height"] is None else 1.05 + terrain["height"] * scale / 2)
        for side, row in board.get("trays", {}).items():
            place(f"grave/{side}", row["center"], .94)

    def inventory(self, keys=None):
        if keys is None:
            self.full_scans += 1
            return self.objects.copy()
        self.actor_reads += len(keys)
        return {key: self.objects[key].copy() for key in keys if key in self.objects}

    def handle(self, operation, body):
        base = {"scene_protocol": 2, "version": self.version, "session": self.session}
        if operation == "inspect":
            return {**base, **self.hud, "objects": self.inventory(), "objective_changes": self.owners}
        if operation == "playback":
            if body.get("session") != self.session:
                raise ValueError("Send a snapshot for this session first")
            self.playback = body
            return {"version": self.version}
        if operation in ("notice", "window"):
            if body["session"] != self.session or (operation == "window" and body["state_version"] != self.version):
                raise ValueError("scene window mismatch")
            return {"version": self.version}
        if operation not in {"snapshot", "advance"} or body.get("scene_protocol") != 2:
            raise ValueError("Unsupported scene operation")
        full = operation == "snapshot"
        duplicate = not full and body["version"] == self.version
        if not full and body["session"] != self.session:
            raise ValueError("Send a snapshot for this session first")
        if not full and not duplicate and (body["base_version"] != self.version or body["version"] != self.version + 1):
            raise ValueError("Event gap; send a snapshot")
        upserts = body["upserts"]
        removals = body["remove_keys"]
        changes = body["objective_changes"]
        if not isinstance(upserts, dict) or not isinstance(removals, list) or not isinstance(changes, dict):
            raise ValueError("invalid scene frame")
        if set(upserts) & set(removals):
            raise ValueError("key is both removed and upserted")
        if any(not key.startswith(("model/", "unit/")) for key in [*upserts, *removals]):
            raise ValueError("non-actor key")
        for row in upserts.values():
            if row["locked"] is not True or row["side"] not in {"red", "blue"} or len(row["position"]) != 3 or len(row["scale"]) != 3:
                raise ValueError("invalid scene actor")
        fallback = False
        if not duplicate:
            if full:
                keep = set(self.objects) & set(upserts)
                self.guids = {key: value for key, value in self.guids.items() if key in keep or not key.startswith(("unit/", "model/"))}
                self.objects = {}
                self.owners = {}
                self.build_static(body["board"])
            for key in removals:
                self.objects.pop(key, None)
                self.guids.pop(key, None)
            animation = body.get("animation")
            if not full and animation:
                routes = animation["routes"]
                keys = [route["key"] for route in routes]
                if not routes or len(keys) != len(set(keys)) or not set(keys) <= upserts.keys():
                    raise ValueError("invalid scene motion")
                if animation["order"] not in {"parallel", "sequential"}:
                    raise ValueError("invalid motion order")
                for route in routes:
                    row = upserts[route["key"]]
                    if not route["legs"] or route["legs"][-1] != {"position": row["position"], "yaw": row["yaw"]}:
                        raise ValueError("animation terminal pose differs")
                self.animation_runs += 1
                self.paths.append(animation)
                fallback = self.stall_animation
                self.stall_animation = False
                if not fallback:
                    for route in routes:
                        key = route["key"]
                        for leg in route["legs"]:
                            self.objects[key] = self.entry(key, leg["position"], yaw=leg["yaw"])
            # A timeout teleports throughout the whole batch. Non-moving fields are
            # applied from the same terminal records in either case.
            for key, row in upserts.items():
                self.objects[key] = self.entry(key, row["position"], yaw=row["yaw"], scale=row["scale"],
                                               description=row["description"], name=row["name"])
            if any("objective/" + key not in self.objects for key in changes):
                raise ValueError("unknown objective")
            self.owners.update(changes)
            self.hud.update(body["hud"], caption=body.get("caption", ""))
            self.version, self.session, self.cue = body["version"], body["session"], body.get("cue")
        inventory = self.inventory(None if full or body.get("full_scan") else upserts)
        if self.corrupt_ack and inventory and not full:
            selected = next(iter(inventory))
            inventory[selected] = {**inventory[selected], "x": 999}
            self.corrupt_ack = False
        return {"scene_protocol": 2, "version": self.version, "session": self.session, **self.hud, "objects": inventory,
                "objective_changes": {key: self.owners.get(key) for key in changes},
                "removed_keys": [key for key in removals if key not in self.objects], "camera_directed": 0,
                "animation_fallback": fallback, "duplicate": duplicate}

    async def receive(self, reader, writer):
        try:
            envelope = json.loads(await reader.read())
            request = envelope["customMessage"]
            if (envelope["messageID"] != 2 or request["namespace"] != NAMESPACE or
                    any(isinstance(value, (list, dict)) for value in request.values())):
                raise ValueError("request is not flat")
            ok = True
            try:
                body = self.handle(request["operation"], json.loads(request["body"]))
            except (ValueError, KeyError, TypeError) as exc:
                body, ok = {"error": str(exc)}, False
            result = {"messageID": 4, "customMessage": {
                "namespace": NAMESPACE, "id": request["id"], "ok": ok,
                "body": json.dumps(body, ensure_ascii=False, separators=(",", ":")),
            }}
            _, callback = await asyncio.open_connection(HOST, self.editor_port)
            try:
                callback.write(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
                await callback.drain()
            finally:
                callback.close()
                await callback.wait_closed()
        finally:
            writer.close()
            await writer.wait_closed()


@asynccontextmanager
async def loopback(peer=None):
    peer = peer or ScenePeer()
    async with await asyncio.start_server(peer.receive, HOST, 0) as server:
        port = server.sockets[0].getsockname()[1]
        async with Bridge(tts_port=port, editor_port=0, timeout=2, measure=True) as bridge:
            peer.editor_port = bridge.callback_port
            yield peer, bridge
