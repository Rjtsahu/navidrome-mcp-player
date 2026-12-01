"""Unit tests for YouTube URL validation and yt-dlp metadata extraction."""

from __future__ import annotations

import json
import pytest

from navidrome_mcp.youtube import fetch_youtube_track, is_youtube_url, validate_youtube_url


def test_youtube_url_validation() -> None:
    assert is_youtube_url("https://www.youtube.com/watch?v=t5OKlU0icRs")
    assert is_youtube_url("https://youtu.be/t5OKlU0icRs")
    assert is_youtube_url("https://music.youtube.com/watch?v=t5OKlU0icRs")
    assert not is_youtube_url("file:///etc/passwd")
    assert not is_youtube_url("https://evil.example.com/watch?v=123")
    assert not is_youtube_url("Dhaaga")

    with pytest.raises(ValueError):
        validate_youtube_url("https://example.com/audio.mp3")


@pytest.mark.asyncio
async def test_fetch_youtube_track_with_mocked_yt_dlp(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeProc:
        returncode = 0

        async def communicate(self):
            payload = {
                "id": "t5OKlU0icRs",
                "title": "Demo Track",
                "uploader": "Demo Channel",
                "duration": 215,
                "webpage_url": "https://www.youtube.com/watch?v=t5OKlU0icRs",
            }
            return json.dumps(payload).encode("utf-8"), b""

    async def fake_exec(*_args, **_kwargs):
        return FakeProc()

    monkeypatch.setattr("navidrome_mcp.youtube.resolve_yt_dlp_path", lambda _name="yt-dlp": "/usr/bin/yt-dlp")
    monkeypatch.setattr("navidrome_mcp.youtube.asyncio.create_subprocess_exec", fake_exec)

    track = await fetch_youtube_track("https://www.youtube.com/watch?v=t5OKlU0icRs")
    assert track.id == "yt:t5OKlU0icRs"
    assert track.title == "Demo Track"
    assert track.artist == "Demo Channel"
    assert track.duration == 215
    assert track.source == "youtube"
    assert track.source_url == "https://www.youtube.com/watch?v=t5OKlU0icRs"


@pytest.mark.asyncio
async def test_fetch_youtube_track_fallback_without_yt_dlp(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("navidrome_mcp.youtube.resolve_yt_dlp_path", lambda _name="yt-dlp": None)

    track = await fetch_youtube_track("https://youtu.be/t5OKlU0icRs")
    assert track.id.startswith("yt:")
    assert track.source == "youtube"
    assert track.source_url == "https://youtu.be/t5OKlU0icRs"
