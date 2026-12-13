"""Voice input (step 23): speech to text on this computer, with faster-whisper.

The audio never leaves the machine and isn't kept: it's written to a temporary file for the
model to read, and deleted right after (R13). The model (`base`, about 145 MB) is downloaded
once on first use into the Hugging Face cache (`~/.cache/huggingface`) and loaded once per
process. English and German are recognised automatically.
"""

from __future__ import annotations

import os
import tempfile
import threading
from dataclasses import dataclass
from typing import Any

MODEL = os.environ.get("VOICE_MODEL", "base")
MAX_BYTES = 25 * 1024 * 1024  # about 25 minutes of compressed speech: far more than a message
LANGUAGES = ("en", "de")

_model: Any = None
_lock = threading.Lock()


class VoiceUnavailable(RuntimeError):
    """Speech to text can't run here (the package or the model is missing)."""


@dataclass(frozen=True)
class Transcript:
    text: str
    language: str


def installed() -> bool:
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        return False
    return True


def model_cached() -> bool:
    """Whether the model is already downloaded (the first use downloads it)."""
    try:
        from huggingface_hub import try_to_load_from_cache
    except ImportError:
        return False
    found = try_to_load_from_cache(f"Systran/faster-whisper-{MODEL}", "model.bin")
    return isinstance(found, str)


def _load():
    global _model
    with _lock:
        if _model is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError as error:
                raise VoiceUnavailable(
                    "Voice input needs faster-whisper: pip install -e . in the environment."
                ) from error
            try:
                _model = WhisperModel(MODEL, device="cpu", compute_type="int8")
            except Exception as error:  # no network for the first download, a broken cache
                raise VoiceUnavailable(
                    f"The speech model couldn't be loaded ({type(error).__name__}). The first "
                    "use downloads it once (about 145 MB): check the internet connection."
                ) from error
        return _model


def transcribe(audio: bytes) -> Transcript:
    """The words in the recording (WebM/Opus from Chrome, MP4/AAC from Safari, WAV, …)."""
    if not audio:
        return Transcript("", "")
    if len(audio) > MAX_BYTES:
        raise ValueError("The recording is too long for one message.")
    model = _load()
    handle, path = tempfile.mkstemp(prefix="se-voice-")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(audio)
        segments, info = model.transcribe(path, vad_filter=True, beam_size=5)
        language = info.language
        if language not in LANGUAGES:
            # English or German only: a short or unclear recording is sometimes taken for
            # another language; it's transcribed again in the likelier of the two.
            language = _likelier(getattr(info, "all_language_probs", None))
            segments, info = model.transcribe(path, vad_filter=True, beam_size=5, language=language)
        text = " ".join(segment.text.strip() for segment in segments).strip()
    finally:
        os.unlink(path)  # nothing is kept (R13)
    return Transcript(text, language)


def _likelier(probabilities: list[tuple[str, float]] | None) -> str:
    """The more probable of the supported languages (English when nothing says)."""
    known = {code: p for code, p in probabilities or [] if code in LANGUAGES}
    return max(LANGUAGES, key=lambda code: known.get(code, 0.0))
