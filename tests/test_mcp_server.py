"""Unit tests for FastMCP tool handlers."""

from __future__ import annotations

import pytest

from navidrome_mcp.config import RuntimeSettings
from navidrome_mcp.mcp_server import AppContext, create_mcp_server
from navidrome_mcp.navidrome import NavidromeClient, NavidromeError, Playlist, SearchResults, Track, _validate_id
from navidrome_mcp.player import MpvPlayer, PlayerStatus


class StubNavidrome(NavidromeClient):
    def __init__(self) -> None:
        super().__init__("http://127.0.0.1:4533", "rajat", "pass")

    async def search(
        self, query: str, song_count: int = 5, album_count: int = 3, artist_count: int = 3
    ) -> SearchResults:
        if query == "fail":
            raise NavidromeError("Upstream unreachable")
        return SearchResults(
            songs=[Track(id="s1", title="Dhaaga", artist="Niladri Kumar", album="TVF Aspirants", duration=252)],
            albums=[{"id": "al1", "name": "TVF Aspirants", "artist": "Niladri Kumar", "song_count": 5}],
            artists=[{"id": "ar1", "name": "Niladri Kumar", "album_count": 3}],
        )

    async def get_playlists(self) -> list[Playlist]:
        return [
            Playlist(id="p1", name="Chill Vibes", song_count=2, duration=400),
            Playlist(id="p2", name="Chill", song_count=1, duration=200),
        ]

    async def get_playlist_tracks(self, playlist_id: str) -> list[Track]:
        if playlist_id == "p2":
            return [Track(id="s2", title="Khudi", artist="The Local Train", duration=240)]
        return []

    async def get_song(self, song_id: str) -> Track:
        safe_id = _validate_id(song_id, "song_id")
        return Track(id=safe_id, title="Song " + safe_id, artist="Artist", duration=180)

    async def get_album_tracks(self, album_id: str) -> tuple[str, list[Track]]:
        return "TVF Aspirants", [Track(id="s1", title="Dhaaga", artist="Niladri Kumar", duration=252)]

    async def get_similar_songs(self, song_id: str, count: int = 10) -> list[Track]:
        return [Track(id="s3", title="Similar Track", artist="Artist", duration=200)]

    async def get_random_songs(self, size: int = 10, genre: str = "") -> list[Track]:
        return [Track(id="s4", title="Random Track", artist="Artist", duration=210)]

    async def star_song(self, song_id: str) -> None:
        return None

    async def get_starred_songs(self) -> list[Track]:
        return [Track(id="s1", title="Dhaaga", artist="Niladri Kumar", duration=252)]

    async def get_lyrics(self, artist: str = "", title: str = "", song_id: str = "") -> str:
        return "Sample lyrics line"


class StubPlayer(MpvPlayer):
    def __init__(self) -> None:
        super().__init__(stream_url_builder=lambda sid: f"http://127.0.0.1:4533/rest/stream?id={sid}")
        self._status = PlayerStatus(state="stopped", volume=80)

    async def play_tracks(self, tracks: list[Track], shuffle: bool = False) -> Track | None:
        if not tracks:
            return None
        self._status = PlayerStatus(state="playing", current_track=tracks[0], queue=list(tracks), queue_index=0, volume=80)
        return tracks[0]

    async def enqueue_tracks(self, tracks: list[Track], play_next: bool = False) -> Track | None:
        if not tracks:
            return None
        self._status.queue.extend(tracks)
        return tracks[0]

    async def get_status(self) -> PlayerStatus:
        return self._status


def _build_tools():
    ctx = AppContext(
        navidrome=StubNavidrome(),
        player=StubPlayer(),
        runtime_settings=RuntimeSettings(),
    )
    mcp = create_mcp_server(ctx)
    return {tool.name: tool.fn for tool in mcp._tool_manager.list_tools()}


@pytest.mark.asyncio
async def test_mcp_search_music_and_error_handling() -> None:
    tools = _build_tools()

    empty = await tools["search_music"](query="   ")
    assert "error" in empty

    songs = await tools["search_music"](query="Dhaaga", search_type="songs")
    assert songs["songs"][0]["title"] == "Dhaaga"

    albums = await tools["search_music"](query="Dhaaga", search_type="album")
    assert albums["albums"][0]["name"] == "TVF Aspirants"

    err = await tools["search_music"](query="fail")
    assert err["error"] == "Upstream unreachable"


@pytest.mark.asyncio
async def test_mcp_play_song_and_playlist() -> None:
    tools = _build_tools()

    missing = await tools["play_song"]()
    assert "Provide either" in missing

    bad_id = await tools["play_song"](song_id="../bad")
    assert "Unable to play song" in bad_id

    played = await tools["play_song"](query="Dhaaga")
    assert "Now playing: Dhaaga" in played

    empty_pl = await tools["play_playlist"](name_or_id="   ")
    assert "Provide a playlist" in empty_pl

    # Exact match "Chill" should win over partial match "Chill Vibes"
    pl_msg = await tools["play_playlist"](name_or_id="chill")
    assert "Playing playlist 'Chill'" in pl_msg
    assert "Khudi" in pl_msg


@pytest.mark.asyncio
async def test_mcp_queue_and_discovery_tools() -> None:
    tools = _build_tools()

    assert "Added to queue" in await tools["add_to_queue"](song_id="s9")
    assert "Repeat mode set to 'all'" in await tools["set_repeat_mode"](mode="all")
    assert "Playing album 'TVF Aspirants'" in await tools["play_album"](name_or_id="TVF Aspirants")
    assert "Playing 1 similar songs" in await tools["play_similar_songs"]()
    assert "Playing 1 random songs" in await tools["play_random_songs"]()
    assert "Starred song" in await tools["star_song"]()
    assert "Playing 1 starred songs" in await tools["play_starred_songs"]()
    assert await tools["get_lyrics"]() == "Sample lyrics line"


@pytest.mark.asyncio
async def test_mcp_play_youtube(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_fetch(url: str) -> Track:
        return Track(
            id="yt:t5OKlU0icRs",
            title="Live YT Song",
            artist="YT Artist",
            duration=190,
            source="youtube",
            source_url=url,
        )

    monkeypatch.setattr("navidrome_mcp.mcp_server.fetch_youtube_track", fake_fetch)
    tools = _build_tools()

    msg = await tools["play_youtube"](url="https://www.youtube.com/watch?v=t5OKlU0icRs")
    assert "Now playing from YouTube: Live YT Song" in msg

    auto_msg = await tools["play_song"](query="https://youtu.be/t5OKlU0icRs")
    assert "Now playing: Live YT Song" in auto_msg
