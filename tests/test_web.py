"""Unit tests for FastAPI Web UI, auth, security headers, and MCP auth."""

from __future__ import annotations

from fastapi.testclient import TestClient

from navidrome_mcp.config import Settings
from navidrome_mcp.navidrome import NavidromeClient, Playlist, SearchResults, Track
from navidrome_mcp.player import MpvPlayer, PlayerStatus
from navidrome_mcp.web import create_app


class StubNavidrome(NavidromeClient):
    def __init__(self) -> None:
        super().__init__("http://127.0.0.1:4533", "rajat", "pass")

    async def search(self, query: str, song_count: int = 5, album_count: int = 3, artist_count: int = 3) -> SearchResults:
        return SearchResults(songs=[Track(id="t1", title="Dhaaga", artist="Niladri Kumar", duration=252)])

    async def get_playlists(self) -> list[Playlist]:
        return [Playlist(id="p1", name="Favorites", song_count=10, duration=2000)]

    async def close(self) -> None:
        return None


class StubPlayer(MpvPlayer):
    def __init__(self) -> None:
        super().__init__(stream_url_builder=lambda sid: f"http://127.0.0.1:4533/rest/stream?id={sid}")
        self._fake_status = PlayerStatus(state="stopped", volume=80)

    async def play_tracks(self, tracks: list[Track], shuffle: bool = False) -> Track | None:
        if not tracks:
            return None
        self._fake_status = PlayerStatus(state="playing", current_track=tracks[0], queue=tracks, queue_index=0, volume=80)
        return tracks[0]

    async def get_status(self) -> PlayerStatus:
        return self._fake_status

    async def set_volume(self, level: int) -> int:
        self._fake_status.volume = level
        return level

    async def shutdown(self) -> None:
        return None


def _make_client() -> TestClient:
    settings = Settings(host="127.0.0.1", port=8765, mcp_auth_token="test-secret-token")
    app = create_app(settings=settings, navidrome_client=StubNavidrome(), player_instance=StubPlayer())
    return TestClient(app)


def test_auth_and_security_headers() -> None:
    with _make_client() as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.headers["X-Content-Type-Options"] == "nosniff"
        assert health.headers["X-Frame-Options"] == "DENY"
        assert "Content-Security-Policy" in health.headers

        # Unauthenticated API and MCP requests must fail closed
        assert client.get("/api/status").status_code == 401
        assert client.post("/mcp", json={}).status_code == 401

        # Bearer auth works
        ok = client.get("/api/status", headers={"Authorization": "Bearer test-secret-token"})
        assert ok.status_code == 200
        assert ok.json()["state"] == "stopped"

        # Cookie login works for Web UI
        login = client.post("/auth/login", json={"token": "test-secret-token"})
        assert login.status_code == 200
        assert "mcp_session" in client.cookies

        play = client.post("/api/play", json={"query": "Dhaaga"})
        assert play.status_code == 200
        assert play.json()["playing"]["title"] == "Dhaaga"

        # Runtime settings update
        upd = client.post("/api/settings", json={"default_volume": 65, "auto_scrobble": False})
        assert upd.status_code == 200
        assert upd.json()["default_volume"] == 65
        assert upd.json()["auto_scrobble"] is False
