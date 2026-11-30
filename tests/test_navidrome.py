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


@pytest.mark.asyncio
async def test_discovery_star_and_lyrics() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/rest/getAlbum":
            return httpx.Response(
                200,
                json={
                    "subsonic-response": {
                        "status": "ok",
                        "album": {
                            "name": "TVF Aspirants",
                            "song": [{"id": "s1", "title": "Dhaaga", "artist": "Niladri Kumar"}],
                        },
                    }
                },
            )
        if path == "/rest/getSimilarSongs2":
            return httpx.Response(
                200,
                json={"subsonic-response": {"status": "ok", "similarSongs2": {"song": [{"id": "s2", "title": "Khudi"}]}}},
            )
        if path == "/rest/getRandomSongs":
            assert request.url.params["genre"] == "Indie"
            return httpx.Response(
                200,
                json={"subsonic-response": {"status": "ok", "randomSongs": {"song": [{"id": "s3", "title": "Aaftaab"}]}}},
            )
        if path in ("/rest/star", "/rest/unstar"):
            return httpx.Response(200, json={"subsonic-response": {"status": "ok"}})
        if path == "/rest/getStarred2":
            return httpx.Response(
                200,
                json={"subsonic-response": {"status": "ok", "starred2": {"song": [{"id": "s1", "title": "Dhaaga"}]}}},
            )
        if path == "/rest/getLyrics":
            return httpx.Response(
                200,
                json={"subsonic-response": {"status": "ok", "lyrics": {"value": "Ye dhaage..."}}},
            )
        return httpx.Response(404)

    client = NavidromeClient("https://music.example.ts.net", "rajat", "secret-pass")
    client._client = httpx.AsyncClient(base_url="https://music.example.ts.net", transport=httpx.MockTransport(handler))

    album_name, album_tracks = await client.get_album_tracks("al-1")
    assert album_name == "TVF Aspirants"
    assert album_tracks[0].title == "Dhaaga"

    similar = await client.get_similar_songs("s1", count=5)
    assert similar[0].id == "s2"

    rand = await client.get_random_songs(size=3, genre="Indie")
    assert rand[0].id == "s3"

    await client.star_song("s1")
    await client.unstar_song("s1")
    starred = await client.get_starred_songs()
    assert starred[0].id == "s1"

    lyrics = await client.get_lyrics(artist="Niladri Kumar", title="Dhaaga")
    assert lyrics == "Ye dhaage..."
    await client.close()
