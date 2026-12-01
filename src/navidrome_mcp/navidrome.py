"""Async Subsonic / Navidrome REST API client."""

from __future__ import annotations

import hashlib
import re
import secrets
from typing import Any
from urllib.parse import urlencode

import httpx
from pydantic import BaseModel

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")


class NavidromeError(RuntimeError):
    """Raised when Navidrome returns an API or network error."""


class Track(BaseModel):
    """Normalized track metadata (never includes stream credentials)."""

    id: str
    title: str
    artist: str = "Unknown Artist"
    album: str = "Unknown Album"
    duration: int = 0
    source: str = "navidrome"  # "navidrome" | "youtube"
    source_url: str | None = None


class Playlist(BaseModel):
    """Normalized playlist summary."""

    id: str
    name: str
    song_count: int = 0
    duration: int = 0


class SearchResults(BaseModel):
    """Search results returned from Navidrome search3."""

    songs: list[Track] = []
    albums: list[dict[str, Any]] = []
    artists: list[dict[str, Any]] = []


def _validate_id(value: str, label: str = "id") -> str:
    if not value or not _SAFE_ID_RE.match(value):
        raise ValueError(f"Invalid {label} format")
    return value


def _parse_track(raw: dict[str, Any]) -> Track:
    return Track(
        id=str(raw.get("id", "")),
        title=str(raw.get("title") or "Untitled"),
        artist=str(raw.get("artist") or "Unknown Artist"),
        album=str(raw.get("album") or "Unknown Album"),
        duration=int(raw.get("duration") or 0),
    )


