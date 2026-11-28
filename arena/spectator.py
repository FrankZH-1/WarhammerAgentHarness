from .engine import apply_event
from .model import RecordedEvent, State


class MockSpectator:
    """In-process stand-in for a TTS presentation client."""

    def __init__(self) -> None:
        self.online = False
        self.state: State | None = None

    def disconnect(self) -> None:
        self.online = False

    def connect(self, snapshot: State) -> None:
        self.state = snapshot
        self.online = True

    def receive(self, event: RecordedEvent) -> bool:
        if not self.online or self.state is None or event.seq <= self.state.version:
            return False
        if event.seq != self.state.version + 1:
            self.disconnect()
            return False
        self.state = apply_event(self.state, event)
        return True
