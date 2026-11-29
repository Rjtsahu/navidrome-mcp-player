"""Unit tests for the Subsonic / Navidrome client."""

from __future__ import annotations

import httpx
import pytest

from navidrome_mcp.navidrome import NavidromeClient, NavidromeError


@pytest.mark.asyncio
async def test_search_and_stream_url() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/rest/search3":
            assert request.url.params["query"] == "Dhaaga"
            return httpx.Response(
                200,
                json={
                    "subsonic-response": {
                        "status": "ok",
                        "searchResult3": {
                            "song": [
                                {
                                    "id": "song-123",
                                    "title": "Dhaaga",
                                    "artist": "Niladri Kumar",
                                    "album": "TVF Aspirants",
                                    "duration": 252,
                                }
                            ]
                        },
                    }
                },
            )
        return httpx.Response(404)

    client = NavidromeClient("https://music.example.ts.net", "rajat", "secret-pass")
    client._client = httpx.AsyncClient(base_url="https://music.example.ts.net", transport=httpx.MockTransport(handler))

    res = await client.search("Dhaaga")
    assert len(res.songs) == 1
    assert res.songs[0].id == "song-123"
    assert res.songs[0].title == "Dhaaga"

    stream_url = client.build_stream_url("song-123")
    assert stream_url.startswith("https://music.example.ts.net/rest/stream?")
    assert "id=song-123" in stream_url

    await client.close()


@pytest.mark.asyncio
async def test_invalid_id_rejected() -> None:
    client = NavidromeClient("https://music.example.ts.net", "rajat", "secret-pass")
    with pytest.raises(ValueError):
        client.build_stream_url("../etc/passwd")
    await client.close()


@pytest.mark.asyncio
async def test_subsonic_error_raises() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"subsonic-response": {"status": "failed", "error": {"code": 40, "message": "Wrong username or password"}}},
        )

    client = NavidromeClient("https://music.example.ts.net", "rajat", "bad")
    client._client = httpx.AsyncClient(base_url="https://music.example.ts.net", transport=httpx.MockTransport(handler))
    with pytest.raises(NavidromeError, match="Wrong username or password"):
        await client.ping()
    await client.close()