class NavidromeClient:
    """Async client for Navidrome's Subsonic REST API."""

    API_VERSION = "1.16.1"
    CLIENT_NAME = "navidrome-mcp-player"

    def __init__(self, base_url: str, username: str, password: str, timeout: float = 10.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.username = username
        self._password = password
        self._client = httpx.AsyncClient(base_url=self.base_url, timeout=timeout)

    def _auth_params(self) -> dict[str, str]:
        if not self.username or not self._password:
            raise NavidromeError("NAVIDROME_USER and NAVIDROME_PASSWORD must be configured")
        salt = secrets.token_hex(8)
        token = hashlib.md5((self._password + salt).encode("utf-8")).hexdigest()
        return {
            "u": self.username,
            "t": token,
            "s": salt,
            "v": self.API_VERSION,
            "c": self.CLIENT_NAME,
            "f": "json",
        }

    async def _get(self, endpoint: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        query = {**self._auth_params(), **(params or {})}
        try:
            resp = await self._client.get(f"/rest/{endpoint}", params=query)
            resp.raise_for_status()
            payload = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise NavidromeError(f"Navidrome request failed ({endpoint}): {exc.__class__.__name__}") from exc

        subsonic = payload.get("subsonic-response", {})
        if subsonic.get("status") != "ok":
            err = subsonic.get("error", {})
            raise NavidromeError(err.get("message", "Unknown Navidrome API error"))
        return subsonic

    async def ping(self) -> bool:
        """Verify connectivity and credentials with Navidrome."""
        await self._get("ping")
        return True

    async def search(
        self,
        query: str,
        song_count: int = 5,
        album_count: int = 3,
        artist_count: int = 3,
    ) -> SearchResults:
        """Search songs, albums, and artists via Subsonic search3."""
        data = await self._get(
            "search3",
            {
                "query": query,
                "songCount": song_count,
                "albumCount": album_count,
                "artistCount": artist_count,
            },
        )
        result = data.get("searchResult3", {})
        songs = [_parse_track(s) for s in result.get("song", [])]
        albums = [
            {
                "id": str(a.get("id", "")),
                "name": str(a.get("name") or a.get("title") or "Untitled"),
                "artist": str(a.get("artist") or "Unknown Artist"),
                "song_count": int(a.get("songCount") or 0),
            }
            for a in result.get("album", [])
        ]
        artists = [
            {
                "id": str(ar.get("id", "")),
                "name": str(ar.get("name") or "Unknown Artist"),
                "album_count": int(ar.get("albumCount") or 0),
            }
            for ar in result.get("artist", [])
        ]
        return SearchResults(songs=songs, albums=albums, artists=artists)

    async def get_playlists(self) -> list[Playlist]:
        """List all playlists visible to the configured user."""
        data = await self._get("getPlaylists")
        raw_list = data.get("playlists", {}).get("playlist", [])
        return [
            Playlist(
                id=str(p.get("id", "")),
                name=str(p.get("name") or "Untitled Playlist"),
                song_count=int(p.get("songCount") or 0),
                duration=int(p.get("duration") or 0),
            )
            for p in raw_list
        ]

    async def get_playlist_tracks(self, playlist_id: str) -> list[Track]:
        """Fetch all tracks belonging to a playlist."""
        safe_id = _validate_id(playlist_id, "playlist_id")
        data = await self._get("getPlaylist", {"id": safe_id})
        entries = data.get("playlist", {}).get("entry", [])
        return [_parse_track(e) for e in entries]

    async def get_song(self, song_id: str) -> Track:
        """Fetch metadata for a single song by ID."""
        safe_id = _validate_id(song_id, "song_id")
        data = await self._get("getSong", {"id": safe_id})
        return _parse_track(data.get("song", {}))

    async def get_album_tracks(self, album_id: str) -> tuple[str, list[Track]]:
        """Fetch album title and all tracks belonging to an album."""
        safe_id = _validate_id(album_id, "album_id")
        data = await self._get("getAlbum", {"id": safe_id})
        album = data.get("album", {})
        name = str(album.get("name") or album.get("title") or "Untitled Album")
        songs = [_parse_track(s) for s in album.get("song", [])]
        return name, songs

    async def get_artist_top_tracks(self, artist_name: str, count: int = 10) -> list[Track]:
        """Fetch top songs for an artist by name."""
        data = await self._get("getTopSongs", {"artist": artist_name, "count": count})
        return [_parse_track(s) for s in data.get("topSongs", {}).get("song", [])]

    async def get_similar_songs(self, song_id: str, count: int = 10) -> list[Track]:
        """Fetch songs similar to the given song ID."""
        safe_id = _validate_id(song_id, "song_id")
        data = await self._get("getSimilarSongs2", {"id": safe_id, "count": count})
        return [_parse_track(s) for s in data.get("similarSongs2", {}).get("song", [])]

    async def get_random_songs(self, size: int = 10, genre: str = "") -> list[Track]:
        """Fetch random songs, optionally filtered by genre."""
        params: dict[str, Any] = {"size": size}
        if genre.strip():
            params["genre"] = genre.strip()
        data = await self._get("getRandomSongs", params)
        return [_parse_track(s) for s in data.get("randomSongs", {}).get("song", [])]

    async def star_song(self, song_id: str) -> None:
        """Star (favorite) a song in Navidrome."""
        safe_id = _validate_id(song_id, "song_id")
        await self._get("star", {"id": safe_id})

    async def unstar_song(self, song_id: str) -> None:
        """Remove star (favorite) from a song in Navidrome."""
        safe_id = _validate_id(song_id, "song_id")
        await self._get("unstar", {"id": safe_id})

    async def get_starred_songs(self) -> list[Track]:
        """Fetch all starred (favorite) songs."""
        data = await self._get("getStarred2")
        return [_parse_track(s) for s in data.get("starred2", {}).get("song", [])]

    async def get_lyrics(self, artist: str = "", title: str = "", song_id: str = "") -> str:
        """Fetch lyrics by artist/title or song ID."""
        if song_id and (not artist or not title):
            track = await self.get_song(song_id)
            artist = artist or track.artist
            title = title or track.title
        params: dict[str, str] = {}
        if artist:
            params["artist"] = artist
        if title:
            params["title"] = title
        data = await self._get("getLyrics", params)
        return str(data.get("lyrics", {}).get("value") or "").strip()

    async def scrobble(self, song_id: str, submission: bool = True) -> None:
        """Report track playback to Navidrome for play counts / Last.fm scrobbling."""
        safe_id = _validate_id(song_id, "song_id")
        await self._get("scrobble", {"id": safe_id, "submission": str(submission).lower()})

    def build_stream_url(self, song_id: str) -> str:
        """Build an authenticated Subsonic stream URL for internal player use only."""
        safe_id = _validate_id(song_id, "song_id")
        params = {**self._auth_params(), "id": safe_id}
        return f"{self.base_url}/rest/stream?{urlencode(params)}"

    async def close(self) -> None:
        await self._client.aclose()
