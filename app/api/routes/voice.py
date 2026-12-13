"""Voice input (step 23): speech to text on this computer. The text goes back to the chat
field, where the developer checks it before sending (R1)."""

from __future__ import annotations

from typing import Any

from anyio import to_thread
from fastapi import APIRouter, Request

from app.api.deps import ApiError
from app.services import voice

router = APIRouter(tags=["voice"])


@router.get("/voice")
def status() -> dict[str, Any]:
    """Whether voice input can run, and whether its model still has to be downloaded."""
    return {
        "installed": voice.installed(),
        "model_cached": voice.model_cached(),
        "model": voice.MODEL,
    }


@router.post("/transcribe")
async def transcribe(request: Request) -> dict[str, Any]:
    """The recording as the request body (any audio type the browser records)."""
    audio = await request.body()
    try:
        result = await to_thread.run_sync(voice.transcribe, audio)
    except ValueError as error:
        raise ApiError(413, str(error)) from error
    except voice.VoiceUnavailable as error:
        raise ApiError(503, str(error), retryable=True) from error
    except Exception as error:  # an unreadable recording
        raise ApiError(400, f"The recording couldn't be read ({type(error).__name__}).") from error
    return {"text": result.text, "language": result.language}
