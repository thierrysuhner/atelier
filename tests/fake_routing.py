"""For UI tests: every chat message goes straight to a fake specialist (no routing call)."""

from unittest.mock import patch

from app.agents import orchestrator

_active: list = []


def use(handler) -> None:
    async def to_the_fake(ws, message, context, provider=None):
        return orchestrator.Route("requirements_analyst", why="test")

    patches = [
        patch.object(orchestrator, "decide", to_the_fake),
        patch.dict(orchestrator.SPECIALISTS, {"requirements_analyst": handler}),
    ]
    for item in patches:
        item.start()
    _active.extend(patches)


def stop() -> None:
    while _active:
        _active.pop().stop()
