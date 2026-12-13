"""Voice input (step 23): speech to text on this computer. The recordings were made offline
with macOS's voices (`say`), so the test checks words, not a perfect transcript."""

from pathlib import Path

import pytest

from app.services import voice

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

needs_model = pytest.mark.skipif(
    not (voice.installed() and voice.model_cached()),
    reason="the speech model isn't downloaded (the first use of voice input downloads it)",
)


@pytest.mark.slow
@needs_model
@pytest.mark.parametrize(
    ("clip", "language", "words"),
    [("en.wav", "en", ["late fee", "euro", "per day"]), ("de.wav", "de", ["euro", "betragen"])],
)
def test_speech_becomes_text_on_this_computer(client, clip, language, words):
    audio = (FIXTURES / "voice" / clip).read_bytes()
    response = client.post("/api/transcribe", content=audio, headers={"content-type": "audio/wav"})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["language"] == language
    assert all(word in data["text"].lower() for word in words), data["text"]


def test_an_empty_recording_is_no_text(client):
    response = client.post("/api/transcribe", content=b"", headers={"content-type": "audio/webm"})
    assert response.json() == {"text": "", "language": ""}


def test_a_recording_too_long_is_refused(client, monkeypatch):
    monkeypatch.setattr(voice, "MAX_BYTES", 10)
    monkeypatch.setattr(voice, "_load", lambda: object())
    response = client.post("/api/transcribe", content=b"x" * 11)
    assert response.status_code == 413


def test_without_the_model_it_says_why(client, monkeypatch):
    def unavailable():
        raise voice.VoiceUnavailable("The speech model couldn't be loaded.")

    monkeypatch.setattr(voice, "_load", unavailable)
    response = client.post("/api/transcribe", content=b"RIFF")
    assert response.status_code == 503 and response.json()["detail"]["retryable"]


def test_another_site_cannot_listen(client):
    response = client.post(
        "/api/transcribe", content=b"RIFF", headers={"origin": "https://evil.example"}
    )
    assert response.status_code == 403


def test_the_recording_is_not_kept(client, monkeypatch, tmp_path):
    seen = []

    class Model:
        def transcribe(self, path, **kwargs):
            seen.append(path)

            class Info:
                language = "en"

            return [type("S", (), {"text": " Hello "})()], Info()

    monkeypatch.setattr(voice, "_load", lambda: Model())
    response = client.post("/api/transcribe", content=b"RIFF....")
    assert response.json() == {"text": "Hello", "language": "en"}
    assert seen and not Path(seen[0]).exists()  # deleted right after (R13)


def test_the_status_says_whether_voice_input_can_run(client):
    status = client.get("/api/voice").json()
    assert status["installed"] is True and status["model"] == "base"


def test_another_language_is_transcribed_again_in_english_or_german(client, monkeypatch):
    """A short recording is sometimes taken for Dutch: it's English or German here."""
    calls = []

    class Model:
        def transcribe(self, path, **options):
            calls.append(options.get("language"))
            probabilities = [("nl", 0.5), ("de", 0.3), ("en", 0.2)]
            info = type("Info", (), {"language": options.get("language") or "nl",
                                     "all_language_probs": probabilities})  # fmt: skip
            return [type("Segment", (), {"text": " Hallo "})()], info

    monkeypatch.setattr(voice, "_load", Model)
    response = client.post("/api/transcribe", content=b"RIFF")
    assert response.json() == {"text": "Hallo", "language": "de"} and calls == [None, "de"]
