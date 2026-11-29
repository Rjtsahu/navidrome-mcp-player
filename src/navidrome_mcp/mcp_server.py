"""FastMCP tool definitions for Navidrome playback control."""

from __future__ import annotations

from dataclasses import dataclass

from mcp.server.mcpserver import MCPServer

from .config import RuntimeSettings
from .navidrome import NavidromeClient, NavidromeError
from .player import MpvPlayer


@dataclass
class AppContext:
    """Shared runtime dependencies injected into MCP tools."""

    navidrome: NavidromeClient
    player: MpvPlayer
    runtime_settings: RuntimeSettings


def create_mcp_server(ctx: AppContext) -> MCPServer:
    """Create and configure the MCPServer with music player tools."""
    mcp = MCPServer(name="navidrome-mcp-player")

    @mcp.tool()
    async def search_music(query: str, search_type: str = "song") -> dict:
        """Search the Navidrome library for songs, albums, or artists."""
        if not query.strip():
            return {"error": "Provide a non-empty search query."}
        limit = ctx.runtime_settings.search_limit
        try:
            results = await ctx.navidrome.search(
                query=query.strip(),
                song_count=limit,
                album_count=limit,
                artist_count=limit,
            )
        except NavidromeError as exc:
            return {"error": str(exc)}
        kind = search_type.strip().lower().rstrip("s")
        if kind == "album":
            return {"albums": results.albums}
        if kind == "artist":
            return {"artists": results.artists}
        return {"songs": [s.model_dump() for s in results.songs]}

    @mcp.tool()
    async def play_song(query: str = "", song_id: str = "") -> str:
        """Play a song by Navidrome song_id or by searching for a query (e.g. 'Dhaaga')."""
        clean_id = song_id.strip()
        clean_query = query.strip()
        try:
            if clean_id:
                track = await ctx.navidrome.get_song(clean_id)
                tracks = [track]
            elif clean_query:
                limit = ctx.runtime_settings.search_limit if ctx.runtime_settings.queue_search_matches else 1
                results = await ctx.navidrome.search(
                    query=clean_query,
                    song_count=limit,
                    album_count=0,
                    artist_count=0,
                )
                tracks = results.songs
                if not tracks:
                    return f"No songs found matching '{clean_query}'."
            else:
                return "Provide either 'query' or 'song_id'."
        except (NavidromeError, ValueError) as exc:
            return f"Unable to play song: {exc}"

        started = await ctx.player.play_tracks(tracks)
        if not started:
            return "Failed to start playback."
        return f"Now playing: {started.title} — {started.artist} ({started.album})"

    @mcp.tool()
    async def play_playlist(name_or_id: str, shuffle: bool = False) -> str:
        """Load a Navidrome playlist by name or ID and start playing it."""
        needle = name_or_id.strip()
        if not needle:
            return "Provide a playlist name or ID."
        try:
            playlists = await ctx.navidrome.get_playlists()
            target = next((p for p in playlists if p.id == needle), None)
            if target is None:
                needle_lower = needle.lower()
                target = next((p for p in playlists if p.name.lower() == needle_lower), None)
            if target is None:
                needle_lower = needle.lower()
                target = next((p for p in playlists if needle_lower in p.name.lower()), None)
            if target is None:
                return f"No playlist found matching '{needle}'."

            tracks = await ctx.navidrome.get_playlist_tracks(target.id)
        except (NavidromeError, ValueError) as exc:
            return f"Unable to load playlist: {exc}"

        if not tracks:
            return f"Playlist '{target.name}' is empty."

        started = await ctx.player.play_tracks(tracks, shuffle=shuffle)
        if not started:
            return "Failed to start playlist playback."
        return f"Playing playlist '{target.name}' ({len(tracks)} tracks). Now playing: {started.title} — {started.artist}"

    @mcp.tool()
    async def pause_resume() -> str:
        """Toggle pause or resume on the currently playing track."""
        state = await ctx.player.pause_resume()
        if state == "stopped":
            return "Nothing is currently playing."
        return f"Playback is now {state}."

    @mcp.tool()
    async def stop() -> str:
        """Stop playback and clear the active queue."""
        await ctx.player.stop()
        return "Playback stopped."

    @mcp.tool()
    async def next_track() -> str:
        """Skip to the next track in the queue."""
        track = await ctx.player.next_track()
        if not track:
            return "Reached the end of the queue. Playback stopped."
        return f"Now playing: {track.title} — {track.artist}"

    @mcp.tool()
    async def previous_track() -> str:
        """Go back to the previous track in the queue."""
        track = await ctx.player.previous_track()
        if not track:
            return "Queue is empty."
        return f"Now playing: {track.title} — {track.artist}"

    @mcp.tool()
    async def now_playing() -> dict:
        """Get the currently playing track, playback state, elapsed time, and volume."""
        status = await ctx.player.get_status()
        return {
            "state": status.state,
            "current_track": status.current_track.model_dump() if status.current_track else None,
            "position_sec": status.position_sec,
            "duration_sec": status.duration_sec,
            "volume": status.volume,
            "queue_remaining": max(0, len(status.queue) - status.queue_index - 1) if status.queue else 0,
        }

    @mcp.tool()
    async def list_playlists() -> list[dict]:
        """List all available playlists from Navidrome."""
        try:
            playlists = await ctx.navidrome.get_playlists()
        except NavidromeError as exc:
            return [{"error": str(exc)}]
        return [p.model_dump() for p in playlists]

    @mcp.tool()
    async def get_queue() -> dict:
        """Show the current playback queue."""
        status = await ctx.player.get_status()
        return {
            "queue_index": status.queue_index,
            "tracks": [t.model_dump() for t in status.queue],
        }

    @mcp.tool()
    async def set_volume(level: int) -> str:
        """Set playback volume between 0 and 100."""
        applied = await ctx.player.set_volume(level)
        return f"Volume set to {applied}%."

    return mcp
