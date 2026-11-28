import asyncio
import json
from typing import Literal

from pydantic import ValidationError

from ..live import Decision, Proposal
from ..model import Data, NonNegative, Point, Positive, Side
from .playback import TTSPresenter
from .transport import BridgeError

MAX_CHOICES = 9


class PlayerInput(Data):
    session: str
    window_id: str
    state_version: NonNegative
    side: Side
    source: Literal["host"]
    option: Positive | None = None
    unit_id: str | None = None
    destination: Point | None = None


class TTSPlayer:
    def __init__(self, presenter: TTSPresenter):
        self.presenter = presenter

    async def choose(self, decision: Decision, feedback: str) -> Proposal:
        presenter = self.presenter
        await presenter.flush()
        payload = {
            "session": presenter.session, "window_id": decision.state.window_id,
            "state_version": decision.state.version, "side": decision.side,
            "labels": [action.label for action in decision.actions],
            "movable": list(decision.movable), "feedback": feedback,
        }
        if len(payload["labels"]) > MAX_CHOICES:
            raise RuntimeError("this board exceeds the TTS action panel capacity")
        while True:
            try:
                await presenter.bridge.request("window", **payload)
            except (BridgeError, OSError):
                await presenter.recover(decision.state)
                await presenter.bridge.request("window", **payload)
            while True:
                try:
                    raw = await asyncio.wait_for(presenter.bridge.player_actions.get(), timeout=20)
                except TimeoutError:
                    break
                try:
                    action = PlayerInput.model_validate_json(json.dumps(raw))
                except ValidationError:
                    continue
                if (action.session, action.window_id, action.state_version, action.side) != (
                    presenter.session, decision.state.window_id, decision.state.version, decision.side,
                ):
                    continue
                if action.option is not None and action.unit_id is None and action.destination is None:
                    return Proposal(decision.select(action.option))
                if action.option is None and action.unit_id is not None and action.destination is not None:
                    return Proposal(decision.move(action.unit_id, *action.destination))
                raise ValueError("choose one listed action or a unit and destination")
