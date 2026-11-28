import json
from datetime import datetime
from pathlib import Path

SOURCE = Path(__file__).parent
SAVE_NAME = "Arena 3C3 Test"


def write_save(path: Path) -> None:
    now = datetime.now().astimezone()
    data = {
        "SaveName": SAVE_NAME,
        "Date": now.strftime("%m/%d/%Y %I:%M:%S %p"),
        "EpochTime": int(now.timestamp()),
        "GameMode": "None",
        "Table": "Table_RPG",
        "Sky": "Sky_Regal",
        "Note": "Arena 3C3 combat replay using locked built-in TTS pieces and scene protocol 2.",
        "LuaScript": (SOURCE / "arena.lua").read_text(encoding="utf-8"),
        "LuaScriptState": "",
        "XmlUI": (SOURCE / "hud.xml").read_text(encoding="utf-8"),
        "ObjectStates": [],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=True, indent=2)
        stream.write("\n")
